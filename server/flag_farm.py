"""Bulk flag capture for the RoundBreaker console.

The operator starts a burst from the Flag table. For every target in the
selected round the latest staged EXP is executed with ``HOST [PORT]`` as its
arguments. Standard output and standard error are scanned with the configured
flag format (plus the common ``flag{...}`` shape), and captured flags are
stored in the same ``flags`` table the rest of the farm already queries.

Only the operator-supplied targets from the current round are touched. The
execution is deliberately bounded: a small worker pool, a per-target timeout,
and a fixed argument list (no shell interpolation).
"""

import concurrent.futures
import copy
import hashlib
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from flask import jsonify, request

from server import app, auth, database, reloader
from server.awd import UPLOAD_DIR, competition_phase, now, today_schedule

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUN_ROOT = Path(os.path.dirname(__file__)) / "flag_runs"
EXPLOIT_ASSETS = Path(os.path.dirname(__file__)) / "exploit_assets"
CHALLENGE_BUNDLES = PROJECT_ROOT / "challenges"
EXPLOIT_BUNDLES = Path(os.path.dirname(__file__)) / "exploit_bundles"
BUNDLE_IGNORE = {".git", "__pycache__", ".venv", "node_modules"}
MAX_TARGETS = 128
MAX_WORKERS = 4
TARGET_TIMEOUT = 60
OUTPUT_LIMIT = 24000
ASSET_LIMIT = 16 * 1024 * 1024

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
GENERIC_FLAG_RE = re.compile(r"flag\{[^}\s]{1,240}\}")
_flag_locks = {}
_jobs = {}
_jobs_lock = threading.Lock()


def ensure_run_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS awd_flag_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            round_id INTEGER NOT NULL,
            round_no INTEGER NOT NULL,
            exploit_id INTEGER,
            exploit_name TEXT NOT NULL,
            target_ip TEXT NOT NULL,
            target_port INTEGER NOT NULL,
            status TEXT NOT NULL,
            return_code INTEGER,
            flag_count INTEGER NOT NULL DEFAULT 0,
            started_at INTEGER NOT NULL,
            finished_at INTEGER NOT NULL,
            output TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT ''
        )"""
    )
    db.commit()


def _python():
    config = reloader.get_config()
    configured = config.get("EXPLOIT_PYTHON")
    if not isinstance(configured, str):
        configured = ""
    return os.environ.get("EXPLOIT_PYTHON") or configured or sys.executable


def _asset_dirs(exploit):
    dirs = []
    for value in (os.environ.get("EXPLOIT_ASSET_DIR"),
                  (reloader.get_config().get("EXPLOIT_ASSET_DIR")
                   if isinstance(reloader.get_config().get("EXPLOIT_ASSET_DIR"), str) else "")):
        if value:
            dirs.append(Path(value).expanduser())
    bundled = UPLOAD_DIR / "assets"
    if bundled.is_dir():
        dirs.append(bundled)
    if EXPLOIT_ASSETS.is_dir():
        dirs.append(EXPLOIT_ASSETS)
    per_exploit = UPLOAD_DIR / (str(exploit["sha256"])[:16] + "_assets")
    if per_exploit.is_dir():
        dirs.append(per_exploit)
    seen, result = set(), []
    for item in dirs:
        try:
            key = str(item.resolve())
        except OSError:
            continue
        if key not in seen and item.is_dir():
            seen.add(key)
            result.append(item)
    return result


def _safe_name(name, fallback):
    name = Path(str(name or fallback)).name
    name = re.sub(r"[^0-9A-Za-z_.-]", "_", name).strip("._")
    return name[:120] or fallback


def _bundle_roots():
    """Roots that may contain per-challenge bundle folders.

    Defaults are the clean project-level ``challenges/`` directory and the
    legacy ``server/exploit_bundles/``. Extra roots can be configured with
    EXPLOIT_BUNDLE_DIR (environment or config.py); use os.pathsep for several.
    """
    config = reloader.get_config()
    values = []
    environment = os.environ.get("EXPLOIT_BUNDLE_DIR", "")
    if environment:
        values.extend(environment.split(os.pathsep))
    configured = config.get("EXPLOIT_BUNDLE_DIR")
    if isinstance(configured, str) and configured:
        values.extend(configured.split(os.pathsep))
    elif isinstance(configured, (list, tuple)):
        values.extend(str(item) for item in configured)
    roots = [Path(value).expanduser() for value in values if str(value).strip()]
    roots.extend([CHALLENGE_BUNDLES, EXPLOIT_BUNDLES])
    seen, result = set(), []
    for root in roots:
        try:
            key = str(root.resolve())
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            result.append(root)
    return result


def _bundle_for(exploit):
    """Find a bundle folder whose .py matches this EXP's SHA-256."""
    digest = str(exploit["sha256"] or "").lower()
    if not digest:
        return None
    for root in _bundle_roots():
        if not root.is_dir():
            continue
        candidates = []
        if any(root.glob("*.py")):
            candidates.append(root)
        candidates.extend(sorted((item for item in root.iterdir() if item.is_dir()),
                                 key=lambda item: item.name))
        for bundle in candidates:
            for candidate in bundle.rglob("*.py"):
                try:
                    if candidate.stat().st_size > ASSET_LIMIT:
                        continue
                    if hashlib.sha256(candidate.read_bytes()).hexdigest() == digest:
                        return bundle
                except OSError:
                    continue
    return None


