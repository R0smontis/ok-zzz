"""Exercise both desktop switches with the real headless switch and an offscreen Qt layer."""
import base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from ok import Box, HeadlessApp
from ok.core.screenshot import Screenshot
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.screen import screen_utils
from onedragon.base.screen.screen_area import ScreenArea
from src.desktop import game_overlay, preview, preview_matches
from src.desktop.bridge import DAILY, Desktop
from src.diagnostics.incident import sensitive_capture
from zzz_od.context.zzz_context import ZContext


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    window = SimpleNamespace(hwnd=23, width=960, height=540, visible=False)
    window.capture_target_signature = (23, 960, 540)
    method = SimpleNamespace(name='BitBlt', hwnd_window=window, connected=lambda: True)
    executor = SimpleNamespace(method=method, paused=False, current_task=object(),
                               get_all_tasks=lambda: [],
                               next_frame=Mock(return_value=np.full((540, 960, 3), 70, np.uint8)))
    headless = HeadlessApp.__new__(HeadlessApp)
    headless.ok_config = {}
    headless.overlay_window = None
    client = object.__new__(Desktop)
    client.engine = SimpleNamespace(task_executor=executor, headless_app=headless)
    client.executor = executor
    client.gui = SimpleNamespace(call=lambda f: f())
    client.status = headless.overlay_state
    client.hwnd = lambda: window.hwnd
    client.ctx = SimpleNamespace(controller=SimpleNamespace(game_win=SimpleNamespace(window_provider=client.hwnd)))
    client.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    client.toggle = lambda enabled: client.call({'action': 'boxes', 'enabled': enabled})
    client.thumbnail = lambda boxes: client.call({'action': 'thumbnail', 'boxes': boxes})['frame']
    monkeypatch.setattr(preview, 'og', SimpleNamespace(my_app=SimpleNamespace(window_hwnd=client.hwnd),
                                                       app=headless, ok=SimpleNamespace(screenshot=None)))
    monkeypatch.setattr(preview, '_window_shown', bool)
    monkeypatch.setattr(preview, '_offscreen', Mock(return_value=executor.next_frame.return_value))
    monkeypatch.setattr(game_overlay, '_window_shown', bool)
    monkeypatch.setattr(game_overlay, '_place', Mock())
    monkeypatch.setattr(preview_matches, 'monotonic', Mock(return_value=1.))
    monkeypatch.setattr(preview, 'install_frame_observer', Mock())
    yield client
    if headless.overlay_window is not None:
        client.toggle(False)
    preview_matches.enable_matches(0)
    app.processEvents()


def test_idle_switches_never_request_ocr_or_resume_tasks(desktop):
    executor = desktop.executor
    executor.current_task = None
    executor.ocr_lib = Mock()
    desktop.toggle(True)
    layer = desktop.engine.headless_app.overlay_window
    layer.refresh()
    preview._offscreen.assert_not_called()
    desktop.thumbnail(True)
    executor._desktop_preview.worker.join(2)
    assert desktop.thumbnail(True)
    layer.refresh()
    executor.ocr_lib.assert_not_called()
    executor.next_frame.assert_not_called()
    assert not layer.marks and not layer.isVisible()


