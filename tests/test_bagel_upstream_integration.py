"""ok-zzz 原生任务与贝果插件 1.2.1 的连接测试。"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.bagel_config import BagelConfig
from zzz_od.application.bagel.defs import MAP_BLACKWATER, MAP_OUTSKIRTS, MAP_RALLY
from zzz_od.application.bagel.gui.route_web_editor import BagelRouteEditor
from zzz_od.application.bagel.operation.check_keycard import KeycardStock
from zzz_od.application.bagel.route.route_model import CONTAINER_KINDS, interaction_kind
from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, load_map_locators


@pytest.fixture
def store(tmp_path, monkeypatch):
    value = BagelRouteStore(None, tmp_path)
    monkeypatch.setattr(bagel_app, 'BagelRouteStore', lambda _: value)
    return value


def config(**data):
    result = object.__new__(BagelConfig)
    result.data = data
    return result


def app_for(cfg):
    ctx = Mock()
    ctx.controller.background_mode = True
    return bagel_app.BagelApp(ctx, cfg, None)


def test_rally_and_pack_stock_use_the_same_store(store):
    rooms = [r.room_id for r in store.load_rooms()]
    cfg = config(mode='rally', keycard_rooms=rooms,
                 rally_map_modes={MAP_OUTSKIRTS: ['run', 'keycard'], MAP_BLACKWATER: ['run']})
    app = app_for(cfg)
    assert app.check_ready().is_success
    assert list(app._room_names) == rooms
    assert cfg.entry_map_name == MAP_RALLY
    walker = object.__new__(BagelRouteWalker)
    walker.rally_map_modes = cfg.rally_map_modes
    walker.store = store
    walker.keycard_rooms = tuple(rooms)
    spawns = store.load_spawns()
    for spawn in (s for s in spawns if s.rally_only):
        assert not spawn.appears_in('高危')
        assert spawn.appears_in('高危', rally=True)
        route = walker._pick_rally_route(spawn)
        if spawn.map_id == MAP_OUTSKIRTS:
            assert route.spawn_id == spawn.spawn_id
        else:
            assert route.status == walker.STATUS_ANCHOR_MISS
    north = next(s for s in spawns if s.spawn_id == 'bahamut_warehouse_north')
    for room in rooms[1:]:
        walker.keycard_rooms = (room,)
        assert walker._pick_rally_route(north).spawn_id == north.spawn_id
        assert walker.keycard_room_id == room


def test_explicitly_disabled_entry_survives_reload(store):
    room = store.load_rooms()[1]
    spawn = 'bahamut_warehouse_north'
    assert store.load_catalog().keycard_selection(room.room_id).entries[spawn]
    store.set_keycard_route(room.room_id, spawn, None)
    assert store.load_catalog().keycard_selection(room.room_id).entries[spawn] is None


def test_blackwater_and_time_limit(store):
    cfg = config(mode='run', map=MAP_BLACKWATER, difficulty='困难', stop_mode='duration', max_run_hours=1)
    app = app_for(cfg)
    assert app.check_ready().is_success
    assert app._stop_plan.deadline > datetime.now()
    app.success_rounds = 1
    assert app.decide_success_rounds().status == '继续入场'
    past = datetime.now() - timedelta(hours=2)
    app._stop_plan = bagel_app.plan_stop(past, past, 'duration', '', 1)
    assert app.enter().status == '已到停止时间'
    cfg.data['difficulty'] = '常规'
    with pytest.raises(ValueError):
        cfg.validate()


def test_container_filter_does_not_mutate_route_or_extract_marker(store):
    route = next(r for r in store.load_catalog().routes
                 if r.keycard is None and r.points[-1].kind == 'extract'
                 and any(p.kind in CONTAINER_KINDS for p in r.points))
    before = route.to_dict()
    walker = object.__new__(BagelRouteWalker)
    walker.locator = Mock()
    walker.trial_route = route
    walker.budget = Mock()
    walker.container_scope = 'electronic'
    walker._enter_point = Mock()
    assert walker._start_route_at(store.load_catalog().spawn(route.spawn_id)).is_success
    assert walker.source_route.to_dict() == before
    filtered = walker.routes[0]
    assert len(filtered.points) == len(route.points)
    for point in filtered.points:
        if point.kind in CONTAINER_KINDS:
            assert interaction_kind(point.kind) == 'electronic_safe'


def test_buy_limit_and_count_disagreement_stop_before_buying(store, monkeypatch):
    room = store.load_rooms()[0].room_id
    cfg = config(mode='keycard', keycard_rooms=[room], map=MAP_OUTSKIRTS, auto_buy_keycard=True,
                 buy_keycard_count=5, buy_keycard_limit=2)
    app = app_for(cfg)
    assert app.check_ready().is_success
    shop = Mock()
    monkeypatch.setattr(bagel_app, 'BagelBuyKeycard', shop)
    for count in (None, -1, True, False):
        app._stock = KeycardStock({room: count}, (1, 10))
        assert app.auto_buy_cards().is_fail
    shop.assert_not_called()
    app._stock = KeycardStock({room: 0}, (1, 10))
    shop.return_value.execute.return_value.success = True
    app.auto_buy_cards()
    assert shop.call_args.args[1] == [(app._room_names[room], 2)]
    assert app._buy_pending == {room: 2}
    assert app.auto_buy_cards().is_fail
    shop.assert_called_once()


@pytest.mark.parametrize('mode', ['safe', 'warehouse'])
def test_recovered_items_are_deposited_without_resale_or_crafting(monkeypatch, mode):
    from onedragon.base.operation.operation_base import OperationResult

    cfg = config(mode='extract', map=MAP_OUTSKIRTS, loadout_preset='', auto_clean_warehouse=True,
                 auto_craft_disk=True, sell_mode=mode)
    app = app_for(cfg)
    app._map_layers = []
    app._carried_disks = 5
    app._after_round_wait = Mock()
    app._record_route = Mock()
    walker = Mock(lost_items_requested=True, last_screenshot=None, routes=[])
    walker.execute.return_value = OperationResult(True, BagelRouteWalker.STATUS_DONE)
    factory = Mock(return_value=walker, STATUS_DONE=BagelRouteWalker.STATUS_DONE)
    monkeypatch.setattr(bagel_app, 'BagelRouteWalker', factory)
    monkeypatch.setattr(bagel_app, 'collect_round_garbage', Mock())
    deposit = Mock()
    deposit.return_value.execute.return_value = OperationResult(
        True, bagel_app.BagelDeposit.STATUS_DONE, data={'carried_s_disks': 3},
    )
    monkeypatch.setattr(bagel_app, 'BagelSettleWarehouse', deposit)
    craft = Mock()
    monkeypatch.setattr(bagel_app, 'BagelCraftDisk', craft)
    back = Mock()
    back.return_value.execute.return_value = OperationResult(True, '已返回')
    monkeypatch.setattr(bagel_app, 'BagelReturn', back)

    for attempted in (True, False):
        walker.lost_items_requested = attempted
        assert app.run_flow().is_success
        assert app._protect_lost_items
        assert app._settle_warehouse(finishing=True).success
        deposit.assert_called_with(app.ctx, False, filter_groups=(), sell_due=True)
        assert app._carried_disks == 0
        assert app.return_after_success().is_success
        craft.assert_not_called()
    app._init_investigation()
    assert not app._protect_lost_items


def test_auto_sell_default_and_red_protection():
    cfg = config(mode='red', auto_clean_warehouse=True, clean_mode='custom',
                 clean_steps=[{'types': ['其他'], 'qualities': ['Z', 'S']}])
    assert cfg.sell_mode == 'safe'
    assert all('Z' not in values for values in cfg.active_sell_items.values())
    cfg.data['sell_mode'] = 'warehouse'
    with pytest.raises(ValueError):
        cfg.validate()


def test_browser_session_roundtrip_and_guards(store):
    busy = False
    editor = BagelRouteEditor(store, lambda: busy)
    try:
        home = editor.start()
        base = editor.server.base_url
        headers = {'X-Bagel-Token': editor.server.token, 'Content-Type': 'application/json'}
        def command(name, data):
            req = Request(base + '/api/routes/' + name, json.dumps(data).encode(), headers)
            with urlopen(req, timeout=5) as response:
                return json.load(response)
        with urlopen(home, timeout=5) as response:
            assert '撤离点' in response.read().decode()
        with pytest.raises(HTTPError):
            urlopen(base + '/api/state', timeout=5)
        with pytest.raises(HTTPError):
            urlopen(base + '/assets/game_data/map_locator/../bagel/keycard_rooms.yml', timeout=5)
        with urlopen(Request(base + '/api/state', headers=headers), timeout=5) as response:
            state = json.load(response)
        assert len(state['spawns']) >= 18 and not state['status_error']
        src = next(r for r in state['routes'] if r['active'] and r['keycard'] is None)
        ref = command('copy', {'name': '副本', 'ref': src})['data']
        assert command('save', {**ref, 'points': src['points']})['ok']
        assert command('validate', {'ref': ref})['ok']
        assert command('activate', {'spawn_id': src['spawn_id'], 'ref': ref})['ok']
        busy = True
        assert not command('delete', ref)['ok']
        busy = False
        assert command('rename', {**ref, 'name': '改名'})['ok']
        assert command('delete', ref)['ok']
        assert not store.load_catalog().active_ref(src['spawn_id'])
    finally:
        editor.close()


def test_recorded_spawn_frames_lock_expected_layer(store):
    layers = load_map_locators()
    samples = Path(__file__).parent / 'fixtures/bagel/spawns'
    spawns = {s.spawn_id: s for s in store.load_spawns()}
    anchors = [(s.layer, (round(s.x), round(s.y)), min(16, round(s.radius)))
               for s in spawns.values() if s.appears_in('高危', rally=True)]
    paths = list(samples.glob('*.webp'))
    assert len(paths) >= 13
    for path in paths:
        expected = spawns[path.stem.removesuffix('_live')]
        screen = np.asarray(Image.open(path).convert('RGB'))
        if screen.shape[:2] == (1080, 1920):
            screen = screen[206:407, 1533:1734]
        locator = MultiMapLocator(layers)
        hit = locator.locate_at(screen, anchors)
        assert hit and hit[0].name == expected.layer and expected.distance_to(*hit[2]) <= 16, path


def test_task_form_applies_multiple_rooms_and_rally_actions(store, monkeypatch):
    from types import SimpleNamespace
    from src.tasks.app_task_base import AppTaskBase
    from src.tasks.app_option_ui import option_schema
    from zzz_od.application.bagel.route import route_store
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: store.data_dir)
    cfg = config()
    cfg.save = Mock()
    rooms = [r.room_id for r in store.load_rooms()]
    settings = dict(mode='rally', map=MAP_BLACKWATER, difficulty='高危',
                    keycard_room='|'.join(rooms), auto_buy_keycard=False, rally_outskirts='run|keycard',
                    rally_janus='skip', rally_blackwater='run', container_scope='safe', sell_mode='safe',
                    clean_steps='[]', stop_mode='clock', stop_at_time='20:45')
    schema = option_schema('bagel', 'keycard_room', config=settings)
    assert settings['keycard_room'] in schema['options']
    task = SimpleNamespace(ctx=Mock(), app_id='bagel', config=settings, _option_keys=list(settings),
                           name='贝果', log_info=Mock())
    task.ctx.run_context.get_config.return_value = cfg
    task._parse_option = AppTaskBase._parse_option.__get__(task)
    AppTaskBase.apply_options(task)
    assert cfg.keycard_rooms == rooms
    assert cfg.rally_map_modes[MAP_OUTSKIRTS] == ('run', 'keycard')
    assert cfg.rally_map_modes['雅努斯幻境'] == ()
    assert cfg.container_scope == 'safe'
    assert cfg.stop_mode == 'clock'
    assert cfg.save.call_count == 1


def test_low_yield_needs_confirmed_quantity():
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    from zzz_od.application.bagel.vision.search_progress import BagelSearchProgress
    from zzz_od.application.bagel.vision.slots import SLOT_EMPTY, SLOT_ITEM
    op = object.__new__(BagelStoreSafe)
    op._clear_low_yield_rules()
    op.low_yield_max = 3
    progress = op._search_progress = BagelSearchProgress()
    assert op._check_low_yield_count() is None
    for stamp in [1, 2, 3]:
        progress.observe([SLOT_ITEM, SLOT_ITEM, SLOT_EMPTY], stamp, stamp)
    assert op._check_low_yield_count().status == op.STATUS_LOW_YIELD


def test_template_timing_is_opt_in(monkeypatch):
    from onedragon.utils import cv2_utils
    from onedragon.utils.match_profiler import MatchProfiler
    source = np.random.default_rng(0).integers(0, 256, (128, 128, 3), dtype=np.uint8)
    template = source[18:50, 24:63]
    profiler = MatchProfiler()
    monkeypatch.setattr(cv2_utils, 'profiler', profiler)
    for enabled in (False, True):
        profiler.enabled = enabled
        best = cv2_utils.match_template(source, template, .95, only_best=True).max
        assert (best.x, best.y) == (24, 18)
        assert ('test_bagel_upstream_integration' in profiler.report()) is enabled


def test_auction_cap_counts_only_verified_uninterrupted_same_week():
    from zzz_od.application.bagel.bagel_run_record import BagelRunRecord
    from zzz_od.application.bagel.stats import BagelSafeLedger
    from zzz_od.application.bagel.vision.item_vision import ITEM_TYPE_EVENT
    ledger = BagelSafeLedger()
    ledger.record_visible_items({0: (ITEM_TYPE_EVENT, 'S', None)})
    assert ledger.auction_card_seen
    ledger.clear_slot(0)
    assert not ledger.auction_card_seen
    app = app_for(config())
    record = object.__new__(BagelRunRecord)
    record.data = {}
    record.save = Mock()
    record.current_week = Mock(return_value='20261221')
    app.run_record = record
    app.ctx.run_context.inputs_taken = False
    for interrupted, week, success in [(True, '20261221', True), (False, '20261214', True),
                                       (False, '20261221', False)]:
        app._auction_interrupted = interrupted
        app._auction_exit_week = week
        app._record_auction_settlement(success)
    assert record.auction_card_miss_streak == 0
    for _ in range(2):
        app._auction_exit_week = '20261221'
        app._record_auction_settlement(True)
    assert record.is_auction_card_capped()
    record.record_auction_card_notice_seen()
    assert not record.is_auction_card_capped()