def _copy_bundle(bundle, root):
    for item in bundle.rglob("*"):
        if item.is_dir():
            continue
        relative = item.relative_to(bundle)
        if any(part in BUNDLE_IGNORE for part in relative.parts):
            continue
        try:
            if item.stat().st_size > ASSET_LIMIT:
                continue
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)
        except OSError:
            continue


def _runtime_dir(job_id, target):
    slug = re.sub(r"[^0-9A-Za-z_.-]", "_", "{}__{}".format(target["ip"], target["port"]))
    root = RUN_ROOT / job_id / slug[:100]
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    return root


def prepare_runtime(job_id, exploit, target):
    root = _runtime_dir(job_id, target)
    filename = _safe_name(exploit["filename"], "exploit.py")
    script = root / filename
    shutil.copy2(exploit["stored_path"], script)
    for asset_dir in _asset_dirs(exploit):
        for item in asset_dir.iterdir():
            try:
                if not item.is_file() or item.name == filename:
                    continue
                if item.stat().st_size > ASSET_LIMIT:
                    continue
                shutil.copy2(item, root / _safe_name(item.name, "asset"))
            except OSError:
                continue
    bundle = _bundle_for(exploit)
    if bundle is not None:
        _copy_bundle(bundle, root)
    try:
        source = script.read_text(errors="replace")
    except OSError:
        source = ""
    missing = []
    for name in re.findall(r"['\"]\./([A-Za-z0-9_.-]+)['\"]", source):
        if not (root / name).is_file() and name not in missing:
            missing.append(name)
    if missing:
        raise ValueError(
            "EXP 缺少依赖文件：{}；请把 exp.py 和附件放到 "
            "server/exploit_bundles/<题目>/，或 server/exploit_assets/".format("、".join(missing)))
    return root, script, (bundle.name if bundle is not None else "")


def extract_flags(text, config):
    """Return unique flags found in captured output, preserving order."""
    text = ANSI_RE.sub("", text or "")
    patterns = []
    configured = config.get("FLAG_FORMAT")
    if configured:
        try:
            patterns.append(re.compile(configured))
        except re.error:
            pass
    patterns.append(GENERIC_FLAG_RE)
    found, seen = [], set()
    for pattern in patterns:
        for match in pattern.finditer(text):
            flag = match.group(0).strip()
            if not 4 <= len(flag) <= 512 or any(ord(ch) < 32 for ch in flag):
                continue
            if flag in seen:
                continue
            seen.add(flag)
            found.append(flag)
    return found


def _targets_from_request(db, round_id, round_no, posted, include_server=True):
    targets, seen = [], set()

    def add(ip, port, source):
        try:
            address = ipaddress.ip_address(str(ip).strip())
        except ValueError:
            return "IP 地址无效：{}".format(ip)
        try:
            port = int(port)
        except (TypeError, ValueError):
            return "端口无效：{}".format(port)
        if not 1 <= port <= 65535:
            return "端口无效：{}".format(port)
        key = (str(address), port)
        if key in seen:
            return None
        seen.add(key)
        targets.append({"ip": key[0], "port": port, "source": source})
        return None

    if not isinstance(posted, list):
        raise ValueError("targets 应为数组")
    for item in posted[:MAX_TARGETS * 2]:
        if not isinstance(item, dict):
            continue
        error = add(item.get("ip"), item.get("port"), "manual")
        if error:
            raise ValueError(error)
        if len(targets) >= MAX_TARGETS:
            break
    if include_server and len(targets) < MAX_TARGETS:
        rows = db.execute(
            "SELECT ip, port FROM awd_targets WHERE round_id=? AND round_no=? "
            "ORDER BY category, ip, port", (round_id, round_no)).fetchall()
        for row in rows:
            if row["port"] == 0:
                continue
            add(row["ip"], row["port"], "scan")
            if len(targets) >= MAX_TARGETS:
                break
    return targets


