"""Update the standalone Windows bundle without a launcher or a git checkout."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from zipfile import ZipFile

import requests
import psutil

REPO = 'R0smontis/ok-zzz'
API = f'https://api.github.com/repos/{REPO}/releases'
ASSET = 'ok-zzz-windows-x64.zip'
EXE = 'ok-zzz.exe'
MARKER = 'ok-zzz-version.txt'
CHANNELS = ('stable', 'beta')
logger = logging.getLogger('ok')


def version_key(tag):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?', tag)
    if not match:
        raise ValueError('版本号无效')
    return (*map(int, match.groups()[:3]), match[4] is None, int(match[4] or 0))


def candidates(releases, beta):
    result = {}
    for release in releases:
        tag = release['tag_name']
        if release['draft'] or not tag.startswith('v'):
            continue
        try:
            version = version_key(tag)
        except ValueError:
            continue
        if not beta and (release['prerelease'] or not version[3]):
            continue
        for asset in release['assets']:
            if asset['name'] != ASSET:
                continue
            url = f'https://github.com/{REPO}/releases/download/{tag}/{ASSET}'
            digest = asset.get('digest') or ''
            if (asset['browser_download_url'] == url and re.fullmatch('sha256:[0-9a-f]{64}', digest)
                    and 0 < asset['size'] <= 2 * 1024**3):
                result[tag] = (url, digest[7:], asset['size'])
    return dict(sorted(result.items(), key=lambda item: version_key(item[0]), reverse=True))


def download(asset, target, progress, stop):
    url, expected, size = asset
    checksum = hashlib.sha256()
    with requests.get(url, stream=True, timeout=(10, 45)) as response:
        response.raise_for_status()
        with target.open('xb') as output:
            for chunk in response.iter_content(512 * 1024):
                if stop.is_set():
                    raise InterruptedError
                output.write(chunk)
                if output.tell() > size:
                    raise ValueError('下载文件大小不匹配')
                checksum.update(chunk)
                progress(output.tell() / size)
    if target.stat().st_size != size or checksum.hexdigest() != expected:
        raise ValueError('更新包校验失败')


def extract(archive, destination, tag):
    with ZipFile(archive) as bundle:
        if sum(f.file_size for f in bundle.infolist()) > 5 * 1024**3:
            raise ValueError('更新包过大')
        for member in bundle.infolist():
            path = member.filename
            if (not path.startswith('app/') or '\\' in path or ':' in path
                    or any(p in ('.', '..') or p.endswith((' ', '.')) for p in path.split('/'))):
                raise ValueError('更新包路径无效')
        bundle.extractall(destination)
    app = destination / 'app'
    if (not all((app / f).is_file() for f in (EXE, '_internal/python312.dll', 'flutter_ui/ok_zzz.exe',
                                              'flutter_ui/data/app.so'))
            or (app / MARKER).read_text(encoding='utf8').strip() != tag):
        raise ValueError('更新包版本或内容不匹配')
    return app


def child_env():
    # A new PyInstaller process must load its own DLLs, including after a rollback.
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')


def verify(app):
    check = subprocess.run([str(app / EXE), '--verify-update'], cwd=app, env=child_env(), timeout=90)
    if check.returncode:
        raise RuntimeError('程序自检失败')


def switch(root, staged, check=verify):
    """Only swap managed application directories. User data never lives in them."""
    active = root / 'app'
    if not (active / MARKER).is_file() or not (staged / MARKER).is_file():
        raise ValueError('无法识别安装目录')
    # Windows locks the running worker in staged. Switch a separate copy.
    work = Path(tempfile.mkdtemp(prefix='.switch-', dir=root))
    previous, incoming = work / 'previous', work / 'incoming'
    try:
        shutil.copytree(staged, incoming)
        check(incoming)
        for attempt in range(31):
            try:
                active.rename(previous)
                break
            except PermissionError:
                if attempt == 30:
                    raise
                time.sleep(.2)
        try:
            incoming.rename(active)
            check(active)
        except Exception:
            if active.exists():
                active.rename(incoming)
            previous.rename(active)
            raise
        shutil.rmtree(previous, ignore_errors=True)
    finally:
        # If recovery itself failed, preserve the original directory for repair.
        if not previous.exists():
            shutil.rmtree(work, ignore_errors=True)


def complete_update(pid, restart):
    staged = Path(sys.executable).resolve().parent
    temp = staged.parent
    root = temp.parent
    if staged.name != 'app' or not temp.name.startswith('.ok-zzz-update-'):
        return 2
    try:
        (temp / '.owner').write_text(str(os.getpid()), encoding='ascii')
        parent = psutil.Process(pid)
        if Path(parent.exe()).resolve() != root / 'app' / EXE:
            return 2
        parent.wait(timeout=60)
    except psutil.NoSuchProcess:
        pass
    except psutil.Error:
        return 2
    result = 0
    try:
        switch(root, staged)
    except Exception as exc:
        (root / 'update-error.txt').write_text(str(exc), encoding='utf8')
        result = 1
    if restart and (root / 'app' / EXE).is_file():
        # Preserve the worker's current privilege level for this restart, including rollback.
        env = dict(child_env(), OKZZZ_UPDATE_RESTART='1')
        subprocess.Popen([str(root / 'app' / EXE)], cwd=root / 'app', env=env)
    return result


def clean_staging(root):
    # Downloads may be interrupted by a normal exit. Leave live workers alone.
    for folder in root.glob('.ok-zzz-update-*'):
        try:
            if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
                continue
            pid = int((folder / '.owner').read_text(encoding='ascii'))
            if pid > 0 and not psutil.pid_exists(pid):
                shutil.rmtree(folder)
        except (OSError, ValueError, OverflowError):
            continue


class Updates:
    def __init__(self, version, stop):
        self.current = 'v' + version.lstrip('v')
        self.stop = stop
        self.root = Path(sys.executable).resolve().parent.parent
        self.installed = bool(getattr(sys, 'frozen', False) and Path(sys.executable).parent.name == 'app'
                              and (self.root / 'app' / MARKER).is_file())
        self.pref = Path('configs/updates.json')
        self.enabled = True
        self.channel = 'beta' if '-beta.' in self.current else 'stable'
        self.assets = {}
        self.info = {}
        self.stage = None
        self.restart = False
        self.automatic = False
        self.lock = threading.Lock()
        if self.installed:
            clean_staging(self.root)
            legacy = self.pref.with_name('update-channel.txt')
            try:
                if self.pref.is_file():
                    prefs = json.loads(self.pref.read_text(encoding='utf8'))
                    if not isinstance(prefs, dict) or prefs.get('channel') not in CHANNELS:
                        raise ValueError('无效的更新配置')
                    self.channel = prefs['channel']
                    self.enabled = prefs.get('enabled') is True
                elif legacy.is_file():
                    value = legacy.read_text(encoding='utf8').strip()
                    self.enabled = value in CHANNELS
                    if self.enabled:
                        self.channel = value
            except (OSError, ValueError):
                logger.warning('更新配置读取失败，已关闭自动检查', exc_info=True)
                self.enabled = False
            error = self.root / 'update-error.txt'
            if error.is_file():
                self.info = dict(text='上次更新失败，已保留原版本', error=True)
                logger.error('上次更新失败 %s', error.read_text(encoding='utf8')[:500])
                error.unlink(missing_ok=True)
            elif self.enabled:
                self.start(automatic=True)

    def status(self):
        return dict(enabled=self.enabled, channel=self.channel, current=self.current, **self.info)

    def configure(self, enabled, channel):
        if (not isinstance(enabled, bool) or channel not in CHANNELS
                or self.lock.locked() or self.stage):
            raise ValueError('当前无法切换更新方式')
        self.pref.parent.mkdir(parents=True, exist_ok=True)
        temp = self.pref.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(enabled=enabled, channel=channel)), encoding='utf8')
        temp.replace(self.pref)
        self.enabled, self.channel = enabled, channel
        self.assets = {}
        self.info = {}
        if enabled:
            self.start(automatic=True)

    def start(self, target=None, automatic=False):
        if not self.installed or self.stage or not self.lock.acquire(False):
            return
        self.info = dict(busy=True, text='正在检查更新')
        threading.Thread(target=self._run, args=(target, automatic), name='AppUpdate', daemon=True).start()

    def _run(self, target, automatic):
        temp = None
        try:
            if target is None:
                with requests.get(API, params={'per_page': 50}, timeout=(8, 20)) as response:
                    response.raise_for_status()
                    beta = self.channel == 'beta'
                    releases = [r for r in response.json() if bool(r['prerelease']) == beta]
                    self.assets = candidates(releases, beta)
                newer = [v for v in self.assets if version_key(v) > version_key(self.current)]
                if not newer or not automatic:
                    self.info = dict(text='可用版本 ' + newer[0] if newer else '暂无新版本',
                                     versions=list(self.assets), latest=newer[0] if newer else None)
                    return
                target = newer[0]
            if self.stop.is_set():
                return
            if target == self.current and target not in self.assets:
                with requests.get(f'{API}/tags/{target}', timeout=(8, 20)) as response:
                    response.raise_for_status()
                    self.assets.update(candidates([response.json()], True))
            if target not in self.assets:
                raise ValueError('该版本没有可用的独立安装包')

            def progress(ratio):
                self.info = dict(text=f'正在下载 {target}  {ratio:.0%}', busy=True, progress=ratio)

            progress(0)
            temp = Path(tempfile.mkdtemp(prefix='.ok-zzz-update-', dir=self.root))
            (temp / '.owner').write_text(str(os.getpid()), encoding='ascii')
            archive = temp / ASSET
            download(self.assets[target], archive, progress, self.stop)
            self.info = dict(text='正在校验安装文件', busy=True)
            app = extract(archive, temp, target)
            archive.unlink()
            verify(app)
            if self.stop.is_set():
                return
            self.automatic = automatic
            self.stage = app
            temp = None
            self.info = dict(text=f'{target} 已就绪' + ('，退出时安装' if automatic else ''), ready=True)
        except InterruptedError:
            return
        except Exception as exc:
            logger.warning('应用更新失败 %s', exc)
            self.info = dict(text='更新失败，请检查网络和磁盘空间后重试' if isinstance(exc, requests.RequestException)
                             else str(exc), error=True)
        finally:
            if temp:
                shutil.rmtree(temp, ignore_errors=True)
            self.lock.release()

    def apply(self, restart):
        if not self.stage:
            raise ValueError('更新尚未就绪')
        subprocess.Popen([str(self.stage / EXE), '--apply-update', str(os.getpid()), str(int(restart))],
                         cwd=self.stage, env=child_env())
        self.stage = None
        self.restart = restart
        self.info = dict(busy=True, text='正在安装更新')

    def close(self):
        if not self.stop.is_set():
            self.stop.set()
        if self.stage:
            if self.automatic:
                try:
                    self.apply(False)
                except OSError:
                    logger.exception('自动更新启动失败')
            else:
                shutil.rmtree(self.stage.parent, ignore_errors=True)
