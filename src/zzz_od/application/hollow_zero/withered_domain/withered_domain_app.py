# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/hollow_zero/withered_domain/withered_domain_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
from typing import ClassVar

from onedragon.base.operation import dry_run
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import NotifyTiming, node_notify
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.log_utils import log
from zzz_od.application.hollow_zero.withered_domain import withered_domain_const
from zzz_od.application.hollow_zero.withered_domain.withered_domain_config import (
    WitheredDomainConfig,
)
from zzz_od.application.hollow_zero.withered_domain.withered_domain_run_record import (
    WitheredDomainRunRecord,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.hollow_zero.hollow_runner import HollowRunner
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.deploy import Deploy
from zzz_od.screen_area.screen_normal_world import ScreenNormalWorldEnum


class WitheredDomainApp(ZApplication):

    """枯萎之都:零号空洞-枯萎之都副本,周限 rogue 玩法(与迷失之地共享每周奖励次数)。消耗周次数、进入战斗、耗时较长。"""

    STATUS_IN_HOLLOW: ClassVar[str] = '在空洞内'
    STATUS_NO_REWARD: ClassVar[str] = '无奖励可领取'
    STATUS_TIMES_FINISHED: ClassVar[str] = '已完成基本次数'
    STATUS_NO_EVAL_POINT: ClassVar[str] = '已完成刷取业绩'

    @property
    def resumes_pending_activity(self) -> bool:
        # 「下一步」打开的「当前正在处理…是否继续？」要由 next_step 确认续打，通用弹窗检查不能取消它。
        node = getattr(self, '_current_node', None)
        return node is not None and node.cn == '下一步'

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=withered_domain_const.APP_ID,
            op_name=withered_domain_const.APP_NAME,
        )
        self.config: WitheredDomainConfig = self.ctx.run_context.get_config(
            app_id=withered_domain_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: WitheredDomainRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=withered_domain_const.APP_ID,
        )

        self.mission_name: str = '内部'
        self.mission_type_name: str = '旧都列车'
        self.level: int = 1
        self.phase: int = 1

    def _background(self) -> bool:
        return bool(getattr(self.ctx.controller, 'background_mode', False))

    def _reset_round_state(self):
        self.level = self.phase = 1
        self._pad_result_pending = None
        for key in tuple(self.__dict__):
            if key.startswith(('_hollow_', '_leader_')):
                self.__dict__.pop(key, None)

    def handle_init(self):
        self._reset_round_state()
        self.ctx.withered_domain.init_before_run()
        mission_name = self.config.mission_name
        idx = mission_name.find('-')
        if idx != -1:
            self.mission_name = mission_name
            self.mission_type_name = mission_name[:idx]
        else:
            self.mission_name = mission_name
            self.mission_type_name = mission_name

    @operation_node(name='初始画面识别', is_start_node=True)
    def check_first_screen(self) -> OperationRoundResult:
        previous = dry_run.resuming_squad()
        if previous is not None:
            from src.navigation.hollow import resume_squad
            mission, leader = previous
            if not self._background() or mission != self.mission_name:
                return self.round_fail('编队续跑需要相同副本和后台手柄')
            if self.run_record.is_finished_by_week() or self.run_record.is_finished_by_day():
                return self.round_fail('已达到计划次数，取消出战')
            return resume_squad(self, self.last_screenshot, leader)
        if self._background():
            # 结算页的「确定」也会匹配鸣徽选择，须在通用事件识别前核对标题和成绩。
            popup = self._hollow_popup_status()
            if popup:
                self.level = self.phase = -1
                return self.round_success(popup)
        event_name = hollow_event_utils.check_screen(self.ctx, self.last_screenshot, set())
        # 特殊兼容：已在副本内，接力运行（层信息忽略）
        if (event_name is not None
                and event_name not in [
                    HollowZeroSpecialEvent.OLD_CAPITAL.value.event_name,  # 旧都失物是左上角的返回符合 有较多地方存在 不适合这里判断
                ]):
            self.level = -1
            self.phase = -1
            return self.round_success(WitheredDomainApp.STATUS_IN_HOLLOW)

        screen_name, _ = self.check_screen_with_can_go(self.last_screenshot, '零号空洞-入口')
        # 特殊兼容：在入口区域开始，接力运行
        if screen_name == '零号空洞-入口':
            return self.round_success('零号空洞-入口')

        # 未识别到画面；走快捷手册传送流程
        can_go = self.check_current_can_go('快捷手册-作战')
        if can_go:
            return self.round_success('可前往快捷手册')

        return self.round_success('未识别初始画面', wait=1)

    def _hollow_popup_status(self) -> str | None:
        from onedragon.base.geometry.rectangle import Rect
        from src.navigation.hollow_events import challenge_summary
        rows = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=Rect(300, 100, 1620, 1060))
        if not isinstance(rows, (list, tuple)):
            return None
        if challenge_summary(rows):
            return '空洞挑战结果'
        words = [str(r.data).replace(' ', '') for r in rows]
        titles = ('受到侵蚀', '获得战利品', '获得')
        if '背包' in words or (any(w.startswith(titles) for w in words) and {'确认', '确定'}.intersection(words)):
            return self.STATUS_IN_HOLLOW
        return None

    @node_from(from_name='初始画面识别', status='可前往快捷手册')
    @node_from(from_name='初始画面识别', status='未识别初始画面')
    @operation_node(name='前往零号空洞-入口')
    def tp(self) -> OperationRoundResult:
        op = TransportByCompendium(self.ctx,
                                   '作战',
                                   '周期征讨',
                                   '迷失之地')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='前往零号空洞-入口')
    @node_from(from_name='初始画面识别', status='零号空洞-入口')
    @node_from(from_name='自动运行')
    @operation_node(name='前往枯萎之都-入口', node_max_retry_times=20)
    def choose_withered_domain_entry(self) -> OperationRoundResult:
        """前往枯萎之都入口"""
        if self._background():
            from src.navigation.hollow import entrance_step
            return entrance_step(self, self.last_screenshot)
        entry_result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '街区')
        if entry_result.is_success:
            return self.round_success('已进入枯萎之都-入口')

        result = self.round_by_ocr_and_click(self.last_screenshot, '枯萎之都')
        if result.is_success:
            return self.round_retry('尝试进入枯萎之都-入口', wait=1)

        return self.round_retry(result.status, wait=1)

    @node_from(from_name='前往枯萎之都-入口')
    @operation_node(name='选择副本类型')
    def choose_mission_type(self) -> OperationRoundResult:
        if (dry_run.resuming_squad() is not None or self.run_record.is_finished_by_week()
            or self.run_record.is_finished_by_day()):
            return self.round_success(WitheredDomainApp.STATUS_TIMES_FINISHED)
        if self._background():
            from src.navigation.hollow import zone_step
            return zone_step(self, self.last_screenshot, self.mission_type_name)

        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '下一步')
        if result.is_success:
            return self.round_success(result.status)

        return self.round_by_ocr_and_click(self.last_screenshot, self.mission_type_name,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='选择副本类型')
    @operation_node(name='选择副本')
    def choose_mission(self) -> OperationRoundResult:
        if self._background():
            from src.navigation.hollow import mission_step
            return mission_step(self, self.last_screenshot, self.mission_name)
        area = self.ctx.screen_loader.get_area('零号空洞-入口', '副本列表')
        return self.round_by_ocr_and_click(self.last_screenshot, self.mission_name, area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='选择副本类型', status='下一步')
    @node_from(from_name='选择副本')
    @operation_node(name='下一步')
    def click_next(self) -> OperationRoundResult:
        if self._background():
            from src.navigation.hollow import next_step
            result = next_step(self, self.last_screenshot)
            if result.is_success and result.status == '继续-确认':
                self.level = -1
                self.phase = -1
            return result
        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '下一步')
        if result.is_success:
            time.sleep(0.5)
            self.ctx.controller.mouse_move(ScreenNormalWorldEnum.UID.value.center)  # 点击后 移开鼠标 防止识别不到出战
            return self.round_wait(result.status, wait=0.5)

        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '行动中-确认')
        if result.is_success:
            return self.round_wait(wait=1)

        result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '出战')
        if result.is_success:
            return self.round_success(result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '继续-确认')
        if result.is_success:
            self.level = -1
            self.phase = -1
            return self.round_success(result.status, wait=1)

        return self.round_retry(wait=1)

    @node_from(from_name='初始画面识别', status='已复核出战编队')
    @node_from(from_name='下一步', status='出战')
    @operation_node(name='检测编队')
    def check_squad(self) -> OperationRoundResult:
        previous = dry_run.resuming_squad()
        if previous is not None:
            from src.navigation.hollow import resume_squad
            return resume_squad(self, self.last_screenshot, previous[1])
        if self._background():
            from src.navigation.hollow import squad_step
            return squad_step(self, self.last_screenshot, self.ctx.withered_domain.challenge_config.target_agents)
        return self.round_success('沿用游戏内编队')

    @node_from(from_name='检测编队')
    @operation_node(name='出战')
    def deploy(self) -> OperationRoundResult:
        op = Deploy(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='初始画面识别', status='空洞挑战结果')
    @operation_node(name='接续挑战结果')
    def resume_result(self) -> OperationRoundResult:
        from src.navigation.hollow_events import result_confirm
        if not self._background():
            return self.round_fail('接续挑战结果需要后台手柄')
        return result_confirm(self, self.last_screenshot, resume=True)

    @node_from(from_name='接续挑战结果')
    @node_from(from_name='初始画面识别', status=STATUS_IN_HOLLOW)  # 最开始就在
    @node_from(from_name='下一步', status='继续-确认')
    @node_from(from_name='出战')
    @operation_node(name='自动运行')
    def auto_run(self) -> OperationRoundResult:
        try:
            self.ctx.withered_domain.init_before_hollow_start(self.mission_type_name, self.mission_name, self.level, self.phase)
        except Exception:
            log.error('模型加载失败', exc_info=True)
            return self.round_fail('模型加载失败 请重新下载模型')
        op = HollowRunner(self.ctx)
        result = op.execute()
        if result.success:
            # 连续挑战复用同一应用。单局的续跑标记及菜单重试次数不能带到下一局。
            self._reset_round_state()
        return self.round_by_op_result(result)

    @node_from(from_name='选择副本类型', status=STATUS_TIMES_FINISHED)
    @operation_node(name='完成后等待加载', node_max_retry_times=20)
    def wait_back_loading(self) -> OperationRoundResult:
        if self._background():
            from src.navigation.hollow import returned_to_zones
            return returned_to_zones(self, self.last_screenshot)
        return self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '街区', retry_wait=1)

    @node_from(from_name='完成后等待加载')
    @node_notify(when=NotifyTiming.PREVIOUS_DONE)
    @operation_node(name='完成')
    def finish(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    op = WitheredDomainApp(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
