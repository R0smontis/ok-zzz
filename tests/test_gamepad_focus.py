"""系统界面接管手柄时，使用记录器验证实际下发的每份报告。"""
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onedragon.base.controller.pc_button import gamepad_focus
from onedragon.base.controller.pc_button.virtual_gamepad_controller import VirtualGamepadController


@pytest.mark.parametrize('kind,exe', [
    ('CabinetWClass', 'explorer.exe'), ('ExploreWClass', 'explorer.exe'),
    ('Windows.UI.Core.CoreWindow', 'StartMenuExperienceHost.exe'),
    ('XamlExplorerHostIslandWindow', 'explorer.exe'), ('Window', 'SearchHost.EXE'),
    ('Shell_TrayWnd', 'explorer.exe'), ('Shell_SecondaryTrayWnd', 'explorer.exe'),
    ('LauncherTipWnd', 'explorer.exe'), ('Widget', 'ShellExperienceHost.exe'),
    ('#32768', 'explorer.exe'), ('AppFrame', 'SystemSettings.exe'),
    ('#32770', 'app.exe'), ('TaskSwitcherWnd', 'dwm.exe'), ('Window', 'LockApp.exe'),
    ('Window', 'PickerHost.exe'), ('Window', 'OpenWith.exe'),
    ('Window', 'CredentialUIBroker.exe'),
])
def test_shell_surfaces(kind, exe):
    assert gamepad_focus.shell_surface(kind, exe)


@pytest.mark.parametrize('kind,exe', [
    ('UnityWndClass', 'ZenlessZoneZero.exe'), ('Chrome_WidgetWin_1', 'editor.exe'),
    ('WorkerW', 'explorer.exe'), ('Progman', 'explorer.exe'),
])
def test_normal_windows(kind, exe):
    assert not gamepad_focus.shell_surface(kind, exe)


class Pad:
    def __init__(self):
        self.active = set()
        self.reports = []
        self.neutral = threading.Event()
        self.down = threading.Event()

    def reset(self):
        self.active.clear()
        self.left = (0, 0)

    def update(self):
        self.reports.append(set(self.active))
        (self.down if self.active else self.neutral).set()

    def press_button(self, button):
        self.active.add(button)

    def release_button(self, button):
        self.active.discard(button)

    def right_joystick_float(self, x, y):
        (self.active.add if x or y else self.active.discard)('stick')
        self.right = (x, y)

    def left_joystick_float(self, x, y):
        (self.active.add if x or y else self.active.discard)('left')
        self.left = (x, y)

    def left_trigger(self, value):
        (self.active.add if value else self.active.discard)('lt')

    def right_trigger(self, value):
        (self.active.add if value else self.active.discard)('rt')

    def __del__(self):
        pass


@pytest.fixture
def scene(monkeypatch):
    controller = VirtualGamepadController()
    controller.pad = Pad()
    controller._register_button('a', 'a')
    controller._register_trigger('lt', left=True)
    controller.combo_press_time = .12
    probe = Mock()
    probe.blocked.return_value = False
    monkeypatch.setattr(gamepad_focus, '_SETTLE', .04)
    controller.focus_guard = gamepad_focus.GamepadFocus(controller._neutralize_shell, probe_factory=lambda: probe)
    try:
        yield controller, controller.pad, probe
    finally:
        controller.close()


def test_combo_expires_and_periodic_actions_require_post_recovery_frame(scene):
    from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
    pad, _, probe = scene
    focus = pad.focus_guard
    controller = SimpleNamespace(btn_controller=pad)
    op = AutoBattleOperator.__new__(AutoBattleOperator)
    op.ctx = SimpleNamespace(ctx=SimpleNamespace(controller=controller), last_battle_frame_time=time.time())
    op._run_generation = 4
    op.is_running = True
    combo = op._make_input_guard()
    periodic = op._make_input_guard(periodic=True)
    assert combo() and periodic()
    probe.blocked.return_value = True
    assert not focus.permit()
    during = op._make_input_guard()
    assert not combo() and not periodic() and not during()
    probe.blocked.return_value = False
    deadline = time.monotonic() + 2
    while focus.blocked and time.monotonic() < deadline:
        time.sleep(.01)
    assert not focus.blocked and not periodic()
    op.ctx.last_battle_frame_time = focus._resumed_at
    stale = op._make_input_guard()
    assert not periodic() and not stale()
    op.ctx.last_battle_frame_time += .01
    resumed = op._make_input_guard()
    assert resumed() and periodic()
    assert not combo() and not during() and not stale()
    controller.btn_controller = None
    assert not resumed() and not periodic()


