"""Local AWD competition control plane.

Stages exploit files, imports scanner output and tracks round state. Background
host/port discovery lives in server.scans. Uploaded scripts are not executed;
the terminal remains a local transcript and no persistence artifact is deployed.
"""

import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, time as daytime
from zoneinfo import ZoneInfo
from pathlib import Path

from flask import jsonify, render_template, request
from werkzeug.utils import secure_filename

from server import app, auth, database, reloader


UPLOAD_DIR = Path(os.path.dirname(__file__)) / "awd_uploads"
MAX_UPLOAD_SIZE = 2 * 1024 * 1024
RESET_TABLES = (
    "awd_terminal_sessions", "awd_persistence_actions", "awd_targets",
    "awd_exploits", "awd_host_records", "awd_scan_jobs", "awd_flag_runs",
    "awd_horses", "flags", "awd_rounds",
)
_reset_lock = threading.Lock()


def ensure_schema(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS awd_rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            start_time INTEGER NOT NULL,
            end_time INTEGER NOT NULL,
            total_rounds INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS awd_exploits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_id INTEGER NOT NULL,
            round_no INTEGER NOT NULL,
            name TEXT NOT NULL,
            filename TEXT NOT NULL,
            stored_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size INTEGER NOT NULL,
            uploaded_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'STAGED'
        );
        CREATE TABLE IF NOT EXISTS awd_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_id INTEGER NOT NULL,
            round_no INTEGER NOT NULL,
            ip TEXT NOT NULL,
            port INTEGER NOT NULL DEFAULT 0,
            category TEXT NOT NULL,
            source TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            UNIQUE(round_id, round_no, ip, port)
        );
        CREATE TABLE IF NOT EXISTS awd_terminal_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_id INTEGER NOT NULL,
            round_no INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            transcript TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            closed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS awd_persistence_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_id INTEGER NOT NULL,
            round_no INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            artifact TEXT NOT NULL,
            status TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS awd_host_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            primary_ip TEXT NOT NULL,
            interface TEXT NOT NULL,
            prefixlen INTEGER NOT NULL,
            addresses_json TEXT NOT NULL,
            recorded_at INTEGER NOT NULL
        );
        """
    )
    db.commit()


def now():
    return round(time.time())


def db_with_schema():
    db = database.get()
    ensure_schema(db)
    return db


def row_dict(row):
    return dict(row) if row is not None else None


def clear_reset_directory(root):
    """Remove only descendants of a known RoundBreaker workspace directory."""
    root.mkdir(parents=True, exist_ok=True)
    removed = 0
    for entry in root.iterdir():
        try:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
            removed += 1
        except OSError:
            # Database state has already been reset; expose any residual local
            # artifact in the response rather than aborting halfway through.
            continue
    return removed


def active_reset_jobs(db):
    """Return active local jobs which must finish or be stopped before reset."""
    from server import flag_farm, horse_deploy, scans

    scans.scan_db()
    flag_farm.ensure_run_schema(db)
    horse_deploy.ensure_horse_schema(db)
    active = []
    if db.execute(
            "SELECT 1 FROM awd_scan_jobs WHERE status IN ('QUEUED','RUNNING','CANCELLING') LIMIT 1"
    ).fetchone() is not None:
        active.append("探活扫描")
    with flag_farm._jobs_lock:
        if any(item.get("status") in ("QUEUED", "RUNNING") for item in flag_farm._jobs.values()):
            active.append("Flag 任务")
    with horse_deploy._jobs_lock:
        if any(item.get("status") in ("QUEUED", "RUNNING") for item in horse_deploy._jobs.values()):
            active.append("Horse 任务")
    return active


def close_reset_shells():
    """Close local PTY sessions before deleting their related records."""
    from server import shells

    with shells._sessions_lock:
        session_ids = list(shells._sessions)
    for session_id in session_ids:
        shells._drop(session_id)
    return len(session_ids)


MATCH_ZONE = ZoneInfo("Asia/Shanghai")


def today_schedule(db):
    today = datetime.now(MATCH_ZONE).date()
    lower = int(datetime.combine(today, daytime.min, MATCH_ZONE).timestamp())
    upper = lower + 24 * 3600
    return db.execute(
        "SELECT * FROM awd_rounds WHERE start_time >= ? AND start_time < ? "
        "ORDER BY id DESC LIMIT 1", (lower, upper)).fetchone()


def schedule_settings(row):
    if row is None:
        return {"id": 0, "start_time": "09:00", "end_time": "12:00", "total_rounds": 10}
    return {"id": row["id"],
            "start_time": datetime.fromtimestamp(row["start_time"], MATCH_ZONE).strftime("%H:%M"),
            "end_time": datetime.fromtimestamp(row["end_time"], MATCH_ZONE).strftime("%H:%M"),
            "total_rounds": row["total_rounds"]}


@app.route("/api/awd/schedule", methods=["GET", "PUT"])
@auth.auth_required
def daily_schedule():
    db = db_with_schema()
    if request.method == "GET":
        return jsonify(schedule_settings(today_schedule(db)))
    body = request.get_json(silent=True) or {}
    try:
        start = body.get("start_time", "")
        end = body.get("end_time", "")
        if not isinstance(start, str) or not isinstance(end, str):
            raise ValueError("请选择开始和结束时间")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", end):
            raise ValueError("时间格式为 00:00—23:59")
        total = int(body.get("total_rounds", 0))
        if isinstance(body.get("total_rounds"), bool) or str(total) != str(body.get("total_rounds")) or not 1 <= total <= 10000:
            raise ValueError("轮数应为 1—10000 的整数")
        if end <= start:
            raise ValueError("结束时间须晚于开始时间，比赛时间限于当天")
        today = datetime.now(MATCH_ZONE).date()
        begin = int(datetime.combine(today, daytime.fromisoformat(start), MATCH_ZONE).timestamp())
        finish = int(datetime.combine(today, daytime.fromisoformat(end), MATCH_ZONE).timestamp())
        if total > finish - begin:
            raise ValueError("每轮时长至少为一秒")
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400
    # Reuse today's row so imported files and targets retain their round identity.
    db.execute("BEGIN IMMEDIATE")
    row = today_schedule(db)
    if row:
        db.execute("UPDATE awd_rounds SET start_time = ?, end_time = ?, total_rounds = ? WHERE id = ?",
                   (begin, finish, total, row["id"]))
    else:
        db.execute("INSERT INTO awd_rounds(name, start_time, end_time, total_rounds, created_at) VALUES (?, ?, ?, ?, ?)",
                   (today.isoformat(), begin, finish, total, now()))
    db.commit()
    return jsonify(schedule_settings(today_schedule(db)))


@app.post("/api/awd/reset")
@auth.auth_required
def reset_console():
    """Erase RoundBreaker competition data after an explicit user confirmation."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirm") != "RESET":
        return jsonify(error="请确认重置操作"), 400
    if not _reset_lock.acquire(blocking=False):
        return jsonify(error="重置正在进行，请稍后重试"), 409
    try:
        db = db_with_schema()
        active = active_reset_jobs(db)
        if active:
            return jsonify(error="请先停止：" + "、".join(active)), 409

        closed_shells = close_reset_shells()
        counts = {table: db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                  for table in RESET_TABLES}
        try:
            db.execute("BEGIN IMMEDIATE")
            for table in RESET_TABLES:
                db.execute("DELETE FROM " + table)
            try:
                marks = ",".join("?" for _ in RESET_TABLES)
                db.execute("DELETE FROM sqlite_sequence WHERE name IN (" + marks + ")", RESET_TABLES)
            except Exception:
                # sqlite_sequence is absent until a table with AUTOINCREMENT
                # has received a row; the data reset itself remains valid.
                pass
            db.commit()
        except Exception:
            db.rollback()
            app.logger.exception("RoundBreaker reset database transaction failed")
            return jsonify(error="重置数据库失败，未清除现有记录"), 500

        from server import flag_farm, horse_deploy
        with flag_farm._jobs_lock:
            flag_farm._jobs.clear()
            flag_farm._flag_locks.clear()
        with horse_deploy._jobs_lock:
            horse_deploy._jobs.clear()

        roots = (UPLOAD_DIR, Path(database.db_filename).resolve().parent / "scan_runs",
                 flag_farm.RUN_ROOT)
        removed_files = sum(clear_reset_directory(root) for root in roots)
        return jsonify(ok=True, deleted=counts, closed_shells=closed_shells,
                       removed_paths=removed_files), 200
    finally:
        _reset_lock.release()


