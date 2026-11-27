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
每次先用 OCR 找「背包(n/20)」标题，按标题定各排格心；件数多于可见格时先往下滚。
几何取自一张实机截图（1920×1080）：标题行心 y=373 时，背包首排格心 y=450，排距 120，
每排 5 格，列心 x=259/360/461/562/662；卡片上下各约 55 像素。左栏底部固定压着安全箱面板，
卡片下沿须在 y=795 以上才算完整可见。安全箱格心与搜查面板相同（y=898），沿用 ``inspect_safe_slots``。
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from onedragon.base.controller.drag_timing import DragTiming
from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import pad_driven
from ..vision.item_vision import (
    ACTION_FILL,
    ACTION_STACK,
    ACTION_SWAP,
    QUALITY_UNKNOWN,
    BagelSlotMark,
    choose_store_action,
    find_stack_target,
    inspect_occupied,
    stack_icon_unchanged,
)
from ..vision.quantity import read_quantity
from ..vision.slots import (
    SAFE_SLOT_CENTERS,
    inspect_safe_slots,
    slot_appearance_changed,
    slot_occupied,
)
from .operation import BagelOperation, press_back
from .store import record_safe_items

if TYPE_CHECKING:
    from cv2.typing import MatLike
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
_BACKPACK_ROWS: int = 4
_FIRST_ROW_OFFSET: int = 77
"""标题行心到首排格心的纵向距离。"""
_ROW_STEP: int = 120
_CARD_HALF_HEIGHT: int = 55
_VISIBLE_TOP: int = 95
"""独立背包页左栏可见区上沿（页签栏下方）。"""
_SEARCH_VISIBLE_TOP: int = 40
"""搜查面板左栏可见区上沿（无顶部页签栏）。"""
_VISIBLE_BOTTOM: int = 795
"""左栏可见区下沿，再往下是固定的安全箱面板。"""
_SCROLL_POS: Point = Point(461, 600)
"""在左栏上滚动鼠标滚轮的位置。"""
_SCROLL_LIMIT: int = 6
_HEADER_PATTERN: re.Pattern[str] = re.compile(r'背包.*?(\d+)/(\d+)')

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