def test_denial_before_first_input_and_cooldown(scene):
    c, p, probe = scene
    probe.blocked.return_value = True
    assert c.press('a') is False
    assert c.turn_right_stick(1, 0, .01) is False
    assert c.tap_combo(['lt', 'a']) is False
    probe.blocked.return_value = False
    assert c.press('a') is False
    assert not any(p.reports)
    time.sleep(.07)
    assert c.tap('a')
    assert p.reports[-2:] == [{'a'}, set()]


def _mapped_pad(monkeypatch, kind, blocked):
    import sys
    from onedragon.base.controller.pc_button import pc_button_utils
    from onedragon.base.controller.pc_button.ds4_button_controller import Ds4ButtonController
    from onedragon.base.controller.pc_button.xbox_button_controller import XboxButtonController

    # 走两个具体控制器的构造和键位注册，驱动与 Windows 焦点检测均用内存替身。
    pad = Pad()
    vg = Mock()
    vg.VX360Gamepad.return_value = vg.VDS4Gamepad.return_value = pad
    vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_LEFT = 'digital_l2'
    vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_RIGHT = 'digital_r2'
    neutral = vg.DS4_DPAD_DIRECTIONS.DS4_BUTTON_DPAD_NONE
    pad.directional_pad = lambda direction: (pad.active.discard if direction is neutral else pad.active.add)('dpad')
    monkeypatch.setitem(sys.modules, 'vgamepad', vg)
    monkeypatch.setattr(pc_button_utils, 'is_vgamepad_installed', lambda: True)
    monkeypatch.setattr(gamepad_focus, '_SETTLE', .04)
    monkeypatch.setattr(gamepad_focus.InputDesktop, '__init__', lambda self: setattr(self, 'desktop', None))
    monkeypatch.setattr(gamepad_focus.InputDesktop, 'blocked', lambda self: blocked())
    return (XboxButtonController if kind == 'xbox' else Ds4ButtonController)(), pad


@pytest.mark.parametrize('kind,up', [('xbox', 1), ('ds4', -1)])
def test_stick_y_matches_native_report_for_walking_and_camera(monkeypatch, kind, up):
    c, pad = _mapped_pad(monkeypatch, kind, lambda: False)
    try:
        for suffix, expected in [('ls_up', (0, up)), ('ls_slow_down', (0, -.35 * up)),
                                 ('ls_right', (1, 0)), ('rs_down', (0, -up))]:
            key = kind + '_' + suffix
            assert c.press(key)
            assert (pad.left if suffix.startswith('ls') else pad.right) == expected
            c.release(key)
            assert not pad.active
        pad.right_joystick_float = Mock(wraps=pad.right_joystick_float)
        assert c.turn_right_stick(.6, .25, .01)
        assert pad.right_joystick_float.call_args_list[0].args == (.6, .25 * up)
        assert pad.right == (0, 0)
    finally:
        c.close()


@pytest.mark.parametrize('key,axis', [('l2', 'lt'), ('r2', 'rt')])
def test_ds4_trigger_press_and_release_update_both_parts_of_the_report(monkeypatch, key, axis):
    controller, pad = _mapped_pad(monkeypatch, 'ds4', lambda: False)
    try:
        assert controller.press('ds4_' + key)
        assert pad.reports[-1] == {axis, 'digital_' + key}
        controller.release('ds4_' + key)
        assert pad.reports[-1] == set()
    finally:
        controller.close()


@pytest.mark.parametrize('kind, trigger, confirm', [
    ('xbox', 'xbox_lt', 'xbox_a'),
    ('ds4', 'ds4_l2', 'ds4_cross'),
])
def test_both_controller_mappings_release_all_controls_and_require_a_new_action(
        monkeypatch, kind, trigger, confirm):
    desktop = ('UnityWndClass', 'ZenlessZoneZero.exe')
    c, pad = _mapped_pad(monkeypatch, kind, lambda: gamepad_focus.shell_surface(*desktop))
    try:
        assert c.press(kind + '_ls_up') and c.press(kind + '_dpad_right') and c.press(trigger)
        assert len(pad.active) == (4 if kind == 'ds4' else 3)
        desktop = ('Windows.UI.Core.CoreWindow', 'StartMenuExperienceHost.exe')
        assert pad.neutral.wait(1)
        assert not c.tap(confirm) and not c.is_held(trigger)
        desktop = ('CabinetWClass', 'explorer.exe')
        assert not c.press(kind + '_dpad_up')
        assert len(pad.reports) == 4 and not pad.active
        desktop = ('UnityWndClass', 'ZenlessZoneZero.exe')
        guard = c.focus_guard
        with guard._condition:
            assert guard._condition.wait_for(lambda: not guard.blocked, timeout=1)
        assert len(pad.reports) == 4
        assert c.tap(confirm)
        assert len(pad.reports[-2]) == 1 and not pad.reports[-1]
    finally:
        c.close()
    assert not guard._worker.is_alive() and not guard._release_worker.is_alive()


