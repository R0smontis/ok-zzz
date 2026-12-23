# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_buy_keycard.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""自动买卡：按仓库空位和本次额度分配各房间张数（#91、#157），兑换数量核对与多房间连续购买。"""

from unittest.mock import Mock, call

import pytest
from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum

from zzz_od.application.bagel.operation.buy_keycard import (
    CARD_NAME_MIN_SCORE,
    CONFIRM_BUTTON_POS,
    DIALOG_COUNT_RECT,
    DIALOG_ITEM_RECT,
    ORDER_MAX_COUNT,
    PLUS_BUTTON_POS,
    BagelBuyKeycard,
    card_title_score,
    plan_keycard_orders,
)


def test_plan_keycard_orders_slots_quota_and_bounds() -> None:
    """按空位、额度与单笔上限分配各房间张数：多房间轮流分，读不到空位只买 1 张。"""
    # 单房间受空位与单笔上限约束
    assert plan_keycard_orders([('a', 10)], 999, (270, 280)) == [('a', 10)]
    assert plan_keycard_orders([('a', 10)], 999, (279, 280)) == [('a', 1)]
    assert plan_keycard_orders([('a', 40)], 999, (0, 280)) == [('a', ORDER_MAX_COUNT)]
    assert plan_keycard_orders([], 5, (0, 280)) == []

    # 多房间共享空位：够时各买所需，不够时一张一张轮流分，满仓不买，空位未知买 1 张
    for capacity, expected in (
        ((200, 280), [('a', 5), ('b', 4), ('c', 3)]),
        ((273, 280), [('a', 3), ('b', 2), ('c', 2)]),
        ((280, 280), []),
        (None, [('a', 1)]),
    ):
        assert plan_keycard_orders([('a', 5), ('b', 4), ('c', 3)], 999, capacity) == expected

    # 本次剩余额度同样一张一张轮流分，0 额度不买
    for quota, expected in ((7, [('a', 4), ('b', 3)]), (5, [('a', 3), ('b', 2)]), (0, [])):
        assert plan_keycard_orders([('a', 5), ('b', 5)], quota, (0, 280)) == expected


def test_interrupted_exchange_does_not_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    """任一加号丢失或运行被打断后，停止加量并保留未确认的兑换。"""
    monkeypatch.setattr('zzz_od.application.bagel.operation.buy_keycard.time.sleep', lambda _seconds: None)
    for interruption in ('停止', '点击失败'):
        ctx = Mock()
        ctx.run_context.is_context_stop = False
        ctx.run_context.is_context_running = True
        op = BagelBuyKeycard(ctx, [('目标房间', 2)])
        monkeypatch.setattr(op, '_dialog_open', lambda: True)

        def first_click(point: Point, *, mode: str = interruption, cur_ctx: Mock = ctx) -> bool:
            assert point == PLUS_BUTTON_POS
            if mode == '停止':
                cur_ctx.run_context.is_context_stop = True
                cur_ctx.run_context.is_context_running = False
            return mode != '点击失败'

        ctx.controller.click.side_effect = first_click
        assert op.confirm_exchange().is_fail, interruption
        ctx.controller.click.assert_called_once_with(PLUS_BUTTON_POS)


def test_exchange_confirms_once_without_extra_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    """弹窗只认一次；每个加号成功后才提交一次兑换。"""
    ctx = Mock()
    ctx.run_context.is_context_stop = False
    ctx.run_context.is_context_running = True
    op = BagelBuyKeycard(ctx, [('目标房间', 5)])
    dialog = Mock(return_value=True)
    monkeypatch.setattr(op, '_dialog_open', dialog)
    monkeypatch.setattr('zzz_od.application.bagel.operation.buy_keycard.time.sleep', lambda _seconds: None)
    assert op.confirm_exchange().is_success
    dialog.assert_called_once_with()
    ctx.controller.screenshot.assert_not_called()
    assert ctx.controller.click.call_args_list == [call(PLUS_BUTTON_POS)] * 4 + [call(CONFIRM_BUTTON_POS)]


