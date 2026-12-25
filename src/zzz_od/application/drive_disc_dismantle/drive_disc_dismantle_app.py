# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/drive_disc_dismantle/drive_disc_dismantle_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import NotifyTiming, node_notify
from onedragon.base.operation.operation_round_result import OperationRoundResult
from src.controls.gamepad import press as pad
from src.navigation import disc_dismantle as discs
from src.navigation.menus import label_focused, obtained_confirm
from zzz_od.application.drive_disc_dismantle import drive_disc_dismantle_const
from zzz_od.application.drive_disc_dismantle.drive_disc_dismantle_config import (
    DriveDiscDismantleConfig,
)
from zzz_od.application.drive_disc_dismantle.drive_disc_dismantle_run_record import (
    DriveDiscDismantleRunRecord,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld


class DriveDiscDismantleApp(ZApplication):

    """驱动盘分解:按配置批量分解驱动盘。销毁道具(不可逆),务必核对配置。"""

    EMPTY = '没有符合条件的驱动盘'

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=drive_disc_dismantle_const.APP_ID,
            op_name=drive_disc_dismantle_const.APP_NAME,
        )

        self.config: DriveDiscDismantleConfig = self.ctx.run_context.get_config(
            app_id=drive_disc_dismantle_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: DriveDiscDismantleRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=drive_disc_dismantle_const.APP_ID,
        )

    @operation_node(name='开始前返回', is_start_node=True)
    def back_at_first(self) -> OperationRoundResult:
        self._entered = self._leaving = False
        self._filter_steps = self._filter_reset = 0
        self._count = None
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='开始前返回')
    @operation_node(name='前往分解画面')
    def goto_salvage(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if self._entered:
                if discs.selected_count(self) == 0:
                    return self.round_success('已核验驱动盘拆解')
                return self.round_retry('等待空选的驱动盘拆解页', wait=.5)
            result = self.round_by_goto_screen(screen_name='仓库-驱动仓库')
            if not result.is_success:
                return result
            self._before = discs.inventory(self)
            if self._before is None or '拆解' not in discs.text(self, Rect(95, 870, 460, 973)):
                return self.round_retry('未核验拆解入口', wait=.5)
            pad(self.ctx, 'start')
            self._entered = True
            return self.round_wait('等待驱动盘拆解页', wait=.8)
        return self.round_by_goto_screen(screen_name='仓库-驱动仓库-驱动盘拆解')

    @node_from(from_name='前往分解画面')
    @operation_node(name='快速选择')
    def click_filter(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if discs.selected_count(self) != 0:
                return self.round_fail('拆解页未核验或已有选中项')
            pad(self.ctx, 'rt')
            return self.round_success(wait=.8)
        return self.round_by_find_and_click_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '按钮-快速选择',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='快速选择')
    @operation_node(name='选择等级')
    def choose_level(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            return discs.choose(self)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', f'按钮-{self.config.dismantle_level}',
            success_wait=1, retry_wait=1
        )

    @node_from(from_name='选择等级')
    @operation_node(name='选择弃置')
    def choose_abandon(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            return discs.choose(self, abandon=True)
        if self.config.dismantle_abandon:
            return self.round_by_find_and_click_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '按钮-全选已弃置',
                                                     success_wait=1, retry_wait=1)
        else:
            return self.round_success('无需选择')

    @node_from(from_name='选择弃置')
    @operation_node(name='快速选择确认')
    def click_filter_confirm(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            state = discs.filter_state(self)
            target = {self.config.dismantle_level}
            if self.config.dismantle_abandon:
                target.add(discs.ABANDON)
            if not state or state[1] != target or state[2] > 300:
                return self.round_fail('筛选条件或数量未核验，取消拆解')
            self._count = state[2]
            if not self._count:
                pad(self.ctx, 'b')
                return self.round_success(self.EMPTY, wait=.8)
            pad(self.ctx, 'x')
            return self.round_success(wait=.8)
        return self.round_by_find_and_click_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '按钮-快速选择-确认',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='快速选择确认')
    @operation_node(name='点击拆解')
    def click_salvage(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if not self._count or discs.selected_count(self) != self._count:
                return self.round_fail('已选数量与快速选择不符，取消拆解')
            pad(self.ctx, 'start')
            return self.round_success(wait=.8)
        return self.round_by_find_and_click_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '按钮-拆解',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击拆解')
    @operation_node(name='点击拆解确认')
    def click_salvage_confirm(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            return discs.confirm_dismantle(self)
        return self.round_by_find_and_click_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '按钮-拆解-确认',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击拆解确认')
    @operation_node(name='确认获得')
    def confirm_obtained(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            button = obtained_confirm(self, self.last_screenshot)
            if button is None or not label_focused(self.last_screenshot, button.center):
                return self.round_retry('等待拆解获得弹窗', wait=.6)
            pad(self.ctx, 'a')
            return self.round_success(wait=.8)
        return self.round_by_find_and_click_area(self.last_screenshot, '道具处理-获得', '按钮-确认',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='确认获得')
    @node_from(from_name='快速选择确认', status=EMPTY)
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='返回驱动仓库')  # issue #2701
    def back_to_storage(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            if self._leaving:
                if discs.inventory(self) != self._before - self._count:
                    return self.round_retry('等待核验拆解后仓库数量', wait=.5)
                return self.round_success(self.EMPTY if not self._count else f'已拆解{self._count}张驱动盘')
            if discs.selected_count(self) != 0:
                return self.round_retry('等待返回空选拆解页', wait=.5)
            pad(self.ctx, 'b')
            self._leaving = True
            return self.round_wait('返回驱动仓库', wait=.8)
        result = self.round_by_find_area(self.last_screenshot, '仓库-驱动仓库-驱动盘拆解', '标题-驱动盘拆解')
        if not result.is_success:
            return result
        return self.round_by_find_and_click_area(self.last_screenshot, '画面-通用', '返回',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='返回驱动仓库')
    @operation_node(name='返回大世界')
    def back_at_last(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    app = DriveDiscDismantleApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
