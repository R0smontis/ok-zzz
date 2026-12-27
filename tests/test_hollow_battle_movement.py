"""旧都列车·内部第二层，21:26 战斗前后的首领血条裁剪。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from test_lost_void_background_menus import operation
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.battle_presence import find_enemy_health_bar
from zzz_od.hollow_zero.hollow_battle import HollowBattle
from zzz_od.operation.battle.withered_domain import WitheredDomainBattleOp


def screen(state):
    with np.load(Path(__file__).parent / 'fixtures/withered/train-boss.npz') as panels:
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        image[42:86, 1130:1721] = panels[state]
        return image


@pytest.mark.parametrize('state', ['full', 'damaged', 'almost_empty'])
def test_boss_health_with_stepped_green_end(state):
    panel = find_enemy_health_bar(screen(state))
    assert panel and panel['panel_kind'] == 'boss'


@pytest.mark.parametrize('state', ['before', 'cleared', 'missing_border', 'only_end'])
def test_boss_requires_health_gauge_and_dark_divider(state):
    if state in ('before', 'cleared'):
        image = screen(state)
    else:
        image = screen('full')
        if state == 'missing_border':
            image[63:69, 1150:1640] = 255
        else:
            image[49:62, 1140:1645] = 0
    assert find_enemy_health_bar(image) is None


@pytest.mark.parametrize('previous, expected', [(None, 22.6), (15., 15.3)])
def test_selected_marker_also_supplies_movement_distance(previous, expected):
    battle = object.__new__(AutoBattleContext)
    rows = [MatchResult(.9, x, 271, 48, 16, data=data)
            for x, data in [(936, '22.6m'), (775, '15.3m'), (1200, '83m'), (90, 'team')]]
    battle.ctx = SimpleNamespace(ocr_service=Mock(), project_config=SimpleNamespace(screen_standard_width=1920))
    battle.ctx.ocr_service.get_ocr_result_list.return_value = rows
    battle._check_distance_area = Mock()
    battle.with_distance_times = 0
    marker = battle.check_battle_distance(screen('before'), previous)
    assert marker.data == battle.last_check_distance == expected


@pytest.fixture(params=[(HollowBattle, 'move_times'), (WitheredDomainBattleOp, '_move_times')])
def route(request):
    cls, counter = request.param
    op = operation(cls)
    op.last_screenshot = screen('before')
    op.last_distance = op.last_stuck_distance = None
    op.last_distance_to_turn = None
    op.stuck_move_direction = op.turn_times = 0
    setattr(op, counter, 0)
    op.ctx.auto_battle_context = Mock(without_distance_times=0, with_distance_times=10, last_check_distance=122.6)
    op.ctx.auto_battle_context.check_battle_distance.return_value = SimpleNamespace(
        rect=Rect(920, 388, 988, 410), data=122.6)
    return op, counter


def test_rereads_hud_after_short_movement_instead_of_holding_an_ocr_distance(route):
    op, _ = route
    assert op.move_to_battle().result == R.WAIT
    assert 0 < op.ctx.controller.move_w.call_args.kwargs['press_time'] <= 1.5
    op.last_screenshot = screen('full')
    assert op.move_to_battle().result == R.SUCCESS
    op.ctx.auto_battle_context.start_auto_battle.assert_called_once()
    assert op.ctx.controller.move_w.call_count == 1
    assert not op.ctx.controller.move_a.called


def test_escape_moves_are_bounded_even_if_distance_never_changes(route):
    op, counter = route
    op.last_distance = 122.6
    setattr(op, counter, 19)
    op._get_rid_of_stuck = Mock()
    assert op.move_to_battle().result == R.WAIT
    assert op.move_to_battle().result == R.FAIL
    op._get_rid_of_stuck.assert_called_once()


def test_no_movement_when_boss_is_already_visible(route):
    op, _ = route
    op.last_screenshot = screen('full')
    assert op.check_special_move().result == R.SUCCESS
    op.ctx.auto_battle_context.start_auto_battle.assert_called_once()
    assert not op.ctx.controller.move_w.called


@pytest.mark.parametrize('state', ['near_empty', 'last_hit', 'movie', 'cleared', 'reward', 'no_stun', 'no_border'])
def test_matrix_boss_low_health_requires_both_gauges_and_border(state):
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/matrix_boss_traces.npz') as panels:
        image[42:86, 1130:1721] = panels['near_empty' if state.startswith('no_') else state]
    if state == 'no_stun':
        image[68:78, 1150:1640] = 0
    if state == 'no_border':
        image[62:67, 1150:1640] = 255
    panel = find_enemy_health_bar(image)
    if state in ('near_empty', 'last_hit'):
        assert panel and panel['panel_kind'] == 'boss'
    else:
        assert panel is None