def parse_datetime(value):
    """Accept HTML datetime-local or an integer Unix timestamp."""
    if value is None:
        raise ValueError("time is required")
    value = str(value).strip()
    if value.isdigit():
        return int(value)
    from datetime import datetime
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return round(datetime.strptime(value, fmt).timestamp())
        except ValueError:
            continue
    raise ValueError("time must be YYYY-MM-DDTHH:MM or Unix seconds")


def selected_round(payload):
    round_id = int(payload.get("round_id") or 0)
    round_no = int(payload.get("round_no") or 1)
    if round_no < 1:
        raise ValueError("round_no must be positive")
    return round_id, round_no


def category_for_port(port):
    return {
        21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS",
        80: "HTTP", 443: "HTTPS", 3306: "MySQL", 5432: "PostgreSQL",
        6379: "Redis", 8080: "HTTP-Alt", 8443: "HTTPS-Alt",
    }.get(port, "Other")


def parse_scan_text(text):
    pattern = re.compile(
        r"(?<![\d.])(?P<ip>(?:\d{1,3}\.){3}\d{1,3})(?::(?P<port>\d{1,5}))?"
    )
    found = []
    seen = set()
    for match in pattern.finditer(text or ""):
        ip = match.group("ip")
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            continue
        port = int(match.group("port") or 0)
        if port > 65535:
            continue
        key = (ip, port)
        if key in seen:
            continue
        seen.add(key)
        found.append({"ip": ip, "port": port, "category": category_for_port(port)})
    return found