class BagelOrganizeBackpack(BagelOperation):
    """打开局内背包页，把背包物品按优先级换进安全箱，再关掉背包页。

    只看定位时完整可见的几排；滚不到的排不参与整理。品质认不出的格子不拖，
    格心没对准时格子会被读成未知品质，不能拿它去换安全箱里的东西。
    任何一步失败都只影响整理本身：调用方照常退出，安全箱里已有的物资不受影响。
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
    ) -> None:
        """
        Args:
            ctx: 运行上下文。
            blueprint_priority: 蓝图是否优先入箱，与开箱入箱同一开关。
            ledger: 本局安全箱物品账本；给定时整理后按画面覆盖，只用于统计日志。
            in_search_panel: 是否直接在已打开的容器搜查面板左栏整理；为 True 时不按 B 打开，
                也不按 esc 关闭面板，由调用方继续关闭搜查面板。
            pickup_at: 若刚在搜查面板执行过「全部拾取」，传入点按时刻（monotonic），用于空包复核。
        """
        super().__init__(ctx, op_name='贝果-整理背包', timeout_seconds=60)
        self.blueprint_priority: bool = blueprint_priority
        self.ledger: BagelSafeLedger | None = ledger
        self.in_search_panel: bool = in_search_panel
        self._pickup_at: float | None = pickup_at
        self.moved: int = 0
        self.swapped: int = 0
        self.stacked: int = 0
        self._actions: int = 0
        self._skipped: set[int] = set()
        self._stack_blocked: set[tuple[int, int]] = set()
        """试过叠放却没成的（背包格, 安全箱格）；本次整理不再试这一对。"""
        self._panel_wait: int = 0
        self._pending_before: MatLike | None = None
        self._pending_source: int | None = None
        self._pending_dest: int | None = None
        self._pending_kind: str | None = None
        self._repeated: int = 0
        self._pressed_at: float | None = None
        self._esc_at: float | None = None
        """关背包时按 esc 的时刻（monotonic）；None 表示还没按。"""
        self._centers: tuple[Point, ...] = ()
        self._scrolls: int = 0
        self._last_header_y: int | None = None
        self._logged_unknown: set[int] = set()
        self._empty_rechecked: bool = False

    def handle_init(self) -> None:
        """每次执行清空计数与待核对拖拽。"""
        super().handle_init()
        self.moved = 0
        self.swapped = 0
        self.stacked = 0
        self._actions = 0
        self._skipped = set()
        self._stack_blocked = set()
        self._panel_wait = 0
        self._pressed_at = None
        self._esc_at = None
        self._centers = ()
        self._scrolls = 0
        self._last_header_y = None
        self._logged_unknown = set()
        self._empty_rechecked = False
        self._clear_pending()

    @property
    def _visible_top(self) -> int:
        """当前宿主界面下左栏可见区上沿。"""
        return _SEARCH_VISIBLE_TOP if self.in_search_panel else _VISIBLE_TOP

    def _backpack_open(self) -> bool:
        """宿主界面是否处于可操作状态。

        独立背包页要求背包页签与安全箱同时可见、且非搜查面板；
        容器搜查面板模式要求安全箱与搜查标题同时可见。
        """
        if self.in_search_panel:
            return self._has('搜查安全箱') and (self._has('搜查容器标题') or self._has('电子保险箱标题'))
        return (
            self._has('背包页签')
            and self._has('搜查安全箱')
            and not self._has('搜查容器标题')
            and not self._has('电子保险箱标题')
        )

    @operation_node(name='打开背包', is_start_node=True, timeout_seconds=10)
    def open_backpack(self) -> OperationRoundResult:
        """局内画面按 B；容器内模式只确认搜查面板仍在，不按键。"""
        status = self.result_fail_status()
        if status is not None:
            return self.round_fail(status)
        if self._backpack_open():
            return self.round_success('背包已打开')
        if self.in_search_panel:
            return self.round_fail('搜查面板已关闭，无法在容器内整理背包')
        if self._has('搜查容器标题') or self._has('电子保险箱标题'):
            press_back(self.ctx)
            return self.round_wait('先关闭搜查面板', wait=0.5)
        if self._pressed_at is not None and time.monotonic() - self._pressed_at < _REPRESS_SECONDS:
            return self.round_wait('等待背包页', wait=_PAGE_POLL_SECONDS)
        if self.in_run_hud():
            if pad_driven(self.ctx):
                # 2026-11-27 手动 probe 实证：手柄模式开局内背包 = 长按 View（⧉）。
                from src.controls import gamepad
                if not gamepad.press(self.ctx, 'back', BACKPACK_PAD_HOLD_SECONDS):
                    return self.round_retry('手柄输入未送达', wait=0.5)
                self._pressed_at = time.monotonic()
                return self.round_wait('已长按 View 打开背包', wait=_PAGE_POLL_SECONDS)
            self.ctx.controller.btn_press(BACKPACK_KEY, press_time=0.1)
            self._pressed_at = time.monotonic()
            return self.round_wait('已按 B 打开背包', wait=_PAGE_POLL_SECONDS)
        return self.round_retry('未识别局内画面，无法打开背包', wait=0.5)

    def _find_header(self) -> tuple[int, int] | None:
        """在左栏找「背包(n/20)」标题，返回（标题行心纵坐标, 件数）；找不到为 None。"""
        texts = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot, rect=self.ctx.screen_loader.get_area('贝果-局内', '背包标题').rect,
        )
        for item in texts:
            match = _HEADER_PATTERN.search(str(item.data).replace(' ', ''))
            if match is not None:
                return int(item.center.y), int(match.group(1))
        return None

    @node_from(from_name='打开背包')
    @operation_node(name='定位背包格', timeout_seconds=10)
    def locate_grid(self) -> OperationRoundResult:
        """按标题定格心；件数为 0 直接完成，件数多于可见格时往下滚。"""
        if not self._backpack_open():
            return self._wait_panel('背包页不在画面内')
        header = self._find_header()
        if header is None:
            if self._scrolls < _SCROLL_LIMIT:
                # 标题可能被滚出上沿，往回滚一格再找。
                self._scrolls += 1
                self._last_header_y = None
                self.ctx.controller.scroll(-1, _SCROLL_POS)
                return self.round_wait('找不到背包标题，往上滚一格', wait=0.5)
            return self.round_fail('左栏里找不到背包标题')
        header_y, count = header
        if count == 0:
            if (self._pickup_at is not None and not self._empty_rechecked
                    and time.monotonic() - self._pickup_at < _EMPTY_RECHECK_SECONDS):
                self._empty_rechecked = True
                return self.round_wait('背包暂显示 0 件，等待全部拾取刷新', wait=_EMPTY_RECHECK_WAIT)
            log.info('贝果整理背包：背包 0 件，跳过整理')
            return self.round_success(self.STATUS_DONE)
        needed_rows = min(_BACKPACK_ROWS, max(1, -(-count // len(_BACKPACK_XS))))
        rows = self._visible_rows(header_y, self._visible_top)
        if (len(rows) < needed_rows and self._scrolls < _SCROLL_LIMIT
                and header_y != self._last_header_y):
            self._scrolls += 1
            self._last_header_y = header_y
            self.ctx.controller.scroll(1, _SCROLL_POS)
            return self.round_wait('往下滚动背包', wait=0.5)
        self._centers = tuple(
            Point(x, header_y + _FIRST_ROW_OFFSET + _ROW_STEP * row) for row in rows for x in _BACKPACK_XS
        )
        log.info('贝果整理背包：背包 %s 件，标题 y=%s，可见第 %s 排（滚动 %s 次）',
                 count, header_y, '、'.join(str(row + 1) for row in rows) or '无', self._scrolls)
        if len(rows) < needed_rows:
            log.warning('贝果整理背包：背包有 %s 排物品，只看得到 %s 排，其余不参与整理', needed_rows, len(rows))
        if not rows:
            return self.round_fail('背包格都不在可见区')
        return self.round_success('已定位背包格')

    @staticmethod
    def _visible_rows(header_y: int, visible_top: int = _VISIBLE_TOP) -> list[int]:
        """标题在 header_y 时，卡片上下沿都落在左栏可见区内的排号（从 0 开始）。"""
        rows: list[int] = []
        for row in range(_BACKPACK_ROWS):
            center = header_y + _FIRST_ROW_OFFSET + _ROW_STEP * row
            if center - _CARD_HALF_HEIGHT >= visible_top and center + _CARD_HALF_HEIGHT <= _VISIBLE_BOTTOM:
                rows.append(row)
        return rows

    @node_from(from_name='定位背包格')
    @node_from(from_name='核对整理变化', status=_STATUS_NEXT)
    @operation_node(name='逐件换入安全箱')
    def store_next(self) -> OperationRoundResult:
        """每次只拖一件：能叠放先叠放；有空格就填，满了只和箱内最差的一格严格更优才对换。

        同优先级时比件数，件数严格更多才对换，规则与开箱入箱相同。换出来的物品落回
        背包，下一轮可能再参与比较；每次对换都让这一档的总件数严格增加，不会来回换。
        """
        if not self._backpack_open():
            return self._wait_panel('背包页不在画面内')
        screen = self.last_screenshot
        safe = inspect_safe_slots(screen)
        if safe is None:
            return self._wait_panel('安全箱格子状态不明')
        self._panel_wait = 0
        backpack = self._backpack_marks()
        safes = inspect_occupied(screen, SAFE_SLOT_CENTERS, safe.occupied)
        choice = choose_store_action(
            backpack, safes, safe.empty, self.blueprint_priority,
            stack_target=lambda mark: find_stack_target(screen, mark, safes, self._stack_blocked),
            quantity=lambda mark: read_quantity(self.ctx, screen, mark.center),
        )
        if choice is None:
            return self.round_success(self.STATUS_DONE)
        if self._actions >= self.ACTION_LIMIT:
            log.warning('贝果整理背包：已拖拽 %s 次，停止整理', self._actions)
            return self.round_success(self.STATUS_DONE)
        target = next((mark for mark in safes if mark.index == choice.dest_index), None)
        log.info(
            '贝果整理背包：%s %s 背包格 %s -> 安全箱格 %s（%s）；目标=%s，蓝图优先=%s%s',
            choice.mark.quality, choice.mark.item_type, choice.source_index + 1, choice.dest_index + 1,
            _KIND_LABEL[choice.kind],
            f'{target.quality} {target.item_type}' if target is not None else '空格',
            self.blueprint_priority, choice.quantity_note(),
        )
        self._pending_before = self.last_screenshot.copy()
        self._pending_source = choice.source_index
        self._pending_dest = choice.dest_index
        self._pending_kind = choice.kind
        self._repeated = 0
        if self.ledger is not None:
            self.ledger.start_transfer(choice.dest_index, (choice.mark.item_type, choice.mark.quality))
        self._drag(choice.source_index, choice.dest_index)
        return self.round_success('已拖拽一件', wait=0.7)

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
        if not self._backpack_open():
            return self._wait_panel('拖拽后背包页不在画面内')
        destination = SAFE_SLOT_CENTERS[dest]
        after = self.last_screenshot
        if kind == ACTION_STACK:
            return self._confirm_stack(before, after, source, dest)
        if kind == ACTION_FILL:
            done = not slot_occupied(before, destination) and slot_occupied(after, destination)
        else:
            done = slot_occupied(after, destination) and slot_appearance_changed(before, after, destination)
        if done:
            if self.ledger is not None:
                self.ledger.confirm_transfer()
            if kind == ACTION_FILL:
                self.moved += 1
            else:
                self.swapped += 1
            self._clear_pending()
            return self.round_success(_STATUS_NEXT, wait=0.2)
        if self._repeated < self.DRAG_REPEAT_LIMIT:
            self._repeated += 1
            self._pending_before = after.copy()
            self._drag(source, dest)
            return self.round_wait(f'整理画面未确认，第 {self._repeated} 次重拖', wait=0.7)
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
                # 手柄模式反向拖拽不生效，物品去向是游戏自动落格决定的；
                # 安全箱里那件仍在箱内（游戏不会把它换出去），没有资产风险，只记不撤。
                log.warning(
                    '贝果整理背包：叠放后安全箱第 %s 格图标变了（手柄模式无法拖回换原样），记为不可叠放',
                    dest + 1,
                )
            else:
                self._actions += 1
                self.ctx.controller.drag_to(end=source_center, start=destination, timing=self._drag_timing())
                log.warning(
                    '贝果整理背包：叠放后安全箱第 %s 格图标变了，不是同一种物品，已把该格拖回背包格 %s',
                    dest + 1, source + 1,
                )
            return self.round_success(_STATUS_NEXT, wait=0.7)
        if not slot_occupied(after, source_center) or slot_appearance_changed(before, after, source_center):
            if self.ledger is not None:
                self.ledger.confirm_transfer()
            self.stacked += 1
            self._clear_pending()
            log.info('贝果整理背包：背包格 %s 已叠到安全箱第 %s 格', source + 1, dest + 1)
            return self.round_success(_STATUS_NEXT, wait=0.2)
        if self._repeated < self.DRAG_REPEAT_LIMIT:
            self._repeated += 1
            self._pending_before = after.copy()
            self._drag(source, dest)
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
        status = self.result_fail_status()
        if status is not None:
            return self.round_fail(status)
        if self.in_search_panel:
            previous = self._previous_round_result
            if previous is not None and not previous.is_success:
                return self.round_fail(previous.status or '容器内整理背包失败', data=previous.data)
            if self._backpack_open():
                record_safe_items(self.ctx, self.last_screenshot, self.ledger)
            log.info('贝果整理背包（容器内）：填入安全箱 %s 件，对换 %s 件，叠放 %s 件，跳过 %s 格',
                     self.moved, self.swapped, self.stacked, len(self._skipped))
            return self.round_success(
                self.STATUS_DONE,
                data={'moved': self.moved, 'swapped': self.swapped, 'stacked': self.stacked},
            )
        if self.in_run_hud() or self._has('按钮-退出战斗', '战斗-菜单'):
            log.info('贝果整理背包：填入安全箱 %s 件，对换 %s 件，叠放 %s 件，跳过 %s 格',
                     self.moved, self.swapped, self.stacked, len(self._skipped))
            return self.round_success(
                self.STATUS_DONE,
                data={'moved': self.moved, 'swapped': self.swapped, 'stacked': self.stacked},
            )
        now = time.monotonic()
        if self._esc_at is not None and now - self._esc_at < _CLOSE_WAIT_SECONDS:
            return self.round_wait('等待背包页关闭', wait=_PAGE_POLL_SECONDS)
        if self._backpack_open():
            record_safe_items(self.ctx, self.last_screenshot, self.ledger)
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
            marks.append(mark)
        return marks

    def _wait_panel(self, reason: str) -> OperationRoundResult:
        """背包页或安全箱认不清时有界等待，超限按失败交给关闭节点。"""
        self._panel_wait += 1
        if self._panel_wait < self.PANEL_WAIT_LIMIT:
            return self.round_wait(reason, wait=0.3)
        if self.ledger is not None and self._pending_dest is not None:
            self.ledger.cancel_transfer()
        self._clear_pending()
        return self.round_fail(reason)

    def _drag(self, source: int, dest: int) -> None:
        """先按住再移动，与开箱入箱同一套拖拽时序；后台手柄走 RS+十字键+A 焦点路径。"""
        self._actions += 1
        if pad_driven(self.ctx) and self._pad_store(source):
            return
        self.ctx.controller.drag_to(
            end=SAFE_SLOT_CENTERS[dest], start=self._centers[source], timing=self._drag_timing(),
        )

    def _pad_store(self, source: int) -> bool:
        """手柄焦点路径把背包物品放入安全箱；中止返回 False（调用方回退拖拽由画面核对兜底）。

        与容器面板同一套 RS+十字键+A（`pad_store_to_safe`）：背包面板「放入安全箱」
        在装备右边（方向由当场 OCR 决定，不写死）。手柄面板没有指定目标格的手段，
        游戏自行决定落格与叠放——填空/对换/叠放三种 choice 在手柄下是同一动作，
        成效由画面核对裁决，核不进与拖拽一样跳过，不会更糟。

        网格滚动未覆盖：焦点下移触发滚动后格心位置失效，焦点核验会中止，
        只有当前可见排的物品能走通这条路。
        """
        if not self._centers:
            return False
        rows = max(1, -(-len(self._centers) // len(_BACKPACK_XS)))

        def screenshot() -> MatLike:
            _stamp, screen = self.ctx.controller.screenshot()
            return screen if screen is not None else self.last_screenshot

        def press(button: str) -> bool:
            from src.controls import gamepad
            return gamepad.press(self.ctx, button)

        from ..vision.pad_transfer import pad_store_to_safe
        sent, _focus = pad_store_to_safe(
            self.ctx,
            self._centers[source],
            tuple(self._centers),
            rows,
            screenshot=screenshot,
            press=press,
        )
        return sent

    def _drag_timing(self) -> DragTiming:
        """按前后台选拖拽时序。"""
        return self.BACKGROUND_DRAG_TIMING if self.ctx.controller.background_mode else self.FOREGROUND_DRAG_TIMING

    def _clear_pending(self) -> None:
        """丢掉这一次拖拽的前后对照。"""
        self._pending_before = None
        self._pending_source = None
        self._pending_dest = None
        self._pending_kind = None
        self._repeated = 0
