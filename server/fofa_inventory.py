"""FOFA asset inventory for the Hunting ``Look`` action.

The Look action is deliberately a passive, inventory-only workflow.  It asks
FOFA for the requested number of records, stores the unmodified response, then
produces small, portable CSV and Excel reports.  No target is contacted by
this module after FOFA returns a result.
"""

import base64
import csv
import json
import os
import re
import secrets
from copy import copy
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import pandas as pd
import requests

from server import app, tool_settings


FOFA_API_URL = 'https://fofa.info/api/v1/search/all'
FOFA_FIELDS = (
    'ip', 'port', 'domain', 'link', 'title', 'protocol', 'os', 'country',
    'lastupdatetime',
)
MAX_QUERY_LENGTH = 2048
MIN_ASSET_COUNT = 1
MAX_ASSET_COUNT = 10000
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
PREVIEW_LIMIT = 100
LOOK_ID = re.compile(r'^[a-f0-9]{24}$')
FILENAMES = ('fofa_raw.json', 'fofa_assets.csv', 'fofa_assets.xlsx', 'look.json')

HEADERS = (
    'IP 地址', '端口', '域名', 'URL', '网站标题', '协议', '操作系统',
    '国家及地区', '最后更新时间',
)

# This is kept with each report so a run remains auditable.  The actual export
# is deterministic and local (pandas/openpyxl); no model call is needed to
# format or invent asset data.
LOOK_PROMPT = """你是一名网络安全资产管理与 Python 数据分析助手。
请使用 FOFA API 完成已授权资产的查询、数据整理和 Excel 文件生成任务。

- 查询平台：FOFA。
- FOFA 查询语句：{fofa_query}
- 最大获取数量：{asset_count}

1. 保存原始查询结果。
   提取以下字段（以 API 实际支持和返回的字段为准）：

- IP 地址
- 端口
- 域名
- URL
- 网站标题
- 协议
- 操作系统
- 国家及地区
- 最后更新时间

对数据进行清洗、去重、分类和统计。无法确认的字段标记为“未知”。
使用 Python 的 pandas 和 openpyxl 库生成以下文件：
- fofa_raw.json：原始数据
- fofa_assets.csv：清洗后的数据
- fofa_assets.xlsx：Excel 资产管理表格

Excel 文件要求：中文表头、自动筛选、冻结首行、自动调整列宽、资产数量统计、技术栈分布统计。
最终汇报查询数量、成功获取数量、重复数量、有效记录数量、API 错误及文件保存路径。
如果 API 权限、查询额度或网络环境不满足要求，请明确说明，不得伪造执行结果。"""

_write_lock = Lock()


class LookError(Exception):
    """Base class for errors safe to show in the Hunting UI."""


class InvalidLook(LookError):
    pass


class ConfigurationError(LookError):
    pass


class ApiError(LookError):
    pass


def _directory():
    return Path(app.instance_path) / 'hunting-look'


def _validate_id(value):
    return isinstance(value, str) and LOOK_ID.fullmatch(value) is not None


def _look_directory(look_id):
    if not _validate_id(look_id):
        raise ValueError('Invalid Look ID')
    root = _directory()
    folder = root / look_id
    if root.is_symlink() or folder.is_symlink():
        raise OSError('Look report directory must be local')
    return folder


def _atomic_json(path, value):
    with NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=path.parent, prefix='.look-', delete=False,
    ) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
            output.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _text(value):
    if value is None:
        return '未知'
    if isinstance(value, (list, tuple, set)):
        value = ', '.join(str(item) for item in value if item not in (None, ''))
    value = str(value).strip()
    return value or '未知'


def _row_values(row):
    """Map an FOFA result row to the nine report columns.

    FOFA normally returns a list in the order requested by ``fields``.  A few
    deployments return a mapping, so accepting both forms keeps the exporter
    useful with compatible gateways and test fixtures.
    """
    if isinstance(row, dict):
        values = [row.get(field) for field in FOFA_FIELDS]
    elif isinstance(row, (list, tuple)):
        values = list(row[:len(FOFA_FIELDS)])
        values.extend([None] * (len(FOFA_FIELDS) - len(values)))
    else:
        values = []
    item = dict(zip(FOFA_FIELDS, values))
    # Some FOFA-compatible APIs call the URL field host or url.  Prefer the
    # requested link and gracefully fall back when only host/url is present.
    url = item.get('link')
    if url in (None, '') and isinstance(row, dict):
        url = row.get('url') or row.get('host')
    return {
        'IP 地址': _text(item.get('ip')),
        '端口': _text(item.get('port')),
        '域名': _text(item.get('domain')),
        'URL': _text(url),
        '网站标题': _text(item.get('title')),
        '协议': _text(item.get('protocol')),
        '操作系统': _text(item.get('os')),
        '国家及地区': _text(item.get('country')),
        '最后更新时间': _text(item.get('lastupdatetime')),
    }


