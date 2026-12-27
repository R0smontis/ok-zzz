"""巡逻入口锁定时只尝试一条核验过的同图通路，接回原路线。"""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.world_patrol.operation import world_patrol_run_route as run
from zzz_od.application.world_patrol.operation.transport_by_3d_map import TransportBy3dMap
from zzz_od.application.world_patrol.world_patrol_area import WorldPatrolLargeMap, WorldPatrolLargeMapIcon
from zzz_od.application.world_patrol.world_patrol_route import WorldPatrolRoute
from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
from test_lost_void_background_menus import operation


def scene():
    op = operation(run.WorldPatrolRunRoute)
    op.ctx.run_context = SimpleNamespace(is_context_stop=False)
    op.current_idx = 0
    service = op.ctx.world_patrol_service = WorldPatrolService(op.ctx)
    source = WorldPatrolLargeMapIcon('广场', 'map_icon_01', [1, 2], [3, 4])
    target = WorldPatrolLargeMapIcon('大楼', 'map_icon_01', [20, 21], [23, 24],
                                    dict(name='广场', via=[[10, 11], [20, 22]]))
    service.large_map_list = [WorldPatrolLargeMap('area', np.ones((80, 80), np.uint8), [source, target])]
    op.route = WorldPatrolRoute.from_dict(dict(idx=2, tp_name='大楼', op_list=[
        dict(op_type='move', data=['30', '31']), dict(op_type='move', data=['50', '55'])]),
        SimpleNamespace(full_id='area'))
    return op, service, target


def test_walk_prefix_keeps_all_original_commands_and_uses_landing_not_icon():
    op, service, target = scene()
    original = op.route.to_dict()
    path = service.walk_to_locked_start(op.route)
    assert path.tp_name == '广场' and path.full_id == op.route.full_id
    assert [o.data for o in path.op_list] == [
        ['10', '11'], ['20', '22'], ['23', '24'], ['30', '31'], ['50', '55']]
    assert op.route.to_dict() == original
    assert target.to_dict()['walk_from'] == target.walk_from
    assert 'walk_from' not in service.get_route_tp_icon(path).to_dict()


def test_recorded_west_plaza_approach_returns_to_old_commercial_building_start():
    service = WorldPatrolService(None)
    service.load_data()
    routes = service.get_world_patrol_routes()
    original = next(r for r in routes if r.full_id == 'former_employee_community_2')
    path = service.walk_to_locked_start(original)
    assert original.tp_name == '旧商业楼' and path.tp_name == '西侧广场'
    assert path.full_id == original.full_id and len(path.op_list) == 29
    assert path.op_list[0].data == ['665', '857']
    assert path.op_list[17].data == ['1579', '871']
    assert path.op_list[18:] == original.op_list
    assert service.walk_to_locked_start(path) is None


def test_south_dormitory_approach_from_old_building_keeps_every_original_move():
    service = WorldPatrolService(None)
    service.load_data()
    original = next(r for r in service.get_world_patrol_routes()
                    if r.full_id == 'former_employee_community_3')
    path = service.walk_to_locked_start(original)
    assert original.tp_name == '职工宿舍南区' and path.tp_name == '旧商业楼'
    assert path.full_id == original.full_id and len(path.op_list) == 17
    assert path.op_list[0].data == ['1594', '940']
    assert [op.data for op in path.op_list[5:8]] == [
        ['1482', '1196'], ['1482', '1256'], ['1482', '1306']]
    road = service.get_route_large_map(original).road_mask
    assert road[1196:1307, 1479:1486].all()
    assert road[1306, 1482:1545].all()
    assert path.op_list[11].data == ['1547', '1522']
    assert path.op_list[12:] == original.op_list


@pytest.mark.parametrize('path', [
    None, {}, dict(name='大楼', via=[]), dict(name='其他区域', via=[]),
    dict(name='广场', via=[[80, 1]]), dict(name='广场', via=[[2, -1]]),
    dict(name='广场', via=[[False, 4]]), dict(name='广场', via=[['3', 4]]),
    dict(name='广场', via=[[]]), dict(name='广场', via='unknown'),
])
def test_missing_or_invalid_prefix_cannot_change_a_route(path):
    op, service, target = scene()
    target.walk_from = path
    assert service.walk_to_locked_start(op.route) is None


def test_locked_detail_survives_map_cleanup_and_only_redirects_once(monkeypatch):
    op, _, _ = scene()
    tp = operation(TransportBy3dMap)
    tp._previous_round_result = tp.round_fail('大楼未解锁', data=dict(locked_teleport='大楼'))
    failure = tp.close_area_info_popup()
    assert failure.is_fail and failure.data == dict(locked_teleport='大楼')
    transport = Mock()
    transport.return_value.execute.side_effect = [
        SimpleNamespace(success=False, status=failure.status, data=failure.data),
        SimpleNamespace(success=False, status='广场未解锁', data=dict(locked_teleport='广场'))]
    monkeypatch.setattr(run, 'TransportBy3dMap', transport)
    assert op.transport().result == R.WAIT
    assert op.route.tp_name == '广场' and len(op.route.op_list) == 5
    result = op.transport()
    assert result.is_fail and result.status == '广场未解锁'
    assert [call.args[-1] for call in transport.call_args_list] == ['大楼', '广场']


@pytest.mark.parametrize('name,idx,stopped', [(None, 0, False), ('其他', 0, False),
                                               ('大楼', 1, False), ('大楼', 0, True)])
def test_no_redirect_on_missing_proof_resume_or_stop(monkeypatch, name, idx, stopped):
    op, _, _ = scene()
    op.current_idx = idx
    op.ctx.run_context.is_context_stop = stopped
    transport = Mock()
    transport.return_value.execute.return_value = SimpleNamespace(
        success=False, status='未找到', data=dict(locked_teleport=name) if name else None)
    monkeypatch.setattr(run, 'TransportBy3dMap', transport)
    assert op.transport().is_fail
    assert op.route.tp_name == '大楼'
