# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/store_carried.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import time
from math import isfinite
from typing import TYPE_CHECKING

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from src.navigation.common import in_rect, norm_text, ocr_rows

from ..defs import pad_driven
from ..vision.screen import (
    parse_capacity_pair,
    read_area,
    warehouse_sale_state,
)
from ..vision.slots import (
    WAREHOUSE_SAFE_CENTERS,
    inspect_safe_slots,
)
from .transfer import BagelTransferOperation

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.geometry.point import Point
    from onedragon.base.operation.operation import Operation
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


def warehouse_button_center(op: Operation, name: str, screen_name: str = '贝果-仓库') -> Point | None:
    """先定位按钮，调用方在 OCR 结束后复核操作是否中断，最后才发送输入。"""
    area = op.ctx.screen_loader.get_area(screen_name, name)
    if area is None or not area.can_match or not area.text:
        return None
    rows = ocr_rows(op, op.last_screenshot, area.rect, crop_first=True, color_range=area.color_range)
    target = norm_text(gt(area.text, 'game'))
    centers = [row.center for row in rows if norm_text(row.data) == target and in_rect(row.center, area.rect)]
    return centers[0] if len(centers) == 1 else None


def read_carried_backpack(ctx: ZContext, screen: MatLike) -> tuple[int, int] | None:
    """普通背包可随仓库布局下移，容量必须和标题在同一行，排除活动背包。"""
    matches = ctx.ocr_service.get_ocr_result_list(screen, rect=Rect(180, 90, 850, 780), crop_first=True)
    candidates: list[tuple[int, int]] = []
    for label in matches:
        if '背包' not in label.data or not (180 < label.center.x < 850 and 90 < label.center.y < 780):
            continue
        row = sorted((match for match in matches
                      if 180 < match.center.x < 850 and abs(match.center.y - label.center.y) <= 12),
                     key=lambda match: match.x)
        text = ''.join(match.data for match in row)
        if '活动背包' in text.replace(' ', ''):
            continue
        pair = parse_capacity_pair(text)
        if pair is not None:
            candidates.append(pair)
    return candidates[0] if len(candidates) == 1 else None


