"""录像 B 的分段定位与到点回放。未模拟摇杆移动，录像也不是仓库北开局。"""
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from src.tasks.app_option_ui import option_schema
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.operation.extract import anchor_prompt_visible
from zzz_od.application.bagel.route import route_stats, route_store, route_walker
from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT
from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, load_map_locators


NAME = '巴哈姆特仓库_北-仓库撤离'
LAYER = '城郊幻境/05_1_0'


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    return BagelRouteStore(None)


@pytest.fixture
def route(store):
    catalog = store.load_catalog()
    route = next(r for r in catalog.routes if r.route_id == NAME)
    assert not catalog.is_active(route)
    assert catalog.spawn(route.spawn_id).initial_route is None
    return route


def test_north_route_opt_in_only(store, route, monkeypatch):
    monkeypatch.setattr(bagel_app.usage, 'log_start', Mock())
    for mode in ('extract', 'combat'):
        for area in ('城郊幻境', '雅努斯幻境'):
            labels = option_schema('bagel', 'route_override', config={'mode': mode, 'map': area})['option_labels']
            assert labels.get(str(route.ref)) == (NAME + '（试验）' if area == '城郊幻境' else None)
    ctx = Mock()
    ctx.controller.background_mode = True
    cfg = Mock(is_record=False, is_keycard=False, is_combat=False, is_red_collection=False,
               uses_loadout=True, map='城郊幻境',
               route_override=str(route.ref))
    app = bagel_app.BagelApp(ctx, cfg, None)
    assert app.check_ready().is_success and app._selected_route == route.ref
    assert not store.load_catalog().is_active(route)
    cfg.route_override = ''
    assert bagel_app.BagelApp(ctx, cfg, None).check_ready().is_fail
    store.set_active_route(route.spawn_id, route.ref)
    assert bagel_app.BagelApp(ctx, cfg, None).check_ready().is_success


def test_stairs_leave_the_crate_on_the_west_side(store):
    routes = {r.route_id: r for r in store.load_catalog().routes}
    for name in ('巴哈姆特仓库_北', '巴哈姆特仓库_东', '野人镇_东', '野人镇_西'):
        points = routes[name + '-楼梯撤离'].points
        crate = next(i for i, p in enumerate(points) if p.kind == 'box' and (p.x, p.y) == (1044, 683))
        # 实机在箱子东侧 (1047,678) 反复受阻，沿西侧离开可直接接回楼梯。
        assert [(p.x, p.y, p.kind) for p in points[crate + 1:crate + 3]] == [
            (1040, 679, BEACON), (1034, 674, BEACON),
        ]


def test_outskirts_extraction_can_cover_every_spawn_without_changing_defaults(store):
    catalog = store.load_catalog()
    area = '城郊幻境'
    spawns = [s for s in catalog.spawns if s.map_id == area and not s.rally_only]
    before = {s.spawn_id: catalog.active_ref(s.spawn_id) for s in spawns}
    assert not any(before.values())
    choices = {}
    for spawn in spawns:
        end = '旅馆至公路撤离' if spawn.name.startswith('风蚀公路') else '楼梯撤离'
        route = next(r for r in catalog.routes if r.route_id == f'{spawn.name}-{end}')
        choices[spawn.spawn_id] = catalog.selected_run(str(route.ref), area, require_extract=True)
    store.save_map_routes(area, choices, previous=before, require_extract=True)
    for spawn in spawns:
        route = store.active_route(spawn.spawn_id)
        assert route.spawn_id == spawn.spawn_id and route.points[-1].kind == EXTRACT
        transitions = [(a, b) for a, b in zip(route.points, route.points[1:]) if a.layer != b.layer]
        if spawn.name.startswith('野人镇'):
            (lift, landing), = transitions
            assert lift.kind == 'elevator' and landing.layer == LAYER
        else:
            assert not transitions
        if route.points[-1].layer == LAYER:
            # 同一分层上下楼叠图，轨迹必须经过两次转向，再从货架南侧绕回西行道。
            track = np.array([(p.x, p.y) for p in route.points])
            i = 0
            for observed in [(1018, 674), (989, 675), (986, 663), (1019, 660),
                             (1021, 692), (1019, 703), (1007, 707), (1001, 689), (982, 689)]:
                hits = np.flatnonzero(np.linalg.norm(track[i:] - observed, axis=1) <= route_walker.ARRIVE_RADIUS)
                assert hits.size, (spawn.name, observed)
                i += hits[0] + 1


