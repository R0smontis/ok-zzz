# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/city_fund/city_fund_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.application_run_record import AppRunRecord
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_notify import node_notify, NotifyTiming
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResult
from zzz_od.application.city_fund import city_fund_const
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.goto.goto_menu import GotoMenu
from onedragon.base.geometry.rectangle import Rect
from src.navigation.menus import menu_bar_labels, menu_words, main_menu_target, pad_press, pad_rejected
from src.navigation.city_fund import is_season_screen, season_screen, selected_fund_tab, claim_all_visible


class CityFundApp(ZApplication):

    """丽都城募:领取成长任务/等级回馈奖励(随版本周期开放,含每日刷新任务)。无消耗。"""

    STATUS_UNAVAILABLE = '丽都城募未开放，已跳过'

    def __init__(self, ctx: ZContext):
        """
        领取大月卡
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=city_fund_const.APP_ID,
            op_name=city_fund_const.APP_NAME,
        )

    def handle_init(self):
        self.result_notice = None
        self._pad_menu_steps=0
        self._pad_menu_confirms=0
        self._pad_task_claims=0
        self._pad_level_claims=0
        for counter in ('_city_fund_intro_presses','_city_fund_picker_presses',
                        '_city_fund_reveal_presses','_city_fund_clicks'):
            self.__dict__[counter]=0
        self._fund_shortcut_tries=0

    SHORTCUT_TRIES=2

    def _fund_page(self):
        words=menu_words(self,Rect(1100,15,1850,90))
        return '等级回馈' in words and '成长任务' in words

    @operation_node(name='打开菜单', is_start_node=True, node_max_retry_times=6)
    def open_menu(self) -> OperationRoundResult:
        if getattr(self.ctx.controller,'background_mode',False):
            # Held LT labels the HUD's 丽都城募 icon with B (live 2026-10-28): open it directly and
            # keep the main menu, whose layout differs between accounts, as the fallback.
            if self._fund_page() or is_season_screen(self,self.last_screenshot):
                return self.round_success('已打开丽都城募')
            if self._fund_shortcut_tries<self.SHORTCUT_TRIES:
                from onedragon.base.screen import screen_utils
                if not screen_utils.is_target_screen(self.ctx,self.last_screenshot,screen_name='大世界-普通'):
                    result=BackToNormalWorld(self.ctx).execute()
                    if not result.success:
                        self._fund_shortcut_tries=self.SHORTCUT_TRIES
                    return self.round_wait('返回大世界以使用丽都城募快捷键',wait=.5)
                self._fund_shortcut_tries+=1
                if self.ctx.controller.click(gamepad_key='city_fund'):
                    return self.round_wait('手柄快捷键打开丽都城募，等待实际页面',wait=2)
                self._fund_shortcut_tries=self.SHORTCUT_TRIES
        op = GotoMenu(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='打开菜单')
    @operation_node(name='点击丽都城募')
    def click_fund(self) -> OperationRoundResult:
        # A new season opens on its plan intro and scheme picker instead of the tabs.
        season=season_screen(self,self.last_screenshot)
        if season is not None:
            return season
        background = getattr(self.ctx.controller, 'background_mode', False)
        if background and self._fund_page():
            return self.round_success('已核验丽都城募界面')
        labels = menu_bar_labels(self, self.last_screenshot)
        if '丽都城募' not in labels and {'更多', '代理人', '商城', '调频'}.issubset(labels):
            agent, shop, signal = (labels[name].x for name in ('代理人', '商城', '调频'))
            # The menu compacts when the entry is removed. OCR missing the label leaves a two-cell gap.
            if 0 < signal - shop <= 1.4 * (shop - agent):
                return self.round_success(self.STATUS_UNAVAILABLE)
        if background:
            return main_menu_target(self, '丽都城募', labels=labels)
        area = self.ctx.screen_loader.get_area('菜单', '底部列表')
        return self.round_by_ocr_and_click(self.last_screenshot, '丽都城募', area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='点击丽都城募')
    @node_from(from_name='点击成长任务', status='按钮-确认')
    @operation_node(name='点击成长任务')
    def click_task(self) -> OperationRoundResult:
        season=season_screen(self,self.last_screenshot)
        if season is not None:
            return season
        if getattr(self.ctx.controller,'background_mode',False):
            current=selected_fund_tab(self)
            if current=='成长任务':
                return self.round_success('已核验成长任务页签')
            if current in ('等级回馈','城募赠礼'):
                if pad_press(self, 'rb' if current=='等级回馈' else 'lb') is False:
                    return pad_rejected(self, '切换成长任务')
                return self.round_retry('手柄切换成长任务，等待实际页签',wait=1)
            return self.round_retry('未核验城募页签，未操作',wait=1)
        result = self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '开启丽都城募')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '按钮-确认')
        if result.is_success:
            return self.round_success(status=result.status, wait=1)

        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '成长任务',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击成长任务')
    @operation_node(name='任务全部领取', timeout_seconds=45)
    def click_task_claim(self) -> OperationRoundResult:
        if getattr(self.ctx.controller,'background_mode',False):
            words=menu_words(self,Rect(500,200,1850,965))
            if '确认' in words and any('获得' in word for word in words):
                if pad_press(self, 'a') is False:
                    return pad_rejected(self, '确认城募任务奖励')
                return self.round_wait('确认城募任务奖励，等待实际任务页',wait=1)
            if selected_fund_tab(self)!='成长任务':
                return self.round_retry('未核验成长任务页，未操作',wait=1)
            if '领取' not in words:
                return self.round_success('已核验当前任务无可领取奖励')
            if not claim_all_visible(self,Rect(1550,980,1900,1060)):
                return self.round_retry('未核验全部领取提示，未操作',wait=1)
            if self._pad_task_claims>=3:
                return self.round_fail('城募任务领取后状态未改变')
            if pad_press(self, 'x') is False:
                return pad_rejected(self, '领取城募任务奖励')
            self._pad_task_claims += 1
            return self.round_wait('手柄领取城募任务，等待可领取状态消失',wait=1)
        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '任务-全部领取',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='任务全部领取')
    @operation_node(name='点击等级回馈')
    def click_level(self) -> OperationRoundResult:
        if getattr(self.ctx.controller,'background_mode',False):
            current=selected_fund_tab(self)
            if current=='等级回馈':
                return self.round_success('已核验等级回馈页签')
            if current in ('成长任务','城募赠礼'):
                if pad_press(self, 'lb') is False:
                    return pad_rejected(self, '切换等级回馈')
                return self.round_retry('手柄切换等级回馈，等待实际页签',wait=1)
            return self.round_retry('未核验城募页签，未操作',wait=1)
        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '等级回馈',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击等级回馈')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='等级全部领取', timeout_seconds=45)
    def click_level_claim(self) -> OperationRoundResult:
        if getattr(self.ctx.controller,'background_mode',False):
            words=menu_words(self,Rect(500,200,1850,965))
            if '确认' in words and any('获得' in word for word in words):
                if pad_press(self, 'a') is False:
                    return pad_rejected(self, '确认城募等级奖励')
                return self.round_wait('确认城募等级奖励，等待实际等级页',wait=1)
            if selected_fund_tab(self)!='等级回馈':
                return self.round_retry('未核验等级回馈页，未操作',wait=1)
            if not claim_all_visible(self,Rect(1100,980,1900,1060)):
                return self.round_success('已核验等级回馈页无可领取奖励')
            if self._pad_level_claims>=3:
                return self.round_fail('城募等级领取后状态未改变')
            if pad_press(self, 'x') is False:
                return pad_rejected(self, '领取城募等级奖励')
            self._pad_level_claims += 1
            return self.round_wait('手柄领取城募等级奖励，等待实际结果',wait=1)
        # 2.6版本更新，等级回馈领取，已领取过全部领取按钮是会消失的
        for screen_name, area_name in [
            ('丽都城募', '等级-全部领取'),
            ('丽都城募', '按钮-确认'),
        ]:
            result = self.round_by_find_and_click_area(self.last_screenshot, screen_name, area_name, success_wait=1)
            if result.is_success:
                return self.round_retry(status=result.status, wait=1)

        return self.round_success()  # 两个按钮都未找到，说明已领取完毕

    @node_from(from_name='点击丽都城募', status=STATUS_UNAVAILABLE)
    @node_from(from_name='等级全部领取')
    @node_from(from_name='等级全部领取', success=False)
    @operation_node(name='返回大世界')
    def back_to_world(self) -> OperationRoundResult:
        result = BackToNormalWorld(self.ctx).execute()
        if result.success and self.previous_node.status == self.STATUS_UNAVAILABLE:
            self.result_notice = self.STATUS_UNAVAILABLE
            return self.round_by_op_result(result, status=self.STATUS_UNAVAILABLE)
        return self.round_by_op_result(result)

    def _update_record_after_stop(self, result: OperationResult):
        if self.run_record is not None and result.success and result.status == self.STATUS_UNAVAILABLE:
            # Recheck on the next run rather than marking the new season's rewards as claimed today.
            self.run_record.update_status(AppRunRecord.STATUS_WAIT)
        else:
            super()._update_record_after_stop(result)


def __debug():
    ctx = ZContext()
    ctx.init()
    app = CityFundApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
