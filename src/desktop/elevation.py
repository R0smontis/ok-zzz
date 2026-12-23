"""Ask Windows for administrator rights only on explicit desktop launches."""
import logging
import os
from pathlib import Path
import subprocess
import sys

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


def _request_admin():
    exe = Path(sys.executable)
    args = ['--admin-relaunch']
    directory = exe.parent
    if not getattr(sys, 'frozen', False):
        directory = Path(__file__).resolve().parents[2]
        args.insert(0, str(directory / 'main.py'))
    return win32api.ShellExecute(0, 'runas', str(exe), subprocess.list2cmdline(args),
                                 str(directory), win32con.SW_SHOWNORMAL) > 32


def relaunch_if_requested():
    """Return true only when the new process took over. Never retry a cancelled prompt."""
    restarting = os.environ.pop('OKZZZ_UPDATE_RESTART', None) == '1'
    if sys.argv[1:] == ['--admin-relaunch']:
        sys.argv.pop()
        return False
    first_install = sys.argv[1:] == ['--first-install-admin']
    if first_install:
        sys.argv.pop()
    if restarting or sys.argv[1:] or not (first_install or appearance().get('runAsAdmin')):
        return False

    try:
        elevated = _elevated()
        if not elevated and not _request_admin():
            return False
    except (OSError, win32api.error):
        logger.warning('未取得管理员权限，将以普通权限启动')
        return False

    # Save only after consent, in the original user's profile even if UAC changed accounts.
    if first_install:
        try:
            save_appearance('runAsAdmin', True)
        except (OSError, ValueError):
            logger.warning('无法保存管理员启动设置')
    return not elevated
