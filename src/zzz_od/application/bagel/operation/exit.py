# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/exit.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node

from ..defs import pad_driven
from .operation import BagelOperation, press_back, press_pause_menu
from .wait_warehouse import BagelWaitWarehouse

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


class BagelExit(BagelOperation):
    """从贝果局内退出到结算仓库；物资核对和入仓交给调用者。"""

    MENU_ESC_LIMIT: int = 3
    """打开暂停菜单最多按几次 ESC。"""

    def __init__(self, ctx: ZContext, *, settlement_only: bool = False) -> None:
        """已结算的局只允许继续结算，不能因下一帧识别波动改走暂停退出。"""
        super().__init__(ctx, op_name='贝果-退出到仓库', timeout_seconds=120)
        self.settlement_only = settlement_only
        self.panel_close_tries: int = 0
        """局内面板连关失败了几次，用来轮换「点搜查返回」和「按 ESC」。"""
        self.menu_esc_presses: int = 0
        """为打开暂停菜单已经按了几次 ESC。"""
        self._bagel_exit_y = 0
        self._bagel_result_a = 0
        self._bagel_result_a_at = 0.0

    def handle_init(self) -> None:
        """同一操作再次运行时清零面板和菜单的按键计数。"""
        super().handle_init()
        self.saw_auction_notice = False
        self.panel_close_tries = 0
        self.menu_esc_presses = 0
        self._bagel_exit_y = 0
        self._bagel_result_a = 0
        self._bagel_result_a_at = 0.0

    def _at_settle_warehouse(self) -> bool:
        """结算仓库的两个按钮都在才算到仓库，避免过渡画面误判。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_visible
            return warehouse_visible(self, self.last_screenshot)
        return all(
            self.round_by_find_area(self.last_screenshot, '贝果-仓库', area).is_success
            for area in ('放入仓库', '返回研究站')
        )

    def _panel_open(self) -> bool:
        """局内还挂着搜查/解锁面板。

        「全部拾取」只在搜查面板打开时出现；有些箱子（未标记的）标题是
        「搜索物资」，不匹配搜查容器标题，只看标题会漏判，导致退出节点
        一直报「未识别贝果局内画面」并把整个任务停掉。
        """
        return any(
            self._has(area) for area in (
                '搜查容器标题', '电子保险箱标题', '大保险解锁提示',
                '全部拾取_单行', '全部拾取_双行',
            )
        )

    @operation_node(name='打开贝果暂停菜单', is_start_node=True, timeout_seconds=15)
    def open_menu(self) -> OperationRoundResult:
        """由调用方确认贝果流程；普通攻击按钮出现后打开菜单，再核对专用退出提示。"""
        if self._has_settlement_notice():
            return self.round_success('已到结算提示')
        if self._at_settle_warehouse():
            return self.round_success('已到结算仓库')
        if self.settlement_only:
            if self.is_bagel_result():
                return self.round_success('已到贝果结算')
            return self.round_retry('等待重新核对贝果结算，未操作', wait=0.5)
        if pad_driven(self.ctx):
            from src.navigation.bagel import exit_prompt_visible, pause_visible
            if exit_prompt_visible(self, self.last_screenshot):
                return self.round_success('已到退出确认')
            if pause_visible(self, self.last_screenshot):
                return self.round_success('已到暂停菜单')
        else:
            if self._has('提示', '贝果-退出确认'):
                return self.round_success('已到退出确认')
            if self._has('按钮-退出战斗', '战斗-菜单'):
                return self.round_success('已到暂停菜单')
        if self.is_bagel_result():
            return self.round_success('已到贝果结算')
        if self._panel_open():
            self.panel_close_tries += 1
            if pad_driven(self.ctx):
                # 鼠标点击对手柄 UI 不生效（probe 7 实证）；press_back 手柄模式按 B。
                press_back(self.ctx)
                return self.round_wait('B 关闭局内面板', wait=0.6)
            if self.panel_close_tries % 2 == 1:
                clicked = self.round_by_click_area('贝果-局内', '搜查返回')
                if not clicked.is_success:
                    return clicked
                return self.round_wait('点击搜查返回关闭局内面板', wait=0.6)
            press_back(self.ctx)
            return self.round_wait('ESC 关闭局内面板', wait=0.6)
        if self.in_run_hud():
            # 按完不直接进下一节点：ESC 没生效时「点击贝果退出」找不到按钮，只能等到超时。
            # 留在本节点看到「退出战斗」才算打开；间隔要长于菜单弹出动画，否则重按会把菜单关掉。
            if self.menu_esc_presses >= self.MENU_ESC_LIMIT:
                return self.round_fail(f'按了 {self.MENU_ESC_LIMIT} 次 ESC 仍未打开暂停菜单')
            self.menu_esc_presses += 1
            press_pause_menu(self.ctx)
            return self.round_wait(f'ESC 打开暂停菜单（第 {self.menu_esc_presses} 次）', wait=1.2)
        return self.round_retry('未识别贝果局内画面', wait=1)

    @node_from(from_name='打开贝果暂停菜单')
    @operation_node(name='点击贝果退出', timeout_seconds=15)
    def click_exit(self) -> OperationRoundResult:
        """从已确认的贝果局内菜单点击退出。"""
        if self.is_bagel_result():
            return self.round_success('已到贝果结算')
        if pad_driven(self.ctx):
            from src.navigation.bagel import exit_from_pause, exit_prompt_visible
            if exit_prompt_visible(self, self.last_screenshot):
                return self.round_success('已到退出确认')
            if self._bagel_exit_y:
                return self.round_wait('等待退出确认', wait=.5)
            return exit_from_pause(self, self.last_screenshot)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '战斗-菜单', '按钮-退出战斗',
            until_find_all=[('贝果-退出确认', '提示')], success_wait=1, retry_wait=1,
        )

    @node_from(from_name='打开贝果暂停菜单', status='已到退出确认')
    @node_from(from_name='点击贝果退出')
    @operation_node(name='确认贝果退出', timeout_seconds=15)
    def confirm_exit(self) -> OperationRoundResult:
        """必须看到仅保留安全箱的专用提示，不能确认普通战斗弹窗。"""
        if self.is_bagel_result():
            return self.round_success('已到贝果结算')
        if pad_driven(self.ctx) and self._at_settle_warehouse():
            return self.round_success('已继续结算')
        if pad_driven(self.ctx):
            from src.navigation.bagel import confirm_focused_dialog, exit_prompt_visible
            if self.node_clicked:
                return self.round_wait('等待退出结果', wait=.5)
            if not exit_prompt_visible(self, self.last_screenshot):
                return self.round_retry('未核验安全箱退出提示，未操作', wait=.5)
            if dry_run.checkpoint(self, '贝果-确认退出'):
                return self.round_fail('调试演练停止')
            result = confirm_focused_dialog(
                self, self.last_screenshot, '已确认贝果退出',
                retry_status='未核验安全箱退出提示，未操作')
            if result.is_success:
                self.node_clicked = True
                return self.round_wait('等待退出结果', wait=.5)
            return result
        if not self.round_by_find_area(self.last_screenshot, '贝果-退出确认', '提示').is_success:
            if self.node_clicked:
                return self.round_success('退出确认已消失')
            return self.round_retry('未识别贝果退出提示', wait=1)
        if dry_run.checkpoint(self, '贝果-确认退出'):
            return self.round_fail('调试演练停止')
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-退出确认', '确认',
            until_not_find_all=[('贝果-退出确认', '提示')], success_wait=1, retry_wait=1,
        )

    @node_from(from_name='确认贝果退出')
    @node_from(from_name='打开贝果暂停菜单', status='已到贝果结算')
    @node_from(from_name='点击贝果退出', status='已到贝果结算')
    @operation_node(name='等待贝果结算', timeout_seconds=60)
    def wait_result(self) -> OperationRoundResult:
        """撤离和失败结算都点到「继续」消失，再交给下一节点等仓库。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import continue_result
            if self._at_settle_warehouse() or self._has_settlement_notice():
                return self.round_success('已继续结算')
            # 不再按「已按过一次」空等：结算页入场动画会吃掉第一次点按，
            # continue_result 自己按间隔补按并在页面消失后停止点按。
            return continue_result(self, self.last_screenshot)
        if self.is_bagel_result():
            return self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-结算', '继续',
                until_not_find_all=[('贝果-结算', '继续')],
                success_wait=1, retry_wait=1,
            )
        if self.node_clicked:
            return self.round_success('结算已继续')
        return self.round_wait('等待贝果结算', wait=1)

    @node_from(from_name='等待贝果结算')
    @node_from(from_name='打开贝果暂停菜单', status='已到结算仓库')
    @node_from(from_name='打开贝果暂停菜单', status='已到结算提示')
    @operation_node(name='等待结算仓库', screenshot_before_round=False)
    def wait_warehouse(self) -> OperationRoundResult:
        """持续处理延迟提示；仓库确认后由调用者核对物资，不提前入仓。"""
        operation = BagelWaitWarehouse(self.ctx)
        result = operation.execute()
        if getattr(operation, 'saw_auction_notice', False) is True:
            self.saw_auction_notice = True
        self.last_screenshot = operation.last_screenshot
        self.last_screenshot_time = operation.last_screenshot_time
        return self.round_by_op_result(result)
