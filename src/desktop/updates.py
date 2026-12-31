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
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

import requests
import psutil

from src.runtime.bundle import check_file_parents, checked_files, validate_member

REPO = 'R0smontis/ok-zzz'
API = f'https://api.github.com/repos/{REPO}/releases'
ASSET = 'ok-zzz-windows-x64.zip'
PATCH = 'ok-zzz-windows-x64-update.zip'
REUSE = 'reuse.json'
MAX_UNPACKED = 5 * 1024**3
EXE = 'ok-zzz.exe'
MARKER = 'ok-zzz-version.txt'
CHANNELS = ('stable', 'beta')
logger = logging.getLogger('ok')


def version_key(tag):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?', tag)
    if not match:
        raise ValueError('版本号无效')
    return (*map(int, match.groups()[:3]), match[4] is None, int(match[4] or 0))


def candidates(releases, beta, name=ASSET):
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
            if asset['name'] != name:
                continue
            url = f'https://github.com/{REPO}/releases/download/{tag}/{name}'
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


def reusable(name):
    return (name.startswith(('_internal/', 'assets/models/')) and name.lower().endswith(('.dll', '.pyd', '.onnx'))
            or name in ('flutter_ui/flutter_windows.dll', 'flutter_ui/data/icudtl.dat'))


def _reuse_files(bundle, installed, names, remaining):
    # Only the manifest inside the digest-verified patch can select local files.
    if bundle.getinfo(REUSE).file_size > 1024**2:
        raise ValueError('更新清单过大')
    files = json.loads(bundle.read(REUSE))
    if not isinstance(files, dict) or not files:
        raise ValueError('更新清单无效')
    for name, digest in files.items():
        validate_member('app/' + name, ('app',))
        if (not reusable(name) or ('app/' + name).casefold() in names
                or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)):
            raise ValueError('更新清单无效')
        names.add(('app/' + name).casefold())
        path = installed / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('本地文件路径无效')
        remaining -= path.stat().st_size
        if remaining < 0:
            raise ValueError('更新包过大')
    check_file_parents(names)
    return files


def _copy_verified(source, target, expected, stop):
    # Never share writable files with the live installation or its rollback copy.
    checksum = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as src, target.open('xb') as dst:
        while block := src.read(1024 * 1024):
            if stop and stop.is_set():
                raise InterruptedError
            checksum.update(block)
            dst.write(block)
    if checksum.hexdigest() != expected:
        raise ValueError(f'本地文件校验失败 {target.name}')
    shutil.copystat(source, target)


def extract(archive, destination, tag, *, installed=None, stop=None):
    app = destination / 'app'
    with ZipFile(archive) as bundle:
        files = checked_files(bundle, roots=('app',), manifest=REUSE if installed is not None else None,
                              max_entries=50000, max_bytes=MAX_UNPACKED)
        reuse = {}
        if installed is not None:
            remaining = MAX_UNPACKED - sum(f.file_size for f in files.values())
            reuse = _reuse_files(bundle, installed, set(files), remaining)
        # Never merge a download with an existing app or a previous partial extraction.
        app.mkdir(parents=True)
        for name, digest in reuse.items():
            _copy_verified(installed / name, app / name, digest, stop)
        for member in files.values():
            if stop and stop.is_set():
                raise InterruptedError
            if member.filename != REUSE:
                bundle.extract(member, destination)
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


def _transfer_payload(staged, incoming):
    """Move whole resource directories when possible. Leave the worker executable in place."""
    incoming.mkdir()
    for source in staged.iterdir():
        target = incoming / source.name
        if not source.is_dir():
            shutil.copy2(source, target)
        elif source.name == '_internal':
            # PyInstaller loads DLLs here, alongside large, independent packages.
            _transfer_payload(source, target)
        else:
            try:
                source.rename(target)
            except OSError:
                # A loaded DLL or filesystem policy can prevent directory renames.
                shutil.copytree(source, target)


def _install_permissions(app):
    """Snapshot the installed DACL before moving app into a private rollback folder."""
    if os.name != 'nt':
        return None

    import win32api
    import win32con
    import win32file
    import win32security as security

    volume = win32file.GetVolumePathName(str(app))
    if not win32api.GetVolumeInformation(volume)[3] & win32con.FILE_PERSISTENT_ACLS:
        return None
    return security.GetNamedSecurityInfo(str(app), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)


def _restore_permissions(app, descriptor):
    if descriptor is None:
        return

    import win32security as security

    # Renaming preserves the elevated worker's private staging permissions. Apply
    # inheritance only at the final path so it comes from the install directory.
    protected = descriptor.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
    flags = (security.PROTECTED_DACL_SECURITY_INFORMATION if protected
             else security.UNPROTECTED_DACL_SECURITY_INFORMATION)
    security.SetNamedSecurityInfo(str(app), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION | flags,
                                  None, None, descriptor.GetSecurityDescriptorDacl(), None)


