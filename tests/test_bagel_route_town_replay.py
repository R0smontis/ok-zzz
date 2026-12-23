"""野人镇零携带短线的出生点、入口接续与街边保险箱回放。

录像 A 为 43072818430，B 为 43675223072，均为 30 fps。每个 PNG 纵向拼接原生
720 行画面，只保留小地图、到箱后的提示或开箱后的标题和安全箱标记。起点和末段
分开验证，中段依据随附的芝邦邦餐厅入口路线，不假定录像走过整条路线。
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
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.route import route_store, route_walker
from zzz_od.application.bagel.route.route_model import BEACON, BagelRoutePoint
from zzz_od.application.bagel.route.route_store import BagelRouteConfigError, BagelRouteStore
from zzz_od.application.bagel.vision.map_locator import load_map_locators


@pytest.fixture(scope='module')
def town_assets():
    screens = ScreenContext()
    screens.reload()
    return screens, load_map_locators()


def _frames(name, count, width):
    image = cv2.imread(str(FIXTURES / f'town-{name}.png'))
    assert image is not None and image.shape == (720 * count, width, 3)
    return np.vsplit(image, count)


def _walker(monkeypatch, town_assets, tmp_path, direction, *, automatic=False):
    screens, layers = town_assets
    store = BagelRouteStore(None, data_dir=tmp_path)
    catalog = store.load_catalog()
    route = next(r for r in catalog.routes if r.route_id == f'野人镇_{direction}-街边机械保险箱')
    assert not catalog.is_active(route) and route.keycard is None
    assert catalog.selected_run(str(route.ref), '城郊幻境', require_extract=False) == route.ref
    with pytest.raises(ValueError, match='缺少撤离点'):
        catalog.selected_run(str(route.ref), '城郊幻境', require_extract=True)
    if automatic:
        store.set_active_route(route.spawn_id, route.ref)

    ctx = Mock()
    ctx.screen_loader = screens
    ctx.controller.background_mode = False
    ctx.controller.game_win.get_hwnd.return_value = None
    ctx.controller.game_config.turn_dx = 1.0
    worker = Mock(spec_set=route_walker.BagelInputWorker)
    worker.instant_idle = True
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    monkeypatch.setattr(route_walker, 'BagelRouteStore', Mock(return_value=store))
    walker = route_walker.BagelRouteWalker(
        ctx, route_ref=None if automatic else route.ref, skip_other_spawns=not automatic,
        map_id='城郊幻境', map_layers=layers,
    )
    walker._after_round_wait = Mock()
    return walker


@pytest.mark.parametrize('automatic', [False, True], ids=['override', 'by-spawn'])
@pytest.mark.parametrize('direction,clip,width,start,count', [
    ('东', 'east-a', 1280, 43.0, 3),
    ('西', 'west-b', 1152, 1498.6, 6),
])
def test_town_spawn_and_entry_prefix(
    monkeypatch, town_assets, tmp_path, direction, clip, width, start, count, automatic,
):
    walker = _walker(monkeypatch, town_assets, tmp_path, direction, automatic=automatic)
    # B 的 16:10 小地图需要项目的后台裁剪补偿，出生点识别无任何输入。
    walker.ctx.controller.background_mode = width == 1152
    walker.ctx.controller.frame_geometry = FrameGeometry(width, 720).snapshot()
    for index, frame in enumerate(_frames(clip, 2, width)):
        walker.last_screenshot_time = start + index * 0.2
        walker.last_screenshot = normalize_bgr(frame)
        assert walker.anchor().is_success == (index == 1)
    walker.input_worker.hold_forward.assert_not_called()
    assert walker.spawn.name == f'野人镇_{direction}'
    route, = walker.routes
    assert route.route_id == f'野人镇_{direction}-街边机械保险箱'
    entry = next(r for r in walker.store.load_catalog().routes
                 if r.route_id == f'{walker.spawn.name}-芝邦邦餐厅-入口段-默认')
    assert route.spawn_id == entry.spawn_id == walker.spawn.spawn_id
    assert route.points[:-2] == entry.points[:count]
    assert all(point.kind == BEACON and point.layer == walker.spawn.layer for point in route.points[:-1])
    # 录像 A 的转入点严格落在原线段上，提前离开入口路线，不走到房卡门。
    turn, safe = route.points[-2:]
    before, after = entry.points[count - 1:count + 1]
    assert before.x == turn.x == after.x and before.y > turn.y > after.y
    assert turn == BagelRoutePoint(937, 189, '城郊幻境/Custom4', BEACON)
    assert safe == BagelRoutePoint(918, 195, turn.layer, 'mechanical_safe')


def test_town_east_recovery_preserves_the_stairs_route(tmp_path):
    catalog = BagelRouteStore(None, data_dir=tmp_path).load_catalog()
    routes = {r.route_id: r for r in catalog.routes}
    recovery = routes['野人镇_东-小拾遗后楼梯撤离']
    original = routes['野人镇_东-楼梯撤离']
    assert recovery.spawn_id == original.spawn_id
    assert catalog.active_ref(recovery.spawn_id) is None
    assert catalog.selected_run(str(recovery.ref), '城郊幻境', require_extract=True) == recovery.ref
    assert recovery.points[1] == BagelRoutePoint(909, 297, '城郊幻境/Custom4', 'lost_item')
    assert recovery.points[:1] + recovery.points[2:] == original.points


def test_town_run_choices_can_be_restored_without_allowing_an_empty_run(monkeypatch, tmp_path):
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    monkeypatch.setattr(bagel_app.usage, 'log_start', Mock())
    store = BagelRouteStore(None)
    before = store.load_catalog()
    initial = {s.spawn_id: before.active_ref(s.spawn_id) for s in before.spawns if s.map_id == '城郊幻境' and not s.rally_only}
    assert initial and not any(initial.values())

    def options(mode, map_id='城郊幻境'):
        config = {'map': map_id, 'mode': mode}
        return option_schema('bagel', 'route_override', config=config)['option_labels']

    cfg = Mock(is_record=False, is_keycard=False, is_combat=False, is_red_collection=False,
               uses_loadout=False, map='城郊幻境')
    selected = initial.copy()
    for side in ('东', '西'):
        name = f'野人镇_{side}-街边机械保险箱'
        value = next(key for key, label in options('run').items() if label == name)
        assert value not in options('run', '雅努斯幻境')
        assert value not in options('extract') and value not in options('combat')
        cfg.route_override = value
        app = bagel_app.BagelApp(Mock(), cfg, None)
        assert app.check_ready().is_success
        route = before.route(app._selected_route)
        assert route.name == name and not before.is_active(route)
        selected[route.spawn_id] = route.ref
    assert store.load_catalog().active == before.active

    cfg.route_override = ''
    store.save_map_routes('城郊幻境', selected, previous=initial, require_extract=False)
    assert bagel_app.BagelApp(Mock(), cfg, None).check_ready().is_success
    assert store.load_catalog().active == {**before.active, **selected}
    with pytest.raises(BagelRouteConfigError, match='至少开启'):
        store.save_map_routes('城郊幻境', initial, previous=selected, require_extract=True)
    store.save_map_routes('城郊幻境', initial, previous=selected, require_extract=False)
    restored = store.load_catalog()
    assert (restored.active, restored.keycard) == (before.active, before.keycard)
    result = bagel_app.BagelApp(Mock(), cfg, None).check_ready()
    assert result.is_fail and '没有开启的跑刀路线' in result.status

    janus = {s.spawn_id: before.active_ref(s.spawn_id) for s in before.spawns if s.map_id == '雅努斯幻境' and not s.rally_only}
    with pytest.raises(BagelRouteConfigError, match='至少开启'):
        store.save_map_routes('雅努斯幻境', dict.fromkeys(janus), previous=janus, require_extract=False)


def test_town_safe_approach_and_open(monkeypatch, town_assets, tmp_path, real_ocr):
    walker = _walker(monkeypatch, town_assets, tmp_path, '东')
    walker.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    walker.ctx.controller.frame_geometry = FrameGeometry(1280, 720).snapshot()
    walker._check_hud = Mock(return_value=None)
    assert walker._start_route_at(walker.store.load_catalog().spawn(walker.trial_route.spawn_id)).is_success
    walker._enter_point(0, len(walker.trial_route.points) - 2)
    turn, safe = walker.trial_route.points[-2:]
    stamps = (186.3, 186.4, 186.5, 186.6, 186.7, 186.8, 186.9, 187.0, 187.2, 187.4, 189.2)
    frames = _frames('safe-a', len(stamps), 1280)

    def show(stamp):
        walker.last_screenshot_time = stamp
        walker.last_screenshot = normalize_bgr(frames[stamps.index(stamp)])

    show(186.3)
    assert walker.navigate().status == '已到点'
    assert walker.position == (turn.x, turn.y)
    assert walker.dispatch().status == '下一格是箱类'
    # 同层实拍点沿转入点到保险箱的直线移动，最大横向偏差小于到点半径。
    last_x = turn.x
    for stamp in stamps[1:-1]:
        show(stamp)
        x, y = walker.locate()
        assert walker.locator.current.name == safe.layer
        assert safe.x <= x <= last_x and last_x - x <= 5
        last_x = x
        expected_y = turn.y + (x - turn.x) * (safe.y - turn.y) / (safe.x - turn.x)
        assert abs(y - expected_y) < route_walker.ARRIVE_RADIUS
        if stamp < 187.0:
            continue
        selected = walker._prompts().selected
        assert (selected.kind, selected.text) == (safe.kind, '机械保险箱')
        if stamp == 187.0:
            assert walker.small_step().status == '提示已出现'
        elif stamp == 187.2:
            assert walker.interact().status == '等待选中行稳定'
            walker.input_worker.hold_interact.assert_not_called()
        else:
            assert (x, y) == (safe.x, safe.y)
            assert walker.interact().status == '长按F中'
    show(189.2)
    assert walker._has('搜查容器标题')
    assert walker.interact().status == '机械保险箱已打开'
    walker.input_worker.hold_interact.assert_called_once_with()
    walker.input_worker.release_interact.assert_called_once_with()
    walker.input_worker.tap_interact.assert_not_called()
    assert not walker.card_swiped