@pytest.mark.parametrize('action', ['button', 'stick', 'release'])
def test_switch_during_report_preparation_sends_only_neutral(scene, action):
    c, pad, probe = scene
    if action == 'release':
        assert c.press('lt') and c.press('a')
    pad.reports.clear()
    attr = {'button': 'press_button', 'stick': 'right_joystick_float', 'release': 'release_button'}[action]
    original = getattr(pad, attr)

    def switch(*args):
        original(*args)
        probe.blocked.return_value = True

    setattr(pad, attr, switch)
    if action == 'release':
        c.release('a')
    elif action == 'stick':
        assert not c.turn_right_stick(1, 0, .01)
    else:
        assert not c.press('a')
    assert pad.reports and not any(pad.reports)
    assert not pad.active and not c._held


@pytest.mark.parametrize('action', ['button', 'stick', 'release'])
def test_error_after_changing_driver_cache_cannot_leak_into_next_press(scene, action):
    c, pad, _ = scene
    if action == 'release':
        assert c.press('a')
    attr = {'button': 'press_button', 'stick': 'right_joystick_float', 'release': 'release_button'}[action]

    def fail(*args):
        pad.active.add('broken')
        raise OSError('cache')

    setattr(pad, attr, fail)
    with pytest.raises(OSError, match='cache'):
        {'button': lambda: c.press('a'), 'release': lambda: c.release('a'),
         'stick': lambda: c.turn_right_stick(1, 0, .01)}[action]()
    assert not c._held and not pad.active
    assert c.tap('lt')
    assert pad.reports[-2:] == [{'lt'}, set()]


def test_expired_action_is_not_replayed_after_a_stall(scene, monkeypatch):
    c, pad, _ = scene
    monkeypatch.setattr(gamepad_focus, '_MAX_AGE', .04)
    original = pad.press_button
    pad.press_button = lambda key: (original(key), time.sleep(.07))
    assert not c.press('a')
    assert not any(pad.reports) and not c._held


@pytest.mark.parametrize('queued', [True, False])
def test_action_issued_after_timer_but_before_actual_resume_is_discarded(scene, queued):
    c, driver, _ = scene
    guard = c.focus_guard
    # 观察期已到，最后一次核验还未完成。模拟排队等待报告锁和直接要求再采样。
    now = time.perf_counter()
    guard._block(now - .05, '文件资源管理器')
    guard._recovering = True
    guard._checked = now - .01
    assert guard._until < now and guard.blocked
    if queued:
        assert guard.permit()
        assert not guard.permit(issued_at=now)
    else:
        assert not c.press('a')
    assert not driver.reports and not c._held
    assert guard.permit() and c.press('a')
    assert driver.reports == [{'a'}]


def test_sampling_gap_with_held_keys_forces_neutral(scene):
    c, pad, _ = scene
    assert c.press('a')
    guard = c.focus_guard
    with guard._condition:
        guard._checked -= 1
        guard._condition.notify_all()
    assert pad.neutral.wait(1)
    assert not pad.active and guard.interruptions == 1


def test_hung_focus_query_neutralizes_before_query_returns(scene, monkeypatch):
    c, pad, probe = scene
    monkeypatch.setattr(gamepad_focus, '_MAX_AGE', .06)
    assert c.press('lt')
    started, resume = threading.Event(), threading.Event()

    def stall():
        started.set()
        resume.wait(2)
        return False

    probe.blocked.side_effect = stall
    try:
        assert started.wait(1)
        assert pad.neutral.wait(.5)
        assert c.focus_guard.blocked and not c.is_held('lt')
        assert c.focus_guard.interruptions == 1
        assert pad.reports == [{'lt'}, set()]
    finally:
        resume.set()


def test_foreground_notification_releases_before_a_blocked_query_can_time_out(scene, monkeypatch):
    c, pad, probe = scene
    monkeypatch.setattr(gamepad_focus, '_MAX_AGE', 2.)
    assert c.press('lt') and c.press('a')
    probe.notifications.start.assert_called_once()
    notify = probe.notifications.start.call_args.args[0]
    started, resume = threading.Event(), threading.Event()

    def stall():
        started.set()
        resume.wait(3)
        return False

    probe.blocked.side_effect = stall
    try:
        assert started.wait(1)
        notify()
        assert pad.neutral.wait(.5)
        assert not c._held and c.focus_guard.blocked
        assert c.focus_guard.last_reason == '前台菜单或焦点切换'
        assert pad.reports == [{'lt'}, {'lt', 'a'}, set()]
        notify()
        assert c.focus_guard.interruptions == 1
    finally:
        resume.set()


def test_focus_event_outside_input_does_not_reserve_a_future_interruption(scene):
    c, _, probe = scene
    assert c.press('a')
    notify = probe.notifications.start.call_args.args[0]
    c.release('a')
    with c.focus_guard._condition:
        c.focus_guard._checked = time.perf_counter() - 2
    notify()
    assert not c.focus_guard.blocked and c.focus_guard.interruptions == 0
    c.close()
    notify()
    assert c.focus_guard.interruptions == 0


