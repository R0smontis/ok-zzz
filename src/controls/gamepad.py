"""One place that turns an Xbox button name into the configured virtual pad's key.

Callers name buttons by their Xbox label ('a', 'b', 'start', 'dpad_up', 'ls_slow_left' ...);
DS4 uses a fixed renaming of the face/shoulder/system buttons and the same names otherwise.
"""
_DS4_NAMES = {'a': 'cross', 'b': 'circle', 'x': 'square', 'y': 'triangle',
              'lb': 'l1', 'rb': 'r1', 'lt': 'l2', 'rt': 'r2',
              'start': 'options', 'back': 'share'}


def _isolated_desktop(hwnd: int) -> bool | None:
    """识别游戏和引擎所在的独立桌面。锁屏和安全桌面切换不改变原有设备。"""
    import win32api
    import win32con
    import win32service

    desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    name = win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME)
    if not name or name.casefold() == 'default':
        return False
    # GetThreadDesktop 可能拒绝访问游戏线程，按已选窗口句柄核对所属桌面。
    if hwnd and hwnd not in desktop.EnumDesktopWindows():
        return None
    active = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    try:
        current = win32service.GetUserObjectInformation(active, win32con.UOI_NAME)
    finally:
        active.CloseDesktop()
    if not current or current.casefold() != 'default':
        return None
    return True


def bind_gamepad_desktop(config, window_provider) -> None:
    """在创建设备之前选择本轮手柄，保留用户保存的设备类型。"""
    if config.get('background_gamepad_type', 'xbox') != 'ds4':
        config._isolated_gamepad = False
        return
    import logging
    log = logging.getLogger('ok')
    try:
        isolated = _isolated_desktop(window_provider())
    except Exception:
        log.debug('无法读取手柄所在桌面', exc_info=True)
        return
    if isolated is None:
        return
    if isolated and not getattr(config, '_isolated_gamepad', False):
        log.info('独立桌面下 DS4 可能出现菜单漂移，本次使用 Xbox 手柄')
    config._isolated_gamepad = isolated


def is_ds4(ctx) -> bool:
    return ctx.game_config.background_gamepad_type == 'ds4'


def button_key(pad_type: str, button: str) -> str:
    """Resolve a button against the device actually in use, including a debug lease."""
    if pad_type == 'ds4':
        return 'ds4_' + _DS4_NAMES.get(button, button)
    return 'xbox_' + button


def pad_key(ctx, button: str) -> str:
    """'b' -> 'xbox_b' or 'ds4_circle' for the account's configured pad type."""
    return button_key(ctx.game_config.background_gamepad_type, button)


def press(ctx, button: str, duration: float = .12) -> bool:
    """Press one pad key; return False when the controller refused delivery."""
    from src.runtime.logging_bridge import log_input
    log_input(f'手柄 {button.upper()}' + (f' 按住 {duration:g} 秒' if duration and duration >= .5 else ''))
    return ctx.controller.btn_press(pad_key(ctx, button), press_time=duration) is not False
