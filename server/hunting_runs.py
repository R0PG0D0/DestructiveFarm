import json
import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from server import advisories, app


MAX_ASSET_COUNT = 10000
MAX_FOFA_QUERY = 2048
MAX_PLAN_SCRIPTS = 2000
SCRIPT_EXTENSIONS = {
    '.go', '.js', '.php', '.pl', '.py', '.rb', '.sh', '.ps1', '.py3',
}
_write_lock = Lock()


class InvalidRun(Exception):
    pass


def _directory():
    return Path(app.instance_path) / "hunting-runs"


def _run_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{24}", value):
        raise InvalidRun
    return value


def _path(run_id):
    run_id = _run_id(run_id)
    directory = _directory()
    path = directory / run_id / "run.json"
    if directory.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise InvalidRun
    return path


def _write(path, payload):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            prefix=".run-", delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(payload, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def create(cve_id, fofa_query, asset_count):
    cve_id = advisories.canonical_cve(cve_id)
    if not cve_id:
        raise InvalidRun
    fofa_query = str(fofa_query or "").strip()
    if len(fofa_query) > MAX_FOFA_QUERY:
        raise InvalidRun
    try:
        asset_count = int(asset_count)
    except (TypeError, ValueError):
        raise InvalidRun from None
    if not 1 <= asset_count <= MAX_ASSET_COUNT:
        raise InvalidRun

    run_id = secrets.token_hex(12)
    payload = {
        "id": run_id,
        "cve": cve_id,
        "fofa_query": fofa_query,
        "asset_count": asset_count,
        "status": "waiting_for_authorized_assets",
        "message": "任务已创建，等待导入你有权核查的资产清单。",
        "targets": [],
        "results": [],
    }
    with _write_lock:
        _write(_path(run_id), payload)
    return payload


def _script_files(repository):
    files = repository.get('files') if isinstance(repository, dict) else ()
    selected = []
    for item in files or ():
        relative = item.get('path') if isinstance(item, dict) else None
        if not isinstance(relative, str) or not relative or relative.startswith('/'):
            continue
        suffix = os.path.splitext(relative)[1].casefold()
        name = os.path.basename(relative).casefold()
        if suffix in SCRIPT_EXTENSIONS or name in {'makefile', 'dockerfile'}:
            selected.append(relative)
        if len(selected) >= MAX_PLAN_SCRIPTS:
            break
    return selected


def create_plan(cve_id, look_report, repository, assets):
    """Create a local, read-only Hunting plan.

    The plan records which local CVE files would need a human review against
    the last Look inventory.  It deliberately does not start a process,
    open a socket, or send a request to any asset.  This boundary is kept in
    the data model so a future evidence/AI step can analyse operator-provided
    logs without turning the web UI into an exploit runner.
    """
    cve_id = advisories.canonical_cve(cve_id)
    if not cve_id or not isinstance(look_report, dict):
        raise InvalidRun
    look_id = look_report.get('id')
    if not isinstance(look_id, str) or not re.fullmatch(r'[a-f0-9]{24}', look_id):
        raise InvalidRun
    if not isinstance(repository, dict) or repository.get('id') != cve_id:
        raise InvalidRun
    if not isinstance(assets, (list, tuple)) or len(assets) > MAX_ASSET_COUNT:
        raise InvalidRun

    targets = []
    for row in assets:
        if not isinstance(row, dict):
            continue
        # Copy only the normalized inventory fields.  Do not let arbitrary
        # request data become a command, URL, or process argument later.
        target = {
            field: str(row.get(field) or '未知').strip()[:512] or '未知'
            for field in ('IP 地址', '端口', '域名', 'URL', '网站标题', '协议', '操作系统', '国家及地区', '最后更新时间')
        }
        if not any(target[field] != '未知' for field in ('IP 地址', '域名', 'URL')):
            continue
        targets.append({
            'asset': target,
            'status': 'pending_manual_review',
            'result': '',
        })

    run_id = secrets.token_hex(12)
    payload = {
        'id': run_id,
        'cve': cve_id,
        'look_id': look_id,
        'look_query': str(look_report.get('fofa_query') or '')[:MAX_FOFA_QUERY],
        'repository': cve_id,
        'scripts': _script_files(repository),
        'status': 'dry_run_ready',
        'message': (
            '已生成只读核查计划；未连接目标、未执行仓库脚本，也未运行 AWD 批量利用。'
            '请在隔离且已授权的环境中人工核查，并导入脱敏日志供 AI 分析。'
        ),
        'execution_policy': 'manual_authorized_review_only',
        'targets': targets,
        'results': [],
        'ai': {
            'status': 'waiting_for_manual_evidence',
            'summary': '',
        },
    }
    with _write_lock:
        _write(_path(run_id), payload)
    return payload


def read(run_id):
    try:
        path = _path(run_id)
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, InvalidRun, json.JSONDecodeError):
        return None
    if payload.get("id") != run_id:
        return None
    return payload
