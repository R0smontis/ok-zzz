# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/operation/sell_safe.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""入仓前逐格出售本局安全箱与撤离奖励中的物品，不点快速选择和右侧仓库。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from .. import screenshot
from ..defs import pad_driven
from ..route.spawn import fresh_spawn_frame
from ..stats import parse_value
from ..vision.sale_preview import (
    SALE_CENTERS,
    PlannedSaleSlot,
    sale_occupied_indices,
    selection_patch_changed,
    verify_sale_preview,
)
from ..vision.screen import parse_warehouse_capacity, read_area
from .operation import BagelOperation
from .store_carried import warehouse_button_center

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


class BagelSellSafeItems(BagelOperation):
    """仅出售本局两栏里命中范围的格子，逐格点选、核对确认弹窗后再确认。"""

    STATUS_DONE: str = '本局物品出售已完成'
    _CLICK_CONFIRM_SECONDS: float = 1.5
    _MAX_SLOT_RETRIES: int = 2
    _PREVIEW_CONTENT_FAIL_FRAMES: int = 2

    def __init__(
        self,
        ctx: ZContext,
        planned: Sequence[PlannedSaleSlot],
        occupied_before: tuple[int, ...],
    ) -> None:
        """
        Args:
            ctx: 运行上下文。
            planned: 本局计划出售的格子快照（非空，下标均在 ``occupied_before`` 内）。
            occupied_before: 进入出售前安全箱和撤离奖励全部已占用格下标。
        """
        super().__init__(ctx, op_name='贝果-出售本局物品', timeout_seconds=90)
        if not planned:
            raise ValueError('本局待售清单不能为空')
        if not {slot.index for slot in planned}.issubset(occupied_before):
            raise ValueError('待出售格子不在本局占用清单内')
        if any(index not in range(len(SALE_CENTERS)) for index in occupied_before):
            raise ValueError('本局物品占用下标越界')
        if len({slot.index for slot in planned}) != len(planned):
            raise ValueError('待出售格子重复')
        if any(slot.center.tuple() != SALE_CENTERS[slot.index].tuple() for slot in planned):
            raise ValueError('待出售格子坐标与本局下标不符')
        self.planned: tuple[PlannedSaleSlot, ...] = tuple(planned)
        self.occupied_before = occupied_before
        self._planned_indices: frozenset[int] = frozenset(slot.index for slot in self.planned)
        self._expected_after = tuple(
            index for index in occupied_before if index not in self._planned_indices
        )
        self._warehouse_before: tuple[int, int] | None = None
        self._warehouse_recheck_pending: bool = False
        self._sell_base_frame: MatLike | None = None
        self._selected: set[int] = set()
        self._pending_slot: PlannedSaleSlot | None = None
        self._pending_clicked_at: float = 0.0
        self._pending_retries: int = 0
        self._preview_frame: MatLike | None = None
        self._preview_mismatch_frames: int = 0
        self._waiting_since: float = 0.0
        self._last_frame: float = 0.0
        self._use_pad = pad_driven(ctx)
        self._interrupted = False
        self._preview_requested = False
        self._confirmation_sent = False
        self._state: str = '未知画面'
        self._state_since: float = 0.0
        self._frames: int = 0
        self._gain_closed: bool = False
        self._cancelled_empty: bool = False
        self.sale_coins: int | None = None
        """「获得」弹窗上的齿轮硬币数，只用于统计日志；读不到为 None。"""

    def handle_init(self) -> None:
        """每次执行清空基线与勾选进度。"""
        super().handle_init()
        self._warehouse_before = None
        self._warehouse_recheck_pending = False
        self._sell_base_frame = None
        self._selected = set()
        self._pending_slot = None
        self._pending_clicked_at = 0.0
        self._pending_retries = 0
        self._preview_frame = None
        self._preview_mismatch_frames = 0
        self._waiting_since = 0.0
        self._last_frame = 0.0
        self._use_pad = pad_driven(self.ctx)
        self._interrupted = False
        self._preview_requested = False
        self._confirmation_sent = False
        self._state = '未知画面'
        self._state_since = 0.0
        self._frames = 0
        self._gain_closed = False
        self._cancelled_empty = False
        self.sale_coins = None

    def handle_pause(self) -> None:
        # 玩家接管后可能已改选仓库旧物，原来的点击记录不能再用于出售。
        self._interrupted = True
        super().handle_pause()

    def _active(self) -> bool:
        run = self.ctx.run_context
        return (not self._interrupted and run.is_context_running is True and run.is_context_stop is not True
                and run.is_context_pause is not True and self._use_pad == pad_driven(self.ctx))

    def _check_frame(self) -> OperationRoundResult | None:
        if not self._active():
            return self.round_fail('本局出售已中断，请核对现场')
        if not fresh_spawn_frame(self.last_screenshot_time, self._last_frame):
            return self.round_wait('等待本局出售的新画面', wait=0.3)
        self._last_frame = self.last_screenshot_time
        return None

    def _has_area(self, area_name: str) -> bool:
        """当前帧是否命中仓库指定文字区。"""
        return self.round_by_find_area(
            self.last_screenshot, '贝果-仓库', area_name,
        ).is_success

    def _warehouse_idle(self) -> bool:
        """结算仓库主界面：同时看到放入仓库、批量出售与返回研究站。"""
        return all(self._has_area(name) for name in ('放入仓库', '批量出售', '返回研究站'))

    def _sell_bar(self) -> str | None:
        """识别批量出售底栏：已选物品时「批量选择」变为「取消选择」。"""
        if self._has_area('取消出售'):
            if self._has_area('取消选择') and self._has_area('确认出售'):
                return '待售界面'
            if self._has_area('批量选择'):
                return '未选物品的出售界面'
        return None

    def _warehouse_count(self) -> tuple[int, int] | None:
        """读取右侧仓库占用数；文字不清晰时返回 None。"""
        return parse_warehouse_capacity(read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量'))

    def _recheck_warehouse(self, reason: str) -> OperationRoundResult:
        """售前读数和售后核验各允许复核一次，复核时不发送点击。"""
        if self._warehouse_recheck_pending:
            return self.round_fail(f'{reason}，停止并保留现场')
        self._warehouse_recheck_pending = True
        return self.round_retry(f'{reason}，等待仓库刷新后复核', wait=0.5)

    def _save_preview(self, prefix: str = 'BagelSalePreview') -> None:
        """仅异常时保存确认弹窗截图，正常流程不写盘。"""
        if self._preview_frame is not None:
            path = screenshot.save_screenshot(self.ctx, self._preview_frame, prefix)
            self._preview_frame = None
            log.warning('贝果本局出售确认画面：%s', path)

    @operation_node(name='打开批量出售', is_start_node=True, node_max_retry_times=8, timeout_seconds=12)
    def open_sell(self) -> OperationRoundResult:
        """核对两栏与仓库基线后进入批量出售态，已存在选中项时直接停止。"""
        if blocked := self._check_frame():
            return blocked
        if self._warehouse_idle():
            if sale_occupied_indices(self.ctx, self.last_screenshot) != self.occupied_before:
                return self.round_fail('出售前本局物品状态不符，停止并保留现场')
            count = self._warehouse_count()
            if count is None:
                return self._recheck_warehouse('出售前无法读取仓库占用')
            self._warehouse_recheck_pending = False
            self._warehouse_before = count
            return self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-仓库', '批量出售',
                until_find_all=[('贝果-仓库', '取消出售'), ('贝果-仓库', '批量选择')],
                success_wait=0.8, retry_wait=0.6,
            )
        bar = self._sell_bar()
        if bar == '待售界面':
            return self.round_fail('打开出售时已有选中物品，停止并保留现场')
        if bar == '未选物品的出售界面':
            if self._warehouse_before is None:
                return self.round_fail('进入出售前未记录仓库占用，停止并保留现场')
            return self.round_success('已到批量出售')
        return self.round_retry('等待进入批量出售界面', wait=0.6)

    def _changed_slots(self) -> set[int]:
        """每帧都核对已点选格，防止后一次点击取消了先前的选择。"""
        if self._sell_base_frame is None:
            return set()
        return {
            index for index in self.occupied_before
            if selection_patch_changed(self._sell_base_frame, self.last_screenshot, SALE_CENTERS[index])
        }

    # 首次点击只返回等待。后续由底栏识别成功，或两套底栏同时可见时由框架的 until_find_all 返回成功。
    @node_from(from_name='打开批量出售')
    @operation_node(name='逐格点选本局物品', timeout_seconds=60)
    def select_safe_slots(self) -> OperationRoundResult:
        """每次点击前重新确认两栏占用，防止奖励栏消失后点到背包。"""
        if blocked := self._check_frame():
            return blocked
        bar = self._sell_bar()
        if bar is None:
            return self.round_wait('等待批量出售界面就绪', wait=0.4)
        if sale_occupied_indices(self.ctx, self.last_screenshot) != self.occupied_before:
            return self.round_fail('点选时本局物品状态不符，停止并保留现场')
        if self._sell_base_frame is None:
            if bar == '待售界面':
                return self.round_fail('点选前已有选中物品，停止并保留现场')
            self._sell_base_frame = self.last_screenshot.copy()

        if self._pending_slot is not None:
            slot = self._pending_slot
            changed = self._changed_slots()
            if changed - {slot.index} != self._selected:
                return self.round_fail(f'点选{slot.label} 时其他格状态意外变化，停止并保留现场')
            if slot.index in changed:
                if bar != '待售界面':
                    return self.round_wait('等待待售底栏就绪', wait=0.4)
                self._selected.add(slot.index)
                self._pending_slot = None
                self._pending_retries = 0
                log.info('贝果本局出售：已选中%s（%s %s）', slot.label, slot.quality, slot.item_type)
            elif self.operation_usage_time - self._pending_clicked_at >= self._CLICK_CONFIRM_SECONDS:
                if self._pending_retries >= self._MAX_SLOT_RETRIES:
                    return self.round_fail(f'点击{slot.label} 后未能核对选中态，停止并保留现场')
                self._pending_retries += 1
                if not self._active() or not self.ctx.controller.click(slot.center):
                    return self.round_fail('重新点选本局待售物品未确认送达')
                self._pending_clicked_at = self.operation_usage_time
                return self.round_wait('重新点选本局待售物品', wait=0.35)
            else:
                return self.round_wait('等待本局物品选中态更新', wait=0.25)

        remaining = [slot for slot in self.planned if slot.index not in self._selected]
        if not remaining:
            if bar != '待售界面':
                return self.round_fail('点选完成后底栏未显示待售状态，停止并保留现场')
            return self.round_success('点选完成')

        next_slot = remaining[0]
        if not self._active() or not self.ctx.controller.click(next_slot.center):
            return self.round_fail('点选本局待售物品未确认送达')
        self._pending_slot = next_slot
        self._pending_clicked_at = self.operation_usage_time
        self._pending_retries = 0
        return self.round_wait('等待本局物品选中态更新', wait=0.35)

    @node_from(from_name='逐格点选本局物品', status='点选完成')
    @operation_node(name='点击确认出售', node_max_retry_times=8, timeout_seconds=12)
    def click_sell(self) -> OperationRoundResult:
        """确认待售底栏后点击确认出售，等待弹出物品确认窗口。"""
        if blocked := self._check_frame():
            return blocked
        if self._has_area('出售确认标题'):
            if not self._preview_requested:
                return self.round_fail('点选后意外出现出售弹窗，停止并保留现场')
            return self.round_success('确认出售')
        if self._preview_requested:
            return self.round_wait('等待本次出售预览', wait=0.5)
        if self._sell_bar() != '待售界面':
            return self.round_retry('等待待售底栏就绪', wait=0.4)
        if (sale_occupied_indices(self.ctx, self.last_screenshot) != self.occupied_before
                or self._changed_slots() != self._planned_indices):
            return self.round_fail('待售格与本局计划不一致，停止并保留现场')
        button = warehouse_button_center(self, '确认出售')
        if button is None:
            return self.round_retry('未识别唯一的确认出售按钮', wait=0.5)
        if not self._active() or not self.ctx.controller.click(button):
            return self.round_fail('出售预览请求未确认送达')
        self._preview_requested = True
        return self.round_wait('等待本次出售预览', wait=1)

    @node_from(from_name='点击确认出售', status='确认出售')
    @operation_node(name='核对并确认出售弹窗', timeout_seconds=15)
    def confirm_sale_dialog(self) -> OperationRoundResult:
        """只在新的弹窗截图中核对各品质格数，避免同一帧重复计错。"""
        if blocked := self._check_frame():
            return blocked
        if (self._warehouse_before is None or self._selected != self._planned_indices
                or not self._preview_requested or self._confirmation_sent):
            return self.round_fail('本局待售记录不完整或已经确认，停止并保留现场')
        if not self._has_area('出售确认标题'):
            return self.round_wait('等待出售确认弹窗', wait=0.5)
        self._preview_frame = self.last_screenshot.copy()
        verify = verify_sale_preview(self.last_screenshot, self.planned)
        if not verify.ok:
            self._preview_mismatch_frames += 1
            if self._preview_mismatch_frames < self._PREVIEW_CONTENT_FAIL_FRAMES:
                return self.round_wait(f'{verify.reason}，等待确认弹窗稳定后复核', wait=0.5)
            self._save_preview('BagelSalePreviewMismatch')
            return self.round_fail(f'{verify.reason}，拒绝确认出售并保留现场')
        self._preview_mismatch_frames = 0
        button = warehouse_button_center(self, '出售弹窗确认')
        if button is None:
            return self.round_retry('未识别唯一的出售弹窗确认按钮', wait=0.5)
        if not self._active():
            return self.round_fail('本局出售已中断，未确认出售')
        if dry_run.checkpoint(self, '贝果-出售'):
            return self.round_fail('调试演练停止')
        self._confirmation_sent = True
        if not self.ctx.controller.click(button):
            return self.round_fail('出售确认未核实送达，停止并保留现场')
        log.info('贝果本局出售核对通过：%s 格', verify.preview_count)
        self._waiting_since = self.operation_usage_time
        return self.round_success('出售弹窗确认', wait=1.0)

    def _sale_state(self) -> str:
        """先判弹窗再判主界面，避免点穿被遮挡的底栏。"""
        if self._has_area('出售获得标题'):
            return '获得硬币弹窗' if self._has_area('出售获得货币') else '未确认的获得弹窗'
        if self._has_area('出售确认标题'):
            return '出售确认弹窗'
        if self._warehouse_idle():
            return '仓库主界面'
        return self._sell_bar() or '未知画面'

    def _close_gain(self) -> OperationRoundResult:
        """只点击一次「获得」确认，并记录本次出售硬币数。"""
        if self._gain_closed:
            return self.round_wait('等待关闭出售获得提示', wait=0.5)
        if self.sale_coins is None:
            self.sale_coins = parse_value(read_area(
                self.ctx, self.last_screenshot, '贝果-仓库', '出售获得数量',
            ))
        result = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-仓库', '出售获得确认',
            pre_delay=0.15, retry_wait=0.5,
        )
        if result.is_success:
            self._gain_closed = True
            return self.round_wait('等待关闭出售获得提示', wait=0.5)
        return result

    def _verify_after_sale(self) -> OperationRoundResult:
        """确认待售格清空、保留格仍在，且右侧仓库旧库存未减少。"""
        if self._warehouse_before is None:
            return self.round_fail('出售后无法核对仓库占用，停止并保留现场')
        warehouse_after = self._warehouse_count()
        if warehouse_after is None:
            return self._recheck_warehouse('出售后无法核对仓库占用')
        if warehouse_after[1] != self._warehouse_before[1]:
            return self._recheck_warehouse('出售前后仓库总容量不一致')
        if warehouse_after[0] < self._warehouse_before[0]:
            return self.round_fail(
                f'出售后仓库占用下降（{self._warehouse_before[0]} -> {warehouse_after[0]}），停止并保留现场',
            )
        occupied_after = sale_occupied_indices(self.ctx, self.last_screenshot)
        if occupied_after is None:
            return self._recheck_warehouse('出售后本局物品状态不明')
        if occupied_after != self._expected_after:
            return self._recheck_warehouse('出售后本局物品占用不符')
        log.info(
            '贝果本局出售核验：售出 %s 格，保留 %s 格，仓库占用 %s -> %s',
            len(self.planned), len(occupied_after), self._warehouse_before[0], warehouse_after[0],
        )
        return self.round_success(
            self.STATUS_DONE,
            data={'sale_coins': self.sale_coins, 'sold_count': len(self.planned)},
        )

    @node_from(from_name='核对并确认出售弹窗', status='出售弹窗确认')
    @operation_node(name='等待回到仓库')
    def wait_idle_after_sell(self) -> OperationRoundResult:
        """确认出售后处理获得提示，回到主界面并核验仅本局物品被售出。"""
        if self.operation_usage_time - self._waiting_since >= 20:
            self._save_preview()
            return self.round_fail(f'确认出售后等待超时，最后停在{self._state}，停止并保留现场')
        if blocked := self._check_frame():
            return blocked
        stamp = self.last_screenshot_time
        state = self._sale_state()
        if state != self._state or not self._frames:
            self._state, self._state_since, self._frames = state, stamp, 0
        self._frames += 1
        if state == '获得硬币弹窗':
            return self._close_gain()
        if state == '仓库主界面':
            verified = self._verify_after_sale()
            if verified.is_fail:
                self._save_preview()
            return verified
        if (
            state == '未选物品的出售界面'
            and not self._cancelled_empty
            and self._frames >= 3
            and stamp - self._state_since >= 2
        ):
            result = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-仓库', '取消出售', success_wait=0.8,
            )
            if not result.is_success:
                return self.round_fail('无法退出空出售界面，停止并保留现场')
            self._cancelled_empty = True
            return self.round_wait('已退出空出售界面，等待核对仓库', wait=0.5)
        return self.round_wait(f'确认出售后仍在{state}，等待回到仓库', wait=0.5)