def read_ip_json(*args):
    """Read the server's own network namespace without sending probe traffic."""
    result = subprocess.run(
        ["ip", "-j", "-4", *args], capture_output=True, text=True,
        check=True, timeout=3,
    )
    return json.loads(result.stdout)


def discover_ubuntu_address():
    interfaces = read_ip_json("address", "show")
    routes = read_ip_json("route", "show", "default")
    defaults = {}
    for route in routes:
        device = route.get("dev")
        metric = route.get("metric", 0)
        defaults[device] = min(defaults.get(device, metric), metric)
    candidates = []
    for interface in interfaces:
        name = interface.get("ifname", "")
        flags = interface.get("flags", [])
        if "UP" not in flags or "LOOPBACK" in flags or "POINTOPOINT" in flags or interface.get("operstate") == "DOWN":
            continue
        if name.startswith(("lo", "docker", "br-", "veth", "virbr", "tun", "tap")):
            continue
        for address in interface.get("addr_info", []):
            raw = address.get("local", "")
            try:
                ip = ipaddress.IPv4Address(raw)
            except ipaddress.AddressValueError:
                continue
            if address.get("scope") != "global" or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
                continue
            candidates.append({"primary_ip": str(ip), "interface": name,
                               "prefixlen": int(address.get("prefixlen", 32))})
    if not candidates:
        raise ValueError("未检测到 Ubuntu 已启用网卡的 IPv4 地址，请检查网络连接")
    candidates.sort(key=lambda item: (
        item["interface"] not in defaults,
        defaults.get(item["interface"], 0), item["interface"], item["primary_ip"],
    ))
    primary = candidates[0]
    return {**primary, "addresses": list(dict.fromkeys(item["primary_ip"] for item in candidates))}


def local_addresses():
    return discover_ubuntu_address()["addresses"]


def host_record(row):
    if row is None:
        return None
    return {"id": row["id"], "primary_ip": row["primary_ip"],
            "interface": row["interface"], "prefixlen": row["prefixlen"],
            "addresses": json.loads(row["addresses_json"]), "recorded_at": row["recorded_at"]}


def flag_record_ip(team, teams):
    """Display a literal IP or the configured IP for a stored team name."""
    if not isinstance(team, str):
        return None
    team = team.strip()
    for candidate in (team, teams.get(team)):
        if isinstance(candidate, str):
            try:
                return str(ipaddress.ip_address(candidate.strip()))
            except ValueError:
                pass
    return None


