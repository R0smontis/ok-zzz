# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/item_vision.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from onedragon.base.geometry.point import Point
from onedragon.utils import cv2_utils

from ..defs import RESOURCE_ROOT
from .slots import slot_occupied

if TYPE_CHECKING:
    from cv2.typing import MatLike

# 品质从高到低；未对上的底色为未知，最低，有空格时仍可装入。
QUALITY_RANK: dict[str, int] = {'Z': 5, 'S': 4, 'A': 3, 'B': 2, 'C': 1, '?': 0}
ITEM_TYPE_EVENT: str = '活动物品'
ITEM_TYPE_OTHER: str = '其他'
ITEM_TYPE_CURRENCY: str = '金币'
ITEM_TYPE_BLUEPRINT: str = '蓝图'
ITEM_TYPE_MATERIAL: str = '材料'
ITEM_TYPE_TACTIC: str = '战术道具'
# 特殊奖励专指使用切面钻石角标的菲林、零号业绩，不代表全部撤离奖励。
ITEM_TYPE_SPECIAL_REWARD: str = '特殊奖励'
# 迷宫存盘仅有 S（常规，局内拾取）和 Z（高速，局外由 3 个 S 合成，三合一）两种；
# 局内拾取仅认 S 级，非 S 品质回退为「其他」不提权；游戏内明确不允许叠放，不纳入 STACKABLE_TYPES。
ITEM_TYPE_MAZE_DISK: str = '迷宫存盘'
MAZE_DISK_PICKUP_QUALITIES: frozenset[str] = frozenset({'S'})
"""局内拾取认定的迷宫存盘品质：仅 S 级常规迷宫存盘（Z 级由局外 3 个 S 合成）。"""
QUALITY_UNKNOWN: str = '?'
STACKABLE_TYPES: frozenset[str] = frozenset({ITEM_TYPE_MATERIAL, ITEM_TYPE_TACTIC})
"""允许叠放的类型；迷宫存盘明确不允许叠放，其余类型游戏是否允许叠放尚未确认，一律不叠。"""

# 同组、同品质时的类型顺序；两种蓝图开关状态共用。
# 开启蓝图优先时蓝图独立最高组；同品质普通物品中 特殊奖励 > 迷宫存盘 > 贵重物品。
TYPE_RANK: dict[str, int] = {
    ITEM_TYPE_SPECIAL_REWARD: 8,
    ITEM_TYPE_MAZE_DISK: 7,
    '贵重物品': 6,
    ITEM_TYPE_BLUEPRINT: 5,
    '门禁卡': 4,
    '战术棱镜': 3,
    '装备': 2,
    ITEM_TYPE_TACTIC: 1,
    ITEM_TYPE_EVENT: 0,
    ITEM_TYPE_OTHER: 0,
    ITEM_TYPE_MATERIAL: -1,
    ITEM_TYPE_CURRENCY: -2,
}

ACTION_FILL: str = 'fill'
ACTION_SWAP: str = 'swap'
ACTION_STACK: str = 'stack'
"""同一种物品已经有一格，直接叠到那一格上，不占新的安全箱格子。"""

# 相对已校准格心，40x36 搜索窗完整覆盖 24x24 / 24x26 模板并保留边缘余量。
# 宽度比高度多 4：第 1 列格心 x=1353，金币圆形角标右缘在 x≈1335，窗口右缘原为 1333，
# 角标被截掉 2 像素，得分从 0.90 掉到 0.53，金币堆被读成「其他」而一直待确认。
_BADGE_LEFT: int = 56
_BADGE_TOP: int = 64
_BADGE_SEARCH_W: int = 40
_BADGE_SEARCH_H: int = 36
_BADGE_MATCH_MIN: float = 0.75
# OpenCV HSV：H 0–180。红=Z、金=S、紫=A、蓝=B、绿=C。
_QUALITY_S_MIN: float = 40.0
_QUALITY_V_MIN: float = 40.0
# 品质只读左右底色，避开中央图案、左上角标和下方数量/等级文字。
# 每条 6x48；外侧内缩两像素，减少格心误差导致取到黑边的机会。
_QUALITY_REGIONS: tuple[tuple[int, int, int, int], ...] = (
    (-36, -28, -30, 20),
    (30, -28, 36, 20),
)

