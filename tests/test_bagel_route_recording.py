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

    def listener(on_press, on_release):
        keys.bind(on_press, on_release)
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
    sample = next(route for route in routes if route.keycard is None and route.points[-1].kind != EXTRACT)
    legacy = BagelRoute.from_dict({**sample.to_dict(), 'version': 2}, sample.source)
    assert legacy.points == sample.points
    assert check_run_points(legacy) is None
    assert check_run_points(legacy, require_extract=True) == '路线缺少撤离点'


def test_recording_needs_two_fresh_matches_on_the_registered_layer(monkeypatch, tmp_path):
    store = BagelRouteStore(None, data_dir=tmp_path)
    spawn = next(s for s in store.load_spawns() if s.spawn_id == 'bahamut_warehouse_north')
    monkeypatch.setattr(bagel_app.usage, 'log_start', Mock())
    app = BagelApp(Mock(), Mock(map=spawn.map_id), None)
    app._reset_round_route()
    app._after_round_wait = Mock()
    layer = SimpleNamespace(name=spawn.layer)
    other = SimpleNamespace(name='城郊幻境/Custom4')
    app._map_layers = [layer, other]
    app._recording_spawns = [spawn]
    locate = Mock(side_effect=[(loc, .99, (spawn.x, spawn.y)) for loc in (layer, other, layer, layer)])
    app._recording_locator = SimpleNamespace(locate=locate)
    monkeypatch.setattr(bagel_app, 'crop_minimap', Mock())
    for stamp in (1, 1, 0.5, 2, 3, 3, float('nan')):
        app.last_screenshot_time = stamp
        assert app._identify_recording_spawn(None).result == R.WAIT
    assert locate.call_count == 3 and app.attempts == 0
    app.last_screenshot_time = 4
    assert app._identify_recording_spawn(None).status == app.STATUS_RECORD
    assert app._round_spawn == spawn and app.attempts == 1


def test_builtin_routes_match_registered_spawns_and_mode_requirements(tmp_path):
    from zzz_od.application.bagel.route.spawn import match_spawn
    store = BagelRouteStore(None, data_dir=tmp_path)
    catalog = store.load_catalog()
    assert not catalog.errors
    assert not catalog.selection_problems()
    assert {s.map_id for s in catalog.spawns} >= {'雅努斯幻境', '城郊幻境'}
    for spawn in catalog.spawns:
        assert match_spawn(catalog.spawns, spawn.layer, (spawn.x, spawn.y)).spawn == spawn
    for route in catalog.routes:
        if route.keycard is not None:
            assert catalog.segment_problem(route) is None
            if route.is_entry_segment:
                joined = catalog.keycard_route(route.keycard.room_id, route.spawn_id)
                assert joined is not None and joined.map_id == route.map_id
            continue
        assert catalog.selected_run(str(route.ref), route.map_id, require_extract=False) == route.ref
        if route.points[-1].kind == EXTRACT:
            assert catalog.selected_run(str(route.ref), route.map_id, require_extract=True) == route.ref
        else:
            with pytest.raises(ValueError, match='缺少撤离点'):
                catalog.selected_run(str(route.ref), route.map_id, require_extract=True)


def test_catalog_skips_route_files_with_duplicate_ids(tmp_path):
    store = BagelRouteStore(None, data_dir=tmp_path)
    source = next(store.sample_dir.glob('*.sample.route.json'))
    payload = json.loads(source.read_text(encoding='utf-8'))
    duplicate = dict(payload, name='副本同标识')
    store.custom_dir.mkdir(parents=True)
    (store.custom_dir / 'custom_duplicate.route.json').write_text(
        json.dumps(duplicate, ensure_ascii=False), encoding='utf-8',
    )

    catalog = store.load_catalog()
    same_id = [route for route in catalog.routes if route.route_id == payload['route_id']]
    assert len(same_id) == 1
    assert same_id[0].source == 'default'
    assert any('路线标识' in error and payload['route_id'] in error for error in catalog.errors)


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
    reads = Mock(side_effect=[481, None, 460, 455])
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
    assert budget.decision(161, 0) == 'exit'
    budget.observe(None, None, 166)
    assert budget.decision(166, 2) == 'skip'
    assert budget.decision(166, 1) is None


