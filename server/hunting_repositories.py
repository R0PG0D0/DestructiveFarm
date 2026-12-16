"""Local Hunting repository browser and UTF-8 documentation editor."""

import hashlib
import os
import re
import shlex
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import unquote, urlparse

from server import advisories, app


ROOT_NAME = 'hunting-repos'
MAX_QUERY_LENGTH = 128
MAX_REPOSITORIES = 500
MAX_FILES_PER_REPOSITORY = 10000
MAX_FILE_BYTES = 512 * 1024
MAX_PREVIEW_BYTES = 128 * 1024
MAX_COMMAND_LENGTH = 2048
MAX_COMMAND_OUTPUT = 8192
COMMAND_TIMEOUT = 300
CVE_FOLDER = re.compile(r'^CVE-[0-9]{4}-[0-9]{4,}$')


class RepositoryError(Exception):
    pass


def _command_output(completed):
    output = (completed.stdout or '') + (completed.stderr or '')
    if len(output) > MAX_COMMAND_OUTPUT:
        return output[:MAX_COMMAND_OUTPUT] + '\n…（输出已截断）'
    return output


def _github_url(value):
    parsed = urlparse(value)
    return (
        parsed.scheme == 'https'
        and parsed.hostname in {'github.com', 'www.github.com'}
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
        and parsed.path not in ('', '/')
    )


def _cve_from_url(value):
    path = unquote(urlparse(value).path).upper()
    matches = re.findall(r'CVE-[0-9]{4}-[0-9]{4,}', path)
    return matches[-1] if matches else None


def _destination(value, root):
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved_root = root.resolve()
        resolved = candidate.resolve(strict=False)
    except OSError:
        raise RepositoryError('仓库目录路径无法解析。') from None
    if resolved.parent != resolved_root:
        raise RepositoryError('仓库必须直接放在 hunting-repos 目录下。')
    repo_id = _canonical_folder(resolved.name)
    if repo_id != resolved.name:
        raise RepositoryError('仓库目录必须按 CVE-YYYY-NNNN 命名。')
    if candidate.exists() and candidate.is_symlink():
        raise RepositoryError('仓库目录不能是符号链接。')
    return resolved, repo_id


