# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (e49672b + v1.2.1 1975f74b)
# 路径: bagel/operation/store.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from onedragon.base.controller.drag_timing import DragTiming
from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log
from src.controls import gamepad


from ..defs import pad_driven
from ..stats import (
    QUALITY_RED,
    BagelSafeLedger,
    format_value,
)
from ..defs import LOW_YIELD_FIRST_ITEM_WAIT_SECONDS
from ..vision.slots import SLOT_EMPTY
from ..vision.item_vision import (
    is_low_priority,
    ACTION_FILL,
    ACTION_STACK,
    ACTION_SWAP,
    ITEM_TYPE_CURRENCY,
    BagelSlotMark,
    choose_store_action,
    find_stack_target,
    identify_quality,
    identify_type,
    inspect_occupied,
    stack_icon_unchanged,
)
from ..vision.item_value import read_container_value, read_item_name, read_item_worth
from ..status import publish_status, safe_progress
from ..red_collection import normalize_item_name
from ..vision.pad_transfer import pad_store_to_safe, scan_grid_item_values
from ..vision.quantity import read_quantity
from ..vision.search_panel import SearchPanelGuard, fresh_search_frame
from ..vision.search_progress import BagelSearchProgress
from ..vision.slots import (
    SAFE_SLOT_CENTERS,
    SLOT_ITEM,
    inspect_safe_slots,
    locate_result_centers,
    result_slot_states,
    slot_occupied,
    slot_state,
    swap_visually_ok,
    transfer_visually_ok,
)
from .operation import BagelOperation

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

_DEST_LABEL: dict[str, str] = {
    ACTION_FILL: '安全箱',
    ACTION_SWAP: '安全箱对换',
    ACTION_STACK: '安全箱叠放',
}
# 源格物品搬不动时返回的状态。节点边声明和返回值共用同一个常量：两处写错的字符串
# 不会报错，只会让框架找不到下一个节点、把「跳过这一格」静默当成整步结束。
_STATUS_SKIP_SLOT: str = '跳过不入箱的格子'
# 叠放没成、已经恢复原位置，回挑选节点重新挑；不能留在核对节点，那里没有待核对数据。
_STATUS_RESELECT: str = '重新挑选'


