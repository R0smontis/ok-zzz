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
from zzz_od.application.bagel.route import route_store, route_walker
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
    cfg = Mock(is_record=False, is_keycard=False, is_combat=False, uses_loadout=True, map='城郊幻境',
               route_override=str(route.ref))
    app = bagel_app.BagelApp(ctx, cfg, None)
    assert app.check_ready().is_success and app._selected_route == route.ref
    assert not store.load_catalog().is_active(route)
    cfg.route_override = ''
    assert bagel_app.BagelApp(ctx, cfg, None).check_ready().is_fail
    store.set_active_route(route.spawn_id, route.ref)
    assert bagel_app.BagelApp(ctx, cfg, None).check_ready().is_success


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
    assert store.load_catalog().route(route.ref).points[-1].kind == EXTRACT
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