def render_console():
    distinct_values = {}
    for column in ["sploit", "status", "team"]:
        rows = database.query("SELECT DISTINCT {} FROM flags ORDER BY {}".format(column, column))
        distinct_values[column] = [item[column] for item in rows]
    config = reloader.get_config()
    teams = config.get("TEAMS") or {}
    flag_ips = {team: flag_record_ip(team, teams) for team in distinct_values["team"]}
    server_tz_name = time.strftime("%Z")
    if server_tz_name.startswith("+"):
        server_tz_name = "UTC" + server_tz_name
    return render_template("awd.html", flag_format=config["FLAG_FORMAT"],
                           distinct_values=distinct_values, flag_ips=flag_ips,
                           server_tz_name=server_tz_name)


@app.route("/api/awd/state")
@auth.auth_required
def awd_state():
    db = db_with_schema()
    round_id = int(request.args.get("round_id") or 0)
    round_no = int(request.args.get("round_no") or 1)
    schedule = db.execute("SELECT * FROM awd_rounds WHERE id = ?", (round_id,)).fetchone()
    rounds = [row_dict(row) for row in db.execute("SELECT * FROM awd_rounds ORDER BY id DESC").fetchall()]
    timestamp = now()
    phase = competition_phase(schedule, timestamp)
    if phase["competition_status"] == "not_started":
        next_round_at = schedule["start_time"]
    elif phase["current_round"] is not None:
        next_round_at = round_interval(schedule, phase["current_round"])[1]
    else:
        next_round_at = None
    exploits = [row_dict(row) for row in db.execute(
        "SELECT id, round_no, name, filename, sha256, size, uploaded_at, status "
        "FROM awd_exploits WHERE round_id = ? AND round_no = ? ORDER BY id DESC",
        (round_id, round_no)).fetchall()]
    targets = [row_dict(row) for row in db.execute(
        "SELECT id, round_no, ip, port, category, source, created_at "
        "FROM awd_targets WHERE round_id = ? AND round_no = ? ORDER BY category, ip, port",
        (round_id, round_no)).fetchall()]
    actions = [row_dict(row) for row in db.execute(
        "SELECT id, target_id, artifact, status, note, created_at "
        "FROM awd_persistence_actions WHERE round_id = ? AND round_no = ? ORDER BY id DESC",
        (round_id, round_no)).fetchall()]
    return jsonify({
        "schedule": row_dict(schedule), "schedules": rounds,
        "selected_round": round_no, **phase,
        "server_time": timestamp, "next_round_at": next_round_at,
        "exploits": exploits, "targets": targets, "persistence_actions": actions,
        "capabilities": {
            "upload_exec": True, "remote_scan": True,
            "remote_shell": True, "persistence_deploy": False,
            "local_scan_import": True,
        },
    })


def competition_phase(schedule, timestamp):
    """Only an active, half-open competition interval has a current round."""
    if schedule is None:
        return {"competition_status": "not_configured", "current_round": None}
    if timestamp < schedule["start_time"]:
        return {"competition_status": "not_started", "current_round": None}
    if timestamp >= schedule["end_time"]:
        return {"competition_status": "ended", "current_round": None}
    duration = schedule["end_time"] - schedule["start_time"]
    current = (timestamp - schedule["start_time"]) * schedule["total_rounds"] // duration + 1
    return {"competition_status": "running", "current_round": current}