def _deduplicate(rows):
    unique = []
    seen = set()
    for row in rows:
        key = tuple(row[column] for column in HEADERS)
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique


def _is_valid(row):
    return any(row[field] != '未知' for field in ('IP 地址', '域名', 'URL'))


def _format_excel(excel_path, data_frame, tech_frame, stats_frame):
    with pd.ExcelWriter(excel_path, engine='openpyxl') as writer:
        data_frame.to_excel(writer, sheet_name='资产清单', index=False)
        tech_frame.to_excel(writer, sheet_name='技术栈统计', index=False)
        stats_frame.to_excel(writer, sheet_name='统计', index=False)
        workbook = writer.book
        header_fill = '0B8F83'
        for sheet in workbook.worksheets:
            sheet.freeze_panes = 'A2'
            if sheet.max_row and sheet.max_column:
                sheet.auto_filter.ref = sheet.dimensions
            for cell in sheet[1]:
                font = copy(cell.font)
                font.bold = True
                font.color = 'FFFFFF'
                cell.font = font
                fill = copy(cell.fill)
                fill.fill_type = 'solid'
                fill.fgColor = header_fill
                cell.fill = fill
            for column_cells in sheet.columns:
                letter = column_cells[0].column_letter
                width = max(len(str(cell.value or '')) for cell in column_cells) + 2
                sheet.column_dimensions[letter].width = min(max(width, 10), 60)


def _parse_inputs(fofa_query, asset_count):
    query = str(fofa_query or '').strip()
    if not query or len(query) > MAX_QUERY_LENGTH:
        raise InvalidLook('请填写有效的 FOFA 语句。')
    try:
        count = int(str(asset_count).strip())
    except (TypeError, ValueError):
        raise InvalidLook('请填写有效的资产条数（1-10000）。') from None
    if not MIN_ASSET_COUNT <= count <= MAX_ASSET_COUNT:
        raise InvalidLook('请填写有效的资产条数（1-10000）。')
    return query, count


def check_account(api_key):
    """Verify authentication without searching or saving account data."""
    try:
        response = requests.get(
            'https://fofa.info/api/v1/info/my', params={'key': api_key},
            timeout=(4, 10), allow_redirects=False,
        )
        if response.status_code in (401, 403):
            raise ApiError('FOFA 认证失败，请检查 Key 和账号权限。')
        if response.status_code == 429:
            raise ApiError('FOFA 请求过于频繁，请稍后重试。')
        if response.status_code != 200:
            raise ApiError(f'FOFA 服务返回 HTTP {response.status_code}。')
        payload = response.json()
    except requests.Timeout:
        raise ApiError('连接 FOFA 超时，请稍后重试。') from None
    except ValueError:
        raise ApiError('FOFA 未返回有效的账号信息。') from None
    except requests.RequestException:
        raise ApiError('无法连接 FOFA，请检查网络。') from None
    if not isinstance(payload, dict) or not isinstance(payload.get('error'), bool):
        raise ApiError('FOFA 未返回有效的账号信息。')
    if payload['error']:
        raise ApiError('FOFA 账号验证失败，请检查 Key 和账号权限。')
    if not any(field in payload for field in ('email', 'username', 'isvip', 'vip_level', 'user_id')):
        raise ApiError('FOFA 响应中缺少账号信息。')


