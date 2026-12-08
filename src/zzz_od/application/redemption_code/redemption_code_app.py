# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/redemption_code/redemption_code_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
from typing import List, Optional

from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import node_notify, NotifyTiming
from onedragon.base.operation.operation_round_result import OperationRoundResult
from zzz_od.application.redemption_code import redemption_code_const
from zzz_od.application.redemption_code.redemption_code_run_record import (
    RedemptionCodeRunRecord,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from src.navigation import redemption


class RedemptionCodeApp(ZApplication):

    """兑换码:逐个输入并领取兑换码奖励。无消耗。"""

    def __init__(self, ctx: ZContext):
        """
        兑换码兑换
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=redemption_code_const.APP_ID,
            op_name=redemption_code_const.APP_NAME,
        )
        self.run_record: Optional[RedemptionCodeRunRecord] = self.ctx.run_context.get_run_record(
            app_id=redemption_code_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
        )

        self.unused_code_list: List[str] = []
        self.code_idx: int = 0  # 当前输入兑换码的下标

    def handle_init(self) -> None:
        """
        执行前的初始化 由子类实现
        注意初始化要全面 方便一个指令重复使用
        """
        self.code_idx = 0
        self.unused_code_list = []
        for name in tuple(self.__dict__):
            if name.startswith('_redeem_'):
                self.__dict__.pop(name, None)

    @operation_node(name='检测新兑换码', is_start_node=True)
    def check_new_code(self) -> OperationRoundResult:
        self.run_record.refresh_published_codes()
        self.unused_code_list = self.run_record.get_unused_code_list(self.run_record.get_current_dt())
        if len(self.unused_code_list) == 0:
            return self.round_success('无新的兑换码')
        else:
            return self.round_success('有新的兑换码')

    @node_from(from_name='检测新兑换码', status='有新的兑换码')
    @operation_node(name='打开菜单')
    def open_menu(self) -> OperationRoundResult:
        if not getattr(self, '_redeem_world_ready', False):
            result = BackToNormalWorld(self.ctx).execute()
            if not result.success:
                return self.round_by_op_result(result)
            self._redeem_world_ready = True
            self.screenshot()
        return self.round_by_goto_screen(screen_name='菜单')

    @node_from(from_name='打开菜单')
    @operation_node(name='点击更多')
    def click_more(self) -> OperationRoundResult:
        if self._background():
            return redemption.open_more(self, self.last_screenshot)
        area = self.ctx.screen_loader.get_area('菜单', '底部列表')
        return self.round_by_ocr_and_click(self.last_screenshot, '更多', area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='点击更多')
    @operation_node(name='点击兑换码')
    def click_code(self) -> OperationRoundResult:
        self.code_idx = 0
        if self._background():
            return redemption.open_code_panel(self, self.last_screenshot)
        area = self.ctx.screen_loader.get_area('菜单', '更多功能区域')
        return self.round_by_ocr_and_click(self.last_screenshot, '兑换码', area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='点击兑换码')  # 第一次兑换
    @node_from(from_name='兑换后确认')  # 继续兑换
    @operation_node(name='输入兑换码')
    def input_code(self) -> OperationRoundResult:
        if self.code_idx >= len(self.unused_code_list):
            return self.round_success('全部兑换完毕')
        if self._background():
            return redemption.redeem_round(self, self.last_screenshot, self.unused_code_list,
                                           self.run_record.add_used_code)

        self.round_by_click_area('菜单', '兑换码输入框')
        time.sleep(1)

        self.ctx.controller.input_str(self.unused_code_list[self.code_idx])
        time.sleep(6)

        return self.round_by_find_and_click_area(self.last_screenshot, '菜单', '兑换码兑换',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='输入兑换码', status='兑换码兑换')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='兑换后确认')
    def confirm_code(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '菜单', '兑换码兑换')
        if result.is_success:
            self.run_record.add_used_code(self.unused_code_list[self.code_idx])
            self.code_idx += 1
            return self.round_success(result.status, wait=1)

        return self.round_retry(result.status, wait=1)

    def _background(self) -> bool:
        return bool(getattr(self.ctx.controller, 'background_mode', False))

    @node_from(from_name='输入兑换码', status='全部兑换完毕')
    @operation_node(name='返回大世界')
    def back(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.run_application(
        app_id=redemption_code_const.APP_ID,
        instance_idx=ctx.current_instance_idx,
        group_id=application_const.DEFAULT_GROUP_ID,
    )


if __name__ == '__main__':
    __debug()