def switch(root, staged, check=verify):
    """Only swap managed application directories. User data never lives in them."""
    active = root / 'app'
    if not (active / MARKER).is_file() or not (staged / MARKER).is_file():
        raise ValueError('无法识别安装目录')
    # Load pywin32 before _transfer_payload moves the worker's _internal/win32 directory.
    permissions = _install_permissions(active)
    # Windows locks the running worker in staged. Switch a separate directory.
    work = Path(tempfile.mkdtemp(prefix='.switch-', dir=root))
    previous = work / 'previous'
    # Windows can allow renaming a mapped DLL but block deletion until this
    # worker exits. Leave failed candidates inside the PID-owned staging tree
    # for clean_staging. Never put the rollback copy in that disposable tree.
    incoming = staged.with_name('incoming')
    try:
        _transfer_payload(staged, incoming)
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
            _restore_permissions(active, permissions)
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
    def __init__(self, version, stop, *, on_available=None):
        self.current = 'v' + version.lstrip('v')
        self.stop = stop
        self.on_available = on_available
        self._notified_versions = set()
        self.root = Path(sys.executable).resolve().parent.parent
        self.installed = bool(getattr(sys, 'frozen', False) and Path(sys.executable).parent.name == 'app'
                              and (self.root / 'app' / MARKER).is_file())
        self.pref = Path('configs/updates.json')
        self.enabled = self.installed
        self.channel = 'beta' if '-beta.' in self.current else 'stable'
        self.assets = {}
        self.patches = {}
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
        if not self.installed:
            if enabled:
                raise ValueError('仅独立版支持自动安装')
            self.channel = channel
            self.assets = {}
            self.patches = {}
            self.info = {}
            return
        self.pref.parent.mkdir(parents=True, exist_ok=True)
        temp = self.pref.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(enabled=enabled, channel=channel)), encoding='utf8')
        temp.replace(self.pref)
        self.enabled, self.channel = enabled, channel
        self.assets = {}
        self.patches = {}
        self.info = {}
        if enabled:
            self.start(automatic=True)

    def start(self, target=None, automatic=False):
        if (automatic and not self.installed) or self.stage or not self.lock.acquire(False):
            return
        self.info = dict(busy=True, text='正在检查更新')
        threading.Thread(target=self._run, args=(target, automatic), name='AppUpdate', daemon=True).start()

    def _prepare(self, temp, target, progress):
        full = self.assets[target]
        patch = self.patches.get(target)
        if target != self.current and patch and patch[2] < full[2]:
            try:
                with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as folder:
                    stage = Path(folder)
                    download(patch, stage / PATCH, progress, self.stop)
                    self.info = dict(text='正在校验本地文件', busy=True)
                    app = extract(stage / PATCH, stage, target, installed=self.root / 'app', stop=self.stop)
                    verify(app)
                    return app.rename(temp / 'app')
            except InterruptedError:
                raise
            except (OSError, ValueError, KeyError, BadZipFile, ZlibError, RuntimeError, subprocess.TimeoutExpired) as exc:
                logger.info('增量更新不可用，改用完整包 %s', exc)
                if self.stop.is_set():
                    raise InterruptedError
                progress(0)
        archive = temp / ASSET
        download(full, archive, progress, self.stop)
        self.info = dict(text='正在校验安装文件', busy=True)
        app = extract(archive, temp, target, stop=self.stop)
        archive.unlink()
        verify(app)
        return app

    def _run(self, target, automatic):
        temp = None
        try:
            if target is None:
                with requests.get(API, params={'per_page': 50}, timeout=(8, 20)) as response:
                    response.raise_for_status()
                    beta = self.channel == 'beta'
                    releases = [r for r in response.json() if bool(r['prerelease']) == beta]
                    self.assets = candidates(releases, beta)
                    self.patches = candidates(releases, beta, PATCH)
                current = version_key(self.current)
                latest = next((v for v in self.assets if version_key(v) > current), None)
                # Automatic downloads replace the check result before the next UI poll.
                if latest and self.on_available and latest not in self._notified_versions and not self.stop.is_set():
                    try:
                        self.on_available(latest)
                        self._notified_versions.add(latest)
                    except Exception:
                        logger.warning('新版本通知失败', exc_info=True)
                if not latest or not automatic:
                    self.info = dict(text='可用版本 ' + latest if latest else '暂无新版本',
                                     versions=list(self.assets), latest=latest)
                    return
                target = latest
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
            if not self.installed:
                # A source checkout is never a swap target. Only export a verified standalone archive.
                folder = Path('debug/releases').resolve()
                folder.mkdir(parents=True, exist_ok=True)
                temp = Path(tempfile.mkdtemp(prefix='.package-', dir=folder))
                download(self.assets[target], temp / ASSET, progress, self.stop)
                archive = folder / f'ok-zzz-{target}-windows-x64-{time.time_ns()}.zip'
                (temp / ASSET).rename(archive)
                self.info = dict(text=f'已下载 · {archive.name}', exported=True, versions=list(self.assets))
                return
            temp = Path(tempfile.mkdtemp(prefix='.ok-zzz-update-', dir=self.root))
            (temp / '.owner').write_text(str(os.getpid()), encoding='ascii')
            app = self._prepare(temp, target, progress)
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

    def discard(self):
        if not self.stage or not self.installed or not self.lock.acquire(False):
            raise ValueError('更新尚未就绪')
        try:
            folder = self.stage.parent
            if (folder.parent != self.root or not folder.name.startswith('.ok-zzz-update-')
                    or (folder / '.owner').read_text(encoding='ascii') != str(os.getpid())):
                raise ValueError('无法识别安装目录')
            shutil.rmtree(folder)
            self.stage = None
            self.automatic = False
            self.info = dict(versions=list(self.assets))
        finally:
            self.lock.release()

    def apply(self, restart):
        if not self.installed or not self.stage:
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
