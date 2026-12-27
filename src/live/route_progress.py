"""Only publish map coordinates and the actual movement target, never raw recognition text."""
import math
import re


def valid_route_id(value):
    return (isinstance(value, str) and len(value) <= 100
            and re.fullmatch(r'[a-z][a-z0-9_]*_[1-9][0-9]*', value) is not None)


def valid_patrol_near(value):
    return (isinstance(value, list) and len(value) == 4 and valid_route_id(value[0])
            and all(type(x) is int and 0 <= x <= 65535 for x in value[1:])
            and value[3] > 0)


def inspect_position(context, screen, near):
    """按实机巡逻的图标、道路和朝向算法定位，独立读取指定区域，保留执行中的地图状态。"""
    from onedragon.base.geometry.point import Point
    from onedragon.base.geometry.rectangle import Rect
    from zzz_od.application.world_patrol.operation.summoning_field import summoning_field_map
    from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService

    route_id, x, y, radius = near
    probe = WorldPatrolService(context)
    probe.load_area()
    routes = [r for r in probe.get_world_patrol_routes() if r.full_id == route_id]
    if len(routes) != 1:
        raise ValueError('巡逻路线不存在或编号重复')
    route = routes[0]
    probe.area_list = [route.tp_area]
    probe.load_area_map()
    large = probe.get_route_large_map(route)
    if large is None or x >= large.road_mask.shape[1] or y >= large.road_mask.shape[0]:
        raise ValueError('巡逻地图不可用或参考点越界')
    result = dict(route=route_id, position=None, heading=None)
    mini = probe.cut_mini_map(screen)
    if not mini.play_mask_found:
        mini = summoning_field_map(screen)
        if mini is None:
            return result
    heading = mini.view_angle
    if heading is not None and math.isfinite(heading):
        result['heading'] = round(float(heading), 1) % 360
    extent = radius + mini.rgb.shape[0]
    pos = probe.cal_pos(large, mini, Rect(x-extent, y-extent, x+extent, y+extent),
                        near=(Point(x, y), radius))
    if pos is not None and math.hypot(pos.x - x, pos.y - y) <= radius:
        result['position'] = [int(pos.x), int(pos.y)]
    return result


def patrol_catalog():
    """手动请求时才读路线。使用单独的区域列表，不清空运行中的地图缓存。"""
    from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
    service = WorldPatrolService(None)
    service.load_area()
    return [dict(id=route.full_id, area=route.tp_area.full_name, start=route.tp_name,
                 instructions=len(route.op_list))
            for route in service.get_world_patrol_routes() if valid_route_id(route.full_id)]


def navigation_sample(value):
    if not isinstance(value, dict) or value.get('mode') not in ('route', 'backtrack', 'detour'):
        return None
    position, target = value.get('position'), value.get('target')
    for pair in (position, target):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return None
        if any(type(n) is not int or not 0 <= n <= 65535 for n in pair):
            return None
    return dict(mode=value['mode'], position=list(position), target=list(target),
                distance=round(math.dist(position, target), 1))
