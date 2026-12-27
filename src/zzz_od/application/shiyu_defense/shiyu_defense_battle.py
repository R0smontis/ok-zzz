# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/shiyu_defense/shiyu_defense_battle.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from typing import ClassVar

from cv2.typing import MatLike

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from src.controls.gamepad import press as pad
from src.navigation import shiyu
from src.navigation.common import bump
from src.runtime import stage_watchdog
from zzz_od.auto_battle import auto_battle_utils
from zzz_od.auto_battle.battle_presence import find_boss_health_bar, has_chain_timer
from zzz_od.config.team_config import PredefinedTeamInfo
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class ShiyuDefenseBattle(ZOperation):

    STATUS_NEED_SPECIAL_MOVE: ClassVar[str] = '需要移动'
    STATUS_NO_NEED_SPECIAL_MOVE: ClassVar[str] = '不需要移动'
    STATUS_FAIL_TO_MOVE: ClassVar[str] = '移动失败'
    STATUS_BATTLE_TIMEOUT: ClassVar[str] = '战斗超时'
    STATUS_TO_NEXT_PHASE: ClassVar[str] = '下一阶段'

    def __init__(self, ctx: ZContext, predefined_team_idx: int, expect_portal: bool = False):
        """
        确定进入战斗后调用
        无论胜利失败 最后画面会在
        - 战斗胜利 - 下一层的战斗开始画面
        - 战斗胜利 - 结算画面
        - 失败 - 选择节点画面 左上角有街区2字
        @param ctx: 上下文
        @param predefined_team_idx: 预备编队的下标
        """
        ZOperation.__init__(
            self, ctx,
            op_name=f"{gt('式舆防卫战', 'game')} {gt('自动战斗')}"
        )

        self.team_config: PredefinedTeamInfo = self.ctx.team_config.get_team_by_idx(predefined_team_idx)
        self.expect_portal = expect_portal
        self._portal_sent = False
        self._leaving_nodes = False
        self._portal_turns = 0
        self._portal_steps = 0
        self.distance_pos: Rect | None = None  # 显示距离的区域
        self.move_times: int = 0  # 移动次数
        self.battle_fail: str | None = None  # 战斗失败的原因
        self.find_interact_btn_times: int = 0  # 发现交互按钮的次数
        self.no_countdown_start_time: float | None = None  # 连续没有倒计时的开始时间戳

    @operation_node(name='加载自动战斗指令', is_start_node=True)
    def load_auto_op(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.init_auto_op(
            sub_dir='auto_battle',
            op_name=self.ctx.battle_assistant_config.auto_battle_config if self.team_config is None else self.team_config.auto_battle,
        )
        return self.round_success()

    @node_from(from_name='加载自动战斗指令')
    @operation_node(name='等待战斗画面加载', node_max_retry_times=60, timeout_seconds=90)
    def wait_battle_screen(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if shiyu.countdown_visible(self.last_screenshot) or shiyu.marker(self, self.last_screenshot):
                return self.round_success('已进入防线')
            return self.round_retry('等待防线路标或倒计时', wait=.7)
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击', retry_wait_round=1)
        return result

    @node_from(from_name='等待战斗画面加载')
    @operation_node(name='向前移动准备战斗', timeout_seconds=45)
    def start_move(self):
        # 在移动阶段也检测倒计时，一旦检测到倒计时就停止移动开始战斗
        if self.check_shiyu_countdown(self.last_screenshot):
            self.ctx.auto_battle_context.start_auto_battle()
            self.move_times = 0
            return self.round_success()
        if getattr(self.ctx.controller, 'background_mode', False):
            target = shiyu.marker(self, self.last_screenshot)
            if target is None:
                return self.round_wait('等待防线开始', wait=.35)
            if bump(self, 'move_times', 12):
                return self.round_fail(self.STATUS_FAIL_TO_MOVE)
            return self._approach_marker(*target, entering=True)
        self.check_distance(self.last_screenshot)

        if self.distance_pos is None:
            if self.ctx.auto_battle_context.without_distance_times >= 10:
                self.ctx.auto_battle_context.start_auto_battle()
                self.move_times = 0
                return self.round_success()
            else:
                return self.round_wait(wait=0.02)

        if self.move_times >= 20:
            # 移动比较久也没到 就自动退出了
            self.battle_fail = ShiyuDefenseBattle.STATUS_FAIL_TO_MOVE
            return self.round_fail(ShiyuDefenseBattle.STATUS_FAIL_TO_MOVE)

        pos = self.distance_pos.center
        if pos.x < 900:
            self.ctx.controller.turn_by_distance(-50)
            return self.round_wait(wait=0.5)
        elif pos.x > 1100:
            self.ctx.controller.turn_by_distance(+50)
            return self.round_wait(wait=0.5)
        else:
            press_time = self.ctx.auto_battle_context.last_check_distance / 7.2  # 朱鸢测出来的速度
            # 有可能识别错距离 设置一个最大的移动时间
            press_time = min(press_time, 4)
            self.ctx.controller.move_w(press=True, press_time=press_time, release=True)
            self.move_times += 1
            return self.round_wait(wait=0.5)

    @node_from(from_name='向前移动准备战斗')
    @node_from(from_name='战斗后移动', status='返回战斗')
    @operation_node(name='自动战斗', timeout_seconds=600, mute=True)
    def auto_battle(self) -> OperationRoundResult:
        gamepad = getattr(getattr(self.ctx, 'controller', None), 'background_mode', False)
        result = self.ctx.auto_battle_context.last_check_end_result
        if result is not None:
            self.ctx.auto_battle_context.stop_auto_battle()
            if result == '普通战斗-撤退':
                if gamepad and shiyu.retreat_available(self, self.last_screenshot):
                    return self.round_success('战斗结束-撤退')
                return self.round_fail(result)
            if result not in ('战斗结束-撤退', '普通战斗-完成', '战斗结束-退出'):
                return self.round_fail('式舆战斗结果未核验')
            return self.round_success(status=result)

        in_battle = self.ctx.auto_battle_context.check_battle_state(
            self.last_screenshot, self.last_screenshot_time,
            check_battle_end_normal_result=True,
            check_battle_end_defense_result=True,
        )
        # 连携会隐藏右上角倒计时，保留战斗引擎继续选人，跳过路标搜索。
        if gamepad and not in_battle and has_chain_timer(self.last_screenshot):
            self.no_countdown_start_time = None
            return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)
        if (gamepad and self.expect_portal and shiyu.portal_available(self.last_screenshot)
                and not self._combat_hud_visible(self.last_screenshot)):
            self.ctx.auto_battle_context.stop_auto_battle()
            return self.round_success(status=self.STATUS_NEED_SPECIAL_MOVE)

        if in_battle:
            # 在战斗中检测倒计时状态
            current_time = self.last_screenshot_time

            # 每1秒检测一次倒计时
            if not hasattr(self, '_last_countdown_check_time'):
                self._last_countdown_check_time = 0

            if current_time - self._last_countdown_check_time < 1:
                # 还没到检测间隔
                return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

            # 执行倒计时检测
            self._last_countdown_check_time = current_time
            if (self._combat_hud_visible(self.last_screenshot) if gamepad
                    else self.check_shiyu_countdown(self.last_screenshot)):
                monitor = stage_watchdog.active
                if monitor is not None:
                    seconds = shiyu.countdown_seconds(self.last_screenshot)
                    if seconds is not None:
                        monitor.countdown(self, seconds)
                # 有倒计时，重置连续时间记录
                self.no_countdown_start_time = None
            else:
                # 没有倒计时
                if self.no_countdown_start_time is None:
                    # 第一次检测到没有倒计时，记录连续期间的开始时间
                    self.no_countdown_start_time = current_time
                else:
                    # 已经在连续没有倒计时的期间，检查从开始到现在的时间差
                    time_diff = current_time - self.no_countdown_start_time

                    # 连续5秒没有倒计时才认定战斗结束
                    if time_diff >= 5.0:
                        self.no_countdown_start_time = None
                        if gamepad and not self.expect_portal:
                            return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)
                        self.ctx.auto_battle_context.stop_auto_battle()
                        return self.round_success(status=ShiyuDefenseBattle.STATUS_NEED_SPECIAL_MOVE)
        else:
            # 不在战斗画面，重置连续没有倒计时的时间记录
            self.no_countdown_start_time = None
            if gamepad:
                if self.last_screenshot_time - getattr(self, '_summary_check', 0) >= 1:
                    self._summary_check = self.last_screenshot_time
                    if self._combat_hud_visible(self.last_screenshot):
                        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)
                    if shiyu.retreat_available(self, self.last_screenshot):
                        self.ctx.auto_battle_context.stop_auto_battle()
                        return self.round_success('战斗结束-撤退')
                    if self.expect_portal and shiyu.marker(self, self.last_screenshot):
                        self.ctx.auto_battle_context.stop_auto_battle()
                        return self.round_success(self.STATUS_NEED_SPECIAL_MOVE)
                    if shiyu.cleared(self, self.last_screenshot):
                        self.ctx.auto_battle_context.stop_auto_battle()
                        return self.round_success('战斗结束-退出')
                return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)
            result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
            if result.is_success:
                self.find_interact_btn_times += 1
            else:
                self.find_interact_btn_times = 0

            if self.find_interact_btn_times >= 10:
                self.ctx.auto_battle_context.stop_auto_battle()
                return self.round_success(status=ShiyuDefenseBattle.STATUS_NEED_SPECIAL_MOVE)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='自动战斗', status=STATUS_NEED_SPECIAL_MOVE)
    @operation_node(name='战斗后移动', node_max_retry_times=8, timeout_seconds=75)
    def move_after_battle(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            return self._approach_portal()
        # 在战斗后移动阶段也检测倒计时，如果检测到倒计时则返回战斗中
        if self.check_shiyu_countdown(self.last_screenshot):
            # 重新启动自动战斗
            self.ctx.auto_battle_context.start_auto_battle()
            # 重置移动次数和连续无倒计时记录
            self.move_times = 0
            self.no_countdown_start_time = None
            return self.round_success(status='返回战斗')

        result1 = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
        if result1.is_success:
            self._portal_sent = True
            self.ctx.controller.interact(press=True, press_time=0.2, release=True)
            return self.round_wait(result1.status, wait=0.5)

        result2 = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击')
        if not result2.is_success:
            if self.expect_portal and getattr(self, '_portal_sent', False):
                return self.round_success(self.STATUS_TO_NEXT_PHASE)
            return self.round_retry('等待交互提示或战斗结果', wait=.6)
        auto_battle_utils.switch_to_best_agent_for_moving(self.ctx)  # 移动前切换到最佳角色

        # 多层检测机制 - 统一的转向和前进逻辑
        target_pos = None
        move_distance = None

        # 第1层：检测距离
        self.check_distance(self.last_screenshot)
        if self.distance_pos is not None:
            target_pos = self.distance_pos.center
            move_distance = self.ctx.auto_battle_context.last_check_distance

        # 第2层：检测传送点
        if target_pos is None:
            teleport_rect = self.check_teleport_point(self.last_screenshot)
            if teleport_rect is not None:
                target_pos = teleport_rect.center
                move_distance = 5.0  # 传送点固定移动5米

        # 第3层：盲动转向
        if target_pos is None:
            if not hasattr(self, '_blind_turn_direction'):
                self._blind_turn_direction = 1  # 1=右转，-1=左转

            self.ctx.controller.turn_by_distance(self._blind_turn_direction * 200)  # 统一使用200像素
            return self.round_wait(wait=0.5)

        # 统一的转向和前进逻辑
        screen_center_x = self.ctx.project_config.screen_standard_width // 2
        target_x = target_pos.x
        deviation = target_x - screen_center_x

        if abs(deviation) > 50:  # 偏差大于50像素需要转向
            self.ctx.controller.turn_by_distance(50 if deviation > 0 else -50)
        else:
            # 目标在屏幕中心，前进
            if move_distance is not None:
                press_time = move_distance / 7.2  # 朱鸢测出来的速度
                if press_time > 1:  # 不要移动太久
                    press_time = 1

                self.ctx.controller.move_w(press=True, press_time=press_time, release=True)
                self.move_times += 1

        if self.move_times >= 60:
            self.battle_fail = ShiyuDefenseBattle.STATUS_FAIL_TO_MOVE
            return self.round_fail(ShiyuDefenseBattle.STATUS_FAIL_TO_MOVE)

        return self.round_wait(wait=0.5)

    def _approach_marker(self, x: int, distance: float, entering: bool = False):
        # 门前数字在路标右侧。目标在画面外时，边缘提示的位置不能用于估算大角度转身。
        deviation = x - (960 if entering else 1005)
        if abs(deviation) > (75 if entering else 120):
            duration = (min(.60, abs(deviation) / (1500 if distance < 6 else 700)) if entering
                        else min(.22, max(.055, abs(deviation) / 2450)))
            if not pad(self.ctx, 'rs_right' if deviation > 0 else 'rs_left', duration):
                return self.round_fail(self.STATUS_FAIL_TO_MOVE)
            return self.round_wait('向路标转身', wait=.35)
        # 初始位置至开战约 25m，门前分段移动，避免越过传送范围。
        duration = min(3.5 if entering else 1.15, distance / 7.2)
        self.ctx.controller.move_w(press=True, press_time=duration, release=True)
        return self.round_wait(f'接近路标 {distance:.1f}m', wait=.45)

    @staticmethod
    def _combat_hud_visible(screen):
        # 计时被遮挡时保留战斗输入。只有读出的数字才可用于刷新进度。
        return shiyu.countdown_visible(screen) or find_boss_health_bar(screen) is not None

    def _approach_portal(self):
        screen = self.last_screenshot
        if self._portal_sent:
            target = shiyu.marker(self, screen)
            if (target is not None and target[1] > 12) or shiyu.countdown_visible(screen):
                return self.round_success(self.STATUS_TO_NEXT_PHASE)
            return self.round_wait('等待第二队进场', wait=.6)
        if self._combat_hud_visible(screen) or has_chain_timer(screen):
            self.ctx.auto_battle_context.start_auto_battle()
            self.no_countdown_start_time = None
            return self.round_success('返回战斗')
        if shiyu.portal_available(screen):
            if not pad(self.ctx, 'a'):
                return self.round_fail('传送交互失败')
            self._portal_sent = True
            return self.round_wait('进入第二队防线', wait=1)
        if bump(self, '_portal_steps', 32):
            return self.round_fail('未到达式舆传送点')
        target = shiyu.marker(self, screen)
        if target is not None:
            self._portal_turns = 0
            return self._approach_marker(*target)
        if not self.ctx.auto_battle_context.is_normal_attack_btn_available(screen):
            return self.round_wait('等待防线场景恢复', wait=.6)
        x = shiyu.distant_portal_x(screen)
        if x is not None:
            self._portal_turns = 0
            return self._approach_marker(x+45, 3.6)
        x = shiyu.nearby_portal_x(screen)
        if x is not None:
            # 近处数字可能只读到 om，路标圆点位于数字左侧约 65px。
            return self._approach_marker(x+65, 3.6)
        if bump(self, '_portal_turns', 12):
            return self.round_fail('未找到式舆传送点')
        if not pad(self.ctx, 'rs_right', .19):
            return self.round_fail(self.STATUS_FAIL_TO_MOVE)
        return self.round_wait('查找式舆传送点', wait=.4)

    def check_distance(self, screen: MatLike) -> None:
        mr = self.ctx.auto_battle_context.check_battle_distance(screen)

        if mr is None:
            self.distance_pos = None
        else:
            self.distance_pos = mr.rect

    def check_shiyu_countdown(self, screen: MatLike) -> bool:
        """
        检查防卫战倒计时状态
        :param screen: 屏幕截图
        :return: True表示有倒计时（战斗继续），False表示没有倒计时（战斗结束）
        """
        if getattr(self.ctx.controller, 'background_mode', False):
            return shiyu.countdown_visible(screen)
        try:
            # 检测普通倒计时
            result1 = self.ctx.cv_service.run_pipeline('防卫战倒计时', screen, timeout=1.0)
            has_countdown1 = result1 is not None and result1.is_success and len(result1.contours) == 4

            # 检测精英倒计时
            result2 = self.ctx.cv_service.run_pipeline('防卫战倒计时-精英', screen, timeout=1.0)
            has_countdown2 = result2 is not None and result2.is_success and len(result2.contours) == 4

            # 只要有一个倒计时被检测到，就认为有倒计时
            return has_countdown1 or has_countdown2

        except Exception:
            return False

    def check_teleport_point(self, screen: MatLike) -> Rect | None:
        """
        检测防卫战空洞传送点
        :param screen: 屏幕截图
        :return: 传送点的矩形区域，找不到返回None
        """
        try:
            result = self.ctx.cv_service.run_pipeline('防卫战空洞传送点', screen, timeout=1.0)

            if result is None or not result.is_success:
                return None

            rect_pairs = result.get_absolute_rect_pairs()

            if len(rect_pairs) > 0:
                max_pair = max(rect_pairs, key=lambda pair: len(pair[0]))
                _, (x1, y1, x2, y2) = max_pair
                return Rect(x1, y1, x2, y2)
            else:
                return None

        except Exception:
            return None

    @node_from(from_name='自动战斗', success=False, status=Operation.STATUS_TIMEOUT)
    @operation_node(name='战斗超时')
    def battle_timeout(self) -> OperationRoundResult:
        self.battle_fail = ShiyuDefenseBattle.STATUS_BATTLE_TIMEOUT
        return self.round_success()

    @node_from(from_name='向前移动准备战斗', success=False, status=STATUS_FAIL_TO_MOVE)
    @node_from(from_name='战斗超时')
    @node_from(from_name='战斗后移动', success=False)
    @operation_node(name='主动退出')
    def voluntary_exit(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.stop_auto_battle()
        if getattr(self.ctx.controller, 'background_mode', False):
            reason = getattr(getattr(self, '_previous_round_result', None), 'status', None)
            return self.round_fail(self.battle_fail or reason or self.STATUS_FAIL_TO_MOVE)
        result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '退出战斗')
        if result.is_success:
            return self.round_success(wait=0.5)  # 稍微等一下让按钮可按

        return self.round_by_click_area('战斗画面', '菜单',
                                        success_wait=1, retry_wait=1)

    @node_from(from_name='主动退出')
    @operation_node(name='点击退出')
    def click_exit(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '退出战斗',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击退出')
    @operation_node(name='点击退出确认')
    def click_exit_confirm(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-战斗', '退出战斗-确认',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='自动战斗', status='战斗结束-撤退')
    @operation_node(name='战斗失败撤退')
    def battle_fail_exit(self) -> OperationRoundResult:
        self.battle_fail = '战斗结束-撤退'
        if getattr(self.ctx.controller, 'background_mode', False):
            if not shiyu.retreat_available(self, self.last_screenshot):
                return self.round_retry(f'{self.battle_fail}，等待重播页撤退键', wait=.7)
            if not pad(self.ctx, 'b'):
                return self.round_fail(f'{self.battle_fail}，撤退按键失败')
            return self.round_success('已选择撤退', wait=1)
        return self.round_by_find_and_click_area(self.last_screenshot, '式舆防卫战', '战斗结束-撤退',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击退出确认')
    @node_from(from_name='战斗失败撤退')
    @operation_node(name='等待退出', node_max_retry_times=60)
    def wait_exit(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if getattr(self, '_leaving_nodes', False):
                if self.check_and_update_current_screen() in ('大世界-普通', '大世界-勘域'):
                    return self.round_fail(self.battle_fail)
                return self.round_retry(f'{self.battle_fail}，等待返回大世界', wait=.7)
            if not shiyu.nodes_exit_available(self, self.last_screenshot):
                return self.round_retry(f'{self.battle_fail}，核验撤退后的剧变节点', wait=.7)
            if not pad(self.ctx, 'b'):
                return self.round_fail(f'{self.battle_fail}，退出剧变节点失败')
            self._leaving_nodes = True
            return self.round_wait('退出剧变节点', wait=1)
        result = self.round_by_find_area(self.last_screenshot, '式舆防卫战', '战报')

        if result.is_success:
            return self.round_fail(self.battle_fail or '已退出式舆防卫战')

        return self.round_retry(result.status, wait=1)

    def handle_pause(self, e=None):
        self.ctx.auto_battle_context.stop_auto_battle()

    def handle_resume(self, e=None):
        if self.current_node.node is not None and self.current_node.node.cn == '自动战斗':
            self.ctx.auto_battle_context.resume_auto_battle()