def test_ground_loot_and_combat_income_without_opening_a_container(store, route, real_ocr, monkeypatch):
    ctx = Mock()
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.controller.game_config.turn_dx = 1.0
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock())
    walker = route_walker.BagelRouteWalker(ctx, budget=Mock())
    walker.routes = [route]
    walker._enter_point(0, len(route.points))
    walker._after_round_wait = Mock()
    frame = np.zeros((1080, 1920, 3), np.uint8)
    with np.load(FIXTURES / 'warehouse-pad-live.npz') as data:
        frame[355:405, 1785:1915] = data['survey']
        clock = data['clock']
    walker.last_screenshot = frame
    assert walker.finish_route().is_success and walker.survey_value is None
    walker.last_screenshot = frame.copy()
    walker.last_screenshot[60:103, 1598:1762] = clock
    assert walker.finish_route().is_success
    assert walker.survey_value == 2519
    assert walker.ledger.loot_value()[0] == 0


def test_defeat_keeps_pre_combat_hud_income_without_overwriting_the_result(store, route, real_ocr, monkeypatch):
    ctx = Mock()
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.controller.game_config.turn_dx = 1.0
    worker = Mock(instant_idle=True, movement_idle=True)
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    combat = Mock()
    walker = route_walker.BagelRouteWalker(ctx, budget=Mock(), combat=combat)
    walker._after_round_wait = Mock()
    walker._has = Mock(return_value=False)
    walker.routes = [route]
    walker._enter_point(0, len(route.points) - 1)
    hud = np.zeros((1080, 1920, 3), np.uint8)
    with np.load(FIXTURES / 'warehouse-combat-income.npz', allow_pickle=False) as data:
        hud[355:405, 1785:1915] = data['hud']
        hud[60:103, 1598:1762] = data['clock']
    result_frame = np.zeros_like(hud)
    walker.last_screenshot = hud
    walker.last_screenshot_time = 50.

    def defeat(*args, **kwargs):
        assert walker.survey_value is None
        walker.last_screenshot = result_frame
        walker.last_screenshot_time = 110.
        return 'defeated'

    combat.fight.side_effect = defeat
    assert walker._check_encounter().status == walker.STATUS_DEFEATED
    assert walker.last_screenshot is result_frame and walker.last_screenshot_time == 110.
    assert walker.survey_value == 300
    assert walker.ledger.loot_value()[0] == 0


def test_segment_joins_and_polyline_match_measured_track(route):
    # 前两段逆向取样，后续在打开容器、离开本区再返回等位置分段。
    with np.load(FIXTURES / 'warehouse-north-b.npz') as data:
        track = data['track'].astype(float)
        indices = {frame: i for i, frame in enumerate(data['frames'])}
        turns = [indices[frame] for frame in data['point_frames']]
    assert len(track) == len(indices) == 1255
    assert len(route.points) == len(turns) == 50
    assert all(p.layer == LAYER for p in route.points)
    assert [(i, p.kind) for i, p in enumerate(route.points) if p.kind != BEACON] == [
        (16, 'cardboard_box'), (24, 'box'), (31, 'box'), (49, EXTRACT),
    ]
    np.testing.assert_array_equal(track[turns], [(p.x, p.y) for p in route.points])
    assert turns[0] == 0 and turns[-1] == len(track) - 1
    assert np.linalg.norm(np.diff(track, axis=0), axis=1).max() <= np.sqrt(10)
    for a, b in zip(turns, turns[1:]):
        assert a < b
        delta = track[b] - track[a]
        offsets = track[a:b + 1] - track[a]
        fraction = np.clip((offsets @ delta) / (delta @ delta), 0, 1)
        distances = np.linalg.norm(offsets - np.outer(fraction, delta), axis=1)
        assert distances.max() < route_walker.ARRIVE_RADIUS


