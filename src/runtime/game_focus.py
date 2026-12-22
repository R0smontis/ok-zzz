"""后台启动使用单独的 Win32 桌面。仅将查找窗口的工作线程绑定到该桌面。"""
import functools
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import win32con
import win32gui
import win32process
import win32service

from src.runtime.game_discovery import GAME_EXE

_DESKTOP = 'ok-zzz-background'
_ACCESS = (win32con.DESKTOP_READOBJECTS | win32con.DESKTOP_WRITEOBJECTS |
           win32con.DESKTOP_ENUMERATE | win32con.DESKTOP_CREATEWINDOW | win32con.DESKTOP_CREATEMENU)


def _input_desktop():
    current = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    try:
        return win32service.GetUserObjectInformation(current, win32con.UOI_NAME)
    finally:
        current.CloseDesktop()


@functools.lru_cache(maxsize=1)
def _desktop():
    # 持有句柄，供子进程初始化及助手重连使用。不请求切换输入桌面的权限。
    return win32service.CreateDesktop(_DESKTOP, 0, _ACCESS, None)


def isolated_window(hwnd):
    if not hwnd:
        return False
    try:
        return hwnd in _desktop().EnumDesktopWindows() and _input_desktop().casefold() != _DESKTOP
    except win32gui.error:
        # 空桌面上的 EnumDesktopWindows 也会抛出错误。
        return False


def isolated_game():
    """仅匹配独立桌面内的游戏主窗口，包含助手重启后仍在运行的游戏。"""
    from ok.util.window import get_exe_by_hwnd

    try:
        for handle in _desktop().EnumDesktopWindows():
            hwnd = int(handle)
            if win32gui.GetClassName(hwnd) != 'UnityWndClass' or not win32gui.IsWindowVisible(hwnd):
                continue
            name, _, _ = get_exe_by_hwnd(hwnd)
            if name and name.casefold() == GAME_EXE.casefold():
                return hwnd
    except win32gui.error:
        return None
    return None


def close_isolated_game(hwnd):
    if not hwnd or hwnd != isolated_game() or not isolated_window(hwnd):
        return False
    try:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        return True
    except win32gui.error:
        return False


def launch_isolated(path, arguments, creationflags):
    try:
        _desktop()
        if _input_desktop().casefold() == _DESKTOP:
            raise OSError('后台游戏桌面正在接收用户输入')
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = 'WinSta0\\' + _DESKTOP
        startup.dwFlags = win32con.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_SHOWNOACTIVATE
        command = subprocess.list2cmdline([path, *arguments])
        process, thread, _, _ = win32process.CreateProcess(
            path, command, None, None, False, creationflags, None, os.path.dirname(path) or None, startup)
        thread.Close()
        process.Close()
    except win32gui.error as exc:
        raise OSError(f'无法在独立桌面启动绝区零，{exc}') from exc


def _bind_worker():
    _desktop().SetThreadDesktop()


# ok-script 的 find_hwnd 使用 EnumWindows，仅能枚举调用线程所在桌面。
_finder = ThreadPoolExecutor(max_workers=1, initializer=_bind_worker, thread_name_prefix='zzz-window')


def install_game_desktop():
    from importlib import import_module
    from ok.device.capture_methods import hwnd_window
    from src.controls.interaction import background_mode_selected

    device_manager = import_module('ok.device.DeviceManager')
    original = hwnd_window.find_hwnd
    if getattr(original, '_zzz_desktop', False) is True:
        return

    @functools.wraps(original)
    def find_hwnd(title, exe_names, *args, **kwargs):
        names = [exe_names] if isinstance(exe_names, str) else exe_names or ()
        if background_mode_selected() and any(os.path.basename(name).casefold() == GAME_EXE.casefold()
                                              for name in names):
            result = _finder.submit(original, title, exe_names, *args, **kwargs).result()
            if result[1]:
                return result
        return original(title, exe_names, *args, **kwargs)

    find_hwnd._zzz_desktop = True
    device_manager.find_hwnd = hwnd_window.find_hwnd = find_hwnd
