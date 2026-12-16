import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from server import advisories, app


FIELD_LIMITS = {
    'affected_conditions': 4096,
    'review_notes': 8192,
    'fofa_note': 2048,
}
_write_lock = Lock()


class NotesChanged(Exception):
    pass


def folder_id(value):
    cve_id = advisories.canonical_cve(value)
    return cve_id if cve_id and len(cve_id) <= 128 else None


def _directory():
    return Path(app.instance_path) / 'hunting-cves'


def _notes_path(cve_id, filename='notes.json'):
    if folder_id(cve_id) != cve_id:
        raise ValueError('Invalid CVE folder name')
    folder = _directory() / cve_id
    path = folder / filename
    if _directory().is_symlink() or folder.is_symlink() or path.is_symlink():
        raise OSError('CVE notes must be local files')
    return path


def _read_notes(path):
    try:
        contents = path.read_bytes()
    except FileNotFoundError:
        return {}, ''
    return json.loads(contents), hashlib.sha256(contents).hexdigest()


def get_case(cve_id, advisory):
    stored, version = _read_notes(_notes_path(cve_id))
    notes = {field: stored.get(field, '') for field in FIELD_LIMITS}
    if 'affected_conditions' not in stored and advisory:
        notes['affected_conditions'] = advisory.get('affected_conditions', '')
    return {'id': cve_id, 'advisory': advisory, 'notes': notes, 'version': version}


def list_cases(query):
    records = advisories.search(query) if query else advisories.local_records()
    by_cve = {}
    other_advisories = []
    for advisory in records:
        ids = [cve_id for value in (advisory['id'], *advisory['cves'].split())
               if (cve_id := folder_id(value))]
        for cve_id in ids:
            by_cve.setdefault(cve_id, advisory)
        if not ids:
            other_advisories.append(advisory)

    if query:
        cve_id = folder_id(query)
        if cve_id:
            by_cve.setdefault(cve_id, None)
    else:
        for path in sorted(_directory().glob('CVE-*/notes.json')):
            cve_id = path.parent.name
            if folder_id(cve_id) == cve_id:
                by_cve.setdefault(cve_id, None)

    return [get_case(cve_id, record) for cve_id, record in by_cve.items()], other_advisories


def save_notes(cve_id, notes, version):
    _save_record(_notes_path(cve_id), notes, version)


def repository_details(cve_id):
    return _read_notes(_notes_path(cve_id, 'repository.json'))


def save_repository_details(cve_id, details, version):
    _save_record(_notes_path(cve_id, 'repository.json'), details, version)


def _save_record(path, notes, version):
    with _write_lock:
        _, current_version = _read_notes(path)
        if version != current_version:
            raise NotesChanged
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                prefix='.notes-', delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump(notes, output, ensure_ascii=False, indent=2)
                output.write('\n')
                output.close()
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
