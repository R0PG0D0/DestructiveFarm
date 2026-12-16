"""Shared credentials for the web tools, kept out of the public server config."""

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from cryptography.fernet import Fernet, InvalidToken

from server import agent_check, app


_write_lock = Lock()


class StorageError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    base_url: str = agent_check.DEFAULT_BASE_URL
    model: str = agent_check.DEFAULT_MODEL
    agent_key: str = field(default='', repr=False)
    fofa_key: str = field(default='', repr=False)

    def agent_key_for(self, base_url):
        if self.agent_key and base_url != self.base_url:
            raise agent_check.AgentCheckError('切换 Base URL 时请重新填写 Agent API Key。')
        return self.agent_key

    @property
    def effective_fofa_key(self):
        return self.fofa_key or os.environ.get('FOFA_API_KEY', '').strip()


def _paths():
    directory = Path(app.instance_path) / 'tool-settings'
    data = directory / 'settings.enc'
    key = directory / 'local.key'
    if any(path.is_symlink() for path in (directory, data, key)):
        raise StorageError('接口设置目录和文件不能使用符号链接。')
    return data, key


def load():
    data, key = _paths()
    try:
        try:
            token = data.read_bytes()
        except FileNotFoundError:
            urls = agent_check.provider_urls()
            return Settings(base_url=urls[0] if urls else agent_check.DEFAULT_BASE_URL)
        raw = Fernet(key.read_bytes()).decrypt(token)
        return Settings(**json.loads(raw))
    except (OSError, InvalidToken, ValueError, TypeError):
        raise StorageError('无法读取接口设置，请检查本地配置文件和加密密钥。') from None


def _store(settings):
    data, key = _paths()
    try:
        data.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not key.exists():
            # Never replace another process's encryption key on first save.
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as output:
                output.write(Fernet.generate_key())
        token = Fernet(key.read_bytes()).encrypt(json.dumps(asdict(settings)).encode())
        with NamedTemporaryFile(dir=data.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(token)
                output.flush()
                os.fsync(output.fileno())
                output.close()
                os.replace(temporary, data)
            finally:
                temporary.unlink(missing_ok=True)
    except (OSError, ValueError):
        raise StorageError('无法保存接口设置，请检查本地目录权限和加密密钥。') from None


def submitted_key(form, name, label):
    value = form.get(name, '').strip()
    if value and form.get('clear_' + name):
        raise ValueError(f'不能同时填写和清除 {label} API Key。')
    if value and not agent_check.valid_key(value):
        raise ValueError(f'请输入有效格式的 {label} API Key。')
    return value


def save(form, *, expected_agent=None):
    """Validate both tools before writing. Empty password fields retain old keys."""
    agent_key = submitted_key(form, 'agent_key', 'Agent')
    fofa_key = submitted_key(form, 'fofa_key', 'FOFA')
    with _write_lock:
        current = load()
        if expected_agent is not None and (
            current.base_url != expected_agent.base_url or current.model != expected_agent.model
            or current.agent_key != expected_agent.agent_key
        ):
            raise ValueError('Agent 设置已更改，请刷新后重试。')
        base_url = form.get('base_url', current.base_url).strip().rstrip('/')
        model = form.get('model', current.model).strip()
        # Removing a provider from the allowlist must not block FOFA-only edits.
        if agent_key or base_url != current.base_url or model != current.model:
            agent_check.validate_provider(base_url, model, agent_check.provider_urls())
        if not agent_key and not form.get('clear_agent_key'):
            agent_key = current.agent_key_for(base_url)
        if not fofa_key and not form.get('clear_fofa_key'):
            fofa_key = current.fofa_key
        _store(Settings(base_url, model, agent_key, fofa_key))