def test_resume_only_confirms_verified_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    """加号后即使很快恢复，也要重读实际商品及两处数量，按差额加量，不一致或超量拒确认。"""
    monkeypatch.setattr('zzz_od.application.bagel.operation.buy_keycard.time.sleep', lambda _seconds: None)
    cases = (
        ('目标房间 ×3', '兑换数量 ×3', 2),
        ('目标房间 ×5', '兑换数量 ×5', 0),
        ('另一房间 ×5', '兑换数量 ×5', None),
        ('目标房间 ×3', '兑换数量 ×5', None),
        ('目标房间 ×6', '兑换数量 ×6', None),
    )
    for product, label, extra_clicks in cases:
        ctx = Mock()
        ctx.run_context.is_context_stop = False
        ctx.run_context.is_context_running = True
        op = BagelBuyKeycard(ctx, [('目标房间', 5)])
        monkeypatch.setattr(op, '_dialog_open', lambda: True)
        screenshot = Mock()
        monkeypatch.setattr(op, 'screenshot', screenshot)
        ocr = Mock(side_effect=[[product], [label], ['目标房间×5'], ['兑换数量×5']])
        monkeypatch.setattr(op, '_ocr_texts', ocr)

        def pause_after_plus(point: Point, *, cur_op: BagelBuyKeycard = op) -> bool:
            assert point == PLUS_BUTTON_POS
            cur_op._on_pause()
            return True

        ctx.controller.click.side_effect = pause_after_plus
        assert op.confirm_exchange().result == OperationRoundResultEnum.WAIT
        ctx.controller.click.assert_called_once_with(PLUS_BUTTON_POS)
        ctx.controller.click.reset_mock(side_effect=True)
        result = op.confirm_exchange()
        assert screenshot.called
        assert ocr.call_args_list[0] == call(DIALOG_ITEM_RECT)
        if extra_clicks is None:
            assert result.is_fail, (product, label)
            ctx.controller.click.assert_not_called()
        else:
            assert result.is_success, (product, label)
            assert ocr.call_args_list[1] == call(DIALOG_COUNT_RECT)
            assert ctx.controller.click.call_args_list == (
                [call(PLUS_BUTTON_POS)] * extra_clicks + [call(CONFIRM_BUTTON_POS)]
            )


# 3.4 门卡专柜两屏商品标题的 OCR 结果（screens/shop_keycard_counter.webp 为第一屏）。
# 第二屏「无力野人镇仓储中心二层板房」折行，只读到前 12 字和单独一个「房」。
SHOP_PAGES: list[list[str]] = [
    ['顶层「魂龛」主机区', '中层供电中心设备间', '巴哈姆特仓库二层', '光映中心顶层会议室', '中层研究区保藏室',
     '中层7号样本收押区', '中层研究区净化室', '底层仓库保管室', '底层设备配件室', '无力野人镇芝邦邦餐厅'],
    ['风蚀公路加油站', '无力野人镇仓储中心二层板', '房', '绮梦沙滩魅影水族馆西门', '风蚀公路汽车旅馆二层',
     '六昏街录像店一楼', '白鸽二期工程顶层', '光映中心二层会客室', '光映中心一层休息室'],
]
CARD_NAMES: list[str] = [
    '顶层「魂龛」主机区', '中层供电中心设备间', '巴哈姆特仓库二层', '光映中心顶层会议室', '中层研究区保藏室',
    '中层7号样本收押区', '中层研究区净化室', '底层仓库保管室', '底层设备配件室', '无力野人镇芝邦邦餐厅',
    '风蚀公路加油站', '无力野人镇仓储中心二层板房', '绮梦沙滩魅影水族馆西门', '风蚀公路汽车旅馆二层',
    '六昏街录像店一楼', '白鸽二期工程顶层', '光映中心二层会客室', '光映中心一层休息室',
]


def test_card_title_only_matches_own_card() -> None:
    """每屏只命中目标卡自己的标题；目标不在这一屏时不命中名字相近的其他卡（#139）。"""
    for target in CARD_NAMES:
        for page in SHOP_PAGES:
            hits = [text for text in page if card_title_score(text, target) >= CARD_NAME_MIN_SCORE]
            on_page = any(target.startswith(text) and len(text) > 1 for text in page)
            assert len(hits) == (1 if on_page else 0), (target, hits)


def test_multiple_orders_buy_in_one_visit(monkeypatch: pytest.MonkeyPatch) -> None:
    """一笔买完后不离开商店：记下买到的张数，滑回列表顶部，再找下一个房间。"""
    ctx = Mock()
    op = BagelBuyKeycard(ctx, [('房间甲', 3), ('房间乙', 2)])
    monkeypatch.setattr(op, '_ocr_texts', Mock(return_value=[]))
    monkeypatch.setattr(op, '_dialog_open', Mock(return_value=False))
    monkeypatch.setattr(op, '_in_shop', Mock(return_value=True))
    monkeypatch.setattr(op, '_at_main_page', Mock(return_value=False))
    op._scroll_count = 2
    assert op.finish_and_return().result == OperationRoundResultEnum.WAIT
    result = op.finish_and_return()
    assert result.is_success and result.status == '购买下一个房间的房卡'
    assert op.bought == [('房间甲', 3)]
    assert (op.room_name, op.count) == ('房间乙', 2)
    ctx.controller.click.assert_not_called()

    monkeypatch.setattr(op, '_match_card_rect', Mock(return_value=None))
    for _ in range(3):
        assert op.find_and_select_card().result == OperationRoundResultEnum.WAIT
    drags = [(drag.kwargs['start'].tuple(), drag.kwargs['end'].tuple()) for drag in ctx.controller.drag_to.call_args_list]
    assert drags == [((1100, 250), (1100, 750))] * 3

    op._gain_seen = True
    result = op.finish_and_return()
    assert op.bought == [('房间甲', 3), ('房间乙', 2)]
    assert result.result == OperationRoundResultEnum.WAIT
    ctx.controller.click.assert_called_once()
