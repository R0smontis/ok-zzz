# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/operation/claim_auction_coin.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from .operation import BagelOperation

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


def in_auction_lobby(op: BagelOperation) -> bool:
    """正常返回和异常恢复都只在能确认大厅且没有奖励弹窗时点击返回。"""
    return (
        all(op._has(area, '贝果-拍卖大亨') for area in ('标题', '匹配'))
        and not any(op._has(area, '贝果-拍卖大亨') for area in ('获得标题', '获得货币'))
    )


class BagelClaimAuctionCoin(BagelOperation):
    """从贝果主页面进入拍卖大亨领取每日 300000 竞拍硬币后返回主页面。"""

    STATUS_ENTERED: str = '已进入拍卖大亨'
    STATUS_CLAIMED: str = '已领取每日竞拍硬币'
    STATUS_ALREADY_CLAIMED: str = '今日竞拍硬币已领取'
    STATUS_SKIPPED: str = '未见拍卖大亨入口，已跳过'
    TIMEOUT_SECONDS: int = 45

    def __init__(self, ctx: ZContext) -> None:
        """初始化每日拍卖大亨竞拍硬币领取操作。"""
        super().__init__(ctx, op_name='贝果-领取每日竞拍硬币', timeout_seconds=self.TIMEOUT_SECONDS)
        self._hub_misses: int = 0
        self._lobby_clear_frames: int = 0
        self._last_lobby_frame: float | None = None
        self._confirm_clicks: int = 0

    def handle_init(self) -> None:
        """每次执行重置识别与点击状态。"""
        super().handle_init()
        self._hub_misses = 0
        self._reset_lobby_check()
        self._confirm_clicks = 0

    def handle_resume(self) -> None:
        super().handle_resume()
        self._reset_lobby_check()

    def _reset_lobby_check(self) -> None:
        self._lobby_clear_frames = 0
        self._last_lobby_frame = None

    def _has_coin_popup(self) -> bool:
        """当前是否弹出「获得 300000 竞拍硬币」提示。"""
        return all(self._has(area, '贝果-拍卖大亨') for area in ('获得标题', '获得货币'))

    def _click_coin_confirm(self) -> OperationRoundResult:
        """识别并点击每日竞拍硬币弹窗的确定按钮。"""
        if self._confirm_clicks >= 4:
            return self.round_fail('多次点击竞拍硬币确认按钮后弹窗仍未关闭')
        result = self.round_by_find_and_click_area(
            self.last_screenshot,
            '贝果-拍卖大亨',
            '获得确认',
            pre_delay=0.15,
            retry_wait=0.5,
        )
        if result.is_success:
            self._confirm_clicks += 1
            return self.round_wait('已点击每日竞拍硬币确认按钮', wait=0.6)
        return result

    @operation_node(name='进入拍卖大亨', is_start_node=True, timeout_seconds=20, node_max_retry_times=3)
    def enter_auction(self) -> OperationRoundResult:
        """在贝果计划-主页面识别并点击右侧拍卖大亨模块。"""
        if self._has_coin_popup() or in_auction_lobby(self):
            return self.round_success(self.STATUS_ENTERED, wait=0.2)
        if not self._at_main_page():
            if self._has('前往备战', '贝果-选图'):
                return self.round_fail('当前在贝果选图页，不在贝果计划-主页面')
            if self._has('标题', '贝果计划-主页面'):
                return self.round_wait('等待贝果主页面加载完整', wait=0.5)
            return self.round_retry('未识别贝果计划-主页面', wait=0.5)
        if not self._has('拍卖大亨', '贝果计划-主页面'):
            self._hub_misses += 1
            if self._hub_misses >= 4:
                log.warning('贝果计划-主页面未见拍卖大亨入口，跳过每日竞拍硬币领取')
                return self.round_success(self.STATUS_SKIPPED, wait=0.1)
            return self.round_wait('等待识别拍卖大亨入口', wait=0.5)
        self._hub_misses = 0
        result = self.round_by_find_and_click_area(
            self.last_screenshot,
            '贝果计划-主页面',
            '拍卖大亨',
            until_not_find_all=[('贝果计划-主页面', '前往空洞')],
            pre_delay=0.15,
            success_wait=0.8,
            retry_wait=0.5,
        )
        if result.is_success:
            return self.round_success(self.STATUS_ENTERED, wait=0.2)
        return result

    @node_from(from_name='进入拍卖大亨', status=STATUS_ENTERED)
    @operation_node(name='确认每日竞拍硬币', timeout_seconds=20, node_max_retry_times=3)
    def confirm_daily_coins(self) -> OperationRoundResult:
        """弹出获得 300000 竞拍硬币后点击确定，确认到达拍卖大亨大厅界面。"""
        if self._has_coin_popup():
            self._reset_lobby_check()
            return self._click_coin_confirm()
        if not in_auction_lobby(self):
            self._reset_lobby_check()
            return self.round_wait('等待进入拍卖大亨界面', wait=0.5)
        if self._confirm_clicks:
            return self.round_success(self.STATUS_CLAIMED, wait=0.2)
        # 奖励弹窗可能晚于大厅出现，重复截图不能累计为连续三帧。
        if self._last_lobby_frame is None or self.last_screenshot_time > self._last_lobby_frame:
            self._last_lobby_frame = self.last_screenshot_time
            self._lobby_clear_frames += 1
        if self._lobby_clear_frames >= 3:
            return self.round_success(self.STATUS_ALREADY_CLAIMED, wait=0.2)
        return self.round_wait('等待确认拍卖大亨每日竞拍硬币弹窗', wait=0.6)

    @node_from(from_name='确认每日竞拍硬币')
    @operation_node(name='返回贝果主页面', timeout_seconds=20, node_max_retry_times=3)
    def return_to_hub(self) -> OperationRoundResult:
        """从拍卖大亨大厅返回贝果计划-主页面。"""
        if self._at_main_page():
            # 在返回阶段才出现的奖励也以实际点击确认的结果为准。
            status = self.STATUS_CLAIMED if self._confirm_clicks else self.STATUS_ALREADY_CLAIMED
            return self.round_success(status, wait=0.2)
        if self._has_coin_popup():
            return self._click_coin_confirm()
        if in_auction_lobby(self):
            result = self.round_by_click_area('贝果-拍卖大亨', '返回', pre_delay=0.15)
            if result.is_success:
                return self.round_wait('已点击拍卖大亨返回，等待回到贝果主页面', wait=0.8)
            return result
        return self.round_wait('等待返回贝果计划-主页面', wait=0.5)
