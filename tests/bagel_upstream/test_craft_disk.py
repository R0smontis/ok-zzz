# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_craft_disk.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from unittest.mock import Mock

import pytest
from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum


def test_craft_disk_parsers() -> None:
    """解析常规存盘数、合成按钮次数与预览合成数量。"""
    from zzz_od.application.bagel.operation.craft_disk import (
        parse_craftable_button_count,
        parse_disk_count,
        parse_preview_craft_count,
    )

    assert parse_disk_count('10') == 10
    assert parse_disk_count('0') == 0
    assert parse_disk_count(' 3 ') == 3
    assert parse_disk_count('10/16') is None
    assert parse_craftable_button_count('合成(3)') == 3
    assert parse_craftable_button_count('合成（0）') == 0
    assert parse_craftable_button_count('取消合成') is None
    assert parse_craftable_button_count('合成') is None
    assert parse_preview_craft_count('共计合成高级存盘数量: 3') == 3
    assert parse_preview_craft_count('共计合成高级存盘数量：12') == 12
    assert parse_preview_craft_count('无数字') is None


def test_craft_disk_skip_and_cancel_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """常规存盘不足、缺少迷宫存盘、一键合成无弹窗与硬币不足时均安全取消并返回主页面。"""
    from zzz_od.application.bagel.operation.craft_disk import (
        CONFIRM_MAX_CLICKS,
        ONE_KEY_CRAFT_MAX_ATTEMPTS,
        BagelCraftDisk,
    )

    ok = OperationRoundResult(result=OperationRoundResultEnum.SUCCESS)
    miss = OperationRoundResult(result=OperationRoundResultEnum.RETRY)

    # 1. 解算中心无「可合成」且常规存盘 < 3 时连续两帧复核后跳过
    op = BagelCraftDisk(Mock())
    op.handle_init()
    monkeypatch.setattr(op, '_in_disk_warehouse', lambda: False)
    monkeypatch.setattr(op, '_in_decode_center', lambda: True)
    monkeypatch.setattr(op, 'round_by_find_area', lambda _img, _s, _a: miss)
    monkeypatch.setattr('zzz_od.application.bagel.operation.craft_disk.screen.read_area', lambda *_args: '2')
    assert op.open_disk_warehouse().result == OperationRoundResultEnum.WAIT
    res = op.open_disk_warehouse()
    assert res.is_success and res.status == '无需合成'

    # 2. 合成模式下显示「缺少迷宫存盘」直接跳过
    op2 = BagelCraftDisk(Mock())
    op2.handle_init()
    monkeypatch.setattr(op2, '_preview_open', lambda: False)
    monkeypatch.setattr(op2, '_gain_open', lambda: False)
    monkeypatch.setattr(op2, 'round_by_find_area', lambda _img, _s, a: ok if a == '缺少迷宫存盘' else miss)
    res2 = op2.click_one_key_craft()
    assert res2.is_success and res2.status == '无需合成'

    # 3. 连续点击「一键合成」未弹出预览，按无可合成跳过
    op3 = BagelCraftDisk(Mock())
    op3.handle_init()
    monkeypatch.setattr(op3, '_preview_open', lambda: False)
    monkeypatch.setattr(op3, '_gain_open', lambda: False)
    monkeypatch.setattr(op3, 'round_by_find_area', lambda *_args: miss)
    monkeypatch.setattr(op3, 'round_by_find_and_click_area', lambda *_args: ok)
    for _ in range(ONE_KEY_CRAFT_MAX_ATTEMPTS):
        assert op3.click_one_key_craft().result == OperationRoundResultEnum.WAIT
    res3 = op3.click_one_key_craft()
    assert res3.is_success and res3.status == '无需合成'

    # 4. 预览弹窗确认多次仍未关闭（硬币不足），OCR 点击「取消」并安全返回主页面
    op4 = BagelCraftDisk(Mock())
    op4.handle_init()
    clicked_areas: list[tuple[str, str]] = []
    monkeypatch.setattr(op4, '_gain_open', lambda: False)
    monkeypatch.setattr(op4, '_preview_open', lambda: True)
    monkeypatch.setattr('zzz_od.application.bagel.operation.craft_disk.screen.read_area', lambda *_args: '共计合成高级存盘数量: 3')

    def fake_click(_img, screen_name: str, area_name: str) -> OperationRoundResult:
        clicked_areas.append((screen_name, area_name))
        return ok

    monkeypatch.setattr(op4, 'round_by_find_and_click_area', fake_click)
    for _ in range(CONFIRM_MAX_CLICKS):
        assert op4.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    res4 = op4.confirm_craft_preview()
    assert res4.is_success and res4.status == '取消合成'
    assert clicked_areas[-1] == ('贝果-存盘仓库', '一键合成取消')

    monkeypatch.setattr(op4, '_at_main_page', lambda: True)
    end4 = op4.return_to_hub()
    assert end4.is_success and end4.status == BagelCraftDisk.STATUS_SKIPPED_COINS
