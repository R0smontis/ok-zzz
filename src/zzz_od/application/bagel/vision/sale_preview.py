# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/sale_preview.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""本局安全箱与撤离奖励的出售规划、点选核验与确认弹窗分品质格数核对。

所有图像处理函数按框架统一约定使用 RGB 1080p 截图。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np
from onedragon.base.geometry.point import Point

from ..defs import ITEM_QUALITIES, SELL_DISK
from .item_vision import (
    ITEM_TYPE_MAZE_DISK,
    QUALITY_UNKNOWN,
    BagelSlotMark,
    identify_badge,
    identify_quality,
)
from .screen import read_area
from .slots import (
    WAREHOUSE_REWARD_CENTERS,
    WAREHOUSE_SAFE_CENTERS,
    inspect_safe_slots,
    safe_occupied_indices,
    slot_occupied,
)

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext

# 本局格下标固定，空格、锁定格和售后消失的奖励栏均不改变其他格的编号。
SALE_CENTERS = WAREHOUSE_SAFE_CENTERS + WAREHOUSE_REWARD_CENTERS

# 「确认出售以下道具」弹窗 2×7 网格格心（1080p 游戏坐标）。
# 卡片外框约 114×130，列距约 131.3、行距 147；由 docs/materials/screens/sell_confirm.webp 实测标定。
_PREVIEW_XS: tuple[int, ...] = (566, 698, 829, 960, 1091, 1222, 1354)
_PREVIEW_YS: tuple[int, ...] = (512, 659)
PREVIEW_CENTERS: tuple[Point, ...] = tuple(Point(x, y) for y in _PREVIEW_YS for x in _PREVIEW_XS)

# 确认弹窗卡片约比安全箱大 17%，左右品质底色带外移至 ±40..46 以避开中央物品图案。
_PREVIEW_QUALITY_REGIONS: tuple[tuple[int, int, int, int], ...] = (
    (-46, -32, -40, 22),
    (40, -32, 46, 22),
)
_PREVIEW_QUALITY_S_MIN: float = 40.0
_PREVIEW_QUALITY_V_MIN: float = 40.0

# 空圈外沿会周期性变色。只采样勾号所在的 12×12 圈心，避开外沿和卡面动画。
_SELECT_RING_BOX: tuple[int, int, int, int] = (31, -54, 43, -42)
SELECT_CHANGE_MIN: float = 12.0
"""点选前后右上角勾选圈区域平均像素差阈值；未变化接近 0，勾选后圆心填充变化远大于该值。"""


@dataclass(frozen=True)
class PlannedSaleSlot:
    """待出售的一格本局物品快照。"""

    index: int
    """对应 ``SALE_CENTERS``，安全箱 0–4，撤离奖励 5–9。"""
    center: Point
    """该槽位的 1080p 格心。"""
    quality: str
    """识别到的品质（C/B/A/S/Z）。"""
    item_type: str
    """识别到的物品类型（``SELL_TYPES`` 内）。"""

    @property
    def label(self) -> str:
        """两栏各自从第 1 格开始显示。"""
        if self.index < len(WAREHOUSE_SAFE_CENTERS):
            return f'安全箱格 {self.index + 1}'
        return f'撤离奖励格 {self.index - len(WAREHOUSE_SAFE_CENTERS) + 1}'


@dataclass(frozen=True)
class PreviewVerifyResult:
    """确认出售弹窗的核对结论。"""

    ok: bool
    reason: str
    preview_count: int


def is_sellable(mark: BagelSlotMark, sell_items: Mapping[str, Collection[str]]) -> bool:
    """判断一格物品是否命中本局出售范围；未认出类型或品质的物品一律保留。"""
    # 自定义 Z 品质只适用于安全箱。特殊奖励与未知类型不在可售类型表中。
    if mark.index >= len(WAREHOUSE_SAFE_CENTERS) and mark.quality == 'Z':
        return False
    return (
        mark.quality in ITEM_QUALITIES.get(mark.item_type, ())
        and mark.quality in sell_items.get(mark.item_type, ())
    )


def reward_occupied_indices(ctx: ZContext, screen: MatLike) -> tuple[int, ...] | None:
    """只在首行标题明确为撤离奖励时读上排。售后须认出背包上移才能按整栏消失处理。"""
    title = ''.join(read_area(ctx, screen, '贝果-仓库', '左栏首行标题').split()).casefold()
    if title.startswith(('背包', 'backpack')):
        return ()
    if title not in ('撤离奖励', 'extractionrewards', 'evacuationrewards'):
        return None
    row = inspect_safe_slots(screen, WAREHOUSE_REWARD_CENTERS)
    if row is None or row.locked:
        return None
    return tuple(len(WAREHOUSE_SAFE_CENTERS) + index for index in row.occupied)


def sale_occupied_indices(ctx: ZContext, screen: MatLike) -> tuple[int, ...] | None:
    """合并两栏已占用格，任一栏状态不明都不能据此出售。"""
    safe = safe_occupied_indices(screen)
    if safe is None:
        return None
    rewards = reward_occupied_indices(ctx, screen)
    return None if rewards is None else safe + rewards


def is_s_maze_disk(mark: BagelSlotMark) -> bool:
    """判断一格物品是否为局内带出的 S 级常规「数据存盘」。"""
    return mark.item_type == SELL_DISK and mark.quality == 'S'


def count_kept_s_disks(
    marks: Sequence[BagelSlotMark],
    sold_indices: Collection[int] = (),
) -> int:
    """统计未被出售（将实际入仓）的 S 级数据存盘格数。"""
    sold = set(sold_indices)
    return sum(1 for mark in marks if mark.index not in sold and is_s_maze_disk(mark))