def test_focus_event_restarts_stability_without_counting_twice(scene):
    c, _, probe = scene
    assert c.press('lt')
    notify = probe.notifications.start.call_args.args[0]
    guard = c.focus_guard
    with guard._condition:
        notify()
        guard._recovering = True
        notify()
        assert guard.blocked and not guard._recovering and guard.interruptions == 1


def test_timeout_only_resumes_after_same_window_is_sampled_twice():
    guard = gamepad_focus.GamepadFocus(Mock())
    before = time.time() - 1
    previous = (object(), 105, 408, 'editor')
    guard._verified = previous
    guard._verified_at = guard._checked = 9.2
    guard._block(9.4, '焦点检测超时')
    guard._recover(10., previous)
    assert guard.blocked and not guard.accepts_frame(before)
    guard._checked = 10.
    guard._recover(10.01, previous)
    assert guard.blocked
    guard._recover(10.08, previous)
    assert not guard.blocked and not guard.accepts_frame(before)
    assert guard.interruptions == 1 and guard._blocked_time == pytest.approx(.68)


@pytest.mark.parametrize('change', ['inactive', 'event', 'shell', 'pid', 'class', 'window',
                                    'subscription', 'missing', 'old', 'failed'])
def test_timeout_shortcut_cannot_bypass_a_real_focus_change(change):
    guard = gamepad_focus.GamepadFocus(Mock())
    previous = (object(), 105, 408, 'editor')
    guard._verified = previous
    guard._verified_at = guard._checked = 9.2
    guard._block(9.4, '焦点检测超时')
    guard._recover(10., previous)
    guard._checked = 10.
    observed = previous
    if change == 'event':
        guard._focus_changed()
    elif change in ('shell', 'failed', 'inactive'):
        guard._block(10.01, {'shell': '文件资源管理器', 'failed': '焦点检测失败', 'inactive': '输入桌面切换'}[change])
        guard._block(10.02, '焦点检测超时')
    elif change == 'old':
        guard._verified_at = 10. - gamepad_focus._IDENTITY_TTL
    elif change == 'missing':
        observed = None
    else:
        replacement = list(previous)
        replacement[{'subscription': 0, 'window': 1, 'pid': 2, 'class': 3}[change]] = object()
        observed = tuple(replacement)
    guard._recover(10.08, observed)
    assert guard.blocked and guard.interruptions == 1
    assert guard._until == pytest.approx(10.08 + gamepad_focus._SETTLE)
    for now in (10.16, 10.24, 10.32, 10.40):
        guard._checked = now - .08
        guard._recover(now, observed)
        assert guard.blocked
    guard._checked = 10.40
    guard._recover(10.48, observed)
    assert not guard.blocked


@pytest.mark.parametrize('reset_fails', [False, True])
def test_close_clears_pressed_state_before_joining_a_stalled_probe(scene, reset_fails):
    c, pad, probe = scene
    assert c.press('a')
    detached = threading.Event()
    pad.__del__ = detached.set
    if reset_fails:
        pad.reset = Mock(side_effect=OSError('reset failed'))
    started, resume = threading.Event(), threading.Event()
    probe.blocked.side_effect = lambda: (started.set(), resume.wait(2), False)[-1]
    closer = threading.Thread(target=c.close)
    try:
        assert started.wait(1)
        closer.start()
        assert detached.wait(.45)
        if not reset_fails:
            assert pad.neutral.is_set() and not pad.active
    finally:
        resume.set()
        if closer.ident is not None:
            closer.join(2)
    assert not closer.is_alive()
    assert not c.focus_guard._worker.is_alive()


@pytest.mark.parametrize('recovering', [False, True])
def test_time_without_foreground_samples_does_not_count_as_recovery(scene, monkeypatch, recovering):
    c, pad, probe = scene
    guard = c.focus_guard
    monkeypatch.setattr(gamepad_focus, '_SETTLE', .1)
    probe.blocked.return_value = True
    assert not c.press('a')
    if recovering:
        probe.blocked.return_value = False
        assert not c.press('a')
    with guard._condition:
        # 模拟桌面恢复时上个焦点样本早已过期，唤醒线程后只拿到一张正常样本。
        guard._checked -= 1
        guard._until -= 1
        probe.blocked.return_value = False
        assert not c.press('a')
        assert guard.blocked and not any(pad.reports)
    with guard._condition:
        assert guard._condition.wait_for(lambda: not guard.blocked, timeout=1)
    assert c.tap('lt') and pad.reports == [{'lt'}, set()]


