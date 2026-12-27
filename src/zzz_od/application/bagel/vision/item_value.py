# -*- coding: utf-8 -*-
"""读取搜查详情里的物品单价、持有数量和容器剩余产出价值。

详情区标题下方一行同时显示金币单价和持有数量/上限（例如 ``34201/1`` 是
单价 3420、数量 1/1；材料两件时是 ``<单价><2>/<上限>``）。OCR 会把两段数字
粘在一起，所以用格子底部的数量或已知份数切分单价，不猜。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.geometry.point import Point
    from zzz_od.context.zzz_context import ZContext

# 1920×1080 参考系：详情标题下方的金币行与容器右下角的产出价值。
DETAIL_HEADER_RECT: tuple[int, int, int, int] = (760, 175, 1120, 225)
ITEM_NAME_RECT: tuple[int, int, int, int] = (690, 105, 1210, 158)
"""搜查详情标题行（物品名）；与类型行分离，避免 OCR 把「材料」等标签读入物品名。"""
CONTAINER_VALUE_RECT: tuple[int, int, int, int] = (1428, 455, 1575, 505)
MAX_ITEM_VALUE: int = 99_999_999
MAX_CONTAINER_VALUE: int = 999_999_999


@dataclass(frozen=True)
class ItemWorth:
    """一件结果格物品的价值。"""

    unit_value: int
    count: int | None
    total: int


def _compact(text: object) -> str:
    return ''.join(str(text).split()).replace(',', '').replace('，', '')


def parse_item_header(text: str, quantity: int | None = None) -> tuple[int, int | None] | None:
    """解析金币行，返回 ``(单价, 持有数量)``；读不出返回 None。

    Args:
        text: 详情行 OCR 文本，可能把 ``<单价>`` 和 ``<数量>/<上限>`` 粘在一起。
        quantity: 格子底部读到的份数；材料等叠放物品用来切开粘连数字。
    """
    compact = _compact(text)
    if not compact:
        return None
    # 允许 OCR 在开头带进金币图标等非数字字符，但后面必须是纯数字与一个斜杠。
    compact = re.sub(r'^[^\d]+', '', compact)
    match = re.fullmatch(r'(\d+)/(\d+)', compact)
    if match is not None:
        prefix, limit = match.groups()
        if len(prefix) < 2 or int(limit) <= 0:
            return None
        if quantity is not None and quantity <= 0:
            return None
        if quantity is not None:
            suffix = str(quantity)
            if not prefix.endswith(suffix) or len(prefix) == len(suffix):
                return None
            unit = int(prefix[: -len(suffix)])
            count = quantity
        else:
            # 上限允许多位数量时，不能把数量十位拼到单价上。
            if int(limit) >= 10:
                return None
            count = int(prefix[-1])
            unit = int(prefix[:-1])
        if unit <= 0 or unit > MAX_ITEM_VALUE or not 0 < count <= int(limit):
            return None
        return unit, count
    if compact.isdigit():
        unit = int(compact)
        if unit <= 0 or unit > MAX_ITEM_VALUE or (quantity is not None and quantity <= 0):
            return None
        return unit, quantity
    return None


def parse_container_value(text: str) -> int | None:
    """解析容器「产出价值」栏的数字。"""
    compact = _compact(text)
    if not compact or not compact.isdigit():
        return None
    value = int(compact)
    if value > MAX_CONTAINER_VALUE:
        return None
    return value


def _ocr_line(ctx: ZContext, screen: MatLike, rect: tuple[int, int, int, int]) -> str | None:
    x1, y1, x2, y2 = rect
    if (screen is None or len(screen.shape) != 3 or screen.shape[:2] != (1080, 1920)
            or x1 < 0 or y1 < 0 or x2 > 1920 or y2 > 1080):
        return None
    try:
        return str(ctx.ocr.run_ocr_single_line(screen[y1:y2, x1:x2]))
    except Exception:
        log.error('贝果物品价值 OCR 失败', exc_info=True)
        return None


def read_item_name(ctx: ZContext, screen: MatLike) -> str | None:
    """读取搜查详情当前聚焦物品的名称；无标题或面板未就绪时返回 None。"""
    text = _ocr_line(ctx, screen, ITEM_NAME_RECT)
    if not text:
        return None
    cleaned = " ".join(str(text).split()).strip()
    if not cleaned or not any(ch.isalnum() for ch in cleaned):
        return None
    return cleaned


def _single_unit_header(ctx, screen, text, quantity):
    """只在详情行实见 1/1、格内也是 1 件时，拆开 OCR 连读的单价和件数。"""
    if quantity != 1 or screen is None or screen.shape != (1080, 1920, 3):
        return None
    combined = re.fullmatch(r'([1-9][0-9]{1,7})11', _compact(text))
    if not combined:
        return None
    # 4K 手柄实帧的单价、灰色叠放图标、1/1 之间各有 10 像素以上间隔。
    mask = screen[190:214, 840:1030].min(axis=2) > 202
    xs = np.flatnonzero(mask.any(axis=0))
    if not xs.size:
        return None
    groups = np.split(xs, np.flatnonzero(np.diff(xs) > 9) + 1)
    if len(groups) != 3:
        return None
    price, icon, count = groups
    if not (8 <= price[0] <= 14 and 10 <= icon.size <= 18 and 23 <= count[-1]-count[0] <= 27):
        return None
    glyph = mask[:, count[0]:count[-1]+1]
    if min(glyph[:, :7].sum(0).max(), glyph[:, -7:].sum(0).max()) < 10:
        return None
    top = np.nonzero(glyph[5:12, 8:-8])[1]
    bottom = np.nonzero(glyph[12:20, 8:-8])[1]
    if min(top.size, bottom.size) < 5 or top.mean() - bottom.mean() < 1:
        return None
    unit = _ocr_line(ctx, screen, (838, 185, 840 + int(price[-1]) + 12, 218))
    if unit is None or _compact(unit) != combined[1]:
        return None
    return ItemWorth(int(combined[1]), 1, int(combined[1]))


def read_item_worth(ctx: ZContext, screen: MatLike, center: Point) -> ItemWorth | None:
    """读取当前聚焦格子物品的单价与总价值。

    详情行随焦点格自动刷新；调用前须确认截图是焦点确实已在目标格之后的新帧。
    总价值按单价 × 份数计算，份数优先用格子底部 OCR，其次用详情行本身的数量。
    """
    from .quantity import read_quantity

    text = _ocr_line(ctx, screen, DETAIL_HEADER_RECT)
    if not text:
        return None
    # 详情栏同时显示单价和件数。斜杠漏读时，31500 和 1/1 会被拼成 3150011。
    # 只接受带件数分隔符的读数，避免在换出之前就把候选高估百倍。
    if '/' not in text:
        narrow = _ocr_line(ctx, screen, (805, 180, 1080, 224))
        if not narrow or '/' not in narrow:
            if screen is None:
                return None
            quantity = read_quantity(ctx, screen, center)
            if quantity is None and re.fullmatch(r'[1-9][0-9]{1,7}11', _compact(text)):
                # 手柄选中的背包格会放大，底部件数向下偏移。始终保留整格宽度。
                from onedragon.base.geometry.point import Point

                shifted = {read_quantity(ctx, screen, Point(center.x, center.y + dy))
                           for dy in (2, 4)}
                if shifted - {None} == {1}:
                    quantity = 1
            return _single_unit_header(ctx, screen, text, quantity)
        text = narrow
    quantity = read_quantity(ctx, screen, center)
    parsed = parse_item_header(text, quantity)
    if parsed is None:
        return None
    unit, count = parsed
    total = unit * (count if count is not None else 1)
    if total <= 0 or total > MAX_ITEM_VALUE * 999:
        return None
    return ItemWorth(unit_value=unit, count=count, total=total)


def read_container_value(ctx: ZContext, screen: MatLike) -> int | None:
    """读取容器面板右下角的「产出价值」总额；不在容器面板或读不出返回 None。"""
    text = _ocr_line(ctx, screen, CONTAINER_VALUE_RECT)
    if text is None:
        return None
    return parse_container_value(text)
