"""后台拐角等待实测朝向；旋转停留不是平移卡住，不发送真实输入。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R

from onedragon.base.geometry.point import Point
from zzz_od.application.world_patrol.operation.world_patrol_run_route import WorldPatrolRunRoute
from test_lost_void_background_menus import operation


@pytest.mark.parametrize('index,expected', [
    (0, 90), (1, 126), (2, 103), (3, 21), (4, 332), (5, 301), (6, 355),
])
def test_view_sector_across_chest_and_tracking_markers(index, expected):
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    path = Path(__file__).parent / 'fixtures' / 'world_patrol' / f'sector-{index}.png'
    rgb = np.zeros((210, 210, 3), np.uint8)
    rgb[65:145, 65:145] = cv2.imread(str(path))[:, :, ::-1]
    angle = MiniMapWrapper(rgb).view_angle
    assert abs((angle - expected + 180) % 360 - 180) < 6


@pytest.mark.parametrize('start,width', [(0, 0), (10, 15), (0, 360), (31, 210)])
def test_incomplete_or_non_unique_sector_uses_original_estimator(start, width):
    from zzz_od.application.world_patrol.mini_map_wrapper import _dominant_view_sector
    image = np.zeros((210, 210, 3), np.uint8)
    cv2.ellipse(image, (105, 105), (44, 44), 0, start, start+width, (140, 111, 38), -1)
    assert _dominant_view_sector(image) is None
    assert _dominant_view_sector(image[:100]) is None


def route(background=True):
    op = operation(WorldPatrolRunRoute)
    op.ctx.controller.background_mode = background
    op.current_pos = Point(734, 232)
    op.last_angle = op.last_angle_diff_command = None
    op.turn_compensator = Mock(scale=1.)
    op.turn_compensator.turn.side_effect = lambda angle, **_: max(-45, min(45, angle))
    op.last_screenshot_time = 10.
    op.stuck_pos, op.stuck_pos_start_time = op.current_pos, 1.
    op.is_restarted = True
    return op


def test_recorded_research_corner_rotates_before_resuming_forward():
    op = route()
    target = Point(688, 248)
    op._turn_and_move(target, SimpleNamespace(view_angle=139.5))
    op.ctx.controller.stop_moving_forward.assert_called_once()
    op.ctx.controller.start_moving_forward.assert_not_called()
    assert op._turning_in_place
    op.last_screenshot_time = 13.
    assert not op._process_stuck_with_pos(op.current_pos)
    op._turn_and_move(target, SimpleNamespace(view_angle=190.))
    assert not op._turning_in_place
    op.ctx.controller.start_moving_forward.assert_called_once()


def test_turning_without_heading_progress_has_a_time_limit():
    op = route()
    op._turn_and_move(Point(688, 248), SimpleNamespace(view_angle=139.5))
    op.last_screenshot_time = 19.
    assert op._process_stuck_with_pos(op.current_pos)
    op.ctx.controller.start_moving_forward.assert_not_called()


def test_guard_waits_do_not_consume_turn_and_translation_budgets():
    op = route()
    op.pause_total_time = 1.
    op._turn_and_move(Point(688, 248), SimpleNamespace(view_angle=139.5))
    op.last_screenshot_time += 10.
    op.pause_total_time += 9.5
    assert not op._process_stuck_with_pos(op.current_pos)
    op._turning_in_place = False
    assert not op._process_stuck_with_pos(op.current_pos)
    op.last_screenshot_time += 5.
    op.pause_total_time += 4.1
    assert not op._process_stuck_with_pos(op.current_pos)
    op.last_screenshot_time += 1.2
    assert op._process_stuck_with_pos(op.current_pos)


def test_guard_waits_do_not_trigger_unstuck_or_expand_position_search():
    op = route()
    op.after_battle_slack = 0.
    op.pause_total_time = 2.
    op._do_unstuck_move = Mock()
    result, _ = located(op, None)
    assert result is not None
    op.last_screenshot_time += 16.
    op.pause_total_time += 15.5
    result = op._update_current_pos(SimpleNamespace(rgb=np.zeros((210, 210, 3))))
    assert result.result == R.WAIT and '0.50' in result.status
    assert op.ctx.world_patrol_service.cal_pos.call_args.kwargs['near'][1] == 75.
    op._do_unstuck_move.assert_not_called()
    op.last_screenshot_time += 13.1
    result = op._update_current_pos(SimpleNamespace(rgb=np.zeros((210, 210, 3))))
    assert result.is_fail and '坐标计算失败' in result.status


def test_consecutive_fixes_exclude_gamepad_waits_from_displacement():
    op = route()
    op.after_battle_slack = 0.
    op.pause_total_time = 4.
    assert located(op, op.current_pos)[0] is None
    op.last_screenshot_time += 4.3
    op.pause_total_time += 4.
    result, call = located(op, Point(734, 197))
    assert result is not None
    assert call.kwargs['near'][1] == pytest.approx(16)
    assert op.current_pos.y == 232


def test_foreground_mouse_turning_keeps_existing_movement_behavior():
    op = route(background=False)
    op._turn_and_move(Point(688, 248), SimpleNamespace(view_angle=139.5))
    op.ctx.controller.start_moving_forward.assert_called_once()
    assert not op._turning_in_place


def test_already_reached_waypoint_does_not_turn_toward_a_point_behind():
    op = route()
    op.current_pos = Point(688, 248)
    op.current_idx = 0
    op.pos_stuck_attempts = 0
    op.backtrack_active = False
    op._update_current_pos = Mock(return_value=None)
    op._turn_and_move = Mock()
    result = op.handle_move(SimpleNamespace(data=['688', '248']), SimpleNamespace(view_angle=190.), False)
    assert result.result == R.WAIT and op.current_idx == 1
    op._turn_and_move.assert_not_called()


def test_pause_and_battle_clear_the_turning_deadline():
    op = route()
    op.in_battle = False
    op._turning_in_place = True
    op.handle_pause()
    assert not op._turning_in_place
    op._turning_in_place = True
    op.ctx.auto_battle_context = Mock(auto_op=object())
    op.init_auto_battle()
    assert op.in_battle and not op._turning_in_place


def after_fight(seconds):
    from unittest.mock import patch
    op = route()
    op.in_battle, op.battle_start_time, op.after_battle_slack = False, 0., 0.
    op.ctx.auto_battle_context = Mock(auto_op=object())
    op.init_auto_battle()
    op.last_screenshot_time += seconds
    op.ctx.auto_battle_context.auto_op = None  # No agent switch after this simulated fight.
    with patch('zzz_od.application.world_patrol.operation.world_patrol_run_route.time.sleep'):
        assert op.after_auto_battle().is_success
    return op


def located(op, found):
    op.current_large_map = object()
    op.no_pos_start_time = 0
    op.ctx.world_patrol_service = Mock()
    op.ctx.world_patrol_service.cal_pos.return_value = found
    op._process_stuck_with_pos = Mock(return_value=False)
    mini_map = SimpleNamespace(rgb=SimpleNamespace(shape=(200, 200, 3)))
    return op._update_current_pos(mini_map), op.ctx.world_patrol_service.cal_pos.call_args


def test_position_after_a_fight_may_have_moved_further():
    # Live 2026-10-17: after a 42 s fight the real position was ~70 px away and kept being
    # discarded as a jump (allowed 50), until the route gave up on its position.
    op = after_fight(42)
    moved = Point(op.current_pos.x - 50, op.current_pos.y - 49)
    result, call = located(op, moved)
    assert result is None and op.current_pos == moved
    assert call.kwargs['near'][1] > 200
    # The allowance is spent on that first fix; normal walking keeps the strict limit.
    result, call = located(op, Point(op.current_pos.x - 50, op.current_pos.y - 49))
    assert result is not None and call.kwargs['near'][1] == 50


def test_walking_without_a_fight_keeps_the_strict_jump_limit():
    op = route()
    op.after_battle_slack = 0.
    result, _ = located(op, Point(op.current_pos.x - 50, op.current_pos.y - 49))
    assert result is not None and (op.current_pos.x, op.current_pos.y) == (734, 232)


def test_research_crystal_repeated_road_does_not_skip_a_waypoint():
    from onedragon.base.screen.template_loader import TemplateLoader
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
    op = route()
    service = WorldPatrolService(SimpleNamespace(template_loader=TemplateLoader()))
    service.load_data()
    op.ctx.world_patrol_service = service
    op.current_large_map = next(m for m in service.large_map_list if m.area_full_id.endswith('former_research_center'))
    op.current_pos = Point(539, 339)
    op.no_pos_start_time = op.after_battle_slack = 0.
    op._position_time = op.last_screenshot_time
    op._process_stuck_with_pos = Mock(return_value=False)
    # 03:26:27 前后，角色在结晶旁。旧窗口会沿竖直通道瞬移到 (541, 304)。
    for name, elapsed in [('032626-657', .372), ('032627-662', .33), ('032628-668', .344)]:
        path = Path(__file__).parent / 'fixtures' / 'world_patrol' / f'research-{name}.png'
        mini = MiniMapWrapper(cv2.imread(str(path))[:, :, ::-1].copy())
        op.last_screenshot_time += elapsed
        assert op._update_current_pos(mini) is None
        assert abs(op.current_pos.x - 540) <= 3 and abs(op.current_pos.y - 337) <= 3


def test_position_prediction_uses_last_accepted_fix_and_keeps_fight_allowance():
    op = route()
    op.after_battle_slack = 0.
    result, _ = located(op, op.current_pos)
    assert result is None
    op.last_screenshot_time += .32
    jump = Point(734, 197)
    result, first = located(op, jump)
    assert result is not None and first.kwargs['near'][1] < 30
    assert op.current_pos.y == 232
    op.last_screenshot_time += .7
    result, second = located(op, jump)
    assert result is None and second.kwargs['near'][1] == 50
    op.last_screenshot_time += .3
    op.after_battle_slack = 150
    result, after = located(op, Point(734, 130))
    assert result is None and after.kwargs['near'][1] == 200


@pytest.mark.parametrize('heading,command', [(355, -5), (5, 5)])
def test_direction_slack_crosses_zero_on_both_sides(heading, command):
    op = route()
    op.last_angle, op.last_angle_diff_command = heading, command
    assert op._is_next_pos_in_angle_range(Point(810, 232))
    assert not op._is_next_pos_in_angle_range(Point(640, 232))


def test_reacquire_after_stopping_requires_three_distinct_consistent_positions():
    op = route()
    op.no_pos_start_time = 8
    op.last_angle = op.last_angle_diff_command = 0
    found = Point(650, 232)
    assert not op._is_next_pos_valid(found, 150)
    op._stopped_for_fix = True
    assert not op._is_next_pos_valid(found, 150)
    assert not op._is_next_pos_valid(found, 150)
    op.last_screenshot_time += .35
    assert not op._is_next_pos_valid(Point(652, 233), 150)
    op.last_screenshot_time += .35
    assert op._is_next_pos_valid(found, 150)
    assert op.last_angle is None and op.last_angle_diff_command is None


def test_reacquire_rejects_outliers_motion_and_unstable_positions():
    op = route()
    op.no_pos_start_time, op._stopped_for_fix = 8, True
    op.last_angle = op.last_angle_diff_command = 0
    for x in (610, 610, 610, 650, 671, 652):
        assert not op._is_next_pos_valid(Point(x, 232), 180)
        op.last_screenshot_time += .35
    op._stopped_for_fix = False
    assert not op._is_next_pos_valid(Point(652, 232), 180)


@pytest.mark.parametrize('anchor,when,corrected', [
    (Point(377, 742), 7, True), (Point(377, 742), 1, False), (Point(224, 831), 7, False),
])
def test_community_after_battle_recovers_from_adjacent_street_only_near_recent_fix(anchor, when, corrected):
    op = route()
    op._battle_anchor = (anchor, when)
    op.current_pos = Point(225, 851)
    op.no_pos_start_time, op._stopped_for_fix = 8, True
    op.last_angle, op.last_angle_diff_command = 131, 0
    for i, pos in enumerate((Point(318, 781), Point(318, 780), Point(318, 781))):
        assert op._is_next_pos_valid(pos, 170) is (i == 2 and corrected)
        op.last_screenshot_time += .3


def test_lost_position_time_does_not_trigger_in_place_turn_timeout():
    op = route()
    op.after_battle_slack = 0.
    op._turning_in_place, op._turning_started = True, 6
    result, _ = located(op, None)
    assert result is not None
    op.last_screenshot_time = 12
    op._update_current_pos(SimpleNamespace(rgb=np.zeros((210, 210, 3))))
    assert not op._turning_in_place and op._stopped_for_fix


def test_interrupted_movement_keeps_previous_stall_and_excludes_battle_and_recovery():
    op = route()
    op.current_idx = 4
    op.ctx.auto_battle_context = Mock(auto_op=object())
    goal = Point(760, 232)
    assert not op._waypoint_stalled(goal)
    for _ in range(2):
        op.last_screenshot_time += 12
        op.init_auto_battle()
        op.last_screenshot_time += 92
        assert not op._waypoint_stalled(goal)
    op.last_screenshot_time += 7
    assert op._waypoint_stalled(goal)
    op.current_pos = Point(745, 232)
    assert not op._waypoint_stalled(goal)


def test_waypoint_no_progress_survives_turn_and_backtrack_excludes_pause():
    op = route()
    op.current_idx, op.pause_total_time = 5, 0.
    goal = Point(688, 248)
    op.current_pos = Point(698, 249)
    assert not op._waypoint_stalled(goal)
    op.current_pos = Point(700, 250)
    op._turning_in_place = op.backtrack_active = True
    op.last_screenshot_time, op.pause_total_time = 60., 25.
    assert not op._waypoint_stalled(goal)
    op.last_screenshot_time += 6.
    assert op._waypoint_stalled(goal)
    op.current_idx += 1
    assert not op._waypoint_stalled(goal)
    op.last_screenshot_time += 31.
    op.current_pos = Point(688, 250)
    op.backtrack_active = False
    assert not op._waypoint_stalled(goal)


@pytest.mark.parametrize('state,walking', [('walking', True), ('combat', False)])
def test_real_marker_inside_crop_moves_out_of_center_in_battle(state, walking):
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    path = Path(__file__).parent / 'fixtures' / 'world_patrol' / f'marker-{state}.png'
    image = np.zeros((210, 210, 3), np.uint8)
    image[82:128, 80:] = cv2.imread(str(path))[:, :, ::-1]
    mini_map = MiniMapWrapper(image)
    assert cv2.countNonZero(mini_map.player_mask) >= 240
    assert mini_map.play_mask_found is walking


def real_barrier_frame():
    path = Path(__file__).parent / 'fixtures' / 'world_patrol' / 'vines.png'
    screen = np.zeros((1080, 1920, 3), np.uint8)
    screen[170:650:2, 490:1430:2] = cv2.imread(str(path))[:, :, ::-1]
    return screen


def test_real_barrier_must_persist_then_detour_returns_to_original_point():
    from zzz_od.application.world_patrol.operation.avoidance import has_thorns
    op = route()
    op.last_screenshot = real_barrier_frame()
    assert has_thorns(op.last_screenshot)
    area = Path(__file__).resolve().parents[1]/'assets/game_data/world_patrol/lemnian_hollow/former_research_center'
    road = cv2.imread(str(area/'road_mask.png'), 0)
    op.current_large_map = SimpleNamespace(road_mask=road)
    op.backtrack_active, op.current_idx, op.pos_stuck_attempts = False, 5, 0
    op.current_pos = Point(698, 253)
    op._update_current_pos = Mock(return_value=None)
    op._turn_and_move = Mock()
    operation = SimpleNamespace(data=['688', '248'])
    def step():
        op.last_screenshot_time += .35
        return op.handle_move(operation, SimpleNamespace(view_angle=176.), True)
    step()
    assert not getattr(op, '_detour', [])
    step()
    assert len(op._detour) >= 4 and max(p.y for p in op._detour) >= 328
    assert min(p.x for p in op._detour) < 600
    for p in list(op._detour):
        assert road[p.y, p.x] >= 128
        op.current_pos = p
        result = step()
        assert '绕行到达' in result.status and op.current_idx == 5
    assert not op._detour
    op.current_pos = Point(688, 248)
    assert '已到达目标点' in step().status and op.current_idx == 6


def test_alternate_corridor_rejects_dead_ends_and_invalid_locations():
    from zzz_od.application.world_patrol.operation.avoidance import alternate_corridor, has_thorns
    road = np.zeros((400, 500), np.uint8)
    road[110:143, 50:400] = 255
    assert not alternate_corridor(road, Point(156, 124), Point(172, 124))
    assert not alternate_corridor(road, Point(-1, 124), Point(13, 124))
    assert not alternate_corridor(road, Point(156, 124), Point(155, 124))
    assert not alternate_corridor(road, Point(156, 124), Point(390, 124))
    assert not has_thorns(None)
    assert not has_thorns(np.zeros((1080, 1920, 3), np.uint8))


@pytest.mark.parametrize('side', ['center', 'left', 'right'])
def test_detour_blocked_at_stairs_is_reported_without_retrying_the_same_loop(side):
    from zzz_od.application.world_patrol.operation.avoidance import has_thorns
    op = route()
    op.current_large_map = object()
    op.current_pos = op.stuck_pos = Point(577, 327)
    op.no_pos_start_time = op.after_battle_slack = 0
    op._detour = [Point(587, 299), Point(641, 248)]
    op._is_next_pos_valid = lambda *_: True
    op.ctx.world_patrol_service = SimpleNamespace(cal_pos=lambda *a, **k: Point(578, 327))
    op.last_screenshot = real_barrier_frame()
    if side != 'center':
        op.last_screenshot = np.roll(op.last_screenshot, -366, axis=1)
        if side == 'right':
            op.last_screenshot = np.roll(np.fliplr(op.last_screenshot), -1, axis=1)
        assert not has_thorns(op.last_screenshot)
        assert has_thorns(op.last_screenshot, wide=True)
    op.is_restarted = False
    result = op._update_current_pos(SimpleNamespace(rgb=np.zeros((210, 210, 3), np.uint8)))
    assert result.is_fail and '红色路障' in result.status
    assert '重启当前路线' not in result.status and '(587, 299)' in result.status
    op.ctx.controller.stop_moving_forward.assert_called_once()


@pytest.mark.parametrize('screen', [None, np.zeros((1080, 1920), np.uint8), np.zeros((1080, 1920, 3), np.uint8)])
def test_detour_diagnostics_ignore_blank_or_invalid_frames(screen):
    from zzz_od.application.world_patrol.operation.avoidance import has_thorns
    assert not has_thorns(screen, wide=True)
