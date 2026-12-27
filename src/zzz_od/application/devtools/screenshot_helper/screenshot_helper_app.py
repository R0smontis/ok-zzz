# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/devtools/screenshot_helper/screenshot_helper_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import math
import time
from collections import deque

from onedragon.base.operation.application import application_const
from onedragon.base.operation.context_event_bus import ContextEventItem
from onedragon.base.operation.context_keyboard_event import ContextKeyboardEventEnum
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils import debug_utils
from onedragon.utils.log_utils import log
from zzz_od.application.devtools.screenshot_helper import screenshot_helper_const
from zzz_od.application.devtools.screenshot_helper.screenshot_helper_config import (
    ScreenshotHelperConfig,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext


class ScreenshotHelperApp(ZApplication):

    """闪避截图:开发工具,战斗中持续截图(用于训练闪避识别样本)。非玩法。"""

    def __init__(self, ctx: ZContext):
        """
        按闪避的时候自动截图 用于保存素材训练模型
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=screenshot_helper_const.APP_ID,
            op_name=screenshot_helper_const.APP_NAME,
        )
        self.config: ScreenshotHelperConfig = self.ctx.run_context.get_config(
            app_id=screenshot_helper_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.to_save_screenshot: bool = False  # 去保存截图 由按键触发
        self.last_save_screenshot_time: float = 0  # 上次保存截图时间
        self.screenshot_cache = deque()
        self.is_saving_after_key = False

    def handle_init(self) -> None:
        """
        执行前的初始化 由子类实现
        注意初始化要全面 方便一个指令重复使用
        """
        ZApplication.handle_init(self)
        self.screenshot_cache.clear()
        self.to_save_screenshot = self.is_saving_after_key = False
        self.last_save_screenshot_time = 0

    @operation_node(name='初始化上下文', is_start_node=True)
    def init_context(self) -> OperationRoundResult:
        freq, length = self.config.frequency_second, self.config.length_second
        if (not all(isinstance(n, (float, int)) and math.isfinite(n) for n in (freq, length))
                or freq <= 0 or length < 0):
            return self.round_fail('截图间隔须为正数，保留时长须为非负数')
        if self.config.key_save:
            self.ctx.listen_event(ContextKeyboardEventEnum.PRESS.value, self._on_key_press)
        if self.config.dodge_detect:
            self.ctx.auto_battle_context.init_auto_op(
                sub_dir='dodge',
                op_name=self.ctx.battle_assistant_config.dodge_assistant_config,
            )
        return self.round_success()

    @node_from(from_name='初始化上下文')
    @node_from(from_name='保存截图')
    @operation_node(name='持续截图', mute=True)
    def repeat_screenshot(self) -> OperationRoundResult:
        """
        持续截图
        """
        # 仅快捷键的回溯模式需要缓存。按实拍时间淘汰旧帧，暂停后也不会写入过期画面。
        if self.config.key_save and self.config.screenshot_before_key:
            cutoff = self.last_screenshot_time - self.config.length_second
            while self.screenshot_cache and self.screenshot_cache[0][0] < cutoff:
                self.screenshot_cache.popleft()
            if not self.screenshot_cache or self.screenshot_cache[-1][0] != self.last_screenshot_time:
                self.screenshot_cache.append((self.last_screenshot_time, self.last_screenshot))

        if self.config.mini_map_angle_detect:
            mm = self.ctx.world_patrol_service.cut_mini_map(self.last_screenshot)
            angle = mm.view_angle
            log.info(f'当前角度 {angle}')
            if angle is None:
                self.save_screenshot()

        if self.config.dodge_detect:
            if self.ctx.auto_battle_context.dodge_context.check_dodge_flash(self.last_screenshot, self.last_screenshot_time):
                debug_utils.save_debug_image(self.last_screenshot, prefix='dodge')
            elif self.ctx.auto_battle_context.dodge_context.check_dodge_audio(self.last_screenshot_time):
                debug_utils.save_debug_image(self.last_screenshot, prefix='dodge')

        if self.to_save_screenshot:
            return self.round_success()
        return self.round_wait(wait_round_time=self.config.frequency_second)

    def _on_key_press(self, event: ContextEventItem) -> None:
        """
        按键监听
        """
        if self.to_save_screenshot or self.is_saving_after_key:
            return
        key: str = event.data
        if time.time() - self.last_save_screenshot_time <= 1:  # 每秒最多保存一次 防止战斗中按得太多
            return
        if key != self.config.key_save:
            return

        self.to_save_screenshot = True

    @node_from(from_name='持续截图')
    @operation_node(name='保存截图')
    def do_save_screenshot(self) -> OperationRoundResult:
        """
        保存截图
        """
        if not self.config.screenshot_before_key and not self.is_saving_after_key:
            self.is_saving_after_key = True
            self.to_save_screenshot = False
            return self.round_wait(wait_round_time=self.config.frequency_second)

        if self.is_saving_after_key:
            debug_utils.save_debug_image(self.last_screenshot, prefix='switch')
        else:
            for _, screen in self.screenshot_cache:
                debug_utils.save_debug_image(screen, prefix='switch')
        self.screenshot_cache.clear()
        self.last_save_screenshot_time = time.time()
        self.to_save_screenshot = self.is_saving_after_key = False
        return self.round_success()

    def after_operation_done(self, result: OperationResult):
        self.screenshot_cache.clear()
        ZApplication.after_operation_done(self, result)
