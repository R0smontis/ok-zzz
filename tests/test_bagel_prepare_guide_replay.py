"""回放雅努斯备战的两页引导和普通备战，输入全部送往替身控制器。

readyjanus、guide2 仅保留标题、小标题、页脚，prepare1 仅保留容量与底部按钮。
三张实帧按 1920×1080 原坐标放在黑底上，重叠和缺字场景在测试中另外构造。
"""
from unittest.mock import call

import cv2
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import bagel
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401


def _frame(name):
    raw = cv2.imread(str(FIXTURES / 'season4' / name))
    assert raw is not None and raw.shape == (1080, 1920, 3)
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


@pytest.fixture
def op(real_ocr):
    operation = _operation('困难')
    operation.last_screenshot_time = 10
    operation.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    operation.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    return operation


def test_janus_guide_then_prepare_never_starts_a_run(op):
    for page in (1, 2):
        op.last_screenshot_time += 1
        screen = op.last_screenshot = _frame(f'janus-guide{page}.png')
        assert not bagel.prepare_visible(op, screen)
        assert bagel.prepare_recommended_value(op, screen) is None
        assert op.open_prepare().result == R.WAIT
        # 同一页重读不允许补按，末页也会识别到灰色的「下一页」。
        assert op.verify_zero_loadout().result == R.WAIT
        assert op.ctx.controller.btn_press.call_count == page

    screen = op.last_screenshot = _frame('janus-prepare.png')
    assert bagel.handle_prepare_guide(op, screen) is None
    assert bagel.prepare_visible(op, screen)
    assert bagel.prepare_recommended_value(op, screen) == '72100'
    assert bagel.prepare_containers(op, screen) == {'背包数量': '0/35', '安全箱数量': '0/2'}
    assert op.open_prepare().is_success
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_right', press_time=.12), call('xbox_b', press_time=.12)]


@pytest.mark.parametrize('fault', ['page-missing', 'page-mismatch', 'return-missing'])
def test_partial_guide_cannot_fall_through_to_visible_preparation(op, fault):
    screen = op.last_screenshot = _frame('janus-guide2.png')
    screen[835:975, 1040:] = _frame('janus-prepare.png')[835:975, 1040:]
    if fault == 'page-missing':
        screen[798:874, 900:1010] = 0
    elif fault == 'page-mismatch':
        screen[798:874, 900:1010] = _frame('janus-guide1.png')[798:874, 900:1010]
    else:
        screen[899:963, 905:1035] = 0
    assert bagel.prepare_visible(op, screen)
    assert op.open_prepare().result == R.WAIT
    assert op.verify_zero_loadout().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('visible', ['buttons-only', 'partial-title', 'complete'])
def test_assist_confirmation_takes_priority_over_fading_hint(op, visible):
    screen = op.last_screenshot = _frame('prepare-assist-offer.jpg')
    screen[20:167, 1400:1870] = _frame('prepare-assist-toggle.jpg')[20:167, 1400:1870]
    if visible == 'buttons-only':
        screen[284:365, 620:1310] = 0
    if visible == 'partial-title':
        screen[284:365, 1000:1310] = 0
        screen[793:870, 675:1265] = 0
    assert op.open_prepare().result == R.WAIT
    assert op.verify_zero_loadout().result == R.WAIT
    if visible != 'complete':
        op.ctx.controller.btn_press.assert_not_called()
    else:
        op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_left', press_time=.12)


def test_assist_cancellation_waits_for_new_focus_after_moving_left(op):
    op.last_screenshot = _frame('prepare-assist-offer.jpg')
    assert op.open_prepare().result == R.WAIT
    op.last_screenshot = _frame('prepare-assist-cancel.jpg')
    for stamp in (10, 9, 0, None, float('nan'), float('inf')):
        op.last_screenshot_time = stamp
        assert op.verify_zero_loadout().result == R.WAIT
        op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_left', press_time=.12)
    op.last_screenshot_time = 11
    assert op.verify_zero_loadout().result == R.WAIT
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_left', press_time=.12), call('xbox_a', press_time=.12)]


@pytest.mark.parametrize('interruption', ['pause', 'stop', 'mode'])
def test_assist_focus_read_interrupted_before_a(op, monkeypatch, interruption):
    op.last_screenshot = _frame('prepare-assist-cancel.jpg')
    read = bagel._words

    def interrupt(operation, screen, rect):
        words = read(operation, screen, rect)
        if '确认' in words:
            if interruption == 'pause':
                op.handle_pause()
            elif interruption == 'stop':
                op.ctx.run_context.is_context_running = False
            else:
                op.ctx.controller.background_mode = False
        return words

    monkeypatch.setattr(bagel, '_words', interrupt)
    assert op.open_prepare().is_fail
    assert not op._bagel_prepare_guide_actions
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()
