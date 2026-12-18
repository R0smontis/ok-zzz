# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/deposit.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import pad_driven
from ..vision.screen import parse_capacity_pair, read_area
from ..vision.slots import safe_occupied_indices
from .operation import BagelOperation
from .store_carried import read_carried_backpack, warehouse_button_center
from .wait_warehouse import BagelWaitWarehouse

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


DEPOSIT_PAD_HOLD_SECONDS: float = 0.9
"""手柄模式结算仓库「长按入库」的按住时长（秒）：键帽带 ▲ 长按标记，
环时长未实测，参照全部拾取的 0.7 秒环取 0.9 秒。"""


class BagelDeposit(BagelOperation):
    """结算时核对普通背包、安全箱和仓库，撤离成功时物资可能只在普通背包。"""

    STATUS_EMPTY: str = '背包和安全箱均为空'
    STATUS_DONE: str = '已入仓并清空背包和安全箱'
    STATUS_FULL: str = '仓库已满'
    REMAINING_CONFIRM_FRAMES: int = 8
    """仓库已满时，背包和安全箱的剩余数量需要连续多帧一致。"""
    REMAINING_CONFIRM_FRAMES_NOT_FULL: int = 12
    """整理残留模式下，仓库读数未满时的确认帧数。没满却有残留多半是动画没播完，多等几帧。"""

    def __init__(
        self, ctx: ZContext, *, return_on_remaining: bool = False, click_when_empty: bool = False,
    ) -> None:
        """退出到仓库后调用；不能只凭点击成功记账。"""
        super().__init__(ctx, op_name='贝果-放入仓库', timeout_seconds=45)
        self.safe_before: int = 0
        self.backpack_before: tuple[int, int] | None = None
        self.warehouse_before: int | None = None
        self._capacity_before: int | None = None
        self._remaining: tuple[int, int, int] | None = None
        self._full_waits: int = 0
        self._deposit_frame: float | None = None
        self._pause_generation = 0
        self.return_on_remaining: bool = return_on_remaining
        self.click_when_empty: bool = click_when_empty

    def handle_init(self) -> None:
        """清空入仓前基线。"""
        super().handle_init()
        self.safe_before = 0
        self.backpack_before = None
        self.warehouse_before = None
        self._capacity_before = None
        self._remaining = None
        self._full_waits = 0
        self._deposit_frame = None
        self._pause_generation = 0

    def _new_deposit_frame(self) -> bool:
        # 同一帧不能重复触发长按，也不能累计为多帧残留。
        stamp = self.last_screenshot_time
        if (type(stamp) not in (int, float) or not isfinite(stamp) or stamp <= 0
                or (self._deposit_frame is not None and stamp <= self._deposit_frame)):
            return False
        self._deposit_frame = stamp
        return True

    def _still_running(self, generation: int, use_pad: bool) -> bool:
        return (generation == self._pause_generation and self.ctx.run_context.is_context_running
                and pad_driven(self.ctx) == use_pad)

    def _click_deposit(self, generation: int, *, wait: float) -> OperationRoundResult:
        button = warehouse_button_center(self, '放入仓库')
        if not self._still_running(generation, False):
            return self.round_wait('入仓核对中断，等待新画面', wait=0.2)
        if button is None:
            return self.round_retry('未识别唯一的放入仓库按钮', wait=0.5)
        if not self.ctx.controller.click(button):
            return self.round_fail('入仓点击未确认送达，停止并保留现场')
        return self.round_success('放入仓库', wait=wait)

    def _warehouse_ready(self) -> bool:
        """必须同时看到放入仓库与返回研究站。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_visible
            return warehouse_visible(self, self.last_screenshot)
        return all(
            self.round_by_find_area(self.last_screenshot, '贝果-仓库', area).is_success
            for area in ('放入仓库', '返回研究站')
        )

    def _safe_count(self) -> int | None:
        """统计已开放格内的物品；未知不能当空箱。"""
        occupied = safe_occupied_indices(self.last_screenshot)
        return None if occupied is None else len(occupied)

    def _warehouse_pair(self) -> tuple[int, int] | None:
        """读取右侧全部占用与容量。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_capacity
            text = warehouse_capacity(self, self.last_screenshot)
        else:
            text = read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')
        return parse_capacity_pair(text)

    def handle_pause(self) -> None:
        super().handle_pause()
        self._pause_generation += 1
        self._full_waits = 0
        self._remaining = None

    def _close_settlement_notice(self) -> OperationRoundResult | None:
        """节点交接时出现提示则复用仓库等待；已有入仓基线不在此覆盖。"""
        if not self._has_settlement_notice():
            return None
        operation = BagelWaitWarehouse(self.ctx)
        result = operation.execute()
        self.last_screenshot = operation.last_screenshot
        self.last_screenshot_time = operation.last_screenshot_time
        if not result.success:
            return self.round_by_op_result(result)
        return self.round_wait('结算提示已关闭，重新核对仓库', wait=0.5)

    @operation_node(name='核对安全箱并入仓', is_start_node=True, timeout_seconds=20)
    def prepare_and_click(self) -> OperationRoundResult:
        """背包和安全箱都空才跳过入仓。"""
        generation, use_pad = self._pause_generation, pad_driven(self.ctx)
        if not self._new_deposit_frame():
            return self.round_wait('等待入仓新画面', wait=0.2)
        notice = self._close_settlement_notice()
        if notice is not None:
            return notice
        if not self._warehouse_ready():
            return self.round_retry('未到结算仓库', wait=1)
        safe_count = self._safe_count()
        if safe_count is None:
            return self.round_fail('安全箱格子状态不明，停止并保留现场')
        self.backpack_before = read_carried_backpack(self.ctx, self.last_screenshot)
        if self.backpack_before is None:
            return self.round_retry('无法核对普通背包数量，等待仓库画面', wait=0.5)
        self.safe_before = safe_count
        pair = self._warehouse_pair()
        if pair is None:
            return self.round_fail('无法读取仓库数量，停止并保留现场')
        if not self._still_running(generation, use_pad):
            return self.round_wait('入仓核对中断，等待新画面', wait=0.2)
        self.warehouse_before, self._capacity_before = pair
        if self.safe_before == self.backpack_before[0] == 0 and not self.click_when_empty:
            return self.round_success(self.STATUS_EMPTY, data={'moved': 0})
        log.info('贝果入仓：普通背包 %s 格，安全箱 %s 格，仓库 %s/%s',
                 self.backpack_before[0], self.safe_before, *pair)
        if use_pad:
            # 2026-11-27 结算仓库帧实证：左下「长按入库」带 A 键帽和长按标记（▲），
            # 手柄模式入库 = 长按 A。warehouse_visible 已 OCR 核验「长按入库」在场，
            # 下一节点重新核对背包、安全箱和仓库读数。
            from src.controls import gamepad
            if not gamepad.press(self.ctx, 'a', DEPOSIT_PAD_HOLD_SECONDS):
                return self.round_retry('手柄输入未送达', wait=0.5)
            return self.round_success('放入仓库', wait=1.0)
        return self._click_deposit(generation, wait=1.0)

    @node_from(from_name='核对安全箱并入仓', status='放入仓库')
    @operation_node(name='确认安全箱清空', timeout_seconds=20)
    def confirm_cleared(self) -> OperationRoundResult:
        """转存后须核对两处物资；并入堆叠可不增仓库格数，但不能减少。"""
        generation, use_pad = self._pause_generation, pad_driven(self.ctx)
        if not self._new_deposit_frame():
            return self.round_wait('等待入仓新画面', wait=0.2)
        notice = self._close_settlement_notice()
        if notice is not None:
            self._full_waits = 0
            return notice
        if not self._warehouse_ready():
            self._full_waits = 0
            return self.round_wait('等待入仓后的仓库画面', wait=0.5)
        safe_after = self._safe_count()
        if safe_after is None:
            return self.round_fail('入仓后安全箱格子状态不明，停止并保留现场')
        if self.backpack_before is None:
            return self.round_fail('未记录入仓前的普通背包数量')
        backpack = read_carried_backpack(self.ctx, self.last_screenshot)
        if backpack is None or backpack[1] != self.backpack_before[1]:
            self._full_waits = 0
            return self.round_retry('入仓后无法核对普通背包容量', wait=0.5)
        backpack_after = backpack[0]
        if backpack_after > self.backpack_before[0]:
            return self.round_fail('入仓后普通背包占用增加，停止并保留现场')
        pair = self._warehouse_pair()
        if pair is None:
            self._full_waits = 0
            return self.round_retry('入仓后无法核对仓库容量', wait=0.5)
        if not self._still_running(generation, use_pad):
            self._full_waits = 0
            return self.round_wait('入仓核对中断，等待新画面', wait=0.2)
        warehouse_after = pair[0]
        if pair[1] != self._capacity_before:
            self._full_waits = 0
            return self.round_retry('仓库总容量与入仓前不一致，等待重新识别', wait=0.5)
        if self.warehouse_before is None or warehouse_after < self.warehouse_before:
            return self.round_fail(
                f'仓库占用异常（{self.warehouse_before} -> {warehouse_after}），停止入仓',
            )
        if safe_after > self.safe_before:
            return self.round_fail('入仓后安全箱占用增加，停止并保留现场')
        before = self.safe_before + self.backpack_before[0]
        remaining = safe_after + backpack_after
        if remaining:
            # 部分入仓仍在进行时不能把之前的等待计入出售判定。
            counts = (backpack_after, safe_after, warehouse_after)
            if self._remaining != counts:
                self._remaining = counts
                self._full_waits = 0
            residual = {'safe_count': safe_after, 'backpack_count': backpack_after, 'moved': before - remaining}
            if self.return_on_remaining:
                self._full_waits += 1
                frames = (
                    self.REMAINING_CONFIRM_FRAMES if pair[0] >= pair[1]
                    else self.REMAINING_CONFIRM_FRAMES_NOT_FULL
                )
                if self._full_waits < frames:
                    return self.round_wait('入仓后有残留，再看一帧', wait=0.5)
                # 输入未生效时不能将整份原有物资判为残留交给提前出售。
                if remaining == before and pair[0] < pair[1]:
                    return self.round_fail('仓库未满但携带物未转出，停止并保留现场')
                log.info('贝果入仓：连续 %s 帧普通背包仍占 %s 格，安全箱仍占 %s 格，仓库 %s/%s',
                         self._full_waits, backpack_after, safe_after, *pair)
                return self.round_success(self.STATUS_FULL, data=residual)
            if remaining < before:
                return self.round_fail(
                    f'仅部分入仓，携带物 {before} -> {remaining} 格，'
                    '停止并保留现场核对物资去向',
                )
            if pair[0] >= pair[1]:
                self._full_waits += 1
                if self._full_waits >= 6:
                    log.info('贝果入仓：仓库 %s/%s 且仍有携带物，记为已满', *pair)
                    return self.round_success(self.STATUS_FULL, data=residual)
                return self.round_wait('仓库已满，等待确认', wait=0.5)
            self._full_waits = 0
            # 第一次点击可能没让游戏入仓。格子还在就再点，不要只重数。
            if use_pad:
                # 与首次入库同一证据：长按 A（进度环可能被吃键，重按安全）。
                from src.controls import gamepad
                if not gamepad.press(self.ctx, 'a', DEPOSIT_PAD_HOLD_SECONDS):
                    return self.round_retry('手柄输入未送达', wait=0.5)
                return self.round_retry(
                    f'携带物仍有 {remaining} 格，已重按长按入库', wait=0.2,
                )
            clicked = self._click_deposit(generation, wait=0.8)
            if not clicked.is_success:
                return clicked
            return self.round_retry(
                f'携带物仍有 {remaining} 格，等待清空或停止', wait=0.2,
            )
        self._full_waits = 0
        # 全部(N/M) 是占用格数，不是物品总数；并入已有堆叠时 N 可以不变。
        if before == 0:
            return self.round_success(self.STATUS_EMPTY, data={'moved': 0})
        if self.warehouse_before == warehouse_after:
            # 正式结算允许满仓合并堆叠；独立入仓工具保留原保护。
            if pair[0] >= pair[1] and not self.return_on_remaining:
                return self.round_fail('满仓后携带物清空但仓库占用未变，不能证明物资已入仓')
        log.info(
            '贝果入仓确认：普通背包 %s -> 0 格，安全箱 %s -> 0 格，仓库占用 %s -> %s',
            self.backpack_before[0], self.safe_before, self.warehouse_before, warehouse_after,
        )
        return self.round_success(
            self.STATUS_DONE,
            data={
                'moved': before,
                'warehouse_before': self.warehouse_before,
                'warehouse_after': warehouse_after,
            },
        )
