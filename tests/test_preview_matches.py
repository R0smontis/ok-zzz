"""Exercise real screen matching branches with synthetic frames and no device access."""
from types import SimpleNamespace
from unittest.mock import Mock
import weakref

import numpy as np
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.screen import screen_utils as screen
from onedragon.base.screen.screen_area import ScreenArea
from src.desktop import preview_matches as preview
from src.diagnostics.incident import SensitiveCaptureGuard


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(preview, 'sensitive_capture', SensitiveCaptureGuard())
    monkeypatch.setattr(preview, 'monotonic', Mock(return_value=10.0))
    monkeypatch.setattr(screen, 'gt', lambda text, _: text)
    controller = SimpleNamespace(game_win=SimpleNamespace(window_provider=Mock(return_value=23)),
                                 click=Mock(return_value=True))
    preview.enable_matches(23)
    yield SimpleNamespace(controller=controller, tm=Mock(), ocr_service=Mock(), screen_loader=Mock())
    preview.enable_matches(0)


def thumbnail(hwnd=23):
    image = np.zeros((60, 100, 3), dtype=np.uint8)
    preview.draw_matches(image, hwnd)
    return image


@pytest.mark.parametrize('method, ocr', [
    ('regular', False), ('regular', True), ('binary', False), ('binary', True), ('binary_whole', True),
    ('click', False), ('click', True), ('coordinate', False), ('text', True),
])
def test_successful_matches_use_actual_bounds_and_crop_offsets(ctx, method, ocr):
    image = np.zeros((240, 400, 3), dtype=np.uint8)
    area = ScreenArea(pc_rect=Rect(80, 40, 300, 210), text='目标' if ocr else '', template_id='item')
    ctx.screen_loader.get_area.return_value = area
    local = MatchResult(1, 40, 40, 80, 40, data='目标')
    absolute = MatchResult(1, 120, 80, 80, 40, data='目标')
    ctx.tm.crop_and_match_template.return_value = SimpleNamespace(max=local)
    ctx.tm.crop_and_match_template_binary.return_value = SimpleNamespace(max=local)
    ctx.ocr_service.get_ocr_result_list.return_value = [local if method == 'binary' else absolute]
    if method == 'click':
        assert screen.find_and_click_area(ctx, image, 'page', 'item') == screen.OcrClickResultEnum.OCR_CLICK_SUCCESS
        point = ctx.controller.click.call_args.args[0]
        assert (point.x, point.y) == (160, 100)
    elif method in ('binary', 'binary_whole'):
        result = screen.find_area_in_screen_binary(ctx, image, area, crop_first=method == 'binary')
        assert result == screen.FindAreaResultEnum.TRUE
    elif method == 'coordinate':
        match = screen.find_template_coord_in_area(ctx, image, 'page', 'item')
        assert (match.x, match.y) == (120, 80)
    elif method == 'text':
        assert screen.find_by_ocr(ctx, image, '目标', area)
    else:
        assert screen.find_area_in_screen(ctx, image, area) == screen.FindAreaResultEnum.TRUE
    result = thumbnail()
    assert result[20, 30].any() and result[30, 50].any()
    assert not result[10, 20].any() and not result[25, 40].any() and not image.any()


def test_misses_and_plain_clicks_do_not_add_boxes(ctx):
    image = np.zeros((120, 200, 3), dtype=np.uint8)
    rect = Rect(0, 0, 100, 80)
    ctx.ocr_service.get_ocr_result_list.return_value = [MatchResult(1, 0, 0, 15, 10, data='未知')]
    ctx.tm.crop_and_match_template.return_value = SimpleNamespace(max=None)
    for area in (ScreenArea(pc_rect=rect, text='目标'), ScreenArea(pc_rect=rect, template_id='item')):
        assert screen.find_area_in_screen(ctx, image, area) == screen.FindAreaResultEnum.FALSE
    ctx.screen_loader.get_area.return_value = ScreenArea(pc_rect=rect)
    assert screen.find_and_click_area(ctx, image, 'page', 'item') == screen.OcrClickResultEnum.OCR_CLICK_SUCCESS
    assert not thumbnail().any()


