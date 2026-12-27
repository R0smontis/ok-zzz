# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/operation/compendium/combat_simulation.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
from typing import ClassVar

from onedragon.base.geometry.point import Point
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import NotifyTiming, node_notify
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils import cv2_utils, str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_config import (
    CardNumEnum,
    ChargePlanConfig,
    ChargePlanItem,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.challenge_mission.check_next_after_battle import (
    ChooseNextOrFinishAfterBattle,
)
from zzz_od.operation.challenge_mission.exit_in_battle import ExitInBattle
from zzz_od.operation.compendium.compendium_choose_mission_type import CompendiumChooseMissionType
from zzz_od.operation.choose_predefined_team import ChoosePredefinedTeam
from zzz_od.operation.deploy import Deploy
from zzz_od.operation.compendium.charge_power import consume_battle_charge, remember_battle_charge
from zzz_od.operation.restore_charge import RestoreCharge
from zzz_od.operation.zzz_operation import ZOperation
from zzz_od.screen_area.screen_normal_world import ScreenNormalWorldEnum


class CombatSimulation(ZOperation):

    STATUS_NEED_TYPE: ClassVar[str] = '需选择类型'
    STATUS_CHOOSE_SUCCESS: ClassVar[str] = '选择成功'
    STATUS_CHOOSE_FAIL: ClassVar[str] = '选择失败'
    STATUS_CHARGE_NOT_ENOUGH: ClassVar[str] = '电量不足'
    STATUS_FIGHT_TIMEOUT: ClassVar[str] = '战斗超时'

    def __init__(self, ctx: ZContext, plan: ChargePlanItem):
        """
        使用快捷手册传送后
        用这个进行挑战
        :param ctx:
        """
        ZOperation.__init__(
            self, ctx,
            op_name='{} {}'.format(
                gt('实战模拟室', 'game'),
                gt(plan.mission_name, 'game')
            )
        )
        self.config: ChargePlanConfig = self.ctx.run_context.get_config(
            app_id=charge_plan_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.plan: ChargePlanItem = plan
        self.scroll_count: int = 0  # 滑动次数计数器
        self._battle_charge_cost: int | None = None
        self._card_editor = None

    def _fallback_battle_charge(self) -> int:
        # Default leaves the saved selection unchanged, including the five-card maximum.
        if self.plan.card_num == CardNumEnum.DEFAULT.value.value:
            return 100
        return self.plan.estimated_charge_power

    @operation_node(name='等待入口加载', is_start_node=True, node_max_retry_times=60)
    def wait_entry_load(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '实战模拟室', '挑战等级')
        if result.is_success:
            return self.round_success(self.plan.mission_type_name)

        if self.is_in_category_screen(self.last_screenshot):
            return self.round_success(CombatSimulation.STATUS_NEED_TYPE)

        return self.round_retry(wait=1)

    @node_from(from_name='等待入口加载', status='自定义模板')
    @operation_node(name='自定义模版的返回')
    def back_for_div(self) -> OperationRoundResult:
        if self.is_in_category_screen(self.last_screenshot):
            return self.round_success()

        result = self.round_by_click_area('菜单', '返回')
        if result.is_success:
            return self.round_retry('尝试返回副本类型列表' ,wait=1)
        else:
            return self.round_retry(result.status, wait=1)

    def is_in_category_screen(self, screen) -> bool:
        """
        是否在选择类别的画面
        :param screen: 游戏画面
        :return:
        """
        ocr_result_map = self.ctx.ocr.run_ocr(screen)
        category = self.ctx.compendium_service.get_category_data('训练', '实战模拟室')
        if category is None:
            return False
        target_word_list: list[str] = [gt(i.mission_type_name, 'game') for i in category.mission_type_list]
        match_type_cnt: int = 0
        for ocr_result in ocr_result_map:
            match_idx: int = str_utils.find_best_match_by_difflib(ocr_result, target_word_list)
            if match_idx is not None and match_idx >= 0:
                match_type_cnt += 1
        return match_type_cnt >= 3

    @node_from(from_name='等待入口加载', status=STATUS_NEED_TYPE)
    @node_from(from_name='自定义模版的返回')
    @operation_node(name='选择类型')
    def choose_mission_type(self) -> OperationRoundResult:
        area = self.ctx.screen_loader.get_area('实战模拟室', '副本类型列表')
        return self.round_by_ocr_and_click(self.last_screenshot, self.plan.mission_type_name, area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='等待入口加载')
    @node_from(from_name='选择类型')
    @operation_node(name='选择副本')
    def choose_mission(self) -> OperationRoundResult:

        # 滑动次数大于10则返回失败
        if self.scroll_count > 10:
            self.scroll_count = 0
            return self.round_fail(status=CombatSimulation.STATUS_CHOOSE_FAIL)

        if self.plan.is_agent_plan:
            target_point: Point | None = None

            area = self.ctx.screen_loader.get_area('实战模拟室', '副本名称列表顶部')
            part = cv2_utils.crop_image_only(self.last_screenshot, area.rect)

            # 直接获取点击位置
            click_pos = cv2_utils.find_character_avatar_center_with_offset(
                part,
                area_offset=(area.left_top.x, area.left_top.y),
                click_offset=(0, 80),  # 向下偏移80像素，用于点击头像下方的区域
                min_area=800
            )

            if click_pos:
                target_point = Point(click_pos[0], click_pos[1])
                log.info(f'找到代理人目标，点击位置: {target_point}')

            if target_point is None:
                list_area = self.ctx.screen_loader.get_area('实战模拟室', '副本名称列表')
                if CompendiumChooseMissionType.has_empty_agent_targets(
                    self.ctx, self.last_screenshot, list_area.rect
                ):
                    return self.round_success(CompendiumChooseMissionType.STATUS_NO_AGENT_TARGETS)
                start = area.center + Point(-100, 0)
                end = start + Point(-400, 0)
                self.ctx.controller.drag_to(start=start, end=end)
                self.scroll_count += 1
                return self.round_retry(status=f'找不到 {self.plan.mission_name}', wait=1)

        elif getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.menus import combat_simulation_mission
            mission_list = self.ctx.compendium_service.get_mission_list_data(self.plan.tab_name, self.plan.category_name, self.plan.mission_type_name)
            result = combat_simulation_mission(self, self.last_screenshot, self.plan.mission_name,
                                               [i.mission_name for i in mission_list])
            if result.is_success:
                return self.round_success(status=CombatSimulation.STATUS_CHOOSE_SUCCESS, wait=.5)
            return result
        else:
            area = self.ctx.screen_loader.get_area('实战模拟室', '副本名称列表')

            target_point: Point | None = None
            ocr_result_map = self.ctx.ocr.crop_and_run_ocr(self.last_screenshot, area.rect)
            ocr_word_list = []
            mrl_list = []
            for ocr_result, mrl in ocr_result_map.items():
                ocr_word_list.append(ocr_result)
                mrl_list.append(mrl)

            # 有副本名字太接近 需要额外区分 例如 '击破演练', '命破演练'
            cutoff = 0.8
            idx = str_utils.find_best_match_by_difflib(gt(self.plan.mission_name, 'game'), ocr_word_list, cutoff=cutoff)

            if idx is not None and idx >= 0:
                mrl = mrl_list[idx]
                target_point = area.left_top + mrl.max + Point(0, 50)
            else:
                mission_list = self.ctx.compendium_service.get_mission_list_data(self.plan.tab_name, self.plan.category_name, self.plan.mission_type_name)
                mission_name_list = [i.mission_name for i in mission_list]
                is_after: bool = str_utils.is_target_after_ocr_list(self.plan.mission_name, mission_name_list, ocr_word_list, cutoff=cutoff)

                area = self.ctx.screen_loader.get_area('实战模拟室', '副本名称列表')
                start = area.center
                end = start + Point(400 * (-1 if is_after else 1), 0)
                self.ctx.controller.drag_to(start=start, end=end)
                self.scroll_count += 1
                return self.round_retry(status=f'找不到 {self.plan.mission_name}', wait=1)

        self.ctx.controller.click(target_point)
        return self.round_success(status=CombatSimulation.STATUS_CHOOSE_SUCCESS, wait=1)

    @node_from(from_name='选择副本', status=STATUS_CHOOSE_SUCCESS)
    @operation_node(name='进入选择数量', node_max_retry_times=8, timeout_seconds=25)
    def click_card(self) -> OperationRoundResult:
        if self.plan.card_num == CardNumEnum.DEFAULT.value.value:
            return self.round_success(self.plan.card_num)
        elif getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.simulation_cards import CardEditor
            if self._card_editor is None:
                self._card_editor = CardEditor(self.plan.card_num)
            return self._card_editor.open(self, CardNumEnum.DEFAULT.value.value)
        else:
            return self.round_by_click_area('实战模拟室', '外层-卡片1',
                                            success_wait=1, retry_wait=1)

    @node_from(from_name='进入选择数量')
    @operation_node(name='选择数量', node_max_retry_times=10, timeout_seconds=30)
    def choose_card_num(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if self._card_editor is None:
                return self.round_fail('未核验卡片编辑入口')
            return self._card_editor.adjust(self)
        result = self.round_by_find_area(self.last_screenshot, '实战模拟室', '保存方案')
        if not result.is_success:
            return self.round_retry(result.status, wait=1)

        for i in range(1, 6):
            log.info('开始取消已选择数量 %d', i)
            self.round_by_click_area('实战模拟室', '内层-已选择卡片1')
            time.sleep(0.5)
        for i in range(1, int(self.plan.card_num) + 1):
            log.info('开始选择数量 %d', i)
            self.round_by_click_area('实战模拟室', '内层-卡片1')
            time.sleep(0.5)

        return self.round_by_find_and_click_area(self.last_screenshot, '实战模拟室', '保存方案',
                                                 success_wait=2, retry_wait=1)

    @node_from(from_name='进入选择数量', status=CardNumEnum.DEFAULT.value.value)
    @node_from(from_name='选择数量')
    @node_from(from_name='恢复电量', status=RestoreCharge.STATUS_RESTORE_SUCCESS)
    @operation_node(name='下一步', node_max_retry_times=10)  # 部分机器加载较慢 延长出战的识别时间
    def click_next(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '恢复电量', '标题-恢复电量')
        if result.is_success:
            return self.round_success(status=RestoreCharge.STATUS_RESTORE_REQUIRED)

        # 点击直到出战按钮出现
        result = self.round_by_find_area(self.last_screenshot, '实战模拟室', '出战')
        charge_plan_app = getattr(self, 'charge_plan_app', None)
        editor = getattr(self, '_card_editor', None)
        if editor and not result.is_success and not editor.verify_cost(self):
            return self.round_retry('等待核验保存后的副本和电量', wait=.5)
        if charge_plan_app is not None and (result.is_success or self.round_by_find_area(
                self.last_screenshot, '实战模拟室', '下一步').is_success):
            required = remember_battle_charge(
                self, '实战模拟室', '剩余电量', '需要电量',
                default_required=self._fallback_battle_charge())
            if editor and required != editor.target * 20:
                return self.round_fail('实际耗电量与计划卡片数量不符')
            if result.is_success and not charge_plan_app.can_afford_battle(required):
                return self.round_success(status=CombatSimulation.STATUS_CHARGE_NOT_ENOUGH)
        if result.is_success:
            return self.round_success(result.status)

        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.menus import pad_next_step
            return pad_next_step(self)

        result = self.round_by_find_and_click_area(self.last_screenshot, '实战模拟室', '下一步')
        if result.is_success:
            time.sleep(0.5)
            self.ctx.controller.mouse_move(ScreenNormalWorldEnum.UID.value.center)  # 点击后 移开鼠标 防止识别不到出战
            return self.round_wait(result.status, wait=0.5)

        return self.round_retry(result.status, wait=1)

    @node_from(from_name='下一步', status=RestoreCharge.STATUS_RESTORE_REQUIRED)
    @operation_node(name='恢复电量')
    def restore_charge(self) -> OperationRoundResult:
        charge_plan_app = getattr(self, 'charge_plan_app', None)
        if not self.config.is_restore_charge_enabled:
            return self.round_success(CombatSimulation.STATUS_CHARGE_NOT_ENOUGH)
        op = RestoreCharge(self.ctx)
        op.charge_plan_app = charge_plan_app
        op.required_charge = self._battle_charge_cost or self._fallback_battle_charge()
        return self.round_by_op_result(op.execute())

    @node_from(from_name='下一步', status=STATUS_CHARGE_NOT_ENOUGH)
    @node_from(from_name='恢复电量', status=RestoreCharge.STATUS_CHARGE_NOT_ENOUGH)
    @operation_node(name='停止-电量不足')
    def stop_for_charge(self) -> OperationRoundResult:
        return self.round_success(CombatSimulation.STATUS_CHARGE_NOT_ENOUGH)

    @node_from(from_name='下一步', status='出战')
    @operation_node(name='选择预备编队')
    def choose_predefined_team(self) -> OperationRoundResult:
        if self.plan.predefined_team_idx == -1:
            return self.round_success('无需选择预备编队')
        else:
            op = ChoosePredefinedTeam(self.ctx, [self.plan.predefined_team_idx])
            return self.round_by_op_result(op.execute())

    @node_from(from_name='选择预备编队')
    @operation_node(name='出战')
    def deploy(self) -> OperationRoundResult:
        op = Deploy(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='出战')
    @node_from(from_name='判断下一次', status='战斗结果-再来一次')
    @operation_node(name='加载自动战斗指令')
    def init_auto_battle(self) -> OperationRoundResult:
        self.battle_entered = False
        self.ctx.auto_battle_context.last_check_end_result = None
        if self.plan.predefined_team_idx == -1:
            auto_battle = self.plan.auto_battle_config
        else:
            team_list = self.ctx.team_config.team_list
            auto_battle = team_list[self.plan.predefined_team_idx].auto_battle

        self.ctx.auto_battle_context.init_auto_op(
            sub_dir='auto_battle',
            op_name=auto_battle,
        )
        return self.round_success()

    @node_from(from_name='加载自动战斗指令')
    @operation_node(name='等待战斗画面加载', node_max_retry_times=60)
    def wait_battle_screen(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击', retry_wait_round=1)
        if result.is_success:
            self.battle_entered = True
        return result

    @node_from(from_name='等待战斗画面加载')
    @operation_node(name='向前移动准备战斗')
    def move_to_battle(self) -> OperationRoundResult:
        self.ctx.controller.move_w(press=True, press_time=1, release=True)
        return self.round_success()

    @node_from(from_name='向前移动准备战斗')
    @operation_node(name='开始自动战斗')
    def start_auto_op(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.start_auto_battle()
        return self.round_success()

    @node_from(from_name='开始自动战斗')
    @operation_node(name='自动战斗', mute=True, timeout_seconds=600)
    def auto_battle(self) -> OperationRoundResult:
        if self.ctx.auto_battle_context.last_check_end_result is not None:
            self.ctx.auto_battle_context.stop_auto_battle()
            return self.round_success(status=self.ctx.auto_battle_context.last_check_end_result)

        self.ctx.auto_battle_context.check_battle_state(
            self.last_screenshot, self.last_screenshot_time,
            check_battle_end_normal_result=True)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='自动战斗', status='普通战斗-完成')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS, detail=True)
    @operation_node(name='战斗结束')
    def after_battle(self) -> OperationRoundResult:
        if not getattr(self, 'battle_entered', False) or self.previous_node.status != '普通战斗-完成':
            return self.round_fail('未核验进入战斗及胜利结果，不计完成次数')
        if self.plan.run_times >= self.plan.plan_times:
            return self.round_fail('计划已完成，不重复增加完成次数')
        self.battle_entered = False
        self.config.add_plan_run_times(self.plan)
        consume_battle_charge(self)
        return self.round_success()

    @node_from(from_name='战斗结束')
    @operation_node(name='判断下一次')
    def check_next(self) -> OperationRoundResult:
        charge_plan_app = getattr(self, 'charge_plan_app', None)
        required_charge = self._battle_charge_cost or self.plan.estimated_charge_power
        has_next = self.plan.plan_times > self.plan.run_times
        blocked_by_charge = (has_next and charge_plan_app is not None
                             and not charge_plan_app.can_afford_battle(required_charge))
        op = ChooseNextOrFinishAfterBattle(
            self.ctx, has_next and not blocked_by_charge, is_agent_plan=self.plan.is_agent_plan)
        op.charge_plan_app = charge_plan_app
        op.required_charge = required_charge
        result = op.execute()
        if blocked_by_charge and result.success and result.status == '战斗结果-完成':
            return self.round_success(status=CombatSimulation.STATUS_CHARGE_NOT_ENOUGH)
        return self.round_by_op_result(result)

    @node_from(from_name='自动战斗', success=False, status=Operation.STATUS_TIMEOUT)
    @operation_node(name='战斗超时')
    def battle_timeout(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.stop_auto_battle()
        op = ExitInBattle(self.ctx, '画面-通用', '左上角-区域')
        result = self.round_by_op_result(op.execute())
        if result.is_success:
            return self.round_fail(status=CombatSimulation.STATUS_FIGHT_TIMEOUT)
        else:
            return self.round_retry(status=result.status, wait=1)

    @node_from(from_name='自动战斗', status='普通战斗-撤退')
    @operation_node(name='战斗失败')
    def battle_fail(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            # Retreat instead of rewinding a lost fight: 倒带 restarts the same losing battle.
            from onedragon.base.geometry.rectangle import Rect
            from src.navigation.menus import press_labelled
            if press_labelled(self, self.last_screenshot, '撤退', Rect(400, 800, 1500, 960)):
                return self.round_fail('战斗结果-撤退', wait=2)
            return self.round_retry('未核验撤退按钮，未操作', wait=1)
        result = self.round_by_find_and_click_area(self.last_screenshot, '战斗画面', '战斗结果-撤退')
        if result.is_success:
            return self.round_fail(result.status, wait=5)

        return self.round_retry(result.status, wait=1)

    def handle_pause(self):
        self.ctx.auto_battle_context.stop_auto_battle()

    def handle_resume(self):
        if self.current_node.node is not None and self.current_node.node.cn == '自动战斗':
            self.ctx.auto_battle_context.resume_auto_battle()


def __debug_coffee():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()
    chosen_coffee = ctx.compendium_service.name_2_coffee['麦草拿提']
    charge_plan = ChargePlanItem(
        tab_name=chosen_coffee.tab.tab_name,
        category_name=chosen_coffee.category.category_name,
        mission_type_name=chosen_coffee.mission_type.mission_type_name,
        mission_name=None if chosen_coffee.mission is None else chosen_coffee.mission.mission_name,
        auto_battle_config='全配队通用',
        run_times=0,
        plan_times=1
    )
    op = CombatSimulation(ctx, charge_plan)
    op.execute()

def __debug_charge():
    """
    测试电量识别
    @return:
    """
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    from onedragon.utils import debug_utils
    screen = debug_utils.get_debug_image('_1752673754384')
    area = ctx.screen_loader.get_area('实战模拟室', '剩余电量')
    part = cv2_utils.crop_image_only(screen, area.rect)
    cv2_utils.show_image(part, wait=0)
    ocr_result = ctx.ocr.run_ocr_single_line(part)
    print(ocr_result)

def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()
    charge_plan = ChargePlanItem(
        tab_name='训练',
        category_name='实战模拟室',
        mission_type_name='代理人晋升',
        mission_name='防护演练',
        run_times=0,
        plan_times=1,
        predefined_team_idx=-1,
        auto_battle_config='全配对通用',
    )
    op = CombatSimulation(ctx, charge_plan)
    op.execute()


if __name__ == '__main__':
    __debug()