class BagelStoreSafe(BagelOperation):
    """将金币以外的结果装入安全箱，完成后保留面板供独立关闭步骤处理。"""

    STATUS_EMPTY: str = '无可入箱物品'
    STATUS_DONE: str = '已装入安全箱'
    # 保留物品搬运的前后台时序，不依赖公共拖拽默认值。
    FOREGROUND_DRAG_TIMING: DragTiming = DragTiming(
        press_wait=0.3, move_duration=0.3, release_wait=0.2,
    )
    BACKGROUND_DRAG_TIMING: DragTiming = DragTiming(
        press_wait=0.02, move_duration=0.6, release_wait=0.2,
    )
    # 拖拽后画面无变化时的重拖上限。搜索出高价值物品时游戏会先播一段加载动画，
    # 画面更新滞后于点击，一次重试不够；失败三次就把这一格记为不可入箱并跳过，
    # 不停机（金币本来就不进安全箱，别的物品也可能被游戏拒绝搬运）。
    DRAG_REPEAT_LIMIT: int = 3
    # 连续这么多件物品搬不动就不再往下磨：报局内流程失败，交给正式应用退出本局、
    # 结算后重开。一件搬不动只跳过该格；连续两件都搬不动，多半是这一局的面板或
    # 交互已经不对，继续磨只会把整局时间耗光。
    CONSECUTIVE_FAILURE_LIMIT: int = 2
    # 连续等不到稳定画面的时长上限（秒）。按时间而不是帧数计，轮询间隔改了也不变。
    # 面板刚打开、以及拖拽后物品落地都有动画，留足时间；每次发出拖拽前会清零，
    # 所以这是「一件物品一次」的预算，不会跨件累计。
    PANEL_WAIT_SECONDS: float = 4.5
    # 等面板判稳、等结果格揭示、等安全箱格子明确时的轮询间隔（秒）。
    # 这些判据都要「两张新截图一致」，间隔只决定多快拿到下一张图，不放宽判据。
    PANEL_POLL_SECONDS: float = 0.1
    # 安全箱格子不明时额外复查的帧数上限。
    SAFE_UNKNOWN_ROUNDS_LIMIT: int = 5
    # 拖拽松手后到回读画面的等待（秒）。核对节点自己要求两帧稳定，这里只跳过最明显的落地动画。
    AFTER_DRAG_WAIT: float = 0.3
    # 判「搜查被打断」要连续这么多帧都成立：单帧同时满足「面板没就绪 + 无标题 +
    # 无大保险提示 + 能看到普通攻击键」时，物品落地动画或 HUD 遮挡也会让四个条件
    # 短暂同时成立，实测因此误判过两局（面板明明开着、格子里已经识别出物品）。
    # 真的被打断会一直成立，多等一帧不会漏判。
    INTERRUPT_ROUNDS_LIMIT: int = 2
    # 无确认进展与总用时分别限制；进展不能刷新总用时。
    # 2026-11-27 手柄转存路径每件物品要 3-6 秒（网格导航+RS+按钮核实逐步截图），
    # 比鼠标拖拽慢一个量级；大容器 5-10 件的总预算按 60 秒取。
    NO_PROGRESS_SECONDS: float = 10.0
    TOTAL_TIMEOUT_SECONDS: float = 60.0
    # 亮度和有效角标同时满足后，先留出揭示收尾时间，再用新截图复核。
    ITEM_READY_DELAY: float = 0.1

    def __init__(
        self, ctx: ZContext, blueprint_priority: bool = True,
        ledger: BagelSafeLedger | None = None,
        collect_quality: str | None = None,
        min_profit: int = 0,
        target_profit: int = 0,
        earned_profit: int = 0,
        missing_targets: Iterable[str] | None = None,
    ) -> None:
        """按传入的优先级和品质过滤收集当前容器，不关闭面板，也不补做交互。

        Args:
            ctx: 运行上下文。
            blueprint_priority: 蓝图是否优先入箱。
            ledger: 本局安全箱物品账本；记录核实价值并供退出前最低收益守卫核对。
            collect_quality: 只允许该品质入箱（红品收集模式为 Z）；None 不限品质。
            min_profit: 最低收益目标，仅用于状态栏实时显示进度。
            missing_targets: 红品收集中尚未拥有、应高于价值优先的红色物品名。
        """
        super().__init__(ctx, op_name='贝果-装入安全箱', timeout_seconds=self.TOTAL_TIMEOUT_SECONDS)
        self.blueprint_priority: bool = blueprint_priority
        self.ledger: BagelSafeLedger | None = ledger
        self.low_priority = None
        self.auction_card_capped = False
        self._clear_low_yield_rules()
        self.collect_quality: str | None = collect_quality
        self.min_profit: int = max(0, int(min_profit or 0))
        self.target_profit: int = max(0, int(target_profit or 0))
        self.earned_profit: int = max(0, int(earned_profit or 0))
        self.missing_targets: frozenset[str] = frozenset(
            normalize_item_name(name) for name in (missing_targets or ()) if normalize_item_name(name)
        )
        self._filtered_count: int = 0
        self._navigation_epoch = 0
        self._panel_epoch = 0
        self._input_mode: bool | None = None
        self.moved: int = 0
        self.acted: bool = False
        self._ledger_pending = False
        self._pending_before: MatLike | None = None
        self._pending_source: Point | None = None
        self._pending_source_index: int | None = None
        self._pending_destination: Point | None = None
        self._pending_kind: str | None = None
        self._swap_seen: set[int] = set()
        self._stack_blocked: set[tuple[int, int]] = set()
        """试过叠放却变成对换的（结果格, 安全箱格）；同一容器里不再重试这一对。"""
        self._unstorable: set[int] = set()
        self._consecutive_failures: int = 0
        self._drag_repeated: int = 0
        self._left_grid_waited: bool = False
        self._search_progress: BagelSearchProgress = BagelSearchProgress()
        self._progress_centers: tuple[tuple[float, float], ...] = ()
        self._result_layout_changed: bool = False
        self._finish_snapshot: str | None = None
        self._finish_frame_time: float | None = None
        self._logged_progress: str | None = None
        self._result_centers: tuple[Point, ...] = ()
        self._logged_items: dict[str, tuple[tuple[int, str, str], ...]] = {}
        self._value_cache: dict[int, tuple[str, str, int | None]] = {}
        self._name_cache: dict[int, tuple[str, str, str | None]] = {}
        self._value_attempts: dict[tuple[int, str, str], int] = {}
        self._pending_item_value: int | None = None
        self._pending_item_name: str | None = None
        self._pending_mark: BagelSlotMark | None = None
        self._pending_container_before: int | None = None
        self._filtered_count = 0
        self._panel_guard: SearchPanelGuard = SearchPanelGuard()
        self._panel_wait_since: float | None = None
        """连续等不到稳定画面的起点（operation_usage_time）；None 表示没有在等。"""
        self._interrupt_rounds: int = 0
        self._safe_unknown_rounds: int = 0
        self._paused_usage_time: float | None = None
        self._first_pause_start_time: float | None = None

    @property
    def operation_usage_time(self) -> float:
        """暂停期间冻结用时，避免框架在处理暂停前先触发总超时。"""
        if self._paused_usage_time is not None:
            return self._paused_usage_time
        return super().operation_usage_time

    def handle_pause(self) -> None:
        """冻结用时并保留首次暂停起点，节点结束后的重复回调不能缩短暂停时长。"""
        if self._paused_usage_time is None:
            self._paused_usage_time = super().operation_usage_time
            self._first_pause_start_time = self.pause_start_time
        elif self._first_pause_start_time is not None:
            # 框架每次 _on_pause 都重写起点；恢复首次起点，供 _on_resume 完整扣除。
            self.pause_start_time = self._first_pause_start_time
        self._navigation_epoch += 1
        self._panel_guard.reset(self.last_screenshot_time)
        self._finish_snapshot = None
        self._finish_frame_time = None
        self._interrupt_rounds = 0
        self._panel_wait_since = None
        super().handle_pause()

    def handle_resume(self) -> None:
        """框架按首次起点扣除暂停时间后，再清空本轮冻结状态。"""
        self._paused_usage_time = None
        self._first_pause_start_time = None
        super().handle_resume()

    def handle_init(self) -> None:
        """每次执行清空已装入计数与待核对拖拽。"""
        super().handle_init()
        self._paused_usage_time = None
        self._first_pause_start_time = None
        self._input_mode = pad_driven(self.ctx)
        self._panel_epoch = self._navigation_epoch
        self.moved = 0
        self.acted = False
        self._clear_pending()
        self._swap_seen = set()
        self._stack_blocked = set()
        self._unstorable = set()
        self._consecutive_failures = 0
        self._drag_repeated = 0
        self._left_grid_waited = False
        self._search_progress = BagelSearchProgress()
        self._progress_centers = ()
        self._result_layout_changed = False
        self._finish_snapshot = None
        self._finish_frame_time = None
        self._logged_progress = None
        self._result_centers = ()
        self._logged_items.clear()
        self._value_cache = {}
        self._name_cache = {}
        self._value_attempts = {}
        self._pending_item_value = None
        self._pending_item_name = None
        self._pending_mark = None
        self._pending_container_before = None
        self._filtered_count = 0
        self._panel_guard = SearchPanelGuard()
        self._panel_wait_since = None
        self._interrupt_rounds = 0
        self._safe_unknown_rounds = 0

    def _check_search_panel(self) -> OperationRoundResult | None:
        """搜查和拖后回读共用门槛；中断优先，未知画面有界等待。

        `_panel_wait_since` 是「连续等不到稳定画面」的起点，**每次发出拖拽
        前都会清零**（见 `_drag_item`）。之前它只在守卫通过时清零，于是开局
        等面板铺开的时间会被一直记着，拖完一件后再等一会就累积越过上限，
        在画面完全正常的情况下误报「搜查面板状态持续不明」。
        """
        if self._input_mode is None:
            self._input_mode = pad_driven(self.ctx)
        elif self._input_mode != pad_driven(self.ctx):
            self._clear_pending()
            return self.round_fail('搜查期间操作方式变化，停止搬运')
        if not self._panel_guard.is_new(self.last_screenshot_time):
            return self._check_collection_deadline() or self._wait_for_panel()
        if self.last_screenshot is None or self.last_screenshot.shape != (1080, 1920, 3):
            self._panel_guard.reset(self.last_screenshot_time)
            return self._check_collection_deadline() or self._wait_for_panel()
        epoch = self._navigation_epoch
        status = self.result_fail_status()
        if status is not None:
            self._clear_pending()
            return self.round_fail(status)
        deadline = self._check_collection_deadline()
        if deadline is not None:
            return deadline
        if not self._search_ready():
            self._panel_guard.reset(self.last_screenshot_time)
            interrupted = (
                not self._has_search_title()
                and not self.round_by_find_area(
                    self.last_screenshot, '贝果-局内', '大保险解锁提示',
                ).is_success
                and self.in_run_hud()
            )
            if interrupted:
                self._interrupt_rounds += 1
                if self._interrupt_rounds >= self.INTERRUPT_ROUNDS_LIMIT:
                    self._clear_pending()
                    return self.round_fail(self.STATUS_INTERRUPTED)
            else:
                self._interrupt_rounds = 0
        else:
            # 面板已就绪就不算「连续被打断」，不管这一帧稳不稳：
            # 否则「打断 → 就绪但未稳定 → 打断」会被当成两次连续打断而中止转存。
            self._interrupt_rounds = 0
            if self._observe_panel():
                centers = self._panel_guard.result_centers
                if centers is not None and epoch == self._navigation_epoch:
                    self._result_centers = centers
                    self._panel_epoch = epoch
                    self._panel_wait_since = None
                    return None
        if self._result_layout_changed:
            self._clear_pending()
            return self.round_recoverable_fail('结果格位置变化，无法沿用本次搜查登记')
        return self._wait_for_panel()

    def _wait_for_panel(self) -> OperationRoundResult:
        now = self.operation_usage_time
        if self._panel_wait_since is None:
            self._panel_wait_since = now
        if now - self._panel_wait_since < self.PANEL_WAIT_SECONDS:
            return self.round_wait('等待搜查面板到位并稳定', wait=self.PANEL_POLL_SECONDS)
        self._clear_pending()
        return self._give_up('搜查面板状态持续不明')

    def _observe_panel(self) -> bool:
        """按「全部拾取」按钮的位置定排数，再核对格心与画面稳定。

        小容器（公文包这类）只有一排结果格，按钮贴在那一排下方，y≈343；
        大容器（电子保险箱这类）两排，按钮被挤到 y≈501。排数认不出来时不
        猜测，先继续等下一帧。
        """
        if not self._panel_guard.is_new(self.last_screenshot_time):
            return False
        rows = self._result_rows()
        if rows is None:
            self._panel_guard.reset(self.last_screenshot_time)
            return False
        stable = self._panel_guard.observe(self.last_screenshot, self.last_screenshot_time, rows)
        centers = self._panel_guard.result_centers
        if centers is None:
            return False
        key = tuple(point.tuple() for point in centers)
        if key != self._progress_centers:
            if self._search_progress.registered:
                self._result_layout_changed = True
                return False
            self._progress_centers = key
            self._search_progress = BagelSearchProgress()
        # 初始定位期间保留加载证据；拖后只读稳定画面，避免移动图标污染空格。
        if not self._search_progress.registered or stable:
            self._search_progress.observe(
                result_slot_states(self.last_screenshot, centers),
                self.last_screenshot_time, self.operation_usage_time,
            )
        return stable

    def _result_rows(self) -> int | None:
        """结果格排数：单行按钮在上、双行按钮在下，两者位置不重叠。"""
        single = self._has('全部拾取_单行')
        double = self._has('全部拾取_双行')
        if single == double:
            return None
        return 1 if single else 2

    def _check_collection_deadline(self) -> OperationRoundResult | None:
        """等待、拖前和拖后都检查期限，确认进展不延长总用时。

        有拖拽待核对时只查总用时，不查无进展：搬运成功要等核对节点回读画面才算
        进展，先查无进展会在读到成功证据前就判失败，把已经入箱的这一件和面板里
        刚揭示的物品一起丢下（#71）。核对本身有重拖、等面板和安全箱不明的次数
        上限，再加总用时兜底，不会因此卡住。
        """
        elapsed = self.operation_usage_time
        if elapsed >= self.TOTAL_TIMEOUT_SECONDS:
            self._clear_pending()
            return self.round_fail(self.STATUS_TIMEOUT)
        if self._pending_source_index is not None:
            return None
        progress_time = self._search_progress.last_progress_time
        if progress_time is not None and elapsed - progress_time >= self.NO_PROGRESS_SECONDS:
            log.warning(
                '贝果搜查连续 %.0f 秒无确认进展：%s',
                self.NO_PROGRESS_SECONDS, self._search_progress.summary(),
            )
            self._clear_pending()
            return self.round_recoverable_fail(f'搜查连续{self.NO_PROGRESS_SECONDS:.0f}秒无确认进展')
        return None

    def _finish_collection(self, status: str) -> OperationRoundResult:
        """全部格子定论且下一张新截图复核一致，才正常完成收集。"""
        progress = self._search_progress
        if (not fresh_search_frame(self.last_screenshot_time, self._finish_frame_time)
                or progress.frame_time != self.last_screenshot_time):
            return self.round_wait('等待收尾前的新截图复核', wait=0.1)
        if not progress.registered or progress.pending or self._pending_source_index is not None:
            self._finish_snapshot = None
            self._finish_frame_time = None
            return self.round_wait('等待结果格揭示并确认', wait=self.PANEL_POLL_SECONDS)
        snapshot = progress.summary()
        if self._finish_snapshot != snapshot or self._finish_frame_time is None:
            self._finish_snapshot = snapshot
            self._finish_frame_time = self.last_screenshot_time
            return self.round_wait('等待收尾前的新截图复核', wait=0.1)
        self._record_safe_items()
        deadline = self._check_collection_deadline()
        if deadline is not None:
            return deadline
        self._publish_container_summary()
        for index in progress.confirmed:
            if index not in progress.handled:
                progress.mark_handled(index, '按优先级保留', self.operation_usage_time)
        log.info('贝果搜查完成：%s', progress.summary())
        return self.round_success(status, data={'moved': self.moved})

    def _wait_for_safe_slots(self) -> OperationRoundResult:
        """未知格有限次额外复查；等待期间保留拖拽基线，不发送输入。"""
        self._safe_unknown_rounds += 1
        if self._safe_unknown_rounds <= self.SAFE_UNKNOWN_ROUNDS_LIMIT:
            return self.round_wait('安全箱格子暂不明确，等待下一帧', wait=self.PANEL_POLL_SECONDS)
        self._clear_pending()
        return self.round_fail('安全箱格子状态不明，停止并保留现场')

    def _search_ready(self) -> bool:
        """搜查面板与安全箱同时可见才允许拖拽；箱子与电子保险箱标题均可。"""
        title_ok = self._has('搜查容器标题') or self._has('电子保险箱标题')
        return title_ok and self._has('搜查安全箱') and self._result_rows() is not None

    def _log_recognized_items(self, area: str, marks: list[BagelSlotMark]) -> None:
        """首次识别或格号、种类、品质变化时记录，避免等待期间重复打印。"""
        items = tuple((mark.index, mark.item_type, mark.quality) for mark in marks)
        if self._logged_items.get(area) == items:
            return
        previous = {index: (kind, quality) for index, kind, quality in self._logged_items.get(area, ())}
        current = {index: (kind, quality) for index, kind, quality in items}
        details: list[str] = []
        for index, (kind, quality) in current.items():
            if previous.get(index) == (kind, quality):
                continue
            before = previous.get(index)
            change = f'（原种类={before[0]}，品质={before[1]}）' if before else ''
            details.append(f'格 {index + 1}：种类={kind}，品质={quality}{change}')
        for index in sorted(previous.keys() - current.keys()):
            details.append(f'格 {index + 1}：不再进入本轮物品识别')
        self._logged_items[area] = items
        log.info('贝果物品识别：%s，当前 %s 格；%s', area, len(items), '；'.join(details) or '无已识别物品')

    def _ready_results(self, results: list[BagelSlotMark]) -> list[BagelSlotMark]:
        """确认结果格类型，金币记为已跳过，其他物品交给原优先级选择。"""
        ready: list[BagelSlotMark] = []
        for mark in self._search_progress.ready_items(results, self.operation_usage_time):
            if mark.item_type == ITEM_TYPE_CURRENCY:
                self._search_progress.mark_handled(
                    mark.index, '金币跳过', self.operation_usage_time,
                )
            elif mark.index not in self._swap_seen:
                ready.append(mark)
        snapshot = self._search_progress.summary()
        if snapshot != self._logged_progress:
            log.info('贝果搜查登记：%s', snapshot)
            self._logged_progress = snapshot
        return ready

    def _cached_result_value(self, mark: BagelSlotMark) -> int | None:
        """取本容器已扫描的目标格价值；类型或品质变了即视为无效。"""
        cached = self._value_cache.get(mark.index)
        if cached is None or cached[:2] != (mark.item_type, mark.quality):
            return None
        return cached[2]

    def _cached_result_name(self, mark: BagelSlotMark) -> str | None:
        """取本容器聚焦时 OCR 到的物品名；类型或品质改变了即视为无效。"""
        cached = self._name_cache.get(mark.index)
        if cached is None or cached[:2] != (mark.item_type, mark.quality):
            return None
        return cached[2]

    def _missing_target_priority(self, mark: BagelSlotMark) -> int:
        """未拥有的红品目标返回 1，其余 0；名称未读到时按 0，不猜。"""
        if not self.missing_targets:
            return 0
        name = self._cached_result_name(mark)
        if name and normalize_item_name(name) in self.missing_targets:
            return 1
        return 0

    def _ensure_result_values(self, results: list[BagelSlotMark]) -> None:
        """在有空安全箱格时逐格聚焦读取候选总价值，供价值优先挑选使用。

        只发送方向键/RS，不按 A。每格最多读两次；读不出记 None，调用方按原优先级
        处理且退出前最低收益守卫不会把未知值当 0 放行。
        """
        if not pad_driven(self.ctx) or len(results) <= 1:
            return
        rows = self._result_rows()
        centers = self._result_centers
        if rows is None or not centers:
            return
        missing: list[BagelSlotMark] = []
        for mark in results:
            key = (mark.index, mark.item_type, mark.quality)
            cached = self._value_cache.get(mark.index)
            if cached is not None and cached[:2] == (mark.item_type, mark.quality):
                if cached[2] is not None or self._value_attempts.get(key, 0) >= 2:
                    continue
            missing.append(mark)
        if not missing:
            return
        expected = tuple(point.tuple() for point in centers)
        last_stamp = self.last_screenshot_time
        marks_by_index = {mark.index: mark for mark in missing}
        container_value = read_container_value(self.ctx, self.last_screenshot)

        def capture():
            nonlocal last_stamp
            stamp, frame = self.ctx.controller.screenshot()
            if (frame is None or type(stamp) not in (int, float)
                    or stamp <= last_stamp or frame.shape != (1080, 1920, 3)):
                return None
            located = locate_result_centers(frame, rows)
            if located is None or tuple(point.tuple() for point in located) != expected:
                return None
            last_stamp = stamp
            return frame

        def press(button: str) -> bool:
            if not self._input_active() or not pad_driven(self.ctx):
                return False
            return gamepad.press(self.ctx, button)

        def value_reader(frame: MatLike, index: int) -> int | None:
            mark = marks_by_index.get(index)
            name = read_item_name(self.ctx, frame)
            if mark is not None and name:
                self._name_cache[index] = (mark.item_type, mark.quality, name)
            worth = read_item_worth(self.ctx, frame, centers[index])
            if worth is not None and container_value is not None and worth.total > container_value:
                log.warning('贝果结果格 %s 估值 %s 超过容器产出 %s，忽略本次读数',
                            index + 1, worth.total, container_value)
                return None
            if worth is not None or name:
                item = f'{mark.quality}{mark.item_type} ' if mark is not None else ''
                name_note = f'「{name}」' if name else ''
                count = (
                    f'（单价 {format_value(worth.unit_value)}×{worth.count}）'
                    if worth is not None and worth.count and worth.count > 1 else ''
                )
                total_note = f'总值 {format_value(worth.total)}' if worth is not None else '价值未读出'
                target_note = '｜未拥有红品'
                if not (name and normalize_item_name(name) in self.missing_targets):
                    target_note = ''
                publish_status(
                    f'结果格 {index + 1} 估值：{item}{name_note}{total_note}{count}{target_note}',
                    phase='价值比较', kind='bagel_value',
                )
            return worth.total if worth is not None else None

        scanned = scan_grid_item_values(
            self.ctx,
            sorted(mark.index for mark in missing),
            tuple(centers),
            rows,
            screenshot=capture,
            press=press,
            value_reader=value_reader,
        )
        notes: list[str] = []
        for mark in missing:
            key = (mark.index, mark.item_type, mark.quality)
            self._value_attempts[key] = self._value_attempts.get(key, 0) + 1
            value = scanned.get(mark.index)
            self._value_cache[mark.index] = (mark.item_type, mark.quality, value)
            notes.append(f'格 {mark.index + 1}={format_value(value)}' if value is not None
                         else f'格 {mark.index + 1}=未读出')
        if scanned:
            log.info('贝果结果格估值：%s', '；'.join(notes))
            summary_parts = []
            for mark in sorted(missing, key=lambda item: item.index):
                value = scanned.get(mark.index)
                summary_parts.append(
                    f'格{mark.index + 1} {mark.quality}{mark.item_type} '
                    + (format_value(value) if value is not None else '未读出')
                )
            publish_status(
                '结果格估值汇总：' + '｜'.join(summary_parts)
                + f'｜安全箱 {self._safe_progress_text()}',
                phase='价值比较', kind='bagel_value_summary',
            )
        else:
            log.warning('贝果结果格估值失败，保留原优先级：%s', '；'.join(notes))
            publish_status(
                f'结果格估值失败，保留原优先级｜安全箱 {self._safe_progress_text()}',
                phase='价值比较', kind='bagel_value_summary',
            )

    def _pending_observed_value(self) -> int | None:
        """入箱确认帧上的价值：详情合计与产出价值减少量冲突时以产出价值差为准。

        容器产出价值在单件搬运前后只应减少该件的价值，是同一容器面板的总账；
        详情标题下的金币行是单行 OCR，实机出现过 3420 被读成 342000（百倍）而
        产出价值仅减少 3420。两者都有且不一致时采用产出价值差并记录告警。
        """
        observed = self._pending_item_value
        delta_value: int | None = None
        before = self._pending_container_before
        if before is not None and self.last_screenshot is not None:
            after = read_container_value(self.ctx, self.last_screenshot)
            if after is not None and after <= before:
                delta = before - after
                if delta > 0:
                    delta_value = delta
        if observed is not None and delta_value is not None and observed != delta_value:
            log.warning(
                '贝果入箱估值差异：详情合计 %s，产出价值减少 %s；采用产出价值差',
                format_value(observed), format_value(delta_value),
            )
            return delta_value
        if observed is not None:
            return observed
        return delta_value

    @node_from(from_name='核对入箱变化', status=_STATUS_SKIP_SLOT)
    @node_from(from_name='核对入箱变化', status=_STATUS_RESELECT)
    @node_from(from_name='核对入箱变化', status='继续装入')
    @operation_node(name='逐件装入安全箱', is_start_node=True)
    def store_next(self) -> OperationRoundResult:
        """每次只拖一件并回读；装不下的留在搜索结果中。"""
        panel_result = self._check_search_panel()
        if panel_result is not None:
            return panel_result
        screen = self.last_screenshot
        states = self._search_progress.states
        # 底部文字在揭示闪光结束前就可能变亮，所有候选还必须匹配有效角标。
        # 已确认格可以先处理；角标未确认的格子即使暂时掉回空档，也不能用于收尾。
        results = inspect_occupied(
            screen,
            self._result_centers,
            [index for index, state in enumerate(states) if state == SLOT_ITEM],
        )
        self._log_recognized_items('结果区', results)
        results = self._ready_results([
            mark for mark in results if mark.index not in self._unstorable
        ])
        if not self.moved and not self.acted:
            skipped = self._check_low_yield_count() or self._check_low_yield_first_item()
            if skipped is not None:
                return skipped
        results = self._filter_results_for_mode(results)
        # 有空安全箱格时先等全部结果格揭示并确认，才能在同一容器的全部候选间
        # 按实际价值比较；提前行动会先占用格子，后续高价物品只能留在容器。
        safe_now = inspect_safe_slots(screen)
        if (pad_driven(self.ctx) and safe_now is not None and safe_now.empty
                and self._search_progress.pending):
            deadline = self._check_collection_deadline()
            if deadline is not None:
                return deadline
            publish_status(
                f'{self._container_label()}等待全部结果格揭示后比较价值 · '
                f'已确认 {len(self._search_progress.confirmed)} 格 · '
                f'待确认 {len(self._search_progress.pending)} 格｜安全箱 {self._safe_progress_text()}',
                phase='价值比较', kind='bagel_wait',
            )
            return self.round_wait('等待全部结果格揭示并确认后比较价值', wait=self.PANEL_POLL_SECONDS)
        if not results:
            if inspect_safe_slots(screen) is None:
                return self._wait_for_safe_slots()
            self._safe_unknown_rounds = 0
            status = self.STATUS_DONE if self.moved or self.acted else self.STATUS_EMPTY
            return self._finish_collection(status)
        safe = inspect_safe_slots(screen)
        if safe is None:
            return self._wait_for_safe_slots()
        safes = inspect_occupied(screen, SAFE_SLOT_CENTERS, safe.occupied)
        self._log_recognized_items('安全箱', safes)
        if pad_driven(self.ctx) and safe.empty:
            self._ensure_result_values(results)
        choice = choose_store_action(
            results,
            safes,
            safe.empty,
            self.blueprint_priority,
            stack_target=lambda mark: find_stack_target(screen, mark, safes, self._stack_blocked),
            quantity=lambda mark: read_quantity(self.ctx, screen, mark.center),
            value_of=self._cached_result_value if pad_driven(self.ctx) else None,
            auction_card_capped=self.auction_card_capped,
            preferred_of=self._missing_target_priority if self.missing_targets else None,
        )
        if choice is None:
            self._safe_unknown_rounds = 0
            return self._finish_collection(self.STATUS_DONE)
        if choice.kind == ACTION_SWAP and pad_driven(self.ctx):
            # 手柄模式对换不可用，跳过不计失败。2026-11-29 probe 实锤：安全箱满时
            # 「放入安全箱」按 A 是空操作（焦点两次核实后按下，两格外观无任何变化，
            # 也无对换选格界面/弹窗——按完焦点直接回网格），手柄面板没有任何指定
            # 置换目标格的手段。试也试不出来，反而每件耗两次空按约 6 秒、把焦点
            # 卡死在按钮区连累后续物品，再叠进连续失败计数把整局判死——零携带
            # 模式安全箱只有 1 格，第 1 件之后每件都是对换候选，必爆。
            # 跳过的物品留在容器里，由「全部拾取」扫进背包，与前台对换成功后
            # 置换落回容器再被扫进背包是同一终态；成功局结算照入仓库。
            give_up = self._skip_source(
                choice.source_index, '手柄模式安全箱对换不可用', count_failure=False,
            )
            if give_up is not None:
                return give_up
            return self.round_wait('手柄模式安全箱对换不可用，跳过该格（物品随全部拾取入背包）', wait=0.2)
        self._finish_snapshot = None
        self._finish_frame_time = None
        source = self._result_centers[choice.source_index]
        destination = SAFE_SLOT_CENTERS[choice.dest_index]
        # 等待后重新截图，复核面板、亮度与角标；通过后才登记对换并发送拖拽。
        recheck = self._recheck_source(choice.source_index, choice.mark.item_type)
        if recheck is not None:
            return recheck
        current_safe = inspect_safe_slots(self.last_screenshot)
        if current_safe is None:
            return self._wait_for_safe_slots()
        self._safe_unknown_rounds = 0
        if current_safe.locked != safe.locked:
            return self.round_fail('拖拽前安全箱开放格变化，停止并保留现场')
        eligible = current_safe.empty if choice.kind == ACTION_FILL else current_safe.occupied
        if choice.dest_index not in eligible:
            return self.round_wait('目标格状态变化，重新挑选', wait=0.2)
        if identify_quality(self.last_screenshot, source) != choice.mark.quality:
            return self.round_wait('源格品质变化，重新挑选', wait=0.2)
        if choice.kind != ACTION_FILL:
            # 占用状态相同也可能已经换物。重新识别两端，复核叠放图标或对换收益。
            current = self.last_screenshot
            targets = inspect_occupied(current, SAFE_SLOT_CENTERS, [choice.dest_index])
            verified = choose_store_action(
                [choice.mark], targets, (), self.blueprint_priority,
                stack_target=lambda mark: find_stack_target(current, mark, targets, self._stack_blocked),
                quantity=lambda mark: read_quantity(self.ctx, current, mark.center),
            )
            if verified is None or verified.kind != choice.kind or verified.dest_index != choice.dest_index:
                return self.round_wait('入箱条件变化，重新挑选', wait=0.2)
            choice = verified
            safes = targets
        deadline = self._check_collection_deadline()
        if deadline is not None:
            return deadline
        if choice.kind == ACTION_SWAP:
            self._swap_seen.add(choice.source_index)
        self._pending_item_value = self._cached_result_value(choice.mark)
        self._pending_item_name = self._cached_result_name(choice.mark)
        self._pending_mark = choice.mark
        chosen = self._pending_item_value
        target_label = '未拥有红品' if self._missing_target_priority(choice.mark) else '普通入箱'
        name_label = f'「{self._pending_item_name}」' if self._pending_item_name else ''
        publish_status(
            f'入箱选择（{target_label}）：{choice.mark.quality}{choice.mark.item_type}{name_label} '
            f'{format_value(chosen) if chosen is not None else "价值未核实"} → '
            f'安全箱 {choice.dest_index + 1} 格（{_DEST_LABEL[choice.kind]}）'
            f'｜安全箱 {self._safe_progress_text()}',
            phase='入箱', kind='bagel_choice',
        )
        self._pending_container_before = read_container_value(self.ctx, self.last_screenshot)
        self._pending_before = self.last_screenshot.copy()
        self._pending_source = source
        self._pending_source_index = choice.source_index
        self._pending_destination = destination
        self._pending_kind = choice.kind
        self._drag_repeated = 0
        self._left_grid_waited = False
        previous_item = next((mark for mark in safes if mark.index == choice.dest_index), None)
        destination_item = (
            f'{previous_item.quality} {previous_item.item_type}' if previous_item is not None else '空格'
        )
        value_note = (
            f'，估值={format_value(self._pending_item_value)}'
            if self._pending_item_value is not None else ''
        )
        log.info(
            '贝果入箱：%s %s 结果格 %s %s -> %s格 %s %s；选择时目标=%s，蓝图优先=%s%s%s',
            choice.mark.quality, choice.mark.item_type, choice.source_index + 1, source.tuple(),
            _DEST_LABEL[choice.kind], choice.dest_index + 1, destination.tuple(),
            destination_item, self.blueprint_priority, choice.quantity_note(), value_note,
        )
        if self.ledger is not None:
            self.ledger.start_transfer(
                choice.dest_index, (choice.mark.item_type, choice.mark.quality), action=choice.kind,
                name=self._pending_item_name,
            )
            self._ledger_pending = True
        if not self._drag_item(source, destination, kind=choice.kind):
            if not self._input_active():
                self._clear_pending()
                self._swap_seen.discard(choice.source_index)
                self._search_progress.invalidate(choice.source_index)
                return self.round_wait('等待恢复后重新核对物品', wait=self.PANEL_POLL_SECONDS)
            failure = self._skip_source(choice.source_index, '未确认放入安全箱')
            return failure or self.round_wait('未发送转存，改选其它物品', wait=0.2)
        return self.round_success('已拖拽一件', wait=self.AFTER_DRAG_WAIT)

    def _recheck_source(self, source_index: int, expected_type: str) -> OperationRoundResult | None:
        """亮度和角标达标后延迟 0.1 秒，复核仍可处理才发送拖拽。

        新截图须重新通过面板检查，底部仍须有物品且角标类型保持一致。
        复核失效只等待或重新挑选，不消耗搬运重试次数。
        """
        before_time = self.last_screenshot_time
        before_center = self._result_centers[source_index]
        time.sleep(self.ITEM_READY_DELAY)
        self.screenshot()
        if not fresh_search_frame(before_time) or not fresh_search_frame(self.last_screenshot_time, before_time):
            return self.round_wait('等待拖拽前的新截图', wait=self.ITEM_READY_DELAY)
        panel_result = self._check_search_panel()
        if panel_result is not None:
            return panel_result
        if source_index >= len(self._result_centers):
            return self.round_wait('结果格数量变化，重新挑选', wait=0.2)
        source = self._result_centers[source_index]
        if source.tuple() != before_center.tuple():
            return self.round_wait('结果格位置变化，重新挑选', wait=0.2)
        if slot_state(self.last_screenshot, source) != SLOT_ITEM:
            self._search_progress.invalidate(source_index)
            return self.round_wait('源格亮度未达标，等待重新确认', wait=0.2)
        item_type = identify_type(self.last_screenshot, source)
        if item_type != ITEM_TYPE_CURRENCY:
            if item_type != expected_type:
                self._search_progress.invalidate(source_index)
                return self.round_wait('源格角标类型变化，重新挑选', wait=0.2)
            return None
        give_up = self._skip_source(source_index, '金币不占安全箱')
        if give_up is not None:
            return give_up
        # 挑选就在本节点里，跳过之后留在本节点重新挑；返回带状态的成功会让框架
        # 去找「逐件装入安全箱」出发的边，找不到就当成整步结束，剩下的物品全丢。
        return self.round_wait('金币不占安全箱，改选其它物品', wait=0.2)

    def _skip_source(self, source_index: int, reason: str, *, count_failure: bool = True) -> OperationRoundResult | None:
        """记下搬不动的源格并跳过，不因此中断整局。

        一件搬不动就停机，代价远大于把它留在搜索结果里：金币本来就不进安全箱，
        其它物品也可能被游戏拒绝搬运。跳过之后继续装剩下的物品，全部跳完时由
        逐件装入安全箱按正常完成收尾。

        当场复核到金币的不算失败（金币不占安全箱，本来就不该搬），也不计入连续
        失败；其它原因才算，连续失败到上限就返回 _give_up 的结果退出本局重开。
        ``count_failure=False`` 用于「根本不可能成功」的跳过（手柄模式对换不可用——
        平台限制而不是搬运失败），不计入连续失败。
        返回 None 表示只是跳过这一格，怎么继续由调用方决定（见 `_recheck_source`
        与 `核对入箱变化`）。
        """
        self._unstorable.add(source_index)
        self._search_progress.mark_handled(source_index, reason, self.operation_usage_time)
        source = self._result_centers[source_index]
        observed_type = identify_type(self.last_screenshot, source)
        log.info(
            '贝果入箱：结果格 %s 当场复核为 %s %s，%s；跳过该格继续',
            source_index + 1,
            identify_quality(self.last_screenshot, source),
            observed_type,
            reason,
        )
        self._clear_pending()
        if observed_type == ITEM_TYPE_CURRENCY or not count_failure:
            return None
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.CONSECUTIVE_FAILURE_LIMIT:
            return self._give_up(
                f'连续 {self._consecutive_failures} 件物品搬不动（{reason}），退出本局重开',
            )
        return None

    def _skip_and_reselect(self, source_index: int, reason: str) -> OperationRoundResult:
        """核对节点的跳过：回到挑选节点继续装别的物品。

        待核对数据已经清掉，留在本节点只会报「缺少入箱前后对照数据」，所以必须
        带回挑选节点的状态；节点边用同一个常量声明，见 `_STATUS_SKIP_SLOT`。
        """
        if not self._input_active():
            return self.round_wait('等待恢复后重新核对搬运结果', wait=self.PANEL_POLL_SECONDS)
        give_up = self._skip_source(source_index, reason)
        if give_up is not None:
            return give_up
        return self.round_success(_STATUS_SKIP_SLOT, wait=0.2)

    def _give_up(self, reason: str) -> OperationRoundResult:
        """本步无法安全继续：报局内流程失败，由正式应用退出本局、结算后重开。

        返回的状态必须是 `贝果局内流程失败`：正式应用只对它有「退出本局再重开」的
        分支，其它自造状态会一路走到任务结束。原因放进 data，日志和现场截图都带上。
        退出时游戏只保留安全箱物资，比把整个任务停在这里更划算；这一局照常计入连续失败。
        """
        return self.round_fail(self.STATUS_ROUND_FAILED, data=reason)

    def _clear_pending(self) -> None:
        """丢掉这一次拖拽的前后对照；未确认入箱的账本登记一并撤销。"""
        if self._ledger_pending and self.ledger is not None:
            self.ledger.cancel_transfer()
            self._ledger_pending = False
        self._pending_before = None
        self._pending_source = None
        self._pending_source_index = None
        self._pending_destination = None
        self._pending_kind = None
        self._pending_item_value = None
        self._pending_item_name = None
        self._pending_mark = None
        self._pending_container_before = None

    @node_from(from_name='逐件装入安全箱', status='已拖拽一件')
    @operation_node(name='核对入箱变化')
    def confirm_transfer(self) -> OperationRoundResult:
        """按填空或对换核对画面变化。源格还在就再拖一次；离开搜索格却没进安全箱则另说。"""
        panel_result = self._check_search_panel()
        if panel_result is not None:
            return panel_result
        before = self._pending_before
        source = self._pending_source
        source_index = self._pending_source_index
        destination = self._pending_destination
        kind = self._pending_kind
        if (before is None or source is None or source_index is None
                or destination is None or kind is None):
            return self._give_up('缺少入箱前后对照数据')
        if source_index >= len(self._result_centers) or self._result_centers[source_index].tuple() != source.tuple():
            return self._give_up('拖拽后结果格位置变化，无法核对原次搬运')
        safe = inspect_safe_slots(self.last_screenshot)
        if safe is None:
            return self._wait_for_safe_slots()
        safe_before = inspect_safe_slots(before)
        destination_index = next(
            (index for index, center in enumerate(SAFE_SLOT_CENTERS)
             if center.tuple() == destination.tuple()), None,
        )
        if (safe_before is None or destination_index is None
                or safe.locked != safe_before.locked or destination_index in safe.locked):
            return self.round_fail('无法核对拖拽目标的开放状态，停止并保留现场')
        eligible_before = safe_before.empty if kind == ACTION_FILL else safe_before.occupied
        if destination_index not in eligible_before:
            return self.round_fail('拖拽前目标格状态不符，停止并保留现场')
        if kind == ACTION_SWAP and destination_index not in safe.occupied:
            return self.round_fail('对换后安全箱目标格不再占用，停止并保留现场')
        if pad_driven(self.ctx):
            # 手柄只指定源格，游戏可能自动选中其它空格，也可能将叠放改为填空。
            filled = set(safe_before.empty).intersection(safe.occupied)
            if len(filled) > 1 or not set(safe_before.occupied).issubset(safe.occupied):
                return self._wait_for_safe_slots()
            if filled:
                actual = filled.pop()
                self._pending_kind = ACTION_FILL
                self._confirm_ledger_transfer(actual)
                self._clear_pending()
                self._consecutive_failures = 0
                self.moved += 1
                self.acted = True
                return self.round_success('继续装入', wait=0.2)
        self._safe_unknown_rounds = 0
        if kind == ACTION_STACK:
            return self._confirm_stack(before, source, source_index, destination, destination_index)
        if destination_index in safe.occupied and self._drag_visually_ok(kind, before, source, destination):
            self._confirm_ledger_transfer()
            self._clear_pending()
            self._drag_repeated = 0
            self._left_grid_waited = False
            self._consecutive_failures = 0
            if kind == ACTION_FILL:
                self.moved += 1
            self.acted = True
            return self.round_success('继续装入', wait=0.2)
        after = self.last_screenshot
        source_now = slot_occupied(after, source)
        dest_now = destination_index in safe.occupied
        if (
            kind == ACTION_FILL
            and source_now
            and not dest_now
            and not slot_occupied(before, destination)
        ):
            # 源格还在、目标格仍空，且拖前目标格确实是空的：这次拖拽确实没生效。
            # 物品加载慢时画面滞后于点击，多给几次机会而不是一次就放弃。
            # 重试期间目标格保持不变，避免把物品拖到计划外位置。
            if self._drag_repeated < self.DRAG_REPEAT_LIMIT:
                self._drag_repeated += 1
                if pad_driven(self.ctx):
                    return self.round_wait('等待手柄入箱结果', wait=0.4)
                self._pending_before = after.copy()
                if not self._drag_item(source, destination, kind=kind):
                    return self._skip_and_reselect(source_index, '入箱重拖未发送')
                return self.round_wait(
                    f'入箱画面无变化，第 {self._drag_repeated} 次重拖', wait=0.7,
                )
            # 重拖预算用完画面仍无变化：这一格游戏就是不让搬（金币直接进携带货币、
            # 不占安全箱格；别的物品也可能被拒绝），再拖也是一样的结果。跳过它继续装
            # 剩下的物品，而不是停掉整局。
            return self._skip_and_reselect(
                source_index,
                f'首次拖拽和 {self.DRAG_REPEAT_LIMIT} 次重拖后源格仍未入箱',
            )
        if kind == ACTION_FILL and dest_now and not slot_occupied(before, destination):
            # 面板已通过稳定检查，目标格由空变有即可确认填空成功。
            # 源格可能误识别为占用，不能因此对已占用的目标再次拖拽。
            self._confirm_ledger_transfer()
            self._clear_pending()
            self._drag_repeated = 0
            self._left_grid_waited = False
            self._consecutive_failures = 0
            self.moved += 1
            self.acted = True
            return self.round_success('继续装入', wait=0.2)
        if (
            kind == ACTION_FILL
            and slot_occupied(before, source)
            and not source_now
            and not dest_now
        ):
            if not self._left_grid_waited:
                self._left_grid_waited = True
                return self.round_wait('离开了搜索格，再看一帧', wait=0.4)
            self._clear_pending()
            return self._give_up('离开了搜索格但没进安全箱')
        if kind == ACTION_SWAP:
            # 对换可逆，落地动画延迟时再拖会把原物换回。保留原始基线等待确认。
            if self._drag_repeated < self.DRAG_REPEAT_LIMIT:
                self._drag_repeated += 1
                return self.round_wait('等待对换画面稳定', wait=0.4)
            return self._skip_and_reselect(source_index, '未确认对换结果')
        self._clear_pending()
        return self._give_up('入箱画面无变化，源格和目标格都没动')

    def _confirm_stack(
        self,
        before: MatLike,
        source: Point,
        source_index: int,
        destination: Point,
        destination_index: int,
    ) -> OperationRoundResult:
        """核对一次叠放：先看目标格图标变没变，再看源格。

        判断顺序不能反过来。两件物品不是同一种时，游戏把拖拽当成对换：源格
        换进安全箱原来那件，仍然占着。只看源格会把对换当成「拖拽没生效」去重拖，
        来回对换几次，停在哪边取决于重拖次数的奇偶。

        - 目标格图标变了：是对换（或别的意外）。把安全箱这一格拖回结果格，
          对换就换回来，源格空着就搬回去；这一对记为不可叠放，回挑选节点重挑。
        - 图标没变、源格空了：叠放成功。
        - 图标没变、源格还在：拖拽没生效，或目标格已经叠满。按重拖预算再试，
          用完后这一对记为不可叠放，改走空格。
        """
        after = self.last_screenshot
        if not slot_occupied(after, destination):
            self._clear_pending()
            return self._give_up('叠放后安全箱目标格为空，无法核对')
        if not stack_icon_unchanged(before, after, destination):
            self._stack_blocked.add((source_index, destination_index))
            self._clear_pending()
            if pad_driven(self.ctx):
                log.error(
                    '贝果入箱：手柄叠放后安全箱第 %s 格图标变化，无法核验安全复原，停止继续搬运',
                    destination_index + 1,
                )
                return self.round_fail('手柄叠放后物品位置异常，已停止并保留现场')
            if not self._drag_item(destination, source, force_drag=True):
                return self.round_fail('叠放复原未发送')
            log.warning(
                '贝果入箱：叠放后安全箱第 %s 格图标变了，不是同一种物品，已把该格拖回结果格 %s',
                destination_index + 1, source_index + 1,
            )
            return self.round_success(_STATUS_RESELECT, wait=0.7)
        if not slot_occupied(after, source):
            self._confirm_ledger_transfer()
            self._clear_pending()
            self._drag_repeated = 0
            self._left_grid_waited = False
            self._consecutive_failures = 0
            self.moved += 1
            self.acted = True
            log.info(
                '贝果入箱：结果格 %s 已叠到安全箱第 %s 格',
                source_index + 1, destination_index + 1,
            )
            return self.round_success('继续装入', wait=0.2)
        if self._drag_repeated < self.DRAG_REPEAT_LIMIT:
            self._drag_repeated += 1
            if pad_driven(self.ctx):
                return self.round_wait('等待手柄叠放结果', wait=0.4)
            self._pending_before = after.copy()
            if not self._drag_item(source, destination, kind=ACTION_STACK):
                return self._skip_and_reselect(source_index, '叠放重拖未发送')
            return self.round_wait(f'叠放画面无变化，第 {self._drag_repeated} 次重拖', wait=0.7)
        log.info(
            '贝果入箱：结果格 %s 叠到安全箱第 %s 格 %s 次都没变化（可能已叠满），改走空格',
            source_index + 1, destination_index + 1, self.DRAG_REPEAT_LIMIT + 1,
        )
        self._stack_blocked.add((source_index, destination_index))
        self._clear_pending()
        return self.round_success(_STATUS_RESELECT, wait=0.2)

    def _confirm_ledger_transfer(self, actual: int | None = None) -> None:
        """入箱已确认，账本里该格换成拖入的物品。"""
        source_index = self._pending_source_index
        if source_index is not None:
            reason = {
                ACTION_SWAP: '已对换',
                ACTION_STACK: '已叠放',
            }.get(self._pending_kind or '', '已入箱')
            self._search_progress.mark_handled(
                source_index, reason, self.operation_usage_time, transferred=True,
            )
        value = self._pending_observed_value()
        if self._ledger_pending and self.ledger is not None:
            self.ledger.confirm_transfer(actual, value=value, name=self._pending_item_name)
            self._ledger_pending = False
        if source_index is not None:
            self._value_cache.pop(source_index, None)
        if self.ledger is not None and (self.min_profit > 0 or self.collect_quality is not None):
            amount = format_value(value) if value is not None else '价值未核实'
            publish_status(
                f'入箱确认：+{amount}｜安全箱 {self._safe_progress_text()}',
                phase='入箱', kind='bagel_confirm',
            )

    def after_operation_done(self, result: OperationResult) -> None:
        """超时和人工结束也撤销未确认的账本登记，已入箱记录保持不变。"""
        self._clear_pending()
        if not result.success:
            log.warning('贝果搜查未完成：%s；%s', result.status, self._search_progress.summary())
        super().after_operation_done(result)

    def _record_safe_items(self) -> None:
        """装箱结束时按画面覆盖账本里的安全箱物品并保留已核实价值。"""
        record_safe_items(self.ctx, self.last_screenshot, self.ledger)

    def _safe_progress_text(self) -> str:
        return safe_progress(
            self.ledger, self.min_profit,
            earned=self.earned_profit, target_total=self.target_profit,
        )

    def _container_label(self) -> str:
        if self._has('电子保险箱标题'):
            return '电子保险箱：'
        if self._has('搜查容器标题'):
            return '容器：'
        return ''

    STATUS_LOW_YIELD = '低出货跳过'

    def _clear_low_yield_rules(self) -> None:
        """本次容器的跳过判定已结束，后续不再重复检查。"""
        self.low_yield_max = None
        self.low_yield_first_item = None
        self._first_item_wait_since = None

    def _check_low_yield_count(self) -> OperationRoundResult | None:
        """按出货格数上限跳过；格数符合额外规则时开始等第 1 格确认。格数未数清时不打断收集。"""
        if self._first_item_wait_since is not None:
            return None
        if self.low_yield_max is None and self.low_yield_first_item is None:
            return None
        count = self._search_progress.output_count()
        if count is None:
            return None
        limit = self.low_yield_max
        extra = self.low_yield_first_item
        if limit is not None and count <= limit:
            self._clear_low_yield_rules()
            log.info('贝果低出货判断：出货 %s 格，不超过 %s 格，跳过本容器', count, limit)
            return self.round_success(self.STATUS_LOW_YIELD)
        if extra is None or count != extra[0]:
            self._clear_low_yield_rules()
            if limit is not None:
                log.info('贝果低出货判断：出货 %s 格，多于 %s 格，照常搜查', count, limit)
            return None
        self.low_yield_max = None
        self._first_item_wait_since = self.operation_usage_time
        return None

    def _check_low_yield_first_item(self) -> OperationRoundResult | None:
        """出货格数符合额外规则时，按第 1 格确认后的品质与类型决定是否跳过。

        只用 `BagelSearchProgress.confirmed`（两帧类型、品质一致且角标有效），不按单帧
        读数下结论；限时内确认不了就放弃规则照常搜查，不拖到「无确认进展」失败。
        """
        extra = self.low_yield_first_item
        since = self._first_item_wait_since
        if extra is None or since is None:
            return None
        count, quality, item_type = extra
        progress = self._search_progress
        identity = progress.confirmed.get(0)
        if identity is None:
            if progress.states and progress.states[0] == SLOT_EMPTY and 0 not in progress.required:
                self._clear_low_yield_rules()
                log.info('贝果低出货判断：出货 %s 格，第 1 格为空，照常搜查', count)
                return None
            if self.operation_usage_time - since >= LOW_YIELD_FIRST_ITEM_WAIT_SECONDS:
                self._clear_low_yield_rules()
                log.info(
                    '贝果低出货判断：出货 %s 格，第 1 格 %.0f 秒内未确认，照常搜查',
                    count, LOW_YIELD_FIRST_ITEM_WAIT_SECONDS,
                )
                return None
            return self.round_wait('等待第 1 格确认以判断低出货', wait=self.PANEL_POLL_SECONDS)
        self._clear_low_yield_rules()
        first_type, first_quality = identity
        if (first_type, first_quality) == (item_type, quality):
            log.info('贝果低出货判断：出货 %s 格且第 1 格为 %s %s，跳过本容器', count, first_quality, first_type)
            return self.round_success(self.STATUS_LOW_YIELD)
        log.info('贝果低出货判断：出货 %s 格，第 1 格为 %s %s，照常搜查', count, first_quality, first_type)
        return None

    def _filter_results_for_mode(self, results: list[BagelSlotMark]) -> list[BagelSlotMark]:
        """红品收集模式下只保留 Z 品质候选，其他结果格明确跳过并留给全部拾取。"""
        if self.collect_quality is None:
            keep = []
            for mark in results:
                if is_low_priority(mark, self.low_priority, self.auction_card_capped):
                    self._search_progress.mark_handled(mark.index, '留到背包整理', self.operation_usage_time)
                else:
                    keep.append(mark)
            return keep
        kept: list[BagelSlotMark] = []
        for mark in results:
            if mark.quality == self.collect_quality:
                kept.append(mark)
                continue
            self._filtered_count += 1
            self._search_progress.mark_handled(
                mark.index, f'收集模式跳过{mark.quality}品质', self.operation_usage_time,
            )
            log.info(
                '贝果收集过滤：结果格 %s 为 %s %s，不是 %s 品质，跳过',
                mark.index + 1, mark.quality, mark.item_type, self.collect_quality,
            )
            publish_status(
                f'收集过滤：跳过结果格 {mark.index + 1} {mark.quality}{mark.item_type}'
                f'（仅收 {self.collect_quality} 红色品质）｜安全箱 {self._safe_progress_text()}',
                phase='红品收集', kind='bagel_red',
            )
        return kept

    def _publish_container_summary(self) -> None:
        if self.min_profit <= 0 and self.collect_quality is None and not self.moved:
            return
        mode = '红品收集' if self.collect_quality is not None else '入箱'
        extra = f'，过滤非红品 {self._filtered_count} 格' if self.collect_quality is not None else ''
        publish_status(
            f'{mode}完成：入箱 {self.moved} 件{extra}｜安全箱 {self._safe_progress_text()}',
            phase='入箱', kind='bagel_container',
        )

    def _input_active(self) -> bool:
        return (self._panel_epoch == self._navigation_epoch and self.ctx.run_context.is_context_running
                and (self._input_mode is None or self._input_mode == pad_driven(self.ctx)))

    def _drag_item(
        self, source: Point, destination: Point, *,
        kind: str | None = None, force_drag: bool = False,
    ) -> bool:
        """后台填空或叠放走手柄焦点导航（RS+十字键+A），禁止回退到鼠标拖拽。

        焦点核验失败时不以鼠标拖拽猜测目标；核对环节只看画面，不分辨搬运方式。
        """
        if not self._input_active():
            return False
        self._panel_guard.reset(self.last_screenshot_time)
        # 每次发出搬运都重新给一次「等面板稳住」的预算：开局等面板铺开、
        # 搬后等物品落地是两段独立动画，不能把前者的时长算进后者的上限。
        self._panel_wait_since = None
        if pad_driven(self.ctx):
            if force_drag:
                log.error('贝果手柄入箱：拒绝未经焦点验证的反向拖拽')
                return False
            if kind not in (None, ACTION_FILL, ACTION_STACK):
                log.error('贝果手柄入箱：不支持的安全箱操作 %s，拒绝鼠标回退', kind)
                return False
            # 2026-11-27 手动 probe 实锤：手柄 UI 焦点驱动，鼠标坐标点击不生效；
            # 「放入安全箱」永远没有键帽，唯一路径是 RS 切焦点到按钮区、十字键
            # 按当场 OCR 出的方位导航、焦点核实后按 A。焦点核不上就中止——
            # 「丢弃」就在旁边，按错 A 物品就没了（probe 里盲按误丢过）。
            # 对换不走这条路：安全箱满时同一枚按钮按 A 是空操作
            # （2026-11-29 probe 实锤，见 store_next 的对换跳过注释），
            # 对换候选在挑选节点就被诚实跳过，到不了这里。
            return self._pad_store_to_safe(source)
        sent = self.ctx.controller.drag_to(end=destination, start=source, timing=self.FOREGROUND_DRAG_TIMING)
        return sent is not False

    def _pad_store_to_safe(self, source: Point) -> bool:
        """手柄焦点路径把源格物品直放安全箱；焦点核验失败时不发送鼠标拖拽。

        Args:
            source: 结果格心。

        Returns:
            已在焦点核实下按 A 发出转存。
        """
        rows = self._result_rows()
        if rows is None or not self._result_centers:
            log.info('贝果手柄入箱：结果区排数或格心未定，本次不操作')
            return False

        self._panel_guard.reset(self.last_screenshot_time)
        expected_centers = tuple(point.tuple() for point in self._result_centers)
        before = self._pending_before
        if before is not None:
            expected_type = identify_type(before, source)
            expected_quality = identify_quality(before, source)

        def capture() -> MatLike | None:
            stamp, screen = self.ctx.controller.screenshot()
            if not self._panel_guard.is_new(stamp):
                return None
            # 按 A 后核对落格时，不能再使用导航期间读过的画面。
            self._panel_guard.reset(stamp)
            centers = locate_result_centers(screen, rows)
            if centers is None or tuple(point.tuple() for point in centers) != expected_centers:
                return None
            if slot_state(screen, source) != SLOT_ITEM:
                return None
            if before is not None and (identify_type(screen, source) != expected_type
                                       or identify_quality(screen, source) != expected_quality):
                return None
            return screen

        def press(button: str) -> bool:
            if not self._input_active() or not pad_driven(self.ctx):
                return False
            return gamepad.press(self.ctx, button)

        def on_before_confirm(frame: MatLike) -> None:
            worth = read_item_worth(self.ctx, frame, source)
            if worth is not None:
                self._pending_item_value = worth.total
            name = read_item_name(self.ctx, frame)
            if name:
                self._pending_item_name = name
                if self._pending_source_index is not None:
                    match = next((m for m in (self._pending_mark,)), None)
                    if match is not None:
                        self._name_cache[self._pending_source_index] = (
                            match.item_type, match.quality, name,
                        )

        sent, _focus = pad_store_to_safe(
            self.ctx,
            source,
            tuple(self._result_centers),
            rows,
            screenshot=capture,
            press=press,
            on_before_confirm=on_before_confirm,
        )
        return sent


    def _drag_visually_ok(
        self,
        kind: str,
        before: MatLike,
        source: Point,
        destination: Point,
    ) -> bool:
        """填空看目标格空变有；对换看两边都占用且外观都变。"""
        after = self.last_screenshot
        if kind == ACTION_SWAP:
            return swap_visually_ok(before, after, source, destination)
        return transfer_visually_ok(before, after, source, destination)

    def _has_search_title(self) -> bool:
        """箱子或电子保险箱标题任一可见即仍在搜查面板。"""
        return self._has('搜查容器标题') or self._has('电子保险箱标题')

    @property
    def result_centers(self) -> tuple[Point, ...]:
        """本次搜查已校准的结果格心；尚未定位时为空元组。"""
        return self._result_centers


def record_safe_items(ctx: ZContext, screen: MatLike, ledger: BagelSafeLedger | None) -> None:
    """记下安全箱各格的类型和品质，只读红色物品的数量；只用于统计日志。

    搜查面板和局内背包页的安全箱位置相同，两处共用。
    """
    if ledger is None:
        return
    ledger.auction_card_seen = False
    try:
        safe = inspect_safe_slots(screen)
        if safe is None:
            return
        items: dict[int, tuple[str, str, int | None]] = {}
        for mark in inspect_occupied(screen, SAFE_SLOT_CENTERS, safe.occupied):
            quantity = read_quantity(ctx, screen, mark.center) if mark.quality == QUALITY_RED else None
            items[mark.index] = (mark.item_type, mark.quality, quantity)
        ledger.record_visible_items(items)
    except Exception:
        log.error('记录安全箱物品失败，本次不计入统计', exc_info=True)
