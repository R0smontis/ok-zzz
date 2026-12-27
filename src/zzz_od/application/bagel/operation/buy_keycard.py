# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/operation/buy_keycard.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import re
import time
from threading import Event
from typing import TYPE_CHECKING

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils import str_utils
from onedragon.utils.log_utils import log

from ..route.spawn import fresh_spawn_frame
from .open_compendium import BagelOpenCompendium
from .operation import BagelOperation

if TYPE_CHECKING:
    from collections.abc import Sequence

    from onedragon.base.operation.context_event_bus import ContextEventItem
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

SHOP_BACK_POS: Point = Point(84, 50)
"""大富豪商店左上角返回按钮坐标。"""
SHOP_PERMANENT_TAB_POS: Point = Point(196, 302)
"""大富豪商店左侧「常驻商店」选项坐标。"""
PLUS_BUTTON_POS: Point = Point(1271, 677)
"""兑换确认弹窗右侧「+」增加数量按钮坐标。"""
CONFIRM_BUTTON_POS: Point = Point(1122, 756)
"""兑换确认弹窗右下角「确认」按钮坐标。"""
CLOSE_DIALOG_POS: Point = Point(1310, 314)
"""兑换确认弹窗右上角关闭「X」按钮坐标。"""
HUB_SHOP_BUTTON_POS: Point = Point(1577, 500)
"""主页面右侧「商店」卡片坐标；区域认不出时兜底点击。"""
CARD_LIST_RECT: Rect = Rect(400, 240, 1850, 950)
"""门卡专柜商品列表区域；只在这里 OCR 找房卡标题。"""
CARD_NAME_MIN_SCORE: float = 0.8
"""商品标题与目标卡名的最低相似度（LCS 长度 / 较长串长度）。

门禁卡名两两最高相似的是「光映中心二层会客室」与「光映中心顶层会议室」（0.78），
其次「中层研究区保藏室」与「中层研究区净化室」（0.75），门槛必须高于它们，否则目标卡不在
当前页时会买成另一张。7 字卡名错 1 字为 0.86，「仓储中心二层板房」折行只读到前 12 字为 0.92，仍能命中。
"""
DIALOG_HEADER_RECT: Rect = Rect(500, 270, 1420, 370)
"""兑换确认弹窗标题行；「兑换确认」区域没认出时在这一行里再找一次。"""
DIALOG_ITEM_RECT: Rect = Rect(782, 420, 1253, 474)
"""兑换弹窗的「房间名 × 张数」，避开右侧时钟图标和下一行说明。"""
DIALOG_COUNT_RECT: Rect = Rect(866, 591, 1055, 632)
"""兑换弹窗灰条中的「兑换数量 × 张数」，独立复核商品行的张数。"""
GAIN_TITLE_RECT: Rect = Rect(860, 390, 1060, 455)
"""购买后「获得」弹窗的标题区域，标题文字约在 (930,405)-(990,440)。

不能全屏找「获得」：兑换确认弹窗的说明文字「……的门禁获得大量物资」也含这两个字，
弹窗没关掉（如齿轮硬币不足）时会被误判成已买到。
"""


def buy_count_for_capacity(wanted: int, capacity: tuple[int, int] | None) -> int:
    """按仓库空位定本次买几张：放不下的卡会进背包，入场核对零携带时停住。

    门禁卡在仓库里一张占一格（买 10 张、仓库 279/280 时 1 张入仓、9 张进背包）。

    Args:
        wanted: 配置的购买张数。
        capacity: 核对库存时读到的仓库 ``(占用, 容量)``；读不到为 None。

    Returns:
        实际购买张数。0 表示仓库已满，不能买。读不到空位时只买 1 张。
    """
    if type(wanted) is not int or wanted <= 0:
        return 0
    if capacity is None:
        return 1
    if (not isinstance(capacity, tuple) or len(capacity) != 2
            or any(type(value) is not int or value < 0 for value in capacity)):
        return 0
    used, total = capacity
    return max(0, min(wanted, total - used))