def test_shell_shortcuts_and_class_check_do_not_require_process_access(monkeypatch):
    import win32api
    import win32con

    monkeypatch.setattr(win32api, 'GetAsyncKeyState', lambda k: -32768 if k == win32con.VK_RWIN else 0)
    assert gamepad_focus._shell_shortcut()
    monkeypatch.setattr(win32api, 'GetAsyncKeyState', lambda _: 1)
    assert not gamepad_focus._shell_shortcut()
    probe = object.__new__(gamepad_focus.InputDesktop)

    def class_name(hwnd, buf, size):
        assert hwnd.value == 123
        buf.value = 'CabinetWClass'
        return len(buf.value)

    user32 = SimpleNamespace(GetClassNameW=class_name, GetWindowThreadProcessId=Mock(side_effect=OSError))
    monkeypatch.setattr(gamepad_focus.ctypes, 'windll', SimpleNamespace(user32=user32))
    assert probe.shell_window(123)
    assert probe.reason == '文件资源管理器'
    user32.GetWindowThreadProcessId.assert_not_called()


@pytest.mark.parametrize('failure', [None, 'class', 'pid', 'zero_pid'])
def test_window_probe_uses_native_calls_and_blocks_when_window_disappears(monkeypatch, failure):
    import psutil

    def class_name(hwnd, buf, size):
        assert hwnd.value == 0x12345678 and size == len(buf)
        buf.value = 'NormalWindow'
        return 0 if failure == 'class' else len(buf.value)

    def process_id(hwnd, ptr):
        assert hwnd.value == 0x12345678
        ptr._obj.value = 0 if failure == 'zero_pid' else 456
        return 0 if failure == 'pid' else 333

    user32 = SimpleNamespace(GetClassNameW=class_name, GetWindowThreadProcessId=process_id)
    monkeypatch.setattr(gamepad_focus.ctypes, 'windll', SimpleNamespace(user32=user32))
    process = Mock()
    process.return_value.name.return_value = 'editor.exe'
    monkeypatch.setattr(psutil, 'Process', process)
    probe = object.__new__(gamepad_focus.InputDesktop)
    probe.last = None
    for _ in range(2):
        assert probe.shell_window(0x12345678) is bool(failure)
    if failure:
        process.assert_not_called()
        assert probe.reason == '焦点检测失败'
    else:
        process.assert_called_once_with(456)


@pytest.mark.parametrize('initial', ['前台菜单或焦点切换', '系统界面', '焦点检测超时', '焦点检测失败'])
def test_shell_interruption_becomes_specific_without_restarting_the_timer(initial):
    guard = gamepad_focus.GamepadFocus(lambda: None)
    guard._block(20, initial)
    guard._block(21, '开始菜单')
    guard._block(22, '任务栏')
    assert guard.last_reason == '开始菜单'
    assert guard.interruptions == 1 and guard._blocked_at == 20


def test_gamepad_wait_is_passive_current_and_excludes_previous_interruptions(monkeypatch):
    from types import SimpleNamespace
    guard = gamepad_focus.GamepadFocus(lambda: None)
    context = SimpleNamespace(controller=SimpleNamespace(btn_controller=SimpleNamespace(focus_guard=guard)))
    assert gamepad_focus.gamepad_wait(None) is None
    assert gamepad_focus.gamepad_wait(context) is None
    monkeypatch.setattr(gamepad_focus.time, 'perf_counter', lambda: 42.5)
    guard._blocked_time = 123
    guard._block(30, '文件资源管理器')
    assert gamepad_focus.gamepad_wait(context) == dict(reason='文件资源管理器', seconds=12)
    assert guard._worker is None
    guard.close()
    assert gamepad_focus.gamepad_wait(context) is None


@pytest.mark.parametrize('keys, blocked', [
    (('VK_CONTROL', 'VK_ESCAPE'), True), (('VK_MENU', 'VK_TAB'), True),
    (('VK_MENU', 'VK_SPACE'), True), (('VK_APPS',), True),
    (('VK_SHIFT', 'VK_F10'), True), (('VK_MENU', 'VK_ESCAPE'), True),
    (('VK_F10',), False), (('VK_SHIFT',), False), (('VK_MENU',), False),
    (('VK_TAB',), False), (('VK_ESCAPE',), False), (('VK_CONTROL',), False),
])
def test_system_shortcuts_block_before_the_new_window_exists(monkeypatch, keys, blocked):
    import win32api
    import win32con
    down = {getattr(win32con, key) for key in keys}
    monkeypatch.setattr(win32api, 'GetAsyncKeyState', lambda key: -32768 if key in down else 0)
    assert gamepad_focus._shell_shortcut() is blocked


