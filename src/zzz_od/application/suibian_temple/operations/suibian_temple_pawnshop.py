# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_pawnshop.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from zzz_od.application.suibian_temple.suibian_temple_config import SuibianTempleConfig
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTemplePawnshop(ZOperation):

    def __init__(self, ctx: ZContext):
        """
        随便观 - 德丰大押

        需要在随便观主界面时候调用，完成后返回随便观主界面

        操作步骤
        0. 进入德丰大押画面
        1. 核对已开启的百通宝或云纹徽周期页
        2. 按优先级核对限购、单价、商品、币种和余额
        3. 每轮最多兑换一份后返回

        Args:
            ctx: 上下文
        """
        ZOperation.__init__(
            self, ctx,
            op_name=f'{gt("随便观", "game")} {gt("德丰大押", "game")}'
        )

        self.config: SuibianTempleConfig = self.ctx.run_context.get_config(
            app_id='suibian_temple',
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.shop = '德丰大押'
        self.shop_opened = True  # 键鼠路径由前置节点进入商店
        self.bought = 0
        self.skipped = set()

    def execute(self):
        if self.config.pawnshop_purchase_enabled is not True:
            return self.op_success(status='未开启德丰大押购买')
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow
            from src.navigation.suibian_shops import shop_step
            return SuibianPadFlow(self.ctx, self.op_name, shop_step, shop=self.shop, config=self.config,
                                  bought=0, skipped=set()).execute()
        return ZOperation.execute(self)

    @operation_node(name='前往德丰大押', is_start_node=True, timeout_seconds=30)
    def goto_pawnshop(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-德丰大押'])
        if current_screen_name is not None:
            return self.round_success(status=current_screen_name)

        target_cn_list: list[str] = [
            '邻里街坊',
            '德丰大押',
        ]
        ignore_cn_list: list[str] = [
        ]
        result = self.round_by_ocr_and_click_by_priority(target_cn_list, ignore_cn_list=ignore_cn_list)
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        return self.round_retry(status='未识别当前画面', wait=1)

    @node_from(from_name='前往德丰大押')
    @operation_node(name='德丰大押购买', timeout_seconds=120)
    def purchase(self) -> OperationRoundResult:
        from src.navigation.suibian_shops import shop_step
        return shop_step(self, self.last_screenshot)

    @node_from(from_name='德丰大押购买')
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

    op = SuibianTemplePawnshop(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
