"""Ask Windows for administrator rights only on explicit desktop launches."""
import logging
import os
from pathlib import Path
import subprocess
import sys

import psutil
import win32api
import win32con
import win32security

from src.desktop.appearance import appearance, save_appearance

logger = logging.getLogger('ok')


def _elevated():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        return bool(win32security.GetTokenInformation(token, win32security.TokenElevation))
    finally:
        token.Close()


def _request_admin(*, wait_for_exit=False):
    exe = Path(sys.executable)
    args = ['--admin-relaunch']
    if wait_for_exit:
        args.append(str(os.getpid()))
    directory = exe.parent
    if not getattr(sys, 'frozen', False):
        directory = Path(__file__).resolve().parents[2]
        args.insert(0, str(directory / 'main.py'))
    return win32api.ShellExecute(0, 'runas', str(exe), subprocess.list2cmdline(args),
                                 str(directory), win32con.SW_SHOWNORMAL) > 32


def initial_setup():
    """Check before the engine creates its default configuration files."""
    flags = sys.argv[1:]
    if os.environ.get('OKZZZ_UPDATE_RESTART') == '1' or flags not in (
            [], ['--first-install-admin'], ['--admin-relaunch']):
        return None
    if any((Path('configs') / name).is_file() for name in
           ('Basic Options.json', 'OneDragonDailyTask.json', '_ok.json')):
        return None
    # The installer already offered elevation. Do not repeat it even if UAC was declined.
    return 'driver' if flags or 'runAsAdmin' in appearance() else 'admin'


def enable_on_first_launch(*, from_dialog=False):
    """Called only after a user chooses to enable elevation in the first-run dialog."""
    try:
        elevated = _elevated()
        if not elevated and not _request_admin(wait_for_exit=from_dialog):
            raise ValueError('未取得管理员权限')
    except (OSError, win32api.error) as exc:
        raise ValueError('未取得管理员权限') from exc
    try:
        save_appearance('runAsAdmin', True)
    except (OSError, ValueError):
        if elevated:
            raise
        logger.warning('无法保存管理员启动设置')
    return not elevated


def relaunch_if_requested():
    """Return true only when the new process took over. Never retry a cancelled prompt."""
    restarting = os.environ.pop('OKZZZ_UPDATE_RESTART', None) == '1'
    if sys.argv[1:2] == ['--admin-relaunch']:
        # A first-run dialog already owns the engine mutex. Wait for its normal shutdown.
        if len(sys.argv) == 3 and sys.argv[2].isdigit():
            try:
                parent = psutil.Process(int(sys.argv[2]))
                # A Windows venv launcher runs the base interpreter as the actual process.
                host = sys.executable if getattr(sys, 'frozen', False) else psutil.Process().exe()
                if parent.pid == os.getpid() or Path(parent.exe()).resolve() != Path(host).resolve():
                    raise RuntimeError('无法确认重启前的助手进程')
                parent.wait(timeout=60)
            except psutil.NoSuchProcess:
                pass
            except psutil.Error as exc:
                raise RuntimeError('等待助手退出失败') from exc
        elif len(sys.argv) != 2:
            return False
        del sys.argv[1:]
        return False
    first_install = sys.argv[1:] == ['--first-install-admin']
    if first_install:
        sys.argv.pop()
    if restarting or sys.argv[1:] or not (first_install or appearance().get('runAsAdmin')):
        return False

    try:
        if first_install:
            return enable_on_first_launch()
        return not _elevated() and _request_admin()
    except (OSError, ValueError, win32api.error):
        logger.warning('未取得管理员权限，将以普通权限启动')
        return False