_BADGE_FILES: tuple[tuple[str, str], ...] = (
    (ITEM_TYPE_BLUEPRINT, 'blueprint'),
    (ITEM_TYPE_CURRENCY, 'currency'),
    (ITEM_TYPE_TACTIC, 'tactic'),
    ('战术棱镜', 'prism_bell'),
    ('战术棱镜', 'prism_char'),
    ('装备', 'equip'),
    ('装备', 'backpack'),
    ('贵重物品', 'valuable'),
    (ITEM_TYPE_SPECIAL_REWARD, 'valuable_reward'),
    (ITEM_TYPE_MAZE_DISK, 'maze_disk'),
    (ITEM_TYPE_EVENT, 'event'),
    ('门禁卡', 'keycard'),
    # 历史文件 other 也是白色箱子材料角标，不能因匹配到不同实拍而改变优先级。
    ('材料', 'other'),
    ('材料', 'material'),
)


@dataclass(frozen=True)
class BagelSlotMark:
    """已占用格子上读到的品质与类型。"""

    index: int
    center: Point
    quality: str
    item_type: str

    @property
    def quality_rank(self) -> int:
        """品质排序值，未知为 0。"""
        return QUALITY_RANK.get(self.quality, 0)

    @property
    def type_rank(self) -> int:
        """类型排序值；未识别按其他。迷宫存盘仅 S/Z 两种且仅 S 局内拾取（Z 为局外三合一），非 S 回退其他不提权。"""
        if self.item_type == ITEM_TYPE_MAZE_DISK and self.quality not in MAZE_DISK_PICKUP_QUALITIES:
            return TYPE_RANK[ITEM_TYPE_OTHER]
        return TYPE_RANK.get(self.item_type, 0)

    def priority(self, blueprint_priority: bool = True, auction_card_capped: bool = False) -> tuple[int, int, int]:
        """先分组，再比品质和类型；开启时蓝图独立分组且只比品质。"""
        if self.item_type == ITEM_TYPE_CURRENCY:
            return -1, -1, self.type_rank
        if auction_card_capped and is_auction_gold_card(self):
            return -1, 0, 0
        if blueprint_priority and self.item_type == ITEM_TYPE_BLUEPRINT:
            return 2, self.quality_rank, 0
        if self.item_type == ITEM_TYPE_MATERIAL:
            return 0, self.quality_rank, self.type_rank
        return 1, self.quality_rank, self.type_rank


@dataclass(frozen=True)
class StoreChoice:
    """下一件拖拽：填入空安全箱，或与箱内更差的一格对换。"""

    kind: str
    source_index: int
    dest_index: int
    mark: BagelSlotMark
    source_quantity: int | None = None
    """按件数对换时源格的件数；其余情况为 None。"""
    dest_quantity: int | None = None
    """按件数对换时安全箱目标格的件数；其余情况为 None。"""
    dest_type: str | None = None
    """计划的原目标物品类型；普通即时选择不填。"""
    dest_quality: str | None = None
    """计划的原目标物品品质；普通即时选择不填。"""

    def quantity_note(self) -> str:
        """按件数对换时给日志补一句件数比较；其余情况为空串。"""
        if self.source_quantity is None:
            return ''
        return f'；同优先级比件数 {self.source_quantity} > {self.dest_quantity}'


def is_auction_gold_card(mark: BagelSlotMark) -> bool:
    """拍卖大亨的竞拍金卡只有 S 品质。"""
    return mark.item_type == ITEM_TYPE_EVENT and mark.quality == 'S'


def is_strictly_better(
    left: BagelSlotMark,
    right: BagelSlotMark,
    blueprint_priority: bool = True,
    auction_card_capped: bool = False,
) -> bool:
    """按同一开关比较两件物品，优先级相等则不替换。"""
    return left.priority(blueprint_priority, auction_card_capped) > right.priority(blueprint_priority, auction_card_capped)


