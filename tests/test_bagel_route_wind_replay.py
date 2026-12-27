"""录像 B 与城郊实录，30 fps，从第 0 帧编号。取样只保留小地图、提示、光圈和容器局部。

录像 B 的出生点到旅馆沿用已有点位。进院后逆向取样，再按实拍方向离开，跳过上楼和战斗。
回放核对分段定位和模拟输入，不能证明整条路线在同一局中可走通。
"""
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from src.tasks.app_option_ui import option_schema
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.extract import anchor_prompt_visible
from zzz_od.application.bagel.operation.store import BagelStoreSafe
from zzz_od.application.bagel.operation.unlock_safe import BagelUnlockSafe
from zzz_od.application.bagel.route import route_store, route_walker
from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT
from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.vision import slots
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, load_map_locators
from zzz_od.application.bagel.vision.prompt_list import PromptFrame, PromptRow, PromptSelection


LAYER = '城郊幻境/Custom3'


@pytest.fixture(scope='module')
def clip():
    with np.load(FIXTURES / 'wind-b.npz') as data:
        yield data


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    return BagelRouteStore(None)


@pytest.fixture
def context(real_ocr):
    ctx = Mock()
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.controller.game_win.get_hwnd.return_value = None
    ctx.controller.game_config.turn_dx = 1.0
    return ctx


def _screen(clip, frame):
    native = np.zeros((720, 1152, 3), np.uint8)
    if f'prompt{frame}' in clip:
        native[351:436, 780:984] = clip[f'prompt{frame}']
    elif f'ring{frame}' in clip:
        native[200:524, 425:728] = clip[f'ring{frame}']
        native[85:138, 460:695] = clip[f'label{frame}']
    else:
        native[70:380, 746:1110] = clip[f'panel{frame}']
        native[530:658, 105:440] = clip[f'slots{frame}']
    return normalize_bgr(native)


@pytest.mark.parametrize('side,count', [('低', 3), ('高', 6)])
def test_wind_choices_and_measured_segments(store, clip, side, count):
    catalog = store.load_catalog()
    routes = {r.route_id: r for r in catalog.routes}
    base = f'风蚀公路_{side}-'
    entry = routes[base + '汽车旅馆二层-入口段-默认']
    short = routes[base + '旅馆外箱']
    long = routes[base + '旅馆至公路撤离']
    assert entry.spawn_id == short.spawn_id == long.spawn_id
    assert catalog.active_ref(short.spawn_id) is None
    assert short.keycard is long.keycard is None
    assert short.points[:count] == entry.points[:count]
    assert short.points == long.points[:count + 3]
    assert all(p.layer == LAYER for p in long.points)
    assert [(i, p.kind) for i, p in enumerate(long.points) if p.kind != BEACON] == [
        (count + 2, 'electronic_safe'), (len(long.points) - 1, EXTRACT),
    ]
    for mode in ('run', 'extract', 'combat'):
        labels = option_schema('bagel', 'route_override', config={'map': '城郊幻境', 'mode': mode})['option_labels']
        assert (str(short.ref) in labels) == (mode == 'run')
        assert labels[str(long.ref)] == long.route_id + '（首领区试验）'
    assert catalog.selected_run(str(long.ref), '城郊幻境', require_extract=True) == long.ref
    with pytest.raises(ValueError, match='缺少撤离点'):
        catalog.selected_run(str(short.ref), '城郊幻境', require_extract=True)

    track, turns, frames = clip['track'].astype(float), clip['turns'], clip['frames']
    assert len(track) == len(frames) == 461
    joins = np.flatnonzero(abs(np.diff(frames)) > 1)
    assert [(frames[i], frames[i + 1]) for i in joins] == [
        (31421, 31022), (31022, 31417), (31509, 33946), (34141, 37806),
    ]
    gaps = np.linalg.norm(np.diff(track, axis=0), axis=1)
    assert gaps.max() <= 4 and gaps[joins].max() <= 1
    points = np.array([(p.x, p.y) for p in long.points[count - 1:]])
    assert len(points) == 28
    detour = np.array([(170, 388), (171, 394), (171, 400), (183, 406),
                       (202, 414), (209, 399), (215, 384)])
    np.testing.assert_array_equal(points[12:19], detour)
    # 录像在 (173,382) 后走了另一层楼梯段；路线前缀与回到 (216,377) 后的后缀仍须与实拍逐点一致。
    np.testing.assert_array_equal(track[turns[1:12]], points[1:12])
    np.testing.assert_array_equal(track[turns[14:]], points[19:])
    assert turns[0] == 0 and turns[-1] == len(track) - 1
    assert np.linalg.norm(np.diff(detour, axis=0), axis=1).max() < 25


