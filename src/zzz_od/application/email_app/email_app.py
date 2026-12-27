# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/email_app/email_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import numpy as np

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import node_notify, NotifyTiming
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from zzz_od.application.email_app import email_app_const
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld


class EmailApp(ZApplication):

    """邮件:自动领取游戏内未读邮件奖励(菲林/材料)。无消耗。"""

    def __init__(self, ctx: ZContext):
        """
        每天自动接收邮件奖励
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=email_app_const.APP_ID,
            op_name=email_app_const.APP_NAME,
        )

    def handle_init(self) -> None:
        """
        执行前的初始化 由子类实现
        注意初始化要全面 方便一个指令重复使用
        """
        self._email_returned_from_hollow = False
        self._disabled_claim_seen = False

    @staticmethod
    def _claim_disabled(screen):
        """仅在已识别邮件页核对灰色领取图标、文字和相邻亮色按钮，排除整页淡入。"""
        if getattr(screen, 'shape', ()) != (1080, 1920, 3):
            return False
        footer = screen[1007:1045]
        icon = footer[:, 78:112]
        label = footer[:, 145:270]
        adjacent = footer[:, 416:543]
        return (np.count_nonzero(icon.min(axis=2) >= 60) >= 75
                and np.count_nonzero(label.min(axis=2) >= 60) >= 850
                and np.count_nonzero(footer[:, 78:270].max(axis=2) >= 155) < 12
                and np.count_nonzero(adjacent.min(axis=2) > 170) >= 800)

    @operation_node(name='打开邮件', is_start_node=True)
    def goto_email(self) -> OperationRoundResult:
        result = self.round_by_goto_screen(screen_name='邮件')
        if (result.status != self.STATUS_SCREEN_UNKNOWN or getattr(self, '_email_returned_from_hollow', False)
                or not getattr(self.ctx.controller, 'background_mode', False)):
            return result
        # 一条龙可能从零号空洞结算后的周常入口启动。只退出已识别的两级入口。
        from src.navigation.menus import lost_void_gateway_visible
        from zzz_od.application.hollow_zero.lost_void.mission_screen import entry_header
        if not entry_header(self.ctx, self.last_screenshot) and not lost_void_gateway_visible(self, self.last_screenshot):
            return result
        self._email_returned_from_hollow = True
        back = self.back_to_world()
        if not back.is_success:
            return self.round_fail(back.status)
        return self.round_wait('已离开零号空洞入口，重新打开邮件', wait=.5)

    @node_from(from_name='打开邮件')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='全部领取', timeout_seconds=20)
    def click_get_all(self) -> OperationRoundResult:
        """核验邮件页的全部领取按钮。"""
        if getattr(self.ctx.controller, 'background_mode', False):
            result = self.round_by_find_area(self.last_screenshot, '邮件', '全部领取')
            if not result.is_success:
                self._disabled_claim_seen = False
                return self.round_retry(result.status, wait=1)
            if self._claim_disabled(self.last_screenshot):
                if getattr(self, '_disabled_claim_seen', False):
                    return self.round_success('无可领取邮件')
                self._disabled_claim_seen = True
                return self.round_wait('复核邮件领取按钮已变灰', wait=.35)
            self._disabled_claim_seen = False
            if not pad(self.ctx, 'x'):
                return self.round_retry('邮件领取键未送达', wait=.5)
            return self.round_success(result.status, wait=1)
        return self.round_by_find_and_click_area(self.last_screenshot, '邮件', '全部领取', success_wait=1, retry_wait=1)

    @node_from(from_name='全部领取')
    @operation_node(name='确认')
    def click_confirm(self) -> OperationRoundResult:
        """
        邮件画面 领取后点击确认
        :return:
        """
        target_word_list = [
            '确认',  # 正常领取的情况
            '确定',  # 某种物品爆满了
        ]
        if getattr(self.ctx.controller, 'background_mode', False):
            # Only the reward popup has these words; it sits in the middle of the screen.
            rows = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=Rect(560, 300, 1360, 860))
            words = [str(r.data).strip() for r in rows] if isinstance(rows, (list, tuple)) else []
            if not any(word in target_word_list for word in words):
                return self.round_retry('未匹配到目标文本', wait=1)
            if not pad(self.ctx, 'a'):
                return self.round_retry('邮件确认键未送达', wait=.5)
            return self.round_success('手柄确认领取', wait=1)
        return self.round_by_ocr_and_click_by_priority(
            target_cn_list=target_word_list,
            success_wait=1,
            retry_wait=1,
        )

    @node_from(from_name='全部领取', status='无可领取邮件')
    @node_from(from_name='确认')  # 确认之后返回
    @node_from(from_name='确认', success=False)  # 没有确认 其实就是没有东西能领取 也返回
    @node_from(from_name='全部领取', success=False)  # 没找到全部领取的话 也返回
    @operation_node(name='返回菜单')
    def back_to_menu(self) -> OperationRoundResult:
        """
        返回菜单
        领取后的确认按钮可以不按 直接点击外层也可以返回
        :return:
        """
        if getattr(self.ctx.controller, 'background_mode', False):
            if not pad(self.ctx, 'b'):
                return self.round_retry('邮件返回键未送达', wait=.5)
            return self.round_success('手柄返回菜单', wait=1)
        return self.round_by_find_and_click_area(self.last_screenshot, '菜单', '返回', success_wait=1, retry_wait=1)

    @node_from(from_name='返回菜单')
    @node_from(from_name='返回菜单', success=False)
    @operation_node(name='返回大世界')
    def back_to_world(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())