def _request(query, count, api_key):
    encoded = base64.b64encode(query.encode('utf-8')).decode('ascii')
    params = {
        'key': api_key,
        'qbase64': encoded,
        'fields': ','.join(FOFA_FIELDS),
        'size': count,
        'page': 1,
        'full': 'false',
        'r_type': 'json',
    }
    try:
        response = requests.get(
            FOFA_API_URL, params=params, timeout=(8, 45), allow_redirects=False,
        )
        if response.status_code in (401, 403):
            raise ApiError('FOFA API 权限验证失败，请检查 Key。')
        if response.status_code == 429:
            raise ApiError('FOFA API 已达到频率或额度限制，请稍后重试。')
        if response.status_code != 200:
            raise ApiError(f'FOFA API 请求失败（HTTP {response.status_code}）。')
        payload_bytes = response.content
        if len(payload_bytes) > MAX_RESPONSE_BYTES:
            raise ApiError('FOFA 返回结果超过本地保存上限。')
        try:
            payload = response.json()
        except (TypeError, ValueError):
            raise ApiError('FOFA 返回了无法解析的 JSON。') from None
    except ApiError:
        raise
    except requests.RequestException as exc:
        # Do not expose the request URL: requests may include the API key in
        # its exception text when query parameters are rendered.
        app.logger.warning('FOFA inventory request failed (%s)', type(exc).__name__)
        raise ApiError('FOFA API 网络请求失败，请检查网络连接。') from None
    if not isinstance(payload, dict):
        raise ApiError('FOFA 返回格式无效。')
    if payload.get('error'):
        message = str(payload.get('errmsg') or payload.get('message') or '').strip()
        # API error text is provider-controlled; never display a possible key.
        message = message.replace(api_key, '[已隐藏]')
        if len(message) > 160:
            message = message[:160]
        raise ApiError(f'FOFA API 返回错误：{message or "未知错误"}')
    results = payload.get('results')
    if not isinstance(results, list):
        raise ApiError('FOFA 返回结果缺少 results 数组。')
    # The unmodified response becomes a downloadable file. Reject echoed credentials.
    if api_key.encode() in payload_bytes:
        raise ApiError('FOFA 响应包含认证信息，未保存报告。')
    return payload, results


def run(fofa_query, asset_count):
    """Run one passive FOFA inventory and return a report descriptor."""
    query, count = _parse_inputs(fofa_query, asset_count)
    try:
        api_key = tool_settings.load().effective_fofa_key
    except tool_settings.StorageError as exc:
        raise ConfigurationError(str(exc)) from None
    if not api_key:
        raise ConfigurationError('请先在设置中保存 FOFA API Key，或配置环境变量 FOFA_API_KEY。')

    payload, raw_rows = _request(query, count, api_key)
    normalized = [_row_values(row) for row in raw_rows]
    unique_rows = _deduplicate(normalized)
    valid_rows = [row for row in unique_rows if _is_valid(row)]
    duplicate_count = max(0, len(normalized) - len(unique_rows))
    api_returned_count = len(raw_rows)

    look_id = secrets.token_hex(12)
    folder = _look_directory(look_id)
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    if folder.is_symlink():
        raise OSError('Look report directory must be local')

    raw_path = folder / 'fofa_raw.json'
    csv_path = folder / 'fofa_assets.csv'
    excel_path = folder / 'fofa_assets.xlsx'
    metadata_path = folder / 'look.json'
    # Persist the provider response before any local formatting step.  This
    # keeps the original evidence available even if an Excel writer fails.
    _atomic_json(raw_path, payload)
    data_frame = pd.DataFrame(valid_rows, columns=HEADERS)
    if data_frame.empty:
        # Keep the requested Chinese columns even when the query has no hits.
        data_frame = pd.DataFrame(columns=HEADERS)
    data_frame.to_csv(csv_path, index=False, encoding='utf-8-sig')

    if valid_rows:
        tech_series = data_frame.apply(
            lambda row: f"{row['协议']} / {row['操作系统']}" if row['协议'] != '未知' or row['操作系统'] != '未知' else '未知',
            axis=1,
        )
        tech_frame = (
            tech_series.value_counts()
            .rename_axis('技术栈')
            .reset_index(name='资产数量')
        )
    else:
        tech_frame = pd.DataFrame(columns=['技术栈', '资产数量'])
    stats = [
        ('查询数量', count),
        ('成功获取数量', api_returned_count),
        ('重复数量', duplicate_count),
        ('有效记录数量', len(valid_rows)),
        ('API 错误', '无'),
    ]
    stats_frame = pd.DataFrame(stats, columns=['统计项', '值'])
    _format_excel(excel_path, data_frame, tech_frame, stats_frame)

    report = {
        'id': look_id,
        'fofa_query': query,
        'requested_count': count,
        'api_returned_count': api_returned_count,
        'duplicate_count': duplicate_count,
        'valid_count': len(valid_rows),
        'api_error': '',
        'files': {name: str(folder / name) for name in ('fofa_raw.json', 'fofa_assets.csv', 'fofa_assets.xlsx')},
        'prompt': LOOK_PROMPT.format(fofa_query=query, asset_count=count),
        'preview': valid_rows[:PREVIEW_LIMIT],
    }
    with _write_lock:
        _atomic_json(metadata_path, report)
    return report