@pytest.mark.parametrize('side, cursor, count', [('高', 6, 31), ('低', 3, 28)])
def test_ground_floor_motel_route_retains_safe_after_combat(store, side, cursor, count):
    catalog = store.load_catalog()
    route = next(r for r in catalog.routes if r.route_id == f'风蚀公路_{side}-旅馆一层绕行撤离')
    assert not catalog.is_active(route)
    assert catalog.selected_run(str(route.ref), '城郊幻境', require_extract=True) == route.ref
    assert len(route.points) == count and all(p.layer == LAYER for p in route.points)
    assert [p.kind for p in route.points if p.kind != BEACON] == ['electronic_safe', EXTRACT]
    assert [(p.x, p.y) for p in route.points[cursor - 1:cursor + 4]] == [
        (169, 382), (157, 384), (149, 382), (144, 381), (137, 380),
    ]
    reverse = route_walker.combat_return_path(route.points, cursor, LAYER, (212, 384))
    assert [(p.x, p.y) for p in reverse] == [
        (215, 384), (209, 399), (202, 414), (183, 406), (171, 400),
        (171, 394), (170, 388), (173, 382), (169, 382),
    ]
    assert not route_walker.combat_return_path(route.points, cursor, LAYER + '_1', (212, 384))
    assert not route_walker.combat_return_path(route.points, cursor, LAYER, (193, 381))
    assert not route_walker.combat_return_path(route.points, cursor, LAYER, (158, 385))


def test_wind_high_shortcut_to_motel(monkeypatch, store, context):
    catalog = store.load_catalog()
    routes = {r.route_id: r for r in catalog.routes}
    short = routes['风蚀公路_高-旅馆外箱近路']
    entry = routes['风蚀公路_高-汽车旅馆二层-入口段-近路']
    assert not catalog.is_active(short) and not catalog.is_active(entry)
    assert catalog.selected_run(str(short.ref), '城郊幻境', require_extract=False) == short.ref
    with pytest.raises(ValueError, match='缺少撤离点'):
        catalog.selected_run(str(short.ref), '城郊幻境', require_extract=True)
    assert short.points[:8] == entry.points[:8]
    assert short.points[8:] == routes['风蚀公路_高-旅馆外箱'].points[-3:]
    assert catalog.segment_problem(entry) is None
    assert catalog.keycard_selection('windworn_motel_2f').entries[entry.spawn_id] == (
        routes['风蚀公路_高-汽车旅馆二层-入口段-默认'].ref
    )

    # s4_suburbs_full.mp4 的 00:40–00:55.6，只保留 640×360 原帧的小地图。
    context.controller.frame_geometry = FrameGeometry(640, 360).snapshot()
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock())
    walker = route_walker.BagelRouteWalker(context, route_ref=entry.ref, map_id='城郊幻境')
    walker._after_round_wait = Mock()
    walker._check_hud = Mock(return_value=None)
    assert walker._start_route_at(catalog.spawn(entry.spawn_id)).is_success
    with np.load(FIXTURES / 'wind-high-shortcut.npz') as data:
        for point, tile, frame in zip(entry.points, data['minimaps'], data['frames'], strict=True):
            native = np.zeros((360, 640, 3), np.uint8)
            native[68:137, 510:579] = tile
            walker.last_screenshot = normalize_bgr(native)
            walker.last_screenshot_time = frame / 30
            assert walker.dispatch().status == '下一格是途径点'
            assert walker.navigate().status == '已到点', frame
            assert np.linalg.norm(np.subtract(walker.position, (point.x, point.y))) <= route_walker.ARRIVE_RADIUS
    assert walker.routes[0].points[len(entry.points):] == routes['汽车旅馆二层-房间段-默认'].points


