"""Independent, cancellable supervisor for one pinned fscan subprocess."""
import argparse
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import time

from fscan_common import command, parse_results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--parent-pid", type=int, required=True)
    args = parser.parse_args()
    database = Path(args.database).resolve()
    db = sqlite3.connect(str(database), timeout=15)
    db.row_factory = sqlite3.Row
    job = db.execute("SELECT * FROM awd_scan_jobs WHERE id=?", (args.job,)).fetchone()
    if job is None: return
    if job["status"] == "CANCELLING":
        db.execute("UPDATE awd_scan_jobs SET status='CANCELLED',finished_at=? WHERE id=?", (int(time.time()), args.job))
        db.commit(); db.close(); return
    if job["status"] != "QUEUED": return
    run_dir = database.parent / "scan_runs" / job["id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    parent = args.parent_pid
    stop = {"requested": False}
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.update(requested=True))
    process = None
    status, error, code = "FAILED", "", None
    started = time.monotonic()
    try:
        if os.getppid() != parent:
            raise RuntimeError("Web 服务已停止，取消扫描启动")
        argv = command(job["cidr"], run_dir/"result.txt", job["ports"])
        with (run_dir/"console.log").open("wb") as log:
            db.execute("UPDATE awd_scan_jobs SET status='RUNNING',worker_pid=?,started_at=? WHERE id=?",
                       (os.getpid(), int(time.time()), job["id"]))
            db.commit()
            process = subprocess.Popen(argv, cwd=run_dir, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            while True:
                row = db.execute("SELECT status FROM awd_scan_jobs WHERE id=?", (job["id"],)).fetchone()
                if stop["requested"] or row[0] == "CANCELLING":
                    status = "CANCELLED"; break
                if os.getppid() != parent:
                    status, error = "INTERRUPTED", "Web 服务已停止，扫描同步停止"; break
                if time.monotonic()-started > 1800:
                    status, error = "TIMED_OUT", "扫描达到 30 分钟上限，保留已有结果"; break
                if sum(p.stat().st_size for p in run_dir.iterdir() if p.is_file()) > 32*1024*1024:
                    status, error = "FAILED", "扫描日志达到容量上限，保留已有结果"; break
                code = process.poll()
                if code is not None:
                    status = "COMPLETED" if code == 0 else "FAILED"
                    if code: error = f"fscan 退出码 {code}"
                    break
                time.sleep(.3)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        if process and process.poll() is None:
            process.terminate()
            try: process.wait(timeout=3)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
        if process: code = process.returncode
        text = "\n".join(p.read_text(errors="replace")[:32*1024*1024] for p in (run_dir/"console.log", run_dir/"result.txt") if p.exists())
        hosts, ports = parse_results(text, job["cidr"], job["ports"])
        db.execute("UPDATE awd_scan_jobs SET status=?,finished_at=?,return_code=?,error=?,hosts_json=?,results_json=? WHERE id=?",
                   (status, int(time.time()), code, error, json.dumps(hosts), json.dumps(ports), job["id"]))
        db.commit(); db.close()


if __name__ == "__main__": main()
