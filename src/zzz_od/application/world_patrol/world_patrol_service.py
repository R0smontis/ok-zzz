# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/world_patrol/world_patrol_service.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import os

import cv2
import numpy as np
import yaml
from cv2.typing import MatLike

from onedragon.base.config.yaml_operator import YamlOperator
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.screen.screen_utils import find_template_coord_in_area
from onedragon.utils import cal_utils, cv2_utils, os_utils, yaml_utils
from onedragon.utils.log_utils import log
from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
from zzz_od.application.world_patrol.world_patrol_area import (
    WorldPatrolArea,
    WorldPatrolEntry,
    WorldPatrolLargeMap,
    WorldPatrolLargeMapIcon,
    icon_yaml_path,
    road_mask_path,
)
from zzz_od.application.world_patrol.world_patrol_route import (
    WorldPatrolOpType,
    WorldPatrolRoute,
)
from zzz_od.application.world_patrol.world_patrol_route_list import WorldPatrolRouteList
from zzz_od.context.zzz_context import ZContext


def area_route_dir(area: WorldPatrolArea):
    return os.path.join(os_utils.get_work_dir(), 'config', 'world_patrol_route', 'system',
                        area.entry.entry_id, area.full_id)


def route_list_dir():
    return os_utils.get_path_under_work_dir('config', 'world_patrol_route_list')


