"""Authenticated background discovery jobs for the Ubuntu host's /16."""
import ipaddress
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import uuid

from flask import jsonify, request
from server import app, auth, database
from server.awd import db_with_schema, discover_ubuntu_address, selected_round, category_for_port
from server.fscan_common import ACTIVE, PORTS, VERSION, b_segment, parse_results, verify_binary

WORKER = Path(__file__).resolve().with_name("fscan_worker.py")
RESULT_HOSTS_PER_PAGE = 50


def scan_db():
    db = db_with_schema()
    db.execute("""CREATE TABLE IF NOT EXISTS awd_scan_jobs (
        id TEXT PRIMARY KEY, cidr TEXT NOT NULL, source_ip TEXT NOT NULL,
        target_ip TEXT NOT NULL DEFAULT '', interface TEXT NOT NULL,
        ports TEXT NOT NULL, round_id INTEGER NOT NULL, round_no INTEGER NOT NULL,
        status TEXT NOT NULL, created_at INTEGER NOT NULL, started_at INTEGER,
        finished_at INTEGER, worker_pid INTEGER, return_code INTEGER,
        error TEXT NOT NULL DEFAULT '', hosts_json TEXT NOT NULL DEFAULT '[]',
        results_json TEXT NOT NULL DEFAULT '[]'
    )""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(awd_scan_jobs)")}
    if "target_ip" not in columns:
        # Existing local scan history remains readable; its target falls back to source_ip.
        db.execute("ALTER TABLE awd_scan_jobs ADD COLUMN target_ip TEXT NOT NULL DEFAULT ''")
    db.commit()
    return db


def run_directory(job):
    return Path(database.db_filename).resolve().parent / "scan_runs" / job["id"]


def worker_alive(job):
    pid = job["worker_pid"]
    if not pid: return False
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        return str(WORKER).encode() in argv and job["id"].encode() in argv and str(Path(database.db_filename).resolve()).encode() in argv
    except OSError:
        return False


def reconcile(db):
    for job in db.execute("SELECT * FROM awd_scan_jobs WHERE status IN ('QUEUED','RUNNING','CANCELLING')").fetchall():
        if not worker_alive(job) and time.time()-job["created_at"] > 5:
            status = "CANCELLED" if job["status"] == "CANCELLING" else "INTERRUPTED"
            hosts, results = parse_results(read_job_log(job), job["cidr"], job["ports"])
            db.execute("UPDATE awd_scan_jobs SET status=?,finished_at=?,error=?,hosts_json=?,results_json=? WHERE id=?",
                       (status, int(time.time()), "扫描进程已结束，可重新开始", json.dumps(hosts), json.dumps(results), job["id"]))
    db.commit()


def read_job_log(job):
    root = run_directory(job)
    text = ""
    for filename in ("console.log", "result.txt"):
        path = root/filename
        if path.exists():
            with path.open("rb") as stream:
                text += stream.read(32*1024*1024).decode(errors="replace") + "\n"
    return text


def snapshot(job):
    data = dict(job)
    text = read_job_log(job)
    if job["status"] in ACTIVE:
        hosts, results = parse_results(text, job["cidr"], job["ports"])
    else:
        hosts, results = json.loads(job["hosts_json"]), json.loads(job["results_json"])
    data.pop("hosts_json"); data.pop("results_json"); data.pop("worker_pid")
    # Older local jobs predate target_ip; show their recorded source as a safe fallback.
    data["target_ip"] = data.get("target_ip") or data["source_ip"]
    data.update(version=VERSION, host_count=len(hosts), port_count=len(results),
                hosts=hosts[:200], results=results[:200], log_tail=text[-12000:],
                elapsed=max(0, (job["finished_at"] or int(time.time()))-(job["started_at"] or job["created_at"])))
    return data


def error_response(message, status=400):
    return jsonify(error=message), status


def target_anchor(value, fallback):
    """Normalize a user-selected private IPv4 anchor and its B-segment."""
    if value is None:
        value = fallback
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请输入要扫描的 B端 IPv4 地址")
    try:
        target_ip = str(ipaddress.IPv4Address(value.strip()))
    except ipaddress.AddressValueError as exc:
        raise ValueError("B端扫描 IP 格式无效") from exc
    try:
        return target_ip, b_segment(target_ip)
    except ValueError as exc:
        raise ValueError("B端扫描 IP 需要使用内网 IPv4 地址") from exc


@app.get("/api/awd/scans/preview")
@auth.auth_required
def preview():
    try:
        verify_binary()
        host = discover_ubuntu_address()
        target_ip, cidr = target_anchor(request.args.get("target_ip"), host["primary_ip"])
    except ValueError as exc:
        return error_response(str(exc))
    except (OSError, subprocess.SubprocessError) as exc:
        return error_response(str(exc), 503)
    return jsonify(**host, source_ip=host["primary_ip"], target_ip=target_ip,
                   cidr=cidr, version=VERSION, ports=PORTS, mode="portscan",
                   host_detection="ICMP/Ping")


@app.post("/api/awd/scans")
@auth.auth_required
def start_scan():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict): return error_response("请求应为 JSON 对象")
    try:
        verify_binary()
        host = discover_ubuntu_address()
        target_ip, cidr = target_anchor(body.get("target_ip"), host["primary_ip"])
        if body.get("confirmed_cidr") != cidr:
            return error_response("目标 IP 或扫描范围已变化，请重新确认后开始扫描")
        round_id, round_no = selected_round(body)
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        return error_response(str(exc), 400)
    db = scan_db(); reconcile(db)
    if round_id:
        schedule = db.execute("SELECT total_rounds FROM awd_rounds WHERE id=?", (round_id,)).fetchone()
        if schedule is None or round_no > schedule[0]: return error_response("轮次不存在")
    elif round_no != 1:
        return error_response("请先设置比赛时间和轮数")
    db.execute("BEGIN IMMEDIATE")
    existing = db.execute("SELECT * FROM awd_scan_jobs WHERE status IN ('QUEUED','RUNNING','CANCELLING') LIMIT 1").fetchone()
    if existing:
        db.rollback()
        return jsonify(error="已有扫描任务正在执行", job=snapshot(existing)), 409
    job_id = uuid.uuid4().hex
    db.execute("INSERT INTO awd_scan_jobs(id,cidr,source_ip,target_ip,interface,ports,round_id,round_no,status,created_at) VALUES (?,?,?,?,?,?,?,?,'QUEUED',?)",
               (job_id, cidr, host["primary_ip"], target_ip, host["interface"], PORTS, round_id, round_no, int(time.time())))
    db.execute("INSERT INTO awd_host_records(primary_ip,interface,prefixlen,addresses_json,recorded_at) VALUES (?,?,?,?,?)",
               (host["primary_ip"], host["interface"], host["prefixlen"], json.dumps(host["addresses"]), int(time.time())))
    db.commit()
    root = run_directory({"id": job_id})
    try:
        root.mkdir(parents=True, exist_ok=True)
        with (root/"worker.log").open("ab") as log:
            process = subprocess.Popen([sys.executable, str(WORKER), "--database", str(Path(database.db_filename).resolve()), "--job", job_id, "--parent-pid", str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        db.execute("UPDATE awd_scan_jobs SET worker_pid=? WHERE id=?", (process.pid, job_id)); db.commit()
        threading.Thread(target=process.wait, daemon=True).start()
    except OSError as exc:
        db.execute("UPDATE awd_scan_jobs SET status='FAILED',error=?,finished_at=? WHERE id=?", (str(exc), int(time.time()), job_id)); db.commit()
        return error_response("启动 fscan 进程失败", 500)
    return jsonify(snapshot(db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone())), 202


@app.get("/api/awd/scans/latest")
@auth.auth_required
def latest_scan():
    db = scan_db(); reconcile(db)
    job = db.execute("SELECT * FROM awd_scan_jobs ORDER BY created_at DESC,rowid DESC LIMIT 1").fetchone()
    return jsonify(job=snapshot(job) if job else None)


@app.get("/api/awd/scans/<job_id>")
@auth.auth_required
def scan_status(job_id):
    db = scan_db(); reconcile(db)
    job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()
    if job is None: return error_response("扫描任务不存在", 404)
    return jsonify(snapshot(job))


@app.get("/api/awd/scans/<job_id>/results")
@auth.auth_required
def scan_results_page(job_id):
    page = request.args.get("page", "1")
    if not page.isascii() or not page.isdecimal() or len(page) > 7 or int(page) < 1:
        return error_response("页码无效")
    job = scan_db().execute(
        "SELECT status, hosts_json, results_json FROM awd_scan_jobs WHERE id=?", (job_id,)
    ).fetchone()
    if job is None:
        return error_response("扫描任务不存在", 404)
    if job["status"] in ACTIVE:
        return error_response("扫描结束后可查看完整结果", 409)

    results = json.loads(job["results_json"])
    hosts = set(json.loads(job["hosts_json"]))
    hosts.update(item["ip"] for item in results)
    ordered = sorted(hosts, key=ipaddress.IPv4Address)
    page_count = max(1, (len(ordered) + RESULT_HOSTS_PER_PAGE - 1) // RESULT_HOSTS_PER_PAGE)
    page = min(int(page), page_count)
    start = (page - 1) * RESULT_HOSTS_PER_PAGE
    visible = {ip: set() for ip in ordered[start:start + RESULT_HOSTS_PER_PAGE]}
    for item in results:
        if item["ip"] in visible:
            visible[item["ip"]].add(item["port"])
    return jsonify(page=page, page_count=page_count, total_hosts=len(ordered),
                   rows=[{"ip": ip, "ports": sorted(ports)} for ip, ports in visible.items()])


@app.delete("/api/awd/scans/<job_id>/hosts/<path:raw_ip>")
@auth.auth_required
def delete_scan_host(job_id, raw_ip):
    """Delete one completed scan host from the local result set only."""
    try:
        parsed_ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return error_response("IP 地址无效")
    if parsed_ip.version != 4:
        return error_response("IP 地址无效")
    ip = str(parsed_ip)
    db = scan_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            db.rollback()
            return error_response("扫描任务不存在", 404)
        if job["status"] in ACTIVE:
            db.rollback()
            return error_response("扫描结束后才能删除结果", 409)
        hosts = json.loads(job["hosts_json"])
        results = json.loads(job["results_json"])
        if not isinstance(hosts, list) or not isinstance(results, list):
            raise ValueError("扫描结果格式无效")
        present = ip in hosts or any(isinstance(item, dict) and item.get("ip") == ip for item in results)
        if not present:
            db.rollback()
            return error_response("扫描结果不存在", 404)
        retained_hosts = [host for host in hosts if host != ip]
        retained_results = [item for item in results if not (isinstance(item, dict) and item.get("ip") == ip)]
        remaining = set(retained_hosts)
        remaining.update(item["ip"] for item in retained_results if isinstance(item, dict) and "ip" in item)
        removed_ports = len(results) - len(retained_results)
        db.execute("UPDATE awd_scan_jobs SET hosts_json=?,results_json=? WHERE id=?",
                   (json.dumps(retained_hosts), json.dumps(retained_results), job_id))
        db.commit()
    except (TypeError, ValueError, json.JSONDecodeError):
        db.rollback()
        return error_response("扫描结果格式无效", 500)
    return jsonify(id=job_id, ip=ip, removed_ports=removed_ports, total_hosts=len(remaining),
                   message="已删除本次探活记录；历史扫描日志与已导入目标保持不变")


@app.patch("/api/awd/scans/<job_id>/ports")
@auth.auth_required
def prune_scan_ports(job_id):
    """Persist a single retained port for each selected completed-scan IP."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return error_response("请求应为 JSON 对象")
    raw_ips = body.get("ips")
    raw_port = body.get("port")
    if (not isinstance(raw_ips, list) or not raw_ips or len(raw_ips) > RESULT_HOSTS_PER_PAGE
            or isinstance(raw_port, bool) or not isinstance(raw_port, int)
            or not 1 <= raw_port <= 65535):
        return error_response("IP 或端口无效")
    ips, seen = [], set()
    try:
        for raw_ip in raw_ips:
            if not isinstance(raw_ip, str):
                raise ValueError
            parsed = ipaddress.ip_address(raw_ip)
            if parsed.version != 4:
                raise ValueError
            ip = str(parsed)
            if ip not in seen:
                seen.add(ip)
                ips.append(ip)
    except ValueError:
        return error_response("IP 或端口无效")

    db = scan_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            db.rollback()
            return error_response("扫描任务不存在", 404)
        if job["status"] in ACTIVE:
            db.rollback()
            return error_response("扫描结束后才能剔除端口", 409)
        hosts = json.loads(job["hosts_json"])
        results = json.loads(job["results_json"])
        if not isinstance(hosts, list) or not isinstance(results, list):
            raise ValueError("扫描结果格式无效")
        available = set(hosts)
        ports_by_ip = {}
        for item in results:
            if not isinstance(item, dict) or "ip" not in item or "port" not in item:
                continue
            available.add(item["ip"])
            ports_by_ip.setdefault(item["ip"], set()).add(item["port"])
        changed_ips, unchanged_ips, skipped_ips = [], [], []
        for ip in ips:
            ports = ports_by_ip.get(ip, set())
            if ip not in available or raw_port not in ports:
                skipped_ips.append(ip)
            elif any(port != raw_port for port in ports):
                changed_ips.append(ip)
            else:
                unchanged_ips.append(ip)
        changed = set(changed_ips)
        retained_results = [
            item for item in results
            if not (isinstance(item, dict) and item.get("ip") in changed and item.get("port") != raw_port)
        ]
        removed_ports = len(results) - len(retained_results)
        if changed:
            db.execute("UPDATE awd_scan_jobs SET results_json=? WHERE id=?",
                       (json.dumps(retained_results), job_id))
        db.commit()
    except (TypeError, ValueError, json.JSONDecodeError):
        db.rollback()
        return error_response("扫描结果格式无效", 500)
    return jsonify(id=job_id, port=raw_port, changed_ips=changed_ips,
                   unchanged_ips=unchanged_ips, skipped_ips=skipped_ips,
                   removed_ports=removed_ports, total_hosts=len(available),
                   message="已保存本次探活的端口剔除结果")


@app.get("/api/awd/scans/<job_id>/port-view")
@auth.auth_required
def scan_port_view(job_id):
    raw_port = request.args.get("port", "")
    if len(raw_port) > 5 or not raw_port.isascii() or not raw_port.isdecimal():
        return error_response("端口无效")
    port = int(raw_port)
    if not 1 <= port <= 65535:
        return error_response("端口无效")
    job = scan_db().execute(
        "SELECT status, results_json FROM awd_scan_jobs WHERE id=?", (job_id,)
    ).fetchone()
    if job is None:
        return error_response("扫描任务不存在", 404)
    if job["status"] in ACTIVE:
        return error_response("扫描结束后可查看完整结果", 409)
    hosts = {item["ip"] for item in json.loads(job["results_json"]) if item["port"] == port}
    return jsonify(hosts=sorted(hosts, key=ipaddress.IPv4Address))


@app.post("/api/awd/scans/<job_id>/cancel")
@auth.auth_required
def cancel_scan(job_id):
    db = scan_db()
    job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()
    if job is None: return error_response("扫描任务不存在", 404)
    if job["status"] in ACTIVE:
        db.execute("UPDATE awd_scan_jobs SET status='CANCELLING' WHERE id=?", (job_id,)); db.commit()
        if worker_alive(job):
            try: os.killpg(job["worker_pid"], signal.SIGTERM)
            except ProcessLookupError: pass
        else:
            db.execute("UPDATE awd_scan_jobs SET status='CANCELLED',finished_at=? WHERE id=?", (int(time.time()), job_id)); db.commit()
    return jsonify(snapshot(db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()))


@app.post("/api/awd/scans/<job_id>/import")
@auth.auth_required
def import_scan(job_id):
    db = scan_db()
    job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (job_id,)).fetchone()
    if job is None: return error_response("扫描任务不存在", 404)
    if job["status"] in ACTIVE: return error_response("扫描停止或完成后再导入目标")
    hosts, results = json.loads(job["hosts_json"]), json.loads(job["results_json"])
    with_ports = {item["ip"] for item in results}
    results += [{"ip": host, "port": 0} for host in hosts if host not in with_ports]
    added = 0
    for item in results:
        cur = db.execute("INSERT OR IGNORE INTO awd_targets(round_id,round_no,ip,port,category,source,created_at) VALUES (?,?,?,?,?,'fscan-1.8.4',?)",
            (job["round_id"], job["round_no"], item["ip"], item["port"], category_for_port(item["port"]), int(time.time())))
        added += cur.rowcount
    db.commit()
    return jsonify(added=added, total=len(results), round_id=job["round_id"], round_no=job["round_no"])
