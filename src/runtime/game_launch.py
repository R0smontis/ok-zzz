"""首页与一条龙共用的绝区零启动参数。"""
import ctypes
import functools
import logging
import os
import subprocess

import win32con

from src.runtime.game_discovery import GAME_EXE

logger = logging.getLogger(__name__)
_RENDER_FLAGS = {
    '-dx11', '-d3d11', '-force-d3d11', '-use-d3d11',
    '-dx12', '-d3d12', '-force-d3d12', '-use-d3d12',
}


def _split_arguments(arguments):
    """按 Windows 引号规则解析高级启动参数，保留带空格的路径。"""
    if not arguments:
        return []
    split = ctypes.WinDLL('shell32', use_last_error=True).CommandLineToArgvW
    split.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(ctypes.c_wchar_p)
    count = ctypes.c_int()
    argv = split('game.exe ' + arguments, ctypes.byref(count))
    if not argv:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return argv[1:count.value]
    finally:
        ctypes.windll.kernel32.LocalFree(argv)


def launch_game(path, arguments='', *, background, creationflags=0):
    from ok import og

    options = og.global_config.get_config('Basic Options')
    # 直接运行游戏默认使用 DX11。米哈游启动器用 -use-d3d12 开启 DX12。
    renderer = '-force-d3d11' if options.get('Launch with DX11') is True else '-use-d3d12'
    extra = [arg for arg in _split_arguments(arguments) if arg.casefold() not in _RENDER_FLAGS]
    startup = None
    if background:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_SHOWNOACTIVATE
    logger.info('启动绝区零 %s，后台模式 %s', renderer, background)
    subprocess.Popen([path, renderer, *extra], cwd=os.path.dirname(path) or None,
                     startupinfo=startup, creationflags=creationflags)


def install_game_launch():
    """只接管 ok-script 启动绝区零的调用，保留框架的设备检查和等待流程。"""
    from ok.core import start_controller
    from src.controls.interaction import background_mode_selected

    original = start_controller.execute
    if getattr(original, '_zzz_game_launch', False) is True:
        return

    @functools.wraps(original)
    def execute(game_cmd, arguments=None, *args, **kwargs):
        path = (game_cmd or '').strip().strip('"')
        if '://' in path or os.path.basename(path).casefold() != GAME_EXE.casefold():
            return original(game_cmd, arguments, *args, **kwargs)
        try:
            launch_game(path, arguments, background=background_mode_selected(),
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        except (OSError, ValueError):
            logger.exception('启动绝区零失败')
            return False
        return True

    execute._zzz_game_launch = True
    start_controller.execute = execute
