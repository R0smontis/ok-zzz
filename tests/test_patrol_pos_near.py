"""锄大地 position matching keeps to the allowed move (live 2026-10-17: a repeated structure 140 px
away kept winning the global match, was discarded as a jump, and the route lost its position)."""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService


def scene():
    rng = np.random.default_rng(7)
    patch = (rng.random((120, 120)) > .7).astype(np.uint8) * 255
    road = np.zeros((900, 900), np.uint8)
    true_center, twin_center = Point(400, 500), Point(400, 360)  # 140 px apart, like the live log
    noisy = patch.copy()
    noisy[::9, ::7] = 255 - noisy[::9, ::7]  # The real spot matches a little worse than its twin.
    road[440:560, 340:460] = noisy
    road[300:420, 340:460] = patch
    large_map = SimpleNamespace(road_mask=road, icon_list=[])
    mini_map = SimpleNamespace(road_mask=patch, rgb=np.zeros((120, 120, 3), np.uint8))
    service = object.__new__(WorldPatrolService)
    return service, large_map, mini_map, true_center, twin_center


def test_global_best_can_be_the_far_twin():
    service, large_map, mini_map, _, twin = scene()
    pos = service.cal_pos(large_map, mini_map, Rect(150, 150, 750, 750))
    assert abs(pos.x - twin.x) <= 2 and abs(pos.y - twin.y) <= 2


def test_match_within_the_allowed_move_wins_over_a_far_twin():
    service, large_map, mini_map, true_center, _ = scene()
    last = Point(405, 520)  # Previous position; the twin is ~160 px away, beyond a 60 px move.
    pos = service.cal_pos(large_map, mini_map, Rect(150, 150, 750, 750), near=(last, 60))
    assert abs(pos.x - true_center.x) <= 2 and abs(pos.y - true_center.y) <= 2


def test_weak_near_match_does_not_hide_a_clearly_better_far_one():
    # The previous position may itself be wrong: junk near it must not be locked onto.
    service, large_map, mini_map, _, twin = scene()
    last = Point(700, 700)
    pos = service.cal_pos(large_map, mini_map, Rect(150, 150, 850, 850), near=(last, 30))
    assert abs(pos.x - twin.x) <= 2 and abs(pos.y - twin.y) <= 2


@pytest.mark.parametrize('frame,radius', [('032631-685', 50), ('032647-792', 93)])
def test_tinted_research_road_recovers_only_a_strong_reachable_fix(frame, radius):
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    root = Path(__file__).resolve().parents[1]
    folder = root / 'assets/game_data/world_patrol/lemnian_hollow/former_research_center'
    road = cv2.imread(str(folder / 'road_mask.png'), cv2.IMREAD_GRAYSCALE)
    path = root / 'tests/fixtures/world_patrol' / f'research-{frame}.png'
    mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
    prev = Point(547, 339)
    d = 210 + radius
    rect = Rect(prev.x - d, prev.y - d, prev.x + d, prev.y + d)
    service = object.__new__(WorldPatrolService)
    pos = service.cal_pos_by_road(SimpleNamespace(road_mask=road), mini, rect, (prev, radius))
    assert pos is not None and abs(pos.x - 542) <= 2 and abs(pos.y - 331) <= 2


@pytest.mark.parametrize('frame', ['120735', '120750'])
def test_shadowed_street_reuses_stripes_only_inside_the_visible_circle(frame):
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    root = Path(__file__).resolve().parents[1]
    folder = root / 'assets/game_data/world_patrol/lemnian_hollow/former_employee_community'
    road = cv2.imread(str(folder / 'road_mask.png'), cv2.IMREAD_GRAYSCALE)
    path = root / 'tests/fixtures/world_patrol' / f'road-shadow-{frame}.png'
    mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
    prev = Point(1591, 1004)
    service = object.__new__(WorldPatrolService)
    rect = Rect(1358, 771, 1824, 1237)
    pos = service.cal_pos_by_road(SimpleNamespace(road_mask=road), mini, rect, (prev, 22.4))
    assert abs(pos.x - 1591) < 5 and abs(pos.y - 1014) < 5
    # 复核也须符合本帧可达距离，不能把远处真实位置硬拉到上一帧附近。
    pos = service.cal_pos_by_road(SimpleNamespace(road_mask=road), mini, rect, (Point(1500, 1004), 8))
    assert pos is None or abs(pos.x - 1500) > 8 or abs(pos.y - 1004) > 8