def is_low_priority(
    mark: BagelSlotMark, low_priority: Mapping[str, Collection[str]] | None,
    auction_card_capped: bool = False,
) -> bool:
    """是否属于低优先级物品：该类型选中了这一格的品质。

    品质未知时不拦：认不出品质的可能是高品质物品，交给原有规则处理。

    Args:
        mark: 一格物品。
        low_priority: 类型 -> 选中的品质。None 表示收尾，不拦截；空字典仍执行周上限规则。
    """
    if low_priority is None or mark.quality == QUALITY_UNKNOWN:
        return False
    if auction_card_capped and is_auction_gold_card(mark):
        return True
    return mark.quality in low_priority.get(mark.item_type, ())


def identify_quality(screen: MatLike, center: Point) -> str:
    """用左右底色色带的 HSV 中位数判断 Z/S/A/B/C；对不上则为未知。

    Args:
        screen: 整屏 RGB。
        center: 格子中心。
    """
    regions: list[MatLike] = []
    for left, top, right, bottom in _QUALITY_REGIONS:
        x1, y1 = int(center.x) + left, int(center.y) + top
        x2, y2 = int(center.x) + right, int(center.y) + bottom
        if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
            return QUALITY_UNKNOWN
        regions.append(screen[y1:y2, x1:x2])
    hsv = cv2.cvtColor(np.concatenate(regions, axis=1), cv2.COLOR_RGB2HSV)
    hue, sat, value = (float(value) for value in np.median(hsv.reshape(-1, 3), axis=0))
    if sat < _QUALITY_S_MIN or value < _QUALITY_V_MIN:
        return QUALITY_UNKNOWN
    if hue <= 12 or hue >= 165:
        return 'Z'
    if 16 <= hue <= 42:
        return 'S'
    if 120 <= hue <= 160:
        return 'A'
    if 90 <= hue <= 119:
        return 'B'
    if 50 <= hue <= 85:
        return 'C'
    return QUALITY_UNKNOWN


def identify_type(screen: MatLike, center: Point, quality: str | None = None) -> str:
    """在格心左上搜索角标模板；低于阈值视为其他。

    命中迷宫存盘角标时仅对 S 级常规迷宫存盘返回「迷宫存盘」；迷宫存盘仅有 S/Z 两种，
    Z 级高速迷宫存盘为局外由 3 个 S 合成（三合一）、局内不掉落，非 S 品质按「其他」回退。

    Args:
        screen: 整屏 RGB。
        center: 格子中心。
        quality: 已识别的品质；为 None 且命中迷宫存盘角标时自动读取底色品质。
    """
    item_type = identify_badge(screen, center)
    if item_type == ITEM_TYPE_MAZE_DISK:
        actual_quality = identify_quality(screen, center) if quality is None else quality
        if actual_quality not in MAZE_DISK_PICKUP_QUALITIES:
            return ITEM_TYPE_OTHER
    return item_type


def identify_badge(screen: MatLike, center: Point) -> str:
    """根据 RGB 截图的格子角标返回类型，未命中返回其他。结算不套用局内拾取的品质限制。"""
    crop = _badge_search_crop(screen, center)
    if crop is None:
        return ITEM_TYPE_OTHER
    best_type = ITEM_TYPE_OTHER
    best_score = -1.0
    for item_type, template in _badge_templates():
        if crop.shape[0] < template.shape[0] or crop.shape[1] < template.shape[1]:
            continue
        score = float(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED).max())
        if score > best_score:
            best_score = score
            best_type = item_type
    if best_score < _BADGE_MATCH_MIN:
        return ITEM_TYPE_OTHER
    return best_type


