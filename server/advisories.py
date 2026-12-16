import json
import os
import re
import sqlite3
import tarfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from unicodedata import normalize

import requests

from server import app


REPOSITORY = 'https://github.com/github/advisory-database'
ARCHIVE = 'https://codeload.github.com/github/advisory-database/tar.gz/refs/heads/main'
LOCAL_RECORDS = Path(__file__).with_name('advisory_records')
GHSA_ID = re.compile(r'GHSA-(?:[0-9a-z]{4}-){2}[0-9a-z]{4}')
CVE_ID = re.compile(r'CVE-[0-9]{4}-[0-9]{4,}')
SEVERITIES = {'LOW', 'MODERATE', 'HIGH', 'CRITICAL'}
MAX_ARCHIVE_BYTES = 384 * 1024 * 1024
MAX_EXPANDED_BYTES = 3 * 1024 * 1024 * 1024
MAX_RECORD_BYTES = 1024 * 1024
MAX_QUERY_LENGTH = 1024

_job_lock = Lock()
_job_state = 'idle'


def _index_path():
    return Path(app.instance_path) / 'hunting-advisories.sqlite'


def _exact_key(value):
    return ' '.join(normalize('NFKC', value).split()).casefold()


def canonical_cve(value):
    if not isinstance(value, str):
        return None
    candidate = value.strip().upper()
    return candidate if CVE_ID.fullmatch(candidate) else None


def local_records():
    paths = {path.stem: path for path in LOCAL_RECORDS.glob('CVE-*.json')}
    paths.update(
        (path.parent.name, path) for path in LOCAL_RECORDS.glob('CVE-*/advisory.json')
    )
    for cve_id, path in sorted(paths.items()):
        if canonical_cve(cve_id) != cve_id:
            continue
        with path.open(encoding='utf-8') as record:
            data = json.load(record)
        yield {
            'id': cve_id,
            'title': data['title'],
            'aliases': data.get('aliases', []),
            'cves': '',
            'severity': data['severity'],
            'source_url': data['source_url'],
            'affected_conditions': data.get('affected_conditions', ''),
        }


def _record(data):
    advisory_id = data.get('id')
    if not isinstance(advisory_id, str) or not GHSA_ID.fullmatch(advisory_id):
        raise ValueError('Invalid GitHub advisory ID')
    if data.get('withdrawn'):
        return None
    title = data.get('summary')
    title = title.strip() if isinstance(title, str) and title.strip() else advisory_id
    aliases = sorted(
        {canonical for value in (data.get('aliases') or []) if (canonical := canonical_cve(value))}
    )
    severity = (data.get('database_specific') or {}).get('severity')
    if severity not in SEVERITIES:
        severity = ''
    keys = {_exact_key(value) for value in (advisory_id, title, *aliases)}
    return (advisory_id, title, ' '.join(aliases), severity), keys


def _download(destination):
    deadline = time.monotonic() + 240
    size = 0
    with requests.get(ARCHIVE, stream=True, timeout=(8, 25), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f'GitHub archive HTTP {response.status_code}')
        with destination.open('wb') as archive:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES or time.monotonic() > deadline:
                    raise ValueError('GitHub archive exceeds import limits')
                archive.write(chunk)


def _build_index(archive_path, target_path):
    with closing(sqlite3.connect(target_path)) as db, tarfile.open(archive_path, 'r|gz') as archive:
        db.executescript("""
            CREATE TABLE advisories (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, cves TEXT NOT NULL, severity TEXT NOT NULL
            );
            CREATE TABLE lookup (
                key TEXT NOT NULL, advisory_id TEXT NOT NULL, PRIMARY KEY (key, advisory_id)
            ) WITHOUT ROWID;
            CREATE TABLE snapshot (count INTEGER NOT NULL, imported_at TEXT NOT NULL);
        """)
        expanded_bytes = 0
        count = 0
        with db:
            for member in archive:
                expanded_bytes += member.size
                if expanded_bytes > MAX_EXPANDED_BYTES:
                    raise ValueError('Expanded GitHub archive exceeds import limit')
                parts = Path(member.name).parts
                if (
                    not member.isfile()
                    or len(parts) != 7
                    or parts[1:3] != ('advisories', 'github-reviewed')
                    or not GHSA_ID.fullmatch(parts[5])
                    or parts[6] != f'{parts[5]}.json'
                ):
                    continue
                if member.size > MAX_RECORD_BYTES:
                    raise ValueError('Advisory record exceeds import limit')
                with archive.extractfile(member) as advisory:
                    item = _record(json.load(advisory))
                if item is None:
                    continue
                row, keys = item
                if row[0] != parts[5]:
                    raise ValueError('Advisory ID does not match its filename')
                db.execute('INSERT INTO advisories VALUES (?, ?, ?, ?)', row)
                db.executemany('INSERT INTO lookup VALUES (?, ?)', ((key, row[0]) for key in keys))
                count += 1
            if not count:
                raise ValueError('No reviewed advisories found')
            db.execute('INSERT INTO snapshot VALUES (?, ?)', (
                count, datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
            ))


def _import_snapshot():
    global _job_state
    state = 'failed'
    try:
        final = _index_path()
        final.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='hunting-import-', dir=final.parent) as directory:
            archive_file = Path(directory) / 'advisories.tar.gz'
            index_file = Path(directory) / 'advisories.sqlite'
            _download(archive_file)
            _build_index(archive_file, index_file)
            os.replace(index_file, final)
        state = 'complete'
    except Exception:
        app.logger.exception('Hunting advisory import failed')
    finally:
        with _job_lock:
            _job_state = state


def start_import(repo_input):
    global _job_state
    repo = repo_input.strip().removeprefix('git clone ').strip().rstrip('/').removesuffix('.git')
    if repo != REPOSITORY:
        return False
    with _job_lock:
        if _job_state != 'running':
            _job_state = 'running'
            Thread(target=_import_snapshot, name='hunting-advisories', daemon=True).start()
    return True


def _read_index(query, args=()):
    path = _index_path()
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(query, args)]


def import_status():
    with _job_lock:
        state = _job_state
        rows = _read_index('SELECT count, imported_at FROM snapshot')
    snapshot = rows[0] if rows else {'count': 0, 'imported_at': ''}
    return {'state': state, **snapshot}


def search(query):
    if not query or len(query) > MAX_QUERY_LENGTH:
        return []
    key = _exact_key(query)
    indexed = _read_index("""
        SELECT a.id, a.title, a.cves, a.severity
        FROM lookup k JOIN advisories a ON a.id = k.advisory_id
        WHERE k.key = ? ORDER BY a.id
    """, (key,))
    for record in indexed:
        record['source_url'] = f"https://github.com/advisories/{record['id']}"
    local = [
        record for record in local_records()
        if key in {_exact_key(value) for value in (record['id'], record['title'], *record['aliases'])}
    ]
    return [*local, *indexed]
