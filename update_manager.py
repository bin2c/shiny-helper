"""Check releases and install approved updates to the portable EXE."""

import argparse
import base64
from dataclasses import dataclass
from hashlib import file_digest, sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from subprocess import CREATE_NO_WINDOW, Popen
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from mapdesk_routes import atomic_json, read_json


VERSION = '0.1.12'
EXE_NAME = 'Shiny.helper.exe'
GITHUB_RELEASE = 'https://api.github.com/repos/bin2c/shiny-helper/releases/latest'
MAX_EXE_SIZE = 512 * 1024 * 1024
CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000


class HttpsRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        check_https(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def check_https(url):
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError('更新链接无效')
    address = urlsplit(url)
    if address.scheme != 'https' or not address.hostname or address.username is not None or address.password is not None:
        raise ValueError('更新链接必须使用 HTTPS')
    return address


def gitee_repository(value):
    value = value.strip().rstrip('/')
    if not value:
        return ''
    address = check_https(value)
    if (address.netloc.lower() != 'gitee.com' or address.query or address.fragment
            or not re.fullmatch(r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', address.path)
            or any(part in ('.', '..') for part in address.path.split('/'))):
        raise ValueError('请输入 Gitee 仓库地址，例如 https://gitee.com/用户名/仓库名')
    return 'https://gitee.com' + address.path


def version_tuple(tag):
    if not isinstance(tag, str) or not re.fullmatch(r'v?\d{1,6}\.\d{1,6}\.\d{1,6}', tag):
        raise ValueError('更新版本号格式无效')
    return tuple(int(item) for item in tag.removeprefix('v').split('.'))


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    digest: str

    def __post_init__(self):
        version_tuple(self.version)
        check_https(self.url)
        if type(self.size) is not int or not 0 < self.size <= MAX_EXE_SIZE:
            raise ValueError('更新包大小无效')
        if not isinstance(self.digest, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', self.digest):
            raise ValueError('更新包缺少有效的 SHA-256')


def request(url, accept):
    check_https(url)
    return build_opener(HttpsRedirects()).open(Request(url, headers={
        'User-Agent': f'Shiny-helper/{VERSION}', 'Accept': accept, 'Cache-Control': 'no-cache',
    }), timeout=12)


def release_info(repository):
    url = f'{repository}/raw/main/update.json' if repository else GITHUB_RELEASE
    with request(url, 'application/json') as response:
        raw = response.read(128 * 1024 + 1)
    if len(raw) > 128 * 1024:
        raise ValueError('更新清单太大')
    data = json.loads(raw)
    if repository:
        version = data['version']
        if version_tuple(version) <= version_tuple(VERSION):
            return None
        return Update(version, data['url'], data['size'], data['sha256'].lower())
    version = data['tag_name']
    if data.get('draft') or data.get('prerelease') or version_tuple(version) <= version_tuple(VERSION):
        return None
    asset = next((entry for entry in data['assets'] if entry['name'] == EXE_NAME), None)
    if asset is None:
        raise ValueError('发行版缺少 EXE 附件')
    return Update(version, asset['browser_download_url'], asset['size'],
                  (asset.get('digest') or '').removeprefix('sha256:').lower())


def hash_file(path):
    with path.open('rb') as file:
        return file_digest(file, 'sha256').hexdigest()


def download(update, directory, stopped):
    path = None
    try:
        with request(update.url, 'application/octet-stream') as response, NamedTemporaryFile(
                dir=directory, prefix='shiny-next-', suffix='.exe', delete=False) as output:
            path = Path(output.name)
            digest, total = sha256(), 0
            while not stopped.is_set() and (block := response.read(1024 * 1024)):
                total += len(block)
                if total > update.size:
                    raise ValueError('更新包大小与清单不符')
                digest.update(block)
                output.write(block)
        if stopped.is_set():
            path.unlink(missing_ok=True)
            return None
        if total != update.size or digest.hexdigest() != update.digest:
            raise ValueError('更新包校验失败')
        return path
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise


REPLACE_PROGRAM = r'''
$ErrorActionPreference = 'Stop'
$staged = $env:SHINY_STAGE
$target = $env:SHINY_TARGET
$backup = $env:SHINY_BACKUP
function Get-Sha256([string]$path) {
    $stream = [IO.File]::OpenRead($path)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $hash.Dispose() }
}
try {
    $process = Get-Process -Id ([int]$env:SHINY_PROCESS) -ErrorAction SilentlyContinue
    if ($process -and !$process.WaitForExit(30000)) { throw 'Application is still running.' }
    if ((Get-Sha256 $staged) -ne $env:SHINY_NEW_HASH) {
        throw 'Staged file failed SHA-256 validation.'
    }
    for ($i=0; $i -lt 30; $i++) {
        if ((Get-Sha256 $target) -ne $env:SHINY_CURRENT_HASH) {
            throw 'The installed executable changed.'
        }
        try {
            [IO.File]::Replace($staged, $target, $backup)
            break
        } catch [IO.IOException] {
            if ($i -eq 29) { throw }
            Start-Sleep -Milliseconds 350
        }
    }
    Set-Content -LiteralPath $env:SHINY_RESULT -Value '更新已完成' -Encoding utf8
    if ($env:SHINY_RESTART -eq '1') {
        try {
            $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
            Start-Process -FilePath $target -WorkingDirectory ([IO.Path]::GetDirectoryName($target))
        } catch {
            Set-Content -LiteralPath $env:SHINY_RESULT -Value ('更新已完成，请手动打开助手 · ' + $_.Exception.Message) -Encoding utf8
        }
    }
} catch {
    Set-Content -LiteralPath $env:SHINY_RESULT -Value ('更新未完成 · ' + $_.Exception.Message) -Encoding utf8
} finally {
    if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) }
}
'''


class PortableUpdater:
    def __init__(self, directory, executable, emit, default_repository=''):
        self.executable = executable
        self.emit = emit
        self.directory = directory / 'updates'
        self.settings = directory / 'update-source.json'
        self.repository = default_repository
        self.automatic = True
        self.ready = None
        self.thread = None
        self.download_thread = None
        self.stopped = Event()
        self.lock = Lock()
        self.result = self.directory / 'result.txt'
        try:
            saved = read_json(self.settings)
            self.repository = gitee_repository(saved.get('gitee', default_repository))
            self.automatic = bool(saved.get('automatic', True))
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    @property
    def installing(self):
        return self.ready is not None or (self.download_thread is not None and self.download_thread.is_alive())

    def configure(self, repository, automatic):
        if self.installing or (self.thread is not None and self.thread.is_alive()):
            raise ValueError('更新检查进行中，请稍后重试')
        repository = gitee_repository(repository)
        atomic_json(self.settings, {'gitee': repository, 'automatic': automatic})
        self.repository, self.automatic = repository, automatic

    def previous_result(self):
        try:
            result = self.result.read_text(encoding='utf-8-sig').strip()
            self.result.unlink()
            return result
        except OSError:
            return ''

    def check(self, manual=False):
        if not manual and not self.automatic:
            return
        if self.ready is not None:
            if manual:
                self.emit('update-status', f'{self.ready[0].version} 已下载，正在安装')
            return
        if self.installing or (self.thread is not None and self.thread.is_alive()):
            if manual:
                self.emit('update-status', '更新任务正在后台运行')
            return
        if manual:
            self.emit('update-status', f'正在检查更新 · {"Gitee" if self.repository else "GitHub"}')
        self.thread = Thread(target=self._check, args=(self.repository, manual), daemon=True, name='release-check')
        self.thread.start()

    def _check(self, repository, manual):
        try:
            update = release_info(repository)
            if update:
                self.emit('update-available', (repository, update, manual))
            elif manual:
                self.emit('update-status', f'当前已是最新版 v{VERSION}')
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if manual:
                self.emit('update-status', f'检查更新未完成 · {error}')

    def install(self, update):
        if self.stopped.is_set() or self.installing:
            return
        self.emit('update-status', f'正在下载 {update.version}，完成后会重启助手')
        self.download_thread = Thread(target=self._download, args=(update,), daemon=True, name='release-download')
        self.download_thread.start()

    def _download(self, update):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            original = hash_file(self.executable)
            staged = download(update, self.directory, self.stopped)
            if staged is None:
                return
            with self.lock:
                if self.stopped.is_set():
                    staged.unlink(missing_ok=True)
                else:
                    self.ready = update, staged, original
                    self.emit('update-ready', update.version)
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.emit('update-status', f'下载更新未完成 · {error}')

    def on_exit(self, restart=False):
        with self.lock:
            self.stopped.set()
            if self.ready is None:
                return
            update, staged, original = self.ready
            self.ready = None
        process_env = dict(os.environ, SHINY_STAGE=str(staged), SHINY_TARGET=str(self.executable),
                           SHINY_BACKUP=str(self.directory / 'previous.exe'), SHINY_RESULT=str(self.result),
                           SHINY_PROCESS=str(os.getpid()), SHINY_NEW_HASH=update.digest,
                           SHINY_CURRENT_HASH=original, SHINY_RESTART='1' if restart else '0')
        encoded = base64.b64encode(REPLACE_PROGRAM.encode('utf-16-le')).decode('ascii')
        powershell = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        try:
            Popen([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                  env=process_env, creationflags=CREATE_NO_WINDOW)
        except OSError as error:
            self.result.write_text(f'更新未完成 · {error}', encoding='utf-8')
            staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description='Generate the update.json for the Gitee mirror.')
    parser.add_argument('executable', type=Path)
    parser.add_argument('download_url')
    parser.add_argument('--output', type=Path, default=Path('update.json'))
    args = parser.parse_args()
    update = Update(f'v{VERSION}', args.download_url, args.executable.stat().st_size, hash_file(args.executable))
    atomic_json(args.output, {'version': update.version, 'url': update.url, 'size': update.size, 'sha256': update.digest})


if __name__ == '__main__':
    main()
