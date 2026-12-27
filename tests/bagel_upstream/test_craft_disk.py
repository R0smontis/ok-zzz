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
        CONFIRM_WAIT_FRAMES,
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
    for i in range(ONE_KEY_CRAFT_MAX_ATTEMPTS):
        op3.last_screenshot_time = i + 1.0
        assert op3.click_one_key_craft().result == OperationRoundResultEnum.WAIT
    res3 = op3.click_one_key_craft()
    assert res3.is_success and res3.status == '无需合成'

    # 4. 预览仅确认一次，持续未关闭时取消并返回主页面。
    op4 = BagelCraftDisk(Mock(), max_crafts=3)
    op4.handle_init()
    op4.ctx.run_context.is_context_running = True
    op4._preview_pad = False
    op4._preview_at = 1.0
    monkeypatch.setattr('zzz_od.application.bagel.operation.craft_disk.warehouse_button_center', Mock(return_value='确认'))
    clicked_areas: list[tuple[str, str]] = []
    monkeypatch.setattr(op4, '_gain_open', lambda: False)
    monkeypatch.setattr(op4, '_preview_open', lambda: True)
    monkeypatch.setattr('zzz_od.application.bagel.operation.craft_disk.screen.read_area', lambda *_args: '共计合成高级存盘数量: 3')

    def fake_click(_img, screen_name: str, area_name: str) -> OperationRoundResult:
        clicked_areas.append((screen_name, area_name))
        return ok

    monkeypatch.setattr(op4, 'round_by_find_and_click_area', fake_click)
    for i in range(2 + CONFIRM_WAIT_FRAMES - 1):
        op4.last_screenshot_time = i + 2.0
        assert op4.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    op4.last_screenshot_time += 1
    res4 = op4.confirm_craft_preview()
    op4.ctx.controller.click.assert_called_once_with('确认')
    assert res4.is_success and res4.status == '取消合成'
    assert clicked_areas[-1] == ('贝果-存盘仓库', '一键合成取消')

    monkeypatch.setattr(op4, '_at_main_page', lambda: True)
    end4 = op4.return_to_hub()
    assert end4.is_success and end4.status == BagelCraftDisk.STATUS_SKIPPED_COINS


@pytest.fixture
def preview(monkeypatch):
    from zzz_od.application.bagel.operation import craft_disk
    op = craft_disk.BagelCraftDisk(Mock(), max_crafts=3)
    op.ctx.run_context.is_context_running = True
    op._preview_at = 1.0
    op.last_screenshot_time = 2.0
    op._preview_pad = False
    op._after_round_wait = Mock()
    op._gain_open = Mock(return_value=False)
    op._preview_open = Mock(return_value=True)
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    monkeypatch.setattr(craft_disk, 'warehouse_button_center', Mock(return_value='确认'))
    monkeypatch.setattr(craft_disk.screen, 'read_area', Mock(return_value='共计合成高级存盘数量: 2'))
    return op


def test_delayed_gain_after_crafting_never_clicks_confirm_twice(preview):
    preview._confirmed = True
    preview._gain_open.return_value = True
    preview._preview_open.return_value = False
    for _ in range(4):
        assert preview.confirm_gain().result == OperationRoundResultEnum.WAIT
        preview.last_screenshot_time += .5
    preview.round_by_find_and_click_area.assert_called_once()
    preview._gain_open.return_value = False
    assert preview.confirm_gain().is_success


def test_interrupted_gain_waits_without_any_input(preview):
    preview._confirmed = True
    def interrupted():
        preview.ctx.run_context.is_context_running = False
        return True

    preview._gain_open.side_effect = interrupted
    assert preview.confirm_gain().is_fail
    preview.round_by_find_and_click_area.assert_not_called()
    assert not preview._gain_seen


def test_crafting_checkpoint_runs_after_two_valid_previews(preview, monkeypatch):
    gate = Mock(return_value=True)
    monkeypatch.setattr('onedragon.base.operation.dry_run.checkpoint', gate)
    assert preview.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    gate.assert_not_called()
    preview.last_screenshot_time += .4
    assert preview.confirm_craft_preview().status == '调试演练停止'
    gate.assert_called_once_with(preview, '贝果-合成')
    preview.ctx.controller.click.assert_not_called()
    assert not preview._confirmed


@pytest.mark.parametrize('text', ['2', '', '数量 2', '可出售数量：2', '共计合成高级存盘数量:0', '共计合成高级存盘数量:2/3'])
def test_unknown_or_nonpositive_quantity_never_confirms(preview, monkeypatch, text):
    monkeypatch.setattr('zzz_od.application.bagel.operation.craft_disk.screen.read_area', Mock(return_value=text))
    for _ in range(2):
        assert preview.confirm_craft_preview().result == OperationRoundResultEnum.RETRY
        preview.last_screenshot_time += 1
    preview.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('cause', ['preexisting', 'wrong_mode', 'no_budget', 'over_budget', 'mismatch', 'changed',
                                   'paused', 'during_ocr', 'stopped', 'ambiguous'])
def test_crafting_only_uses_verified_count_and_own_preview(preview, monkeypatch, cause):
    from zzz_od.application.bagel.operation import craft_disk
    if cause == 'preexisting':
        preview._preview_at = None
        assert preview.prepare_navigation().is_fail
        assert preview.click_one_key_craft().is_fail
    elif cause == 'wrong_mode':
        preview.ctx.controller.background_mode = True
    elif cause == 'no_budget':
        preview.max_crafts = None
    elif cause == 'over_budget':
        preview.max_crafts = 1
    elif cause == 'mismatch':
        preview._craftable = 3
    else:
        assert preview.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
        preview.last_screenshot_time += 1
        if cause == 'changed':
            craft_disk.screen.read_area.return_value = '共计合成高级存盘数量:3'
        if cause == 'paused':
            preview.handle_pause()
        if cause == 'stopped':
            preview.ctx.run_context.is_context_running = False
        if cause == 'during_ocr':
            craft_disk.warehouse_button_center.side_effect = lambda *_: preview.handle_pause()
        if cause == 'ambiguous':
            craft_disk.warehouse_button_center.return_value = None
    result = preview.confirm_craft_preview()
    assert result.is_fail or result.result == OperationRoundResultEnum.RETRY
    preview.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('gain', [True, False])
def test_two_fresh_previews_then_one_confirm_and_verified_gain(preview, gain):
    assert preview.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    assert preview.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    preview.ctx.controller.click.assert_not_called()
    preview.last_screenshot_time += .4
    assert preview.confirm_craft_preview().result == OperationRoundResultEnum.WAIT
    preview.ctx.controller.click.assert_called_once_with('确认')
    preview._preview_open.return_value = False
    preview._gain_open.return_value = gain
    preview.last_screenshot_time += .4
    assert preview.confirm_craft_preview().is_success
    for _ in range(3):
        preview.last_screenshot_time += .4
        result = preview.confirm_gain()
        preview._gain_open.return_value = False
        if result.is_success:
            break
    assert result.is_success == gain
    assert (preview._outcome_status == preview.STATUS_CRAFTED) == gain
    preview.ctx.controller.click.assert_called_once_with('确认')