def read(look_id):
    if not _validate_id(look_id):
        return None
    folder = _look_directory(look_id)
    path = folder / 'look.json'
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with path.open(encoding='utf-8') as stream:
            report = json.load(stream)
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) and report.get('id') == look_id else None


def latest_report():
    """Return the newest completed Look report, if one exists."""
    root = _directory()
    if root.is_symlink() or not root.is_dir():
        return None
    newest = None
    try:
        folders = root.iterdir()
        for folder in folders:
            if folder.is_symlink() or not folder.is_dir() or not _validate_id(folder.name):
                continue
            metadata = folder / 'look.json'
            if metadata.is_symlink() or not metadata.is_file():
                continue
            try:
                stamp = metadata.stat().st_mtime_ns
            except OSError:
                continue
            if newest is None or stamp > newest[0]:
                newest = (stamp, folder.name)
    except OSError:
        return None
    return read(newest[1]) if newest else None


def list_reports(limit=50):
    """Return completed local Look reports for the Hunting selector.

    Only report metadata is returned; the CSV/XLSX contents remain behind the
    existing per-report download routes.  The list is local and read-only.
    """
    root = _directory()
    if root.is_symlink() or not root.is_dir():
        return []
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 50
    entries = []
    try:
        folders = root.iterdir()
        for folder in folders:
            if folder.is_symlink() or not folder.is_dir() or not _validate_id(folder.name):
                continue
            metadata = folder / 'look.json'
            csv_path = folder / 'fofa_assets.csv'
            if metadata.is_symlink() or csv_path.is_symlink() or not metadata.is_file() or not csv_path.is_file():
                continue
            try:
                stamp = metadata.stat().st_mtime
            except OSError:
                continue
            report = read(folder.name)
            if not report:
                continue
            entries.append({
                'id': report['id'],
                'fofa_query': str(report.get('fofa_query') or ''),
                'requested_count': report.get('requested_count', 0),
                'valid_count': report.get('valid_count', 0),
                'api_returned_count': report.get('api_returned_count', 0),
                'created_at': stamp,
            })
    except OSError:
        return []
    entries.sort(key=lambda item: item['created_at'], reverse=True)
    return entries[:limit]


def latest_file_path(filename):
    report = latest_report()
    if report is None:
        return None
    return file_path(report['id'], filename)


def load_assets(look_id=None, limit=MAX_ASSET_COUNT):
    """Load the local, normalized asset rows from a completed Look report.

    This helper intentionally reads the CSV written by :func:`run` instead of
    contacting FOFA again.  It is used by the Hunting dry-run planner so a
    plan can be built from the operator's last inventory without making any
    request to the returned targets.
    """
    report = read(look_id) if look_id else latest_report()
    if report is None:
        return None, []
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = MAX_ASSET_COUNT
    limit = max(0, min(limit, MAX_ASSET_COUNT))
    path = file_path(report.get('id'), 'fofa_assets.csv')
    if path is None or limit == 0:
        return report, []
    rows = []
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            for raw in reader:
                if len(rows) >= limit:
                    break
                row = {
                    field: _text(raw.get(field))
                    for field in HEADERS
                }
                # Rows in our own CSV are already normalized, but keep the
                # planner defensive if an operator replaces a local report.
                if not _is_valid(row):
                    continue
                rows.append(row)
    except (OSError, UnicodeError, csv.Error):
        app.logger.warning('Could not read local FOFA asset report', exc_info=True)
        return report, []
    return report, rows


def file_path(look_id, filename):
    if not _validate_id(look_id) or filename not in FILENAMES[:-1]:
        return None
    folder = _look_directory(look_id)
    path = folder / filename
    if path.is_symlink() or not path.is_file():
        return None
    return path