def run_command(command):
    """Run the small, explicit git command subset used by the terminal.

    Arbitrary shell syntax is intentionally rejected. This keeps the terminal
    useful for cloning/updating a repository without turning a web form into
    an unrestricted command execution endpoint.
    """
    command = str(command or '').strip()
    if not command or len(command) > MAX_COMMAND_LENGTH:
        raise RepositoryError('请输入一条 git clone 或 git pull --ff-only 命令。')
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        raise RepositoryError('命令引号格式无效。') from None
    if not argv or argv[0] != 'git' or any(token in {'&&', ';', '|', '>', '>>', '<'} for token in argv):
        raise RepositoryError('只允许 git clone 或 git pull --ff-only 命令。')
    root = root_path()
    if len(argv) >= 2 and argv[1] == 'clone':
        # Keep clone options deliberately narrow. An explicit destination is
        # preferred; when omitted, the CVE is derived from the GitHub URL.
        options = []
        index = 2
        while index < len(argv) and argv[index].startswith('-'):
            option = argv[index]
            if option == '--single-branch':
                options.append(option)
                index += 1
                continue
            if option in {'--depth', '--branch'} and index + 1 < len(argv):
                value = argv[index + 1]
                if option == '--depth' and (not value.isdigit() or int(value) < 1):
                    raise RepositoryError('--depth 必须是正整数。')
                if option == '--branch' and (not value or value.startswith('-')):
                    raise RepositoryError('--branch 参数无效。')
                options.extend([option, value])
                index += 2
                continue
            raise RepositoryError('不支持该 git clone 选项。')
        if len(argv) - index not in (1, 2):
            raise RepositoryError('git clone 必须包含 GitHub 地址，可选 CVE 目标目录。')
        url = argv[index]
        destination = argv[index + 1] if len(argv) - index == 2 else _cve_from_url(url)
        if not _github_url(url):
            raise RepositoryError('仓库地址必须是没有内嵌凭据的 HTTPS GitHub 地址。')
        if not destination:
            raise RepositoryError('无法从仓库地址识别 CVE，请显式填写 CVE-YYYY-NNNN 目标目录。')
        target, repo_id = _destination(destination, root)
        if target.exists():
            raise RepositoryError(f'{repo_id} 目录已存在，请使用 git -C 该目录 pull --ff-only。')
        argv = ['git', 'clone', *options, url, str(target)]
        action = f'已拉取 {repo_id}'
    elif len(argv) >= 5 and argv[1] == '-C' and argv[-2:] == ['pull', '--ff-only']:
        target, repo_id = _destination(argv[2], root)
        if not target.is_dir() or not (target / '.git').is_dir():
            raise RepositoryError(f'{repo_id} 不是可更新的 Git 仓库。')
        argv = ['git', '-c', 'core.hooksPath=/dev/null', '-C', str(target), 'pull', '--ff-only']
        action = f'已更新 {repo_id}'
    else:
        raise RepositoryError('只允许 git clone 或 git -C <CVE目录> pull --ff-only。')

    try:
        completed = subprocess.run(
            argv,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=COMMAND_TIMEOUT,
            check=False,
            shell=False,
            env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'},
        )
    except subprocess.TimeoutExpired:
        raise RepositoryError('git 命令超过 5 分钟仍未完成，已停止。') from None
    except OSError:
        raise RepositoryError('无法启动 git，请确认 Ubuntu 宿主机已安装 git。') from None
    output = _command_output(completed)
    if completed.returncode != 0:
        raise RepositoryError(f'git 命令失败（退出码 {completed.returncode}）。\n{output}'.strip())
    return {'ok': True, 'repo_id': repo_id, 'message': action, 'output': output}


def _root():
    return Path(app.instance_path) / ROOT_NAME


def root_path():
    """Return the operator-facing clone directory, creating it if needed."""
    root = _root()
    if root.is_symlink():
        raise RepositoryError('漏洞仓库目录不能是符号链接。')
    try:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
    except OSError:
        raise RepositoryError('无法创建或访问漏洞仓库目录。') from None
    return root


def root_location():
    """Return the clone directory path without creating or opening it."""
    return _root()


def _canonical_folder(value):
    if not isinstance(value, str):
        return None
    candidate = value.strip().upper()
    if not CVE_FOLDER.fullmatch(candidate):
        return None
    return advisories.canonical_cve(candidate)


def _repo_path(repo_id):
    canonical = _canonical_folder(repo_id)
    if canonical != repo_id:
        return None
    root = root_path()
    path = root / canonical
    if path.is_symlink() or not path.is_dir():
        return None
    return path


def _relative_file(repo_path, relative_path):
    if not isinstance(relative_path, str) or not relative_path:
        return None
    candidate = Path(relative_path)
    if candidate.is_absolute() or any(part == '..' or part.lower() == '.git' for part in candidate.parts):
        return None
    path = repo_path
    for part in candidate.parts:
        path = path / part
        if path.is_symlink():
            return None
    if not path.is_file():
        return None
    return path


def _iter_files(repo_path):
    count = 0
    for directory, dirnames, filenames in os.walk(repo_path, topdown=True, followlinks=False):
        # Git metadata is not useful in the Hunting browser and can be very
        # large. Symlinked directories are never traversed.
        dirnames[:] = sorted(
            name for name in dirnames
            if name != '.git' and not (Path(directory) / name).is_symlink()
        )
        for name in sorted(filenames):
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(repo_path).as_posix()
            yield relative, path
            count += 1
            if count >= MAX_FILES_PER_REPOSITORY:
                return


