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


def test_preset_shifted_second_card_reads_trailing_empty_value(real_ocr):
    """2026-12-17 live: card 2 centered, trailing empty card's lone 0 was dropped.

    The narrow header crop lost the empty card value, so the shifted-layout
    checks stopped before applying; wider vertical OCR must see 未命名方案/0.
    """
    from zzz_od.application.bagel.operation.loadout import BagelChooseLoadout
    op = _enter(real_ocr)
    shot = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p21-preset2-shifted.png')), cv2.COLOR_BGR2RGB,
    )
    assert nav.preset_shifted(op, shot)
    assert nav.preset_focused_card(op, shot) == 2
    assert nav.preset_cards(op, shot) == [
        ('', ''), ('', '25000'), ('2', '165600'), ('未命名方案', '0'),
    ]
    chosen = BagelChooseLoadout(op.ctx, '2')
    chosen._pending_step = ('dpad_right', 1)
    chosen._target_index = 2
    chosen._target_card = ('2', '165600')
    chosen._previous_cards = [('0', '6600'), ('1', '25000'), ('2', '165600')]
    assert chosen.step(op, shot) is None
    assert chosen.applied_value == '165600'
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]


def test_preset_shifted_second_accepts_fourth_saved_card_real_ocr(real_ocr):
    """2026-12-17 live after saving slot 3: right card is valid 3/14000, not empty."""
    from zzz_od.application.bagel.operation.loadout import BagelChooseLoadout
    op = _enter(real_ocr)
    shot = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p22-preset-four-shifted.png')), cv2.COLOR_BGR2RGB,
    )
    assert nav.preset_shifted(op, shot)
    assert nav.preset_focused_card(op, shot) == 2
    assert nav.preset_cards(op, shot) == [
        ('', ''), ('', '25000'), ('2', '14000'), ('3', '14000'),
    ]
    chosen = BagelChooseLoadout(op.ctx, '2')
    chosen._pending_step = ('dpad_right', 1)
    chosen._target_index = 2
    chosen._target_card = ('2', '14000')
    chosen._previous_cards = [('0', '6600'), ('1', '25000'), ('2', '14000')]
    assert chosen.step(op, shot) is None
    assert chosen.applied_value == '14000'
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]


def _preset5_shot(name):
    return cv2.cvtColor(cv2.imread(str(FIXTURES / name)), cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize('target, frames, value, counts', [
    ('4', ('p24-preset5-focus0.png', 'p24-preset5-focus1.png', 'p24-preset5-focus2.png',
           'p24-preset5-focus3.png', 'p24-preset5-focus4.png'), '21400', (2, 1, 3, None)),
    ('3', ('p24-preset5-focus0.png', 'p24-preset5-focus1.png', 'p24-preset5-focus2.png',
           'p24-preset5-focus3.png'), '14000', (1, 3, 3, 3)),
])
def test_preset_hidden_cards_scroll_and_apply_real_ocr(real_ocr, target, frames, value, counts):
    """目标在第 4/5 张卡：逐帧核验焦点右移与布局切换，到目标卡才按 A。"""
    op = _enter(real_ocr, target)
    for name in frames:
        op.last_screenshot = _preset5_shot(name)
        op.last_screenshot_time += 1
        result = op.choose_loadout()
        assert result.result == R.WAIT, result.status
    assert op._loadout.applied_value == value
    assert op._loadout._equipment is not None and len(op._loadout._equipment) == 10
    assert op._loadout._item_counts == counts
    assert op.ctx.controller.btn_press.call_args_list == (
        [call('xbox_dpad_right', press_time=.12)] * (len(frames) - 1)
        + [call('xbox_a', press_time=.12)]
    )


def test_preset_missing_target_stops_after_bounded_scroll_real_ocr(real_ocr):
    """向右查找最多 4 步；第五张仍无目标时停止，绝不在末张重复按方向键或按 A。"""
    op = _enter(real_ocr, '不存在')
    for index in range(5):
        op.last_screenshot = _preset5_shot(f'p24-preset5-focus{index}.png')
        op.last_screenshot_time += 1
        result = op.choose_loadout()
        if index < 4:
            assert result.result == R.WAIT, result.status
    assert result.is_fail
    assert op.ctx.controller.btn_press.call_args_list == (
        [call('xbox_dpad_right', press_time=.12)] * 4
    )


def test_preset_fifth_card_ignores_left_icon_noise_real_ocr(real_ocr):
    """实机第五张卡帧左侧带装饰图标 OCR 噪声，仍须读到上一张卡价格 59800。"""
    op = _enter(real_ocr)
    shot = _preset5_shot('p24-preset5-focus4-noise.png')
    assert nav.preset_shifted(op, shot)
    assert nav.preset_focused_card(op, shot) == 3
    assert nav.preset_cards(op, shot) == [
        ('', ''), ('', '59800'), ('3', '14000'), ('4', '21400'),
    ]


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
