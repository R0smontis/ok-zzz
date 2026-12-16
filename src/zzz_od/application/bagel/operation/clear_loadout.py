# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/clear_loadout.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import time
from math import isfinite
from typing import TYPE_CHECKING

from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from src.controls.gamepad import press

from ..defs import pad_driven
from ..vision.screen import (
    complete_containers,
    empty_capacity,
    parse_capacity_pair,
    prepare_detail_state,
    read_containers,
    warehouse_sale_state,
    zero_containers,
)
from ..vision.slots import WAREHOUSE_SAFE_CENTERS, inspect_safe_slots
from .store_carried import BagelStoreCarried, read_carried_backpack
from .transfer import (
    BagelTransferOperation,
    carried_slot_state,
)

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


# 只定位右侧已装备槽；左侧仓储候选列表不是清空对象。
LOADOUT_GROUPS: tuple[tuple[str, tuple[Point, ...]], ...] = (
    ('武备', (Point(1360, 306), Point(1360, 519), Point(1360, 727))),
    ('装备', (Point(1520, 300), Point(1630, 300), Point(1740, 300))),
    ('道具', (Point(1546, 518), Point(1710, 518), Point(1546, 650), Point(1710, 650))),
)
LOADOUT_CENTERS: tuple[Point, ...] = tuple(center for _, centers in LOADOUT_GROUPS for center in centers)
# 候选列表与备战面板之间的空白，不点击详情内的搬运或出售按钮。
DETAIL_DISMISS_POINT: Point = Point(950, 540)
BACKPACK_SLOT_INDEX: int = 5
MAX_UNLOAD_RETRIES: int = 3