def test_expiry_window_switch_and_consent_boundaries_discard_matches(ctx):
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    match = MatchResult(1, 20, 20, 40, 20)
    old = preview.match_session()
    preview.record_match(old, ctx, frame, match)
    assert thumbnail().any() and not thumbnail(7).any()
    preview.monotonic.return_value = 10.7
    preview.enable_matches(23)
    preview.monotonic.return_value = 11.1
    assert not thumbnail().any()
    preview.record_match(preview.match_session(), ctx, frame, match)
    assert thumbnail().any()
    preview.enable_matches(7)
    preview.record_match(preview.match_session(), ctx, frame, match)
    assert not thumbnail(7).any()
    preview.enable_matches(23)
    preview.record_match(old, ctx, frame, match)
    assert not thumbnail().any()
    preview.monotonic.return_value = 11.1 + preview.VIEW_TIMEOUT + .1
    assert preview.match_session() is None
    preview.enable_matches(23)
    preview.enable_matches(0)
    assert preview.match_session() is None


def test_sensitive_frames_and_matches_in_flight_are_never_reused(ctx):
    guard = preview.sensitive_capture
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    match = MatchResult(1, 20, 20, 40, 20)
    old = preview.match_session()
    preview.record_match(old, ctx, frame, match)
    assert thumbnail().any()
    guard.begin()
    assert not thumbnail().any()
    assert not guard.allows(frame)
    guard.end()
    assert not thumbnail().any()
    preview.enable_matches(23)
    preview.record_match(old, ctx, frame.copy(), match)
    preview.record_match(preview.match_session(), ctx, frame, match)
    assert not thumbnail().any()
    preview.record_match(preview.match_session(), ctx, frame.copy(), match)
    assert thumbnail().any()


def test_slow_ocr_can_finish_after_earlier_marks_expire(ctx):
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    session = preview.match_session()
    preview.record_match(session, ctx, frame, MatchResult(1, 20, 20, 40, 20, data='旧'))
    preview.monotonic.return_value += 1.6
    assert not thumbnail().any()
    preview.record_match(session, ctx, frame, MatchResult(.91, 20, 20, 40, 20, data='新结果'))
    assert preview._preview.snapshot(23)[0][1] == '新结果 91%'


def test_match_history_is_bounded_and_disabled_paths_do_not_inspect_windows(ctx):
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    match = MatchResult(1, 10, 10, 20, 20, data='目标')
    for x in range(60):
        match.x = x
        preview.record_match(preview.match_session(), ctx, frame, match)
    assert len(preview._preview.snapshot(23)) == 32
    preview.enable_matches(0)
    ctx.controller.game_win.window_provider.reset_mock()
    ctx.ocr_service.get_ocr_result_list.return_value = [match]
    assert screen.find_by_ocr(ctx, frame, '目标')
    ctx.controller.game_win.window_provider.assert_not_called()
    assert not thumbnail().any()


def test_preview_never_retains_payloads_and_provider_errors_do_not_block_clicks(ctx):
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    match = MatchResult(1, 20, 20, 40, 20, data='private')
    refs = weakref.ref(frame), weakref.ref(match)
    preview.record_match(preview.match_session(), ctx, frame, match)
    del frame, match
    assert all(ref() is None for ref in refs) and thumbnail().any()
    ctx.controller.game_win.window_provider.side_effect = RuntimeError('window gone')
    ctx.screen_loader.get_area.return_value = ScreenArea(pc_rect=Rect(0, 0, 100, 80), template_id='item')
    ctx.tm.crop_and_match_template.return_value = SimpleNamespace(max=MatchResult(1, 0, 0, 20, 20))
    assert screen.find_and_click_area(ctx, thumbnail(), 'page', 'item') == screen.OcrClickResultEnum.OCR_CLICK_SUCCESS
    ctx.controller.click.assert_called_once()
