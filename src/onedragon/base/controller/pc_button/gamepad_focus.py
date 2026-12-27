"""虚拟手柄是系统设备。仅观察输入桌面，系统导航界面接管焦点时送中立报告。"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes

log = logging.getLogger(__name__)
_POLL = .004
_SETTLE = .35
_MAX_AGE = .15
_TIMEOUT_RECHECK = .05
_IDENTITY_TTL = 6.  # 只比较中断前的窗口身份，不能用它代替新采样。

_SHELL_CLASSES = frozenset({
    'cabinetwclass', 'explorewclass', 'shell_traywnd', 'shell_secondarytraywnd',
    'windows.ui.core.corewindow', 'xamlexplorerhostislandwindow', 'multitaskingviewframe',
    'immersivelauncher', 'tasklistthumbnailwnd', 'toplevelwindowforoverflowxamlisland',
    'applicationframewindow', 'controlcenterwindow', '#32768', '#32770',
    'taskswitcherwnd', 'operationstatuswindow', 'notifyiconoverflowwindow',
})
_SHELL_PROCESSES = frozenset({
    'startmenuexperiencehost.exe', 'shellexperiencehost.exe', 'shellhost.exe',
    'searchhost.exe', 'searchapp.exe', 'searchui.exe', 'systemsettings.exe',
    'textinputhost.exe', 'gamebar.exe', 'gamebarftserver.exe', 'widgets.exe',
    'widgetservice.exe', 'lockapp.exe', 'consent.exe', 'logonui.exe', 'taskmgr.exe',
    'applicationframehost.exe', 'shellexperiencehostbroker.exe', 'systemsettingsadminflows.exe',
    'pickerhost.exe', 'openwith.exe', 'credentialuibroker.exe',
})
_SURFACES = {
    'cabinetwclass': '文件资源管理器', 'explorewclass': '文件资源管理器',
    'shell_traywnd': '任务栏', 'shell_secondarytraywnd': '任务栏',
    'tasklistthumbnailwnd': '任务栏', 'notifyiconoverflowwindow': '任务栏',
    'immersivelauncher': '开始菜单', '#32768': '系统菜单', '#32770': '系统对话框',
    'startmenuexperiencehost.exe': '开始菜单', 'searchhost.exe': '系统搜索',
    'pickerhost.exe': '系统对话框', 'openwith.exe': '系统对话框', 'credentialuibroker.exe': '系统对话框',
}


def shell_surface(window_class: str, process: str) -> bool:
    """只匹配系统宿主和窗口类，不读取用户文档路径或窗口标题。"""
    kind, name = window_class.casefold(), process.casefold()
    return (kind in _SHELL_CLASSES or name in _SHELL_PROCESSES
            or name == 'explorer.exe' and kind not in ('progman', 'workerw'))


def current_focus(context):
    """只读取已建立的守护，不创建手柄或探测线程。"""
    controller = getattr(context, 'controller', None)
    guard = getattr(getattr(controller, 'btn_controller', None), 'focus_guard', None)
    return guard if isinstance(guard, GamepadFocus) else None


def gamepad_wait(context):
    guard = current_focus(context)
    return guard.wait_status() if guard is not None else None


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.DWORD), ('flags', wintypes.DWORD),
        ('hwndActive', wintypes.HWND), ('hwndFocus', wintypes.HWND),
        ('hwndCapture', wintypes.HWND), ('hwndMenuOwner', wintypes.HWND),
        ('hwndMoveSize', wintypes.HWND), ('hwndCaret', wintypes.HWND),
        ('rcCaret', wintypes.RECT),
    ]


def _is_input(desktop) -> bool:
    # UOI_IO=6。pywin32 的 GetUserObjectInformation 尚未封装此项。
    active = wintypes.BOOL()
    ok = ctypes.windll.user32.GetUserObjectInformationW(
        wintypes.HANDLE(int(desktop)), 6, ctypes.byref(active), ctypes.sizeof(active), None)
    return bool(ok and active.value)


def _menu_or_transition(hwnd: int) -> bool:
    import win32con
    import win32gui
    info = _GuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info)):
        return True
    menus = win32con.GUI_INMENUMODE | win32con.GUI_POPUPMENUMODE | win32con.GUI_SYSTEMMENUMODE
    if info.hwndActive != hwnd or info.hwndMenuOwner or info.flags & menus:
        return True
    # 弹窗可能先取得输入焦点，前台句柄随后才更新。普通编辑框仍属原顶层窗口。
    return bool(info.hwndFocus and info.hwndFocus != hwnd
                and win32gui.GetAncestor(info.hwndFocus, win32con.GA_ROOT) != hwnd)


def _shell_shortcut() -> bool:
    """系统界面会晚于打开它的快捷键出现。只检查按下位，不消费用户的键盘事件。"""
    import win32api
    import win32con

    def down(key):
        return bool(win32api.GetAsyncKeyState(key) & 0x8000)

    return (down(win32con.VK_LWIN) or down(win32con.VK_RWIN) or down(win32con.VK_APPS)
            or down(win32con.VK_CONTROL) and down(win32con.VK_ESCAPE)
            or down(win32con.VK_SHIFT) and down(win32con.VK_F10)
            or down(win32con.VK_MENU) and (
                down(win32con.VK_TAB) or down(win32con.VK_SPACE) or down(win32con.VK_ESCAPE)))


class InputDesktop:
    """专用线程附着到当前输入桌面。切换线程关联不会更换显示桌面或激活任何窗口。"""

    def __init__(self):
        import win32api
        import win32service
        from .gamepad_events import FocusNotifications
        self.notifications = FocusNotifications()
        self.original = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
        self.desktop = None
        self.last = None
        self.verified = None
        self.reason = ''

    def blocked(self, *, checkpoint=None) -> bool:
        import win32con
        import win32gui
        import win32service

        self.reason = '输入桌面切换'
        self.verified = None
        epoch = self.notifications.epoch
        active = _is_input(self.desktop or self.original)
        if checkpoint:
            checkpoint('input_desktop')
        if not active:
            other = win32service.OpenInputDesktop(
                0, False, win32con.DESKTOP_READOBJECTS | win32con.DESKTOP_WRITEOBJECTS)
            try:
                other.SetThreadDesktop()
            except Exception:
                other.CloseDesktop()
                raise
            if self.desktop is not None:
                self.desktop.CloseDesktop()
            self.desktop = other
            self.last = None
            epoch = None
            active = _is_input(other)
            if checkpoint:
                checkpoint('attach_desktop')
            if not active:
                return True
        self.reason = '前台菜单或焦点切换'
        hwnd = win32gui.GetForegroundWindow()
        if checkpoint:
            checkpoint('foreground')
        if not hwnd:
            return True
        shortcut = _shell_shortcut()
        if checkpoint:
            checkpoint('shortcuts')
        if shortcut:
            return True
        menu = _menu_or_transition(hwnd)
        if checkpoint:
            checkpoint('menu')
        if menu:
            return True
        self.reason = '系统界面'
        shell = self.shell_window(hwnd)
        if checkpoint:
            checkpoint('shell_window')
        if shell:
            return True
        foreground = self.last
        clicked = self.shell_click()
        if checkpoint:
            checkpoint('shell_click')
        if clicked:
            return True
        current = win32gui.GetForegroundWindow()
        if checkpoint:
            checkpoint('foreground_recheck')
        if current != hwnd:
            return True
        active = _is_input(self.desktop or self.original)
        if checkpoint:
            checkpoint('desktop_recheck')
        if not active:
            return True
        if epoch is not None and epoch is self.notifications.epoch and foreground:
            self.verified = (epoch, *foreground[:3])
        self.reason = ''
        return False

    def shell_click(self) -> bool:
        """按下鼠标时系统窗口可能还未激活。只核对按下位置的顶层窗口，不保存坐标。"""
        import win32api
        import win32con
        import win32gui

        if not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
                or win32api.GetAsyncKeyState(win32con.VK_RBUTTON) & 0x8000):
            return False
        child = win32gui.WindowFromPoint(win32gui.GetCursorPos())
        if not child:
            return True
        root = win32gui.GetAncestor(child, win32con.GA_ROOT)
        return not root or self.shell_window(root)

    def shell_window(self, hwnd: int) -> bool:
        import psutil

        # 这两个 pywin32 调用在系统阻塞时持有 GIL，会连带阻止超时线程松键。
        # WinDLL 调用期间释放 GIL。窗口可能在两次查询之间销毁。
        user32 = ctypes.windll.user32
        handle = wintypes.HWND(hwnd)
        name = ctypes.create_unicode_buffer(256)
        if not user32.GetClassNameW(handle, name, len(name)):
            self.reason = '焦点检测失败'
            return True
        kind = name.value
        if kind.casefold() in _SHELL_CLASSES:
            self.reason = _SURFACES.get(kind.casefold(), '系统界面')
            return True
        process_id = wintypes.DWORD()
        if not user32.GetWindowThreadProcessId(handle, ctypes.byref(process_id)) or not process_id.value:
            self.reason = '焦点检测失败'
            return True
        pid = process_id.value
        if not self.last or self.last[:3] != (hwnd, pid, kind):
            process = psutil.Process(pid).name().casefold()
            self.last = (hwnd, pid, kind, shell_surface(kind, process), _SURFACES.get(process, '系统界面'))
        if self.last[3]:
            self.reason = self.last[4]
        return self.last[3]

    def close(self):
        if getattr(self, 'notifications', None) is not None:
            self.notifications.close()
        if self.desktop is not None:
            self.original.SetThreadDesktop()
            self.desktop.CloseDesktop()
            self.desktop = None


class GamepadFocus:
    """首次按下才启动。每次发按键前刷新，持续按住时定期复核并主动松键。"""

    def __init__(self, neutralize, *, probe_factory=InputDesktop):
        self._neutralize = neutralize
        self._factory = probe_factory
        self._condition = threading.Condition()
        self._worker = None
        self._release_worker = None
        self._closed = False
        self._held = False
        self._requested = 0
        self._observed = 0
        self._until = 0.
        self._recovering = False
        self._checked = 0.
        self._blocked = False
        self._blocked_at = 0.
        self._blocked_time = 0.
        self._verified = None
        self._verified_at = 0.
        self.interruptions = 0
        self.last_reason = ''
        self.last_interrupted_at = None
        self._resumed_at = None

    @property
    def blocked(self):
        return self._blocked

    @property
    def closed(self):
        return self._closed

    @property
    def blocked_time(self):
        """累计拦截时长，供嵌套操作扣除等待时间。"""
        with self._condition:
            return self._blocked_time + (time.perf_counter() - self._blocked_at if self._blocked else 0.)

    def wait_status(self):
        with self._condition:
            if self._closed or not self._blocked:
                return None
            return dict(reason=self.last_reason, seconds=max(0, int(time.perf_counter() - self._blocked_at)))

    def accepts_frame(self, captured_at, interruptions=None):
        """画面时间采用与游戏截图相同的系统时间，连招还要核对创建时的中断次数。"""
        with self._condition:
            return (not self._closed and not self._blocked
                    and (interruptions is None or interruptions == self.interruptions)
                    and (self._resumed_at is None or captured_at is not None and captured_at > self._resumed_at))

    def _block(self, now, reason):
        self._until = now + _SETTLE
        self._recovering = False
        if reason != '焦点检测超时':
            self._verified = None
        if not self._blocked:
            self.interruptions += 1
            self.last_reason = reason
            self.last_interrupted_at = time.time()
            self._blocked = True
            self._blocked_at = now
        elif (self.last_reason in ('系统界面', '前台菜单或焦点切换', '焦点检测超时', '焦点检测失败')
              and reason in _SURFACES.values()):
            # 快捷键或超时先触发拦截时，后续成功采样才可能读到系统窗口。
            self.last_reason = reason

    def interrupt(self):
        with self._condition:
            self._block(time.perf_counter(), '手柄报告失败')
            self._condition.notify_all()

    def _focus_changed(self):
        with self._condition:
            now = time.perf_counter()
            if self._closed:
                return
            self._verified = None
            if self._blocked:
                # 恢复计时中再次切窗，下一帧起重新核验连续稳定时间。
                self._recovering = False
                self._condition.notify_all()
                return
            # 覆盖检查中和获准后尚未送出报告的间隙。空闲切窗不累计拦截。
            if self._held or self._requested != self._observed or now - self._checked < _MAX_AGE:
                self._block(now, '前台菜单或焦点切换')
                self._condition.notify_all()

    def held(self, value):
        with self._condition:
            self._held = value
            self._condition.notify_all()

    def permit(self, *, issued_at=None):
        with self._condition:
            if self._closed:
                return False
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._watch, name='gamepad-focus', daemon=True)
                self._worker.start()
            if self._release_worker is None or not self._release_worker.is_alive():
                self._release_worker = threading.Thread(target=self._release_on_block, name='gamepad-release', daemon=True)
                self._release_worker.start()
            self._requested += 1
            request = self._requested
            self._condition.notify_all()
            fresh = self._condition.wait_for(lambda: self._observed >= request or self._closed, timeout=_MAX_AGE)
            now = time.perf_counter()
            if not fresh or now - self._checked >= _MAX_AGE:
                self._block(now, '焦点检测超时')
            if issued_at is not None and (now - issued_at >= _MAX_AGE or issued_at <= self._until):
                return False
            return not self._closed and not self._blocked

    def _release_on_block(self):
        """探测 Windows 焦点的线程若卡在系统调用中，仍须按最后一次采样时间松键。"""
        reset_error = False
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._held)
                if self._closed:
                    return
                if not self._blocked:
                    now = time.perf_counter()
                    remaining = self._checked + _MAX_AGE - now
                    if remaining > 0:
                        self._condition.wait_for(lambda: self._closed or self._blocked or not self._held,
                                                 timeout=remaining)
                        continue
                    self._block(now, '焦点检测超时')
                    self._condition.notify_all()
            try:
                self._neutralize()
                reset_error = False
            except Exception:
                if not reset_error:
                    log.warning('虚拟手柄归零失败，继续拦截并重试', exc_info=True)
                reset_error = True
            with self._condition:
                # 驱动忙或报告锁被占用时重试，不依赖下一次焦点采样。
                self._condition.wait_for(lambda: self._closed or not self._held or not self._blocked, timeout=_POLL)

    def _recover(self, now, verified):
        # 只有纯超时可缩短等待。两端均须核验同一窗口、进程、窗口类和连续的
        # WinEvent 订阅。仍需两次间隔采样，旧动作、超时前的帧均不可复用。
        if self._verified is not None and (verified != self._verified or now - self._verified_at > _IDENTITY_TTL):
            self._verified = None
            self._recovering = False
        if not self._recovering or now - self._checked >= _MAX_AGE:
            delay = min(_TIMEOUT_RECHECK, _SETTLE) if self._verified is not None else _SETTLE
            self._until = now + delay
            self._recovering = True
        elif now >= self._until:
            self._blocked_time += now - self._blocked_at
            self._resumed_at = time.time()
            self._until = now
            self._blocked = False

    def _watch(self):
        probe = None
        recovery_poll = max(_POLL, min(.08, _SETTLE / 4, _MAX_AGE / 2))
        try:
            while True:
                with self._condition:
                    if self._requested == self._observed and not self._closed:
                        self._condition.wait(_POLL if self._held else (recovery_poll if self._blocked else None))
                    if self._closed:
                        return
                    request = self._requested
                started = time.perf_counter()
                try:
                    if probe is None:
                        probe = self._factory()
                        notifications = getattr(probe, 'notifications', None)
                        if notifications is not None:
                            notifications.start(self._focus_changed)
                    unsafe = probe.blocked()
                    reason = (getattr(probe, 'reason', '') or '系统界面') if unsafe else ''
                except Exception:
                    unsafe = True
                    reason = '焦点检测失败'
                with self._condition:
                    now = time.perf_counter()
                    was_blocked = self._blocked
                    expired = self._held and self._checked and now - self._checked >= _MAX_AGE
                    if unsafe or now - started >= _MAX_AGE or expired:
                        self._block(now, reason or '焦点检测超时')
                    else:
                        verified = getattr(probe, 'verified', None)
                        if self._blocked and not self._held:
                            self._recover(now, verified)
                        if not self._blocked:
                            self._verified = verified if isinstance(verified, tuple) else None
                            self._verified_at = now
                    blocked = self._blocked
                    self._checked = started
                    if request != self._observed or was_blocked != blocked:
                        self._condition.notify_all()
                    self._observed = request
                if was_blocked != blocked:
                    log.info('系统界面或焦点切换，已拦截虚拟手柄输入' if blocked else '前台窗口已稳定，允许新的手柄操作')
        finally:
            if probe is not None:
                try:
                    probe.close()
                except Exception:
                    log.warning('关闭手柄焦点检测失败', exc_info=True)

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        for worker in (self._release_worker, self._worker):
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=1)