def inspect_occupied(
    screen: MatLike,
    centers: tuple[Point, ...],
    indices: Sequence[int] | None = None,
) -> list[BagelSlotMark]:
    """只识别已占用格子的品质和类型。

    Args:
        screen: 整屏 RGB。
        centers: 结果格、安全箱或背包格心。
        indices: 只识别这些下标；None 表示按灰度方差自行判断哪些格子有物品。
    """
    marks: list[BagelSlotMark] = []
    for index, center in enumerate(centers):
        if indices is not None:
            if index not in indices:
                continue
        elif not slot_occupied(screen, center):
            continue
        quality = identify_quality(screen, center)
        marks.append(
            BagelSlotMark(
                index=index,
                center=center,
                quality=quality,
                item_type=identify_type(screen, center, quality=quality),
            ),
        )
    return marks


def choose_store_action(
    results: Sequence[BagelSlotMark],
    safes: Sequence[BagelSlotMark],
    safe_empty: Sequence[int],
    blueprint_priority: bool = True,
    stack_target: Callable[[BagelSlotMark], int | None] | None = None,
    quantity: Callable[[BagelSlotMark], int | None] | None = None,
    value_of: Callable[[BagelSlotMark], int | None] | None = None,
    safe_value_of: Callable[[BagelSlotMark], int | None] | None = None,
    preferred_of: Callable[[BagelSlotMark], int] | None = None,
    auction_card_capped: bool = False,
) -> StoreChoice | None:
    """选择非金币候选和箱内目标；满箱时仅严格更优才对换。

    传了 ``stack_target`` 时，先按同一优先级逐个找能叠放的格子；叠放不占新
    格子，优先于填空和对换。找不到才走原来的填空或对换。

    传了 ``quantity`` 时，满箱且最好的候选与箱内最差的一格优先级相同，再比件数：
    见 `_swap_by_quantity`。只有走到这一步才读数量，平时不多做 OCR。

    传了 ``value_of`` 时，填优先选已核实总价值更高的物品；值未知的候选退到
    已知价值之后，再按原优先级排。提供了 ``safe_value_of`` 且两边都有核实值时，
    满箱只在候选价值严格高于箱内最差格时才对换。

    传了 ``preferred_of`` 时，其返回值优先于价值与类型/品质排序；红品收集
    模式用它将未拥有的红色物品排在已拥有物品和更高价值物品之前。
    """
    def preferred(mark: BagelSlotMark) -> int:
        return int(preferred_of(mark)) if preferred_of is not None else 0

    candidates = [mark for mark in results if mark.item_type != ITEM_TYPE_CURRENCY]
    if not candidates:
        return None

    def priority_key(mark: BagelSlotMark) -> tuple[int, int, int, int, int]:
        return (preferred(mark), *mark.priority(blueprint_priority, auction_card_capped), -mark.index)

    legacy_ordered = sorted(candidates, key=priority_key, reverse=True)
    ordered = legacy_ordered
    if value_of is not None:
        def value_key(mark: BagelSlotMark) -> tuple[int, int, int, int, int, int, int]:
            value = value_of(mark)
            if value is None:
                return (preferred(mark), 0, 0, *mark.priority(blueprint_priority, auction_card_capped), -mark.index)
            return (preferred(mark), 1, value, *mark.priority(blueprint_priority, auction_card_capped), -mark.index)

        ordered = sorted(candidates, key=value_key, reverse=True)
    if stack_target is not None:
        stack = choose_stack_action(ordered, blueprint_priority, stack_target, auction_card_capped)
        if stack is not None:
            return stack
    candidate = ordered[0]
    if safe_empty:
        return StoreChoice(ACTION_FILL, candidate.index, safe_empty[0], candidate)
    if auction_card_capped and is_auction_gold_card(candidate):
        return None
    if safes:
        if value_of is not None and safe_value_of is not None:
            candidate_value = value_of(candidate)
            known_safes = [
                (value, mark) for mark in safes
                if (value := safe_value_of(mark)) is not None
            ]
            if candidate_value is not None and known_safes:
                worst_value, worst = min(
                    known_safes,
                    key=lambda pair: (pair[0], *pair[1].priority(blueprint_priority, auction_card_capped), pair[1].index),
                )
                if candidate_value > worst_value:
                    return StoreChoice(ACTION_SWAP, candidate.index, worst.index, candidate)
                return None
        candidate = legacy_ordered[0]
        worst = min(
            safes,
            key=lambda mark: (*mark.priority(blueprint_priority, auction_card_capped), mark.index),
        )
        if is_strictly_better(candidate, worst, blueprint_priority, auction_card_capped):
            return StoreChoice(ACTION_SWAP, candidate.index, worst.index, candidate)
        if quantity is not None:
            return _swap_by_quantity(
                legacy_ordered, safes, worst.priority(blueprint_priority, auction_card_capped), blueprint_priority, quantity, auction_card_capped,
            )
    return None