class BagelClearLoadout(BagelTransferOperation):
    """从备战清空内容物及已装备物品，成功时仍停在零携带备战。"""

    def __init__(self, ctx: ZContext) -> None:
        """先清容器再卸装备，保留队伍，不调用结算出售。"""
        super().__init__(ctx, op_name='贝果-清空启动战备')
        self.required_slots: int = 0
        self.viewing_backpack: bool = False
        self.pending_center: Point | None = None
        self.before_counts: tuple[tuple[int, int], tuple[int, int]] | None = None
        self.before_states: tuple[bool, ...] = ()
        self.unload_retries: int = 0
        self.unload_generation: int = 0
        self.detail_close_attempts: int = 0
        self._bagel_unload_focus_steps = 0
        self._bagel_unload_origin: tuple[int, int] | None = None
        self._last_prepare_frame: float | None = None
        self._storage_pad = pad_driven(ctx)
        self._storage_path: set[tuple[int, int] | str] = set()
        self._storage_focus: tuple[int, int] | str | None = None
        self._stored_warehouse: tuple[int, int] | None = None

    def handle_init(self) -> None:
        """清除上次卸装的基线。"""
        super().handle_init()
        self.required_slots = 0
        self.viewing_backpack = False
        self.pending_center = None
        self.before_counts = None
        self.before_states = ()
        self.unload_retries = 0
        self.unload_generation = 0
        self.detail_close_attempts = 0
        self._bagel_unload_focus_steps = 0
        self._bagel_unload_origin = None
        self._last_prepare_frame = None
        self._storage_pad = pad_driven(self.ctx)
        self._storage_path.clear()
        self._storage_focus = None
        self._stored_warehouse = None

    def at_prepare(self) -> bool:
        """同时核对两个备战按钮，防止在仓储库存区使用装备槽坐标。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import prepare_visible
            return prepare_visible(self, self.last_screenshot)
        return all(self.round_by_find_area(self.last_screenshot, '贝果-备战', name).is_success
                   for name in ('预设组合', '前往空洞'))

    def _containers(self) -> dict[str, str]:
        if pad_driven(self.ctx):
            from src.navigation.bagel import prepare_containers
            return prepare_containers(self, self.last_screenshot)
        return read_containers(self.ctx, self.last_screenshot)

    def _unload(self, center: Point, label: str) -> OperationRoundResult:
        """前台双击槽位；后台手柄先把焦点移到该槽，核对页脚后短按 X。"""
        if not pad_driven(self.ctx):
            return self.double_click_item(center, label)
        if not self.ctx.run_context.is_context_running:
            return self.round_wait('等待运行恢复后重新识别', wait=0.5)
        from src.navigation.bagel import unload_slot
        result = unload_slot(self, self.last_screenshot, center)
        self._stable_signature = None
        if result.is_fail:
            return self.transfer_fail(result.status)
        if not result.is_success:
            return result
        self.source_label = label
        self.pending = True
        self.pending_checks = 0
        self.pending_started = time.monotonic()
        return self.round_wait(f'等待{label}放入仓储枢纽', wait=0.5)

    def _wait_unload(
        self, reason: str, *, unknown: bool = False, wait: float = 0.5,
    ) -> OperationRoundResult:
        """详情、未知状态和未生效共用本次双击预算，不因关详情而重新计时。"""
        if not self.pending:
            return self.read_again(reason)
        if unknown:
            self.read_misses += 1
            if self.read_misses >= 5:
                return self.transfer_fail(reason)
        if self.pending_checks >= 10 or time.monotonic() - self.pending_started >= 5:
            return self.transfer_fail(reason)
        return self.round_wait(reason, wait=wait)

    def _new_pad_frame(self) -> bool:
        stamp = self.last_screenshot_time
        if (type(stamp) not in (float, int) or not isfinite(stamp) or stamp <= 0
                or (self._last_prepare_frame is not None and stamp <= self._last_prepare_frame)
                or getattr(self.last_screenshot, 'shape', None) != (1080, 1920, 3)):
            self._stable_signature = None
            return False
        self._last_prepare_frame = stamp
        return True

    def _require_clear_prepare(self) -> OperationRoundResult | None:
        """详情出现时限次点击空白处，遮挡或过渡帧不能参与槽位识别。"""
        generation = self.pause_generation
        if self._storage_pad != pad_driven(self.ctx):
            return self.transfer_fail('控制方式已改变，请重新核对战备')
        if self._storage_pad and not self._new_pad_frame():
            return self._wait_unload('等待备战新画面', unknown=True)
        if not self.at_prepare():
            self._stable_signature = None
            return self._wait_unload('未识别备战主画面', unknown=True)
        # 手柄焦点落在已装备槽时页脚常驻「放入仓储枢纽」，不是鼠标点出的详情遮挡。
        if pad_driven(self.ctx):
            from src.navigation.bagel import unload_dialog_visible
            if unload_dialog_visible(self, self.last_screenshot):
                return self.transfer_fail('备战页出现操作提示，停止并保留现场')
            return None
        if not prepare_detail_state(self.ctx, self.last_screenshot):
            return None
        self._stable_signature = None
        if self.pending and self.unload_generation != self.pause_generation:
            return self.transfer_fail('暂停后详情仍在，只核验结果，不补发关闭或双击')
        if self.detail_close_attempts >= 2:
            return self.transfer_fail('点击空白处2次后详情仍未关闭')
        result = self._wait_unload('等待关闭物品详情', unknown=True, wait=0)
        if result.is_fail:
            return result
        if generation != self.pause_generation or not self.ctx.run_context.is_context_running:
            return self.round_wait('等待恢复后重新识别详情', wait=0.5)
        self.detail_close_attempts += 1
        if not self.ctx.controller.click(DETAIL_DISMISS_POINT, press_time=0.08):
            return self.transfer_fail('点击空白处关闭详情失败')
        return self.round_wait('已点击空白处，等待详情关闭', wait=0.5)

    @operation_node(name='核对启动携带', is_start_node=True)
    def inspect_loadout(self) -> OperationRoundResult:
        """识别容器占用及装备槽，决定是否需要清空。"""
        result = self._require_clear_prepare()
        if result is not None:
            return result
        values = self._containers()
        self.observation = f'容器读数 {values}'
        if not complete_containers(values):
            self._stable_signature = None
            return self.read_again(f'容器读数不完整 {values}')
        states = [carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS]
        if None in states:
            self._stable_signature = None
            return self.read_again('无法完整识别已装备槽位')
        # 空槽图案和物品图标会持续闪动；按完整读数及各槽占用状态判断稳定。
        if not self.stable_slots((*values.values(), *states)):
            return self.read_again('等待备战格子稳定')
        self.required_slots = sum(state is True for state in states)
        self.read_misses = 0
        if zero_containers(values) and not any(states):
            return self.round_success('已是零携带')
        if all(parse_capacity_pair(values[name])[0] == 0 for name in ('背包数量', '安全箱数量')):
            return self.round_success('背包安全箱已空')
        self.before_counts = (parse_capacity_pair(values['背包数量']), parse_capacity_pair(values['安全箱数量']))
        self.before_states = tuple(states)
        return self.round_success('需要清空')

    def _storage_press(self, button: str, status: str) -> OperationRoundResult:
        if (self.pause_generation or not self.ctx.run_context.is_context_running
                or not pad_driven(self.ctx)):
            return self.transfer_fail('仓库导航已中断，请重新核对战备')
        self._stable_signature = None
        self.read_misses = 0
        if not press(self.ctx, button, 1 if button == 'x' else .12):
            return self.transfer_fail('仓库导航输入未确认送达')
        return self.round_wait(status, wait=.6)

    def _open_pad_warehouse(self) -> OperationRoundResult:
        from src.navigation.bagel import prepare_storage_focus, prepare_warehouse_visible

        if self.before_counts is None or not self.before_states:
            return self.transfer_fail('缺少备战携带读数')
        if not self._new_pad_frame():
            return self.read_again('等待仓库导航新画面')
        if self._storage_focus == '背包':
            if prepare_warehouse_visible(self, self.last_screenshot):
                self.read_misses = 0
                return self.round_success()
            return self.read_again('等待备战仓库，未重复长按')
        values = self._containers()
        focus = prepare_storage_focus(self, self.last_screenshot, values)
        if focus is None or focus == self._storage_focus:
            self._stable_signature = None
            return self.read_again('等待备战仓库焦点')
        counts = (parse_capacity_pair(values['背包数量']), parse_capacity_pair(values['安全箱数量']))
        states = tuple(carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS)
        if counts != self.before_counts or states != self.before_states:
            return self.transfer_fail('打开仓库时携带发生变化')
        if focus in self._storage_path or (self._storage_focus == '总览' and focus != '背包'):
            return self.transfer_fail('备战仓库焦点移动异常')
        if not self.stable_slots((focus, counts, states)):
            return self.round_wait('等待备战仓库焦点稳定', wait=.25)
        self._storage_path.add(focus)
        self._storage_focus = focus
        if focus == '背包':
            return self._storage_press('x', '等待备战仓库')
        if focus == '总览':
            return self._storage_press('a', '等待切换到左侧背包')
        # 第三位代理人向右经武备进入道具区，再向下到达背包总览。
        button = 'dpad_right' if focus[0] <= 1360 and focus[1] == 727 else 'dpad_down'
        return self._storage_press(button, '手柄移向背包')

    @node_from(from_name='核对启动携带', status='需要清空')
    @operation_node(name='打开备战仓库', timeout_seconds=40)
    def open_warehouse(self) -> OperationRoundResult:
        """先切回背包视图，再识别前往仓库文字，按钮只点击一次。"""
        if self._storage_pad != pad_driven(self.ctx):
            return self.transfer_fail('控制方式已改变，请重新核对战备')
        if self._storage_pad:
            return self._open_pad_warehouse()
        if self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success:
            return self.round_success()
        if not self.at_prepare():
            return self.read_again('等待备战仓库打开')
        if self.node_clicked:
            return self.read_again('已点击前往仓库，等待切换')
        if self.round_by_find_area(self.last_screenshot, '贝果-备战', '前往仓库').is_success:
            result = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-备战', '前往仓库',
                success_wait=0.5, retry_wait=0.5,
            )
            if result.is_success:
                self.node_clicked = True
                self.read_misses = 0
                return self.round_wait('等待备战仓库', wait=0.5)
            return result
        if not self.viewing_backpack:
            self.viewing_backpack = True
            # 已核对备战，数量区域无匹配文字，直接点既有区域切换视图。
            result = self.round_by_click_area('贝果-备战', '背包数量')
            if result.is_success:
                self.node_clicked = False
                return self.round_wait('切换到备战背包视图', wait=0.5)
            return self.transfer_fail('无法打开备战背包视图')
        return self.read_again('未识别前往仓库')

    @node_from(from_name='打开备战仓库')
    @operation_node(name='转存背包安全箱', screenshot_before_round=False)
    def store_contents(self) -> OperationRoundResult:
        """内容物清空后，确认仓库剩余位置足以接收所有已装备槽。"""
        if self._storage_pad != pad_driven(self.ctx) or self.pause_generation:
            return self.transfer_fail('备战仓库操作已中断')
        if self._storage_pad:
            if self._storage_focus != '背包' or self.before_counts is None:
                return self.transfer_fail('未确认从备战背包进入仓库')
            operation = BagelStoreCarried(self.ctx, prepare_counts=self.before_counts)
        else:
            operation = BagelStoreCarried(self.ctx)
        result = operation.execute()
        self.screenshot()
        if not result.success:
            return self.round_by_op_result(result)
        self.moved += result.data['moved']
        used, capacity = result.data['warehouse']
        if capacity - used < self.required_slots:
            self.screenshot()
            return self.transfer_fail(f'仓库空位不足 {used}/{capacity}，尚有 {self.required_slots} 格装备待卸')
        if self._storage_pad:
            self._stored_warehouse = (used, capacity)
            self._last_prepare_frame = self.last_screenshot_time
            self._stable_signature = None
            self._storage_path.clear()
            self._storage_focus = None
        return self.round_success()

    def _return_pad_prepare(self) -> OperationRoundResult:
        from src.navigation.bagel import prepare_storage_focus, prepare_warehouse_visible, warehouse_capacity

        if self.before_counts is None or self._stored_warehouse is None:
            return self.transfer_fail('缺少备战仓库转存结果')
        if not self._new_pad_frame():
            return self.read_again('等待仓库返回新画面')
        if not self.at_prepare():
            if self.node_clicked or not prepare_warehouse_visible(self, self.last_screenshot):
                self._stable_signature = None
                return self.read_again('等待仓库返回备战')
            if warehouse_sale_state(self.ctx, self.last_screenshot) is not None:
                return self.transfer_fail('仓库处于出售状态，停止返回备战')
            backpack = read_carried_backpack(self.ctx, self.last_screenshot)
            safe = inspect_safe_slots(self.last_screenshot, WAREHOUSE_SAFE_CENTERS)
            warehouse = parse_capacity_pair(warehouse_capacity(self, self.last_screenshot))
            if backpack is None or safe is None or warehouse is None:
                self._stable_signature = None
                return self.read_again('等待核对转存后的容器和仓库')
            if (backpack != (0, self.before_counts[0][1]) or safe.occupied
                    or safe.capacity != self.before_counts[1][1] or warehouse != self._stored_warehouse):
                return self.transfer_fail('返回前容器或仓库读数与转存结果不符')
            if not self.stable_slots(('仓库', backpack, safe, warehouse)):
                return self.round_wait('等待仓库返回按钮与容器读数稳定', wait=.25)
            self.node_clicked = True
            return self._storage_press('b', '返回备战')
        values = self._containers()
        focus = prepare_storage_focus(self, self.last_screenshot, values)
        if focus is None:
            self._stable_signature = None
            return self.read_again('等待返回备战焦点')
        if (not zero_containers(values) or (values['背包数量'], values['安全箱数量']) !=
                tuple(f'0/{capacity}' for _, capacity in self.before_counts)):
            return self.transfer_fail('返回备战后容器读数与入仓结果不符')
        states = tuple(carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS)
        if states != self.before_states:
            return self.transfer_fail('返回备战后装备占用已变化')
        if not self.stable_slots(('备战', focus, states)):
            return self.round_wait('等待返回备战画面稳定', wait=.25)
        if isinstance(focus, tuple) or not any(states):
            self._stable_signature = None
            self.read_misses = 0
            return self.round_success()
        if self._storage_focus == focus:
            return self.read_again('等待返回装备栏')
        if focus in self._storage_path:
            return self.transfer_fail('返回装备栏时焦点移动异常')
        self._storage_focus = focus
        self._storage_path.add(focus)
        return self._storage_press('b' if focus == '背包' else 'dpad_up', '返回装备栏')

    @node_from(from_name='转存背包安全箱')
    @operation_node(name='仓库返回备战', timeout_seconds=20)
    def return_prepare(self) -> OperationRoundResult:
        """备战仓库仅走普通返回。"""
        if self._storage_pad != pad_driven(self.ctx):
            return self.transfer_fail('控制方式已改变，请重新核对战备')
        if self._storage_pad:
            return self._return_pad_prepare()
        if self.at_prepare():
            self.read_misses = 0
            return self.round_success()
        if not self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success:
            return self.read_again('等待仓库返回备战')
        if self.node_clicked:
            return self.read_again('等待备战画面')
        result = self.round_by_click_area('菜单', '返回')
        if result.is_success:
            self.node_clicked = True
            return self.round_wait('已点击返回备战', wait=0.5)
        return result

    @node_from(from_name='核对启动携带', status='背包安全箱已空')
    @node_from(from_name='仓库返回备战')
    @operation_node(name='逐格卸下战备')
    def unload_next(self) -> OperationRoundResult:
        """先关闭详情，逐格核验占用；全部槽位为空且稳定后结束。"""
        if self.pending:
            self.pending_checks += 1
        result = self._require_clear_prepare()
        if result is not None:
            return result
        texts = self._containers()
        self.observation = f'容器读数 {texts}'
        backpack = parse_capacity_pair(texts['背包数量'])
        safe = parse_capacity_pair(texts['安全箱数量'])
        if backpack is None or safe is None:
            self._stable_signature = None
            return self._wait_unload('无法完整核对背包和安全箱', unknown=True)
        if backpack[0] != 0 or safe[0] != 0:
            return self.transfer_fail('卸装时背包或安全箱出现物资')
        if not all(empty_capacity(text) for text in texts.values()):
            self._stable_signature = None
            return self._wait_unload('容器零占用读数不明确', unknown=True)
        counts = (backpack, safe)
        states = tuple(carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS)
        self.observation += f'，槽位占用 {states}'
        if None in states:
            self._stable_signature = None
            return self._wait_unload('卸装槽位状态不清', unknown=True)
        # 移动焦点不会改变占用，须等同一槽的焦点在两个新画面上稳定。
        focus = None
        if pad_driven(self.ctx) and any(states) and not self.pending:
            from src.navigation.bagel import prepare_unload_focus
            focus = prepare_unload_focus(self, self.last_screenshot)
            if focus is None:
                self._stable_signature = None
                return self.read_again('等待核验备战焦点')
            if focus == self._bagel_unload_origin:
                self._stable_signature = None
                return self.read_again('等待备战焦点移动，未重复操作')
        if not self.stable_slots((*counts, *states, focus)):
            return self._wait_unload('等待卸装结果稳定', unknown=True)
        self.read_misses = 0
        if self._bagel_unload_origin is not None and (states != self.before_states or counts != self.before_counts):
            return self.transfer_fail('移动焦点时战备发生变化，未卸下物品')
        self._bagel_unload_origin = None
        if self.pending:
            if self.pending_center is None or self.before_counts is None:
                return self.transfer_fail('缺少待核验槽位或容器基准')
            pending_index = LOADOUT_CENTERS.index(self.pending_center)
            if any(state != self.before_states[index] for index, state in enumerate(states) if index != pending_index):
                return self.transfer_fail('卸装时其他槽位占用发生变化')
            if states[pending_index]:
                if counts != self.before_counts:
                    return self.transfer_fail('原装备仍在但容器数量或容量发生变化')
                if pad_driven(self.ctx):
                    return self._wait_unload('未确认手柄卸装结果，未重复操作')
                result = self._wait_unload('双击后原装备槽仍有物品')
                if (result.is_fail and self.unload_retries < MAX_UNLOAD_RETRIES
                        and self.unload_generation == self.pause_generation):
                    self.unload_retries += 1
                    self.detail_close_attempts = 0
                    label = self.source_label.split('（重试', 1)[0]
                    return self._unload(
                        self.pending_center, f'{label}（重试 {self.unload_retries}/{MAX_UNLOAD_RETRIES}）',
                    )
                return result
            before_backpack, before_safe = self.before_counts
            backpack_valid = (backpack[1] <= before_backpack[1] if pending_index == BACKPACK_SLOT_INDEX
                              else backpack == before_backpack)
            if safe != before_safe or not backpack_valid:
                return self.transfer_fail(f'卸装后容器容量变化异常 {self.before_counts} -> {counts}')
            self.finish_transfer()
        if not any(states):
            return self.round_success('战备已全部清空', data={'moved': self.moved})
        if pad_driven(self.ctx) and focus is None:
            return self.round_wait('已确认转存，等待下一格焦点', wait=0.5)
        offset = 0
        for group, centers in LOADOUT_GROUPS:
            for index, center in enumerate(centers):
                if states[offset + index]:
                    self.pending_center = center
                    self.before_counts = counts
                    self.before_states = states
                    self.unload_retries = 0
                    self.unload_generation = self.pause_generation
                    self.detail_close_attempts = 0
                    return self._unload(center, f'{group}第 {index + 1} 格')
            offset += len(centers)
        return self.transfer_fail('未找到可卸下的物品')
