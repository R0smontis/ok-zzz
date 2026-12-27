# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/auto_battle/atomic_op/btn_common.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import threading
from collections.abc import Callable
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING

from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.conditional_operation.operation_def import OperationDef
from zzz_od.auto_battle.auto_battle_state import BattleStateEnum

if TYPE_CHECKING:
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext


class BtnWayEnum(StrEnum):

    PRESS = '按下'
    RELEASE = '松开'
    TAP = '点按'

    @classmethod
    def from_value(cls, value: str):
        if value is not None:
            for btn_way in BtnWayEnum:
                if btn_way.value == value:
                    return btn_way

        return None


class BtnRunStatus(IntEnum):

    WAIT = 0
    RUNNING = 1
    STOP = 2


class TimedButton(AtomicOp):
    """可复用的按键指令，取消和输入被拒绝时立即结束当前串。"""

    def __init__(self, ctx: AutoBattleContext, op_def: OperationDef, op_name: str, *,
                 needs_reserve: bool, async_op: bool = False, repeat: int = 1):
        super().__init__(op_name=op_name, async_op=async_op)
        self.ctx = ctx
        self.pre_delay = op_def.pre_delay
        self.post_delay = op_def.post_delay
        self.repeat_times = repeat
        self._needs_reserve = needs_reserve
        self._status = BtnRunStatus.WAIT
        self._update_lock = threading.Lock()
        self._stop_event = threading.Event()

    def _unavailable(self) -> bool:
        return self._stop_event.is_set() or (
            self._needs_reserve and getattr(self.ctx, 'reserves_defeated', False) is True
        )

    def _invoke(self) -> bool | None:
        raise NotImplementedError

    def execute(self):
        with self._update_lock:
            if self._status != BtnRunStatus.WAIT:
                return
            self._status = BtnRunStatus.RUNNING
            self._stop_event.clear()
        try:
            for _ in range(self.repeat_times):
                if self._unavailable():
                    break
                if self.pre_delay > 0:
                    self._stop_event.wait(self.pre_delay)
                    if self._unavailable():
                        break
                if self._invoke() is False:
                    break
                if self.post_delay > 0 and not self._unavailable():
                    self._stop_event.wait(self.post_delay)
        finally:
            with self._update_lock:
                self._status = BtnRunStatus.WAIT

    def stop(self) -> None:
        with self._update_lock:
            if self._status == BtnRunStatus.RUNNING:
                self._status = BtnRunStatus.STOP
                self._stop_event.set()


class AtomicBtnCommon(TimedButton):

    def __init__(self, ctx: AutoBattleContext, op_def: OperationDef):
        op_name = op_def.op_name

        self.btn_name: str = op_name[op_name.index('-')+1:]
        self.btn_way: BtnWayEnum = BtnWayEnum.from_value(op_def.btn_way)
        self.is_press: bool = self.btn_way == BtnWayEnum.PRESS
        self.press_time: float = op_def.btn_press
        self.is_release: bool = self.btn_way == BtnWayEnum.RELEASE
        rotates = op_name in (BattleStateEnum.BTN_SWITCH_NEXT.value, BattleStateEnum.BTN_SWITCH_PREV.value)
        super().__init__(ctx, op_def, op_name, needs_reserve=rotates and not self.is_release,
                         async_op=self.is_press and self.press_time is None, repeat=op_def.btn_repeat_times)
        self._method: Callable[..., bool | None]
        if op_name == BattleStateEnum.BTN_DODGE.value:
            self._method = self.ctx.dodge
        elif op_name == BattleStateEnum.BTN_SWITCH_NEXT.value:
            self._method = self.ctx.switch_next
        elif op_name == BattleStateEnum.BTN_SWITCH_PREV.value:
            self._method = self.ctx.switch_prev
        elif op_name == BattleStateEnum.BTN_SWITCH_BACKUP.value:
            self._method = self.ctx.switch_backup
        elif op_name == BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value:
            self._method = self.ctx.normal_attack
        elif op_name == BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value:
            self._method = self.ctx.special_attack
        elif op_name == BattleStateEnum.BTN_ULTIMATE.value:
            self._method = self.ctx.ultimate
        elif op_name == BattleStateEnum.BTN_CHAIN_LEFT.value:
            self._method = self.ctx.chain_left
        elif op_name == BattleStateEnum.BTN_CHAIN_RIGHT.value:
            self._method = self.ctx.chain_right
        elif op_name == BattleStateEnum.BTN_CHAIN_CANCEL.value:
            self._method = self.ctx.chain_cancel
        elif op_name == BattleStateEnum.BTN_MOVE_W.value:
            self._method = self.ctx.move_w
        elif op_name == BattleStateEnum.BTN_MOVE_S.value:
            self._method = self.ctx.move_s
        elif op_name == BattleStateEnum.BTN_MOVE_A.value:
            self._method = self.ctx.move_a
        elif op_name == BattleStateEnum.BTN_MOVE_D.value:
            self._method = self.ctx.move_d
        elif op_name == BattleStateEnum.BTN_LOCK.value:
            self._method = self.ctx.lock
        else:
            raise ValueError(f'非法按键 {self.btn_name}')

    def _invoke(self) -> bool | None:
        return self._method(press=self.is_press, press_time=self.press_time, release=self.is_release)

    def stop(self) -> None:
        super().stop()
        if self.is_press:
            self._method(release=True)