def choose_stack_action(
    results: Sequence[BagelSlotMark],
    blueprint_priority: bool = True,
    stack_target: Callable[[BagelSlotMark], int | None] | None = None,
    auction_card_capped: bool = False,
) -> StoreChoice | None:
    """只选可叠放的物品，不计算填空或对换；用于先清完叠放再规划背包整理。"""
    if stack_target is None:
        return None
    candidates = sorted(
        (mark for mark in results if mark.item_type != ITEM_TYPE_CURRENCY),
        key=lambda mark: (*mark.priority(blueprint_priority, auction_card_capped), -mark.index),
        reverse=True,
    )
    for mark in candidates:
        destination = stack_target(mark)
        if destination is not None:
            return StoreChoice(ACTION_STACK, mark.index, destination, mark)
    return None


def plan_store_moves(
    results: Sequence[BagelSlotMark],
    safes: Sequence[BagelSlotMark],
    safe_empty: Sequence[int],
    blueprint_priority: bool = True,
    quantity: Callable[[BagelSlotMark], int | None] | None = None,
    value_of: Callable[[BagelSlotMark], int | None] | None = None,
    safe_value_of: Callable[[BagelSlotMark], int | None] | None = None,
) -> list[StoreChoice]:
    """只消费原始安全箱格，每个源格和目标格最多使用一次。

    传了 ``value_of`` 或 ``safe_value_of`` 且至少读到一边的核实价值时，按价值
    从高到低填空、按候选价值严格高于箱内最低价值才对换；未知价值不会被已知
    价值物品换出。完全没有核实价值时保留原有的品质/类型优先级与件数规则。
    """
    candidates = {m.index: m for m in results
                  if m.item_type != ITEM_TYPE_CURRENCY and m.quality != QUALITY_UNKNOWN}
    occupied = {m.index: m for m in safes}
    empty = [index for index in dict.fromkeys(safe_empty) if index not in occupied]
    # 未知品质仍占格，但不能按最低品质换出。
    occupied = {i: m for i, m in occupied.items() if m.quality != QUALITY_UNKNOWN}
    counts: dict[int, int | None] = {}
    candidate_values: dict[int, int | None] = {}
    safe_values: dict[int, int | None] = {}

    def count(mark: BagelSlotMark) -> int | None:
        # 两侧格号可相同，按本帧标记对象缓存，包括识别失败的结果。
        if quantity is None or mark.item_type not in STACKABLE_TYPES:
            return None
        if id(mark) not in counts:
            counts[id(mark)] = quantity(mark)
        return counts[id(mark)]

    def candidate_value(mark: BagelSlotMark) -> int | None:
        if value_of is None:
            return None
        if id(mark) not in candidate_values:
            candidate_values[id(mark)] = value_of(mark)
        return candidate_values[id(mark)]

    def safe_value(mark: BagelSlotMark) -> int | None:
        if safe_value_of is None:
            return None
        if id(mark) not in safe_values:
            safe_values[id(mark)] = safe_value_of(mark)
        return safe_values[id(mark)]

    has_known_value = any(candidate_value(mark) is not None for mark in candidates.values()) or any(
        safe_value(mark) is not None for mark in occupied.values()
    )
    if has_known_value:
        plan: list[StoreChoice] = []

        def candidate_order(mark: BagelSlotMark) -> tuple[bool, int, int, int, int, int]:
            value = candidate_value(mark)
            return (value is not None, value or 0, *mark.priority(blueprint_priority), -mark.index)

        # 空位阶段：已知价值越高越先填；未知价值排在已知之后，仍可填满空格。
        while candidates and empty:
            mark = max(candidates.values(), key=candidate_order)
            plan.append(StoreChoice(ACTION_FILL, mark.index, empty.pop(0), mark))
            del candidates[mark.index]

        # 满箱阶段：只在候选与箱内目标都有核实价值且候选严格更高时对换。
        while candidates and occupied:
            known_candidates = [m for m in candidates.values() if candidate_value(m) is not None]
            known_safes = [m for m in occupied.values() if safe_value(m) is not None]
            if not known_candidates or not known_safes:
                break
            best = max(known_candidates, key=candidate_order)
            worst = min(
                known_safes,
                key=lambda mark: (safe_value(mark), *mark.priority(blueprint_priority), mark.index),
            )
            best_value = candidate_value(best)
            worst_value = safe_value(worst)
            if best_value is None or worst_value is None or best_value <= worst_value:
                break
            plan.append(StoreChoice(
                ACTION_SWAP, best.index, worst.index, best,
                dest_type=worst.item_type, dest_quality=worst.quality,
            ))
            del candidates[best.index]
            del occupied[worst.index]
        return plan

    def pick(slots: dict[int, BagelSlotMark], *, source: bool, tied: bool = False) -> BagelSlotMark | None:
        level = (max if source else min)(m.priority(blueprint_priority) for m in slots.values())
        group = [m for m in slots.values() if m.priority(blueprint_priority) == level]
        if tied:
            group = [m for m in group if count(m) is not None]
        if len(group) <= 1:
            return group[0] if group else None

        def order(mark: BagelSlotMark) -> tuple[bool, int, int]:
            n = count(mark)
            return n is None, (-1 if source else 1) * (n or 0), mark.index

        return min(group, key=order)

    plan: list[StoreChoice] = []
    while candidates and (empty or occupied):
        tied = False
        target = None
        if not empty:
            best = max(m.priority(blueprint_priority) for m in candidates.values())
            worst = min(m.priority(blueprint_priority) for m in occupied.values())
            if best < worst:
                break
            tied = best == worst
            target = pick(occupied, source=False, tied=tied)
            if target is None:
                break
        mark = pick(candidates, source=True, tied=tied)
        if mark is None:
            break
        if target is None:
            plan.append(StoreChoice(ACTION_FILL, mark.index, empty.pop(0), mark))
        else:
            src_count = count(mark) if tied else None
            dst_count = count(target) if tied else None
            if tied and (src_count is None or dst_count is None or src_count <= dst_count):
                break
            plan.append(StoreChoice(
                ACTION_SWAP, mark.index, target.index, mark, src_count, dst_count,
                dest_type=target.item_type, dest_quality=target.quality,
            ))
            del occupied[target.index]
        del candidates[mark.index]
    return plan