@pytest.mark.parametrize('pressed, kind, blocked', [
    (True, 'Shell_TrayWnd', True), (True, 'CabinetWClass', True),
    (True, 'Chrome_WidgetWin_1', False), (False, 'Shell_TrayWnd', False),
])
def test_shell_click_blocks_before_foreground_switch(monkeypatch, pressed, kind, blocked):
    import win32api
    import win32con
    import win32gui
    probe = object.__new__(gamepad_focus.InputDesktop)
    probe.shell_window = Mock(side_effect=lambda hwnd: hwnd == 21 and gamepad_focus.shell_surface(kind, 'app.exe'))
    cursor = Mock(return_value=(4, 7))
    monkeypatch.setattr(win32api, 'GetAsyncKeyState',
                        lambda key: -32768 if pressed and key == win32con.VK_LBUTTON else 0)
    monkeypatch.setattr(win32gui, 'GetCursorPos', cursor)
    monkeypatch.setattr(win32gui, 'WindowFromPoint', lambda xy: 22)
    monkeypatch.setattr(win32gui, 'GetAncestor', lambda child, how: 21 if child == 22 and how == win32con.GA_ROOT else 0)
    assert probe.shell_click() is blocked
    assert cursor.called == pressed


@pytest.mark.parametrize('stick', ['left', 'right'])
@pytest.mark.parametrize('speed', [1., .35])
def test_strafe_keeps_held_forward_and_releases_only_its_axis(scene, stick, speed):
    c, pad, _ = scene
    c._register_stick('forward', stick=stick, x=0, y=speed)
    c._register_stick('side', stick=stick, x=-speed, y=0)
    assert c.press('forward') and c.press('side')
    diagonal = speed / 2 ** .5
    assert getattr(pad, stick) == pytest.approx((-diagonal, diagonal))
    c.release('side')
    assert getattr(pad, stick) == (0, speed)
    assert c.is_held('forward') and not c.is_held('side')
    c.release('forward')
    assert getattr(pad, stick) == (0, 0)
    assert not c._held


def test_system_focus_while_strafing_discards_both_axes(scene):
    c, pad, probe = scene
    c._register_stick('forward', stick='left', x=0, y=1)
    c._register_stick('side', stick='left', x=-1, y=0)
    assert c.press('forward') and c.press('side')
    probe.blocked.return_value = True
    assert pad.neutral.wait(1)
    assert pad.left == (0, 0)
    probe.blocked.return_value = False
    time.sleep(.08)
    c.release('side')
    assert c.press('side')
    assert pad.left == (-1, 0)
    assert not c.is_held('forward')


def test_shell_neutralizes_held_keys_without_any_later_input(scene):
    c, p, probe = scene
    assert c.press('lt') and c.press('a')
    probe.blocked.return_value = True
    assert p.neutral.wait(1)
    assert p.reports[-1] == set() and not c._held
    assert c.focus_guard.interruptions == 1
    c.release('lt')
    assert p.reports[-1] == set()


def test_interrupt_mid_combo_and_no_replay_after_return(scene):
    c, p, probe = scene
    result = []
    t = threading.Thread(target=lambda: result.append(c.tap_combo(['lt', 'a'])))
    t.start()
    assert p.down.wait(1)
    probe.blocked.return_value = True
    assert p.neutral.wait(1)
    probe.blocked.return_value = False
    t.join(1)
    assert result == [False] and not any('a' in report for report in p.reports)


@pytest.mark.parametrize('shell', [False, True])
def test_old_combo_cannot_release_a_new_hold_of_the_same_modifier(scene, shell):
    c, pad, probe = scene
    c.combo_press_time = .5
    result = []
    t = threading.Thread(target=lambda: result.append(c.tap_combo(['lt', 'a'])))
    t.start()
    try:
        assert pad.down.wait(1)
        if shell:
            probe.blocked.return_value = True
            assert pad.neutral.wait(1)
            probe.blocked.return_value = False
            guard = c.focus_guard
            with guard._condition:
                assert guard._condition.wait_for(lambda: not guard.blocked, timeout=1)
        assert c.press('lt')
        t.join(1)
        assert result == [False]
        assert c.is_held('lt') and pad.active == {'lt'}
        assert not any('a' in report for report in pad.reports)
    finally:
        c.release('lt')
        t.join(1)


def test_combo_releases_in_reverse_order_and_reports_failed_release(scene):
    c, pad, _ = scene
    c.combo_press_time = .01
    assert c.tap_combo(['lt', 'a']) is not False
    assert pad.reports == [{'lt'}, {'lt', 'a'}, {'lt'}, set()]
    pad.release_button = Mock(side_effect=OSError('driver unavailable'))
    assert c.tap_combo(['lt', 'a']) is False
    assert not c._held and not pad.active


def test_plain_combo_preserves_press_and_release_order_without_a_gamepad():
    from onedragon.base.controller.pc_button.pc_button_controller import PcButtonController
    controller = PcButtonController()
    controller.combo_press_time = controller.key_press_time = 0
    events = []
    controller.press = lambda key, press_time=None: events.append(('press', key))
    controller.release = lambda key: events.append(('release', key))
    assert controller.tap_combo(['left', 'right']) is not False
    assert events == [('press', 'left'), ('press', 'right'), ('release', 'right'), ('release', 'left')]