def test_selection_checks_only_current_map_and_rejects_keycard_entries(tmp_path):
    from zzz_od.application.bagel.route.route_model import BagelRouteRef
    catalog = BagelRouteStore(None, data_dir=tmp_path).load_catalog()
    entry = next(route for route in catalog.routes if route.is_entry_segment)
    spawn = catalog.spawn(entry.spawn_id)
    other = next(item for item in catalog.spawns if item.map_id != spawn.map_id)
    catalog.active = {spawn.spawn_id: entry.ref, other.spawn_id: BagelRouteRef('custom', 'missing')}
    assert len(catalog.selection_problems()) == 2
    assert len(catalog.selection_problems(spawn.map_id)) == 1
    assert '开房卡' in catalog.selection_problems(spawn.map_id)[0]
    assert 'missing' in catalog.selection_problems(other.map_id)[0]
    catalog.active[spawn.spawn_id] = None
    assert not catalog.selection_problems(spawn.map_id)


def test_rally_only_requires_the_selected_map_to_have_valid_routes(tmp_path):
    from zzz_od.application.bagel.route.route_model import BagelRouteRef
    from zzz_od.application.bagel.route.route_store import BagelRouteConfigError

    catalog = BagelRouteStore(None, data_dir=tmp_path).load_catalog()
    active = next(s for s in catalog.spawns if catalog.active.get(s.spawn_id))
    other = next(s for s in catalog.spawns if s.map_id != active.map_id)
    catalog.active[other.spawn_id] = BagelRouteRef('custom', 'missing')
    assert catalog.validate_run_selection(active.map_id, rally=True) > 0
    with pytest.raises(BagelRouteConfigError, match='missing'):
        catalog.validate_run_selection(other.map_id, rally=True)


@pytest.mark.parametrize(('kinds', 'message'), [
    ([], '没有点'), (['box'], '首点'), (['beacon', 'keycard_door'], '房卡门'),
    (['beacon', 'extract', 'box'], '撤离点'),
])
def test_invalid_recording_never_writes_or_activates(tmp_path, kinds, message):
    from zzz_od.application.bagel.route.route_model import BagelRoutePoint
    store = BagelRouteStore(None, data_dir=tmp_path)
    catalog = store.load_catalog()
    spawn = catalog.spawns[0]
    points = [BagelRoutePoint(spawn.x, spawn.y, spawn.layer, kind) for kind in kinds]
    with pytest.raises(ValueError, match=message):
        store.create_custom_route('错误录制', spawn.spawn_id, points=points, activate=True)
    assert not list(store.custom_dir.glob('*.route.json'))
    assert store.load_catalog().active == catalog.active


def test_entry_recording_rejects_extract_cross_map_and_door(tmp_path):
    catalog = BagelRouteStore(None, data_dir=tmp_path).load_catalog()
    entry = next(route for route in catalog.routes if route.is_entry_segment)
    spawn = catalog.spawn(entry.spawn_id)
    recorder = route_recorder.BagelPointRecorder(None, '入口', spawn, keycard=entry.keycard)
    center = round(spawn.x), round(spawn.y)
    for kind, layer in [('beacon', spawn.layer), ('extract', spawn.layer), ('box', '其他地图/Custom'),
                        ('keycard_door', spawn.layer), ('box', spawn.layer)]:
        recorder._pending.append((recorder.bindings.key_of(kind), route_recorder.time.monotonic()))
        recorder._drain_presses(layer, center)
    assert [p.kind for p in recorder.route.points] == ['beacon', 'box']


def test_trial_route_rejects_wrong_room_and_invalid_saved_entry(tmp_path):
    from dataclasses import replace
    from zzz_od.application.bagel.route.route_store import BagelRouteConfigError
    store = BagelRouteStore(None, data_dir=tmp_path)
    catalog = store.load_catalog()
    entry = next(route for route in catalog.routes if route.is_entry_segment)
    room_id = entry.keycard.room_id
    assert len(store.trial_route(entry.ref).points) > len(entry.points)
    wrong = next(r for r in catalog.routes if r.is_room_segment and r.keycard.room_id != room_id)
    catalog.keycard[room_id].room = wrong.ref
    store._write_settings(catalog.active, catalog.keycard)
    with pytest.raises(BagelRouteConfigError, match='对应的房间段'):
        store.trial_route(entry.ref)
    entry.points[-1] = replace(entry.points[-1], kind=EXTRACT)
    assert '撤离点' in catalog.segment_problem(entry)
    with pytest.raises(ValueError, match='撤离点'):
        store.create_custom_route('提前撤离', entry.spawn_id, points=entry.points, keycard=entry.keycard)
    entry.points[-1] = replace(entry.points[-1], kind='beacon', layer='其他地图/Custom')
    assert '同一地图' in catalog.segment_problem(entry)
