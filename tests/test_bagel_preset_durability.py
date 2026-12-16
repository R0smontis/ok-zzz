"""16:9 手柄换装实帧。零耐久和读数变化只在内存中合成。"""
from unittest.mock import Mock

import pytest

from test_bagel_entry_navigation import _ocr_rows, _operation, real_ocr  # noqa: F401
from test_bagel_preset_replay import _enter, _frame, _step
from zzz_od.application.bagel.operation import loadout


def _applied(real_ocr):
    op = _enter(real_ocr)
    _step(op, 'presetagain3')
    op.last_screenshot = _frame('afterapply')
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_success
    op.ctx.controller.btn_press.reset_mock()
    op.last_screenshot = _frame('applied3')
    op.last_screenshot_time += 1
    return op


def _zero(frame, index):
    # 把第一格「6/10」末尾的零移到各格分子位置，保留原项目图标和分母。
    x, y = [(1348, 389), (1354, 594), (1354, 799), (1515, 340), (1626, 340)][index]
    frame[y - 12:y + 12, x:x + 16] = frame[377:401, 1381:1397].copy()


def test_preparation_reads_durability_on_the_five_equipped_slots(real_ocr):
    op = _applied(real_ocr)
    assert op.verify_preset_loadout().is_success
    assert op._loadout._durability == {0: (6, 10), 1: (4, 8), 2: (4, 8), 3: (2, 8), 4: (2, 8)}
    op.last_screenshot = op.last_screenshot.copy()
    op.last_screenshot_time += 1
    assert op._verify_preset_frame().is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('index', range(5))
def test_synthetic_zero_prevents_deployment(real_ocr, index):
    op = _applied(real_ocr)
    _zero(op.last_screenshot, index)
    assert loadout._durability_reading(op, op.last_screenshot, index) == (0, 10 if index == 0 else 8)
    result = op.verify_preset_loadout()
    assert result.is_fail and '耐久' in result.status and not op.zero_checked
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('change', ['zero', 'positive'])
def test_durability_change_on_last_frame_prevents_start(real_ocr, change):
    op = _applied(real_ocr)
    assert op.verify_preset_loadout().is_success
    frame = op.last_screenshot.copy()
    if change == 'zero':
        _zero(frame, 3)
    else:
        frame[375:403, 1345:1403] = frame[580:608, 1345:1403]
        assert loadout._durability_reading(op, frame, 0) == (4, 8)
    op.last_screenshot = frame
    op.last_screenshot_time += 1
    assert op.confirm_entry().is_fail and not op.zero_checked
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('case', ['icon', 'empty', 'obscured'])
def test_unverified_or_empty_slots_do_not_produce_a_zero(real_ocr, case):
    op = _applied(real_ocr)
    screen = op.last_screenshot
    _zero(screen, 0)
    if case == 'icon':
        screen[377:401, 1319:1343] = 0
    elif case == 'empty':
        op._loadout._equipment = (None, *op._loadout._equipment[1:])
    else:
        screen[276:336, 1330:1390] = 0
    assert op._loadout.matches_readings(op, screen)
    assert 0 not in op._loadout._durability
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('source', [[1152, 720], [0, 0], [1920], None])
def test_unverified_layout_skips_only_the_durability_reading(source, monkeypatch):
    op = _operation('常规')
    op.ctx.controller.frame_geometry = {'source': source}
    chosen = loadout.BagelChooseLoadout(op.ctx, '2')
    chosen._equipment = (object(),) * 10
    reader = Mock(side_effect=AssertionError('unverified layout'))
    monkeypatch.setattr(loadout, '_durability_reading', reader)
    assert chosen._matches_durability(op, _frame('applied3'))
    reader.assert_not_called()


@pytest.mark.parametrize('labels', [[], ['0'], ['0/'], ['/8'], ['00/8'], ['0/0'], ['9/8'],
                                    ['0/8', '5/8'], ['0/', '8'], ['耐久0/8'], ['0/8.5'], ['∞']])
def test_only_one_complete_fraction_is_accepted(labels):
    op = _operation('常规')
    op.ctx.ocr_service = Mock()
    op.ctx.ocr_service.get_ocr_result_list.return_value = _ocr_rows(*[(s, 1372, 389) for s in labels])
    assert loadout._durability_reading(op, _frame('applied3'), 0) is None
