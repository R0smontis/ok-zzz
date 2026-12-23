# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/operation/check_keycard.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..screenshot import save_screenshot
from ..vision.keycard_pack import (
    CELL_COUNT,
    DETAIL_TITLE_RECT,
    FILTER_ALL_POS,
    MAP_TAB_POS,
    PACK_BUTTON_POS,
    PACK_CLOSE_POS,
    cell_center,
    count_rect,
    match_pack_card,
    parse_pack_count,
    selected_pack_cell,
    selected_pack_map,
    title_matches,
)
from ..vision.screen import parse_capacity_pair, read_area
from .operation import BagelOperation

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from onedragon.base.geometry.rectangle import Rect
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

FILTER_CHECKS: int = 4
"""切到「全部」筛选最多点几次；全仓占用读数依赖它。"""
PACK_OPEN_CLICKS: int = 4
"""点钥匙按钮打开卡包的最多次数。"""
PACK_CLOSE_CLICKS: int = 4
"""点关闭按钮的最多次数；用完仍没关上就停止，保留现场。"""
TAB_CLICK_MAX: int = 3
"""切换地图后必须辨认出页签高亮，最多点击三次。"""
CELL_CLICK_MAX: int = 2
"""复核卡名时最多点同一格两次，未选中就略过。"""
COUNT_READ_MAX: int = 3
"""认出卡格后，读不清持有张数时最多重读几帧。"""
CELL_SETTLE_SECONDS: float = 0.5
"""点卡格后等右侧详情切换的时间。"""


@dataclass(frozen=True)
class KeycardStock:
    """一次读卡包的结果：各已选房间的持有张数和仓库占用。"""

    counts: dict[str, int | None]
    """房间标识 -> 持有张数；没找到卡或读不清张数为 None。"""
    capacity: tuple[int, int] | None
    """仓库 ``(占用, 容量)``；读不到为 None，自动买卡按它定张数。"""