def scan_sale_slots(
    ctx: ZContext,
    screen: MatLike,
) -> tuple[tuple[int, ...], tuple[BagelSlotMark, ...]] | None:
    """只读扫描结算仓库两栏已占用槽位的品质与类型，不执行任何出售点击；状态不明返回 None。"""
    occupied = sale_occupied_indices(ctx, screen)
    if occupied is None:
        return None
    marks: list[BagelSlotMark] = []
    for index in occupied:
        center = SALE_CENTERS[index]
        # 出售设置的「数据存盘」对应迷宫存盘角标。此处按结算品质筛选，不改变局内拾取优先级。
        badge = identify_badge(screen, center)
        item_type = SELL_DISK if badge == ITEM_TYPE_MAZE_DISK else badge
        marks.append(BagelSlotMark(index, center, identify_quality(screen, center), item_type))
    return occupied, tuple(marks)


def plan_safe_sale(
    ctx: ZContext,
    screen: MatLike,
    sell_items: Mapping[str, Collection[str]],
) -> tuple[tuple[int, ...], tuple[PlannedSaleSlot, ...]] | None:
    """扫描结算仓库两栏，返回 ``(已占用下标, 待售格快照)``，状态不明返回 None。

    Args:
        ctx: 读取左栏首行标题的运行上下文。
        screen: 结算仓库整屏截图，RGB 1080p。
        sell_items: 允许出售的 ``{物品类型: 品质集合}``。
    """
    scanned = scan_sale_slots(ctx, screen)
    if scanned is None:
        return None
    occupied, marks = scanned
    planned = tuple(
        PlannedSaleSlot(mark.index, mark.center, mark.quality, mark.item_type)
        for mark in marks
        if is_sellable(mark, sell_items)
    )
    return occupied, planned


def safe_slot_select_patch(screen: MatLike, center: Point) -> MatLike | None:
    """裁出批量出售态下格子右上角勾选圈区域（RGB）；越界返回 None。"""
    left, top, right, bottom = _SELECT_RING_BOX
    # 实拍两排圈心分别在 y=183、849，相对格心上移 47、48 像素。
    if center.y == WAREHOUSE_REWARD_CENTERS[0].y:
        top += 1
        bottom += 1
    x1, y1 = int(center.x) + left, int(center.y) + top
    x2, y2 = int(center.x) + right, int(center.y) + bottom
    if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
        return None
    return screen[y1:y2, x1:x2]


def selection_patch_changed(
    before: MatLike,
    after: MatLike,
    center: Point,
    min_diff: float = SELECT_CHANGE_MIN,
) -> bool:
    """对比进入出售态基准帧与当前帧的勾选圈区域，判断该格是否已切换选中态。"""
    first = safe_slot_select_patch(before, center)
    second = safe_slot_select_patch(after, center)
    if first is None or second is None or first.shape != second.shape:
        return False
    diff = float(np.mean(np.abs(first.astype(np.float32) - second.astype(np.float32))))
    return diff >= min_diff


def identify_preview_quality(screen: MatLike, center: Point) -> str:
    """读取「确认出售以下道具」弹窗卡片的品质（Z/S/A/B/C），对不上返回 ``?``。

    Args:
        screen: 确认弹窗整屏截图，RGB 1080p。
        center: 弹窗槽位格心。
    """
    regions: list[MatLike] = []
    for left, top, right, bottom in _PREVIEW_QUALITY_REGIONS:
        x1, y1 = int(center.x) + left, int(center.y) + top
        x2, y2 = int(center.x) + right, int(center.y) + bottom
        if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
            return QUALITY_UNKNOWN
        regions.append(screen[y1:y2, x1:x2])
    hsv = cv2.cvtColor(np.concatenate(regions, axis=1), cv2.COLOR_RGB2HSV)
    hue, sat, value = (float(item) for item in np.median(hsv.reshape(-1, 3), axis=0))
    if sat < _PREVIEW_QUALITY_S_MIN or value < _PREVIEW_QUALITY_V_MIN:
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


def verify_sale_preview(
    screen: MatLike,
    planned: Sequence[PlannedSaleSlot],
) -> PreviewVerifyResult:
    """按品质核对占用格数，不比较图标、顺序或格内堆叠件数。"""
    if not 1 <= len(planned) <= len(PREVIEW_CENTERS):
        return PreviewVerifyResult(False, '计划出售清单数量无效', 0)
    if screen is None or screen.shape != (1080, 1920, 3):
        return PreviewVerifyResult(False, '确认弹窗截图尺寸无效', 0)
    occupied = [center for center in PREVIEW_CENTERS if slot_occupied(screen, center)]
    if len(occupied) != len(planned):
        return PreviewVerifyResult(
            False,
            f'确认弹窗物品数不符（预期 {len(planned)}，实测 {len(occupied)}）',
            len(occupied),
        )
    qualities = [identify_preview_quality(screen, center) for center in occupied]
    expected = [slot.quality for slot in planned]
    if QUALITY_UNKNOWN in qualities:
        return PreviewVerifyResult(False, '确认弹窗物品品质不明', len(occupied))
    if sorted(qualities) != sorted(expected):
        return PreviewVerifyResult(
            False,
            f'确认弹窗物品品质不符（预期 {"、".join(sorted(expected))}，实测 {"、".join(sorted(qualities))}）',
            len(occupied),
        )
    return PreviewVerifyResult(True, '确认弹窗物品核对通过', len(occupied))
