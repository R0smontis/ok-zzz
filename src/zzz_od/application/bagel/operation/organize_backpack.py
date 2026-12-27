# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/organize_backpack.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""正常退出前整理背包：把背包里比安全箱更值钱的物品换进安全箱。

退出时游戏只保留安全箱物资，背包里的东西带不出去。路上直接拾取的物品都进背包，
所以退出前按 B 打开局内背包页，按入箱同一套优先级逐件叠放、填空或对换。
安全箱里已有同一种材料时先叠上去，不占格子，也不把箱里别的物品换出来。

背包页左栏（队伍、道具、背包）整体可以滚动，打开时的滚动位置不固定，背包格不能写死。
用普通背包标题和容量限定范围，再按卡片外框确认完整可见的排。手柄只整理可见格，
键鼠可滚动左栏。下方活动背包独立计算，不参与整理。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from math import isfinite
from statistics import median
from typing import TYPE_CHECKING

import cv2
from onedragon.base.controller.drag_timing import DragTiming
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import pad_driven
from ..stats import format_value
from ..status import publish_status, safe_progress
from ..vision.item_vision import (
    is_auction_gold_card,
    ACTION_FILL,
    ACTION_STACK,
    ACTION_SWAP,
    ITEM_TYPE_CURRENCY,
    QUALITY_UNKNOWN,
    BagelSlotMark,
    StoreChoice,
    choose_stack_action,
    find_stack_target,
    inspect_occupied,
    plan_store_moves,
    stack_icon_unchanged,
)
from ..vision.item_value import read_item_name, read_item_worth
from ..vision.pad_transfer import grid_focus_index, scan_grid_item_values
from ..vision.quantity import read_quantity
from ..vision.slots import (
    SAFE_SLOT_CENTERS,
    inspect_safe_slots,
    locate_result_centers,
    slot_appearance_changed,
    slot_occupied,
    swap_visually_ok,
)
from .operation import BagelOperation, press_back
from .store import record_safe_items

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.operation.operation_base import OperationResult
    from ..vision.slots import SafeSlotIndices
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

    from ..stats import BagelSafeLedger

BACKPACK_KEY: str = 'b'
"""局内打开背包页的按键（键盘）。"""

BACKPACK_PAD_HOLD_SECONDS: float = 0.8
"""手柄模式开局内背包：长按 View（⧉）的时长（秒）。

2026-11-27 手动 probe 实证长按 View 能开（`bind_e1_viewopen`）；HUD 键帽带 ▼
长按标记。具体进度环时长未单独测定，参照全部拾取的 0.7 秒环取 0.8 秒。"""
_BACKPACK_XS: tuple[int, ...] = (259, 360, 461, 562, 662)
_BACKPACK_MAX_CAPACITY = 50
# 原生手柄页和录像 A 的行距约 121，录像 B 归一化后行距约 109，并向左移 7 像素。
# 每组为列中心、标题到首排的距离、行距、卡片高度、固定面板上沿。
_BACKPACK_LAYOUTS = (
    (_BACKPACK_XS, 80, 121, 112, 795),
    ((252, 353, 454, 555, 655), 72, 109, 102, 812),
)
_VISIBLE_TOP: int = 95
"""独立背包页左栏可见区上沿（页签栏下方）。"""
_SEARCH_VISIBLE_TOP: int = 40
"""搜查面板左栏可见区上沿（无顶部页签栏）。"""
_SCROLL_POS: Point = Point(461, 600)
"""在左栏上滚动鼠标滚轮的位置。"""
_SCROLL_LIMIT: int = 6
_HEADER_PATTERN: re.Pattern[str] = re.compile(r'(?<!活动)背包[（(]?([0-9]{1,2})[/／]([1-9][0-9]?)(?![\d.])')

_STATUS_NEXT: str = '继续整理'
_KIND_LABEL: dict[str, str] = {ACTION_FILL: '填空', ACTION_SWAP: '对换', ACTION_STACK: '叠放'}
_REPRESS_SECONDS: float = 3.0
"""按 B 后这么久还没看到背包页，才允许再按一次；过早再按会把刚打开的背包又关掉。"""

_CLOSE_WAIT_SECONDS: float = 1.0
"""按 esc 关背包后这么久内只轮询、不再按；再按一次 esc 会打开暂停菜单。"""

_PAGE_POLL_SECONDS: float = 0.1
"""按 B／esc 后等背包页出现或消失的轮询间隔（秒）。实机录屏里背包页在按键后 0.3 秒内打开。"""

_EMPTY_RECHECK_SECONDS: float = 0.4
"""刚按过「全部拾取」且背包暂读到 0 件时，在此窗口内先复核一帧，避免左栏数字未刷新就提前跳过。"""

_EMPTY_RECHECK_WAIT: float = 0.15
"""空包复核等待间隔（秒）。"""

_PLAN_RECHECK_WAIT: float = 0.5
"""计划计算后等待下一张新截图，再执行第一步，避免使用陈旧的单帧读数。"""