def _repo_summary(repo_id, path):
    files = []
    for relative, file_path in _iter_files(path):
        try:
            info = file_path.stat()
        except OSError:
            continue
        files.append({
            'path': relative, 'name': Path(relative).name, 'size': info.st_size,
            'editable': _document_allowed(file_path, info),
        })
    return {
        'id': repo_id,
        'path': str(path),
        'file_count': len(files),
        'files': files,
    }


def list_repositories(query=''):
    query = str(query or '').strip()[:MAX_QUERY_LENGTH].casefold()
    root = root_path()
    repositories = []
    try:
        entries = sorted(root.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        raise RepositoryError('无法读取漏洞仓库目录。') from None
    for path in entries:
        if len(repositories) >= MAX_REPOSITORIES:
            break
        if path.is_symlink() or not path.is_dir():
            continue
        repo_id = _canonical_folder(path.name)
        if not repo_id or repo_id != path.name:
            continue
        if query and query not in repo_id.casefold():
            continue
        try:
            repositories.append(_repo_summary(repo_id, path))
        except OSError:
            continue
    return repositories


def get_repository(repo_id):
    path = _repo_path(repo_id)
    if path is None:
        return None
    return _repo_summary(repo_id, path)


def file_path(repo_id, relative_path):
    repo_path = _repo_path(repo_id)
    if repo_path is None:
        return None
    return _relative_file(repo_path, relative_path)


def read_text(repo_id, relative_path):
    path = file_path(repo_id, relative_path)
    if path is None:
        return None
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return {'path': relative_path, 'is_text': False, 'error': '文件超过 512 KB 预览上限。'}
        data = path.read_bytes()
    except OSError:
        return {'path': relative_path, 'is_text': False, 'error': '文件无法读取。'}
    if b'\x00' in data:
        return {'path': relative_path, 'is_text': False, 'error': '该文件看起来是二进制文件。'}
    try:
        content = data.decode('utf-8')
    except UnicodeDecodeError:
        content = data.decode('utf-8', errors='replace')
    truncated = len(content.encode('utf-8')) > MAX_PREVIEW_BYTES
    if truncated:
        content = content.encode('utf-8')[:MAX_PREVIEW_BYTES].decode('utf-8', errors='ignore')
    return {
        'path': relative_path,
        'is_text': True,
        'content': content,
        'truncated': truncated,
        'size': len(data),
    }


_document_lock = Lock()


def _document_name(path):
    return path.suffix.lower() in {'.md', '.txt', '.rst'} or path.name in {'README', 'LICENSE'}


def _document_allowed(path, info):
    return (_document_name(path) and info.st_size <= MAX_FILE_BYTES
            and not info.st_mode & 0o111 and info.st_nlink == 1)


def read_document(repo_id, relative_path):
    path = file_path(repo_id, relative_path)
    if not path or not _document_allowed(path, path.stat()):
        return None
    data = path.read_bytes()
    if b'\x00' in data:
        return None
    try:
        content = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return None
    return {
        'content': content, 'version': hashlib.sha256(data).hexdigest(),
        'bom': data.startswith(b'\xef\xbb\xbf'),
        'newline': '\r\n' if b'\r\n' in data else '\n',
    }


class DocumentChanged(RepositoryError):
    pass


def save_document(repo_id, relative_path, content, version):
    with _document_lock:
        current = read_document(repo_id, relative_path)
        if not current or current['version'] != version:
            raise DocumentChanged('文件已改动或不可编辑，请重新打开后合并。')
        text = content.replace('\r\n', '\n').replace('\r', '\n').replace('\n', current['newline'])
        data = text.encode('utf-8-sig' if current['bom'] else 'utf-8')
        if b'\x00' in data or len(data) > MAX_FILE_BYTES:
            raise RepositoryError('请输入不超过 512 KB 的 UTF-8 文本，不能包含空字符。')
        path = file_path(repo_id, relative_path)
        if not path:
            raise DocumentChanged('文件路径已更改，请重新打开。')
        mode = path.stat().st_mode & 0o666
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(data)
                output.close()
                temp.chmod(mode)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