def _resolve_round(db, body):
    try:
        round_id = int(body.get("round_id") or 0)
        round_no = int(body.get("round_no") or 0)
    except (TypeError, ValueError):
        raise ValueError("轮次无效")
    if round_id:
        schedule = db.execute("SELECT * FROM awd_rounds WHERE id=?", (round_id,)).fetchone()
        if schedule is None:
            raise ValueError("轮次不存在")
        if not 1 <= round_no <= schedule["total_rounds"]:
            raise ValueError("轮次无效")
        return schedule, round_id, round_no
    schedule = today_schedule(db)
    if schedule is None:
        raise ValueError("请先在“时间设置”中设置今天的比赛时间")
    phase = competition_phase(schedule, now())
    if phase["current_round"] is None:
        raise ValueError("比赛未开始或已结束，无法执行爆flag")
    return schedule, schedule["id"], phase["current_round"]


def _resolve_exploit(db, round_id, round_no, exploit_id):
    if exploit_id:
        try:
            exploit_id = int(exploit_id)
        except (TypeError, ValueError):
            raise ValueError("EXP 无效")
        row = db.execute("SELECT * FROM awd_exploits WHERE id=?", (exploit_id,)).fetchone()
        if row is None:
            raise ValueError("EXP 不存在")
        if row["round_id"] != round_id:
            raise ValueError("EXP 不属于当前比赛日")
        return row
    row = db.execute(
        "SELECT * FROM awd_exploits WHERE round_id=? AND round_no=? "
        "ORDER BY id DESC LIMIT 1", (round_id, round_no)).fetchone()
    if row is None:
        # EXP files are often imported once and reused for later rounds.
        row = db.execute(
            "SELECT * FROM awd_exploits WHERE round_id=? ORDER BY id DESC LIMIT 1",
            (round_id,)).fetchone()
    if row is None:
        raise ValueError("请先导入 EXP 脚本")
    if not Path(row["stored_path"]).is_file():
        raise ValueError("EXP 文件已丢失，请重新导入")
    return row


def _run_target(job_id, exploit, target, config, python):
    started_at = now()
    result = {
        "ip": target["ip"], "port": target["port"], "source": target["source"],
        "status": "ERROR", "flags": [], "return_code": None, "error": "",
        "output": "", "attempts": 0, "started_at": started_at,
        "finished_at": started_at,
    }
    try:
        root, script, bundle = prepare_runtime(job_id, exploit, target)
        result["bundle"] = bundle
        if script.suffix.lower() != ".py":
            raise ValueError("当前只支持 .py 格式的 EXP")
        command = [python, str(script), target["ip"], str(target["port"])]
        environment = os.environ.copy()
        environment.update({
            "PYTHONUNBUFFERED": "1", "PWNLIB_NOTERM": "1",
            "TERM": "dumb", "NO_COLOR": "1", "CI": "1",
        })
        try:
            attempts = max(1, min(5, int(config.get("EXPLOIT_ATTEMPTS", 2))))
        except (TypeError, ValueError):
            attempts = 2
        for attempt in range(1, attempts + 1):
            result["attempts"] = attempt
            output = ""
            try:
                process = subprocess.run(
                    command, cwd=str(root), env=environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    timeout=TARGET_TIMEOUT,
                )
                output = (process.stdout or b"").decode(errors="replace")
                result["return_code"] = process.returncode
                flags = extract_flags(output, config)
                result["flags"] = flags
                result["status"] = "CAPTURED" if flags else "NO_FLAG"
            except subprocess.TimeoutExpired as exc:
                raw = exc.stdout or b""
                output = raw if isinstance(raw, str) else raw.decode(errors="replace")
                result["status"] = "TIMEOUT"
                result["error"] = "执行超过 {} 秒".format(TARGET_TIMEOUT)
                result["flags"] = []
            output = ANSI_RE.sub("", output or "")
            result["output"] = output[-OUTPUT_LIMIT:]
            if result["flags"] or result["status"] == "TIMEOUT":
                break
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)[:500]
        result["status"] = "ERROR"
    result["finished_at"] = now()
    return result