def test_wind_waypoints_to_anchor(monkeypatch, store, context, clip):
    route = next(r for r in store.load_catalog().routes if r.route_id == '风蚀公路_低-旅馆至公路撤离')
    worker = Mock(spec_set=route_walker.BagelInputWorker)
    worker.instant_idle = True
    worker.forward_step_active.return_value = False
    worker.forward_released_at = 0.0
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    budget = Mock()
    budget.decision.return_value = 'skip'
    layers = load_map_locators()
    walker = route_walker.BagelRouteWalker(context, route_ref=route.ref, map_id='城郊幻境',
                                          skip_other_spawns=True, budget=budget, map_layers=layers)
    walker._after_round_wait = Mock()
    walker._check_hud = Mock(return_value=None)
    assert walker._start_route_at(store.load_catalog().spawn(route.spawn_id)).is_success
    walker._enter_point(0, 2)
    tiles = clip['minimaps']
    assert len(route.points) == 30 and len(tiles) == 22
    stamp = [100.0]

    def replay(point_list, tile_list):
        for point, tile in zip(point_list, tile_list):
            # 跳过了路点之间的截图，每张都重新搜索整张地图的所有分层。
            walker.locator = MultiMapLocator(layers)
            walker.locator.lock_map('城郊幻境')
            if tile is None:
                native = cv2.imread(str(FIXTURES / 'anchor-b-1264.png'))
            else:
                native = np.zeros((720, 1152, 3), np.uint8)
                native[120:248, 917:1044] = tile
            walker.last_screenshot_time = stamp[0]
            stamp[0] += 0.25
            walker.last_screenshot = normalize_bgr(native)
            assert walker.dispatch().status == '下一格是途径点'
            assert walker.navigate().status == '已到点'
            assert walker.locator.current.name == LAYER
            assert np.linalg.norm(np.subtract(walker.position, (point.x, point.y))) < route_walker.ARRIVE_RADIUS

    # 实拍前缀到 (173,382)；第 15~21 点为实机踩出的绕行段；tiles[14:] 对应回到 (216,377) 后的实拍后缀。
    replay(route.points[2:14], tiles[:12])
    walker._enter_point(0, 21)
    replay(route.points[21:], list(tiles[14:22]) + [None])
    assert walker.dispatch().status == '路线走完'
    assert anchor_prompt_visible(context, walker.last_screenshot)
    worker.hold_interact.assert_not_called()
    worker.tap_interact.assert_not_called()
    worker.hold_forward.assert_not_called()


def test_wind_prompt_lasts_only_one_frame(context, clip):
    selection = PromptSelection()
    for frame in (31020, 31022, 31415):
        prompt = PromptFrame(context, _screen(clip, frame), frame / 30)
        if frame == 31022:
            assert prompt.selected == PromptRow(589, 'electronic_safe', '电子保险箱')
        else:
            assert prompt.step_toward('electronic_safe') is None
        assert not selection.observe(prompt)


def test_wind_three_rings_and_panel_transition(context, clip):
    op = BagelUnlockSafe(context)
    op._after_round_wait = Mock()
    for frame, hits in [(31036, 1), (31038, 1), (31074, 1), (31081, 2), (31113, 2), (31126, 3)]:
        op.last_screenshot_time = frame / 30
        op.last_screenshot = _screen(clip, frame)
        if frame == 31036:
            assert op.enter_unlock().status == '已在解锁界面'
        else:
            assert not op.timing_hits().is_success
        assert context.controller.interact.call_count == hits
    op.last_screenshot_time = 31200 / 30
    op.last_screenshot = _screen(clip, 31200)
    assert op.wait_search().status == op.STATUS_UNLOCKED
    assert context.controller.interact.call_count == 3


@pytest.mark.parametrize('frame,rows', [(64160, 1), (31200, 2), (31320, 2)])
def test_wind_result_grid_and_inventory(context, clip, frame, rows):
    op = BagelStoreSafe(context)
    op.last_screenshot = screen = _screen(clip, frame)
    assert op._search_ready() and op._result_rows() == rows
    assert slots.inspect_safe_slots(screen) == slots.SafeSlotIndices((0, 1, 2), (), (3, 4))
    centers = slots.locate_result_centers(screen, rows)
    assert len(centers) == rows * 5
    assert slots.locate_result_centers(screen, 3 - rows) is None
    states = slots.result_slot_states(screen, centers)
    items = {64160: 2, 31200: 1, 31320: 3}[frame]
    assert states[:items] == [slots.SLOT_ITEM] * items
    assert states[items:5] == [slots.SLOT_LOADING if rows == 2 else slots.SLOT_EMPTY] * (5 - items)
    assert states[5:] == [slots.SLOT_EMPTY] * (5 if rows == 2 else 0)
    screen[175:395, 1490:1820] = 0
    assert slots.locate_result_centers(screen, rows) is None


def test_wind_panel_requires_two_new_frames_and_visible_label(context, clip):
    op = BagelStoreSafe(context)
    op.last_screenshot_time = 31320 / 30
    op.last_screenshot = _screen(clip, 31320)
    assert not op._observe_panel()
    assert not op._observe_panel()
    op.last_screenshot_time = 31324 / 30
    op.last_screenshot = _screen(clip, 31324)
    assert op._observe_panel()
    assert op._search_progress.required == set(range(5))
    assert op._search_ready()
    context.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    assert not op._search_ready()
    context.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    # OCR 缓存按截图对象区分，遮挡发生在下一张画面。
    op.last_screenshot = op.last_screenshot.copy()
    op.last_screenshot[790:860, 200:350] = 0
    assert not op._search_ready()
    context.controller.interact.assert_not_called()