class WorldPatrolService:

    # 小地图相对于"地图"按钮的偏移量（通过开发工具测量得出）
    # 小地图坐标 = "地图"坐标 - DELTA
    MINI_MAP_DELTA = (169, 151)

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx

        self.entry_list: list[WorldPatrolEntry] = []
        self.area_list: list[WorldPatrolArea] = []
        self.large_map_list: list[WorldPatrolLargeMap] = []
        self.route_list: list[WorldPatrolRoute] = []

        # 小地图动态裁剪区域缓存；按大世界类型复用。
        self._mini_map_rect: Rect | None = None
        self._mini_map_screen_name: str | None = None

    def cut_mini_map(self, screen: MatLike) -> MiniMapWrapper:
        return self.cut_mini_map_with_dynamic_rect(screen)[0]

    def cut_mini_map_with_dynamic_rect(self, screen: MatLike) -> tuple[MiniMapWrapper, Rect | None]:
        """
        截取小地图

        优先复用当前大世界类型对应的动态裁剪区域缓存；没有缓存时通过"地图"按钮模板匹配计算裁剪区域；
        匹配失败时使用`大世界/小地图`静态框兜底。
        注意: 2.8版本更新后, 勘域小地图相对于普通的要更往下17px, 静态框来源于勘域小地图

        Args:
            screen: 游戏画面

        Returns:
            MiniMapWrapper: 小地图图片
            Rect | None: 动态裁剪区域；静态兜底时返回 None
        """
        current_screen_name = self.ctx.screen_loader.current_screen_name
        mini_map_screen_name = current_screen_name if current_screen_name in ['大世界-普通', '大世界-勘域'] else None
        if mini_map_screen_name is not None and self._mini_map_rect is not None and self._mini_map_screen_name == mini_map_screen_name:
            rgb = cv2_utils.crop_image_only(screen, self._mini_map_rect)
            return MiniMapWrapper(rgb), self._mini_map_rect

        # 获取小地图静态配置，用于动态框尺寸和兜底裁剪。
        default_area = self.ctx.screen_loader.get_area('大世界', '小地图')
        mini_map_width = default_area.rect.width
        mini_map_height = default_area.rect.height

        # 使用模板匹配定位"地图"；模板区域统一复用"大世界/地图"
        map_result = find_template_coord_in_area(self.ctx, screen, '大世界', '地图')

        if map_result is not None:
            # 通过匹配坐标 - delta 值计算小地图区域（注意是减法！）
            mini_map_x = map_result.x - self.MINI_MAP_DELTA[0]
            mini_map_y = map_result.y - self.MINI_MAP_DELTA[1]

            # 生成裁剪区域
            mini_map_rect = Rect(
                mini_map_x,
                mini_map_y,
                mini_map_x + mini_map_width,
                mini_map_y + mini_map_height
            )

            # 使用计算出的区域裁剪，确认确实是小地图后才缓存；静态兜底不缓存
            rgb = cv2_utils.crop_image_only(screen, mini_map_rect)
            mini_map = MiniMapWrapper(rgb)
            if mini_map.play_mask_found and mini_map_screen_name is not None:
                self._mini_map_rect = mini_map_rect
                self._mini_map_screen_name = mini_map_screen_name
            log.info(f'[小地图] 动态匹配小地图坐标: ({mini_map_rect.x1}, {mini_map_rect.y1}) - ({mini_map_rect.x2}, {mini_map_rect.y2})')

            return mini_map, mini_map_rect
        else:
            # 模板匹配失败，降级使用固定区域（不缓存）
            rgb = cv2_utils.crop_image_only(screen, default_area.rect)
            return MiniMapWrapper(rgb), None

    def load_data(self):
        self.load_area()
        self.load_area_map()

    def load_area(self):
        self.entry_list = []
        self.area_list = []

        file_path = os.path.join(os_utils.get_work_dir(), 'assets', 'game_data', 'map_area_all.yml')
        op = YamlOperator(file_path)
        full_list = op.data.get('full_list', [])
        for entry_data in full_list:
            entry = WorldPatrolEntry(entry_data['entry_name'], entry_data['entry_id'])
            self.entry_list.append(entry)
            for area_data in entry_data.get('area_list', []):
                area = WorldPatrolArea(
                    entry,
                    area_data['area_name'],
                    area_data['area_id'],
                    is_hollow=area_data.get('is_hollow', False),
                )

                if 'sub_area_list' in area_data:
                    area.sub_area_list = []
                    for sub_area_data in area_data['sub_area_list']:
                        sub_area = WorldPatrolArea(
                            entry,
                            sub_area_data['area_name'],
                            sub_area_data['area_id'],
                            is_hollow=area.is_hollow,
                        )
                        sub_area.parent_area = area
                        area.sub_area_list.append(sub_area)
                        self.area_list.append(sub_area)

                self.area_list.append(area)

    def load_area_map(self):
        self.large_map_list = []
        for area in self.area_list:
            road_mask = cv2_utils.read_image(road_mask_path(area))
            if road_mask is None:
                continue
            if road_mask.ndim == 3:
                road_mask = cv2.cvtColor(road_mask, cv2.COLOR_RGB2GRAY)

            icon_data = YamlOperator(icon_yaml_path(area)).data
            icon_list: list[WorldPatrolLargeMapIcon] = []
            for i in icon_data:
                icon_list.append(WorldPatrolLargeMapIcon(
                    icon_name=i.get('icon_name', ''),
                    template_id=i.get('template_id', ''),
                    lm_pos=i.get('lm_pos', None),
                    tp_pos=i.get('tp_pos', None),
                    walk_from=i.get('walk_from'),
                ))

            lm = WorldPatrolLargeMap(area.full_id, road_mask, icon_list)
            self.large_map_list.append(lm)

    def get_area_list_by_entry(self, entry: WorldPatrolEntry) -> list[WorldPatrolArea]:
        return [i for i in self.area_list if i.entry.entry_id == entry.entry_id]

    def get_large_map_by_area_full_id(self, area_full_id: str) -> WorldPatrolLargeMap | None:
        for i in self.large_map_list:
            if i.area_full_id == area_full_id:
                return i
        return None

    def save_world_patrol_large_map(self, area: WorldPatrolArea, large_map: WorldPatrolLargeMap) -> bool:
        """
        保存一个区域的地图

        Args:
            area: 区域
            large_map: 地图

        Returns:
            bool: 是否保存成功
        """
        if area is None or large_map is None:
            log.error('area or large_map is None')
            return False
        if area.full_id != large_map.area_full_id:
            log.error('area full ids are not same')
            return False

        cv2_utils.save_image(large_map.road_mask, road_mask_path(area))

        op = YamlOperator(icon_yaml_path(area))
        op.data = [i.to_dict() for i in large_map.icon_list]
        op.save()

        log.info(f'保存区域地图成功: {area.full_id}')
        self.load_area_map()
        return True

    def delete_world_patrol_large_map(self, area: WorldPatrolArea) -> bool:
        """
        删除一个区域的地图

        Args:
            area: 区域

        Returns:
            bool: 是否删除成功
        """
        target = None
        for i in self.large_map_list:
            if i.area_full_id == area.full_id:
                target = i
                break

        if target is None:
            return False

        self.large_map_list.remove(target)

        if os.path.exists(road_mask_path(area)):
            os.remove(road_mask_path(area))

        if os.path.exists(icon_yaml_path(area)):
            os.remove(icon_yaml_path(area))
        return True

    def get_world_patrol_routes(self) -> list[WorldPatrolRoute]:
        """获取所有路线"""
        routes = []
        for area in self.area_list:
            routes.extend(self.get_world_patrol_routes_by_area(area))
        return routes

    def get_world_patrol_routes_by_area(self, area: WorldPatrolArea) -> list[WorldPatrolRoute]:
        """获取指定区域的所有路线"""
        routes = []
        route_dir = area_route_dir(area)

        if not os.path.exists(route_dir):
            return routes

        # 遍历路线文件夹中的所有yml文件
        for filename in os.listdir(route_dir):
            if filename.endswith('.yml'):
                try:
                    file_path = os.path.join(route_dir, filename)
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = yaml_utils.safe_load(f)
                    route = WorldPatrolRoute.from_dict(data, area)
                    routes.append(route)
                except Exception as e:
                    log.error(f'加载路线文件失败: {filename}, 错误: {e}')

        # 按idx排序
        routes.sort(key=lambda r: r.idx)
        return routes

    def save_world_patrol_route(self, route: WorldPatrolRoute) -> bool:
        """保存世界巡逻路线"""
        try:
            route_dir = area_route_dir(route.tp_area)
            os.makedirs(route_dir, exist_ok=True)

            filename = f'{route.idx:02d}.yml'
            file_path = os.path.join(route_dir, filename)

            with open(file_path, 'w', encoding='utf-8') as f:
                yaml.dump(route.to_dict(), f, default_flow_style=False, allow_unicode=True)

            log.info(f'保存路线成功: {route.tp_area.full_name} - {route.tp_name} ({filename})')
            return True
        except Exception as e:
            log.error(f'保存路线失败: {e}')
            return False

    def get_next_route_idx(self, area: WorldPatrolArea) -> int:
        """获取指定区域的下一个路线索引"""
        routes = self.get_world_patrol_routes_by_area(area)
        if not routes:
            return 1
        return max(route.idx for route in routes) + 1

    def delete_world_patrol_route(self, route: WorldPatrolRoute) -> bool:
        """删除世界巡逻路线"""
        try:
            route_dir = area_route_dir(route.tp_area)
            filename = f'{route.idx:02d}.yml'
            file_path = os.path.join(route_dir, filename)

            if os.path.exists(file_path):
                os.remove(file_path)
                log.info(f'删除路线成功: {route.tp_area.full_name} - {route.tp_name} ({filename})')
                return True
            else:
                log.error(f'路线文件不存在: {filename}')
                return False

        except Exception as e:
            log.error(f'删除路线失败: {e}')
            return False

    def get_world_patrol_route_lists(self) -> list[WorldPatrolRouteList]:
        """获取所有路线列表"""
        route_lists = []
        list_dir = route_list_dir()

        if not os.path.exists(list_dir):
            return route_lists

        for filename in os.listdir(list_dir):
            if filename.endswith('.yml'):
                try:
                    file_path = os.path.join(list_dir, filename)
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = yaml_utils.safe_load(f)
                    route_list = WorldPatrolRouteList.from_dict(data)
                    route_lists.append(route_list)
                except Exception as e:
                    log.error(f'加载路线列表失败: {filename}, 错误: {e}')

        return route_lists

    def save_world_patrol_route_list(self, route_list: WorldPatrolRouteList) -> bool:
        """保存路线列表"""
        try:
            list_dir = route_list_dir()
            os.makedirs(list_dir, exist_ok=True)

            filename = f'{route_list.name}.yml'
            file_path = os.path.join(list_dir, filename)

            with open(file_path, 'w', encoding='utf-8') as f:
                yaml.dump(route_list.to_dict(), f, default_flow_style=False, allow_unicode=True)

            log.info(f'保存路线列表成功: {route_list.name} ({route_list.list_type})')
            return True
        except Exception as e:
            log.error(f'保存路线列表失败: {e}')
            return False

    def delete_world_patrol_route_list(self, route_list: WorldPatrolRouteList) -> bool:
        """删除路线列表"""
        try:
            list_dir = route_list_dir()
            filename = f'{route_list.name}.yml'
            file_path = os.path.join(list_dir, filename)

            if os.path.exists(file_path):
                os.remove(file_path)
                log.info(f'删除路线列表成功: {route_list.name}')
                return True
            else:
                log.error(f'路线列表文件不存在: {filename}')
                return False

        except Exception as e:
            log.error(f'删除路线列表失败: {e}')
            return False

    def get_route_large_map(self, route: WorldPatrolRoute) -> WorldPatrolLargeMap | None:
        """
        获取路线对应的大地图

        Args:
            route: 路线

        Returns:
            WorldPatrolLargeMap: 大地图
        """
        for lm in self.large_map_list:
            if lm.area_full_id == route.tp_area.full_id:
                return lm
        return None

    def get_route_tp_icon(self, route: WorldPatrolRoute) -> WorldPatrolLargeMapIcon | None:
        """
        获取路线的传送点

        Args:
            route: 路线

        Returns:
            WorldPatrolLargeMapIcon: 传送点
        """
        large_map = self.get_route_large_map(route)
        if large_map is None:
            return None

        tp_icon = None
        for icon in large_map.icon_list:
            if icon.icon_name == route.tp_name:
                tp_icon = icon
                break

        return tp_icon

    def walk_to_locked_start(self, route: WorldPatrolRoute) -> WorldPatrolRoute | None:
        """从同一地图的已知传送点步行到原起点，保留原路线的每条指令和完成记录 ID。"""
        target = self.get_route_tp_icon(route)
        if target is None or target.template_id != 'map_icon_01' or not isinstance(target.walk_from, dict):
            return None
        start = target.walk_from.get('name')
        via = target.walk_from.get('via')
        if not isinstance(start, str) or not start or start == route.tp_name or not isinstance(via, list):
            return None
        detour = WorldPatrolRoute(route.tp_area, start, route.idx)
        source = self.get_route_tp_icon(detour)
        if source is None or source.template_id != 'map_icon_01':
            return None
        height, width = self.get_route_large_map(route).road_mask.shape[:2]
        for pair in via:
            if (not isinstance(pair, list) or len(pair) != 2
                    or any(type(n) is not int for n in pair)
                    or not (0 <= pair[0] < width and 0 <= pair[1] < height)):
                return None
            detour.add_move_operation(Point(*pair))
        detour.add_move_operation(target.tp_pos)
        detour.op_list.extend(route.op_list)
        return detour

    def get_route_pos_before_op_idx(self, route: WorldPatrolRoute, op_idx: int) -> Point | None:
        """
        获取路线 在某个指令之前一个的坐标

        Args:
            route: 路线
            op_idx: 指定的指令下标

        Returns:
            Point: 坐标
        """
        tp_icon = self.get_route_tp_icon(route)
        if tp_icon is None:
            return None
        current_pos = tp_icon.tp_pos
        for idx, op in enumerate(route.op_list):
            if idx >= op_idx:
                return current_pos
            if op.op_type in [
                WorldPatrolOpType.MOVE
            ]:
                current_pos = Point(int(op.data[0]), int(op.data[1]))
        return current_pos

    def get_route_last_pos(self, route: WorldPatrolRoute) -> Point | None:
        """
        获取路线的最后一个点坐标

        Args:
            route: 路线

        Returns:
            Point: 最后一个点坐标
        """
        return self.get_route_pos_before_op_idx(route, len(route.op_list) + 1)

    def cal_pos(
            self,
            large_map: WorldPatrolLargeMap,
            mini_map: MiniMapWrapper,
            lm_rect: Rect,
            near: tuple[Point, float] | None = None,
    ) -> Point | None:
        """
        计算当前小地图在大地图上的坐标

        Args:
            large_map: 大地图
            mini_map: 小地图
            lm_rect: 大地图上考虑的范围
            near: ok-zzz: (上一坐标, 允许位移)。只在允许位移内取最佳匹配；范围外的匹配反正会被舍弃，
                不能让它挤掉范围内的真实位置（实机 2026-10-17：重复结构在 140 像素外反复胜出）。

        Returns:
            Point: 坐标
        """
        result = self.cal_pos_by_icon(large_map, mini_map, lm_rect, near)
        if result is not None:
            return result

        return self.cal_pos_by_road(large_map, mini_map, lm_rect, near)

    def _checked_marker_position(self, rgb: MatLike) -> Point | None:
        """同一标记有上、下两种勾号位置。核对完整主体，单独的绿色勾号会偏移 16 像素。"""
        best = .16
        position = None
        for name in ('map_icon_07', 'map_icon_07_upper'):
            template = self.ctx.template_loader.get_template('map', name)
            if template is None or template.mask is None or not cv2_utils.template_fits(rgb, template.raw):
                continue
            delta = cv2.matchTemplate(rgb, template.raw, cv2.TM_SQDIFF_NORMED, mask=template.mask)
            delta[~np.isfinite(delta)] = 1
            error, _, (x, y), _ = cv2.minMaxLoc(delta)
            if error < best:
                best = error
                h, w = template.raw.shape[:2]
                position = Point(x + w // 2, y + h // 2)
        return position

    def cal_pos_by_icon(
            self,
            large_map: WorldPatrolLargeMap,
            mini_map: MiniMapWrapper,
            lm_rect: Rect,
            near: tuple[Point, float] | None = None,
    ) -> Point | None:
        """
        根据出现的图标 计算当前小地图在大地图上的坐标

        Args:
            large_map: 大地图
            mini_map: 小地图
            lm_rect: 大地图上考虑的范围

        Returns:
            Point: 坐标
        """
        x1 = lm_rect.x1
        x2 = lm_rect.x2
        y1 = lm_rect.y1
        y2 = lm_rect.y2

        # 找到大地图指定范围有哪些图标
        lm_icon_set: set[str] = set()
        for large_map_icon in large_map.icon_list:
            if large_map_icon.lm_pos.x < x1 or large_map_icon.lm_pos.x > x2:
                continue
            if large_map_icon.lm_pos.y < y1 or large_map_icon.lm_pos.y > y2:
                continue
            lm_icon_set.add(large_map_icon.template_id)

        if len(lm_icon_set) == 0:
            return None

        # 找到小地图能匹配哪些图标
        mm_icon_list: list[tuple[str, Point]] = []
        for icon_template_id in lm_icon_set:
            if icon_template_id == 'map_icon_07':
                center = self._checked_marker_position(mini_map.rgb)
                if center is not None:
                    mm_icon_list.append((icon_template_id, center))
                continue
            template = self.ctx.template_loader.get_template('map', icon_template_id)
            if template is None:
                log.warning(f'缺少地图图标模板 {icon_template_id} 跳过该图标')
                continue

            mrl = cv2_utils.match_template(
                source=mini_map.rgb,
                template=template.raw,
                mask=template.mask,
                threshold=0.7,
                only_best=False,
                ignore_inf=True
            )
            for mr in mrl:
                # 计算图标中心点坐标
                center_x = mr.left_top.x + template.raw.shape[1] // 2
                center_y = mr.left_top.y + template.raw.shape[0] // 2
                mm_icon_list.append((template.template_id, Point(center_x, center_y)))

        # 使用小坐标来匹配
        match_list: list[MatchResult] = []
        for large_map_icon in large_map.icon_list:
            if large_map_icon.lm_pos.x < x1 or large_map_icon.lm_pos.x > x2:
                continue
            if large_map_icon.lm_pos.y < y1 or large_map_icon.lm_pos.y > y2:
                continue
            for mini_map_icon_name, mini_map_icon_point in mm_icon_list:
                if mini_map_icon_name != large_map_icon.template_id:
                    continue
                new_point = large_map_icon.lm_pos - mini_map_icon_point
                new_mr = MatchResult(
                    1,
                    new_point.x,
                    new_point.y,
                    mini_map.road_mask.shape[1],
                    mini_map.road_mask.shape[0],
                )

                merged = False
                for old_mr in match_list:
                    if cal_utils.distance_between(new_mr.left_top, old_mr.left_top) < 10:
                        old_mr.confidence += 1
                        merged = True
                        break
                if not merged:
                    match_list.append(new_mr)

        if near is not None:
            match_list = [mr for mr in match_list
                          if cal_utils.distance_between(mr.center, near[0]) <= near[1]]
        if len(match_list) == 0:
            return None

        # 找置信度最高的结果
        match_list.sort(key=lambda x: x.confidence, reverse=True)
        max_confidence_list = [x for x in match_list if x.confidence == match_list[0].confidence]
        if len(max_confidence_list) == 1:
            return max_confidence_list[0].center

        # 多个候选结果时 比较和原图的相似度
        mask_h = mini_map.road_mask.shape[0]
        mask_w = mini_map.road_mask.shape[1]
        large_h = large_map.road_mask.shape[0]
        large_w = large_map.road_mask.shape[1]
        for mr in max_confidence_list:
            # 候选位置可能部分落在贴图外，先夹进边界，避免裁剪尺寸与掩膜不一致导致 bitwise_and 报错
            pos_x = max(0, min(int(mr.left_top.x), large_w - mask_w))
            pos_y = max(0, min(int(mr.left_top.y), large_h - mask_h))
            source_part = large_map.road_mask[pos_y:pos_y + mask_h, pos_x:pos_x + mask_w]
            mask_part = mini_map.road_mask[:source_part.shape[0], :source_part.shape[1]]
            # 置信度=匹配到的像素数量（不能用坐标和：坐标和会让更靠右下的候选胜出）
            same = cv2.bitwise_and(source_part, mask_part)
            mr.confidence = float(np.count_nonzero(same))

        # 返回置信度最高的
        return max(max_confidence_list, key=lambda x: x.confidence).center

    def cal_pos_by_road(
            self,
            large_map: WorldPatrolLargeMap,
            mini_map: MiniMapWrapper,
            lm_rect: Rect,
            near: tuple[Point, float] | None = None,
    ) -> Point | None:
        """
        根据道路掩码 计算当前小地图在大地图上的坐标

        Args:
            large_map: 大地图
            mini_map: 小地图
            lm_rect: 大地图上考虑的范围

        Returns:
            Point: 坐标
        """
        template = mini_map.road_mask
        source, rect = cv2_utils.crop_image(large_map.road_mask, lm_rect)
        if near is not None:
            pos, score = self._road_match_near(source, rect, template, near)
            if pos is not None and cal_utils.distance_between(pos, near[0]) <= near[1]:
                # 平台阴影会将同一位置投到相邻的窄路。只对低分且跳动的色块复核近处道路斜纹。
                # 特殊领域已使用同一份斜纹缓存，不用它二次修正自己的结果。
                if (isinstance(mini_map, MiniMapWrapper) and score < .52
                        and cal_utils.distance_between(pos, near[0]) > 16
                        and template is not mini_map.striped_road_mask):
                    close = self._road_pos_near(source, rect, mini_map.striped_road_mask,
                                                (near[0], 12.), min_score=.60, mask=mini_map.circle_mask)
                    if close is not None and cal_utils.distance_between(close, near[0]) <= 12:
                        return close
                return pos
            # 科研院紫晶与橙箱会透过小地图改变道路的颜色。只救回高分、短距离的匹配。
            if isinstance(mini_map, MiniMapWrapper):
                radius = min(50., near[1])
                local = self._road_pos_near(source, rect, mini_map.tinted_road_mask,
                                            (near[0], radius), min_score=.56)
                if local is not None and cal_utils.distance_between(local, near[0]) <= radius:
                    return local
                # 路面和阴影同色时，限于本帧可达距离，用圆形可视区域内的路面斜纹复核。
                striped = self._road_pos_near(source, rect, mini_map.striped_road_mask,
                                              (near[0], radius), min_score=.52, mask=mini_map.circle_mask)
                if striped is not None and cal_utils.distance_between(striped, near[0]) <= radius:
                    return striped
            return pos

        mrl = cv2_utils.match_template(
            source=source,
            template=template,
            threshold=0.1,
            ignore_inf=True,
        )

        if rect is not None:
            mrl.add_offset(rect.left_top)

        return None if mrl.max is None else mrl.max.center

    @staticmethod
    def _road_pos_near(source, rect: Rect | None, template, near: tuple[Point, float],
                       *, min_score: float = .1, mask=None) -> Point | None:
        return WorldPatrolService._road_match_near(
            source, rect, template, near, min_score=min_score, mask=mask)[0]

    @staticmethod
    def _road_match_near(source, rect: Rect | None, template, near: tuple[Point, float],
                         *, min_score: float = .1, mask=None) -> tuple[Point | None, float]:
        """ok-zzz: best road match within the allowed move, unless a far match is clearly better.

        A repeated structure can beat the real spot by a little; the far match would be discarded
        as a jump anyway. A near match scoring well below the global best is not trusted: the
        previous position may itself be wrong, and the far match is kept for the caller to judge.
        """
        th, tw = template.shape[:2]
        if source.shape[0] < th or source.shape[1] < tw:
            return None, 0.
        if mask is None:
            scores = cv2.matchTemplate(source, template, cv2.TM_CCOEFF_NORMED)
        else:
            scores = cv2.matchTemplate(source, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores) | (scores > 1.001)] = -1
        left, top = (rect.x1, rect.y1) if rect is not None else (0, 0)
        _, best, _, best_loc = cv2.minMaxLoc(scores)
        if best < min_score:
            return None, best
        pos, limit = near
        # Score (row, col) is the template's top-left; its centre is half a template further.
        x1 = max(0, int(pos.x - limit) - left - tw // 2)
        x2 = min(scores.shape[1], int(pos.x + limit) - left - tw // 2 + 1)
        y1 = max(0, int(pos.y - limit) - top - th // 2)
        y2 = min(scores.shape[0], int(pos.y + limit) - top - th // 2 + 1)
        if x1 < x2 and y1 < y2:
            # 路线按欧氏距离验收坐标，矩形四角不能挤掉圆内真正可达的匹配。
            yy, xx = np.ogrid[y1:y2, x1:x2]
            inside = ((xx + left + tw // 2 - pos.x) ** 2 +
                      (yy + top + th // 2 - pos.y) ** 2 <= limit ** 2)
            _, near_best, _, near_loc = cv2.minMaxLoc(scores[y1:y2, x1:x2], mask=inside.astype(np.uint8))
            if near_best >= min_score and near_best >= 0.85 * best:
                return Point(left + x1 + near_loc[0] + tw // 2, top + y1 + near_loc[1] + th // 2), near_best
        return Point(left + best_loc[0] + tw // 2, top + best_loc[1] + th // 2), best