def round_interval(schedule, round_no):
    """Integer-second half-open bounds consistent with competition_phase."""
    start = schedule["start_time"]
    duration = schedule["end_time"] - start
    total = schedule["total_rounds"]
    return (start + ((round_no - 1) * duration + total - 1) // total,
            start + (round_no * duration + total - 1) // total)


@app.route("/api/awd/rounds", methods=["POST"])
@auth.auth_required
def create_round():
    body = request.get_json(silent=True) or request.form
    try:
        name = (body.get("name") or "AWD 比赛").strip()[:120]
        start_time = parse_datetime(body.get("start_time"))
        end_time = parse_datetime(body.get("end_time"))
        total_rounds = int(body.get("total_rounds"))
        if not name or end_time <= start_time or total_rounds < 1 or total_rounds > 10000:
            raise ValueError("invalid schedule")
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    db = db_with_schema()
    cur = db.execute(
        "INSERT INTO awd_rounds(name, start_time, end_time, total_rounds, created_at) VALUES (?, ?, ?, ?, ?)",
        (name, start_time, end_time, total_rounds, now()))
    db.commit()
    return jsonify({"id": cur.lastrowid, "name": name, "start_time": start_time,
                    "end_time": end_time, "total_rounds": total_rounds}), 201


@app.route("/api/awd/exploits", methods=["POST"])
@auth.auth_required
def upload_exploit():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({"error": "请选择脚本文件"}), 400
    try:
        round_id, round_no = selected_round(request.form)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    raw = upload.read(MAX_UPLOAD_SIZE + 1)
    if len(raw) > MAX_UPLOAD_SIZE:
        return jsonify({"error": "文件超过 2 MiB"}), 413
    filename = secure_filename(upload.filename) or "uploaded.exp"
    digest = hashlib.sha256(raw).hexdigest()
    db = db_with_schema()
    db.execute("BEGIN IMMEDIATE")
    existing = db.execute(
        "SELECT id, filename, uploaded_at FROM awd_exploits "
        "WHERE round_id = ? AND round_no = ? AND sha256 = ? LIMIT 1",
        (round_id, round_no, digest)).fetchone()
    if existing is not None:
        db.rollback()
        return jsonify({"error": "该 EXP 已经被导入", "duplicate": True,
                        "id": existing["id"], "filename": existing["filename"],
                        "uploaded_at": existing["uploaded_at"]}), 409
    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        stored = UPLOAD_DIR / (digest[:16] + "_" + filename)
        stored.write_bytes(raw)
        uploaded_at = now()
        cur = db.execute(
            "INSERT INTO awd_exploits(round_id, round_no, name, filename, stored_path, sha256, size, uploaded_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'STAGED_ONLY')",
            (round_id, round_no, Path(filename).stem[:120], filename, str(stored), digest, len(raw), uploaded_at))
        db.commit()
    except OSError:
        db.rollback()
        return jsonify({"error": "保存 EXP 文件失败"}), 500
    return jsonify({"id": cur.lastrowid, "filename": filename, "sha256": digest,
                    "size": len(raw), "uploaded_at": uploaded_at, "status": "STAGED_ONLY",
                    "note": "已保存到本地；不会执行或远程投递"}), 201


@app.route("/api/awd/probe", methods=["GET", "POST"])
@auth.auth_required
def probe_local():
    db = db_with_schema()
    if request.method == "GET":
        row = db.execute("SELECT * FROM awd_host_records ORDER BY id DESC LIMIT 1").fetchone()
        return jsonify({"record": host_record(row)})
    try:
        info = discover_ubuntu_address()
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        app.logger.error("Ubuntu address detection failed: %s", exc)
        return jsonify({"error": "读取 Ubuntu 网卡地址失败，请检查网卡及 ip 命令；上次记录保留"}), 503
    timestamp = now()
    cursor = db.execute(
        "INSERT INTO awd_host_records(primary_ip, interface, prefixlen, addresses_json, recorded_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (info["primary_ip"], info["interface"], info["prefixlen"], json.dumps(info["addresses"]), timestamp))
    db.commit()
    return jsonify({**info, "id": cursor.lastrowid, "recorded_at": timestamp,
                    "mode": "LOCAL_INTERFACE_ONLY", "fscan_embedded": False})


@app.route("/api/awd/targets/import", methods=["POST"])
@auth.auth_required
def import_targets():
    body = request.get_json(silent=True) or request.form
    try:
        round_id, round_no = selected_round(body)
        text = body.get("text", "")
        if hasattr(text, "read"):
            text = text.read()
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    parsed = parse_scan_text(text)
    db = db_with_schema()
    added = 0
    for item in parsed:
        cur = db.execute(
            "INSERT OR IGNORE INTO awd_targets(round_id, round_no, ip, port, category, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'fscan-import', ?)",
            (round_id, round_no, item["ip"], item["port"], item["category"], now()))
        added += cur.rowcount
    db.commit()
    return jsonify({"parsed": len(parsed), "added": added, "targets": parsed,
                    "message": "只导入文本中的地址/端口，未执行网络扫描"})


def get_target(db, target_id):
    return db.execute("SELECT * FROM awd_targets WHERE id = ?", (target_id,)).fetchone()


@app.route("/api/awd/terminal/open", methods=["POST"])
@auth.auth_required
def open_terminal():
    body = request.get_json(silent=True) or request.form
    try:
        round_id, round_no = selected_round(body)
        target_id = int(body.get("target_id"))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    db = db_with_schema()
    target = get_target(db, target_id)
    if target is None or target["round_id"] != round_id or target["round_no"] != round_no:
        return jsonify({"error": "目标不属于当前轮次"}), 404
    transcript = (
        "AWD 只读终端查看器\n"
        "远程 shell 执行已关闭；此面板只显示本地控制台元数据。\n"
        f"target: {target['ip']}:{target['port'] or '*'} ({target['category']})\n"
        "type 'help' for allowed local commands.\n"
    )
    cur = db.execute(
        "INSERT INTO awd_terminal_sessions(round_id, round_no, target_id, transcript, created_at) "
        "VALUES (?, ?, ?, ?, ?)", (round_id, round_no, target_id, transcript, now()))
    db.commit()
    return jsonify({"id": cur.lastrowid, "transcript": transcript,
                    "mode": "READ_ONLY_TRANSCRIPT"}), 201


@app.route("/api/awd/terminal/<int:session_id>", methods=["GET"])
@auth.auth_required
def terminal_view(session_id):
    db = db_with_schema()
    session = db.execute("SELECT * FROM awd_terminal_sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        return jsonify({"error": "终端会话不存在"}), 404
    return jsonify(row_dict(session))


@app.route("/api/awd/terminal/<int:session_id>/command", methods=["POST"])
@auth.auth_required
def terminal_command(session_id):
    body = request.get_json(silent=True) or request.form
    command = (body.get("command") or "").strip().lower()
    db = db_with_schema()
    session = db.execute("SELECT * FROM awd_terminal_sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        return jsonify({"error": "终端会话不存在"}), 404
    target = get_target(db, session["target_id"])
    allowed = {
        "help": "help\ntarget\nround\nstatus\nclear",
        "target": f"target {target['ip']}:{target['port'] or '*'} category={target['category']}",
        "round": f"round {session['round_no']}",
        "status": "read-only transcript; remote execution disabled",
        "clear": "(transcript cleared)",
    }
    if command not in allowed:
        return jsonify({"error": "只支持 help、target、round、status、clear；不会执行远程命令"}), 400
    transcript = "" if command == "clear" else session["transcript"]
    transcript += f"\n$ {command}\n{allowed[command]}\n"
    db.execute("UPDATE awd_terminal_sessions SET transcript = ? WHERE id = ?", (transcript, session_id))
    db.commit()
    return jsonify({"id": session_id, "transcript": transcript})


@app.route("/api/awd/persistence", methods=["POST"])
@auth.auth_required
def record_persistence():
    body = request.get_json(silent=True) or request.form
    try:
        round_id, round_no = selected_round(body)
        target_id = int(body.get("target_id"))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    db = db_with_schema()
    target = get_target(db, target_id)
    if target is None or target["round_id"] != round_id or target["round_no"] != round_no:
        return jsonify({"error": "目标不属于当前轮次"}), 404
    artifact = Path(str(body.get("artifact") or "rcm.php")).name
    note = "已记录演练动作；不会上传、执行或持久化到目标主机"
    cur = db.execute(
        "INSERT INTO awd_persistence_actions(round_id, round_no, target_id, artifact, status, note, created_at) "
        "VALUES (?, ?, ?, ?, 'DRY_RUN_BLOCKED', ?, ?)",
        (round_id, round_no, target_id, artifact, note, now()))
    db.commit()
    return jsonify({"id": cur.lastrowid, "status": "DRY_RUN_BLOCKED", "artifact": artifact,
                    "target_id": target_id, "note": note}), 202
