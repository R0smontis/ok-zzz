# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/clean.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING

import numpy as np
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import CLEAN_QUALITIES, CLEAN_TYPES, pad_driven
from ..stats import parse_value
from ..vision.screen import (
    parse_capacity_pair,
    parse_filter_count,
    read_area,
)
from ..vision.slots import safe_occupied_indices
from .operation import BagelOperation
from .store_carried import warehouse_button_center

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

# 所有按钮都须核对，不能随默认方案缩小，否则会漏掉上一步留下的选中项。
FILTER_AREAS: tuple[str, ...] = tuple(
    f'筛选-{name}' for name in ('全部', *CLEAN_TYPES, *CLEAN_QUALITIES)
)
# 选中底色覆盖大片按钮；未选中的彩色图标（门禁卡实测约 0.025）不能当成过渡态。
_FILTER_SELECTED_MIN: float = 0.2
_FILTER_UNSELECTED_MAX: float = 0.08


class BagelCleanWarehouse(BagelOperation):
    """执行显式指定的一步出售，逐项核对快速选择并确认出售结果。"""

    STATUS_SKIPPED: str = '没有可出售物品'
    STATUS_DONE: str = '确认出售已完成'

    def __init__(
        self, ctx: ZContext, filter_areas: tuple[str, ...],
        *, allow_safe_items: bool = False,
    ) -> None:
        """入仓后调用；不点整理，不点自动转化货币。"""
        super().__init__(ctx, op_name='贝果-仓库清理', timeout_seconds=90)
        if len(set(filter_areas)) != len(filter_areas) or any(name not in FILTER_AREAS or name == '筛选-全部' for name in filter_areas):
            raise ValueError('清理筛选包含重复或未知区域')
        if (not any(f'筛选-{name}' in filter_areas for name in CLEAN_TYPES)
                or not any(f'筛选-{name}' in filter_areas for name in CLEAN_QUALITIES)):
            raise ValueError('清理每一步都要同时选择类型和品质')
        self.filter_areas: frozenset[str] = frozenset(filter_areas)
        self._filter_count: int | None = None
        self._count_frame: float | None = None
        self._preview_requested_at: float | None = None
        self._filter_use_pad: bool | None = None
        self._safe_was_clear: bool = False
        self.allow_safe_items: bool = allow_safe_items
        self._safe_before: tuple[int, ...] | None = None
        self._warehouse_before: int | None = None
        self._pending_filter: str | None = None
        self._filter_clicked_at: float = 0
        self._filter_missing_frames: int = 0
        self.sale_coins: int | None = None
        """「获得」弹窗上的齿轮硬币数，只用于统计日志；读不到为 None。"""

    def handle_init(self) -> None:
        """每次执行清空勾选进度。"""
        super().handle_init()
        self._filter_count = None
        self._count_frame = None
        self._preview_requested_at = None
        self._filter_use_pad = None
        self._safe_was_clear = False
        self._safe_before = None
        self._warehouse_before = None
        self._pending_filter = None
        self._filter_clicked_at = 0
        self._filter_missing_frames = 0
        self.sale_coins = None

    def handle_pause(self) -> None:
        super().handle_pause()
        # 暂停期间玩家可能改变选中物品，不能沿用先前的出售凭据。
        self._filter_count = None
        self._count_frame = None
        self._preview_requested_at = None
        self._filter_use_pad = None

    def _newer_frame(self, previous: float | None = None) -> bool:
        stamp = self.last_screenshot_time
        return (type(stamp) in (int, float) and isfinite(stamp) and stamp > 0
                and (previous is None or stamp > previous))

    def _confirm_button(self, name: str, wait: float | None = None) -> OperationRoundResult:
        button = warehouse_button_center(self, name)
        if (self._filter_count is None or not self.ctx.run_context.is_context_running
                or self._filter_use_pad != pad_driven(self.ctx)):
            return self.round_fail('出售确认已中断')
        if button is None:
            return self.round_retry(f'未识别唯一的{name}按钮', wait=0.5)
        if name == '出售弹窗确认' and dry_run.checkpoint(self, '贝果-出售'):
            return self.round_fail('调试演练停止')
        if not self.ctx.controller.click(button):
            return self.round_fail(f'{name}未确认送达，停止并保留现场')
        self.node_clicked = True
        return self.round_success(name, wait=wait)

    def _has_area(self, area_name: str) -> bool:
        """当前帧是否命中仓库指定文字区。"""
        return self.round_by_find_area(
            self.last_screenshot, '贝果-仓库', area_name,
        ).is_success

    def _warehouse_idle(self) -> bool:
        """仓库主界面；研究站打开仓库时没有结算页的返回研究站按钮。"""
        return all(self._has_area(name) for name in ('放入仓库', '批量出售'))

    def _safe_clear(self) -> bool:
        """仅在仓库主界面核对安全箱；出售弹窗会遮挡格子。"""
        return self._warehouse_idle() and safe_occupied_indices(self.last_screenshot) == ()

    def _warehouse_count(self) -> int | None:
        """读取仓库占用；文字不清晰时不能验证腾位。"""
        pair = parse_capacity_pair(read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量'))
        return None if pair is None else pair[0]

    def _in_filter(self) -> bool:
        """快速选择弹窗是否打开。"""
        return self._has_area('快速选择标题')

    def _require_filter(self) -> OperationRoundResult | None:
        """标题缺失时只读复查，不能用单帧异常截图断言弹窗已关闭。"""
        if self._in_filter():
            self._filter_missing_frames = 0
            return None
        self._filter_missing_frames += 1
        if self._filter_missing_frames <= 3:
            return self.round_wait('快速选择暂未识别，等待新截图', wait=0.25)
        return self.round_fail('快速选择连续4帧未识别，停止并保留现场')

    def _in_sell_mode(self) -> bool:
        """已点批量出售，底栏为取消/批量选择/确认出售。"""
        return self._has_area('取消出售') and self._has_area('批量选择')

    def _filter_states(self) -> dict[str, bool] | None:
        """读取全部筛选按钮的蓝底选中态；过渡色或区域缺失时不作判断。"""
        states: dict[str, bool] = {}
        for name in FILTER_AREAS:
            area = self.ctx.screen_loader.get_area('贝果-仓库', name)
            if area is None:
                return None
            rect = area.pc_rect
            crop = self.last_screenshot[rect.y1:rect.y2, rect.x1:rect.x2]
            if crop.size == 0 or crop.ndim != 3:
                return None
            # 原生实拍：选中底色 RGB 约 (0, 145, 255)，未选中为深灰。
            blue = (crop[:, :, 0] < 80) & (crop[:, :, 1] > 80) & (crop[:, :, 2] > 180)
            ratio = float(np.mean(blue))
            if ratio >= _FILTER_SELECTED_MIN:
                states[name] = True
            elif ratio <= _FILTER_UNSELECTED_MAX:
                states[name] = False
            else:
                return None
        return states

    @operation_node(name='打开批量出售', is_start_node=True, node_max_retry_times=8)
    def open_sell(self) -> OperationRoundResult:
        """只从仓库主画面启动一轮筛选，不能接着玩家已选中的物资出售。"""
        if self._in_filter() or self._in_sell_mode() or self._has_area('出售确认标题'):
            return self.round_fail('已存在出售选择或预览，停止并保留现场')
        if self._warehouse_idle():
            self._safe_before = safe_occupied_indices(self.last_screenshot)
            if self._safe_before is None:
                return self.round_fail('安全箱格子状态不明，不能批量出售，停止并保留现场')
            if self._safe_before and not self.allow_safe_items:
                return self.round_fail('安全箱仍有物资，不能批量出售，停止并保留现场')
            self._safe_was_clear = not self._safe_before
            self._warehouse_before = self._warehouse_count()
            if self._warehouse_before is None:
                return self.round_fail('出售前无法读取仓库占用，停止并保留现场')
        else:
            return self.round_retry('未识别仓库出售入口', wait=0.6)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-仓库', '批量出售',
            success_wait=0.8, retry_wait=0.6,
        )

    @node_from(from_name='打开批量出售', status='批量出售')
    @operation_node(name='打开快速选择', node_max_retry_times=8)
    def open_filter(self) -> OperationRoundResult:
        """打开快速选择；已打开则往下勾选。"""
        if self._in_filter():
            return self.round_success('已到快速选择')
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-仓库', '批量选择',
            success_wait=0.8, retry_wait=0.6,
        )

    @node_from(from_name='打开快速选择')
    @operation_node(name='勾选筛选', node_max_retry_times=8, timeout_seconds=25)
    def tick_filter(self) -> OperationRoundResult:
        """先取消禁止项，再补选目标项；每次点击后回读，不盲目翻转已有选择。"""
        pending = self._require_filter()
        if pending is not None:
            return pending
        states = self._filter_states()
        if self._pending_filter is not None:
            name = self._pending_filter
            if states is not None and states[name] == (name in self.filter_areas):
                self._pending_filter = None
            elif self.operation_usage_time - self._filter_clicked_at >= 3:
                return self.round_fail(f'{name}点击后未能核对目标状态，停止并保留现场')
            else:
                return self.round_wait('等待筛选状态更新', wait=0.25)
        if states is None:
            return self.round_retry('筛选状态不清晰', wait=0.5)
        # 先取消范围外的选项，避免切换步骤时暂时扩大类型与品质的组合。
        ordered = sorted(states, key=lambda name: name in self.filter_areas)
        for name in ordered:
            selected = states[name]
            if selected == (name in self.filter_areas):
                continue
            result = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-仓库', name,
                pre_delay=0.15, retry_wait=0.5,
            )
            if result.is_success:
                self._pending_filter = name
                self._filter_clicked_at = self.operation_usage_time
                return self.round_wait('等待筛选状态更新', wait=0.25)
            return result
        return self.round_success('勾选完成')

    def _checked_count(self) -> int | None:
        states = self._filter_states()
        if states is None or any(states.get(name) != (name in self.filter_areas) for name in FILTER_AREAS):
            return None
        return parse_filter_count(read_area(self.ctx, self.last_screenshot, '贝果-仓库', '筛选数量'))

    @node_from(from_name='勾选筛选', status='勾选完成')
    @operation_node(name='读取筛选数量')
    def read_count(self) -> OperationRoundResult:
        """用弹窗里的件数决定要不要点确认出售。"""
        if not self._newer_frame():
            return self.round_fail('筛选画面时间无效，停止出售')
        self._filter_use_pad = pad_driven(self.ctx)
        pending = self._require_filter()
        if pending is not None:
            return pending
        count = self._checked_count()
        if self._filter_use_pad != pad_driven(self.ctx) or not self.ctx.run_context.is_context_running:
            return self.round_fail('筛选核对已中断')
        if count is None:
            return self.round_fail('无法核对筛选条件和数量，停止并保留现场')
        self._filter_count = count
        self._count_frame = self.last_screenshot_time
        log.info('贝果出售筛选：条件=%s；命中=%s件，允许安全箱参与=%s；仓库基线=%s，安全箱基线=%s',
                 '、'.join(name.removeprefix('筛选-') for name in sorted(self.filter_areas)),
                 count, self.allow_safe_items, self._warehouse_before, self._safe_before)
        if count <= 0:
            return self.round_success('无需出售')
        return self.round_success('有待出售')

    @node_from(from_name='读取筛选数量')
    @operation_node(name='确认筛选', node_max_retry_times=8)
    def confirm_filter(self) -> OperationRoundResult:
        """点确认后必须看到快速选择关掉，才去决定是否出售。"""
        if self._filter_count is None or self._count_frame is None:
            return self.round_fail('筛选记录已失效，停止出售')
        if not self._newer_frame(self._count_frame):
            return self.round_retry('等待筛选新画面', wait=0.3)
        if self.node_clicked:
            if not self._in_filter() and self._in_sell_mode():
                return self.round_success('筛选确认')
            return self.round_retry('等待返回批量出售', wait=0.5)
        pending = self._require_filter()
        if pending is not None:
            return pending
        if self._checked_count() != self._filter_count or self._filter_count is None:
            return self.round_fail('筛选条件或数量已变化，停止出售')
        self._count_frame = self.last_screenshot_time
        result = self._confirm_button('筛选确认')
        if result.is_success:
            return self.round_wait('等待快速选择关闭', wait=0.8)
        return result

    @node_from(from_name='确认筛选', status='筛选确认')
    @operation_node(name='决定是否出售')
    def decide_sell(self) -> OperationRoundResult:
        """0 件则取消出售态；有件才点确认出售。"""
        if self._filter_count is None:
            return self.round_fail('缺少筛选数量')
        if self._filter_count <= 0:
            return self.round_success('跳过出售')
        return self.round_success('去确认出售')

    @node_from(from_name='决定是否出售', status='去确认出售')
    @operation_node(name='点击确认出售', node_max_retry_times=8)
    def click_sell(self) -> OperationRoundResult:
        """请求新的出售预览，不接管切换页面时已有的确认弹窗。"""
        if not self._filter_count or self._count_frame is None:
            return self.round_fail('筛选记录已失效，停止出售')
        if self.node_clicked:
            if self._preview_requested_at is None:
                return self.round_fail('出售预览记录已失效')
            if not self._newer_frame(self._preview_requested_at):
                return self.round_retry('等待出售预览新画面', wait=0.3)
            if self._has_area('出售确认标题'):
                return self.round_success('确认出售')
            return self.round_retry('等待出售预览', wait=0.5)
        if not self._newer_frame(self._count_frame):
            return self.round_retry('等待选中物品的新画面', wait=0.3)
        if self._has_area('出售确认标题'):
            return self.round_fail('已有其他出售预览，停止并保留现场')
        if self._in_filter() or not self._in_sell_mode():
            return self.round_retry('快速选择未关闭', wait=0.5)
        result = self._confirm_button('确认出售')
        if result.is_success:
            self._preview_requested_at = self.last_screenshot_time
            return self.round_wait('等待出售预览', wait=1.0)
        return result

    @node_from(from_name='点击确认出售', status='确认出售')
    @operation_node(name='确认出售弹窗', timeout_seconds=15)
    def confirm_sale_dialog(self) -> OperationRoundResult:
        """只确认本次已核对筛选、有件数的出售预览。"""
        if self._filter_count is None or self._filter_count <= 0:
            return self.round_fail('缺少已核对的待出售件数')
        if not self._safe_was_clear and not (self.allow_safe_items and self._safe_before is not None):
            return self.round_fail('出售前未确认安全箱清空，停止并保留现场')
        if self._warehouse_before is None:
            return self.round_fail('出售前未记录仓库占用，停止并保留现场')
        if self._preview_requested_at is None or not self._newer_frame(self._preview_requested_at):
            return self.round_fail('未核对本次出售预览，停止并保留现场')
        if not self._has_area('出售确认标题'):
            return self.round_wait('等待出售确认弹窗', wait=0.5)
        result = self._confirm_button('出售弹窗确认', wait=1.0)
        if result.is_success:
            self._preview_requested_at = None
        return result

    @node_from(from_name='确认出售弹窗', status='出售弹窗确认')
    @operation_node(name='等待回到仓库', timeout_seconds=20)
    def wait_idle_after_sell(self) -> OperationRoundResult:
        """关闭出售获得硬币提示，再核对回到仓库主界面。"""
        if self._warehouse_idle():
            safe_after = safe_occupied_indices(self.last_screenshot)
            if safe_after is None:
                return self.round_fail('出售后安全箱状态不明，停止并保留现场')
            if not self.allow_safe_items and safe_after:
                return self.round_fail('出售后安全箱出现物资，停止并保留现场')
            if self.allow_safe_items and (
                self._safe_before is None or not set(safe_after).issubset(self._safe_before)
            ):
                return self.round_fail('出售后安全箱出现新增占用，停止并保留现场')
            warehouse_after = self._warehouse_count()
            if warehouse_after is None or self._warehouse_before is None:
                return self.round_fail('出售后无法核对仓库占用，停止并保留现场')
            safe_reduced = (self.allow_safe_items and self._safe_before is not None
                            and len(safe_after) < len(self._safe_before))
            if warehouse_after > self._warehouse_before or (
                warehouse_after == self._warehouse_before and not safe_reduced
            ):
                return self.round_fail(
                    f'出售后仓库未腾位（{self._warehouse_before} -> {warehouse_after}），停止并保留现场',
                )
            log.info('贝果出售核验：筛选命中=%s件；仓库占用=%s -> %s，安全箱占用=%s -> %s；已回到仓库',
                     self._filter_count, self._warehouse_before, warehouse_after,
                     self._safe_before, safe_after)
            return self.round_success(self.STATUS_DONE, data={'sale_coins': self.sale_coins})
        if self._has_area('出售获得标题') and self._has_area('出售获得货币'):
            if self.node_clicked:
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
                return self.round_wait('等待关闭出售获得提示', wait=0.5)
            return result
        if self._in_sell_mode():
            return self.round_wait('等待出售完成', wait=0.5)
        return self.round_wait('等待回到仓库主界面', wait=0.5)

    @node_from(from_name='决定是否出售', status='跳过出售')
    @operation_node(name='取消出售', node_max_retry_times=8)
    def cancel_sell(self) -> OperationRoundResult:
        """没有可卖项时退出出售态。"""
        if self._warehouse_idle():
            return self.round_success(self.STATUS_SKIPPED)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-仓库', '取消出售',
            success_wait=0.8, retry_wait=0.6,
        )

    @node_from(from_name='取消出售', status='取消出售')
    @operation_node(name='确认已取消', timeout_seconds=10)
    def confirm_cancelled(self) -> OperationRoundResult:
        """取消后应重新看到批量出售。"""
        if self._warehouse_idle():
            return self.round_success(self.STATUS_SKIPPED)
        return self.round_wait('等待退出出售', wait=0.5)