def test_interrupt_during_stick_motion_never_resumes_turn(scene):
    c, p, probe = scene
    result = []
    t = threading.Thread(target=lambda: result.append(c.turn_right_stick(.9, 0, .2)))
    t.start()
    assert p.down.wait(1)
    probe.blocked.side_effect = OSError('input desktop unavailable')
    assert p.neutral.wait(1)
    t.join(1)
    assert result == [False] and p.reports == [{'stick'}, set()]
    c.close()
    assert not c.focus_guard._worker.is_alive()
    probe.close.assert_called_once()


def test_neutral_report_error_keeps_guard_alive_and_retries(scene):
    c, p, probe = scene
    assert c.press('lt')
    submit = p.update
    p.update = Mock(side_effect=[OSError('device busy'), None])
    retried = threading.Event()

    def attempt():
        p.update()
        submit()
        retried.set()

    update = p.update
    p.update = Mock(side_effect=lambda: (update(), submit(), retried.set()))
    probe.blocked.return_value = True
    assert retried.wait(1)
    assert p.reports == [{'lt'}, set()] and not c._held
    assert c.focus_guard._worker.is_alive()
    assert not c.press('a')


def test_timeout_during_second_press_releases_first(scene, monkeypatch):
    c, p, probe = scene
    assert c.press('lt')
    resume = threading.Event()
    monkeypatch.setattr(gamepad_focus, '_MAX_AGE', .04)
    probe.blocked.side_effect = lambda: not resume.wait(1)
    try:
        assert not c.press('a')
        assert c.focus_guard.blocked and c.focus_guard.interruptions == 1
        assert p.reports == [{'lt'}, set()]
    finally:
        resume.set()


def test_replacing_same_button_cancels_timed_release(scene):
    c, p, _ = scene
    result = []
    t = threading.Thread(target=lambda: result.append(c.press('a', press_time=5)))
    t.start()
    assert p.down.wait(1)
    assert c.press('a')
    t.join(1)
    assert result == [False] and p.reports == [{'a'}, {'a'}]
    c.release('a')
    assert p.reports[-1] == set()


def test_menu_on_normal_window_blocks_even_with_same_handle(monkeypatch):
    import win32con

    def info(_, ptr):
        ptr._obj.hwndActive = 123
        ptr._obj.flags = flags
        return 1

    user32 = SimpleNamespace(GetGUIThreadInfo=info)
    monkeypatch.setattr(gamepad_focus.ctypes, 'windll', SimpleNamespace(user32=user32))
    for flags in (win32con.GUI_INMENUMODE, win32con.GUI_POPUPMENUMODE, win32con.GUI_SYSTEMMENUMODE):
        assert gamepad_focus._menu_or_transition(123)
    flags = 0
    assert gamepad_focus._menu_or_transition(456)
    assert not gamepad_focus._menu_or_transition(123)
    user32.GetGUIThreadInfo = lambda *_: 0
    assert gamepad_focus._menu_or_transition(123)


@pytest.mark.parametrize('focus, root, blocked', [
    (123, 123, False), (456, 123, False), (456, 789, True), (456, 0, True),
])
def test_focus_in_separate_popup_blocks_while_the_owner_still_appears_active(
        monkeypatch, focus, root, blocked):
    import win32con
    import win32gui

    def info(_, ptr):
        ptr._obj.hwndActive = 123
        ptr._obj.hwndFocus = focus
        return 1

    user32 = SimpleNamespace(GetGUIThreadInfo=info)
    monkeypatch.setattr(gamepad_focus.ctypes, 'windll', SimpleNamespace(user32=user32))
    ancestor = Mock(return_value=root)
    monkeypatch.setattr(win32gui, 'GetAncestor', ancestor)
    assert gamepad_focus._menu_or_transition(123) is blocked
    if focus != 123:
        ancestor.assert_called_once_with(focus, win32con.GA_ROOT)


def test_mode_switch_interrupt_skips_second_nudge():
    from onedragon.base.controller.pc_controller_base import PcControllerBase
    c = PcControllerBase.__new__(PcControllerBase)
    c._game_input_mode = 'unknown'
    c.btn_controller = Mock()
    guard = c.btn_controller.focus_guard
    guard.interruptions = 0
    c.btn_controller.press.side_effect = lambda *_a, **_kw: setattr(guard, 'interruptions', 1)
    assert c._ensure_gamepad_mode() is False
    assert c.btn_controller.press.call_count == 1 and c._game_input_mode == 'unknown'


