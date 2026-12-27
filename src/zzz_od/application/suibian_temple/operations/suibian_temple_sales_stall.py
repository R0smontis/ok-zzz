# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_sales_stall.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from src.navigation.common import ocr_rows
from src.navigation.suibian_sales import empty_shelves, read_sale_offer, sale_start_button, sale_started
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTempleSalesStall(ZOperation):

    def __init__(self, ctx: ZContext, restock: bool = False):
        """
        随便观 - 售卖铺

        需要在随便观主界面时候调用，完成后返回随便观主界面

        操作步骤
        0. 前往售卖铺画面
        1. 根据设置打开空货架，保留现有售卖计划和邦掌柜
        2. 连续两帧核对库存与营业效率后开始售卖
        3. 查看原货架的营业进度，每轮最多上架一项
        4. 返回随便观

        Args:
            ctx: 上下文
        """
        ZOperation.__init__(
            self, ctx,
            op_name=f'{gt("随便观", "game")} {gt("售卖铺", "game")}'
        )
        self.restock = restock

    def execute(self):
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow, sales_step
            return SuibianPadFlow(self.ctx, self.op_name, sales_step, restock=self.restock).execute()
        if not self.restock:
            return self.op_success(status='未开启货架补货')
        return ZOperation.execute(self)

    @operation_node(name='前往售卖铺', is_start_node=True, timeout_seconds=30)
    def goto_sales_stall(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-售卖铺'])
        if current_screen_name is not None:
            return self.round_success(status=current_screen_name)

        target_cn_list: list[str] = [
            '经营',
            '售卖',
        ]
        ignore_cn_list: list[str] = [
        ]
        result = self.round_by_ocr_and_click_by_priority(target_cn_list, ignore_cn_list=ignore_cn_list)
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        return self.round_retry(status='未识别当前画面', wait=1)

    @node_from(from_name='前往售卖铺')
    @operation_node(name='选择空货架', timeout_seconds=15)
    def click_choose_shelf_sell(self) -> OperationRoundResult:
        rows = ocr_rows(self, self.last_screenshot)
        if self.restock is not True or not self._on_sales_page():
            return self.round_success(status='货架未核验')
        for idx, label in empty_shelves(rows).items():
            self._sales_chosen = idx
            if self.ctx.controller.click(label.center) is False:
                return self.round_fail(status='打开货架按键未送达')
            return self.round_success(status='已选择空货架', wait=1)
        return self.round_success(status='没有可补货的空货架')

    def _on_sales_page(self):
        return self.check_and_update_current_screen(
            self.last_screenshot, screen_name_list=['随便观-售卖铺']
        ) == '随便观-售卖铺'

    @node_from(from_name='选择空货架', status='已选择空货架')
    @operation_node(name='点击开始售卖', node_max_retry_times=3, timeout_seconds=15)
    def click_start_selling(self) -> OperationRoundResult:
        if self.restock is not True or getattr(self, '_sales_pending', None):
            return self.round_fail(status='未开启补货或已发送确认')
        rows = ocr_rows(self, self.last_screenshot)
        previous = self.__dict__.pop('_sales_quote', None)
        offer = read_sale_offer(rows, self.last_screenshot, self._sales_chosen, gamepad=False)
        if not offer:
            return self.round_retry(status='货架、货品或库存未核验', wait=.5)
        if previous != offer:
            self._sales_quote = offer
            return self.round_wait(status=f'核对{offer.shelf}号货架 {offer.name} × {offer.stock}', wait=.5)
        if dry_run.checkpoint(self, '随便观-上架'):
            return self.round_fail('调试演练停止')
        self._sales_pending = offer
        if self.ctx.controller.click(sale_start_button(rows).center) is False:
            return self.round_fail(status='补货确认未送达')
        return self.round_success(status=f'开始售卖 {offer.name} × {offer.stock}', wait=1)

    @node_from(from_name='点击开始售卖')
    @operation_node(name='核实上架', node_max_retry_times=4)
    def verify_selling(self) -> OperationRoundResult:
        rows = ocr_rows(self, self.last_screenshot)
        if not self._on_sales_page() or not sale_started(rows, self._sales_pending):
            return self.round_retry(status='上架结果未核验', wait=.6)
        self._sales_pending = None
        return self.round_success(status='已上架')

    @node_from(from_name='选择空货架')
    @node_from(from_name='选择空货架', success=False)
    @node_from(from_name='点击开始售卖', success=False)
    @node_from(from_name='核实上架')
    @node_from(from_name='核实上架', success=False)
    @operation_node(name='返回随便观', timeout_seconds=25)
    def back_to_entry(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-入口'])
        if current_screen_name is not None:
            return self.round_success()

        result = self.round_by_find_and_click_area(self.last_screenshot, '菜单', '返回')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)
        else:
            return self.round_retry(status=result.status, wait=1)


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()
    ctx.run_context.current_instance_idx = ctx.current_instance_idx
    ctx.run_context.current_app_id = 'suibian_temple'
    ctx.run_context.current_group_id = 'one_dragon'
    op = SuibianTempleSalesStall(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
