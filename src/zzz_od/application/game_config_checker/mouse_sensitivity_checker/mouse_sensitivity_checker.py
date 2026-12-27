# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/game_config_checker/mouse_sensitivity_checker/mouse_sensitivity_checker.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time

import numpy as np

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.cal_utils import angle_delta
from onedragon.utils.log_utils import log
from zzz_od.application.game_config_checker.mouse_sensitivity_checker import (
    mouse_sensitivity_checker_const,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport


class MouseSensitivityChecker(ZApplication):

    """鼠标灵敏度检测:校准工具,自动测算游戏内鼠标灵敏度。非玩法。"""

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=mouse_sensitivity_checker_const.APP_ID,
            op_name=mouse_sensitivity_checker_const.APP_NAME,
        )

        self.turn_distance: int = 500  # 鼠标模式：转向时鼠标移动的距离
        self.gamepad_test_duration: float = 0.3  # 手柄模式：右摇杆推动时长（秒）
        self.angle_check_times: int = 0
        self.last_angle: float = 0
        self.angle_diff_list: list[float] = []

    @property
    def _is_gamepad_mode(self) -> bool:
        return self.ctx.controller.background_mode

    @operation_node(name='返回大世界')
    def back_at_first(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='返回大世界')
    @operation_node(name='传送')
    def transport(self) -> OperationRoundResult:
        op = Transport(self.ctx, '录像店', '房间')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='传送')
    @operation_node(name='转向检测', is_start_node=False)
    def check(self) -> OperationRoundResult:
        if self._is_gamepad_mode and self.ctx.game_config.turn_dx == 0:
            return self.round_fail(status='手柄灵敏度检测需先完成鼠标灵敏度检测 (turn_dx)')

        mini_map = self.ctx.world_patrol_service.cut_mini_map(self.last_screenshot)
        angle = getattr(mini_map, 'view_angle', None)
        if angle is None or not np.isfinite(angle):
            return self.round_fail(status='识别朝向失败')
        log.info(f'当前识别朝向 {angle:.2f}')

        if self.angle_check_times > 0:
            angle_diff = angle_delta(self.last_angle, angle)
            log.info(f'本次角度偏移 {angle_diff:.2f}')
            self.angle_diff_list.append(angle_diff)

        self.angle_check_times += 1
        if self.angle_check_times >= 10:
            return self.round_success()

        self.last_angle = angle

        if self._is_gamepad_mode:
            if self._gamepad_turn_test() is False:
                return self.round_fail(status='手柄转向中断，保留原灵敏度')
        else:
            self.ctx.controller.turn_by_distance(self.turn_distance)

        return self.round_wait(status='转向继续下一轮识别', wait=2)

    def _gamepad_turn_test(self) -> bool:
        """直接推右摇杆固定时长，用于校准 gamepad_turn_speed。"""
        return self.ctx.controller.btn_controller.turn_right_stick(1.0, 0, self.gamepad_test_duration)

    @node_from(from_name='转向检测')
    @operation_node(name='结果统计')
    def calculate(self) -> OperationRoundResult:
        # 共转动九次。跨过正北、漏帧或转向被打断时，异常值不应覆盖有效校准。
        samples = np.asarray(self.angle_diff_list, dtype=float)
        if samples.size < 6 or not np.isfinite(samples).all():
            return self.round_fail(status='有效转向样本不足，保留原灵敏度')
        median = float(np.median(samples))
        consistent = samples[np.abs(samples - median) <= max(2., abs(median) * .25)]
        if abs(median) < 1 or len(consistent) < 6:
            return self.round_fail(status='转向样本不稳定，保留原灵敏度')
        mean_diff = float(np.mean(consistent))

        if self._is_gamepad_mode:
            # gamepad_turn_speed = |turn_dx| * |mean_angle_diff| / test_duration
            turn_dx = self.ctx.game_config.turn_dx
            speed = abs(turn_dx * mean_diff) / self.gamepad_test_duration
            self.ctx.game_config.gamepad_turn_speed = speed
            log.info(f'手柄转速 gamepad_turn_speed={speed:.2f} (turn_dx={turn_dx:.4f}, '
                     f'平均角度差={mean_diff:.2f}°, 测试时长={self.gamepad_test_duration}s)')
        else:
            dx = self.turn_distance / mean_diff
            self.ctx.game_config.turn_dx = dx
            log.info(f'转向系数 turn_dx={dx:.6f}')

        return self.round_success('完成检测')


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    app = MouseSensitivityChecker(ctx)
    app.execute()


def __debug_turn_dx():
    ctx = ZContext()
    ctx.init_by_config()
    for _ in range(10):
        _, screen = ctx.controller.screenshot()
        mini_map = ctx.world_patrol_service.cut_mini_map(screen)
        angle = mini_map.view_angle
        print(angle)
        ctx.controller.turn_by_angle_diff(45)
        time.sleep(2)


if __name__ == '__main__':
    # __debug()
    __debug_turn_dx()