def test_near_window_at_the_map_edge_is_clipped():
    service, large_map, mini_map, true_center, _ = scene()
    pos = service.cal_pos(large_map, mini_map, Rect(-100, -100, 1000, 1000), near=(Point(400, 505), 40))
    assert abs(pos.x - true_center.x) <= 2 and abs(pos.y - true_center.y) <= 2


@pytest.mark.parametrize('frame,expected', [('turn', (1404, 1092)), ('pipe', (1398, 1104))])
def test_checked_icon_does_not_jump_when_another_marker_enters_view(frame, expected):
    from onedragon.base.screen.template_loader import TemplateLoader
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    ctx = SimpleNamespace(template_loader=TemplateLoader())
    svc = WorldPatrolService(ctx)
    svc.load_area()
    route = next(r for r in svc.get_world_patrol_routes() if r.full_id == 'former_employee_community_3')
    svc.area_list = [route.tp_area]
    svc.load_area_map()
    large = svc.get_route_large_map(route)
    path = Path(__file__).parent / 'fixtures/world_patrol' / f'checked-icon-{frame}.png'
    mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
    pos = svc.cal_pos_by_icon(large, mini, Rect(1125, 835, 1675, 1385), (Point(1400, 1110), 65))
    assert pos and abs(pos.x - expected[0]) <= 1 and abs(pos.y - expected[1]) <= 1


@pytest.mark.parametrize('tick_only', [True, False])
def test_original_checked_icon_requires_both_the_mark_and_the_subject(tick_only):
    from onedragon.base.screen.template_loader import TemplateLoader
    svc = WorldPatrolService(SimpleNamespace(template_loader=TemplateLoader()))
    raw = svc.ctx.template_loader.get_template('map', 'map_icon_07').raw.copy()
    if tick_only:
        raw[raw[:, :, 0] > raw[:, :, 1]] = 40
    rgb = np.full((210, 210, 3), 40, np.uint8)
    rgb[35:35+raw.shape[0], 25:25+raw.shape[1]] = raw
    icon = SimpleNamespace(template_id='map_icon_07', lm_pos=Point(340, 348))
    large = SimpleNamespace(road_mask=np.zeros((900, 900), np.uint8), icon_list=[icon])
    mini = SimpleNamespace(rgb=rgb, road_mask=np.zeros((210, 210), np.uint8))
    pos = svc.cal_pos_by_icon(large, mini, Rect(0, 0, 900, 900))
    if tick_only:
        assert pos is None
    else:
        assert pos and (pos.x, pos.y) == (405, 405)


@pytest.mark.parametrize('frame', ['dark', 'occluded'])
def test_platform_keeps_position_when_camera_turn_darkens_the_minimap(frame):
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    root = Path(__file__).resolve().parents[1]
    folder = root / 'assets/game_data/world_patrol/lemnian_hollow/former_employee_community'
    road = cv2.imread(str(folder / 'road_mask.png'), cv2.IMREAD_GRAYSCALE)
    path = root / 'tests/fixtures/world_patrol' / f'platform-{frame}.png'
    mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
    svc = object.__new__(WorldPatrolService)
    pos = svc.cal_pos_by_road(SimpleNamespace(road_mask=road), mini, Rect(850, 970, 1358, 1460),
                              (Point(1104, 1215), 43))
    assert pos and abs(pos.x - 1106) <= 6 and abs(pos.y - 1217) <= 6


def test_agent_location_probe_uses_a_local_map_without_touching_running_patrol(monkeypatch):
    from src.live.route_progress import inspect_position
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    path = Path(__file__).parent / 'fixtures/world_patrol/road-shadow-120735.png'
    mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
    monkeypatch.setattr(WorldPatrolService, 'cut_mini_map', lambda self, screen: mini)
    ctx = SimpleNamespace(template_loader=SimpleNamespace(get_template=lambda *args: None))
    args = ['former_employee_community_3', 1591, 1004, 23]
    result = inspect_position(ctx, None, args)
    assert result['route'] == args[0] and 240 < result['heading'] < 300
    assert abs(result['position'][0] - 1591) < 5 and abs(result['position'][1] - 1014) < 5
    assert inspect_position(ctx, None, [args[0], 1500, 1004, 8])['position'] is None
    with pytest.raises(ValueError):
        inspect_position(ctx, None, ['not_known_1', *args[1:]])


