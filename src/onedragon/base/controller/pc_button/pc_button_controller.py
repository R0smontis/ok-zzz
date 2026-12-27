# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/controller/pc_button/pc_button_controller.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
from collections.abc import Callable


class PcButtonController:

    def __init__(self) -> None:
        self.key_press_time: float = 0.02
        self.combo_press_time: float = 0.5

    def tap(self, key: str) -> None:
        """
        按键
        """
        pass

    def _hold_combo_key(
        self, key: str,
    ) -> tuple[Callable[[float], bool | None], Callable[[], bool | None]] | None:
        """返回本次按下对应的等待与释放操作。"""
        if self.press(key, press_time=None) is False:
            return None
        return time.sleep, lambda: self.release(key)

    def tap_combo(self, keys: list[str]) -> bool | None:
        """顺序按下组合键：先按修饰键等待轮盘，再按动作键，最后全部释放。

        例如 ['xbox_lb', 'xbox_a']:
        1) 按住 LB（不释放）→ 等待 combo_press_time（轮盘出现）
        2) 按住 A（不释放）→ 等待 key_press_time
        3) 逐个释放
        """
        if not keys:
            return
        keys = [key for key in keys if key is not None]
        releases = []
        released = True
        guard = getattr(self, 'focus_guard', None)
        start = guard.interruptions if guard is not None else None
        try:
            for i, key in enumerate(keys):
                if guard is not None and start != guard.interruptions:
                    return False
                hold = self._hold_combo_key(key)
                if hold is None:
                    return False
                wait, release = hold
                releases.append(release)
                if wait(self.combo_press_time if i < len(keys) - 1 else self.key_press_time):
                    return False
            if guard is not None and start != guard.interruptions:
                return False
        finally:
            for release in reversed(releases):
                try:
                    if release() is False:
                        released = False
                except Exception:
                    released = False
        if not released:
            return False

    def press(self, key: str, press_time: float | None = None) -> None:
        """
        :param key: 按键
        :param press_time: 持续按键时间。不传入时 代表不松开
        :return:
        """
        pass

    def reset(self) -> None:
        """
        重置状态
        """
        pass

    def release(self, key: str) -> None:
        """
        施释放按键
        """
        pass

    def set_key_press_time(self, key_press_time: float) -> None:
        self.key_press_time = key_press_time
