"""职工社区颂礼赞者的区域状态条不能代替近身目标。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from test_lost_void_background_menus import operation
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from zzz_od.application.world_patrol.operation import summoning_field as field
from zzz_od.application.world_patrol.operation.world_patrol_run_route import WorldPatrolRunRoute
from zzz_od.application.world_patrol.world_patrol_route import WorldPatrolOpType
from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
from zzz_od.operation.back_to_normal_world import BackToNormalWorld


def frame(name='summon-bridge'):
    path = Path(__file__).parent / 'fixtures' / 'world_patrol' / f'{name}.png'
    parts = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
    screen = np.zeros((1080, 1920, 3), np.uint8)
    screen[20:107, 1126:1826] = parts[:87]
    screen[201:411, 1616:1826] = parts[87:, :210]
    return screen


@pytest.mark.parametrize('name', ['summon-trail', 'summon-bridge'])
def test_shifted_map_tracks_the_player_in_the_empty_summoning_field(name):
    mini = field.summoning_field_map(frame(name))
    assert mini.play_mask_found and 255 < mini.view_angle < 290


def test_small_center_arrow_only_recovers_with_the_confirmed_field_badge():
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
    screen = frame('summon-arrow')
    assert not MiniMapWrapper(screen[201:411, 1616:1826]).play_mask_found
    assert field.summoning_field_map(screen).play_mask_found


@pytest.mark.parametrize('name,x,y', [
    ('summon-bridge-dark', 1492, 1216),
    ('summon-bridge-west', 1464, 1244),
])
def test_dark_scenery_outside_the_bridge_does_not_count_as_a_road(name, x, y):
    folder = Path(__file__).parents[1] / 'assets/game_data/world_patrol/lemnian_hollow'
    road = cv2.imread(str(folder / 'former_employee_community/road_mask.png'), cv2.IMREAD_GRAYSCALE)
    mini = field.summoning_field_map(frame(name))
    service = object.__new__(WorldPatrolService)
    large = SimpleNamespace(road_mask=road, icon_list=[])
    pos = service.cal_pos(large, mini, Rect(1100, 820, 1890, 1610), near=(Point(1492, 1196), 185))
    assert abs(pos.x - x) <= 7 and abs(pos.y - y) <= 7


@pytest.mark.parametrize('rows,columns', [
    ((48, 83), (1650, 1712)), ((68, 82), (1150, 1610)), ((50, 108), (1744, 1797)),
    ((201, 411), (1616, 1826))])
def test_non_full_bar_missing_badge_or_arrow_keeps_combat_detection(rows, columns):
    screen = frame()
    screen[slice(*rows), slice(*columns)] = 0
    assert field.summoning_field_map(screen) is None


@pytest.mark.parametrize('detector', ['find_world_health_bar', 'has_target_reticle', 'find_enemy_direction_arrow'])
def test_nearby_enemy_takes_priority_over_navigation(monkeypatch, detector):
    monkeypatch.setattr(field, detector, lambda _: True)
    assert field.summoning_field_map(frame()) is None


def test_patrol_moves_without_restarting_combat_for_the_full_field_bar():
    op = operation(WorldPatrolRunRoute)
    op.last_screenshot = frame()
    op.current_idx = 0
    op.route = SimpleNamespace(op_list=[SimpleNamespace(op_type=WorldPatrolOpType.MOVE)])
    op.ctx.world_patrol_service = SimpleNamespace(
        cut_mini_map=Mock(return_value=SimpleNamespace(play_mask_found=False)))
    op.handle_move = Mock(return_value=op.round_wait(status='行走'))
    assert op.run_op().status == '行走'
    assert op.handle_move.call_args.args[1].play_mask_found
    op.last_screenshot[30:100, 1126:1830] = 0
    assert op.run_op().status == '复核召唤区战斗状态'
    op.ctx.controller.stop_moving_forward.assert_called_once()
    assert op.run_op().status == '进入战斗'
    assert op.handle_move.call_count == 1


def test_field_recovery_only_applies_to_patrol_and_returns_to_video_store():
    op = operation(BackToNormalWorld)
    op.last_screenshot = frame()
    op.ctx.run_context = SimpleNamespace(current_app_id='world_patrol')
    op.check_and_update_current_screen = Mock(return_value=None)
    op._previous_node = op._previous_round_result = None
    op._handle_battle_exit = Mock(return_value=op.round_success('普通战斗'))
    op.ensure_normal_world = False
    assert op.check_screen_and_run().status == '大世界-勘域'
    op.ensure_normal_world = True
    assert op.check_screen_and_run().status == '传送到录像店'
    op.ctx.run_context.current_app_id = 'lost_void'
    assert op.check_screen_and_run().status == '普通战斗'
