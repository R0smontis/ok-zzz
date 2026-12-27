# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (e49672b + v1.2.1 1975f74b)
# 路径: bagel/operation/settle.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import DEFAULT_CLEAN_FILTER_GROUPS, pad_driven
from ..defs import DEFAULT_SELL_ITEMS, SELL_MODE_SAFE, SELL_MODE_WAREHOUSE, SELL_MODES
from ..vision.sale_preview import (
    PlannedSaleSlot, count_kept_s_disks, is_sellable, plan_safe_sale, scan_sale_slots,
)
from .sell_safe import BagelSellSafeItems
from ..vision import screen
from ..vision.slots import safe_occupied_indices
from .clean import BagelCleanWarehouse
from .deposit import BagelDeposit
from .operation import BagelOperation
from .store_carried import BagelStoreCarried, read_carried_backpack

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


class BagelSettleWarehouse(BagelOperation):
    """有物入仓后按开关清理；背包和安全箱均空才可结束结算。"""

    STATUS_DONE: str = BagelDeposit.STATUS_DONE

    def __init__(
        self, ctx: ZContext, auto_clean: bool,
        *, sell_mode: str = SELL_MODE_WAREHOUSE, sell_items=None, count_carried_disks: bool = False,
        sell_due: bool = True, starting: bool = False,
        filter_groups: tuple[tuple[str, ...], ...] | None = None,
    ) -> None:
        """应用决定本次是否到期；满仓或残留允许提前出售。未指定范围时使用两步默认方案。"""
        super().__init__(ctx, op_name='贝果-结算仓库', timeout_seconds=180)
        if sell_mode not in SELL_MODES:
            raise ValueError('未知出售方式')
        self.sell_mode = sell_mode
        self.sell_items = DEFAULT_SELL_ITEMS if sell_items is None else sell_items
        self.count_carried_disks = count_carried_disks
        self.carried_s_disks = 0
        self._disks_counted = False
        self.sale_confirmed = False
        self.starting: bool = starting
        self.auto_clean: bool = auto_clean
        self.filter_groups: tuple[tuple[str, ...], ...] = (
            filter_groups if filter_groups is not None else DEFAULT_CLEAN_FILTER_GROUPS
        )
        self.sell_due: bool = sell_due
        self.deposit_status: str = BagelDeposit.STATUS_EMPTY
        self.sale_completed: bool = False
        self.retry_deposit: bool = False
        self._moved_before_sale = 0
        self._remaining: tuple[int, int] = (0, 0)
        self.sale_coins: int | None = None
        """本次各步出售获得的齿轮硬币合计；任一步读不到即为 None，只用于统计日志。"""

    def handle_init(self) -> None:
        """同一操作再次运行也不能沿用上次出售结果。"""
        super().handle_init()
        self.deposit_status = BagelDeposit.STATUS_EMPTY
        self.sale_completed = False
        self.retry_deposit = False
        self._moved_before_sale = 0
        self._remaining = (0, 0)
        self.sale_coins = None
        self.carried_s_disks = 0
        self._disks_counted = False
        self.sale_confirmed = False

    def _deposit(self) -> OperationResult:
        """启动和正式结算都核对全部携带物，清理后已空则不再按入仓。"""
        if self.starting:
            result = BagelStoreCarried(self.ctx, return_on_remaining=True).execute()
            if result.success and result.status != BagelDeposit.STATUS_FULL:
                result.status = BagelDeposit.STATUS_DONE if result.data.get('moved', 0) else BagelDeposit.STATUS_EMPTY
            return result
        return BagelDeposit(self.ctx, return_on_remaining=True).execute()

    def _warehouse_ready(self) -> bool:
        """启动可在备战仓库；正式结算必须在退出后的仓库。"""
        if not self.starting and pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_visible
            return warehouse_visible(self, self.last_screenshot)
        names = ('放入仓库', '批量出售' if self.starting else '返回研究站')
        return all(self.round_by_find_area(self.last_screenshot, '贝果-仓库', name).is_success for name in names)

    def _warehouse_pair(self) -> tuple[int, int] | None:
        if not self.starting and pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_capacity
            text = warehouse_capacity(self, self.last_screenshot)
        else:
            text = screen.read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')
        return screen.parse_capacity_pair(text)

    def _record_carried_disks(self, frame: MatLike | None) -> None:
        """只读扫描安全箱与撤离奖励中的 S 级数据存盘数；识别异常或状态不明时记日志并按 0 降级。"""
        if not self.count_carried_disks or self._disks_counted:
            return
        self._disks_counted = True
        if frame is None:
            log.warning('贝果自动合成高速存盘：缺少入仓前仓库截图，本局存盘计数按 0 处理')
            return
        try:
            scanned = scan_sale_slots(self.ctx, frame)
        except Exception:
            log.warning('贝果自动合成高速存盘：只读识别本局存盘异常，本局存盘计数按 0 处理', exc_info=True)
            return
        if scanned is None:
            log.warning('贝果自动合成高速存盘：无法确认安全箱或撤离奖励状态，本局存盘计数按 0 处理')
            return
        _occupied, marks = scanned
        self.carried_s_disks = count_kept_s_disks(marks)
        if self.carried_s_disks > 0:
            log.info('贝果自动合成高速存盘：入仓前只读识别到 %s 张 S 级数据存盘', self.carried_s_disks)

    @operation_node(name='出售本局物品', is_start_node=True, timeout_seconds=110)
    def sell_new_items(self) -> OperationRoundResult:
        """仅卖本局模式下，在入仓前先逐格出售两栏命中范围的本局物品。"""
        if self.starting or not (self.auto_clean or self.count_carried_disks):
            return self.round_success('跳过出售')
        if self.sell_mode == SELL_MODE_WAREHOUSE and not self.count_carried_disks:
            return self.round_success('跳过出售')
        if not self._warehouse_ready():
            return self.round_wait('等待结算仓库画面', wait=0.5)
        if not self.auto_clean or self.sell_mode == SELL_MODE_WAREHOUSE:
            self._record_carried_disks(self.last_screenshot)
            return self.round_success('跳过出售')
        if not self.sell_items:
            log.info('贝果结算：当前模式没有可出售的物品范围，跳过出售，全部入仓')
            self._record_carried_disks(self.last_screenshot)
            return self.round_success('跳过出售')
        if self.count_carried_disks:
            scanned = scan_sale_slots(self.ctx, self.last_screenshot)
            if scanned is None:
                return self.round_retry('出售前无法核对本局物品，等待仓库刷新', wait=0.5)
            occupied, marks = scanned
            planned = tuple(
                PlannedSaleSlot(mark.index, mark.center, mark.quality, mark.item_type)
                for mark in marks
                if is_sellable(mark, self.sell_items)
            )
            sold_indices = {slot.index for slot in planned}
            self.carried_s_disks = count_kept_s_disks(marks, sold_indices)
            self._disks_counted = True
        else:
            plan = plan_safe_sale(self.ctx, self.last_screenshot, self.sell_items)
            if plan is None:
                return self.round_retry('出售前无法核对本局物品，等待仓库刷新', wait=0.5)
            occupied, planned = plan
        if not planned:
            log.info('贝果结算：本局没有符合出售范围的物品，跳过出售')
            return self.round_success('跳过出售')
        summary = '、'.join(f'{slot.label} {slot.quality}{slot.item_type}' for slot in planned)
        log.info('贝果结算：本局待售 %s/%s 格（%s），仓库旧库存不参与出售',
                 len(planned), len(occupied), summary)
        result = BagelSellSafeItems(self.ctx, planned, occupied).execute()
        if not result.success:
            return self.round_by_op_result(result)
        if result.status != BagelSellSafeItems.STATUS_DONE:
            return self.round_fail(f'本局出售未完成确认（{result.status}），停止并保留现场')
        self.sale_completed = True
        self.sale_confirmed = True
        self.sale_coins = result.data.get('sale_coins') if isinstance(result.data, dict) else None
        return self.round_success('已出售本局物品')

    @node_from(from_name='出售本局物品')
    @operation_node(name='首次入仓', screenshot_before_round=False)
    def deposit_first(self) -> OperationRoundResult:
        """先尝试一次入仓；明确的残留交给出售后一次重试。"""
        result = self._deposit()
        if not result.success:
            return self.round_by_op_result(result)
        if result.status not in (BagelDeposit.STATUS_EMPTY, BagelDeposit.STATUS_DONE, BagelDeposit.STATUS_FULL):
            return self.round_fail('未能核对首次入仓结果，停止并保留现场')
        if result.status == BagelDeposit.STATUS_FULL:
            if not self.auto_clean or self.sell_mode == SELL_MODE_SAFE:
                return self.round_fail('入仓后仍有物资且本次不出售，停止并保留现场')
            counts = result.data if isinstance(result.data, dict) else {}
            backpack, safe = counts.get('backpack_count'), counts.get('safe_count')
            if type(backpack) is not int or type(safe) is not int or min(backpack, safe) < 0 or not (backpack or safe):
                return self.round_fail('未能确认残留携带物数量，停止并保留现场')
            moved = counts.get('moved')
            if type(moved) is not int or moved < 0:
                return self.round_fail('未能确认首次入仓数量，停止并保留现场')
            self._moved_before_sale = moved
            self._remaining = backpack, safe
            self.retry_deposit = True
        self.deposit_status = (BagelDeposit.STATUS_DONE if self.sale_confirmed and result.status == BagelDeposit.STATUS_EMPTY
                               else result.status)
        return self.round_success('已入仓')

    @node_from(from_name='首次入仓', status='已入仓')
    @operation_node(name='入仓后清理', timeout_seconds=100)
    def clean_after_deposit(self) -> OperationRoundResult:
        """空箱或清理关闭时只跳过出售，继续执行末尾核验。"""
        if self.sell_mode == SELL_MODE_SAFE:
            return self.round_success(self.deposit_status)
        if self.auto_clean and (not self.filter_groups or any(not areas for areas in self.filter_groups)):
            return self.round_fail('自定义清理每一步都要同时选择类型和品质')
        if self.deposit_status == BagelDeposit.STATUS_EMPTY:
            log.info('贝果空箱结算：跳过出售，继续核对普通背包、安全箱和仓库容量')
            return self.round_success(self.deposit_status)
        if not self.auto_clean:
            return self.round_success(self.deposit_status)
        if not self._warehouse_ready():
            return self.round_retry('等待入仓后的仓库画面', wait=0.5)
        occupied = safe_occupied_indices(self.last_screenshot)
        pair = self._warehouse_pair()
        backpack = read_carried_backpack(self.ctx, self.last_screenshot)
        if occupied is None or pair is None or backpack is None:
            return self.round_fail('出售前背包、安全箱或仓库容量不明，停止并保留现场')
        # 只有入仓操作多帧确认的残留才可提前出售，新的单帧占用不能扩大范围。
        if (backpack[0], len(occupied)) != self._remaining:
            return self.round_fail('出售前携带物数量与入仓结果不符，停止并保留现场')
        if not self.sell_due and not self.retry_deposit and pair[0] < pair[1]:
            log.info('贝果结算：未到出售间隔，本局只入仓。背包和安全箱已空，仓库=%s/%s', pair[0], pair[1])
            return self.round_success(self.deposit_status)
        reason = '残留物资' if self.retry_deposit else '仓库已满' if pair[0] >= pair[1] else '到期或正常结束'
        log.info('贝果结算：出售原因=%s，步骤=%s；安全箱占用=%s，仓库=%s/%s，需重试入仓=%s',
                 reason, len(self.filter_groups), occupied, pair[0], pair[1], self.retry_deposit)
        self.sale_coins = 0
        for index, areas in enumerate(self.filter_groups, start=1):
            log.info('贝果出售步骤：%s/%s，筛选=%s', index, len(self.filter_groups),
                     '、'.join(name.removeprefix('筛选-') for name in areas))
            result = BagelCleanWarehouse(
                self.ctx, areas, allow_safe_items=bool(occupied),
            ).execute()
            if not result.success:
                return self.round_by_op_result(result)
            if result.status not in (BagelCleanWarehouse.STATUS_DONE, BagelCleanWarehouse.STATUS_SKIPPED):
                return self.round_fail(f'第 {index} 步出售未完成确认（{result.status}），停止并保留现场')
            log.info('贝果仓库清理第 %s 步完成：%s', index, result.status)
            if result.status == BagelCleanWarehouse.STATUS_DONE:
                self.sale_confirmed = True
                coins = result.data.get('sale_coins') if isinstance(result.data, dict) else None
                self.sale_coins = None if coins is None or self.sale_coins is None else self.sale_coins + coins
        self.sale_completed = True
        return self.round_success(self.deposit_status)

    @node_from(from_name='入仓后清理')
    @operation_node(name='出售后重试入仓', screenshot_before_round=False)
    def deposit_after_sale(self) -> OperationRoundResult:
        """只给有残留的结算一次再入仓机会，不能再次出售。"""
        if not self.retry_deposit:
            if self.deposit_status == BagelDeposit.STATUS_FULL:
                return self.round_fail('仍有残留且已重试入仓，停止并保留现场')
            return self.round_success(self.deposit_status)
        if not self.sale_completed:
            return self.round_fail('清理未完成，暂不重试入仓')
        self.retry_deposit = False
        log.info('贝果结算：出售后重试一次入仓')
        result = self._deposit()
        if not result.success:
            return self.round_by_op_result(result)
        if result.status == BagelDeposit.STATUS_FULL:
            return self.round_fail('出售后重试入仓仍有残留，视为爆仓，停止并保留现场')
        if result.status not in (BagelDeposit.STATUS_EMPTY, BagelDeposit.STATUS_DONE):
            return self.round_fail('未能核对重试入仓结果，停止并保留现场')
        # 清理可能卖掉了全部残留。只有首次确实转存过物资，才能将空重试计作非空入仓。
        self.deposit_status = BagelDeposit.STATUS_DONE if self._moved_before_sale else result.status
        return self.round_success(self.deposit_status)

    @node_from(from_name='出售后重试入仓')
    @operation_node(name='核对结算后仓库', timeout_seconds=10)
    def verify_warehouse_capacity(self) -> OperationRoundResult:
        """用新画面确认两处携带物均已清空且容量可读。"""
        if not self._warehouse_ready():
            return self.round_retry('等待结算后仓库画面', wait=0.5)
        occupied = safe_occupied_indices(self.last_screenshot)
        if occupied is None:
            return self.round_fail('结算后安全箱格子状态不明，停止并保留现场')
        if occupied:
            return self.round_fail('结算后安全箱仍有物资，停止并保留现场')
        backpack = read_carried_backpack(self.ctx, self.last_screenshot)
        if backpack is None or backpack[0]:
            return self.round_fail('结算后未确认普通背包清空，停止并保留现场')
        pair = self._warehouse_pair()
        if pair is None:
            return self.round_retry('结算后无法核对仓库容量，停止前再看一帧', wait=0.5)
        log.info('贝果结算核验：普通背包和安全箱已空，仓库 %s/%s，允许结束结算', pair[0], pair[1])
        return self.round_success(self.deposit_status, data={
            'sale_completed': self.sale_completed, 'sale_coins': self.sale_coins,
            **({'carried_s_disks': self.carried_s_disks, 'sale_confirmed': self.sale_confirmed}
               if self.count_carried_disks else {}),
        })
