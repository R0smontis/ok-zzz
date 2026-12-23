# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_claim_auction_coin.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from unittest.mock import Mock
from zzz_od.application.bagel.operation.claim_auction_coin import BagelClaimAuctionCoin


def _claim_op() -> BagelClaimAuctionCoin:
    """构造不依赖真实控制器的 BagelClaimAuctionCoin 实例。"""
    op = BagelClaimAuctionCoin(Mock())
    op.last_screenshot = object()
    op.last_screenshot_time = 1.0
    op.round_wait = Mock(side_effect=lambda status=None, wait=None: ('wait', status))
    op.round_retry = Mock(side_effect=lambda status=None, wait=None: ('retry', status))
    op.round_success = Mock(side_effect=lambda status=None, wait=None: ('success', status))
    op.round_fail = Mock(side_effect=lambda status=None, wait=None: ('fail', status))
    return op


def test_enter_auction_clicks_entry_on_hub() -> None:
    """停在主页面且存在拍卖大亨入口时，点击并等待前往空洞消失。"""
    op = _claim_op()
    op._at_main_page = Mock(return_value=True)
    op._has = Mock(side_effect=lambda area, screen=None: area == '拍卖大亨' and screen == '贝果计划-主页面')
    op.round_by_find_and_click_area = Mock(return_value=Mock(is_success=True))

    result = op.enter_auction()

    assert result == ('success', BagelClaimAuctionCoin.STATUS_ENTERED)
    op.round_by_find_and_click_area.assert_called_once_with(
        op.last_screenshot,
        '贝果计划-主页面',
        '拍卖大亨',
        until_not_find_all=[('贝果计划-主页面', '前往空洞')],
        pre_delay=0.15,
        success_wait=0.8,
        retry_wait=0.5,
    )


def test_enter_auction_skips_when_entry_missing() -> None:
    """主页面持续未见拍卖大亨入口时跳过，不阻塞正常跑图。"""
    op = _claim_op()
    op._at_main_page = Mock(return_value=True)
    op._has = Mock(return_value=False)

    for _ in range(3):
        assert op.enter_auction() == ('wait', '等待识别拍卖大亨入口')
    assert op.enter_auction() == ('success', BagelClaimAuctionCoin.STATUS_SKIPPED)


def test_confirm_daily_coins_with_popup_then_lobby() -> None:
    """弹出获得 300000 竞拍硬币后点击确定，再回到大厅界面完成确认。"""
    op = _claim_op()
    op._has = Mock(
        side_effect=lambda area, screen=None: (
            screen == '贝果-拍卖大亨' and area in ('获得标题', '获得货币')
        ),
    )
    op.round_by_find_and_click_area = Mock(return_value=Mock(is_success=True))

    assert op.confirm_daily_coins() == ('wait', '已点击每日竞拍硬币确认按钮')
    op.round_by_find_and_click_area.assert_called_once()

    op._has = Mock(
        side_effect=lambda area, screen=None: (
            screen == '贝果-拍卖大亨' and area in ('标题', '匹配')
        ),
    )
    assert op.confirm_daily_coins() == ('success', BagelClaimAuctionCoin.STATUS_CLAIMED)


def test_confirm_daily_coins_when_already_claimed_no_popup() -> None:
    """当天已在游戏内手动领过时无弹窗，在大厅短等 3 帧后直接返回。"""
    op = _claim_op()
    op._has = Mock(
        side_effect=lambda area, screen=None: (
            screen == '贝果-拍卖大亨' and area in ('标题', '匹配')
        ),
    )

    assert op.confirm_daily_coins() == ('wait', '等待确认拍卖大亨每日竞拍硬币弹窗')
    op.last_screenshot_time += 0.6
    assert op.confirm_daily_coins() == ('wait', '等待确认拍卖大亨每日竞拍硬币弹窗')
    op.last_screenshot_time += 0.6
    assert op.confirm_daily_coins() == ('success', BagelClaimAuctionCoin.STATUS_ALREADY_CLAIMED)


def test_return_to_hub_clicks_back_until_main_page() -> None:
    """在拍卖大亨大厅点击返回，确认回到贝果计划-主页面后结束。"""
    op = _claim_op()
    op._confirm_clicks = 1
    op._at_main_page = Mock(return_value=False)
    op._has = Mock(
        side_effect=lambda area, screen=None: (
            screen == '贝果-拍卖大亨' and area in ('标题', '匹配')
        ),
    )
    op.round_by_click_area = Mock(return_value=Mock(is_success=True))

    assert op.return_to_hub() == ('wait', '已点击拍卖大亨返回，等待回到贝果主页面')
    op.round_by_click_area.assert_called_once_with('贝果-拍卖大亨', '返回', pre_delay=0.15)

    op._at_main_page = Mock(return_value=True)
    assert op.return_to_hub() == ('success', BagelClaimAuctionCoin.STATUS_CLAIMED)


def test_lobby_needs_three_consecutive_fresh_frames() -> None:
    op = _claim_op()
    for stamp, lobby in [(1, True), (2, True), (3, False), (4, True), (4, True), (5, True), (6, True)]:
        op.last_screenshot_time = stamp
        op._has = lambda area, screen, lobby=lobby: lobby and area in ('标题', '匹配')
        assert op.confirm_daily_coins()[0] == ('success' if stamp == 6 else 'wait')


def test_late_popup_counts_as_claimed_after_return() -> None:
    op = _claim_op()
    op._at_main_page = Mock(side_effect=[False, False, True])
    op.round_by_find_and_click_area = Mock(return_value=Mock(is_success=True))
    op.round_by_click_area = Mock(return_value=Mock(is_success=True))
    op._has = lambda area, screen: area in ('获得标题', '获得货币')
    assert op.return_to_hub()[0] == 'wait'
    op._has = lambda area, screen: area in ('标题', '匹配')
    assert op.return_to_hub()[0] == 'wait'
    assert op.return_to_hub() == ('success', BagelClaimAuctionCoin.STATUS_CLAIMED)
    op.round_by_find_and_click_area.assert_called_once()
    op.round_by_click_area.assert_called_once()