def test_all_north_waypoints_and_anchor_using_native_minimaps(monkeypatch, store, route, real_ocr):
    ctx = Mock()
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.controller.game_win.get_hwnd.return_value = None
    ctx.controller.game_config.turn_dx = 1.0
    worker = Mock(spec_set=route_walker.BagelInputWorker)
    worker.instant_idle = True
    worker.forward_step_active.return_value = False
    worker.forward_released_at = 0.0
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    # 模拟剩余时间只够赶路。自动按路线推进，三个容器点都要通过，不尝试打开。
    budget = Mock()
    budget.decision.return_value = 'skip'
    layers = load_map_locators()
    walker = route_walker.BagelRouteWalker(ctx, route_ref=route.ref, map_id='城郊幻境',
                                          skip_other_spawns=True, budget=budget, map_layers=layers)
    walker._after_round_wait = Mock()
    walker._check_hud = Mock(return_value=None)
    with np.load(FIXTURES / 'warehouse-north-b.npz') as data:
        tiles = data['minimaps']

    def show(index):
        if index < len(tiles):
            native = np.zeros((720, 1152, 3), np.uint8)
            native[120:248, 917:1044] = tiles[index]
        else:
            native = cv2.imread(str(FIXTURES / 'anchor-b-2314.png'))
        walker.last_screenshot_time = 100 + index * 0.25
        walker.last_screenshot = normalize_bgr(native)

    # 首两张是北出生点附近的过路画面，实际对局从野人镇开始。
    show(0)
    assert not walker.anchor().is_success
    show(1)
    assert walker.anchor().is_success and walker.spawn.spawn_id == route.spawn_id
    assert walker.routes[0].points[-1].kind == BEACON
    assert walker.source_route is not None and walker.source_route.points[-1].kind == EXTRACT
    assert store.load_catalog().route(route.ref).points[-1].kind == EXTRACT
    assert route_stats.route_version(walker.source_route) == route_stats.route_version(route)
    for index, point in enumerate(route.points):
        # 夹具省略途中的小地图，跳点超出局部追踪半径。每张独立跨层搜索，不借用上一次定位。
        walker.locator = MultiMapLocator(layers)
        walker.locator.lock_map('城郊幻境')
        show(index + 1)
        assert walker.dispatch().status == '下一格是途径点'
        assert walker.navigate().status == '已到点', index
        assert walker.locator.current.name == LAYER
        assert walker.position == (point.x, point.y)
        assert walker.cursor == index + 1
    assert walker.dispatch().status == '路线走完'
    assert walker.check_surroundings().status == '现场无交互物'
    assert walker.finish_route().status == walker.STATUS_DONE
    assert anchor_prompt_visible(ctx, walker.last_screenshot)
    worker.hold_forward.assert_not_called()
    worker.hold_interact.assert_not_called()
    worker.tap_interact.assert_not_called()


def test_extract_route_record_matches_catalog_version_in_report(store, route):
    """撤离路线运行时会把末点改写为途径点，但统计记录必须保持原始目录版本号。"""
    store.set_active_route(route.spawn_id, route.ref)
    runtime_copy = route.copy()
    runtime_copy.points[-1] = route_walker.BagelRoutePoint(
        runtime_copy.points[-1].x, runtime_copy.points[-1].y, runtime_copy.points[-1].layer, BEACON,
    )
    assert route_stats.route_version(runtime_copy) != route_stats.route_version(route)
    record = route_stats.BagelRouteRecord(
        ended_at='2026-12-17T22:30:21+08:00',
        instance=1,
        map_id=route.map_id,
        spawn_id=route.spawn_id,
        route_source=route.source,
        route_id=route.route_id,
        route_name=route.name,
        route_version=route_stats.route_version(route),
        outcome='成功入仓',
        seconds=374.1,
        income=1177,
    )
    lines = route_stats.report_lines([record], store.load_catalog())
    matched = [line for line in lines if route.name in line]
    assert len(matched) == 1
    assert '1 局' in matched[0] and '成功率 100%' in matched[0] and '1.2K' in matched[0]
    assert '暂无记录' not in matched[0]