def icon_scene(decoy: Point):
    """Two icons of the same template give two tied candidates; only the road overlap separates them."""
    icon = np.random.default_rng(11).integers(0, 256, (16, 16, 3), dtype=np.uint8)
    rgb = np.zeros((120, 120, 3), np.uint8)
    rgb[40:56, 30:46] = icon  # Icon centre at (38, 48) on the mini map.
    mini_road = np.zeros((120, 120), np.uint8)
    mini_road[5:35, 5:35] = 255  # 900 px near the top-left corner.
    mini_road[90:115, 90:115] = 255  # 625 px near the bottom-right corner.
    road = np.zeros((900, 900), np.uint8)
    true_pos = Point(200, 300)
    road[305:335, 205:235] = 255  # The true spot shares the larger part.
    if decoy.x >= 0 and decoy.y >= 0:
        road[decoy.y + 90:decoy.y + 115, decoy.x + 90:decoy.x + 115] = 255  # The decoy shares the smaller one.
    icons = [SimpleNamespace(template_id='icon', lm_pos=pos + Point(38, 48)) for pos in (true_pos, decoy)]
    template = SimpleNamespace(template_id='icon', raw=icon, mask=None)
    service = object.__new__(WorldPatrolService)
    service.ctx = SimpleNamespace(template_loader=SimpleNamespace(get_template=lambda sub_dir, name: template))
    large_map = SimpleNamespace(road_mask=road, icon_list=icons)
    mini_map = SimpleNamespace(road_mask=mini_road, rgb=rgb)
    return service, large_map, mini_map, Point(true_pos.x + 60, true_pos.y + 60)


def test_tied_icon_candidates_are_ranked_by_matching_road_pixels():
    # The decoy overlaps fewer road pixels, but they sit further down-right inside the mask.
    service, large_map, mini_map, expected = icon_scene(Point(500, 600))
    pos = service.cal_pos_by_icon(large_map, mini_map, Rect(0, 0, 900, 900))
    assert abs(pos.x - expected.x) <= 1 and abs(pos.y - expected.y) <= 1


def test_tied_icon_candidate_outside_the_map_does_not_abort_the_route():
    service, large_map, mini_map, expected = icon_scene(Point(-18, -18))
    pos = service.cal_pos_by_icon(large_map, mini_map, Rect(-100, -100, 900, 900))
    assert abs(pos.x - expected.x) <= 1 and abs(pos.y - expected.y) <= 1


def test_corner_of_square_cannot_hide_a_reachable_road(monkeypatch):
    # 实测 50 像素的容许距离内，矩形角落 (40, 40) 的匹配会被调用处丢弃。
    scores = np.zeros((160, 160), np.float32)
    scores[120, 120], scores[100, 100] = .98, .94
    monkeypatch.setattr('cv2.matchTemplate', lambda *args: scores)
    result = WorldPatrolService._road_pos_near(
        np.zeros((180, 180)), None, np.zeros((20, 20)), (Point(90, 90), 50))
    assert (result.x, result.y) == (110, 110)


def test_blue_background_keeps_central_road_after_battle():
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    root = Path(__file__).resolve().parents[1]
    area = 'production_area_building_east_side'
    road = cv2.imread(str(root/'assets/game_data/world_patrol/lemnian_hollow'/area/'road_mask.png'), 0)
    for tag, ref in [('blue', Point(673, 1738)), ('after', Point(680, 1697))]:
        path = root/'tests'/'fixtures'/'world_patrol'/f'road-{tag}.png'
        mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1])
        result = WorldPatrolService._road_pos_near(
            road[1300:2240, 210:1120], Rect(210, 1300, 1120, 2240), mini.road_mask, (Point(634, 1761), 250))
        assert abs(result.x - ref.x) < 18 and abs(result.y - ref.y) < 25
