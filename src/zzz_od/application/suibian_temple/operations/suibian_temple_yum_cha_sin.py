# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_yum_cha_sin.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from cv2.typing import MatLike

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils import str_utils
from onedragon.utils.i18_utils import gt
from src.navigation.common import bump, ocr_rows
from src.navigation.suibian_orders import (free_refresh_button, period_progress, period_submit_button,
                                          read_period_order)
from zzz_od.application.suibian_temple.operations.suibian_temple_craft_dispatch import SuibianTempleCraftDispatch
from zzz_od.application.suibian_temple.suibian_temple_config import CraftBudget, SuibianTempleConfig
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class RegularProcurementPos:

    def __init__(self, name: str, pos: Rect):
        self.name = name
        self.pos = pos


class SuibianTempleYumChaSin(ZOperation):

    def __init__(self, ctx: ZContext, submit_only: bool = False, craft_budget: CraftBudget | None = None):
        """
        随便观 - 饮茶仙

        需要在随便观主界面时候调用，完成后返回随便观主界面

        操作步骤
        0. 进入饮茶仙画面
        1. 切换到 定期采买
        2. 核对订单材料后提交，仅使用免费刷新
        3. 遍历采办清单 点红色(缺少)材料
        4. 尝试制造
        5. 结束采办后，交由游历节点按配置派遣

        Args:
            ctx: 上下文
        """
        ZOperation.__init__(self, ctx,
                            op_name=f'{gt("随便观", "game")} {gt("饮茶仙", "game")}')

        self.config: SuibianTempleConfig = self.ctx.run_context.get_config(
            app_id='suibian_temple',
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.craft_budget = craft_budget or CraftBudget(self.config.craft_quantity_limit)
        self.submit_only: bool = submit_only  # 只进行提交 不进行材料缺失的判断

        self.done_procurement_list: list[str] = []  # 已经点击过的定期采办列表
        self.done_material_pos_list: set[Rect] = set()  # 已经点击过的材料位置 每次打开一个委托时候重置
        self.done_material_list: list[str] = []  # 已经点击过的材料名称

    def execute(self):
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow, yum_cha_step
            return SuibianPadFlow(self.ctx, self.op_name, yum_cha_step, config=self.config).execute()
        if not self.config.yum_cha_submit_enabled:
            return self.op_success(status='未开启定期采办提交')
        return ZOperation.execute(self)

    @operation_node(name='前往饮茶仙', is_start_node=True)
    def goto_yum_cha_sin(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-饮茶仙'])
        if current_screen_name is not None:
            return self.round_success(status=current_screen_name)

        target_cn_list: list[str] = [
            '邻里街坊',
            '饮茶仙',
        ]
        ignore_cn_list: list[str] = [
        ]
        result = self.round_by_ocr_and_click_by_priority(target_cn_list, ignore_cn_list=ignore_cn_list)
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        return self.round_retry(status='未识别当前画面', wait=1)

    @node_from(from_name='前往饮茶仙')
    @operation_node(name='前往定期采办')
    def goto_regular_procurement(self) -> OperationRoundResult:
        """
        点击 定期采买
        """
        return self.round_by_find_and_click_area(self.last_screenshot, '随便观-饮茶仙', '按钮-定期采办',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='前往定期采办')
    @node_from(from_name='检查定期采办委托', status='已选择委托')
    @operation_node(name='定期采办提交', node_max_retry_times=2, timeout_seconds=35)
    def regular_procurement_submit(self) -> OperationRoundResult:
        rows = ocr_rows(self, self.last_screenshot)
        progress = period_progress(rows)
        pending = getattr(self, '_yum_pending', None)
        if pending:
            before, total = pending.progress
            if progress == (min(before + pending.reward, total), total):
                self._yum_pending = None
                self._yum_checks = 0
            elif bump(self, '_yum_checks', 4):
                return self.round_success(status='提交结果未核验')
            else:
                return self.round_wait(status='核对定期采办进度', wait=.6)
        previous = self.__dict__.pop('_yum_quote', None)
        if self.config.yum_cha_submit_enabled is not True or not progress:
            return self.round_retry(status='定期采办入口未核验', wait=.5)
        if progress[0] == progress[1]:
            return self.round_success(status='已达上限')
        order = read_period_order(rows, self.last_screenshot, gamepad=False)
        if not order:
            return self.round_retry(status='订单或材料未核验', wait=.5)
        button = period_submit_button(rows, self.last_screenshot, gamepad=False)
        if previous != (order, button is not None):
            self._yum_quote = order, button is not None
            return self.round_wait(status=f'核对定期采办 {order.name}', wait=.5)
        if order.name not in self.done_procurement_list:
            self.done_procurement_list.append(order.name)
        if not order.sufficient:
            if self.submit_only or self.craft_budget.remaining <= 0:
                return self.round_success(status='检查下一单')
            return self.round_success(status='检查缺少的素材')
        if button is None:
            return self.round_success(status='检查下一单')
        if dry_run.checkpoint(self, '随便观-提交采办'):
            return self.round_fail('调试演练停止')
        self._yum_pending = order
        if self.ctx.controller.click(button) is False:
            return self.round_fail(status='定期采办提交未送达')
        return self.round_wait(status=f'提交定期采办 {order.name}', wait=1)

    @node_from(from_name='定期采办提交', status='检查下一单')
    @node_from(from_name='返回定期采办')
    @operation_node(name='检查定期采办委托', node_max_retry_times=2)
    def check_regular_procurement(self) -> OperationRoundResult:
        """
        4. 遍历采办清单 选择其中一个
        """
        rows = ocr_rows(self, self.last_screenshot)
        if not period_progress(rows) or bump(self, '_yum_order_checks', 20):
            return self.round_fail(status='定期采办列表已检查')

        current_list = self.get_regular_procurement_pos(self.last_screenshot)
        for current_item in current_list:
            # 使用近似匹配 因为委托名称前的符合会被识别成随机文本
            done_idx = str_utils.find_best_match_by_difflib(current_item.name, self.done_procurement_list)
            if done_idx is not None and done_idx > -1:
                continue

            self.done_procurement_list.append(current_item.name)
            self.ctx.controller.click(current_item.pos.center)

            self.done_material_pos_list = set()
            return self.round_success(status='已选择委托', wait=1)

        free = free_refresh_button(rows)
        if (self.config.yum_cha_sin_period_refresh is True and free
                and not getattr(self, '_yum_refreshed', False)):
            if dry_run.checkpoint(self, '随便观-刷新采办'):
                return self.round_fail('调试演练停止')
            self._yum_refreshed = True
            if self.ctx.controller.click(free) is False:
                return self.round_fail(status='免费刷新未送达')
            return self.round_wait(status='免费刷新定期采办', wait=1)

        area = self.ctx.screen_loader.get_area('随便观-饮茶仙', '区域-任务列表')
        start = area.center
        end = start + Point(0, -400)
        self.ctx.controller.drag_to(start=start, end=end)

        return self.round_retry(status='未发现新委托', wait=0.5)

    def get_regular_procurement_pos(self, screen: MatLike) -> list[RegularProcurementPos]:
        """
        识别获取画面上的任务
        Args:
            screen: 游戏画面

        Returns:
            list[RegularProcurementPos]: 任务列表
        """
        task_list: list[RegularProcurementPos] = []
        area = self.ctx.screen_loader.get_area('随便观-饮茶仙', '区域-任务列表')

        ignore_word_list = [
            gt(i, 'game')
            for i in ['[随便观货品]', '精粹货品', '[随便观货品]精粹货品']
        ]

        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(screen, rect=area.rect)
        for ocr_result, mrl in ocr_result_map.items():
            ignore_idx = str_utils.find_best_match_by_difflib(
                ocr_result, ignore_word_list
            )
            if ignore_idx is not None and ignore_idx >= 0:
                continue

            for mr in mrl:
                task_list.append(RegularProcurementPos(ocr_result, mr.rect))

        return task_list

    @node_from(from_name='定期采办提交', status='检查缺少的素材')
    @operation_node(name='检查缺少的素材', node_max_retry_times=2)
    def check_lack_of_material(self) -> OperationRoundResult:
        """
        点击缺少的素材 (找红色的数字)
        """
        cnt_area = self.ctx.screen_loader.get_area('随便观-饮茶仙', '区域-材料数量')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            self.last_screenshot,
            color_range=[[220, 70, 30], [230, 140, 110]],
            rect=cnt_area.rect,
        )
        for ocr_result in ocr_result_list:
            digit = str_utils.get_positive_digits(ocr_result.data, err=None)
            if digit is None:
                continue

            # 判断之前是否已经点击过了
            done = False
            for rect in self.done_material_pos_list:
                if abs(rect.center.y - ocr_result.rect.center.y) < min(rect.height, ocr_result.rect.height) * 0.3:
                    done = True
                    break

            if done:
                continue

            # 找到最接近的材料
            for i in range(1, 4):
                material_area = self.ctx.screen_loader.get_area(
                    "随便观-饮茶仙", f"区域-材料-{i}"
                )
                material_rect = material_area.rect
                if abs(material_rect.center.y - ocr_result.rect.center.y) < min(material_rect.height, ocr_result.rect.height) * 0.3:
                    self.done_material_pos_list.add(material_rect)
                    self.ctx.controller.click(material_rect.center)
                    return self.round_success(wait=1)

        return self.round_retry(status='未发现缺少的素材', wait=0.5)

    @node_from(from_name='检查缺少的素材')
    @operation_node(name='前往制作')
    def goto_craft(self) -> OperationRoundResult:
        if self.craft_budget.remaining <= 0:
            return self.round_success(status='材料已处理过')
        name_area = self.ctx.screen_loader.get_area('随便观-饮茶仙', '区域-材料名称')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            self.last_screenshot,
            rect=name_area.rect,
        )

        # 记录已经处理的材料名称 后续可以减少相同材料的处理
        for ocr_result in ocr_result_list:
            done_idx = str_utils.find_best_match_by_difflib(ocr_result.data, self.done_material_list)
            if done_idx is not None and done_idx > -1:
                return self.round_success(status='材料已处理过')
            self.done_material_list.append(ocr_result.data)

        return self.round_by_find_and_click_area(screen_name='随便观-饮茶仙', area_name='按钮-制造',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='前往制作', status='按钮-制造')
    @operation_node(name='制造派驻')
    def craft_dispatch(self) -> OperationRoundResult:
        op = SuibianTempleCraftDispatch(
            self.ctx,
            from_craft=False,
            chosen_item_list=[],
            craft_budget=self.craft_budget,
        )
        return self.round_by_op_result(op.execute())

    @node_from(from_name='检查缺少的素材', success=False)
    @node_from(from_name='前往制作', status='材料已处理过')
    @node_from(from_name='制造派驻')
    @operation_node(name='返回定期采办')
    def back_to_regular_procurement(self) -> OperationRoundResult:
        screen = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-饮茶仙'])
        if screen is not None:
            return self.round_success(status=screen)

        result = self.round_by_click_area(screen_name='随便观-饮茶仙', area_name='按钮-返回')
        if result.is_success:
            return self.round_retry(status='未识别当前画面', wait=2)  # 画面加载慢一点 稍微等待

        return self.round_retry(status='未识别当前画面', wait=1)

    @node_from(from_name='定期采办提交', status='已达上限')
    @node_from(from_name='定期采办提交', status='提交结果未核验')
    @node_from(from_name='定期采办提交', success=False)
    @node_from(from_name='检查定期采办委托', success=False)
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

    op = SuibianTempleYumChaSin(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