def _swap_by_quantity(
    ordered: Sequence[BagelSlotMark],
    safes: Sequence[BagelSlotMark],
    level: tuple[int, int, int],
    blueprint_priority: bool,
    quantity: Callable[[BagelSlotMark], int | None],
    auction_card_capped: bool = False,
) -> StoreChoice | None:
    """同优先级比件数：候选里件数最多的一格，换掉箱内同优先级件数最少的一格。

    只在两边都是箱内最低的那一档优先级时比较；件数严格更多才换。只比 STACKABLE_TYPES：
    其他类型不叠放，件数总是 1，不读也就不会把「1」误读成「11」去白换一次。
    读不出件数的格子不参与：换掉一格已知件数更少的，总是让安全箱变好，不需要知道
    未知格的件数。件数读对时每次对换让这一档的总件数严格增加；但件数可能读错（#120 把
    1 读成 11），所以不能靠它防回摆。开箱入箱由调用方保证：对换过的结果格不再参与挑选。
    整理背包不走这里，改用 `plan_store_moves` 一次算出计划。

    Args:
        ordered: 候选，已按优先级从高到低排好。
        safes: 安全箱已占用格。
        level: 箱内最差一格的优先级。
        blueprint_priority: 蓝图优先开关。
        quantity: 读一格件数，读不出为 None。
    """
    tied_results = [
        mark for mark in ordered
        if mark.item_type in STACKABLE_TYPES and mark.priority(blueprint_priority, auction_card_capped) == level
    ]
    if not tied_results:
        return None
    tied_safes = [
        mark for mark in safes
        if mark.item_type in STACKABLE_TYPES and mark.priority(blueprint_priority, auction_card_capped) == level
    ]
    known_safes = [(count, mark) for mark in tied_safes if (count := quantity(mark)) is not None]
    if not known_safes:
        return None
    least_count, least = min(known_safes, key=lambda pair: (pair[0], pair[1].index))
    known_results = [(count, mark) for mark in tied_results if (count := quantity(mark)) is not None]
    if not known_results:
        return None
    best_count, best = max(known_results, key=lambda pair: (pair[0], -pair[1].index))
    if best_count <= least_count:
        return None
    return StoreChoice(ACTION_SWAP, best.index, least.index, best, best_count, least_count)