ORDER_MAX_COUNT: int = 30
"""一个房间一次最多买的张数：兑换确认弹窗里逐次点「+」加量，张数越多越耗时。"""


def valid_keycard_orders(orders: Sequence[tuple[str, int]]) -> bool:
    """单个房间只允许一笔，拒绝空名、零张和布尔值。"""
    names = set()
    for name, count in orders:
        if not isinstance(name, str) or type(count) is not int or count <= 0:
            return False
        key = ''.join(name.split())
        if not key or key in names:
            return False
        names.add(key)
    return bool(names)


def plan_keycard_orders(
    needs: Sequence[tuple[str, int]], quota: int, capacity: tuple[int, int] | None,
) -> list[tuple[str, int]]:
    """把仓库空位和本次剩余购买额度轮流分给要买卡的房间。

    门禁卡在仓库里一张占一格，放不下的卡会进背包。每个房间最多买它需要的张数（不超过
    ``ORDER_MAX_COUNT``）；空位或额度不够时按 ``needs`` 的顺序一张一张轮流分。读不到空位时只给第一个房间买 1 张。

    Args:
        needs: 要买卡的 ``(房间, 需要的张数)``，按房间清单顺序。
        quota: 本次任务还能买的张数。
        capacity: 核对库存时读到的仓库 ``(占用, 容量)``；读不到为 None。

    Returns:
        ``(房间, 张数)`` 列表，只含张数大于 0 的房间；空列表表示仓库已满、额度用完或没有要买的房间。
    """
    if not valid_keycard_orders(needs):
        return []
    budget = buy_count_for_capacity(quota, capacity)
    wanted = [min(count, ORDER_MAX_COUNT) for _room, count in needs]
    got = [0] * len(needs)
    while budget > 0:
        progressed = False
        for index, limit in enumerate(wanted):
            if budget > 0 and got[index] < limit:
                got[index] += 1
                budget -= 1
                progressed = True
        if not progressed:
            break
    return [(room, count) for (room, _wanted), count in zip(needs, got, strict=True) if count > 0]


def card_title_score(text: str, target: str) -> float:
    """商品标题与目标卡名的相似度：去掉空格和间隔号后，LCS 长度除以较长串长度。"""
    clean_text = text.replace(' ', '').replace('·', '')
    clean_target = target.replace(' ', '').replace('·', '')
    if not clean_text or not clean_target:
        return 0.0
    common_len = str_utils.longest_common_subsequence_length(clean_text, clean_target)
    return common_len / max(len(clean_text), len(clean_target))


