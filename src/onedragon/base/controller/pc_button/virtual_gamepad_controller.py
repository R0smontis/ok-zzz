# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/controller/pc_button/virtual_gamepad_controller.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""虚拟手柄控制器基类 —— Xbox / DS4 的公共逻辑。

子类只需提供 ``pad`` 实例并调用 ``_register_*`` 系列方法注册按键，
基类自动构建 ``tap / press / release`` 的字符串分发。
"""

import contextlib
import math
import threading
import time
from collections.abc import Callable

from onedragon.base.controller.pc_button.pc_button_controller import PcButtonController


class VirtualGamepadController(PcButtonController):
    """数据驱动的虚拟手柄控制器。

    内部维护 ``_key_bindings: dict[str, tuple[activate, deactivate]]``，
    ``activate()`` 将手柄状态设为"按下"，``deactivate()`` 将其重置。
    ``pad.update()`` 由基类统一调用。
    """

    _stick_y_sign = 1

    def __init__(self) -> None:
        PcButtonController.__init__(self)
        self.pad = None
        self._pad_lock = threading.RLock()
        self.focus_guard = None
        self.pressed_reports = 0
        self._held = {}
        self._directions: dict[str, dict[str, tuple[float, float]]] = {'left': {}, 'right': {}}
        self._key_bindings: dict[str, tuple[Callable[[], None], Callable[[], None]]] = {}

    def _protect_desktop(self):
        from .gamepad_focus import GamepadFocus
        self.focus_guard = GamepadFocus(self._neutralize_shell)

    def _neutralize_shell(self):
        # 输入线程可能正在锁内等焦点采样。下一次轮询会重试，避免相互等待。
        if self._pad_lock.acquire(blocking=False):
            try:
                if self.focus_guard.blocked:
                    self.reset()
            finally:
                self._pad_lock.release()

    def _permit(self, issued_at):
        if self.focus_guard is None or self.focus_guard.permit(issued_at=issued_at):
            return True
        if self._held:
            self.reset()
        return False

    def _clear_held(self):
        for event in self._held.values():
            event.set()
        self._held.clear()
        for directions in self._directions.values():
            directions.clear()
        if self.focus_guard is not None:
            self.focus_guard.held(False)

    def _update(self):
        try:
            self.pad.update()
        except Exception:
            # 报告发送失败时保留按键记录，让守护继续尝试归零。
            if self.focus_guard is not None:
                self.focus_guard.interrupt()
                self.focus_guard.held(True)
            raise

    def _stage(self, change):
        try:
            change()
        except Exception:
            # 驱动可以先改缓存再抛错。清掉整个报告，避免下次按键夹带旧输入。
            with contextlib.suppress(Exception):
                self.reset()
            raise

    def _hold(self, key, issued_at):
        event = threading.Event()
        previous = self._held.get(key)
        if previous is not None:
            previous.set()
        self._held[key] = event
        # 更新手柄缓存时也可能切到系统界面。发送前重新采样，过期的动作直接丢弃。
        if not self._permit(issued_at):
            return None
        self._update()
        # 发送与下一次焦点检查之间也可能归零，调试端仍应知道动作已经开始。
        self.pressed_reports += 1
        if self.focus_guard is not None:
            self.focus_guard.held(True)
            if self.focus_guard.blocked:
                self.reset()
                return None
        return event

    def _release(self, key, deactivate, event=None):
        held = self._held.get(key)
        if self.pad is None or held is None or event is not None and held is not event:
            return False
        # 松开一个键时，报告可能仍带着其他键的按下状态。
        issued_at = time.perf_counter()
        self._stage(deactivate)
        if len(self._held) > 1 and not self._permit(issued_at):
            return False
        self._update()
        self._held.pop(key)
        held.set()
        if self.focus_guard is not None:
            self.focus_guard.held(bool(self._held))
            return not self.focus_guard.blocked
        return True

    def _register_button(self, key: str, btn_const: int) -> None:
        """注册普通按钮（press_button / release_button）。"""
        self._key_bindings[key] = (
            lambda b=btn_const: self.pad.press_button(b),
            lambda b=btn_const: self.pad.release_button(b),
        )

    def _register_trigger(self, key: str, *, left: bool, button: int | None = None) -> None:
        def set_trigger(value):
            trigger = self.pad.left_trigger if left else self.pad.right_trigger
            trigger(value=value)
            # DS4 的扳机在同一份 HID 报告中还带有按键位。
            if button is not None:
                update = self.pad.press_button if value else self.pad.release_button
                update(button=button)

        self._key_bindings[key] = (lambda: set_trigger(255), lambda: set_trigger(0))

    def _register_stick(
        self, key: str, *, stick: str, x: float, y: float
    ) -> None:
        """注册摇杆方向。

        Args:
            key: 按键标识
            stick: ``'left'`` 或 ``'right'``
            x: 偏转 x
            y: 偏转 y
        """
        self._key_bindings[key] = (
            lambda: self._set_stick(stick, key, (x, y)),
            lambda: self._set_stick(stick, key, None),
        )

    def _set_stick(self, stick: str, key: str, vector: tuple[float, float] | None) -> None:
        """在报告锁内合并方向。侧移结束只撤掉该方向，系统界面接管时全部清空。"""
        directions = self._directions[stick]
        if vector is None:
            directions.pop(key, None)
        else:
            directions[key] = vector
        if 'turn' in directions:
            # 转向校准给出的模拟量已经包含幅度，保持原样。
            x, y = directions['turn']
        else:
            x = y = speed = 0.
            for dx, dy in directions.values():
                x += dx
                y += dy
                speed = max(speed, abs(dx), abs(dy))
            length = math.hypot(x, y)
            if length > speed:
                x, y = x * speed / length, y * speed / length
        getattr(self.pad, f'{stick}_joystick_float')(x, y * self._stick_y_sign)

    def _begin_action(
        self, activate: Callable[[], None], deactivate: Callable[[], None],
    ) -> threading.Event | None:
        issued_at = time.perf_counter()
        with self._pad_lock:
            if self.pad is None or not self._permit(issued_at):
                return None
            self._stage(activate)
            return self._hold(deactivate, issued_at)

    def _hold_combo_key(self, key: str):
        activate, deactivate = self._key_bindings[key]
        event = self._begin_action(activate, deactivate)
        if event is None:
            return None

        def release():
            # 组合键被打断后，恢复时的新操作可能已经再次按住同一键。
            with self._pad_lock:
                return self._release(deactivate, deactivate, event)

        return event.wait, release

    def _do_action(
        self,
        activate: Callable[[], None],
        deactivate: Callable[[], None],
        *,
        press: bool,
        press_time: float | None,
    ) -> bool:
        """执行按键动作，统一处理按下时长和释放逻辑。"""
        event = self._begin_action(activate, deactivate)
        if event is None:
            return False

        if press:
            if press_time is None:  # 按住不放
                return True
        else:
            if press_time is None:
                press_time = self.key_press_time

        try:
            event.wait(max(self.key_press_time, press_time))
        finally:
            with self._pad_lock:
                completed = self._release(deactivate, deactivate, event)
        return completed

    def tap(self, key: str) -> bool:
        if key is None:
            return False
        activate, deactivate = self._key_bindings[key]
        return self._do_action(activate, deactivate, press=False, press_time=None)

    def press(self, key: str, press_time: float | None = None) -> bool:
        if key is None:
            return False
        activate, deactivate = self._key_bindings[key]
        return self._do_action(activate, deactivate, press=True, press_time=press_time)

    def is_held(self, key: str) -> bool:
        with self._pad_lock:
            binding = self._key_bindings.get(key)
            return binding is not None and binding[1] in self._held

    def release(self, key: str) -> None:
        if key is None:
            return
        _, deactivate = self._key_bindings[key]
        with self._pad_lock:
            self._release(deactivate, deactivate)

    def turn_right_stick(self, stick_x: float, stick_y: float, duration: float) -> bool:
        issued_at = time.perf_counter()
        with self._pad_lock:
            if self.pad is None or not self._permit(issued_at):
                return False
            self._stage(lambda: self._set_stick('right', 'turn', (stick_x, stick_y)))
            event = self._hold('right', issued_at)
            if event is None:
                return False
        try:
            event.wait(duration)
        finally:
            with self._pad_lock:
                completed = self._release('right', lambda: self._set_stick('right', 'turn', None), event)
        return completed

    def reset(self) -> None:
        with self._pad_lock:
            if self.pad is None:
                return
            try:
                self.pad.reset()
            except Exception:
                if self.focus_guard is not None:
                    self.focus_guard.interrupt()
                    self.focus_guard.held(True)
                raise
            self._update()
            self._clear_held()

    def close(self) -> None:
        # 先撤销按键并移除设备，再等探测线程退出。即使归零失败也立即断开设备。
        try:
            with self._pad_lock:
                self._clear_held()
                pad, self.pad = self.pad, None
                if pad is None:
                    return
                with contextlib.suppress(Exception):
                    pad.reset()
                    pad.update()
                with contextlib.suppress(Exception):
                    pad.__del__()  # vigem_target_remove + vigem_target_free
                # Same layout, no-op finalizer: the interpreter's later __del__ must not remove twice.
                pad.__class__ = type('ReleasedPad', (type(pad),), {'__del__': lambda self: None})
        finally:
            if self.focus_guard is not None:
                self.focus_guard.close()