def _store_result(db, job, result):
    timestamp = result["finished_at"]
    inserted = 0
    for flag in result["flags"]:
        cursor = db.execute(
            "INSERT OR IGNORE INTO flags(flag, sploit, team, time, status, checksystem_response) "
            "VALUES (?, ?, ?, ?, 'ACCEPTED', ?)",
            (flag, job["exploit"]["filename"], result["ip"], timestamp,
             "CAPTURED_BY_EXPLOIT:{}".format(result["port"])))
        inserted += cursor.rowcount
    db.execute(
        "INSERT INTO awd_flag_runs(job_id, round_id, round_no, exploit_id, exploit_name, "
        "target_ip, target_port, status, return_code, flag_count, started_at, finished_at, output, error) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (job["id"], job["round_id"], job["round_no"], job["exploit"]["id"],
         job["exploit"]["filename"], result["ip"], result["port"], result["status"],
         result["return_code"], len(result["flags"]), result["started_at"],
         result["finished_at"], result["output"][-OUTPUT_LIMIT:], result["error"][:1000]))
    db.commit()
    return inserted


def _run_job(job_id, exploit, targets, round_id, round_no, config):
    db = database.get(context_bound=False)
    ensure_run_schema(db)
    job = _jobs[job_id]
    python = _python()
    try:
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(MAX_WORKERS, max(1, len(targets)))) as pool:
            futures = {
                pool.submit(_run_target, job_id, exploit, target, config, python): target
                for target in targets
            }
            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                except Exception as exc:  # defensive: keep the burst alive
                    target = futures[future]
                    result = {
                        "ip": target["ip"], "port": target["port"],
                        "source": target["source"], "status": "ERROR",
                        "flags": [], "return_code": None, "error": str(exc)[:500],
                        "output": "", "started_at": now(), "finished_at": now(),
                    }
                inserted = _store_result(db, job, result)
                with _jobs_lock:
                    job["completed"] += 1
                    job["captured"] += len(result["flags"])
                    job["new_flags"] += inserted
                    job["results"].append({
                        "ip": result["ip"], "port": result["port"],
                        "status": result["status"], "flags": result["flags"],
                        "return_code": result["return_code"], "error": result["error"],
                        "bundle": result.get("bundle", ""),
                    })
        with _jobs_lock:
            job["status"] = "DONE"
            job["finished_at"] = now()
    except Exception as exc:
        app.logger.exception("Flag burst failed")
        with _jobs_lock:
            job["status"] = "FAILED"
            job["error"] = str(exc)[:1000]
            job["finished_at"] = now()
    finally:
        db.close()


def _public(job):
    with _jobs_lock:
        data = copy.deepcopy(job)
    data.pop("_started_monotonic", None)
    return data


@app.post("/api/awd/flags/burst")
@auth.auth_required
def burst_flags():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请求应为 JSON 对象"), 400
    db = database.get()
    ensure_run_schema(db)
    try:
        schedule, round_id, round_no = _resolve_round(db, body)
        exploit = _resolve_exploit(db, round_id, round_no, body.get("exploit_id"))
        only_targets = bool(body.get("only_targets"))
        targets = _targets_from_request(
            db, round_id, round_no, body.get("targets") or [],
            include_server=not only_targets)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if not targets:
        return jsonify(error="当前轮次没有可执行的目标，请先人工导入或探针导入目标"), 400
    with _jobs_lock:
        active = next((item for item in _jobs.values() if item["status"] in ("QUEUED", "RUNNING")), None)
        active_id = active["id"] if active is not None else None
    if active_id is not None:
        return jsonify(error="已有爆flag任务正在执行", job=_public(_jobs[active_id])), 409
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id, "status": "RUNNING", "round_id": round_id, "round_no": round_no,
        "exploit": {"id": exploit["id"], "filename": exploit["filename"],
                    "sha256": exploit["sha256"], "round_no": exploit["round_no"]},
        "total": len(targets), "completed": 0, "captured": 0, "new_flags": 0,
        "results": [], "error": "", "started_at": now(), "finished_at": None,
    }
    with _jobs_lock:
        _jobs[job_id] = job
        if len(_jobs) > 50:
            for key in list(_jobs)[:-50]:
                _jobs.pop(key, None)
    snapshot = _public(job)
    threading.Thread(
        target=_run_job,
        args=(job_id, dict(exploit), targets, round_id, round_no, reloader.get_config()),
        daemon=True).start()
    return jsonify(snapshot), 202


@app.get("/api/awd/flags/burst/<job_id>")
@auth.auth_required
def burst_status(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        return jsonify(error="爆flag任务不存在"), 404
    return jsonify(_public(job))
