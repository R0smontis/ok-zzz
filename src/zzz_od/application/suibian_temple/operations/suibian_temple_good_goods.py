# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_good_goods.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from zzz_od.application.suibian_temple.suibian_temple_config import SuibianTempleConfig
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTempleGoodGoods(ZOperation):

    def __init__(self, ctx: ZContext):
        """
        随便观 - 好物铺

        需要在随便观主界面时调用，完成后返回随便观主界面

        操作步骤
        1. 前往邻里街坊
        2. 进入好物铺
        3. 购买邦布能源插件
        4. 返回随便观主界面

        Args:
            ctx: 上下文
        """
        ZOperation.__init__(self, ctx,
                            op_name=f'{gt("随便观", "game")} {gt("好物铺", "game")}')

        self.config: SuibianTempleConfig = self.ctx.run_context.get_config(
            app_id='suibian_temple',
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.shop = '好物铺'
        self.shop_opened = True  # 键鼠路径由前置节点进入商店
        self.bought = 0
        self.skipped = set()

    def execute(self):
        if self.config.good_goods_purchase_enabled is not True or self.config.good_goods_quantity_limit <= 0:
            return self.op_success(status='未开启好物铺购买')
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow
            from src.navigation.suibian_shops import shop_step
            return SuibianPadFlow(self.ctx, self.op_name, shop_step, shop=self.shop, config=self.config,
                                  bought=0, skipped=set()).execute()
        return ZOperation.execute(self)

    @operation_node(name='前往邻里街坊', is_start_node=True, node_max_retry_times=5, timeout_seconds=30)
    def goto_linli_jiefang(self) -> OperationRoundResult:
        # 如果已经看到好物铺，说明已经点过邻里街坊了
        if self.round_by_ocr(self.last_screenshot, '好物铺').is_success:
            return self.round_success(status='已在邻里街坊-进入好物铺')

        # 点击按钮
        result = self.round_by_ocr_and_click(self.last_screenshot, '邻里街坊')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1.5)

        return self.round_retry(status='未找到邻里街坊', wait=1)

    @node_from(from_name='前往邻里街坊')
    @operation_node(name='已在邻里街坊-进入好物铺', node_max_retry_times=5, timeout_seconds=30)
    def goto_good_goods(self) -> OperationRoundResult:
        """从邻里街坊进入好物铺"""
        # 首先检查是否已经在好物铺界面
        if self.round_by_ocr(self.last_screenshot, '经营购置').is_success:
            return self.round_success(status='已在好物铺-购买')
        # 点击按钮
        result = self.round_by_ocr_and_click(self.last_screenshot, '好物铺')
        if result.is_success:
            return self.round_wait(status=result.status, wait=2)

        return self.round_retry(status='未找到好物铺', wait=1)

    @node_from(from_name='已在邻里街坊-进入好物铺')
    @operation_node(name='好物铺购买', timeout_seconds=120)
    def purchase(self) -> OperationRoundResult:
        from src.navigation.suibian_shops import shop_step
        return shop_step(self, self.last_screenshot)

    @node_from(from_name='好物铺购买')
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
    ctx.init()
    ctx.run_context.start_running()
    ctx.run_context.current_instance_idx = ctx.current_instance_idx
    ctx.run_context.current_app_id = 'suibian_temple'
    ctx.run_context.current_group_id = 'one_dragon'
    op = SuibianTempleGoodGoods(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