def test_manual_ocr_is_shown_in_both_views_without_leaking_uid_or_clicks(desktop):
    executor = desktop.executor
    executor.current_task = None
    app = desktop.engine.headless_app
    app.ok_config['use_overlay'] = True
    game_overlay.prepare_game_overlay(desktop.engine)
    app.initialize_overlay()
    layer = app.overlay_window
    desktop.thumbnail(True)
    executor._desktop_preview.worker.join(2)
    plain = desktop.thumbnail(True)
    store = preview.og.ok.screenshot = Screenshot.__new__(Screenshot)
    store.ui_dict = {}
    store.time_to_expire = 4.
    store.color_map = {'red': (255, 60, 60, 255)}
    store.click_screenshot_folder = None

    def manual(**kwargs):
        boxes = [Box(96, 108, 96, 54, np.float32(.93), '继续'),
                 Box(915, 532, 36, 7, .99, '123456789')]
        store.draw_box('ocr', boxes)
        store.draw_box('ocr_zone', Box(0, 0, 960, 540))
        store.draw_box('click', Box(120, 90, 12, 12, -1, 'click'))
        return boxes

    desktop.tasks = {DAILY: SimpleNamespace(ocr=Mock(side_effect=manual))}
    desktop.notify = Mock()
    desktop.call({'action': 'ocr'})
    # A slow manual command blocks thumbnail polling on the Flutter channel.
    executor._desktop_preview.until = 0
    desktop.thumbnail(True)
    executor._desktop_preview.worker.join(2)
    layer.refresh()
    assert len(layer.marks) == 1
    assert layer.marks[0][:2] == ((.1, .2, .2, .3), '继续 93%')
    assert decode(desktop.thumbnail(True))[31:51, 48:115].max() > 180
    assert desktop.thumbnail(False) == plain
    assert layer.isVisible()
    store.ui_dict['ocr'][1] -= 5
    layer.refresh()
    assert not layer.isVisible()
    assert desktop.thumbnail(True) == plain
    desktop.tasks[DAILY].ocr.assert_called_once()


def test_manual_ocr_cannot_follow_a_window_change_during_recognition(desktop):
    desktop.executor.current_task = None
    desktop.toggle(True)
    layer = desktop.engine.headless_app.overlay_window
    store = preview.og.ok.screenshot = SimpleNamespace(ui_dict={})

    def switch_window(**kwargs):
        desktop.executor.method.hwnd_window.hwnd = 25
        layer.refresh()
        boxes = [Box(50, 50, 100, 30, .98, '旧窗口')]
        store.ui_dict['ocr'] = (boxes, preview.time.time(), (255, 60, 60, 255))
        return boxes

    desktop.tasks = {DAILY: SimpleNamespace(ocr=switch_window)}
    desktop.notify = Mock()
    desktop.call({'action': 'ocr'})
    layer.refresh()
    assert not layer.isVisible() and not layer.marks


def test_recorded_combat_template_is_labelled_without_extra_recognition(desktop):
    from onedragon.base.matcher.template_matcher import TemplateMatcher
    from onedragon.base.screen.template_loader import TemplateLoader
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
    recording = Path(__file__).parent / 'fixtures/combat_recording/battle_169.jpg'
    image = cv2.cvtColor(cv2.imread(str(recording)), cv2.COLOR_BGR2RGB)
    desktop.ctx.tm = TemplateMatcher(TemplateLoader())
    battle = SimpleNamespace(ctx=desktop.ctx, area_btn_normal=ScreenArea(pc_rect=Rect(1403, 916, 1505, 1017)))
    desktop.toggle(True)
    assert AutoBattleContext.is_normal_attack_btn_available(battle, image)
    layer = desktop.engine.headless_app.overlay_window
    layer.refresh()
    assert layer.marks[0][1].startswith('普通攻击 ')
    x, y, x2, y2 = layer.marks[0][0]
    assert 1403 <= x * 1920 < x2 * 1920 <= 1505
    assert 916 <= y * 1080 < y2 * 1080 <= 1017


def decode(frame):
    return cv2.imdecode(np.frombuffer(base64.b64decode(frame), np.uint8), cv2.IMREAD_COLOR)


def test_home_only_works_without_preview_or_foreground_and_clears_on_disable(desktop):
    assert desktop.toggle(True) == {'boxes': True}
    layer = desktop.engine.headless_app.overlay_window
    assert layer.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert layer.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not layer.isVisible()
    desktop.ctx.tm = Mock()
    desktop.ctx.tm.crop_and_match_template.return_value.max = MatchResult(.96, 32, 26, 96, 54)
    area = ScreenArea('返回', pc_rect=Rect(160, 82, 400, 200), template_id='back')
    screen_utils.find_area_in_screen(desktop.ctx, desktop.frame, area)
    layer.refresh()
    assert layer.isVisible()
    assert layer.marks[0][:2] == ((.1, .1, .15, .15), '返回 96%')
    assert not preview_matches._preview.snapshot(23)
    game_overlay._place.assert_called_once_with(int(layer.winId()), 23, desktop.executor.method.hwnd_window, 960, 540)
    desktop.executor.next_frame.assert_not_called()
    assert desktop.toggle(False) == {'boxes': False}
    assert not layer.isVisible() and not layer.marks and preview_matches.match_session() is None


