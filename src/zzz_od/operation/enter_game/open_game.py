# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/operation/enter_game/open_game.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import subprocess
import sys

from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from src.runtime.game_launch import GAME_REQUIRED, launch_game, task_allows_game_launch
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.enter_game.auto_hdr import DisableAutoHDR, EnableAutoHDR


class OpenGame(Operation):

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx
        Operation.__init__(self, ctx, op_name=gt('打开游戏'),
                           need_check_game_win=False)

    @operation_node(name='打开游戏', is_start_node=True, screenshot_before_round=False)
    def open_game(self) -> OperationRoundResult:
        """禁用自动 HDR + 启动游戏 exe。"""
        self._already_open = False
        if self.ctx.controller is not None and self.ctx.controller.is_game_window_ready:
            # Reached from an app whose open window is still on the title screen: never start a second copy.
            self._already_open = True
            return self.round_success('游戏已打开')
        if not task_allows_game_launch():
            return self.round_fail(GAME_REQUIRED)
        if self.ctx.game_account_config.game_path == '':
            return self.round_fail('未配置游戏路径，请前往 [ 账户管理 ] -> [ 游戏路径 ] 手动设置')
        full_path = self.ctx.game_account_config.game_path
        log.info('尝试自动启动游戏 路径为 %s', full_path)
        arguments = ''
        if self.ctx.game_config.launch_argument:
            screen_size = self.ctx.game_config.screen_size
            screen_width = screen_size.split('x')[0]
            screen_height = screen_size.split('x')[1]
            full_screen = self.ctx.game_config.full_screen
            popup_window = "-popupwindow" if self.ctx.game_config.popup_window else ""
            monitor = self.ctx.game_config.monitor
            arguments = (f'{self.ctx.game_config.launch_argument_advance}'
                         f' -screen-width {screen_width} -screen-height {screen_height}'
                         f' -screen-fullscreen {full_screen} {popup_window} -monitor {monitor}')
        # 保留原启动器退出后游戏继续运行的行为。
        flags = 0 if getattr(sys, 'frozen', False) else subprocess.CREATE_BREAKAWAY_FROM_JOB
        hdr = DisableAutoHDR(self.ctx).execute()
        try:
            launch_game(full_path, arguments, creationflags=flags)
        except (OSError, ValueError) as error:
            if hdr.success:
                EnableAutoHDR(self.ctx).enable_auto_hdr()
            return self.round_fail(f'启动游戏失败，{error}')

        return self.round_success(wait=5)

    @node_from(from_name='打开游戏')
    @operation_node(name='等待游戏打开', node_max_retry_times=60, screenshot_before_round=False)
    def wait_game(self) -> OperationRoundResult:
        """等待游戏窗口就绪，前台模式才激活窗口。"""
        self.ctx.controller.init_game_win()
        if self.ctx.controller.is_game_window_ready:
            if not self.ctx.controller.is_background_input:
                self.ctx.controller.active_window()
            if not getattr(self, '_already_open', False):  # HDR was only disabled for a real launch.
                hdr_op = EnableAutoHDR(self.ctx)
                hdr_op.execute()
            return self.round_success()
        else:
            return self.round_retry(wait=1)