def _badge_search_crop(screen: MatLike, center: Point) -> MatLike | None:
    """裁出格心左上的角标搜索窗。"""
    x1 = int(center.x) - _BADGE_LEFT
    y1 = int(center.y) - _BADGE_TOP
    x2 = x1 + _BADGE_SEARCH_W
    y2 = y1 + _BADGE_SEARCH_H
    if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
        x1 = max(0, x1)
        y1 = max(0, y1)
        x2 = min(screen.shape[1], x2)
        y2 = min(screen.shape[0], y2)
    if x2 <= x1 or y2 <= y1:
        return None
    return screen[y1:y2, x1:x2]


@lru_cache(maxsize=1)
def _badge_templates() -> tuple[tuple[str, MatLike], ...]:
    """从资源目录加载角标模板；缺文件的类型跳过。"""
    loaded: list[tuple[str, MatLike]] = []
    directory = _badge_dir()
    for item_type, stem in _BADGE_FILES:
        image = cv2_utils.read_image(str(directory / f'{stem}.png'))
        if image is None:
            continue
        loaded.append((item_type, image))
    return tuple(loaded)


def _badge_dir() -> Path:
    """角标模板目录。"""
    return RESOURCE_ROOT / 'assets' / 'game_data' / 'bagel' / 'item_badges'


# 叠放判断只比格心附近的图标，避开左上角标（约 -56,-64）和底部数量文字（约 +31）。
# 结果格外框 91x109、安全箱外框 97x116，图标在安全箱里约大 6%，比对时按几档比例缩放。
STACK_ICON_HALF: int = 26
STACK_WINDOW_HALF: int = 34
_STACK_SCALES: tuple[float, ...] = (0.90, 0.92, 0.94, 0.96, 0.98, 1.0, 1.02)
STACK_MATCH_MIN: float = 0.9
"""同一种物品的最低相关度；实测同一件 0.95–0.98，外形相近但颜色不同的物品约 0.72。"""
STACK_VERIFY_HALF: int = 22
"""叠放核对的裁剪半边长，格心 44 像素见方，避开左上角标和底部数量文字。"""
_STACK_SAME_MAX_DIFF: float = 10.0
"""同一格拖拽前后图标的最大平均差；同一件物品接近 0，换成别的物品会远大于它。"""


def icon_patch(screen: MatLike, center: Point, half: int = STACK_ICON_HALF) -> MatLike | None:
    """裁出格心周围的图标区；越界返回 None。

    Args:
        screen: 整屏 RGB。
        center: 格心。
        half: 裁剪半边长；叠放比对用 STACK_ICON_HALF，安全箱搜索窗用 STACK_WINDOW_HALF。
    """
    x1, y1 = int(center.x) - half, int(center.y) - half
    x2, y2 = int(center.x) + half, int(center.y) + half
    if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
        return None
    return screen[y1:y2, x1:x2].copy()


