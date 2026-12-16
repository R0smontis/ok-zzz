"""开局大地图。只保存 12/9 手柄第六局 102 帧、录像 A 27 秒、B 186 和 1268 秒的识别区域。"""
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import bagel
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401


def _map(real_ocr, name='a', difficulty='常规'):
    op = _operation(difficulty)
    op.ctx.ocr_service = OcrService(real_ocr)
    op.ctx.controller.background_mode = name == 'pad'
    op.ctx.controller.game_config.get_action_keys.return_value = {'move_w': 'w', 'interact': 'f'}
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with np.load(FIXTURES / 'season4/opening-map.npz') as data:
        op.ctx.controller.frame_geometry = {'source': data[f'{name}_geometry'].tolist()}
        screen[10:126, 1150:1750] = data[f'{name}_header']
        screen[110:220, 1320:1880] = data[f'{name}_tabs']
        screen[31:120, 89:140] = data[f'{name}_back']
    op.last_screenshot = screen
    op.last_screenshot_time = 10
    op.in_run_hud = Mock(return_value=False)
    op.is_bagel_result = Mock(return_value=False)
    op.zero_checked = True
    op._entry_clicked_at = 1
    op._entry_frame_time = 9
    return op


@pytest.mark.parametrize('name, y', [('a', 51), ('b', 99)])
def test_keyboard_return_uses_client_geometry_once_then_waits_for_hud(real_ocr, name, y):
    op = _map(real_ocr, name)
    assert op.confirm_entry().status == '关闭开局大地图'
    pos = op.ctx.controller.click.call_args.args[0]
    assert (pos.x, pos.y) == (114, y)
    for stamp in (10, 11):
        op.last_screenshot_time = stamp
        assert op.confirm_entry().result == R.WAIT
    op.last_screenshot = np.zeros_like(op.last_screenshot)
    op.last_screenshot_time += 1
    op._request_entry = Mock()
    assert op.confirm_entry().result == R.WAIT
    op._request_entry.assert_not_called()
    op.in_run_hud.return_value = True
    assert op.confirm_entry().is_success
    op.ctx.controller.click.assert_called_once()
    op.ctx.controller.btn_press.assert_not_called()
    op.handle_init()
    assert not op._opening_map_seen and not op._opening_map_clicked


def test_animated_map_waits_for_all_markers_and_does_not_repeat_failed_click(real_ocr):
    op = _map(real_ocr)
    ready = op.last_screenshot.copy()
    op.last_screenshot[130:220, 1320:1880] = 0
    assert op.confirm_entry().status == '等待大地图关闭'
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot = ready
    op.ctx.controller.click.return_value = False
    for _ in range(2):
        op.last_screenshot_time += 1
        assert op.confirm_entry().status == '等待大地图关闭'
    op.ctx.controller.click.assert_called_once()
    op.ctx.controller.btn_press.assert_not_called()


def test_animated_map_never_uses_a_frame_older_than_last_seen_map(real_ocr):
    op = _map(real_ocr)
    ready = op.last_screenshot.copy()
    op.last_screenshot[130:220, 1320:1880] = 0
    op.last_screenshot_time = 11
    assert op.confirm_entry().result == R.WAIT
    op.last_screenshot = ready
    for stamp in (10, 11):
        op.last_screenshot_time = stamp
        assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time = 12
    assert op.confirm_entry().status == '关闭开局大地图'
    op.ctx.controller.click.assert_called_once()


@pytest.mark.parametrize('name', ['pad', 'a'])
def test_map_with_mismatched_input_mode_never_receives_clicks(real_ocr, name):
    op = _map(real_ocr, name)
    op.ctx.controller.background_mode = not op.ctx.controller.background_mode
    assert op.confirm_entry().status == '等待大地图关闭'
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name', ['pad', 'transition'])
def test_pad_and_non_opening_map_are_detected_without_guessing_a_button(real_ocr, name):
    op = _map(real_ocr, name)
    assert bagel.run_map_visible(op, op.last_screenshot)
    assert op.confirm_entry().status == '等待大地图关闭'
    op.allow_clear_loadout = True
    op._has = Mock(return_value=False)
    assert op.recover_start().is_fail
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('case', ['timer', 'tabs', 'arrow', 'red', 'late', 'dialog', 'pause', 'stale', 'wrong-size'])
def test_incomplete_or_unsafe_map_never_clicks(real_ocr, monkeypatch, case):
    op = _map(real_ocr)
    if case == 'timer':
        op.last_screenshot[10:126, 1150:1500] = 0
    elif case == 'tabs':
        op.last_screenshot[130:220, 1320:1880] = 0
    elif case in ('arrow', 'red'):
        op.last_screenshot[31:71, 89:140] = 0 if case == 'arrow' else [255, 0, 0]
    elif case == 'late':
        words = bagel._words
        monkeypatch.setattr(bagel, '_words', lambda op, screen, rect: (
            ['图例', '即将开始00:02'] if rect == bagel._RUN_MAP_HEADER else words(op, screen, rect)))
    elif case == 'dialog':
        op._has = lambda area, *_: area == '确认'
    elif case == 'pause':
        op._has = lambda *_: op.handle_pause() or False
    elif case == 'stale':
        op.last_screenshot_time = op._entry_frame_time
    elif case == 'wrong-size':
        op.last_screenshot = op.last_screenshot[:720]
        op._has = lambda area, *_: area == '大地图图例'
    result = op.confirm_entry()
    assert result.result == (R.FAIL if case in ('dialog', 'pause') else R.WAIT)
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


def test_hazard_map_needs_a_new_frame_after_verified_zero_investment(real_ocr):
    op = _map(real_ocr, difficulty='高危')
    assert op.confirm_entry().is_fail
    op.investment_confirmed = True
    op._investment_frame_time = op.last_screenshot_time
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '关闭开局大地图'
    op.ctx.controller.click.assert_called_once()