class BagelCheckKeycard(BagelOperation):
    """打开邦邦卡包，读所选地图页上各已选房间门禁卡的持有张数，读完关闭卡包。

    持有张数包含仓库和安全箱里的卡。先用卡面模板在同一帧定位各房间的卡格，读格下方的张数；
    模板认不出的房间，再逐格核对选中高亮和右侧卡名，读选中格的张数。找不到或读不清的房间记为未知。

    结果的 ``data`` 是 ``KeycardStock``。至少一个房间可用（张数未知，或多于 ``reserve``，
    且不在 ``unavailable`` 里）时以 ``STATUS_OK`` 成功；全部房间都已读到且没有可用的卡时以
    ``STATUS_NONE_AVAILABLE`` 结束；给了 ``need_groups`` 且其中某组房间都不可用时以 ``STATUS_NEED_BUY``
    结束；一个房间都没读到时按读取失败结束，``data`` 为 None。

    ``from_prepare`` 为真时从备战页进出仓库；否则就在当前仓库（结算仓库）读，读完不离开。
    无论读到什么，结束前都会关掉卡包。
    """

    STATUS_OK: str = '房卡库存充足'
    STATUS_NONE_AVAILABLE: str = '仓库没有可用的已选房间门禁卡'
    STATUS_NEED_BUY: str = '有出生点能去的已选房间都没有可用的门禁卡'
    STOP_STATUSES: tuple[str, ...] = (STATUS_NONE_AVAILABLE, STATUS_NEED_BUY)
    """没有可用的卡或有出生点无房可去：调用方应买卡或正常结束任务。"""

    def __init__(
        self, ctx: ZContext, map_name: str, rooms: Sequence[tuple[str, str]], *, from_prepare: bool,
        reserve: int = 0, unavailable: Collection[str] = (), need_groups: Sequence[Collection[str]] = (),
        buy_pending: Mapping[str, int] | None = None,
    ) -> None:
        """
        Args:
            map_name: 房间所在地图，决定点卡包里的哪个页签。
            rooms: 要读的房间 ``(标识, 显示名称)``，按房间清单顺序。标识用于定位卡面模板，
                显示名称与卡包详情里的卡名一致，模板认不出时按卡名复核。
            from_prepare: 是否从备战页进入仓库并在读完后返回备战。
            reserve: 保留张数；持有张数不多于它就按没有可用的卡处理。
            unavailable: 照常读张数、但不算作可用的房间，例如本次运行刷卡处已显示没卡的房间。
            need_groups: 每组是一个出生点能去的房间；某组都不可用时以 ``STATUS_NEED_BUY`` 结束，
                由调用方先买卡。为空时只在全部房间都不可用时停止。
            buy_pending: 已自动买卡、尚未核验到账的房间 -> 买前张数；入场前必须读清且多于买前张数。
        """
        super().__init__(ctx, op_name='贝果-核对房卡库存', timeout_seconds=90)
        self.map_name: str = map_name
        self.rooms: tuple[tuple[str, str], ...] = tuple(rooms)
        self.from_prepare: bool = from_prepare
        self.reserve: int = reserve
        self.unavailable: frozenset[str] = frozenset(unavailable)
        self.need_groups: tuple[frozenset[str], ...] = tuple(frozenset(group) for group in need_groups)
        self.buy_pending: dict[str, int] = dict(buy_pending) if buy_pending else {}
        self.capacity: tuple[int, int] | None = None
        self.counts: dict[str, int | None] = {}
        """已有结论的房间 -> 张数；放弃读取的房间值为 None。"""
        self.outcome: OperationRoundResult | None = None
        self._filter_clicks: int = 0
        self._pack_clicks: int = 0
        self._close_clicks: int = 0
        self._viewing_backpack: bool = False
        self._tab_clicks: int = 0
        self._template_cells: dict[str, int] | None = None
        """卡面模板定位到的房间 -> 卡格；页签确认后匹配一次，之前为 None。"""
        self._template_reads: int = 0
        self._cell: int = 0
        self._cell_clicks: int = 0
        self._title_room: str | None = None
        self._title_confirmed: bool = False
        self._count_reads: int = 0

    def handle_init(self) -> None:
        """重复执行时清除前次读数与进度。"""
        super().handle_init()
        self.capacity = None
        self.counts = {}
        self.outcome = None
        self._filter_clicks = 0
        self._pack_clicks = 0
        self._close_clicks = 0
        self._viewing_backpack = False
        self._tab_clicks = 0
        self._template_cells = None
        self._template_reads = 0
        self._visit_cell(0)

    def _at_warehouse(self) -> bool:
        return self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success

    def _at_prepare(self) -> bool:
        return self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success

    def _pack_open(self) -> bool:
        return self._has('标题', '贝果-卡包')

    def _ocr(self, rect: Rect) -> str:
        matches = self.ctx.ocr_service.get_ocr_result_list(self.last_screenshot, rect=rect, crop_first=True)
        return ''.join(match.data for match in sorted(matches, key=lambda match: (match.y, match.x)))

    @operation_node(name='打开核对仓库', is_start_node=True, timeout_seconds=20)
    def open_warehouse(self) -> OperationRoundResult:
        """备战页先切到背包视图，再点「前往仓库」；已在仓库时直接开始。"""
        if self._at_warehouse():
            return self.round_success()
        if not self.from_prepare:
            return self.round_retry('等待仓库画面', wait=0.5)
        if not self._at_prepare():
            return self.round_retry('等待备战仓库打开', wait=0.5)
        if self.node_clicked:
            return self.round_wait('已点击前往仓库，等待切换', wait=0.5)
        if self.round_by_find_area(self.last_screenshot, '贝果-备战', '前往仓库').is_success:
            result = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-备战', '前往仓库', success_wait=0.5, retry_wait=0.5,
            )
            if result.is_success:
                self.node_clicked = True
                return self.round_wait('等待备战仓库', wait=0.5)
            return result
        if not self._viewing_backpack:
            self._viewing_backpack = True
            result = self.round_by_click_area('贝果-备战', '背包数量')
            if result.is_success:
                return self.round_wait('切换到备战背包视图', wait=0.5)
            return result
        return self.round_retry('未识别前往仓库', wait=0.5)

    @node_from(from_name='打开核对仓库')
    @operation_node(name='读取仓库容量', timeout_seconds=15)
    def read_capacity(self) -> OperationRoundResult:
        """筛选切到「全部」后读仓库 ``(占用, 容量)``；读不到只记警告，容量用于自动买卡定张数。"""
        header = read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')
        if '全部' in header:
            self.capacity = parse_capacity_pair(header)
            return self.round_success()
        if self._filter_clicks >= FILTER_CHECKS:
            log.warning('贝果门禁卡库存：点了 %s 次全部筛选，标题仍是「%s」，仓库容量未知', self._filter_clicks, header)
            return self.round_success()
        self._filter_clicks += 1
        self.ctx.controller.click(FILTER_ALL_POS, press_time=0.05)
        return self.round_wait('点击全部筛选', wait=0.8)

    @node_from(from_name='读取仓库容量')
    @operation_node(name='打开卡包', timeout_seconds=15)
    def open_pack(self) -> OperationRoundResult:
        """点仓库左下角的钥匙按钮，认出「邦邦卡包」标题后继续。"""
        if self._pack_open():
            return self.round_success()
        if self._pack_clicks >= PACK_OPEN_CLICKS:
            return self.round_fail('点了钥匙按钮卡包仍没有打开')
        self._pack_clicks += 1
        self.ctx.controller.click(PACK_BUTTON_POS, press_time=0.05)
        return self.round_wait('点击卡包按钮', wait=1)

    @node_from(from_name='打开卡包')
    @operation_node(name='读取房卡张数', timeout_seconds=40)
    def read_count(self) -> OperationRoundResult:
        """确认地图页签后，先按卡面模板读各房间，模板认不出的再逐格核对卡名。"""
        tab = MAP_TAB_POS.get(self.map_name)
        if tab is None:
            return self._conclude(self.round_fail(f'卡包没有「{self.map_name}」页签'))
        if selected_pack_map(self.last_screenshot) != self.map_name:
            if self._tab_clicks >= TAB_CLICK_MAX:
                return self._conclude(self._fail(f'无法确认已选中「{self.map_name}」卡包页签'))
            if not self._pack_open():
                return self._conclude(self._fail('核对房卡库存时卡包画面不可见'))
            self._tab_clicks += 1
            self._visit_cell(0)
            self.ctx.controller.click(tab, press_time=0.05)
            return self.round_wait('等待目标地图页签高亮', wait=0.8)
        if self._template_cells is None:
            self._template_cells = self._match_templates()
        waiting = self._read_template_counts()
        if waiting is not None:
            return waiting
        if self._pending_rooms():
            return self._read_count_by_title()
        return self._conclude(self._stock_outcome())

    def _match_templates(self) -> dict[str, int]:
        """在同一帧里给每个房间找卡格；两个房间落到同一格时都不采用，改按卡名复核。"""
        cells: dict[str, int] = {}
        for room_id, _name in self.rooms:
            cell = match_pack_card(self.last_screenshot, room_id)
            if cell is not None:
                cells[room_id] = cell
        taken = list(cells.values())
        return {room_id: cell for room_id, cell in cells.items() if taken.count(cell) == 1}

    def _read_template_counts(self) -> OperationRoundResult | None:
        """读模板定位到的卡格下方张数；有读不清的就重读，次数用完记为未知。读完返回 None。"""
        assert self._template_cells is not None
        unread = [
            (room_id, name) for room_id, name in self.rooms
            if room_id in self._template_cells and room_id not in self.counts
        ]
        missing: list[str] = []
        for room_id, name in unread:
            cell = self._template_cells[room_id]
            if not self._record_count(room_id, name, cell, '卡面模板'):
                missing.append(name)
        if not missing:
            return None
        self._template_reads += 1
        if self._template_reads < COUNT_READ_MAX:
            return self.round_wait('重读持有张数', wait=0.3)
        for room_id, name in unread:
            if room_id not in self.counts:
                self.counts[room_id] = None
                log.warning('贝果门禁卡库存：认出「%s」但读不清持有张数，记为未知', name)
        return None

    def _pending_rooms(self) -> list[tuple[str, str]]:
        """还没有结论的房间。"""
        return [(room_id, name) for room_id, name in self.rooms if room_id not in self.counts]

    def _visit_cell(self, index: int) -> None:
        """换格后清除前一个卡格的点击、卡名和张数读数进度。"""
        self._cell = index
        self._cell_clicks = 0
        self._title_room = None
        self._title_confirmed = False
        self._count_reads = 0

    def _next_cell(self, reason: str) -> OperationRoundResult:
        """看下一格，跳过模板已经定位的卡格。"""
        taken = set((self._template_cells or {}).values())
        index = self._cell + 1
        while index in taken:
            index += 1
        self._visit_cell(index)
        return self.round_wait(reason, wait=0.05)

    def _read_count_by_title(self) -> OperationRoundResult:
        """模板认不出的房间：逐格确认选中格，再用右侧卡名对上房间，读该格张数。"""
        if self._cell in set((self._template_cells or {}).values()):
            return self._next_cell('该格已按卡面读过，看下一格')
        if self._cell >= CELL_COUNT:
            for room_id, name in self._pending_rooms():
                self.counts[room_id] = None
                log.warning('贝果门禁卡库存：卡包「%s」页里没找到「%s」，记为未知', self.map_name, name)
            return self._conclude(self._stock_outcome())
        if selected_pack_cell(self.last_screenshot) != self._cell:
            if self._cell_clicks >= CELL_CLICK_MAX:
                return self._next_cell('卡格未选中，检查下一格')
            self._title_room = None
            self._title_confirmed = False
            self._cell_clicks += 1
            self.ctx.controller.click(cell_center(self._cell), press_time=0.05)
            return self.round_wait('等待卡格高亮和详情切换', wait=CELL_SETTLE_SECONDS)
        title = self._ocr(DETAIL_TITLE_RECT)
        room = next(((room_id, name) for room_id, name in self._pending_rooms() if title_matches(title, name)), None)
        if room is None:
            return self._next_cell('卡名不是待读房间，看下一格')
        if not self._title_confirmed or room[0] != self._title_room:
            self._title_room = room[0]
            self._title_confirmed = True
            return self.round_wait('再次确认选中格和卡名', wait=0.2)
        if self._record_count(room[0], room[1], self._cell, '选中格与卡名'):
            return self._next_cell('已读到张数，看下一格')
        self._count_reads += 1
        if self._count_reads >= COUNT_READ_MAX:
            self.counts[room[0]] = None
            log.warning('贝果门禁卡库存：认出「%s」但读不清持有张数，记为未知', room[1])
            return self._next_cell('读不清张数，看下一格')
        return self.round_wait('重读持有张数', wait=0.3)

    def _record_count(self, room_id: str, name: str, cell: int, source: str) -> bool:
        """读本帧该卡格下方的数字并记下；读不清返回 False，零张也算读到。"""
        count = parse_pack_count(self._ocr(count_rect(cell)))
        if count is None:
            return False
        self.counts[room_id] = count
        log.info('贝果门禁卡库存：「%s」持有 %s 张，保留 %s 张，仓库 %s（第 %s 格，%s）',
                 name, count, self.reserve, self.capacity, cell + 1, source)
        return True

    def _stock_outcome(self) -> OperationRoundResult:
        """按全部房间的读数给出库存结论；刚买过卡的房间必须先确认到账再放行。"""
        counts = {room_id: self.counts.get(room_id) for room_id, _name in self.rooms}
        if all(count is None for count in counts.values()):
            names = '、'.join(name for _room_id, name in self.rooms)
            return self._fail(f'卡包「{self.map_name}」页里没读到「{names}」的持有张数')
        stock = KeycardStock(counts=counts, capacity=self.capacity)
        if self.buy_pending:
            room_labels = dict(self.rooms)
            unknown_bought = [
                room_labels.get(room_id, room_id)
                for room_id in self.buy_pending
                if room_id in counts and counts[room_id] is None
            ]
            if unknown_bought:
                names = '、'.join(unknown_bought)
                return self._fail(
                    f'自动买卡后未能读出「{names}」的门禁卡张数，停止入场；请到仓库核对门禁卡和齿轮硬币',
                )
            unconfirmed = [
                room_id for room_id, before in self.buy_pending.items()
                if room_id in counts and counts[room_id] is not None and counts[room_id] <= before
            ]
            if unconfirmed:
                names = '、'.join(room_labels.get(room_id, room_id) for room_id in unconfirmed)
                path = save_screenshot(self.ctx, self.last_screenshot, 'BagelKeycardPackFail')
                log.error('贝果门禁卡库存：自动买卡后「%s」的门禁卡张数没有增加；现场截图 %s', names, path)
                return self.round_fail(
                    f'自动买卡后「{names}」的门禁卡张数没有增加，停止任务；请到仓库核对门禁卡和齿轮硬币',
                    data=stock,
                )
        if any(count is None for count in counts.values()):
            path = save_screenshot(self.ctx, self.last_screenshot, 'BagelKeycardPackFail')
            log.warning('贝果门禁卡库存：有房间张数未知，按可用处理，到刷卡处再确认；现场截图 %s', path)
        available = [
            room_id for room_id, count in counts.items()
            if room_id not in self.unavailable and (count is None or count > self.reserve)
        ]
        if not available:
            return self.round_fail(self.STATUS_NONE_AVAILABLE, data=stock)
        if any(group and group.isdisjoint(available) for group in self.need_groups):
            return self.round_fail(self.STATUS_NEED_BUY, data=stock)
        return self.round_success(self.STATUS_OK, data=stock)

    def _fail(self, reason: str) -> OperationRoundResult:
        """读取失败：存下现场截图，记下失败结果，等关卡包后返回。"""
        path = save_screenshot(self.ctx, self.last_screenshot, 'BagelKeycardPackFail')
        log.warning('贝果门禁卡库存读取失败：%s；现场截图 %s', reason, path)
        return self.round_fail(reason)

    def _conclude(self, outcome: OperationRoundResult) -> OperationRoundResult:
        """记下结论，进入关闭卡包。本节点总是成功，免得失败时卡包还开着。"""
        self.outcome = outcome
        return self.round_success('已读取，关闭卡包')

    @node_from(from_name='读取房卡张数')
    @operation_node(name='关闭卡包', timeout_seconds=20)
    def close_pack(self) -> OperationRoundResult:
        """点右上角关闭，直到卡包标题消失；用完次数仍开着就停止并保留现场。"""
        if not self._pack_open():
            return self.round_success()
        if self._close_clicks >= PACK_CLOSE_CLICKS:
            return self.round_fail('点了关闭按钮卡包仍开着，停止并保留现场')
        self._close_clicks += 1
        self.ctx.controller.click(PACK_CLOSE_POS, press_time=0.05)
        return self.round_wait('点击关闭卡包', wait=0.8)

    @node_from(from_name='关闭卡包')
    @operation_node(name='核对后返回备战', timeout_seconds=20)
    def return_prepare(self) -> OperationRoundResult:
        """从备战进来的走左上返回；结算仓库里读则留在原地。返回读到的结论。"""
        outcome = self.outcome
        if outcome is None:
            return self.round_fail('没有读取结论')
        if not self.from_prepare or self._at_prepare():
            return outcome
        if not self._at_warehouse():
            return self.round_wait('等待返回备战', wait=0.5)
        result = self.round_by_click_area('菜单', '返回')
        if result.is_success:
            return self.round_wait('已点击返回备战', wait=1)
        return result
