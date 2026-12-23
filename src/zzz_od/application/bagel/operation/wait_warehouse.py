# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/wait_warehouse.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from onedragon.base.operation.operation_node import operation_node

from ..defs import pad_driven
from .operation import BagelOperation

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


class BagelWaitWarehouse(BagelOperation):
    """取消破损物品出售、处理拟态单质提示，仓库稳定后再交给入仓操作。"""

    def __init__(self, ctx: ZContext) -> None:
        """最多等待三十秒；提示处理与仓库确认共用同一时限。"""
        super().__init__(ctx, op_name='贝果-等待结算仓库', timeout_seconds=30)
        self._warehouse_since: float | None = None
        self._last_observed: float | None = None
        self._warehouse_frames: int = 0
        self._handled_notices: set[str] = set()

    def handle_init(self) -> None:
        """重复执行时清除前次仓库观察。"""
        super().handle_init()
        self._last_observed = None
        self._handled_notices.clear()
        self.saw_auction_notice = False
        self._reset_warehouse()

    def handle_pause(self) -> None:
        """暂停前后的画面不能计作连续仓库帧。"""
        super().handle_pause()
        self._reset_warehouse()

    def _reset_warehouse(self) -> None:
        """提示或未知画面出现时重新累计仓库稳定条件。"""
        self._warehouse_since = None
        self._warehouse_frames = 0

    @operation_node(name='处理提示并确认仓库', is_start_node=True, timeout_seconds=30)
    def wait_warehouse(self) -> OperationRoundResult:
        """每轮优先处理专用提示；三张新截图跨越一秒才确认仓库。"""
        stamp = self.last_screenshot_time
        if self._last_observed is not None and stamp <= self._last_observed:
            return self.round_wait('等待结算仓库的新截图', wait=0.5)
        self._last_observed = stamp
        if pad_driven(self.ctx):
            from src.controls.gamepad import press
            from src.navigation.bagel import settlement_notice
            paused = self.pause_total_time
            notice = settlement_notice(self, self.last_screenshot)
            if notice is not None:
                self._reset_warehouse()
                status, button = notice
                if status in self._handled_notices:
                    return self.round_wait('等待结算提示关闭', wait=0.5)
                if (not self.ctx.run_context.is_context_running or paused != self.pause_total_time
                        or not pad_driven(self.ctx)):
                    return self.round_wait('等待重新核对结算提示', wait=0.25)
                if not press(self.ctx, button):
                    return self.round_fail('结算提示按键未送达，停止并保留现场')
                self._handled_notices.add(status)
                return self.round_wait(status, wait=0.5)
        if self._has('标题', '贝果-竞拍卡转化提示'):
            self._reset_warehouse()
            self.saw_auction_notice = True
            name = '贝果-竞拍卡转化提示'
            if name in self._handled_notices:
                return self.round_wait('等待竞拍卡转化提示关闭', wait=0.5)
            if not self._has('确认', name):
                return self.round_wait('等待竞拍卡转化确认按钮', wait=0.25)
            if pad_driven(self.ctx):
                if not self.ctx.run_context.is_context_running or paused != self.pause_total_time:
                    return self.round_wait('重新核对转化提示', wait=0.25)
                if not press(self.ctx, 'a'):
                    return self.round_fail('竞拍卡转化确认未送达')
            else:
                clicked = self.round_by_find_and_click_area(self.last_screenshot, name, '确认')
                if not clicked.is_success:
                    return clicked
            self._handled_notices.add(name)
            return self.round_wait('等待竞拍卡转化提示关闭', wait=0.5)
        if self._has('标题', '贝果-拟态单质提示'):
            self._reset_warehouse()
            clicked = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-拟态单质提示', '确认',
                success_wait=0.5, retry_wait=0.5,
            )
            if clicked.is_fail:
                return clicked
            # 点击失败或按钮暂不可见时继续识别，仍受整个操作的三十秒时限约束。
            return self.round_wait('等待拟态单质提示关闭' if clicked.is_success else clicked.status)
        if pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_visible
            ready = warehouse_visible(self, self.last_screenshot)
        else:
            ready = all(self._has(area, '贝果-仓库') for area in ('放入仓库', '返回研究站'))
        if not ready:
            self._reset_warehouse()
            return self.round_wait('等待结算仓库', wait=0.5)
        if self._warehouse_since is None:
            self._warehouse_since = stamp
        self._warehouse_frames += 1
        if self._warehouse_frames >= 3 and stamp - self._warehouse_since >= 1:
            return self.round_success('已到结算仓库')
        return self.round_wait('确认结算仓库持续可见', wait=0.5)
