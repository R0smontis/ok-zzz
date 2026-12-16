"""16:9 手柄实录的局部回放。仅保留预设卡、武备、背包读数与按钮。"""
from unittest.mock import call

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R

from src.navigation import bagel as nav
from src.runtime.frame_geometry import normalize_bgr
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.clear_loadout import LOADOUT_CENTERS
from zzz_od.application.bagel.operation.transfer import carried_slot_state


def _frame(name):
    # 夹具按原坐标保留多块区域，遮去无关列表、账号与货币栏。
    frame = np.zeros((1080, 1920, 3), np.uint8)
    part = cv2.imread(str(FIXTURES / f'preset-169-{name}.png'))
    if name.startswith('preset'):
        frame[4:950] = part
    else:
        frame[170:1065, 840:1850] = part
    return normalize_bgr(frame)


def _enter(real_ocr, target='2'):
    op = _operation('困难')
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.loadout_preset = target
    op.last_screenshot_time = 10
    return op


def _step(op, name):
    op.last_screenshot = _frame(name)
    op.last_screenshot_time += 1
    result = op.choose_loadout()
    assert result.result == R.WAIT, result.status


def test_preset_shifted_third_card_real_ocr(real_ocr):
    op = _enter(real_ocr)
    for name in ('prepare1', 'prepare2', 'preset1', 'preset2', 'preset3'):
        _step(op, name)
    assert op._loadout.applied_value == '165600'
    assert op._loadout._item_counts == (3, 2, 3, 3)
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_right', press_time=.12), call('xbox_x', press_time=1.0),
        call('xbox_dpad_right', press_time=.12), call('xbox_dpad_right', press_time=.12),
        call('xbox_a', press_time=.12),
    ]
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('target,steps,price', [
    ('0', ('preset1',), '6600'), ('1', ('preset1', 'preset2'), '25000'),
])
def test_preset_first_two_visible_cards_real_ocr(real_ocr, target, steps, price):
    op = _enter(real_ocr, target)
    for name in steps:
        _step(op, name)
    assert op._loadout.applied_value == price
    assert op._loadout._item_counts == (3, 3, None, None)
    assert op.ctx.controller.btn_press.call_args_list == (
        [call('xbox_dpad_right', press_time=.12)] * (len(steps) - 1) + [call('xbox_a', press_time=.12)]
    )


def test_preset_actual_application_after_scroll_back_real_ocr(real_ocr):
    # 实录左移再右移后第三张出现在第二列，按 A 直接回备战，出现「已放入仓储枢纽」。
    op = _enter(real_ocr)
    for name in ('presetback2', 'presetagain3'):
        _step(op, name)
    assert op._loadout.applied_value == '165600'
    op.last_screenshot = _frame('afterapply')
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_success
    assert not op.zero_checked
    assert op.verify_preset_loadout().result == R.WAIT
    op.last_screenshot = _frame('applied3')
    op.last_screenshot_time += 1
    assert nav.prepare_preset_value(op, op.last_screenshot) == 165600
    assert nav.prepare_preset_quantities(op, op.last_screenshot, [True] * 4) == (3, 2, 3, 3)
    result = op.verify_preset_loadout()
    assert result.is_success, result.status
    assert op.zero_checked
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_right', press_time=.12), call('xbox_a', press_time=.12),
    ]


def test_preset_old_equipment_is_visually_identical_but_not_accepted(real_ocr):
    op = _enter(real_ocr)
    _step(op, 'presetagain3')
    original = _frame('prepare2')
    op.last_screenshot = original
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_success
    states = [carried_slot_state(original, center) for center in LOADOUT_CENTERS]
    assert states == [True] * 10 and op._loadout.matches_equipment(original, states)
    assert nav.prepare_preset_value(op, original) == 170600
    assert nav.prepare_preset_quantities(op, original, [True] * 4) == (3, 3, 3, 3)
    op.last_screenshot_time += 1
    assert op.verify_preset_loadout().is_fail
    assert not op.zero_checked
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)

    # 独立替换每一项，避免同一处 OCR 错误被另一项通过掩盖。
    for area in (np.s_[395:451, 1700:1816], np.s_[543:577, 1640:1780]):
        composite = _frame('applied3')
        composite[area] = original[area]
        assert not op._loadout.matches_readings(op, composite)


def test_preset_unexpected_scroll_cannot_apply_or_overwrite(real_ocr):
    op = _enter(real_ocr)
    _step(op, 'preset1')
    # 跳过第二张卡，虽然第三张高亮且名称命中也不能按 A。
    op.last_screenshot = _frame('preset3')
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)


@pytest.mark.parametrize('missing', ['previous_price', 'empty_card', 'quantity', 'apply_key'])
def test_preset_shifted_third_card_requires_all_readings(real_ocr, missing):
    op = _enter(real_ocr)
    _step(op, 'preset2')
    op.last_screenshot = _frame('preset3')
    area = {
        'previous_price': np.s_[160:261, 143:276],
        'empty_card': np.s_[160:261, 1104:1854],
        'quantity': np.s_[655:681, 925:965],
        'apply_key': np.s_[882:918, 791:849],
    }[missing]
    op.last_screenshot[area] = 0
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