def test_ocr_labels_render_in_preview_and_toggles_are_independent(desktop):
    assert desktop.thumbnail(True) is None
    cache = desktop.executor._desktop_preview
    source, token = cache.session
    cache.observe(desktop.executor, source, desktop.executor.next_frame.return_value, token)
    desktop.toggle(True)
    layer = desktop.engine.headless_app.overlay_window
    ctx = ZContext.__new__(ZContext)
    ctx.controller = desktop.ctx.controller
    ctx._ocr = ctx._ocr_service = None
    ctx.__dict__['model_config'] = SimpleNamespace(ocr_use_gpu=False)
    lib = Mock()
    lib.ocr.return_value = [[([[0, 0], [192, 0], [192, 108], [0, 108]], ('确认', .97))]]
    ctx._get_ocr_lib = lambda: lib
    rows = ctx.ocr_service.get_ocr_result_list(desktop.frame, rect=Rect(192, 216, 480, 430))
    assert rows[0].data == '确认' and (rows[0].x, rows[0].y) == (192, 216)
    layer.refresh()
    assert layer.marks[0][:2] == ((.1, .2, .2, .3), '确认 97%')
    marked = decode(desktop.thumbnail(True))
    # Bright text above the rectangle, not just the frame edge.
    assert marked[31:51, 48:115].max() > 180
    assert marked[54, 70, 1] > 160
    plain = decode(desktop.thumbnail(False))
    assert plain[30:83, 48:115].max() < 90
    layer.refresh()
    assert layer.isVisible()
    assert np.array_equal(decode(desktop.thumbnail(True)), plain)
    ctx.ocr_service.get_ocr_result_list(desktop.frame, rect=Rect(192, 216, 480, 430))
    lib.ocr.assert_called_once()
    desktop.toggle(False)
    assert not layer.isVisible()
    assert np.array_equal(decode(desktop.thumbnail(True)), marked)
    assert not desktop.frame.any()


@pytest.mark.parametrize('reason', ['expiry', 'selection', 'login', 'minimized'])
def test_stale_game_results_are_removed(desktop, reason, monkeypatch):
    desktop.toggle(True)
    layer = desktop.engine.headless_app.overlay_window
    old = preview_matches.match_session()
    hit = MatchResult(.95, 200, 200, 120, 60, data='目标')
    preview_matches.record_match(old, desktop.ctx, desktop.frame, hit)
    layer.refresh()
    assert layer.isVisible()
    if reason == 'expiry':
        preview_matches.monotonic.return_value += preview_matches.VIEW_TIMEOUT + .1
    elif reason == 'selection':
        desktop.executor.method.hwnd_window.hwnd = 24
    elif reason == 'minimized':
        monkeypatch.setattr(game_overlay, '_window_shown', lambda _: False)
    else:
        sensitive_capture.begin()
        sensitive_capture.end()
    layer.refresh()
    preview_matches.record_match(old, desktop.ctx, desktop.frame, hit)
    layer.refresh()
    assert not layer.marks and not layer.isVisible()


def test_game_z_order_follows_client_below_covering_window(monkeypatch):
    gui = Mock()
    gui.ClientToScreen.return_value = (-1200, 95)
    gui.GetWindow.return_value = 99
    gui.GetWindowLong.return_value = 0
    monkeypatch.setattr(game_overlay, 'win32gui', gui)
    window = SimpleNamespace(get_capture_origin=lambda: (0, 5), x=0, y=0)
    game_overlay._place(17, 23, window, 960, 540)
    gui.SetWindowPos.assert_called_once_with(17, 99, -1200, 100, 960, 540,
                                            game_overlay.win32con.SWP_NOACTIVATE |
                                            game_overlay.win32con.SWP_NOOWNERZORDER)
