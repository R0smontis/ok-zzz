# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/search_progress.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from .item_vision import ITEM_TYPE_OTHER
from .search_panel import fresh_search_frame
from .slots import (
    SLOT_EMPTY,
    SLOT_ITEM,
    SLOT_LOADING,
    SLOT_REVEALING,
)

if TYPE_CHECKING:
    from .item_vision import BagelSlotMark


class BagelSearchProgress:
    """只在同一组格心的新截图上更新；输入动作与面板定位由收集操作负责。"""

    OTHER_STABLE_SECONDS: float = 1.5
    """类型为「其他」（角标没匹配到模板）的格子，类型与品质须保持不变满该时长才算确认。
    揭示动画里角标读数会在「其他」「材料」等之间摆动，不能凭两帧一致就当作认不出。"""

    LATE_ACTIVE_CONFIRM_SECONDS: float = 0.5
    """登记完成后，已判空格须按截图时间持续非空满该时长才升级为必须揭示，排除邻格揭示光效。"""

    def __init__(self) -> None:
        """每次收集独立登记，不跨容器复用。"""
        self.states: tuple[str | None, ...] = ()
        self.required: set[int] = set()
        self.confirmed: dict[int, tuple[str, str]] = {}
        self.handled: dict[int, str] = {}
        self.last_progress_time: float | None = None
        self.frame_time: float | None = None
        self._frames: int = 0
        self._empty_frames: list[int] = []
        self._active_since: list[float | None] = []
        self._mark_candidates: dict[int, tuple[str, str]] = {}
        self._other_since: dict[int, tuple[tuple[str, str], float]] = {}
        self._mark_frame_time: float | None = None
        self._confirmed_once: set[int] = set()

    @property
    def registered(self) -> bool:
        """初始登记至少使用两张不同时间的截图。"""
        return self._frames >= 2

    def observe(self, states: list[str | None], frame_time: float, elapsed: float) -> None:
        """登记加载证据；已判空格的单帧异常先阻止结束，再观察是否持续。"""
        if not fresh_search_frame(frame_time, self.frame_time):
            return
        if self.states and len(states) != len(self.states):
            raise ValueError('结果格数量变化，不能沿用原搜查登记')
        if not self.states:
            self._empty_frames = [0] * len(states)
            self._active_since = [None] * len(states)
        was_registered = self.registered
        active = (SLOT_LOADING, SLOT_REVEALING, SLOT_ITEM)
        for index, state in enumerate(states):
            if index in self.handled:
                continue
            self._empty_frames[index] = min(2, self._empty_frames[index] + 1) if state == SLOT_EMPTY else 0
            # 开箱阶段保留任一帧的加载证据；登记完成后按持续时长升级，避免快轮询把邻格光效当出货。
            if state in active:
                if self._active_since[index] is None:
                    self._active_since[index] = frame_time
                if (not was_registered
                        or frame_time - self._active_since[index] >= self.LATE_ACTIVE_CONFIRM_SECONDS):
                    self.required.add(index)
            else:
                self._active_since[index] = None
            if state != SLOT_ITEM:
                self.confirmed.pop(index, None)
                self._mark_candidates.pop(index, None)
                self._other_since.pop(index, None)
        self.states = tuple(states)
        self.frame_time = frame_time
        self._frames += 1
        if not was_registered and self.registered:
            self.last_progress_time = elapsed

    def output_count(self) -> int | None:
        """出货格数：登记后出现过加载、揭示或物品迹象的格子数。

        面板一打开总格数就定了。其余格子都已连续两帧判空才返回；还有格子没定下来时返回 None。
        """
        if not self.registered:
            return None
        if any(
            index not in self.required and self._empty_frames[index] < 2
            for index in range(len(self.states))
        ):
            return None
        return len(self.required)

    def ready_items(self, marks: list[BagelSlotMark], elapsed: float) -> list[BagelSlotMark]:
        """两张新截图的类型和品质一致才确认；重复确认同一格不刷新计时。

        类型为「其他」的格子另要求类型与品质稳定满 ``OTHER_STABLE_SECONDS``，
        确认后与其他物品一样可以入箱，优先级见 ``BagelSlotMark.priority``。
        """
        if not self.registered or self.frame_time == self._mark_frame_time:
            return []
        current: dict[int, tuple[str, str]] = {}
        ready: list[BagelSlotMark] = []
        for mark in marks:
            if mark.index in self.handled or self.states[mark.index] != SLOT_ITEM:
                continue
            identity = (mark.item_type, mark.quality)
            stable = True
            if mark.item_type == ITEM_TYPE_OTHER:
                stable = self._other_stable(mark.index, identity, self.frame_time or 0.0)
            else:
                self._other_since.pop(mark.index, None)
            current[mark.index] = identity
            if self._mark_candidates.get(mark.index) != identity or not stable:
                self.confirmed.pop(mark.index, None)
                continue
            self.required.add(mark.index)
            self.confirmed[mark.index] = identity
            if mark.index not in self._confirmed_once:
                self._confirmed_once.add(mark.index)
                self.last_progress_time = elapsed
            ready.append(mark)
        for index in tuple(self.confirmed):
            if index not in current and index not in self.handled:
                self.confirmed.pop(index)
        self._mark_candidates = current
        self._mark_frame_time = self.frame_time
        return ready

    def _other_stable(self, index: int, identity: tuple[str, str], frame_time: float) -> bool:
        """「其他」的读数从首次出现起保持不变满规定时长；读数一变就重新计时。"""
        since = self._other_since.get(index)
        if since is None or since[0] != identity:
            self._other_since[index] = (identity, frame_time)
            return False
        return frame_time - since[1] >= self.OTHER_STABLE_SECONDS

    def invalidate(self, index: int) -> None:
        """拖拽前复核失效后重新确认，保留必须揭示的登记。"""
        self.required.add(index)
        self.confirmed.pop(index, None)
        self._mark_candidates.pop(index, None)

    def mark_handled(self, index: int, reason: str, elapsed: float, transferred: bool = False) -> None:
        """记录已核对的搬运或明确跳过；只有搬运成功才另计进展。"""
        if index in self.handled:
            return
        self.handled[index] = reason
        if transferred:
            self.last_progress_time = elapsed

    @property
    def pending(self) -> tuple[int, ...]:
        """返回不能用于正常收尾的格号，包括暂记空格的未复核变化。"""
        return tuple(
            index for index, state in enumerate(self.states)
            if index not in self.handled and (
                not self.registered
                or (index in self.required and (
                    index not in self.confirmed or state != SLOT_ITEM
                ))
                or (index not in self.required and self._empty_frames[index] < 2)
            )
        )

    def summary(self) -> str:
        """输出逐格观察和处理结果，兼作收尾两帧的一致性检查。"""
        slots: list[str] = []
        pending = set(self.pending)
        for index, state in enumerate(self.states):
            if index in self.handled:
                detail = self.handled[index]
            elif index in self.confirmed and index not in pending:
                kind, quality = self.confirmed[index]
                detail = f'已确认({quality} {kind})'
            elif index in pending:
                detail = f'待确认({state or "未知"})'
            else:
                detail = '空'
            slots.append(f'{index + 1}={detail}')
        return '；'.join(slots) or '尚未登记'