@pytest.mark.parametrize('stop', [False, True])
def test_operation_waits_without_spending_timeout_or_reading_stale_frame(scene, ctx, monkeypatch, stop):
    import numpy as np
    from onedragon.base.operation.operation import Operation
    from onedragon.base.operation.operation_node import operation_node

    c, _, probe = scene
    probe.blocked.return_value = True
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    shot = Mock(return_value=(1., frame))
    monkeypatch.setattr(ctx, 'controller', SimpleNamespace(btn_controller=c, screenshot=shot))
    actions = []

    class TestOp(Operation):
        @operation_node(name='测试', is_start_node=True, timeout_seconds=.22, screenshot_before_round=True)
        def action(self):
            actions.append(self.last_screenshot_time)
            return self.round_success()

    ctx.run_context.start_running()
    op = TestOp(ctx, need_check_game_win=False, timeout_seconds=.22)
    result = []
    t = threading.Thread(target=lambda: result.append(op.execute()))
    t.start()
    try:
        time.sleep(.33)
        assert t.is_alive() and op._gamepad_waiting
        shot.assert_not_called()
        if stop:
            ctx.run_context.stop_running()
        else:
            shot.return_value = (2., frame)
            probe.blocked.return_value = False
        t.join(2)
        assert not t.is_alive() and result[0].success is not stop
        assert actions == ([] if stop else [2.])
    finally:
        probe.blocked.return_value = False
        ctx.run_context.stop_running()
        t.join(1)


def test_a_new_forward_decision_after_shell_reset_reads_actual_hold(scene):
    from zzz_od.controller.zzz_pc_controller import ZPcController
    pad, driver, probe = scene
    c = object.__new__(ZPcController)
    c.action_keys = {'move_w': 'a'}
    c.btn_controller, c.is_moving = pad, False
    c.btn_press = pad.press
    c.start_moving_forward()
    assert c.is_moving and pad.is_held('a')
    c.start_moving_forward()
    assert driver.reports == [{'a'}]
    probe.reason = '系统界面'
    probe.blocked.return_value = True
    assert driver.neutral.wait(1)
    assert not pad.is_held('a')
    assert pad.focus_guard.last_reason == '系统界面'
    assert pad.focus_guard.last_interrupted_at <= time.time()
    probe.blocked.return_value = False
    time.sleep(.18)
    assert not driver.reports[-1]
    c.start_moving_forward()
    assert pad.is_held('a') and len(driver.reports) == 3


def test_navigation_only_rechecks_after_an_interruption(scene):
    from onedragon.base.operation.operation import Operation
    from src.navigation.map import _move_failed
    pad, _, probe = scene
    op = object.__new__(Operation)
    op.round_fail = Mock(return_value='fail')
    op.round_wait = Mock(return_value='wait')
    guard = pad.focus_guard
    op._gamepad_clock = (guard, 0., None)
    assert _move_failed(op, '地图移动未送达') == 'fail'
    probe.blocked.return_value = True
    assert not guard.permit()
    assert _move_failed(op, '地图移动未送达') == 'wait'
    probe.blocked.return_value = False
    time.sleep(.18)
    assert guard.permit() and _move_failed(op, '地图移动未送达') == 'wait'
    op._gamepad_clock = (guard, guard.blocked_time, None)
    assert _move_failed(op, '地图移动未送达') == 'fail'


def test_repeated_system_interruptions_keep_previous_unchanged_frame_time(monkeypatch):
    import numpy as np
    from onedragon.base.operation import operation as module
    from onedragon.base.operation.operation import Operation
    guard = Mock(spec=gamepad_focus.GamepadFocus, closed=False, blocked=False, blocked_time=0.)
    guard.permit.return_value = True
    op = object.__new__(Operation)
    op.ctx = SimpleNamespace(controller=SimpleNamespace(
        background_mode=True, btn_controller=SimpleNamespace(focus_guard=guard)))
    op._current_node = SimpleNamespace(cn='处理制造坊')
    op._current_node_start_time = 1000.
    op._gamepad_clock = None
    op._gamepad_waiting = False
    op._report_round_progress = Mock()
    op.pause_total_time = 0.
    op.last_screenshot = np.full((80, 120, 3), 90, np.uint8)
    status = SimpleNamespace(status='等待制造坊')
    now = [1000.]
    monkeypatch.setattr(module.time, 'time', lambda: now[0])
    assert not op._wait_for_gamepad()
    assert not op._background_wait_stalled(status)
    for i in range(3):
        now[0] += Operation.BACKGROUND_STALL_SECONDS / 3
        guard.blocked = True
        assert op._wait_for_gamepad()
        now[0] += 90
        guard.blocked_time += 90
        guard.blocked = False
        assert not op._wait_for_gamepad()
        assert op._background_wait_stalled(status) is (i == 2)
    assert op.pause_total_time == 270
    op._reset_status_for_new_node()
    assert not op._background_wait_stalled(status)
