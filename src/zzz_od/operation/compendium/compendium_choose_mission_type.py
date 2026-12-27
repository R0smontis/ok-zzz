# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/operation/compendium/compendium_choose_mission_type.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import difflib

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils import cv2_utils, str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.compendium import CompendiumMissionType
from zzz_od.operation.zzz_operation import ZOperation


class MissionTypeTargetWrapper:

    def __init__(self):
        pass


class CompendiumChooseMissionType(ZOperation):
    STATUS_NO_AGENT_TARGETS = '没有可运行的特训目标'

    @staticmethod
    def has_empty_agent_targets(ctx: ZContext, screen, rect: Rect) -> bool:
        """只把明确的空态文字视为空列表；头像/OCR 未识别到仍走原重试流程。"""
        empty_messages = (
            '暂无特训目标', '暂无培养目标', '暂无目标',
            '未设置特训目标', '未设置培养目标', '没有特训目标',
        )
        words = ctx.ocr.crop_and_run_ocr(screen, rect)
        return any(
            any(message in ''.join(text.split()) for message in empty_messages)
            for text in words
        )


    def __init__(self, ctx: ZContext, mission_type: CompendiumMissionType):
        """
        已经打开了快捷手册了 选择了 Tab 和 分类
        目标是 选择一个关卡传送 点击传送后 不会等待画面加载
        :param ctx:
        """
        ZOperation.__init__(
            self, ctx,
            op_name='{} {} {}'.format(
                gt('快捷手册', 'game'),
                gt('选择副本类型', 'game'),
                gt(mission_type.mission_type_name, 'game')
            )
        )

        self.mission_type: CompendiumMissionType = mission_type

    @operation_node(name='选择副本', is_start_node=True, node_max_retry_times=20)
    def choose_mission_type(self) -> OperationRoundResult:
        if getattr(self.ctx.controller,'background_mode',False) and self.mission_type.mission_type_name=='迷失之地':
            from src.navigation.menus import compendium_lost_void
            return compendium_lost_void(self,self.last_screenshot)
        if self.mission_type.is_agent_plan:
            return self.round_success(status='代理人方案培养')

        area = self.ctx.screen_loader.get_area('快捷手册', '副本列表')

        mission_type_list: list[CompendiumMissionType] = self.ctx.compendium_service.get_same_category_mission_type_list(self.mission_type.mission_type_name)
        if mission_type_list is None:
            return self.round_fail(f'非法的副本分类 {self.mission_type.mission_type_name}')

        target_idx: int = -1
        target_list = []
        name_to_idx = {}  # 名称到索引的映射，包含别名
        for idx, mission_type in enumerate(mission_type_list):
            if mission_type.mission_type_name == self.mission_type.mission_type_name:
                target_idx = idx
            name = gt(mission_type.mission_type_name, 'game')
            target_list.append(name)
            name_to_idx[name] = idx
            # 添加别名到映射
            for alias in mission_type.alias_list:
                alias_name = gt(alias, 'game')
                target_list.append(alias_name)
                name_to_idx[alias_name] = idx

        if target_idx == -1:
            return self.round_fail(f'非法的副本分类 {self.mission_type.mission_type_name}')

        def match_mission_type(text: str) -> int:
            text = ''.join(text.split())
            # 活动横幅和独立的双倍/三倍角标不是副本名，不能据此前往邻近卡片。
            if any(badge in text for badge in ('双倍', '二倍', '三倍', '多倍')):
                return -1
            results = difflib.get_close_matches(text, target_list, n=1)
            return name_to_idx.get(results[0], -1) if results else -1

        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.menus import compendium_card
            return compendium_card(self, self.last_screenshot,
                                   lambda text: match_mission_type(text) == target_idx,
                                   self.mission_type.mission_type_name)

        target_point: Point | None = None
        ocr_results = self.ctx.ocr.crop_and_run_ocr(self.last_screenshot, area.rect)
        for ocr_result, mrl in ocr_results.items():
            if mrl.max is None:
                continue

            idx = match_mission_type(ocr_result)
            if idx == target_idx:
                target_point = area.left_top + mrl.max
                break

        if target_point is None:
            return self.handle_scroll(area.rect)

        return self.handle_go_button(self.last_screenshot, target_point)

    @node_from(from_name='选择副本', status='代理人方案培养')
    @operation_node(name='选择代理人方案', node_max_retry_times=10)
    def choose_mission_type_by_agent(self) -> OperationRoundResult:
        """
        专门处理"代理人方案培养"的方法
        """
        tab_name = self.mission_type.category.tab.tab_name
        # 快捷手册-训练-恶名狩猎页顶部有暗色分层条会干扰头像识别，使用收窄后的专用取景区域
        if self.mission_type.category.category_name == '恶名狩猎':
            area = self.ctx.screen_loader.get_area("快捷手册", "目标列表-训练-恶名狩猎")
        else:
            area = self.ctx.screen_loader.get_area("快捷手册", f"目标列表-{tab_name}")
        part = cv2_utils.crop_image_only(self.last_screenshot, area.rect)

        click_pos = cv2_utils.find_character_avatar_center_with_offset(
            part,
            area_offset=(area.left_top.x, area.left_top.y),
            click_offset=(0, -80),  # 向上偏移80像素，确保能找到前往按钮
            min_area=800
        )

        if click_pos is None:
            list_area = self.ctx.screen_loader.get_area('快捷手册', '副本列表')
            if self.has_empty_agent_targets(self.ctx, self.last_screenshot, list_area.rect):
                return self.round_success(self.STATUS_NO_AGENT_TARGETS)
            log.debug("未找到有效的代理人头像，执行滑动操作")
            return self.handle_scroll(area.rect)

        target_point = Point(click_pos[0], click_pos[1])
        log.debug(f"找到代理人目标，最终目标点: {target_point}")
        return self.handle_go_button(self.last_screenshot, target_point)

    def handle_scroll(self, area: Rect) -> OperationRoundResult:
        """
        处理滑动操作
        目前看只需要往下滚动即可
        """
        # 滑动
        start = area.center + Point(-100, 0)
        end = start + Point(0, 300 * -1)
        self.ctx.controller.drag_to(start=start, end=end)
        return self.round_retry(status=f'找不到 {self.mission_type.mission_type_name}', wait=1)

    def handle_go_button(self, screen, target_point: Point) -> OperationRoundResult:
        """
        处理前往按钮点击逻辑
        """
        area = self.ctx.screen_loader.get_area('快捷手册', '前往列表')
        go_rect = area.rect
        ocr_results = self.ctx.ocr.crop_and_run_ocr(screen, go_rect)

        target_go_point: Point | None = None
        for ocr_result, mrl in ocr_results.items():
            if mrl.max is None:
                continue
            if not str_utils.find_by_lcs(gt('前往', 'game'), ocr_result, percent=0.5):
                continue
            for mr in mrl:
                go_point = go_rect.left_top + mr.center
                if go_point.y <= target_point.y:
                    continue
                if target_go_point is None or go_point.y < target_go_point.y:
                    target_go_point = go_point

        if target_go_point is None:
            # 出现了副本名称 但没有出现前往 前往一定在下方 固定往下滑动即可
            start = area.center
            end = start + Point(0, -200)
            self.ctx.controller.drag_to(start=start, end=end)
            return self.round_retry(status='找不到 前往', wait=1)

        self.ctx.controller.click(target_go_point)
        return self.round_success(wait=1)

    @node_from(from_name='选择代理人方案', status=STATUS_NO_AGENT_TARGETS)
    @operation_node(name='无特训目标')
    def no_agent_targets(self) -> OperationRoundResult:
        # 没有发起传送，不进入传送确认节点。
        return self.round_success(self.STATUS_NO_AGENT_TARGETS)

    @node_from(from_name='选择副本')
    @node_from(from_name='选择代理人方案')
    @operation_node(name='确认')
    def confirm(self) -> OperationRoundResult:
        if getattr(self,'_pad_go_sent',False):
            from src.navigation.menus import menu_words, pad_press, pad_rejected
            words=menu_words(self,Rect(650,420,1300,750))
            if '确认' in words and any('传送' in w or '前往' in w for w in words):
                if pad_press(self, 'a') is False:
                    return pad_rejected(self, '确认传送')
                return self.round_retry('手柄确认前往，等待加载',wait=1)
            rows=self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot,rect=Rect(1330,440,1650,950))
            if any(str(r.data).replace(' ','')=='前往' for r in rows):
                return self.round_retry('仍在副本列表，等待真实传送',wait=1)
            return self.round_success('已离开快捷手册，等待入口核验',wait=2)
        return self.round_by_find_and_click_area(self.last_screenshot, '快捷手册', '传送确认',
                                                 success_wait=5, retry_wait=1)


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()
    target = ctx.compendium_service.get_mission_type_data('训练', '区域巡防', '高塔与巨炮')
    op = CompendiumChooseMissionType(ctx, target)
    op.execute()


if __name__ == '__main__':
    __debug()