class BagelBuyKeycard(BagelOperation):
    """自动前往主页面的商店，一次购买一个或多个房间的门禁卡。

    具体流程：
    1. 确保停在贝果计划-主页面（若在仓库/备战/选图则退回，若在大世界则通过快捷手册进入）；
    2. 点击右侧「商店」卡片进入大富豪商店；
    3. 左侧选择「常驻商店」，上方选择「门卡专柜」；
    4. 下滑商品列表，OCR 识别匹配当前房间名称的房卡；
    5. 点击房卡呼出「兑换确认」弹窗；
    6. 点击「+」调整购买数量至指定数量（上限 30 张）；
    7. 点击「确认」完成购买，处理可能的「获得」提示；
    8. 还有下一个房间时，把商品列表滑回顶部，回到第 4 步；
    9. 全部买完后点击左上角返回，回到主页面。

    某个房间失败时停止，已买到的保留在 ``bought`` 里。
    """

    def __init__(self, ctx: ZContext, orders: Sequence[tuple[str, int]]) -> None:
        """
        Args:
            ctx: 绝区零上下文。
            orders: 依次购买的 ``(房间显示名称, 张数)``；名称与商店内房卡名称对应，张数上限 30 张。
        """
        if not orders:
            raise ValueError('没有要买的门禁卡')
        if not valid_keycard_orders(orders):
            raise ValueError('门禁卡名称重复、名称或购买张数无效')
        super().__init__(ctx, op_name='贝果-购买门禁卡', timeout_seconds=120 + 60 * (len(orders) - 1))
        self.orders: tuple[tuple[str, int], ...] = tuple(
            (name, min(count, ORDER_MAX_COUNT)) for name, count in orders
        )
        self.bought: list[tuple[str, int]] = []
        """已确认买到的 ``(房间显示名称, 张数)``。"""
        self._order_index: int = 0
        self._scroll_count: int = 0
        self._scroll_back: int = 0
        """换下一个房间前，还要把商品列表往回滑几次。"""
        self._gain_seen: bool = False
        """这一笔是否见过「获得」弹窗。"""
        self._clear_frames: int = 0
        """这一笔确认后，既没有「获得」弹窗也没有兑换弹窗的帧数。"""
        self._dialog_checks: int = 0
        self._finish_checks: int = 0
        self._exchange_paused: Event = Event()
        self._selected_at: float | None = None
        self._confirmed_at: float | None = None

    @property
    def room_name(self) -> str:
        """当前要买的房间显示名称。"""
        return self.orders[self._order_index][0]

    @property
    def count(self) -> int:
        """当前房间要买的张数。"""
        return self.orders[self._order_index][1]

    def handle_init(self) -> None:
        """每次运行重置计数与状态。"""
        super().handle_init()
        self.bought = []
        self._order_index = 0
        self._scroll_count = 0
        self._scroll_back = 0
        self._gain_seen = False
        self._clear_frames = 0
        self._dialog_checks = 0
        self._finish_checks = 0
        self._exchange_paused.clear()
        self._selected_at = self._confirmed_at = None

    def _on_pause(self, e: ContextEventItem | None = None) -> None:
        """记录暂停并要求重新核对兑换，即使回调到达时已经恢复。"""
        self._exchange_paused.set()
        super()._on_pause(e)

    def _in_shop(self) -> bool:
        """核对是否已在大富豪商店：标题或左栏「常驻商店」任一区域认出即可。"""
        return any(
            self.round_by_find_area(self.last_screenshot, '贝果-商店', name).is_success
            for name in ('标题', '常驻商店')
        )

    def _ocr_texts(self, rect: Rect) -> list[str]:
        """当前截图在指定区域内的 OCR 文本，先裁剪再识别。"""
        return [
            str(item.data) for item in self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot, rect=rect, crop_first=True,
            )
        ]

    def _dialog_open(self) -> bool:
        """兑换确认弹窗是否开着：先认区域，没认出再在弹窗标题行里找「兑换确认」。"""
        if self.round_by_find_area(self.last_screenshot, '贝果-商店', '兑换确认').is_success:
            return True
        return any('兑换确认' in text for text in self._ocr_texts(DIALOG_HEADER_RECT))

    @operation_node(name='准备前往商店', is_start_node=True, timeout_seconds=30)
    def prepare_navigation(self) -> OperationRoundResult:
        """从当前画面返回或进入主页面。"""
        if self._in_shop():
            return self.round_success('已在商店')
        if self._at_main_page():
            return self.round_success('已在主页面')

        # 若在选图、备战、仓库等子页面，点击左上返回
        if (
            self.round_by_find_area(self.last_screenshot, '贝果-选图', '前往备战').is_success
            or self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success
            or self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success
        ):
            self.round_by_click_area('菜单', '返回')
            return self.round_wait('从子页面返回主页面', wait=0.8)

        # 若在大世界，通过快捷手册进入
        if self.round_by_find_area(self.last_screenshot, '大世界-普通', '快捷手册').is_success:
            log.info('贝果买卡：在大世界画面，打开快捷手册进入主页面')
            res = BagelOpenCompendium(self.ctx).execute()
            self.screenshot()
            if not res.success:
                return self.round_fail('大世界进入主页面失败')
            return self.round_wait('等待主页面加载', wait=1.0)

        # 未知弹窗兜底：点击返回或 ESC
        self.round_by_click_area('菜单', '返回')
        return self.round_wait('尝试返回主页面', wait=0.6)

    @node_from(from_name='准备前往商店', status='已在主页面')
    @operation_node(name='打开商店', timeout_seconds=15)
    def open_shop(self) -> OperationRoundResult:
        """在主页面点击中间右侧的商店。"""
        if self._in_shop():
            return self.round_success('已打开商店')

        # 尝试通过区域查找并点击
        clicked = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果计划-主页面', '商店', success_wait=1.0, retry_wait=0.5,
        ).is_success
        if not clicked:
            # 坐标兜底点击
            self.ctx.controller.click(HUB_SHOP_BUTTON_POS)
            log.info('点击主页面商店按钮坐标 %s', HUB_SHOP_BUTTON_POS)

        return self.round_wait('等待打开商店', wait=1.0)

    @node_from(from_name='打开商店', status='已打开商店')
    @node_from(from_name='准备前往商店', status='已在商店')
    @operation_node(name='切换门卡专柜', timeout_seconds=15)
    def switch_shop_tabs(self) -> OperationRoundResult:
        """左侧点「常驻商店」，等页签出现后点上方「门卡专柜」。

        3.4 起门禁卡从「战备直售」移到新增的「门卡专柜」页签（#139）。上方页签随左栏切换，
        所以「门卡专柜」认到文字才点，不按坐标盲点；认不到时等待，由节点超时结束。
        """
        if not self.node_clicked:
            self.ctx.controller.click(SHOP_PERMANENT_TAB_POS)
            self.node_clicked = True
            return self.round_wait('已点击常驻商店', wait=0.5)
        result = self.round_by_find_and_click_area(self.last_screenshot, '贝果-商店', '门卡专柜')
        if result.is_success:
            return self.round_success('已切换门卡专柜', wait=0.5)
        return self.round_wait('等待门卡专柜页签', wait=0.5)

    def _match_card_rect(self) -> Rect | None:
        """在商品列表区域里匹配对应房间的房卡标题，返回标题文字区域。"""
        results = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot, rect=CARD_LIST_RECT, crop_first=True,
        )
        best_rect: Rect | None = None
        best_score: float = 0.0
        for item in results:
            score = card_title_score(str(item.data), self.room_name)
            if score >= CARD_NAME_MIN_SCORE and score > best_score:
                best_score = score
                best_rect = item.rect
        return best_rect

    @node_from(from_name='切换门卡专柜')
    @node_from(from_name='处理购买结果并返回', status='购买下一个房间的房卡')
    @operation_node(name='查找并选择房卡', timeout_seconds=30)
    def find_and_select_card(self) -> OperationRoundResult:
        """在商品列表中查找对应房卡；未显示则下滑列表。换房间后先滑回顶部再找。"""
        # 准备打开一笔新的兑换，先前在商品列表里的暂停不影响新弹窗的数量。
        self._exchange_paused.clear()
        if self._dialog_open():
            return self.round_fail('选择门禁卡前已有兑换弹窗，未操作')
        if self._scroll_back > 0:
            self._scroll_back -= 1
            # 以 300 像素/s 的速度向下拖拽 500 像素使列表上滑；滑过顶部不影响。
            self.ctx.controller.drag_to(
                start=Point(1100, 250),
                end=Point(1100, 750),
                duration=500.0 / 300.0,
            )
            return self.round_wait('商品列表滑回顶部', wait=0.5)
        rect = self._match_card_rect()
        if rect is not None:
            click_point = Point(rect.center.x, rect.center.y + 40)
            log.info('在商店中找到门禁卡「%s」，文字区域 %s，点击位置 %s', self.room_name, rect, click_point)
            if not fresh_spawn_frame(self.last_screenshot_time, None):
                return self.round_fail('门禁卡商品画面无效，未操作')
            failure = self._click_exchange(click_point)
            if failure is not None:
                return failure
            self._selected_at = self.last_screenshot_time
            self._confirmed_at = None
            return self.round_success('已点击房卡', wait=0.8)

        if self._scroll_count < 4:
            self._scroll_count += 1
            log.info('当前未见门禁卡「%s」，向下滑动商品列表 500 像素 (第 %s 次)', self.room_name, self._scroll_count)
            # 以 300 像素/s 的速度向上拖拽 500 像素使列表下滑
            self.ctx.controller.drag_to(
                start=Point(1100, 750),
                end=Point(1100, 250),
                duration=500.0 / 300.0,
            )
            return self.round_wait('向下滑动商品列表', wait=0.5)

        return self.round_fail(f'在商店门卡专柜中未找到门禁卡「{self.room_name}」')

    @node_from(from_name='查找并选择房卡', status='已点击房卡')
    @operation_node(name='兑换确认弹窗', timeout_seconds=20)
    def confirm_exchange(self) -> OperationRoundResult:
        """在兑换确认弹窗中设置数量并点击确认。"""
        if self._confirmed_at is not None or self._selected_at is None:
            return self.round_fail('缺少本次门禁卡选择记录或已提交兑换，未操作')
        if self._exchange_paused.is_set():
            # 先清标记再截图。读图期间再次暂停，输入前仍会发现，需要再核对。
            self._exchange_paused.clear()
            time.sleep(0.3)  # 让暂停前最后一次加号刷新到画面。
        elif not self._dialog_open():
            self._dialog_checks += 1
            if self._dialog_checks > 5:
                return self.round_fail('未能呼出门禁卡兑换确认弹窗')
            return self.round_wait('等待兑换确认弹窗', wait=0.5)

        current = self._read_exchange_count()
        interrupted = self._exchange_interruption()
        if interrupted is not None:
            return interrupted
        if current is None or current > self.count:
            return self.round_fail('未能核实门禁卡名称与兑换数量，未提交兑换')
        log.info('已核对「%s」当前 %s 张，目标 %s 张', self.room_name, current, self.count)
        clicks_needed = self.count - current
        if clicks_needed > 0:
            log.info('连续点击「+」按钮 %s 次以调整购买数量', clicks_needed)
            for _ in range(clicks_needed):
                failure = self._click_exchange(PLUS_BUTTON_POS)
                if failure is not None:
                    return failure
                time.sleep(0.08)
            interrupted = self._exchange_interruption()
            if interrupted is not None:
                return interrupted
            time.sleep(0.3)
            if self._read_exchange_count() != self.count:
                return self._exchange_interruption() or self.round_fail('门禁卡最终兑换数量不符，未提交兑换')

        # 点击确认购买
        if dry_run.checkpoint(self, '贝果-兑换门卡'):
            return self.round_fail('调试演练停止')
        failure = self._click_exchange(CONFIRM_BUTTON_POS)
        if failure is not None:
            return failure
        self._confirmed_at = self.last_screenshot_time
        log.info('已点击兑换确认按钮')
        return self.round_success('已确认兑换', wait=1.0)

    def _click_exchange(self, point: Point) -> OperationRoundResult | None:
        """每次加号和成交确认前核对运行状态。"""
        interrupted = self._exchange_interruption()
        if interrupted is not None:
            return interrupted
        if not self.ctx.controller.click(point):
            return self.round_fail('兑换按钮点击失败，请核对现场后重新运行')
        return None

    def _exchange_interruption(self) -> OperationRoundResult | None:
        """停止即结束，暂停后交回框架等待恢复，再用新画面重读。"""
        if self.ctx.run_context.is_context_stop:
            return self.round_fail('人工结束')
        if self._exchange_paused.is_set() or not self.ctx.run_context.is_context_running:
            self._exchange_paused.set()
            return self.round_wait('等待恢复后重新核对门禁卡和兑换数量')
        return None

    def _read_exchange_count(self) -> int | None:
        """刷新画面，要求目标房间名完全匹配，商品行与兑换数量栏的张数一致。"""
        if self._exchange_paused.is_set() or not self.ctx.run_context.is_context_running:
            return None
        previous = self.last_screenshot_time
        self.screenshot()
        if (not fresh_spawn_frame(self.last_screenshot_time, previous)
                or not fresh_spawn_frame(self.last_screenshot_time, self._selected_at)
                or not self._dialog_open()):
            return None
        item = ''.join(''.join(self._ocr_texts(DIALOG_ITEM_RECT)).split())
        match = re.fullmatch(re.escape(self.room_name) + r'[×xX]([1-9][0-9]*)', item)
        if match is None:
            return None
        label = ''.join(''.join(self._ocr_texts(DIALOG_COUNT_RECT)).split())
        if not re.fullmatch(r'兑换数量[×xX]' + match[1], label):
            return None
        return int(match[1])

    @node_from(from_name='兑换确认弹窗', status='已确认兑换')
    @operation_node(name='处理购买结果并返回', timeout_seconds=25)
    def finish_and_return(self) -> OperationRoundResult:
        """处理购买后的提示弹窗并返回主页面。

        「获得」弹窗横在屏幕中间，点弹窗下方空白处 (960,950) 即可关闭。
        """
        if self._confirmed_at is None:
            return self.round_fail('缺少本次兑换确认记录，停止购买')
        if not fresh_spawn_frame(self.last_screenshot_time, self._confirmed_at):
            return self.round_wait('等待兑换后的新画面', wait=0.3)
        self._confirmed_at = self.last_screenshot_time
        if any(text.strip() == '获得' for text in self._ocr_texts(GAIN_TITLE_RECT)):
            if self._gain_seen:
                return self.round_wait('等待获得弹窗关闭', wait=0.6)
            log.info('关闭门禁卡获得提示弹窗')
            if not self.ctx.controller.click(Point(960, 950)):
                return self.round_fail('关闭门禁卡获得弹窗失败，停止购买')
            self._gain_seen = True
            return self.round_wait('等待获得弹窗关闭', wait=0.6)

        # 检查兑换确认弹窗是否仍然残留（未成功兑换，如硬币不足）
        if self._dialog_open():
            self._finish_checks += 1
            if self._finish_checks > 3:
                log.error('兑换确认弹窗未能关闭，可能齿轮硬币不足或达到上限')
                self.ctx.controller.click(CLOSE_DIALOG_POS)
                return self.round_fail('门禁卡兑换未完成，可能齿轮硬币不足')
            return self.round_wait('等待兑换确认弹窗关闭', wait=0.6)

        if len(self.bought) <= self._order_index:
            if not self._gain_seen:
                self._clear_frames += 1
                if self._clear_frames < 5:
                    return self.round_wait('等待核对门禁卡获得提示', wait=0.6)
                return self.round_fail('未核实门禁卡获得提示，停止后续购买')
            if not self._in_shop():
                return self.round_wait('等待返回门卡专柜', wait=0.5)
            self._clear_frames = 0
            self.bought.append((self.room_name, self.count))
            log.info('已购买「%s」门禁卡 %s 张', self.room_name, self.count)
            if self._order_index + 1 < len(self.orders):
                self._order_index += 1
                self._gain_seen = False
                self._selected_at = self._confirmed_at = None
                self._dialog_checks = 0
                self._finish_checks = 0
                self._scroll_back = self._scroll_count + 1
                self._scroll_count = 0
                return self.round_success('购买下一个房间的房卡')

        # 已在商店，点击返回回到主页面
        if self._in_shop():
            self.ctx.controller.click(SHOP_BACK_POS)
            return self.round_wait('点击返回主页面', wait=1.0)

        # 检查是否已回到主页面
        if self._at_main_page():
            summary = '、'.join(f'{name} {count} 张' for name, count in self.bought)
            log.info('已购买门禁卡并返回主页面：%s', summary)
            return self.round_success(f'已成功购买门禁卡：{summary}')

        # 兜底返回
        self.round_by_click_area('菜单', '返回')
        return self.round_wait('等待返回主页面', wait=0.8)