def _backpack_centers(screen: MatLike, header_y: int, capacity: int, top: int) -> tuple[Point, ...]:
    """从标题下的首排开始，每排至少三个不同列的完整外框吻合，缺排不向下推算。"""
    if screen is None or screen.shape != (1080, 1920, 3):
        return ()
    gray = cv2.cvtColor(screen[top:815, 180:740], cv2.COLOR_RGB2GRAY)
    contours, _ = cv2.findContours(cv2.Canny(gray, 40, 100), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cards = [(180 + x + w / 2, top + y + h / 2, h) for x, y, w, h in map(cv2.boundingRect, contours)
             if 90 <= w <= 100 and 98 <= h <= 117]
    candidates = []
    for columns, offset, step, height, bottom in _BACKPACK_LAYOUTS:
        centers = []
        for start in range(0, capacity, len(columns)):
            expected = header_y + offset + step * (start // len(columns))
            ys = {x: cy for cx, cy, h in cards if abs(h - height) <= 5 and abs(cy - expected) <= 6
                  for x in columns if abs(cx - x) <= 3}
            if len(ys) < 3:
                break
            y = round(median(ys.values()))
            if (y + height // 2 > bottom or y - height // 2 < top
                    or (centers and abs(y - centers[-1].y - step) > 3)):
                break
            centers.extend(Point(x, y) for x in columns[:capacity - start])
        if centers:
            candidates.append(tuple(centers))
    return candidates[0] if len(candidates) == 1 else ()


@dataclass(frozen=True)
class _SafeRefill:
    slot: int
    value: int
    before: SafeSlotIndices

    def vacated(self, safe: SafeSlotIndices) -> bool:
        return (safe.locked == self.before.locked and safe.empty == (self.slot,)
                and set(safe.occupied) == set(self.before.occupied) - {self.slot})


class BagelOrganizeBackpack(BagelOperation):
    """打开局内背包页，把背包物品按优先级换进安全箱，再关掉背包页。

    只看定位时完整可见的几排；滚不到的排不参与整理。品质认不出的格子不拖，
    格心没对准时格子会被读成未知品质，不能拿它去换安全箱里的东西。
    收尾整理失败时调用方保留现场，已经结算的局按实际结算结果处理。
    """

    STATUS_DONE: str = '背包整理完成'
    FOREGROUND_DRAG_TIMING: DragTiming = DragTiming(press_wait=0.3, move_duration=0.3, release_wait=0.2)
    BACKGROUND_DRAG_TIMING: DragTiming = DragTiming(press_wait=0.02, move_duration=0.6, release_wait=0.2)
    DRAG_REPEAT_LIMIT: int = 1
    """拖拽后画面没确认时的重拖次数；仍不行就跳过这一格。"""
    ACTION_LIMIT: int = 20
    """本次最多发出的拖拽数；每次对换都让安全箱严格变好，正常远用不到。"""
    PANEL_WAIT_LIMIT: int = 10
    """背包页或安全箱格子认不清时的等待帧数上限（每帧约 0.3 秒）。"""

    def __init__(
        self, ctx: ZContext, blueprint_priority: bool = True,
        ledger: BagelSafeLedger | None = None,
        in_search_panel: bool = False,
        pickup_at: float | None = None,
        collect_quality: str | None = None,
        min_profit: int = 0,
        target_profit: int = 0,
        earned_profit: int = 0,
        verify_safe_only: bool = False,
    ) -> None:
        """
        Args:
            ctx: 运行上下文。
            blueprint_priority: 蓝图是否优先入箱，与开箱入箱同一开关。
            ledger: 本局安全箱物品账本；给定时整理后按画面覆盖，只用于统计日志。
            in_search_panel: 是否直接在已打开的容器搜查面板左栏整理；为 True 时不按 B 打开，
                也不按 esc 关闭面板，由调用方继续关闭搜查面板。
            pickup_at: 若刚在搜查面板执行过「全部拾取」，传入点按时刻（monotonic），用于空包复核。
            collect_quality: 只整理该品质（红品收集模式为 Z）；None 不限品质。
            min_profit: 本局最低收益。
            target_profit: 本次任务累计目标收益。
            earned_profit: 本次任务此前已入仓的累计已核实收益。
            verify_safe_only: 已完成整理的手柄局，只复查本局入箱后价值未知的物品。
        """
        super().__init__(ctx, op_name='贝果-整理背包', timeout_seconds=120)
        self.blueprint_priority: bool = blueprint_priority
        self.auction_card_capped = False
        self.ledger: BagelSafeLedger | None = ledger
        self.in_search_panel: bool = in_search_panel
        self._pickup_at: float | None = pickup_at
        self.collect_quality: str | None = collect_quality
        self.min_profit: int = max(0, int(min_profit or 0))
        self.target_profit: int = max(0, int(target_profit or 0))
        self.earned_profit: int = max(0, int(earned_profit or 0))
        self.verify_safe_only = verify_safe_only
        self._value_cache: dict[int, tuple[str, str, int | None]] = {}
        self._name_cache: dict[int, tuple[str, str, str | None]] = {}
        self._safe_cache: dict[int, tuple[str, str, int | None]] = {}
        self._value_signature: tuple | None = None
        self._switched_panel = False
        self._navigation_epoch = 0
        self._input_mode: bool | None = None
        self._input_stamp: float | None = None
        self._grid_header: tuple[int, int] | None = None
        self.moved: int = 0
        self.swapped: int = 0
        self.stacked: int = 0
        self._actions: int = 0
        self._skipped: set[int] = set()
        self._stack_blocked: set[tuple[int, int]] = set()
        """试过叠放却没成的（背包格, 安全箱格）；本次整理不再试这一对。"""
        self._candidate: StoreChoice | None = None
        self._refill: _SafeRefill | None = None
        self._candidate_time = 0.0
        self._transfer_time = 0.0
        self._checks = 0
        self._used: set[int] = set()
        self._pending_safe: SafeSlotIndices | None = None
        self._panel_wait: int = 0
        self._pending_before: MatLike | None = None
        self._pending_source: int | None = None
        self._pending_dest: int | None = None
        self._pending_kind: str | None = None
        self._pending_item_value: int | None = None
        self._pending_item_name: str | None = None
        self._repeated: int = 0
        self._pressed_at: float | None = None
        self._esc_at: float | None = None
        """关背包时按 esc 的时刻（monotonic）；None 表示还没按。"""
        self._centers: tuple[Point, ...] = ()
        self._scrolls: int = 0
        self._last_header_y: int | None = None
        self._logged_unknown: set[int] = set()
        self._empty_frame: float | None = None

    def handle_init(self) -> None:
        """每次执行清空计数与待核对拖拽。"""
        super().handle_init()
        self._input_mode = pad_driven(self.ctx)
        self._input_stamp = None
        self._grid_header = None
        self._navigation_epoch = 0
        self.moved = 0
        self.swapped = 0
        self.stacked = 0
        self._actions = 0
        self._skipped = set()
        self._stack_blocked = set()
        self._candidate = None
        self._refill = None
        self._candidate_time = 0.0
        self._switched_panel = False
        self._transfer_time = 0.0
        self._checks = 0
        self._used.clear()
        self._panel_wait = 0
        self._pressed_at = None
        self._esc_at = None
        self._centers = ()
        self._scrolls = 0
        self._last_header_y = None
        self._logged_unknown = set()
        self._empty_frame = None
        self._value_cache.clear()
        self._name_cache.clear()
        self._safe_cache.clear()
        self._value_signature = None
        self._clear_pending()

    def handle_pause(self) -> None:
        self._navigation_epoch += 1
        super().handle_pause()
        self._candidate = None

    def _input_active(self) -> bool:
        return (self._navigation_epoch == 0 and self.ctx.run_context.is_context_running
                and (self._input_mode is None or pad_driven(self.ctx) == self._input_mode))

    def _after_input(self) -> bool:
        stamp = self.last_screenshot_time
        return (type(stamp) in (int, float) and isfinite(stamp) and stamp >= 0
                and (self._input_stamp is None or stamp > self._input_stamp))

    @property
    def _visible_top(self) -> int:
        """当前宿主界面下左栏可见区上沿。"""
        return _SEARCH_VISIBLE_TOP if self.in_search_panel else _VISIBLE_TOP

    def _backpack_open(self) -> bool:
        """宿主界面是否处于可操作状态。

        独立背包页要求背包页签与安全箱同时可见、且非搜查面板；
        容器搜查面板模式要求安全箱与搜查标题同时可见。
        """
        if not self._has('搜查安全箱'):
            return False
        search = self._has('搜查容器标题') or self._has('电子保险箱标题')
        if self.in_search_panel or search:
            return self.in_search_panel and search
        if self._has('背包页签'):
            return True
        if not pad_driven(self.ctx):
            return False
        # P16 手柄页的窄框把 LB 键帽读成 B，标题只剩「包」。补读整排，仓库页没有任务页签。
        rows = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot, rect=Rect(207, 27, 750, 78), crop_first=True,
        )
        labels = [''.join(str(row.data).split()) for row in (rows or ()) if 245 < row.center.x < 680]
        return labels == ['背包', '任务', '愿望单']

    @operation_node(name='打开背包', is_start_node=True, timeout_seconds=10)
    def open_backpack(self) -> OperationRoundResult:
        """局内画面按 B；容器内模式只确认搜查面板仍在，不按键。"""
        if self._input_mode is None:
            self._input_mode = pad_driven(self.ctx)
        if not self._after_input():
            return self.round_wait('等待背包画面刷新', wait=_PAGE_POLL_SECONDS)
        status = self.result_fail_status()
        if status is not None:
            return self.round_fail(status)
        if self._backpack_open():
            return self.round_success('背包已打开')
        if self.in_search_panel:
            return self.round_fail('搜查面板已关闭，无法在容器内整理背包')
        if self._has('搜查容器标题') or self._has('电子保险箱标题'):
            if not self._input_active():
                return self.round_fail('背包整理中断')
            self._input_stamp = self.last_screenshot_time
            press_back(self.ctx)
            return self.round_wait('先关闭搜查面板', wait=0.5)
        if self._pressed_at is not None and time.monotonic() - self._pressed_at < _REPRESS_SECONDS:
            return self.round_wait('等待背包页', wait=_PAGE_POLL_SECONDS)
        if self.in_run_hud():
            if not self._input_active():
                return self.round_fail('背包整理中断')
            self._input_stamp = self.last_screenshot_time
            if pad_driven(self.ctx):
                # 2026-11-27 手动 probe 实证：手柄模式开局内背包 = 长按 View（⧉）。
                from src.controls import gamepad
                if not gamepad.press(self.ctx, 'back', BACKPACK_PAD_HOLD_SECONDS):
                    return self.round_fail('手柄输入未送达')
                self._pressed_at = time.monotonic()
                return self.round_wait('已长按 View 打开背包', wait=_PAGE_POLL_SECONDS)
            if self.ctx.controller.btn_press(BACKPACK_KEY, press_time=0.1) is False:
                return self.round_fail('背包按键未送达')
            self._pressed_at = time.monotonic()
            return self.round_wait('已按 B 打开背包', wait=_PAGE_POLL_SECONDS)
        return self.round_retry('未识别局内画面，无法打开背包', wait=0.5)

    def _find_header(self, screen: MatLike | None = None) -> tuple[int, int, int] | None:
        """普通背包标题必须唯一，容量不受当前可见排数限制。"""
        texts = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot if screen is None else screen,
            rect=self.ctx.screen_loader.get_area('贝果-局内', '背包标题').rect, crop_first=True,
        )
        headers = []
        for item in texts or ():
            for match in _HEADER_PATTERN.finditer(''.join(str(item.data).split())):
                count, capacity = map(int, match.groups())
                if count <= capacity <= _BACKPACK_MAX_CAPACITY:
                    headers.append((int(item.center.y), count, capacity))
        return headers[0] if len(headers) == 1 else None

    def _grid_stable(self, screen: MatLike) -> bool:
        """焦点移动可能使左栏滚动，不能继续按旧的格号转存。"""
        if self._grid_header is None:
            return True
        y, capacity = self._grid_header
        header = self._find_header(screen)
        if header is None or abs(header[0] - y) > 3 or header[2] != capacity:
            return False
        centers = _backpack_centers(screen, header[0], capacity, self._visible_top)
        return len(centers) == len(self._centers) and all(
            old.x == new.x and abs(old.y - new.y) <= 3 for old, new in zip(self._centers, centers)
        )

    @node_from(from_name='打开背包')
    @operation_node(name='定位背包格', timeout_seconds=10)
    def locate_grid(self) -> OperationRoundResult:
        """按标题定格心；件数为 0 直接完成，件数多于可见格时往下滚。"""
        if not self._after_input():
            return self._wait_panel('等待背包画面刷新')
        if self._empty_frame is not None and not self.last_screenshot_time > self._empty_frame:
            return self._wait_panel('等待拾取后的背包画面刷新')
        if not self._backpack_open():
            return self._wait_panel('背包页不在画面内')
        header = self._find_header()
        if not self._input_active():
            return self.round_fail('背包整理中断')
        if header is None:
            if pad_driven(self.ctx):
                return self._wait_panel('等待普通背包标题')
            if self._scrolls < _SCROLL_LIMIT:
                # 标题可能被滚出上沿，往回滚一格再找。
                self._scrolls += 1
                self._last_header_y = None
                self._input_stamp = self.last_screenshot_time
                self.ctx.controller.scroll(-1, _SCROLL_POS)
                return self.round_wait('找不到背包标题，往上滚一格', wait=0.5)
            return self.round_fail('左栏里找不到背包标题')
        header_y, count, capacity = header
        if count == 0 or self.verify_safe_only:
            if (count == 0 and self._pickup_at is not None and self._empty_frame is None
                    and time.monotonic() - self._pickup_at < _EMPTY_RECHECK_SECONDS):
                self._empty_frame = self.last_screenshot_time
                return self.round_wait('背包暂显示 0 件，等待全部拾取刷新', wait=_EMPTY_RECHECK_WAIT)
            if (pad_driven(self.ctx) and not self.in_search_panel and self.ledger is not None
                    and (self.min_profit or self.target_profit)):
                safe = inspect_safe_slots(self.last_screenshot)
                if safe is None:
                    return self._wait_panel('安全箱格子状态不明')
                marks = inspect_occupied(self.last_screenshot, SAFE_SLOT_CENTERS, safe.occupied)
                if self._scan_pad_safe(marks, header) is None:
                    return self.round_fail('安全箱估值中断')
            return self.round_success(self.STATUS_DONE)
        centers = _backpack_centers(self.last_screenshot, header_y, capacity, self._visible_top)
        if not centers:
            return self._wait_panel('等待普通背包格定位')
        if (len(centers) < count and not pad_driven(self.ctx) and self._scrolls < _SCROLL_LIMIT
                and header_y != self._last_header_y):
            if not self._input_active():
                return self.round_fail('背包整理中断')
            self._scrolls += 1
            self._last_header_y = header_y
            self._input_stamp = self.last_screenshot_time
            self.ctx.controller.scroll(1, _SCROLL_POS)
            return self.round_wait('往下滚动背包', wait=0.5)
        self._centers = centers
        self._grid_header = header_y, capacity
        if pad_driven(self.ctx) and (self.in_search_panel or capacity == 15):
            # 全部拾取后仍停在右栏。RS 只切换格子/功能，跨栏要拨左摇杆。
            rows = (len(centers) + len(_BACKPACK_XS) - 1) // len(_BACKPACK_XS)
            focus = grid_focus_index(self.last_screenshot, tuple(centers), rows)
            if self.in_search_panel and focus is None:
                results = locate_result_centers(self.last_screenshot, 2) or locate_result_centers(self.last_screenshot, 1)
                if self._switched_panel:
                    return self.round_fail('未核实左栏背包焦点，留待独立背包整理')
                if results and grid_focus_index(self.last_screenshot, results, len(results) // 5) is not None:
                    from src.controls import gamepad
                    if not self._input_active() or not gamepad.press(self.ctx, 'ls_left'):
                        return self.round_fail('切换背包焦点未送达')
                    self._switched_panel = True
                    self._input_stamp = self.last_screenshot_time
                    return self.round_wait('已切换至左栏，等待核实背包焦点', wait=0.5)
            if focus is not None and len(centers) < capacity == 15 and self._scrolls < 2:
                # 15 格背包下移到第三排时左栏会滚动。先让三排完整可见，再估值和换物。
                safe = inspect_safe_slots(self.last_screenshot)
                if safe is not None and safe.occupied and not safe.empty:
                    from src.controls import gamepad
                    if not self._input_active() or not gamepad.press(self.ctx, 'dpad_down'):
                        return self.round_fail('定位背包末排输入未送达')
                    self._scrolls += 1
                    self._input_stamp = self.last_screenshot_time
                    return self.round_wait('等待背包滚动后重新定位', wait=0.5)
        log.info('贝果整理背包：背包 %s/%s，标题 y=%s，整理可见的 %s 格（滚动 %s 次）',
                 count, capacity, header_y, len(centers), self._scrolls)
        return self.round_success('已定位背包格')

    def _safe_progress_text(self) -> str:
        return safe_progress(
            self.ledger, self.min_profit,
            earned=self.earned_profit, target_total=self.target_profit,
        )

    @property
    def refill_pending(self) -> bool:
        return self._refill is not None

    def _begin_pad_swap(self, choice: StoreChoice, safe: SafeSlotIndices) -> OperationRoundResult:
        header = self._find_header()
        if header is None or header[1] >= header[2]:
            log.info('贝果整理背包：未确认背包有空位，保留安全箱原物')
            return self.round_success(self.STATUS_DONE)
        value = self._cached_backpack_value(choice.mark)
        if value is None:
            return self.round_fail('未核实换入物品价值')
        log.info('贝果整理背包：准备把背包格 %s（%s）换入安全箱格 %s',
                 choice.source_index + 1, format_value(value), choice.dest_index + 1)
        self._refill = _SafeRefill(choice.dest_index, value, safe)
        if not self._pad_unstore_safe(self._refill):
            return self.round_fail('安全箱已满，手柄无法将低价值物品移回背包，停止并保留现场')
        return self.round_wait('已将低价值物品移回背包，准备重新比对价值', wait=0.3)

    def _pad_unstore_safe(self, refill: _SafeRefill) -> bool:
        """手柄模式把安全箱低价值格移回背包，确认该格空出并更新账本。"""
        from ..vision.pad_transfer import pad_move_safe_to_backpack

        dest_index = refill.slot
        base = self.last_screenshot_time
        last_stamp = [base if type(base) in (int, float) and isfinite(base) else 0.0]
        evicted_name: list[str] = []

        def capture() -> MatLike | None:
            stamp, frame = self.ctx.controller.screenshot()
            if (frame is None or type(stamp) not in (int, float) or not isfinite(stamp)
                    or stamp <= max(last_stamp[0], base if type(base) in (int, float) else 0)
                    or getattr(frame, 'shape', None) != (1080, 1920, 3)):
                return None
            if not self._grid_stable(frame):
                return None
            last_stamp[0] = stamp
            return frame

        def press(button: str) -> bool:
            if not self._input_active() or not pad_driven(self.ctx):
                return False
            from src.controls import gamepad
            return gamepad.press(self.ctx, button)

        def on_before_confirm(frame: MatLike) -> bool:
            header = self._find_header(frame)
            if (header is None or header[1] >= header[2] or inspect_safe_slots(frame) != refill.before
                    or slot_appearance_changed(self.last_screenshot, frame, SAFE_SLOT_CENTERS[dest_index])):
                return False
            # 账本用于规划。实际移出前核对选中格当前价值，避免同品质替换或估值过期。
            worth = read_item_worth(self.ctx, frame, SAFE_SLOT_CENTERS[dest_index])
            if (worth is None or not 0 < worth.total < refill.value or self.ledger is None
                    or worth.total != self.ledger.slot_values.get(dest_index)):
                return False
            name = read_item_name(self.ctx, frame)
            original_name = self.ledger.slot_names.get(dest_index)
            if name and original_name and name != original_name:
                return False
            if name:
                evicted_name.append(name)
            return True

        try:
            sent = pad_move_safe_to_backpack(
                self.ctx, dest_index, SAFE_SLOT_CENTERS,
                screenshot=capture, press=press, on_before_confirm=on_before_confirm,
            )
        except Exception:
            log.error('贝果整理背包：将安全箱物品移回背包失败', exc_info=True)
            return False
        if not sent:
            log.warning('贝果整理背包：未能把安全箱格 %s 的物品移回背包', dest_index + 1)
            return False
        deadline = time.monotonic() + 5.0
        last = last_stamp[0]
        while time.monotonic() < deadline:
            time.sleep(0.25)
            try:
                stamp, frame = self.ctx.controller.screenshot()
            except Exception:
                break
            if (frame is None or type(stamp) not in (int, float) or not isfinite(stamp)
                    or stamp <= last or getattr(frame, 'shape', None) != (1080, 1920, 3)):
                continue
            last = stamp
            if not self._grid_stable(frame):
                continue
            safe = inspect_safe_slots(frame)
            if safe is None or not refill.vacated(safe):
                continue
            if self.ledger is not None:
                self.ledger.clear_slot(dest_index)
            self._used.discard(dest_index)
            self._transfer_time = stamp
            self._invalidate_values()
            label = f'「{evicted_name[0]}」' if evicted_name else ''
            log.info(
                '贝果整理背包：安全箱格 %s %s 已移回背包，准备换入更高价值物品',
                dest_index + 1, label,
            )
            publish_status(
                f'价值比对：安全箱格 {dest_index + 1} {label}移回背包，准备换入更高价值物品'
                f'｜安全箱 {self._safe_progress_text()}',
                phase='价值比对', kind='bagel_exit_swap',
            )
            return True
        log.warning('贝果整理背包：安全箱格 %s 移回背包后未确认格子空出', dest_index + 1)
        return False

    def _cached_backpack_value(self, mark: BagelSlotMark) -> int | None:
        cached = self._value_cache.get(mark.index)
        if cached is None or cached[:2] != (mark.item_type, mark.quality):
            return None
        return cached[2]

    def _cached_backpack_name(self, mark: BagelSlotMark) -> str | None:
        cached = self._name_cache.get(mark.index)
        if cached is None or cached[:2] != (mark.item_type, mark.quality):
            return None
        return cached[2]

    def _cached_safe_value(self, mark: BagelSlotMark) -> int | None:
        """安全箱格已核实价值；优先本帧扫描值，其次本局账本，未核实时为 None。"""
        cached = self._safe_cache.get(mark.index)
        if cached is not None and cached[:2] == (mark.item_type, mark.quality):
            return cached[2]
        if self.ledger is None:
            return None
        return self.ledger.slot_value(mark.index, mark.item_type, mark.quality)

    def _unverified_swap(self, backpack, safes) -> str | None:
        """满箱时先核对所有候选，再决定是否换出本局入账的物品。"""
        if self.ledger is None or self.refill_pending:
            return None
        tracked = [m for m in safes if m.index not in self._used and m.index in self.ledger.slot_values]
        candidates = [m for m in backpack if m.item_type != ITEM_TYPE_CURRENCY]
        if not tracked or not candidates:
            return None
        missing = [f'背包 {m.index + 1}' for m in candidates if self._cached_backpack_value(m) is None]
        missing.extend(f'安全箱 {m.index + 1}' for m in tracked if self._cached_safe_value(m) is None)
        if not missing:
            return None
        reason = '留待独立背包整理' if self.in_search_panel else '保留背包现场'
        return f'未核实物品价值（{"、".join(missing)}），{reason}'

    def _value_signature_for(
        self, backpack: list[BagelSlotMark], safes: list[BagelSlotMark],
    ) -> tuple[tuple[tuple[int, str, str], ...], tuple[tuple[int, str, str], ...]]:
        return (
            tuple((mark.index, mark.item_type, mark.quality) for mark in backpack),
            tuple((mark.index, mark.item_type, mark.quality) for mark in safes),
        )

    def _invalidate_values(self) -> None:
        self._value_cache.clear()
        self._name_cache.clear()
        self._safe_cache.clear()
        self._value_signature = None

    VALUE_CLICK_WAIT: float = 0.25

    def _next_controller_frame(self, after: float) -> tuple[float, MatLike] | None:
        """取一张严格晚于 after 的 1080p 控制器新帧；测试替身或异常时返回 None。"""
        try:
            stamp, frame = self.ctx.controller.screenshot()
        except Exception:
            return None
        if (type(stamp) not in (int, float) or not isfinite(stamp) or stamp <= after
                or getattr(frame, 'shape', None) != (1080, 1920, 3)):
            return None
        return stamp, frame

    def _scan_mouse_values(self, backpack: list[BagelSlotMark], safes: list[BagelSlotMark]) -> bool | None:
        """前台键鼠模式：单击各格查看详情并记录价值；不拖动、不点击动作按钮。"""
        base = self.last_screenshot_time if type(self.last_screenshot_time) in (int, float) else 0.0
        first = self._next_controller_frame(base)
        if first is None:
            return False
        stamp, screen = first
        if not self._grid_stable(screen):
            return False
        scanned: list[str] = []

        def read_cell(mark: BagelSlotMark) -> tuple[bool, int | None, str | None]:
            nonlocal stamp, screen
            if not self._input_active() or pad_driven(self.ctx):
                return False, None, None
            if self.ctx.controller.click(mark.center, press_time=0.08) is False:
                return False, None, None
            time.sleep(self.VALUE_CLICK_WAIT)
            nxt = self._next_controller_frame(stamp)
            if nxt is None:
                return False, None, None
            stamp, screen = nxt
            if not self._grid_stable(screen):
                return False, None, None
            worth = read_item_worth(self.ctx, screen, mark.center)
            if worth is None:
                time.sleep(self.VALUE_CLICK_WAIT)
                nxt = self._next_controller_frame(stamp)
                if nxt is None or not self._grid_stable(nxt[1]):
                    return False, None, None
                stamp, screen = nxt
                worth = read_item_worth(self.ctx, screen, mark.center)
            return True, (worth.total if worth is not None else None), read_item_name(self.ctx, screen)

        for mark in sorted(backpack, key=lambda item: item.index):
            ok, value, name = read_cell(mark)
            if not ok or not self._input_active():
                self._invalidate_values()
                return None
            self._value_cache[mark.index] = (mark.item_type, mark.quality, value)
            if name:
                self._name_cache[mark.index] = (mark.item_type, mark.quality, name)
            scanned.append(
                f'格 {mark.index + 1} {mark.quality}{mark.item_type} = '
                + (format_value(value) if value is not None else '未读出'),
            )
        for mark in sorted(safes, key=lambda item: item.index):
            ok, value, name = read_cell(mark)
            if not ok or not self._input_active():
                self._invalidate_values()
                return None
            self._safe_cache[mark.index] = (mark.item_type, mark.quality, value)
            if self.ledger is not None:
                self.ledger.remember_slot(
                    mark.index, mark.item_type, mark.quality, value, name=name,
                )
            scanned.append(
                f'安全箱格 {mark.index + 1} {mark.quality}{mark.item_type} = '
                + (format_value(value) if value is not None else '未读出'),
            )
        if not scanned:
            return False
        self._transfer_time = stamp
        self._candidate = None
        log.info(
            '贝果整理背包：退出前价值比对：%s；安全箱 %s',
            '；'.join(scanned), self._safe_progress_text(),
        )
        publish_status(
            f'退出前价值比对：{"｜".join(scanned)}｜安全箱 {self._safe_progress_text()}',
            phase='价值比对', kind='bagel_exit_value',
        )
        return True

    def _scan_pad_safe(
        self, safes: list[BagelSlotMark], header: tuple[int, int, int] | None = None,
    ) -> bool | None:
        """手柄仅用方向键核对本局已入箱的未知价值。既有携带物不计为本局收益。"""
        ledger = self.ledger
        if self.in_search_panel or self.refill_pending or ledger is None or not pad_driven(self.ctx):
            return False
        targets = {
            mark.index: mark for mark in safes
            if mark.quality != QUALITY_UNKNOWN and mark.index in ledger.slot_values
            and ledger.slot_values[mark.index] is None
            and ledger.slot_items.get(mark.index, ())[:2] == (mark.item_type, mark.quality)
        }
        if not targets:
            return False
        before = inspect_safe_slots(self.last_screenshot)
        if before is None or not targets.keys() <= set(before.occupied):
            return False
        if not (self.min_profit or self.target_profit) and (
                before.empty or not any(value for _, _, value in self._value_cache.values())):
            return False
        header = header or self._find_header()
        if header is None:
            return False
        names: dict[int, str | None] = {}
        invalid = False

        def capture() -> MatLike | None:
            nonlocal invalid
            fresh = self._next_controller_frame(max(self.last_screenshot_time, self._transfer_time))
            if fresh is not None and self._input_active() and pad_driven(self.ctx):
                stamp, frame = fresh
                self._input_stamp = self._transfer_time = stamp
                current = self._find_header(frame)
                if (current is not None and abs(current[0] - header[0]) <= 3 and current[1:] == header[1:]
                        and inspect_safe_slots(frame) == before):
                    return frame
            invalid = True
            return None

        def press(button: str) -> bool:
            from src.controls import gamepad
            return (button in ('dpad_down', 'dpad_left', 'dpad_right')
                    and self._input_active() and pad_driven(self.ctx) and gamepad.press(self.ctx, button))

        def read(frame: MatLike, index: int) -> int | None:
            mark = targets[index]
            visible = inspect_occupied(frame, SAFE_SLOT_CENTERS, (index,))
            if not any((m.index, m.item_type, m.quality) == (index, mark.item_type, mark.quality) for m in visible):
                return None
            worth = read_item_worth(self.ctx, frame, SAFE_SLOT_CENTERS[index])
            name = read_item_name(self.ctx, frame)
            expected = ledger.slot_names.get(index)
            if (expected and name != expected) or (index in names and names[index] != name):
                return None
            names[index] = name
            return worth.total if worth is not None else None

        values = scan_grid_item_values(
            self.ctx, sorted(targets), SAFE_SLOT_CENTERS, 1, safe_row=True,
            screenshot=capture, press=press, value_reader=read,
        )
        if invalid or not self._input_active() or not pad_driven(self.ctx):
            return None
        for index, value in values.items():
            if type(value) is int and value > 0:
                ledger.remember_slot_value(index, value, name=names.get(index))
                log.info('贝果安全箱第 %s 格复核价值 %s', index + 1, format_value(value))
        return True

    def _scan_values(self, backpack: list[BagelSlotMark], safes: list[BagelSlotMark]) -> bool | None:
        """退出前读取可见背包物品价值，供填空/对换按最高价值选择。

        手柄模式用方向键移动焦点读取详情区，不按 A；任何一帧不稳定都中止并保留已读值。
        已完成扫描或没有可读目标时返回 False，调用方继续原来的候选确认流程。
        点击期间中断或画面失效时返回 None，本轮不能继续用旧格心。
        """
        signature = self._value_signature_for(backpack, safes)
        if signature == self._value_signature:
            return False
        self._invalidate_values()
        self._candidate = None
        self._value_signature = signature
        if not pad_driven(self.ctx):
            return self._scan_mouse_values(backpack, safes)
        if not backpack or not self._centers:
            return self._scan_pad_safe(safes)
        targets = tuple(sorted({
            mark.index for mark in backpack
            if 0 <= mark.index < len(self._centers)
        }))
        if not targets:
            return False
        rows = max(1, -(-len(self._centers) // len(_BACKPACK_XS)))
        marks = {mark.index: mark for mark in backpack}
        base = self.last_screenshot_time
        last_stamp = [base if type(base) in (int, float) and isfinite(base) else 0.0]
        names: dict[int, str | None] = {}

        def capture() -> MatLike | None:
            stamp, frame = self.ctx.controller.screenshot()
            if (frame is None or type(stamp) not in (int, float) or not isfinite(stamp)
                    or stamp <= max(last_stamp[0], base if type(base) in (int, float) else 0)
                    or getattr(frame, 'shape', None) != (1080, 1920, 3)):
                return None
            if not self._grid_stable(frame):
                return None
            last_stamp[0] = stamp
            return frame

        def press(button: str) -> bool:
            if not self._input_active() or not pad_driven(self.ctx):
                return False
            from src.controls import gamepad
            return gamepad.press(self.ctx, button)

        def value_reader(frame: MatLike, index: int) -> int | None:
            mark = marks.get(index)
            if mark is None:
                return None
            worth = read_item_worth(self.ctx, frame, self._centers[index])
            value = worth.total if worth is not None else None
            self._value_cache[index] = (mark.item_type, mark.quality, value)
            name = read_item_name(self.ctx, frame)
            if name:
                names[index] = name
                self._name_cache[index] = (mark.item_type, mark.quality, name)
            return value

        try:
            scanned = scan_grid_item_values(
                self.ctx, targets, tuple(self._centers), rows,
                screenshot=capture, press=press, value_reader=value_reader,
            )
        except Exception:
            log.error('贝果整理背包：退出前价值比对失败，保留原优先级', exc_info=True)
            scanned = {}
        self._transfer_time = last_stamp[0]
        safe_scanned = self._scan_pad_safe(safes)
        if safe_scanned is None:
            return None
        if not scanned:
            log.warning('贝果整理背包：未能读取背包物品价值，保留原优先级')
            return safe_scanned
        self._candidate = None
        notes: list[str] = []
        for mark in sorted(backpack, key=lambda item: item.index):
            value = self._cached_backpack_value(mark)
            note = f'格 {mark.index + 1} {mark.quality}{mark.item_type} = '
            note += format_value(value) if value is not None else '未读出'
            if mark.index in names:
                note += f'（{names[mark.index]}）'
            notes.append(note)
        log.info('贝果整理背包：背包价值比对：%s；安全箱 %s', '；'.join(notes), self._safe_progress_text())
        publish_status(
            f'背包价值比对：{"｜".join(notes)}｜安全箱 {self._safe_progress_text()}',
            phase='价值比对', kind='bagel_exit_value',
        )
        return True

    @node_from(from_name='定位背包格')
    @node_from(from_name='核对整理变化', status=_STATUS_NEXT)
    @operation_node(name='逐件换入安全箱')
    def store_next(self) -> OperationRoundResult:
        """每次只拖一件：能叠放先叠放；有空格就填，满了只和箱内最差的一格严格更优才对换。

        同优先级时比件数，件数严格更多才对换，规则与开箱入箱相同。换出来的物品落回
        背包，下一轮可能再参与比较；每次对换都让这一档的总件数严格增加，不会来回换。
        """
        # 确认搬运的画面可以作为下一轮首帧，更早的画面不能参与规划或判定整理结束。
        if (not self._after_input() or self.last_screenshot_time < self._transfer_time
                or self.last_screenshot_time <= self._candidate_time):
            return self._wait_candidate()
        self._candidate_time = self.last_screenshot_time
        if not self._backpack_open():
            return self._wait_panel('背包页不在画面内')
        screen = self.last_screenshot
        if not self._grid_stable(screen):
            return self._wait_panel('背包格位置变化')
        if not self._input_active():
            return self.round_fail('背包整理中断')
        safe = inspect_safe_slots(screen)
        if safe is None:
            return self._wait_panel('安全箱格子状态不明')
        self._panel_wait = 0
        backpack = self._backpack_marks()
        safes = inspect_occupied(screen, SAFE_SLOT_CENTERS, safe.occupied)
        if self.auction_card_capped and not self.refill_pending:
            # 达到周上限时，金卡仅在没有其他候选时填补空格，不能挤走安全箱物品。
            regular = [m for m in backpack if not is_auction_gold_card(m)]
            if regular or not safe.empty:
                backpack = regular
        # 手柄换物分两步。腾空后只能回填，不允许插入叠放、再次腾空或提前结束。
        if self._refill is not None and not self._refill.vacated(safe):
            return self.round_fail('安全箱换物期间格位变化，请接管')
        choice: StoreChoice | None = None if self.refill_pending else choose_stack_action(
            backpack, self.blueprint_priority,
            stack_target=lambda mark: find_stack_target(screen, mark, safes, self._stack_blocked),
        )
        if self._actions >= self.ACTION_LIMIT:
            if self.refill_pending:
                return self.round_fail('安全箱尚未回填，已达操作上限')
            return self.round_success(self.STATUS_DONE)
        if choice is None:
            # 退出前先读背包物品核实价值，空位按价值从高到低填，满箱按价值严格更高才对换。
            scanned = self._scan_values(backpack, safes)
            if scanned is None or not self._input_active():
                return self.round_fail('背包估值中断，停止整理')
            if scanned:
                return self.round_wait('已完成背包价值比对，等待新画面', wait=0.2)
            # 每次搬动后背包可能补位。只执行连续两帧一致的首步，已成功落格不再对换。
            empty = tuple(i for i in safe.empty if i not in self._used)
            targets = [m for m in safes if m.index not in self._used]
            if pad_driven(self.ctx):
                # 手柄不能指定落格。仅在满箱且双方都有核实价值时才规划换出。
                if not safe.empty and (problem := self._unverified_swap(backpack, safes)):
                    return self.round_fail(problem)
                if safe.empty or not any(self._cached_backpack_value(m) is not None for m in backpack):
                    targets = []
                else:
                    targets = [m for m in targets if self._cached_safe_value(m) is not None]
            plan = plan_store_moves(
                backpack, targets, empty, self.blueprint_priority,
                quantity=lambda mark: read_quantity(self.ctx, screen, mark.center),
                value_of=self._cached_backpack_value, safe_value_of=self._cached_safe_value,
            )
            if self._refill is not None and (
                    not plan or plan[0].dest_index != self._refill.slot
                    or (self._cached_backpack_value(plan[0].mark) or 0) < self._refill.value):
                return self.round_fail('未重新核实高价值物品，安全箱尚未回填，请接管')
            if not plan:
                if (self.in_search_panel and pad_driven(self.ctx) and backpack
                        and not any(self._cached_backpack_value(m) is not None for m in backpack)):
                    return self.round_fail('未能核实背包价值，留待独立背包整理')
                return self.round_success(self.STATUS_DONE)
            choice = plan[0]
        if not self._same_move(choice):
            self._candidate = choice
            return self._wait_candidate()
        if not self._input_active():
            return self.round_fail('背包整理中断')
        self._candidate = None
        self._checks = 0
        if choice.kind == ACTION_SWAP and pad_driven(self.ctx):
            return self._begin_pad_swap(choice, safe)
        self._pending_safe = safe
        self._transfer_time = self.last_screenshot_time
        target = next((mark for mark in safes if mark.index == choice.dest_index), None)
        self._pending_item_value = self._cached_backpack_value(choice.mark)
        self._pending_item_name = self._cached_backpack_name(choice.mark)
        log.info(
            '贝果整理背包：%s %s 背包格 %s -> 安全箱格 %s（%s）；目标=%s，估值=%s，蓝图优先=%s%s',
            choice.mark.quality, choice.mark.item_type, choice.source_index + 1, choice.dest_index + 1,
            _KIND_LABEL[choice.kind],
            f'{target.quality} {target.item_type}' if target is not None else '空格',
            format_value(self._pending_item_value) if self._pending_item_value is not None else '未核实',
            self.blueprint_priority, choice.quantity_note(),
        )
        publish_status(
            f'携带选择：背包格 {choice.source_index + 1} {choice.mark.quality}{choice.mark.item_type} '
            f'{format_value(self._pending_item_value) if self._pending_item_value is not None else "未核实"} '
            f'→ 安全箱格 {choice.dest_index + 1}（{_KIND_LABEL[choice.kind]}）'
            f'｜安全箱 {self._safe_progress_text()}',
            phase='价值比对', kind='bagel_exit_choice',
        )
        self._pending_before = self.last_screenshot.copy()
        self._pending_source = choice.source_index
        self._pending_dest = choice.dest_index
        self._pending_kind = choice.kind
        self._repeated = 0
        if self.ledger is not None:
            self.ledger.start_transfer(
                choice.dest_index, (choice.mark.item_type, choice.mark.quality), action=choice.kind,
            )
        if not self._drag(choice.source_index, choice.dest_index):
            self._skipped.add(choice.source_index)
            self._cancel_pending()
            if self.refill_pending:
                return self.round_fail('安全箱回填未发送，请接管')
            return self.round_wait('未发送转存，跳过该格', wait=0.2)
        return self.round_success('已拖拽一件', wait=0.7)

    def _wait_candidate(self) -> OperationRoundResult:
        self._checks += 1
        if self._checks >= self.PANEL_WAIT_LIMIT:
            return self.round_fail('整理目标持续不稳定')
        return self.round_wait('等待新一帧复核整理目标', wait=_PLAN_RECHECK_WAIT)

    def _same_move(self, step: StoreChoice) -> bool:
        previous = self._candidate
        # 每帧生成新的 Point，按格号及物品属性比较，避免依赖坐标对象身份。
        return previous is not None and (
            previous.kind == step.kind and previous.source_index == step.source_index
            and previous.dest_index == step.dest_index and previous.mark.quality == step.mark.quality
            and previous.mark.item_type == step.mark.item_type and previous.dest_type == step.dest_type
            and previous.dest_quality == step.dest_quality and previous.source_quantity == step.source_quantity
            and previous.dest_quantity == step.dest_quantity
        )

    @node_from(from_name='逐件换入安全箱', status='已拖拽一件')
    @operation_node(name='核对整理变化')
    def confirm_transfer(self) -> OperationRoundResult:
        """填空看安全箱目标格由空变有；对换看目标格外观变了；叠放见 `_confirm_stack`。

        不要求背包源格变空：背包取走一件后其余物品可能前移补位，这一点还没实机确认。
        """
        before = self._pending_before
        source = self._pending_source
        dest = self._pending_dest
        kind = self._pending_kind
        if before is None or source is None or dest is None or kind is None:
            return self.round_fail('缺少整理前后对照数据')
        if not self._after_input() or not self.last_screenshot_time > self._transfer_time:
            return self._wait_panel('等待整理后的新画面')
        self._transfer_time = self.last_screenshot_time
        if not self._backpack_open():
            return self._wait_panel('拖拽后背包页不在画面内')
        destination = SAFE_SLOT_CENTERS[dest]
        after = self.last_screenshot
        if not self._grid_stable(after):
            return self._wait_panel('等待背包格位置稳定')
        if not self._input_active():
            self._cancel_pending()
            return self.round_fail('背包整理中断')
        safe = inspect_safe_slots(after)
        previous = self._pending_safe
        if safe is None or previous is None or safe.locked != previous.locked:
            return self._wait_panel('等待安全箱状态稳定')
        if not set(previous.occupied).issubset(safe.occupied):
            return self._wait_panel('等待原有安全箱物品稳定')
        filled = set(previous.empty).intersection(safe.occupied)
        if len(filled) > 1:
            return self._wait_panel('无法确定实际入箱格')
        pad = pad_driven(self.ctx)
        if pad:
            if filled:
                dest = next(iter(filled))
                kind = ACTION_FILL
            elif kind == ACTION_FILL and self._repeated < self.DRAG_REPEAT_LIMIT:
                self._repeated += 1
                return self.round_wait('等待手柄入箱结果', wait=0.4)
        elif filled and (kind != ACTION_FILL or dest not in filled):
            return self._wait_panel('等待安全箱落格与拖拽目标一致')
        if kind == ACTION_STACK:
            return self._confirm_stack(before, after, source, dest)
        if kind == ACTION_FILL:
            done = dest in filled
        else:
            done = swap_visually_ok(before, after, self._centers[source], destination)
        if done:
            if self._refill is not None:
                if dest != self._refill.slot or safe != self._refill.before:
                    return self.round_fail('安全箱回填位置未确认，请接管')
                actual = inspect_occupied(after, SAFE_SLOT_CENTERS, [dest])
                if (len(actual) != 1 or actual[0].index != dest
                        or self._value_cache.get(source) != (
                            actual[0].item_type, actual[0].quality, self._pending_item_value,
                        )):
                    return self._wait_panel('等待安全箱回填物品与背包候选一致')
                self._refill = None
                self.swapped += 1
            elif kind == ACTION_FILL:
                self.moved += 1
            else:
                self.swapped += 1
            self._used.add(dest)
            if self.ledger is not None:
                self.ledger.confirm_transfer(dest, value=self._pending_item_value, name=self._pending_item_name)
            self._invalidate_values()
            self._clear_pending()
            return self.round_success(_STATUS_NEXT, wait=0.2)
        if (kind == ACTION_FILL and not pad and self._actions < self.ACTION_LIMIT
                and self._repeated < self.DRAG_REPEAT_LIMIT):
            source_center = self._centers[source]
            if (not slot_occupied(after, source_center) or slot_appearance_changed(before, after, source_center)
                    or safe != previous):
                return self._wait_panel('等待背包与安全箱状态稳定')
            self._repeated += 1
            self._pending_before = after.copy()
            if not self._drag(source, dest):
                self._cancel_pending()
                return self.round_fail('整理重拖未发送')
            return self.round_wait(f'整理画面未确认，第 {self._repeated} 次重拖', wait=0.7)
        if self.refill_pending:
            self._cancel_pending()
            return self.round_fail('安全箱回填未确认，请接管')
        log.warning('贝果整理背包：背包格 %s 拖拽后安全箱没有变化，跳过这一格', source + 1)
        if self.ledger is not None:
            self.ledger.cancel_transfer()
        self._skipped.add(source)
        self._clear_pending()
        return self.round_success(_STATUS_NEXT, wait=0.2)

    def _confirm_stack(self, before: MatLike, after: MatLike, source: int, dest: int) -> OperationRoundResult:
        """核对一次叠放：先看安全箱目标格图标变没变，再看背包源格。

        顺序与开箱入箱的叠放核对相同，理由也相同：两件不是同一种时游戏按对换处理，
        背包源格换进安全箱原来那件，仍然占着，只看源格会把对换当成没生效。

        - 目标格图标变了：是对换。把安全箱这一格拖回背包源格换回原样，
          这一对记为不可叠放，回挑选节点重挑。
        - 图标没变、源格外观变了：叠放成功。源格可能变空，也可能被后面的物品前移补上，
          两种都算；目标格图标没变，说明源格的东西没有换进别的格子。
        - 图标没变、源格也没变：拖拽没生效，或目标格已经叠满。重拖一次，
          仍不变就把这一对记为不可叠放，改走空格或对换。
        """
        destination = SAFE_SLOT_CENTERS[dest]
        source_center = self._centers[source]
        if not slot_occupied(after, destination):
            if self.ledger is not None:
                self.ledger.cancel_transfer()
            self._clear_pending()
            return self.round_fail('叠放后安全箱目标格为空，无法核对')
        if not stack_icon_unchanged(before, after, destination):
            if self.ledger is not None:
                self.ledger.cancel_transfer()
            self._stack_blocked.add((source, dest))
            self._clear_pending()
            if pad_driven(self.ctx):
                log.warning(
                    '贝果整理背包：叠放后安全箱第 %s 格图标变了（手柄焦点目标未核实），停止本次整理',
                    dest + 1,
                )
                return self.round_fail('手柄叠放后安全箱物品变化，无法安全复原')
            else:
                self._actions += 1
                if not self._input_active() or self.ctx.controller.drag_to(
                        end=source_center, start=destination, timing=self._drag_timing()) is False:
                    return self.round_fail('叠放复原未发送')
                log.warning(
                    '贝果整理背包：叠放后安全箱第 %s 格图标变了，不是同一种物品，已把该格拖回背包格 %s',
                    dest + 1, source + 1,
                )
            return self.round_success(_STATUS_NEXT, wait=0.7)
        if not slot_occupied(after, source_center) or slot_appearance_changed(before, after, source_center):
            if self.ledger is not None:
                self.ledger.confirm_transfer(value=self._pending_item_value, name=self._pending_item_name)
            self.stacked += 1
            self._invalidate_values()
            self._clear_pending()
            log.info('贝果整理背包：背包格 %s 已叠到安全箱第 %s 格', source + 1, dest + 1)
            return self.round_success(_STATUS_NEXT, wait=0.2)
        if self._repeated < self.DRAG_REPEAT_LIMIT and self._actions < self.ACTION_LIMIT:
            self._repeated += 1
            if pad_driven(self.ctx):
                return self.round_wait('等待手柄叠放结果', wait=0.4)
            self._pending_before = after.copy()
            if not self._drag(source, dest):
                self._cancel_pending()
                return self.round_fail('叠放重拖未发送')
            return self.round_wait(f'叠放画面无变化，第 {self._repeated} 次重拖', wait=0.7)
        log.info(
            '贝果整理背包：背包格 %s 叠到安全箱第 %s 格 %s 次都没变化（可能已叠满），改走空格或对换',
            source + 1, dest + 1, self.DRAG_REPEAT_LIMIT + 1,
        )
        if self.ledger is not None:
            self.ledger.cancel_transfer()
        self._stack_blocked.add((source, dest))
        self._clear_pending()
        return self.round_success(_STATUS_NEXT, wait=0.2)

    @node_from(from_name='定位背包格', status=STATUS_DONE)
    @node_from(from_name='逐件换入安全箱', status=STATUS_DONE)
    @node_from(from_name='打开背包', success=False)
    @node_from(from_name='定位背包格', success=False)
    @node_from(from_name='逐件换入安全箱', success=False)
    @node_from(from_name='核对整理变化', success=False)
    @operation_node(name='关闭背包', timeout_seconds=10)
    def close_backpack(self) -> OperationRoundResult:
        """独立背包页按 esc 关回局内；容器搜查面板模式保留面板交给关闭面板步骤。"""
        if not self._input_active():
            return self.round_fail('背包整理中断')
        if not self._after_input():
            return self.round_wait('等待背包画面刷新', wait=_PAGE_POLL_SECONDS)
        status = self.result_fail_status()
        if status is not None:
            return self.round_fail(status)
        if self.refill_pending:
            previous = self._previous_round_result
            reason = previous.status if previous is not None else None
            return self.round_fail(f'安全箱换物未完成，请接管（{reason or "未确认回填"}）')
        if self.in_search_panel or self.in_run_hud() or self._has('按钮-退出战斗', '战斗-菜单'):
            previous = self._previous_round_result
            if previous is not None and not previous.is_success:
                return self.round_fail(previous.status or '整理背包失败', data=previous.data)
            if self.in_search_panel and self._backpack_open():
                record_safe_items(self.ctx, self.last_screenshot, self.ledger)
            log.info('贝果整理背包：填入安全箱 %s 件，对换 %s 件，叠放 %s 件，跳过 %s 格',
                     self.moved, self.swapped, self.stacked, len(self._skipped))
            if self.ledger is not None:
                total, complete = self.ledger.loot_value()
                log.info(
                    '贝果整理背包：退出前携带价值比对结果 安全箱已核实 %s（%s）｜%s',
                    format_value(total), '全部可核实' if complete else '含未核实项',
                    self._safe_progress_text(),
                )
                publish_status(
                    f'退出前携带方案：安全箱已核实 {format_value(total)}'
                    f'{"（含未核实项）" if not complete else ""}｜{self._safe_progress_text()}',
                    phase='价值比对', kind='bagel_exit_done',
                )
            return self.round_success(
                self.STATUS_DONE,
                data={'moved': self.moved, 'swapped': self.swapped, 'stacked': self.stacked},
            )
        now = time.monotonic()
        if self._esc_at is not None and now - self._esc_at < _CLOSE_WAIT_SECONDS:
            return self.round_wait('等待背包页关闭', wait=_PAGE_POLL_SECONDS)
        if self._backpack_open():
            record_safe_items(self.ctx, self.last_screenshot, self.ledger)
            if not self._input_active():
                return self.round_fail('背包整理中断')
            self._input_stamp = self.last_screenshot_time
            press_back(self.ctx)
            self._esc_at = now
            return self.round_wait('关闭背包页', wait=_PAGE_POLL_SECONDS)
        return self.round_retry('等待回到局内画面', wait=0.5)

    def _backpack_marks(self) -> list[BagelSlotMark]:
        """已定位的背包格里有物品、品质认得出、且没被跳过的格子。"""
        marks: list[BagelSlotMark] = []
        for mark in inspect_occupied(self.last_screenshot, self._centers):
            if mark.index in self._skipped:
                continue
            if mark.quality == QUALITY_UNKNOWN:
                if mark.index not in self._logged_unknown:
                    self._logged_unknown.add(mark.index)
                    log.info('贝果整理背包：背包格 %s 品质认不出（类型=%s），不拖', mark.index + 1, mark.item_type)
                continue
            if self.collect_quality is not None and mark.quality != self.collect_quality:
                continue
            marks.append(mark)
        return marks

    def _wait_panel(self, reason: str) -> OperationRoundResult:
        """背包页或安全箱认不清时有界等待，超限按失败交给关闭节点。"""
        self._panel_wait += 1
        self._candidate = None
        if self._panel_wait < self.PANEL_WAIT_LIMIT:
            return self.round_wait(reason, wait=0.3)
        self._cancel_pending()
        return self.round_fail(reason)

    def after_operation_done(self, result: OperationResult) -> None:
        self._cancel_pending()
        super().after_operation_done(result)

    def _cancel_pending(self) -> None:
        if self.ledger is not None and self._pending_dest is not None:
            self.ledger.cancel_transfer()
        self._clear_pending()

    def _drag(self, source: int, dest: int) -> bool:
        """先按住再移动；后台手柄焦点核验失败时停止本次搬运，不猜测鼠标目标。"""
        if not self._input_active():
            return False
        self._actions += 1
        if pad_driven(self.ctx):
            return self._pad_store(source)
        sent = self.ctx.controller.drag_to(
            end=SAFE_SLOT_CENTERS[dest], start=self._centers[source], timing=self._drag_timing(),
        )
        return sent is not False

    def _pad_store(self, source: int) -> bool:
        """手柄焦点路径把背包物品放入安全箱；焦点核验失败时不发送鼠标拖拽。

        与容器面板同一套 RS+十字键+A（`pad_store_to_safe`）：背包面板「放入安全箱」
        在装备右边（方向由当场 OCR 决定，不写死）。手柄面板没有指定目标格的手段，
        游戏自行决定落格与叠放——填空和叠放两种 choice 在手柄下是同一动作，
        成效由画面核对裁决，核不进与拖拽一样跳过，不会更糟。

        网格滚动未覆盖：焦点下移触发滚动后格心位置失效，焦点核验会中止，
        只有当前可见排的物品能走通这条路。
        """
        if not self._centers:
            return False
        rows = max(1, -(-len(self._centers) // len(_BACKPACK_XS)))

        def press(button: str) -> bool:
            if not self._input_active() or not pad_driven(self.ctx):
                return False
            from src.controls import gamepad
            return gamepad.press(self.ctx, button)

        moving_icon = False

        def capture() -> MatLike | None:
            nonlocal moving_icon
            after = max(self.last_screenshot_time, self._transfer_time)
            stamp, screen = self.ctx.controller.screenshot()
            # 刚完成规划时取帧器可能还在提供同一帧。仅在发出第一步前等新帧。
            if (self._transfer_time == self.last_screenshot_time and screen is not None
                    and type(stamp) in (int, float) and stamp == after):
                for _ in range(3):
                    time.sleep(0.06)
                    stamp, screen = self.ctx.controller.screenshot()
                    if screen is None or stamp != after:
                        break
            if (screen is None or type(stamp) not in (int, float) or not isfinite(stamp)
                    or stamp <= after):
                log.warning('贝果手柄回填：未取得新画面')
                return None
            # 确认落格的截图须晚于手柄最后一次核对焦点的画面。
            self._transfer_time = stamp
            if not self._grid_stable(screen):
                log.warning('贝果手柄回填：背包格位置未核实')
                return None
            if self._pending_before is not None and slot_appearance_changed(
                    self._pending_before, screen, self._centers[source]):
                # 机密资料等物品的模型会原地旋转。允许继续移动焦点，
                # 确认前须再读详情中的名称、总价并复核安全箱。
                centers = (self._centers[source],)
                old = inspect_occupied(self._pending_before, centers)
                new = inspect_occupied(screen, centers)
                if (not self._pending_item_name or not self._pending_item_value or not old or not new
                        or old[0].quality == QUALITY_UNKNOWN
                        or (old[0].quality, old[0].item_type) != (new[0].quality, new[0].item_type)):
                    log.warning('贝果手柄回填：背包格 %s 外观变化，无法核实物品', source + 1)
                    return None
                moving_icon = True
            return screen

        from ..vision.pad_transfer import pad_store_to_safe

        def on_before_confirm(frame: MatLike) -> bool:
            worth = read_item_worth(self.ctx, frame, self._centers[source])
            name = read_item_name(self.ctx, frame)
            if (self._refill is not None or moving_icon) and (
                    worth is None or worth.total != self._pending_item_value
                    or (self._pending_item_name and name != self._pending_item_name)
                    or self._pending_safe is None or inspect_safe_slots(frame) != self._pending_safe):
                log.warning('贝果手柄回填：确认前的名称、估值或安全箱与计划不符')
                return False
            if worth is not None:
                self._pending_item_value = worth.total
            if name:
                self._pending_item_name = name
            return True

        sent, _focus = pad_store_to_safe(
            self.ctx,
            self._centers[source],
            tuple(self._centers),
            rows,
            screenshot=capture,
            press=press,
            on_before_confirm=on_before_confirm,
        )
        return sent

    def _drag_timing(self) -> DragTiming:
        """按前后台选拖拽时序。"""
        return self.BACKGROUND_DRAG_TIMING if self.ctx.controller.background_mode else self.FOREGROUND_DRAG_TIMING

    def _clear_pending(self) -> None:
        """丢掉这一次拖拽的前后对照。"""
        self._pending_safe = None
        self._pending_before = None
        self._pending_source = None
        self._pending_dest = None
        self._pending_kind = None
        self._pending_item_value = None
        self._pending_item_name = None
        self._repeated = 0
