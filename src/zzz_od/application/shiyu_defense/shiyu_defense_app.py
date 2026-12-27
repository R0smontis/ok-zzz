# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/shiyu_defense/shiyu_defense_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from typing import ClassVar

from onedragon.base.geometry.point import Point
from onedragon.base.operation import dry_run
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import NotifyTiming, node_notify
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.log_utils import log
from src.controls.gamepad import press as pad
from src.navigation import shiyu
from src.navigation.common import ocr_rows
from zzz_od.application.shiyu_defense import (
    shiyu_defense_const,
    shiyu_defense_team_utils,
)
from zzz_od.application.shiyu_defense.shiyu_defense_battle import ShiyuDefenseBattle
from zzz_od.application.shiyu_defense.shiyu_defense_config import (
    ShiyuDefenseConfig,
)
from zzz_od.application.shiyu_defense.shiyu_defense_run_record import (
    ShiyuDefenseRunRecord,
)
from zzz_od.application.shiyu_defense.shiyu_defense_team_utils import (
    DefensePhaseTeamInfo,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.choose_predefined_team import ChoosePredefinedTeam
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.deploy import Deploy

# 多间模式房间名称
ROOM_NAMES = ['第一间', '第二间', '第三间']
MULTI_ROOM_NODES = [5]


class ShiyuDefenseApp(ZApplication):

    """式舆防卫战:终局防守战斗本(剧变节点,双周刷新奖励)。进入战斗、耗时较长。"""

    STATUS_ALL_FINISHED: ClassVar[str] = '所有节点都完成挑战'
    STATUS_NEXT_NODE: ClassVar[str] = '下一节点'
    STATUS_ROOM_COMPLETE: ClassVar[str] = '房间挑战完成'
    STATUS_ALL_ROOMS_COMPLETE: ClassVar[str] = '所有房间完成'

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx, app_id=shiyu_defense_const.APP_ID,
            op_name=shiyu_defense_const.APP_NAME,
        )

        self.config: ShiyuDefenseConfig = self.ctx.run_context.get_config(
            app_id=shiyu_defense_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: ShiyuDefenseRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=shiyu_defense_const.APP_ID,
        )

        self.current_node_idx: int = 0  # 当前挑战的节点下标 跟着游戏的1开始
        self.phase_team_list: list[DefensePhaseTeamInfo] = []  # 每个阶段使用的配队
        self.phase_idx: int = 0  # 当前阶段

        # 多间模式相关
        self.current_room_idx: int = 0
        self.room_teams: list[DefensePhaseTeamInfo] = []

    def handle_init(self):
        super().handle_init()
        self.current_node_idx = 0
        self._last_progress = None
        self._transport_sent = self._pad_go_sent = False
        self._critical_opening = self._discard_sent = self._discard_focused = False
        self._preparation_backs = 0
        self._critical_from_top = self._critical_at_end = False
        self._pad_card_steps = self._node_moves = self._team_moves = 0
        self._pad_card_seen = []
        self._pad_card_direction = 'dpad_down'
        self._pad_card_last_title = None
        self._awaiting_node = 0
        self._selector = None
        self._verified_squad = None
        self._resume_check = None
        self._resumed_squad = dry_run.resuming_squad('App_ShiyuDefense')
        self._continue_after_reward = False
        self._reward_opened = self._reward_claimed = self._reward_acknowledged = False

    @property
    def _gamepad(self):
        return getattr(self.ctx.controller, 'background_mode', False)

    @property
    def expected_info_popup(self):
        if getattr(self, '_resume_check', None) in ('详情', '返回'):
            return '关卡详情'
        return None

    @operation_node(name='传送', is_start_node=True)
    def tp(self) -> OperationRoundResult:
        if self._resumed_squad is not None:
            return self.round_success('接手双队防线')
        mission = None if self._gamepad else '剧变节点'
        op = TransportByCompendium(self.ctx, '作战', '式舆防卫战', mission)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='传送')
    @operation_node(name='核验剧变节点', node_max_retry_times=8, timeout_seconds=45)
    def open_critical(self) -> OperationRoundResult:
        if not self._gamepad:
            return self.round_success()
        result = shiyu.critical_card(self, self.last_screenshot)
        if result.is_fail:
            back = BackToNormalWorld(self.ctx).execute()
            if not back.success:
                return self.round_fail(f'{result.status}，返回大世界失败：{back.status}')
        return result

    @node_from(from_name='核验剧变节点')
    @operation_node(name='等待画面加载', node_max_retry_times=60, timeout_seconds=90)
    def wait_loading(self) -> OperationRoundResult:
        if self._gamepad:
            return shiyu.wait_nodes(self, self.last_screenshot)
        result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '前次行动最佳记录')
        if result.is_success:
            self.round_by_click_area('式舆防卫战', '前次-关闭')
            return self.round_wait(result.status, wait=2)

        # 判断是否已进入到主界面(“战报”文本出现)
        return self.round_by_find_area(self.last_screenshot, '式舆防卫战', '战报', retry_wait=1)

    @node_from(from_name='等待画面加载')
    @node_from(from_name='下一节点', status='重新核验进度')
    @node_from(from_name='多间-返回主界面', status='重新核验进度')
    @node_from(from_name='关闭奖励', status='继续挑战')
    @operation_node(name='选择节点', node_max_retry_times=20, timeout_seconds=45)
    def choose_node_idx(self) -> OperationRoundResult:
        if self._gamepad:
            progress = shiyu.node_progress(self, self.last_screenshot)
        else:
            area = self.ctx.screen_loader.get_area('式舆防卫战', '剧变节点进度')
            progress = shiyu.parse_progress(self.ctx.ocr.crop_and_run_ocr(self.last_screenshot, area.rect))
        previous = getattr(self, '_last_progress', None)
        self._last_progress = progress
        if progress is None:
            return self.round_retry('等待剧变节点进度', wait=.6)
        if previous != progress:
            return self.round_wait('复核剧变节点进度', wait=.5)
        current, total = progress
        if getattr(self, '_awaiting_node', 0):
            if current < self._awaiting_node:
                return self.round_retry('等待已挑战节点进度更新', wait=1)
            self.run_record.add_node_finished(self._awaiting_node)
            self._awaiting_node = 0
        limit = self.config.critical_max_node_idx
        if type(limit) is not int or limit < 1:
            return self.round_fail('式舆防卫战最大节点应为正整数')
        squad = getattr(self, '_resumed_squad', None)
        self._node_limit = min(limit, total, squad.node if squad else total)
        self._continue_after_reward = current < self._node_limit
        if not self._continue_after_reward:
            return self.round_success(self.STATUS_ALL_FINISHED)
        if self._gamepad and shiyu.reward_badge(self.last_screenshot):
            return self.round_success('有待领取奖励')
        self.current_node_idx = current + 1
        self.current_room_idx = self._team_moves = 0
        self.room_teams = []
        if self._gamepad:
            return shiyu.select_node(self, self.last_screenshot, self.current_node_idx, total)
        result = self.round_by_find_and_click_area(
            self.last_screenshot, '式舆防卫战', f'节点-{self.current_node_idx:02d}')
        if result.is_success:
            return self.round_success(result.status, wait=1)
        area = self.ctx.screen_loader.get_area('式舆防卫战', '节点区域')
        start_point = area.rect.center
        self.ctx.controller.drag_to(start=start_point, end=start_point + Point(-300, 0))
        return self.round_retry(result.status, wait=1)

    @node_from(from_name='选择节点')
    @operation_node(name='识别弱点并计算配队', node_max_retry_times=12, timeout_seconds=25)
    def check_weakness(self) -> OperationRoundResult:
        multi_room = self.current_node_idx in MULTI_ROOM_NODES
        if self._gamepad and multi_room:
            mode = shiyu.defense_mode(self, self.last_screenshot, self.current_node_idx)
            if mode is None:
                return self.round_retry('等待确认防线的挑战间数', wait=.7)
            multi_room = mode == '多间模式'
        automatic = any(t.for_critical for t in self.config.team_list)
        if multi_room:
            # 保留已有挑战的成绩，遇到重置确认框时不作确认。
            result = self.round_by_find_area(self.last_screenshot, '式舆防卫战-三间选择', '本期最佳总分')
            if not result.is_success:
                return self.round_retry('等待多间模式画面', wait=1)
            numbers = None if automatic else [
                self.config.critical_team_1, self.config.critical_team_2, self.config.critical_team_3,
            ]
            self.room_teams = shiyu_defense_team_utils.calc_teams_for_multi_room(
                self.ctx, self.last_screenshot, '式舆防卫战-三间选择', len(ROOM_NAMES), fixed_numbers=numbers
            )
            for idx, team in enumerate(self.room_teams):
                predefined_team = self.ctx.team_config.get_team_by_idx(team.team_idx)
                log.info('%s 弱点:%s 抗性:%s 配队:%s',
                         ROOM_NAMES[idx], [i.value for i in team.phase_weakness],
                         [i.value for i in team.phase_resistance],
                         predefined_team.name if predefined_team else '无')

            if len(self.room_teams) < len(ROOM_NAMES):
                return self.round_retry('请核对三间分数和互不冲突的预备编队', wait=1)
            empty = getattr(getattr(self, '_selector', None), 'empty_presets', set())
            for idx, team in enumerate(self.room_teams):
                if team.team_idx < 0:
                    continue
                if team.team_idx in empty:
                    return self.round_fail(f'三间挑战的{ROOM_NAMES[idx]}需要预备编队 {team.team_idx+1}，该编队为空')
                if self.ctx.team_config.get_team_by_idx(team.team_idx) is None:
                    return self.round_retry(f'{ROOM_NAMES[idx]}未找到编队', wait=1)
            self._room_moves = 0
            return self.round_success('多间模式')

        if not self._gamepad:
            result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '下一步')
            if not result.is_success:
                return self.round_retry('等待防线详情', wait=.6)
        if automatic:
            # 兼容已启用按属性自动配队的配置，避免悄悄换成默认编队。
            self.phase_team_list = shiyu_defense_team_utils.calc_teams(self.ctx, self.last_screenshot)
        else:
            numbers = [self.config.critical_team_1, self.config.critical_team_2]
            self.phase_team_list = shiyu_defense_team_utils.fixed_teams(self.ctx, numbers)
        if len(self.phase_team_list) != 2:
            return self.round_fail('请配置两支代理人互不重复的预备编队')
        targets = [t.team_idx for t in self.phase_team_list]
        if any(self.ctx.team_config.get_team_by_idx(i) is None for i in targets):
            return self.round_fail('找不到指定预备编队')
        if self._gamepad:
            self._selector = shiyu.DoublePresetSelector(self.ctx.team_config.team_list, targets)
            return shiyu.enter_preparation(self, self.last_screenshot, self.current_node_idx)
        return self.round_by_click_area('式舆防卫战', '角色头像', success_wait=1, retry_wait=1)

    @node_from(from_name='识别弱点并计算配队', status='角色头像')
    @operation_node(name='选择配队', node_max_retry_times=12, timeout_seconds=60)
    def choose_team(self) -> OperationRoundResult:
        if self._gamepad:
            result = self._selector.advance(self, self.last_screenshot)
            if (result.is_success and '出战' in dry_run.stop_before()
                    and not any(t.for_critical for t in self.config.team_list)):
                self._verified_squad = shiyu.capture_squad(self, self.last_screenshot)
            return result
        target_team_idx_list = [i.team_idx for i in self.phase_team_list]
        op = ChoosePredefinedTeam(self.ctx, target_team_idx_list)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='识别弱点并计算配队', success=False)
    @node_from(from_name='选择配队', success=False)
    @node_from(from_name='多间-等待预备编队', success=False)
    @operation_node(name='退出未生效的编队', node_max_retry_times=7, timeout_seconds=35)
    def cancel_preparation(self) -> OperationRoundResult:
        cause = self._previous_round_result.status or '式舆编队失败'
        if not self._gamepad:
            return self.round_fail(cause)
        result = shiyu.leave_preparation(self, self.last_screenshot)
        if result.is_success:
            back = BackToNormalWorld(self.ctx).execute()
            return self.round_fail(cause if back.success else f'{cause}，返回失败：{back.status}')
        if result.is_fail:
            return self.round_fail(f'{cause}，{result.status}')
        if result.status and not result.status.startswith(cause):
            result.status = f'{cause}，{result.status}'
        return result

    # ==================== 多间模式 ====================

    @node_from(from_name='识别弱点并计算配队', status='多间模式')
    @node_from(from_name='多间-战斗结束', status=STATUS_ROOM_COMPLETE)
    @operation_node(name='多间-选择房间', node_max_retry_times=15, timeout_seconds=35)
    def multi_room_select(self) -> OperationRoundResult:
        if len(self.room_teams) != len(ROOM_NAMES):
            return self.round_fail('未核验三间的编队与分数')
        idx = -1
        for i, team in enumerate(self.room_teams):
            if team.team_idx >= 0:
                idx = i
                break
        if idx < 0:
            if not self._gamepad:
                self.run_record.add_node_finished(self.current_node_idx)
            return self.round_success(ShiyuDefenseApp.STATUS_ALL_ROOMS_COMPLETE)
        self.current_room_idx = idx
        log.info('选择房间: %s', ROOM_NAMES[self.current_room_idx])
        if self._gamepad:
            score = shiyu_defense_team_utils.room_score(
                self.ctx, self.last_screenshot, '式舆防卫战-三间选择', ROOM_NAMES[idx])
            if score != 0:
                return self.round_retry(f'复核{ROOM_NAMES[idx]}待挑战状态', wait=.7)
            self._room_selector = shiyu.RoomPresetSelector(self.ctx.team_config.team_list, self.room_teams[idx].team_idx)
            return shiyu.select_room(self, self.last_screenshot, idx)
        return self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战-三间选择', f'前往{ROOM_NAMES[self.current_room_idx]}', success_wait=1, retry_wait=1)

    @node_from(from_name='多间-选择房间')
    @operation_node(name='多间-等待预备编队', node_max_retry_times=12, timeout_seconds=45)
    def multi_room_wait_prepare(self) -> OperationRoundResult:
        if self._gamepad:
            return self._room_selector.advance(self, self.last_screenshot)
        result = self.round_by_find_area(self.last_screenshot, '实战模拟室', '预备编队')
        if result.is_success:
            op = ChoosePredefinedTeam(self.ctx, [self.room_teams[self.current_room_idx].team_idx])
            chosen = op.execute()
            if not chosen.success:
                return self.round_by_op_result(chosen)
            return self.round_success('预备编队完成')
        self.round_by_find_and_click_area(self.last_screenshot, '实战模拟室', '下一步')
        return self.round_retry('等待预备编队', wait=1)

    @node_from(from_name='多间-等待预备编队', status='预备编队完成')
    @operation_node(name='多间-出战')
    def multi_room_deploy(self) -> OperationRoundResult:
        self._room_exit_sent = False
        return self.round_by_op_result(Deploy(self.ctx).execute())

    @node_from(from_name='多间-出战')
    @operation_node(name='多间-战斗')
    def multi_room_battle(self) -> OperationRoundResult:
        op = ShiyuDefenseBattle(self.ctx, self.room_teams[self.current_room_idx].team_idx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='多间-战斗')
    @operation_node(name='多间-战斗结束', node_max_retry_times=30, timeout_seconds=60)
    def multi_room_exit(self) -> OperationRoundResult:
        if not self._room_exit_sent:
            if self._gamepad:
                if not shiyu.room_result(self, self.last_screenshot):
                    return self.round_retry('等待房间结算结果', wait=1)
                if not pad(self.ctx, 'b'):
                    return self.round_fail('退出房间结算失败')
            else:
                result = self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '战斗结束-退出')
                if not result.is_success:
                    return self.round_retry(result.status, wait=1)
            self._room_exit_sent = True
            return self.round_wait('等待房间成绩更新', wait=3)
        template = '式舆防卫战-三间选择'
        if not self.round_by_find_area(self.last_screenshot, template, '本期最佳总分').is_success:
            return self.round_retry('等待多间模式画面', wait=1)
        room = ROOM_NAMES[self.current_room_idx]
        score = shiyu_defense_team_utils.room_score(self.ctx, self.last_screenshot, template, room)
        if not score:
            return self.round_retry(f'等待{room}成绩', wait=1)
        self.room_teams[self.current_room_idx].team_idx = -1
        self._room_moves = 0
        return self.round_success(self.STATUS_ROOM_COMPLETE)

    @node_from(from_name='多间-选择房间', status=STATUS_ALL_ROOMS_COMPLETE)
    @operation_node(name='多间-返回主界面', node_max_retry_times=10, timeout_seconds=30)
    def multi_room_back(self) -> OperationRoundResult:
        if self._gamepad:
            if not shiyu.room_layout(ocr_rows(self, self.last_screenshot)):
                return self.round_retry('等待三间成绩页', wait=.7)
            if not pad(self.ctx, 'b'):
                return self.round_fail('退出三间成绩页失败')
            self._awaiting_node = self.current_node_idx
            self._last_progress = None
            return self.round_success('重新核验进度', wait=1)
        return self.round_by_goto_screen(screen_name='式舆防卫战')

    # ==================== 普通节点 ====================

    @node_from(from_name='传送', status='接手双队防线')
    @operation_node(name='复核当前防线', node_max_retry_times=6, timeout_seconds=25)
    def resume_formation(self) -> OperationRoundResult:
        squad = self._resumed_squad
        presets = (self.config.critical_team_1, self.config.critical_team_2)
        limit = self.config.critical_max_node_idx
        if (not self._gamepad or not isinstance(squad, shiyu.DefenseSquad) or squad.expired
                or self.ctx.current_instance_idx != squad.instance or presets != squad.presets
                or any(t.for_critical for t in self.config.team_list)
                or type(limit) is not int or not 1 <= squad.node <= min(limit, 5)):
            return self.round_fail('式舆防线或编队配置已变更，请重新核验')
        self.phase_team_list = shiyu_defense_team_utils.fixed_teams(self.ctx, list(presets))
        if len(self.phase_team_list) != 2:
            return self.round_fail('未找到两支独立编队')
        self.current_node_idx = squad.node
        result = shiyu.resume_squad(self, self.last_screenshot, squad)
        if result.is_success:
            self._resume_check = None
            self._verified_squad = squad
        return result

    @node_from(from_name='复核当前防线')
    @node_from(from_name='选择配队')
    @operation_node(name='出战', node_max_retry_times=6, timeout_seconds=45)
    def deploy(self) -> OperationRoundResult:
        squad = getattr(self, '_resumed_squad', None)
        if squad and (not self._gamepad or self._verified_squad is not squad):
            return self.round_fail('式舆出战断点核验失效')
        if self._gamepad and not shiyu.ready_for_deploy(self, self.last_screenshot, squad):
            return self.round_retry('出战前复核两队共六人', wait=.6)
        self.phase_idx = 0
        return self.round_by_op_result(Deploy(self.ctx).execute())

    @node_from(from_name='出战')
    @operation_node(name='自动战斗')
    def shiyu_battle(self) -> OperationRoundResult:
        expect_portal = self.phase_idx + 1 < len(self.phase_team_list)
        team = self.phase_team_list[self.phase_idx]
        op = ShiyuDefenseBattle(self.ctx, team.team_idx, expect_portal=expect_portal)
        result = op.execute()
        if not result.success:
            return self.round_by_op_result(result)
        if expect_portal:
            if result.status != ShiyuDefenseBattle.STATUS_TO_NEXT_PHASE:
                return self.round_fail('第一队未核验换队传送')
            self.phase_idx += 1
            return self.round_wait('已进入第二队防线')
        if result.status not in ('战斗结束-退出', '普通战斗-完成'):
            return self.round_fail('第二队未核验挑战结果')
        return self.round_success(self.STATUS_NEXT_NODE)

    @node_from(from_name='自动战斗', status=STATUS_NEXT_NODE)
    @node_notify(when=NotifyTiming.PREVIOUS_DONE, detail=True)
    @operation_node(name='下一节点', node_max_retry_times=15, timeout_seconds=40)
    def to_next_node(self) -> OperationRoundResult:
        # 两队结算后回到列表，在新的画面复核节点进度，再记录完成和决定下一步。
        if self._gamepad:
            if not shiyu.cleared(self, self.last_screenshot):
                return self.round_retry('等待确认消灭所有敌人', wait=.7)
            if not pad(self.ctx, 'b'):
                return self.round_fail('退出挑战结果失败')
        else:
            result = self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '战斗结束-退出')
            if not result.is_success:
                return self.round_retry(result.status, wait=1)
        self._awaiting_node = self.current_node_idx
        self._last_progress = None
        self._node_moves = 0
        return self.round_success('重新核验进度', wait=3)

    @node_from(from_name='选择节点', status='有待领取奖励')
    @node_from(from_name='选择节点', status=STATUS_ALL_FINISHED)
    @node_from(from_name='多间-返回主界面')
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='领取奖励', node_max_retry_times=15, timeout_seconds=35)
    def claim_reward(self) -> OperationRoundResult:
        if self._gamepad:
            return shiyu.claim_reward(self, self.last_screenshot)
        result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '领取奖励-界面')
        if result.is_success:
            result = self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '全部领取')
            return self.round_success('全部领取' if result.is_success else '未见全部领取', wait=1)
        if not self._reward_opened and self.round_by_find_area(self.last_screenshot, '式舆防卫战', '战报').is_success:
            self._reward_opened = self.round_by_click_area('式舆防卫战', '奖励入口').is_success
        return self.round_retry('等候奖励画面', wait=.75)

    @node_from(from_name='领取奖励')
    @operation_node(name='关闭奖励', node_max_retry_times=15, timeout_seconds=30)
    def close_reward(self) -> OperationRoundResult:
        if self._gamepad:
            if (shiyu.node_progress(self, self.last_screenshot) is None
                    or shiyu.reward_badge(self.last_screenshot)):
                return self.round_retry('核验剧变节点奖励标记已消失', wait=.75)
            self._reward_opened = self._reward_claimed = self._reward_acknowledged = False
            self._last_progress = None
            return self.round_success('继续挑战' if self._continue_after_reward else '已确认奖励状态')
        # 判断是否已回到主界面(“战报”出现)
        result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '战报')
        if result.is_success:
            return self.round_success(result.status)

        result = self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '领取奖励-确认')
        if result.is_success:
            return self.round_wait(result.status, wait=0.5)

        if self.round_by_find_area(self.last_screenshot, '式舆防卫战', '领取奖励-界面').is_success:
            self.round_by_click_area('式舆防卫战', '领取奖励-关闭')
        return self.round_retry('等待奖励页关闭', wait=1)

    @node_from(from_name='关闭奖励')
    @operation_node(name='结束后返回')
    def back_after_all(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()

    app = ShiyuDefenseApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
