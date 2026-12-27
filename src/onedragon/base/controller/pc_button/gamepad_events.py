"""在输入桌面订阅前台切换和系统菜单事件，不收集窗口内容和按键。"""
import ctypes
import logging
import threading
from ctypes import wintypes

log = logging.getLogger(__name__)


class FocusNotifications:
    """WinEvent 的注册、消息循环和注销必须留在同一线程。"""

    def __init__(self):
        self._worker = None
        self._stop = None
        self.epoch = None

    def start(self, notify):
        import win32event
        self._stop = win32event.CreateEvent(None, True, False, None)
        self._worker = threading.Thread(target=self._run, args=(notify,), name='gamepad-events', daemon=True)
        self._worker.start()

    def close(self):
        if self._worker is not None:
            import win32event
            win32event.SetEvent(self._stop)
            if self._worker is not threading.current_thread():
                self._worker.join(timeout=1)

    def _run(self, notify):
        import pywintypes
        import win32api
        import win32con
        import win32event
        import win32service
        try:
            original = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
            access = win32con.DESKTOP_READOBJECTS | win32con.DESKTOP_WRITEOBJECTS
            while win32event.WaitForSingleObject(self._stop, 0) == win32event.WAIT_TIMEOUT:
                try:
                    desktop = win32service.OpenInputDesktop(0, False, access)
                except pywintypes.error as exc:
                    if exc.winerror != 5:
                        raise
                    # 锁屏或 UAC 期间不能访问输入桌面，恢复后在当前输入桌面重新订阅。
                    win32event.WaitForSingleObject(self._stop, 1000)
                    continue
                try:
                    desktop.SetThreadDesktop()
                    try:
                        if not self._listen(notify):
                            return
                    finally:
                        original.SetThreadDesktop()
                finally:
                    desktop.CloseDesktop()
        except Exception:
            # 受保护桌面可能拒绝订阅，常规前台采样和超时归零继续运行。
            log.warning('手柄焦点事件订阅不可用，继续轮询', exc_info=True)

    def _listen(self, notify):
        import win32con
        import win32event
        import win32gui
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        handle, dword = wintypes.HANDLE, wintypes.DWORD
        callback_type = ctypes.WINFUNCTYPE(None, handle, dword, wintypes.HWND,
                                          wintypes.LONG, wintypes.LONG, dword, dword)
        user32.SetWinEventHook.argtypes = [dword, dword, handle, callback_type, dword, dword, dword]
        user32.SetWinEventHook.restype = handle
        user32.UnhookWinEvent.argtypes = [handle]
        user32.UnhookWinEvent.restype = wintypes.BOOL
        desktop_switch = 0x0020  # EVENT_SYSTEM_DESKTOPSWITCH
        switched = False

        @callback_type
        def on_event(hook, event, hwnd, obj, child, thread, timestamp):
            nonlocal switched
            if event == desktop_switch:
                switched = True
            self.epoch = None if switched else object()
            # 此处不再查询窗口。即使桌面查询正在阻塞，释放线程也能收到通知。
            notify()

        hooks = []
        try:
            for event in (win32con.EVENT_SYSTEM_FOREGROUND, win32con.EVENT_SYSTEM_MENUSTART,
                          win32con.EVENT_SYSTEM_MENUPOPUPSTART, win32con.EVENT_SYSTEM_SWITCHSTART,
                          desktop_switch):
                hook = user32.SetWinEventHook(event, event, None, on_event, 0, 0, win32con.WINEVENT_OUTOFCONTEXT)
                if not hook:
                    raise ctypes.WinError(ctypes.get_last_error())
                hooks.append(hook)
            self.epoch = object()
            while not switched:
                result = win32event.MsgWaitForMultipleObjects(
                    [self._stop], False, win32event.INFINITE, win32event.QS_ALLINPUT)
                if result == win32event.WAIT_OBJECT_0 or win32gui.PumpWaitingMessages():
                    return False
            return True
        finally:
            self.epoch = None
            for hook in hooks:
                user32.UnhookWinEvent(hook)
