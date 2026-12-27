"""Replay the observed Season 4 onboarding and hub without real input."""
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import bagel
from zzz_od.application.bagel.operation.open_compendium import BagelOpenCompendium
from test_bagel_entry_navigation import _operation, real_ocr  # noqa: F401

FIXTURES = Path(__file__).parent / 'fixtures/bagel/season4'


def operation(real_ocr, name):
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    ctx.ocr_service = OcrService(real_ocr)
    op = BagelOpenCompendium(ctx)
    op._after_round_wait = Mock()
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.jpg')), cv2.COLOR_BGR2RGB)
    return op


def test_current_season_hub_and_focused_go_button(real_ocr):
    op = operation(real_ocr, 'bagel-clean-hub')
    assert bagel.hub_visible(op, op.last_screenshot)
    assert bagel.open_map(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('name', ['bagel-entry-progress', 'tutorial-after-a1', 'bagel-map-manual', 'bagel-season-confirm'])
def test_overlays_and_map_are_not_clear_hubs(real_ocr, name):
    op = operation(real_ocr, name)
    assert not bagel.hub_visible(op, op.last_screenshot)


@pytest.mark.parametrize('name,button,duration', [
    ('bagel-entry-progress', 'a', .12),
    ('tutorial-after-a1', 'lb', 1.0),
    ('tutorial-opened', 'a', .12),
    ('tutorial-after-a2', 'a', .12),
    ('tutorial-after-a3', 'a', .12),
    ('tutorial-after-a4', 'a', .12),
    ('tutorial-after-a5', 'a', .12),
    ('tutorial-after-a6', 'y', .12),
    ('tutorial-details', 'b', .12),
    ('tutorial-return', 'b', .12),
    ('bagel-hub-after-guide', 'a', .12),
    ('bagel-season-next', 'a', .12),
    ('bagel-season-confirm', 'b', .12),
])
def test_only_observed_onboarding_actions_are_sent(real_ocr, name, button, duration):
    op = operation(real_ocr, name)
    op._bagel_guide_started = True
    result = bagel.handle_entry_overlay(op, op.last_screenshot)
    assert result is not None and result.result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_' + button, press_time=duration)
    # An animation cannot cause a rapid second press.
    bagel.handle_entry_overlay(op, op.last_screenshot)
    assert op.ctx.controller.btn_press.call_count == 1


@pytest.mark.parametrize('name', ['bagel-hub-after-guide', 'bagel-season-next'])
def test_slow_ocr_does_not_resend_intro_action_on_one_frame(real_ocr, monkeypatch, name):
    op = operation(real_ocr, name)
    clock = Mock()
    clock.monotonic.return_value = 100.
    monkeypatch.setattr(bagel, 'time', clock)
    op._bagel_guide_started = True
    op.last_screenshot_time = 99.
    assert bagel.handle_entry_overlay(op, op.last_screenshot).result == R.WAIT
    clock.monotonic.return_value += 4.
    assert bagel.handle_entry_overlay(op, op.last_screenshot).result == R.WAIT
    assert op.ctx.controller.btn_press.call_count == op._bagel_intro_presses == 1
    op.last_screenshot_time += 4.
    assert bagel.handle_entry_overlay(op, op.last_screenshot).result == R.WAIT
    assert op.ctx.controller.btn_press.call_count == op._bagel_intro_presses == 2


def test_unknown_confirmation_and_directly_opened_guide_are_left_untouched(real_ocr):
    op = operation(real_ocr, 'tutorial-details')
    assert bagel.handle_entry_overlay(op, op.last_screenshot) is None
    op.last_screenshot = np.zeros_like(op.last_screenshot)
    assert bagel.handle_entry_overlay(op, op.last_screenshot) is None
    op.ctx.controller.btn_press.assert_not_called()


def test_entry_overlay_is_bounded(real_ocr):
    op = operation(real_ocr, 'bagel-entry-progress')
    op._bagel_intro_presses = 20
    assert bagel.handle_entry_overlay(op, op.last_screenshot).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_compendium_wait_handles_guide_after_card_was_opened(real_ocr):
    op = operation(real_ocr, 'bagel-entry-progress')
    op.node_clicked = True
    assert op.open_bagel().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize(('name', 'button'), [
    ('prepare-guide-review', 'dpad_right'),
    ('prepare-guide-valuables', 'b'),
    ('prepare-assist-intro', 'a'),
    ('prepare-assist-storage', 'a'),
    ('prepare-assist-toggle', 'a'),
    ('prepare-assist-offer', 'dpad_left'),
    ('prepare-assist-cancel', 'a'),
])
def test_prepare_overlays_use_the_verified_page_and_cancel_focus(real_ocr, name, button):
    op = _operation('常规')
    op.last_screenshot_time = 10
    case = operation(real_ocr, name)
    op.ctx.ocr_service = case.ctx.ocr_service
    op.ctx.controller.frame_geometry = case.ctx.controller.frame_geometry
    op.last_screenshot = case.last_screenshot

    assert op.verify_zero_loadout().result == R.WAIT
    assert op.verify_zero_loadout().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_' + button, press_time=.12)


def test_preparation_leaves_an_unverified_assist_focus_untouched(real_ocr):
    case = operation(real_ocr, 'prepare-assist-offer')
    # Preserve both button labels, but give both buttons the highlighted fill.
    case.last_screenshot[810:851, 714:783] = (255, 220, 0)
    case.last_screenshot[810:851, 869:930] = (255, 220, 0)
    assert bagel.handle_prepare_guide(case, case.last_screenshot).result == R.WAIT
    case.ctx.controller.btn_press.assert_not_called()
