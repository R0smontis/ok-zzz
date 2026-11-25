"""Recording persists an ordered v3 route that can be selected without activating it."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from onedragon.base.geometry.rectangle import Rect
from pynput.keyboard import Key, KeyCode
from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum as R
from src.tasks.app_option_ui import option_schema
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.bagel_app import BagelApp
from zzz_od.application.bagel.route import route_recorder
from zzz_od.application.bagel.route.route_model import EXTRACT, BagelRoute, check_run_points
from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.vision import timer


def test_recording_saves_last_point_when_f8_immediately_follows_it(monkeypatch, tmp_path):
    store = BagelRouteStore(None, data_dir=tmp_path)
    spawn = store.load_spawns()[0]
    layer = SimpleNamespace(name=spawn.layer, image_path=tmp_path / 'map.png', origin=(0, 0))
    x, y = round(spawn.x), round(spawn.y)
    centers = iter([(x, y), (x+8, y), (x+24, y)])
    locate = lambda _: (layer, .95, next(centers))
    monkeypatch.setattr(route_recorder, 'MultiMapLocator', lambda _: SimpleNamespace(lock_map=Mock(), locate=locate))
    monkeypatch.setattr(route_recorder, 'BagelRouteStore', lambda _: store)
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda hwnd: hwnd == 42)
    keys = Mock()

    def listener(on_press):
        keys.bind(on_press)
        return keys

    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    controller = Mock()
    controller.game_win.get_hwnd.return_value = 42
    context = SimpleNamespace(
        controller=controller,
        run_context=SimpleNamespace(is_context_stop=False, is_context_running=True),
        screen_loader=SimpleNamespace(get_area=lambda *_: SimpleNamespace(pc_rect=Rect(0, 0, 100, 100))),
    )
    frames = iter([(1, '1'), (2, '4'), (3, '8')])

    def screenshot():
        stamp, key = next(frames)
        on_press = keys.bind.call_args.args[0]
        on_press(KeyCode.from_char(key))
        if key == '8':
            on_press(Key.f8)
        return stamp, np.zeros((100, 100, 3), np.uint8)

    controller.screenshot.side_effect = screenshot
    recorder = route_recorder.BagelPointRecorder(context, '测试路线', spawn, map_layers=[layer])
    recorder.run()
    assert recorder.failure is None
    saved = recorder.saved_route
    payload = json.loads((store.custom_dir / f'{saved.route_id}.route.json').read_text(encoding='utf-8'))
    assert payload['version'] == 3
    catalog = store.load_catalog()
    route = catalog.route(saved.ref)
    assert [(p.x, p.kind) for p in route.points] == [(x, 'beacon'), (x+8, 'box'), (x+24, EXTRACT)]
    assert check_run_points(route, require_extract=True) is None
    assert not catalog.is_active(route)
    import zzz_od.application.bagel.route.route_store as route_store
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    assert option_schema('bagel', 'route_override')['option_labels'][str(route.ref)] == '测试路线'
    keys.stop.assert_called_once()


def test_recording_ignores_keys_in_other_windows_and_does_not_save_on_cancel(monkeypatch, tmp_path):
    store = BagelRouteStore(None, data_dir=tmp_path)
    spawn = store.load_spawns()[0]
    layer = SimpleNamespace(name=spawn.layer, image_path=tmp_path / 'map.png', origin=(0, 0))
    state = SimpleNamespace(is_context_stop=False, is_context_running=True)
    foreground = True
    listener = Mock()
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda _: foreground)
    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    monkeypatch.setattr(route_recorder, 'BagelRouteStore', Mock(return_value=store))
    monkeypatch.setattr(route_recorder, 'MultiMapLocator', lambda _: SimpleNamespace(
        lock_map=Mock(), locate=lambda _: (layer, 0.99, (round(spawn.x), round(spawn.y))),
    ))
    controller = Mock()
    controller.game_win.get_hwnd.return_value = 42
    ctx = SimpleNamespace(controller=controller, run_context=state, screen_loader=SimpleNamespace(
        get_area=lambda *_: SimpleNamespace(pc_rect=Rect(0, 0, 100, 100)),
    ))
    points = Mock()
    captures = iter([1, 2])

    def screenshot():
        nonlocal foreground
        stamp = next(captures)
        press = listener.call_args.kwargs['on_press']
        if stamp == 1:
            press(KeyCode.from_char('1'))
            foreground = False
            press(KeyCode.from_char('4'))
            press(Key.f8)
            foreground = True
        else:
            state.is_context_stop = True
            state.is_context_running = False
            press(Key.f8)
        return stamp, np.zeros((100, 100, 3), np.uint8)

    controller.screenshot.side_effect = screenshot
    recorder = route_recorder.BagelPointRecorder(ctx, '取消测试', spawn, on_point=points, map_layers=[layer])
    recorder.run()
    assert [call.args[0].kind for call in points.call_args_list] == ['beacon']
    assert recorder.saved_route is None
    assert not list(store.custom_dir.glob('*.route.json'))
    listener.return_value.stop.assert_called_once()


def test_legacy_route_loads_but_cannot_be_used_for_extraction():
    store = BagelRouteStore(None)
    routes, _ = store.load_routes()
    sample = next(route for route in routes if route.keycard is None)
    legacy = BagelRoute.from_dict({**sample.to_dict(), 'version': 2}, sample.source)
    assert legacy.points == sample.points
    assert check_run_points(legacy) is None
    assert check_run_points(legacy, require_extract=True) == '路线缺少撤离点'


@pytest.mark.parametrize(('frame', 'source', 'seconds'), [
    ('p1-run-hud', (3024, 1898), 24 * 60 + 46),
    ('p3-run-prompt', (3024, 1898), 17 * 60 + 14),
    ('p1-run-hud-169', (2560, 1440), 11 * 60 + 22),
    # The stretch of a 16:10 client moves the display; without the geometry it must not be guessed.
    ('p1-run-hud', (1920, 1080), None),
    ('p8-run-pause', (3024, 1898), None),
    ('entry-hub', (3024, 1898), None),
])
def test_countdown_is_read_from_lit_segments_and_never_guessed(frame, source, seconds):
    import cv2
    screen = cv2.imread(f'tests/fixtures/bagel/{frame}.png')
    ctx = SimpleNamespace(controller=SimpleNamespace(frame_geometry={'source': list(source)}))
    assert timer.read_remaining_seconds(ctx, screen) == seconds
    assert timer.read_remaining_seconds(ctx, None) is None


@pytest.mark.parametrize(('stopped', 'saved'), [(False, True), (False, False), (True, False)])
def test_recording_exits_once_without_selling_or_counting_failure(monkeypatch, stopped, saved):
    ctx = Mock()
    ctx.run_context.is_context_stop = stopped
    config = SimpleNamespace(is_record=True, auto_clean_warehouse=True)
    app = BagelApp(ctx, config, None)
    app._after_round_wait = Mock()
    app.consecutive_failures = 2
    app.rounds_since_sell = 3
    detail = 'custom_saved' if saved else '保存失败：写入被拒绝'
    app._previous_round_result = OperationRoundResult(
        R.SUCCESS if saved else R.FAIL, status=app.STATUS_RECORD_END, data=detail,
    )
    exit_game = Mock()
    settle = Mock()
    exit_game.return_value.execute.return_value = SimpleNamespace(success=True)
    settle.return_value.execute.return_value = SimpleNamespace(success=True)
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app, 'BagelSettleWarehouse', settle)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    result = app.finish_recording()
    if stopped:
        assert result.is_fail and result.status == '已取消录制'
        exit_game.assert_not_called()
        settle.assert_not_called()
    else:
        exit_game.return_value.execute.assert_called_once()
        settle.assert_called_once_with(ctx, auto_clean=False)
        settle.return_value.execute.assert_called_once()
        if saved:
            assert result.is_success and result.data == detail
        else:
            assert result.is_fail and result.status == detail
    assert app.consecutive_failures == 2 and app.rounds_since_sell == 3


def test_extraction_budget_survives_unreadable_timer_and_respects_difficulty(monkeypatch):
    reads = Mock(side_effect=[481, None, 460])
    monkeypatch.setattr(timer, 'read_remaining_seconds', reads)
    budget = timer.ExtractionBudget(closes_at=300, margin=120)
    assert budget.decision(100, 3) is None
    budget.observe(None, None, 100)
    assert budget.decision(100, 3) is None
    budget.observe(None, None, 101)
    assert reads.call_count == 1
    assert budget.decision(101, 3) == 'skip'
    budget.observe(None, None, 105)
    assert budget.decision(160, 3) == 'skip'
    assert budget.decision(161, 0) == 'exit'
    budget.observe(None, None, 161)
    assert budget.decision(161, 2) == 'skip'
    assert budget.decision(161, 1) is None