def icon_match_score(item_icon: MatLike, safe_window: MatLike) -> float:
    """结果格图标在安全箱格子里的最高相关度，取三个颜色通道里最低的一个。

    两种格子的外框尺寸不同，图标在安全箱里约大 6%；按几档比例缩放后取最高分，
    避免固定比例对不上。只看灰度会让颜色不同、外形相近的两件物品也拿到高分
    （实测外形相近的黄针剂和银罐子灰度 0.92），所以每个通道单独比、取最差通道；
    同一种物品三个通道都在 0.95 以上，看似相近的不同物品会有一两个通道明显偏低。

    Args:
        item_icon: 结果格图标裁剪。
        safe_window: 安全箱格子的图标搜索窗。
    """
    if item_icon is None or safe_window is None or item_icon.size == 0 or safe_window.size == 0:
        return -1.0
    item = item_icon.astype(np.float32)
    safe = safe_window.astype(np.float32)
    best: list[float] = [-1.0, -1.0, -1.0]
    for scale in _STACK_SCALES:
        size = (
            max(item.shape[1], round(safe.shape[1] * scale)),
            max(item.shape[0], round(safe.shape[0] * scale)),
        )
        scaled = cv2.resize(safe, size, interpolation=cv2.INTER_AREA)
        for channel in range(3):
            score = float(cv2.matchTemplate(
                scaled[:, :, channel], item[:, :, channel], cv2.TM_CCOEFF_NORMED,
            ).max())
            if score > best[channel]:
                best[channel] = score
    return min(best)


def icons_same(before: MatLike, after: MatLike) -> bool:
    """同一格拖拽前后的图标是否没变。

    只用来区分「叠放」和「对换」：叠放后图标还是同一件，数量文字在下方、
    不在裁剪范围内；对换后图标会换成另一件物品。
    """
    if before is None or after is None or before.shape != after.shape:
        return False
    return float(np.mean(np.abs(before.astype(np.float32) - after.astype(np.float32)))) <= _STACK_SAME_MAX_DIFF


def find_stack_target(
    screen: MatLike,
    mark: BagelSlotMark,
    safes: Sequence[BagelSlotMark],
    blocked: set[tuple[int, int]],
) -> int | None:
    """在安全箱里找能叠放 ``mark`` 的格子；找不到返回 None。

    只在 STACKABLE_TYPES 里找，类型和品质都要相同，再用图标相关度确认，必须过 STACK_MATCH_MIN：
    不同物品拖到一起会变成对换，宁可占一个空格也不赌。搜查结果格和局内背包格
    都用这一个函数：两处的图标和安全箱里的比例都落在 _STACK_SCALES 覆盖的范围内。

    Args:
        screen: 整屏 RGB，源格和安全箱都在这张画面里。
        mark: 待拖的源格。
        safes: 安全箱里已占用的格子。
        blocked: 试过不能叠放的（源格, 安全箱格）组合，跳过不再试。
    """
    if mark.item_type not in STACKABLE_TYPES:
        return None
    icon = icon_patch(screen, mark.center)
    if icon is None:
        return None
    best_index: int | None = None
    best_score: float = STACK_MATCH_MIN
    for safe_mark in safes:
        if safe_mark.item_type != mark.item_type or safe_mark.quality != mark.quality:
            continue
        if (mark.index, safe_mark.index) in blocked:
            continue
        window = icon_patch(screen, safe_mark.center, STACK_WINDOW_HALF)
        score = icon_match_score(icon, window)
        if score >= best_score:
            best_score = score
            best_index = safe_mark.index
    return best_index


def stack_icon_unchanged(before: MatLike, after: MatLike, center: Point) -> bool:
    """叠放核对：安全箱目标格拖拽前后图标没变。

    只比格心 STACK_VERIFY_HALF 见方：再大就会带到底部数量文字，叠放后数量变化
    会被误判成图标变了，进而被当成对换。
    """
    before_icon = icon_patch(before, center, STACK_VERIFY_HALF)
    after_icon = icon_patch(after, center, STACK_VERIFY_HALF)
    return before_icon is not None and after_icon is not None and icons_same(before_icon, after_icon)