class BagelStoreCarried(BagelTransferOperation):
    """通过仓库左下批量按钮转存携带物，两个容器清空后仍停在仓库。"""

    def __init__(
        self, ctx: ZContext, *, return_on_remaining: bool = False, click_when_empty: bool = False,
        prepare_counts: tuple[tuple[int, int], tuple[int, int]] | None = None,
    ) -> None:
        """传入备战页的背包和箱子读数时仅用手柄，两个容器都清空才返回成功。"""
        super().__init__(ctx, op_name='贝果-批量转存携带物')
        self.prepare_counts = prepare_counts
        self.return_on_remaining: bool = return_on_remaining and prepare_counts is None
        self.click_when_empty: bool = click_when_empty and prepare_counts is None
        self.before_counts: tuple[int, int, int, int, int] | None = None

    def handle_init(self) -> None:
        """清除上一轮转存的数量基线。"""
        super().handle_init()
        self.before_counts = None

    @operation_node(name='批量转存携带物', is_start_node=True)
    def store_next(self) -> OperationRoundResult:
        """核对携带物后批量入仓；输入只发送一次，回读两个容器都清空才完成。"""
        generation, use_pad = self.pause_generation, pad_driven(self.ctx)
        preparing = self.prepare_counts is not None
        if preparing and (not use_pad or (generation and not self.pending)):
            return self.transfer_fail('备战仓库操作中断，请重新核对战备')
        stamp = self.last_screenshot_time
        if (type(stamp) not in (int, float) or not isfinite(stamp) or stamp <= 0
                or (self._stable_frame is not None and stamp <= self._stable_frame)):
            self._stable_signature = None
            return self.read_again('等待仓库新画面')
        sale_state = warehouse_sale_state(self.ctx, self.last_screenshot)
        if sale_state is not None:
            self._stable_signature = None
            return self.transfer_fail(f'检测到仓库出售状态（{sale_state}），停止并保留现场')
        if preparing:
            from src.navigation import bagel as nav
            if not nav.prepare_warehouse_visible(self, self.last_screenshot):
                self._stable_signature = None
                return self.read_again('等待确认备战仓库和长按入库提示')
            capacity = nav.warehouse_capacity(self, self.last_screenshot)
        else:
            button = warehouse_button_center(self, '放入仓库')
            if button is None:
                self._stable_signature = None
                return self.read_again('未识别仓库主画面')
            capacity = read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')
        backpack = read_carried_backpack(self.ctx, self.last_screenshot)
        warehouse = parse_capacity_pair(capacity)
        safe = inspect_safe_slots(self.last_screenshot, WAREHOUSE_SAFE_CENTERS)
        if (generation != self.pause_generation or not self.ctx.run_context.is_context_running
                or pad_driven(self.ctx) != use_pad):
            self._stable_signature = None
            if preparing:
                return self.transfer_fail('备战仓库核对中断，停止转存')
            return self.round_wait('等待恢复后重新核对仓库', wait=0.5)
        if backpack is None or warehouse is None or safe is None:
            self._stable_signature = None
            return self.read_again('无法完整识别背包、安全箱或仓库数量')
        safe_count = len(safe.occupied)
        self.observation = f'背包 {backpack[0]}/{backpack[1]}，安全箱 {safe_count} 格，仓库 {warehouse[0]}/{warehouse[1]}'
        if self.prepare_counts is not None:
            expected_backpack, expected_safe = self.prepare_counts
            if backpack[1] != expected_backpack[1] or safe.capacity != expected_safe[1]:
                return self.transfer_fail('仓库容器容量与备战页不符')
            if not self.pending and (backpack[0], safe_count) != (expected_backpack[0], expected_safe[0]):
                return self.transfer_fail('仓库携带物数量与备战页不符')
        counts = (backpack[0], safe_count, warehouse[0], backpack[1], warehouse[1])
        # 普通背包只核验数字；安全箱没有占用数字，仍按格子状态核验。
        signature = (*counts, safe)
        if not self.stable_slots(signature):
            if self.pending:
                return self.wait_transfer('等待转存后读数稳定')
            return self.read_again('等待仓库读数稳定')
        if self.pending:
            self.read_misses = 0
            return self.confirm_transfer(counts)
        if backpack[0] == 0 and safe_count == 0 and not self.click_when_empty:
            return self.round_success('携带物已全部转存', data={'moved': self.moved, 'warehouse': warehouse})
        if warehouse[0] >= warehouse[1] and not self.return_on_remaining:
            return self.transfer_fail(f'仓库已满 {warehouse[0]}/{warehouse[1]}')
        if preparing:
            from src.controls import gamepad
            from .deposit import DEPOSIT_PAD_HOLD_SECONDS

            if self.pause_generation or not pad_driven(self.ctx) or not self.ctx.run_context.is_context_running:
                return self.transfer_fail('备战仓库操作中断，请重新核对战备')
            # [INFERENCE] 备战仓库沿用结算页长按 A 0.9 秒的操作，尚未实机核验。
            if not gamepad.press(self.ctx, 'a', DEPOSIT_PAD_HOLD_SECONDS):
                return self.transfer_fail('备战入库手柄输入未确认送达，停止转存')
        elif not self.ctx.controller.click(button):
            return self.transfer_fail('点击放入仓库失败')
        self.before_counts = counts
        self.source_label = '背包和安全箱批量入仓'
        self.read_misses = 0
        self.pending = True
        self.pending_checks = 0
        self.pending_started = time.monotonic()
        self._stable_signature = None
        log.info('贝果携带物入仓：%s；有残留时返回结算=%s，空包仍点击=%s',
                 self.observation, self.return_on_remaining, self.click_when_empty)
        return self.round_wait('等待批量入仓结果', wait=0.5)

    def confirm_transfer(self, counts: tuple[int, int, int, int, int]) -> OperationRoundResult:
        """两个容器全部清空才完成；允许堆叠，部分转存停止且不补点。"""
        before = self.before_counts
        if before is None:
            return self.transfer_fail('缺少转存前数量')
        if counts[3:] != before[3:] or counts[2] < before[2]:
            return self.transfer_fail(f'转存前后容量或仓库占用异常 {before} -> {counts}')
        if counts[:2] == (0, 0):
            self.moved += before[0] + before[1]
            self.pending = False
            log.info('贝果携带物入仓确认：背包=%s -> 0，安全箱=%s -> 0，仓库=%s -> %s/%s',
                     before[0], before[1], before[2], counts[2], counts[4])
            return self.round_success('携带物已全部转存', data={'moved': self.moved, 'warehouse': (counts[2], counts[4])})
        # 仓库有空位且携带数量未变，只能说明结果尚未确认，不能提前交给出售。
        if counts[:2] == before[:2] and counts[2] < counts[4]:
            return self.wait_transfer('入仓操作后物品未完整转出，等待核对')
        if self.return_on_remaining and counts[0] <= before[0] and counts[1] <= before[1]:
            self.pending = False
            self.moved += before[0] + before[1] - counts[0] - counts[1]
            return self.round_success('仓库已满', data={
                'safe_count': counts[1], 'backpack_count': counts[0], 'moved': self.moved,
            })
        if counts[0] <= before[0] and counts[1] <= before[1] and counts[:2] != before[:2]:
            self.moved += before[0] + before[1] - counts[0] - counts[1]
            return self.transfer_fail(f'仅部分入仓 {before[:2]} -> {counts[:2]}，停止核对剩余物资')
        if counts[:2] != before[:2]:
            return self.transfer_fail(f'携带物数量变化异常 {before[:2]} -> {counts[:2]}')
        return self.wait_transfer('入仓操作后物品未完整转出，等待核对')
