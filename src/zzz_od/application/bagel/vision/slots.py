# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/slots.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import cv2
import numpy as np
from onedragon.base.geometry.point import Point
from onedragon.utils import cv2_utils

from ..defs import RESOURCE_ROOT

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cv2.typing import MatLike

# 古怪试炼的 1080p 标准图：结果卡片外框约 92x109，列距约 101、行距 121。
# 两组已知结果格中心 y 为 245/366 与 256/377；基准坐标须经边框定位后使用。
# 局内安全箱外框约 94x111，格心 y=898；仓库继续使用独立坐标。
_RESULT_XS: tuple[int, ...] = (1353, 1453, 1554, 1655, 1756)
_RESULT_YS: tuple[int, ...] = (256, 377)
# 容器大小不同，结果格排数也不同：公文包这类小容器只有一排（实测格心 y=245，
# 即 256 减 11），「全部拾取」按钮在 y≈343；电子保险箱这类大容器有两排，
# 按钮在 y≈501。排数由按钮位置判定，见 store 的 _result_rows。
_RESULT_YS_BY_ROWS: dict[int, tuple[int, ...]] = {1: (256,), 2: _RESULT_YS}
# 录像 B 的 1152×720 面板归一化后行距为 108px，单排与双排共用首行。
_TALL_RESULT_XS = (1345, 1446, 1547, 1648, 1749)
_TALL_RESULT_YS = (232, 340)
_SAFE_XS: tuple[int, ...] = (259, 360, 461, 562, 663)
_SAFE_Y: int = 898
SAFE_SLOT_CENTERS: tuple[Point, ...] = tuple(Point(x, _SAFE_Y) for x in _SAFE_XS)
# 仓库安全箱的位置与局内不同，启动转存、结算及空箱核验共用这一组。
_WAREHOUSE_XS = (267, 371, 475, 579, 683)
WAREHOUSE_SAFE_CENTERS: tuple[Point, ...] = tuple(Point(x, 897) for x in _WAREHOUSE_XS)
# 奖励首卡外框 x=218..313、y=174..285，列距沿用仓库的 104。无奖励时这里是背包，必须先认标题。
WAREHOUSE_REWARD_CENTERS: tuple[Point, ...] = tuple(Point(x, 230) for x in _WAREHOUSE_XS)

# 16:10 画面内居中的 16:9 仓库有上下各 54 像素黑边，格心和格高均不同。
_LETTERBOX_SAFE_CENTERS = tuple(Point(x, 859) for x in (259, 363, 467, 571, 675))
# 卡片 90 宽、列间距 10，采样窗取半边 32（64x64）刚好落在卡片内部。
_SLOT_HALF: int = 32
# 实测：空槽灰度标准差 2.98–3.00，其中带时钟图标的闲置槽也只有 5.54；
# 有图标时 58.37–67.50。阈值取在两者中间，既不会把空槽当占用，
# 也不会漏掉图标面积小的物品。
_OCCUPIED_STD_MIN: float = 20.0
# 空槽保留暗色纹理与时钟图标；纯黑、纯色遮挡和高亮过渡不作为可用空格。
_EMPTY_MIN_STD: float = 1.0
_EMPTY_MAX_STD: float = 12.0
_EMPTY_MIN_MEAN: float = 12.0
_EMPTY_MAX_MEAN: float = 45.0
_LOCK_MATCH_MIN: float = 0.9
# 接近挂锁但未达到确认阈值时保留未知，不能继续按低方差判空。
_LOCK_UNCERTAIN_MIN: float = 0.75
_APPEARANCE_MEAN_DIFF_MIN: float = 12.0

# 结果格的单帧观察；完成判断还必须结合逐格历史。
SLOT_ITEM: str = '有物品'
SLOT_EMPTY: str = '空'
SLOT_LOADING: str = '加载中'
SLOT_REVEALING: str = '揭示中'
_RESULT_EMPTY_MAX_CHANNEL: int = 65
_RESULT_EMPTY_MAX_STD: float = 8.0

# 结果格判据：只看卡片底部那一小条方框内三通道的最大值。
# 空格与未揭示格峰值 24–65，揭示过渡 p99 约 170；非原生分辨率缩放或偏暗画面下，
# 细笔画堆叠数字（如「1」）峰值可降至 230–238。取 220 兼顾衰减容差与空槽隔离，
# 过渡帧由下游两帧一致、角标模板阈值与拖前复核兜底。
# 方框放在卡片下沿内侧，横向居中；结果格被选中时的光标亮条在卡片左边缘，
# 落不进这个方框，不会把空格读成有物品。
_ITEM_BOX_HALF_W: int = 16
_ITEM_BOX_TOP: int = 31
_ITEM_BOX_BOTTOM: int = 47
_ITEM_MAX_CHANNEL: int = 220
# 低于这个值算「加载中」：格子还没画出东西，整条方框接近纯黑。
_LOADING_MAX_CHANNEL: int = 40


def _tall_result_columns(bounds: Iterable[tuple[int, int, int, int]]) -> tuple[set[int], set[int]]:
    """按 16:10 面板实测的外框尺寸、列距和行距去重。"""
    columns: tuple[set[int], set[int]] = (set(), set())
    for x, y, width, height in bounds:
        if not (88 <= width <= 98 and 95 <= height <= 100):
            continue
        cx = 1290 + x + (width - 1) / 2
        cy = 170 + y + (height - 1) / 2
        for row, expected_y in enumerate(_TALL_RESULT_YS):
            if abs(cy - expected_y) <= 2:
                columns[row].update(col for col in _TALL_RESULT_XS if abs(cx - col) <= 3)
    return columns


def _compressed_result_columns(gray: MatLike) -> tuple[int, int]:
    """录像 A 的 16:9 面板底边很暗，轮廓断开时逐格核对四边的明暗方向。"""
    # 在 y=245/366 的两排上避开圆角，各取中间 61 像素。底边的灰度差可低至 4，
    # 只有四边各自过半的像素都吻合才算一列，不能仅凭某一条亮线确认整排。
    x = np.asarray(_RESULT_XS)[None, :, None] - 1290
    y = np.asarray(_RESULT_YS)[:, None, None] - 11 - 170
    line = np.arange(-30, 31)
    pixels = gray.astype(np.int16)
    edges = (
        pixels[y - 52, x + line] - pixels[y - 55, x + line] >= 16,
        pixels[y + 51, x + line] - pixels[y + 55, x + line] >= 4,
        pixels[y + line, x - 42] - pixels[y + line, x - 48] >= 12,
        pixels[y + line, x + 42] - pixels[y + line, x + 48] >= 12,
    )
    columns = np.all(np.count_nonzero(edges, axis=-1) > len(line) // 2, axis=0)
    return int(columns[0].sum()), int(columns[1].sum())


def locate_result_centers(screen: MatLike, rows: int = 2) -> tuple[Point, ...] | None:
    """在新赛季面板的有限范围内按外框确认格心。

    每排至少三个不同列的外框须支持同一纵向偏移。只校正已知面板的
    小幅上下位移，或核对 16:10 版式的列距、行距和外框高度。

    Args:
        screen: 框架截图，RGB，须已缩放到 1080p。
        rows: 结果格排数，由「全部拾取」按钮位置判定；小容器只有一排。
    """
    ys = _RESULT_YS_BY_ROWS.get(rows)
    if screen is None or screen.shape != (1080, 1920, 3) or ys is None:
        return None
    gray = cv2.cvtColor(screen[170:445, 1290:1820], cv2.COLOR_RGB2GRAY)
    contours, _ = cv2.findContours(cv2.Canny(gray, 40, 100), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    bounds = list(map(cv2.boundingRect, contours))
    tall_columns = _tall_result_columns(bounds)
    candidates: list[tuple[int, int, float, int]] = []
    for x, y, width, height in bounds:
        if not (88 <= width <= 98 and 105 <= height <= 115):
            continue
        cx = 1290 + x + (width - 1) / 2
        cy = 170 + y + (height - 1) / 2
        column = min(range(5), key=lambda index: abs(cx - _RESULT_XS[index]))
        if abs(cx - _RESULT_XS[column]) > 4:
            continue
        if rows == 1 and -16 <= cy - _RESULT_YS[1] <= 4:
            return None
        row = min(range(len(ys)), key=lambda index: abs(cy - ys[index]))
        offset = cy - ys[row]
        if -16 <= offset <= 4:
            candidates.append((row, column, offset, abs(width - 92) + abs(height - 109)))
    best: dict[tuple[int, int], tuple[float, int]] = {}
    best_rank: tuple[int, int] = (0, 0)
    for offset in range(-16, 5):
        group: dict[tuple[int, int], tuple[float, int]] = {}
        for row, column, observed, error in candidates:
            if abs(observed - offset) > 1.5:
                continue
            key = (row, column)
            if key not in group or error < group[key][1]:
                group[key] = (observed, error)
        if any(sum(key[0] == row for key in group) < 3 for row in range(len(ys))):
            continue
        rank = (len(group), -sum(value[1] for value in group.values()))
        if rank > best_rank:
            best, best_rank = group, rank
    # 压缩可能截断暗色外框。仅在两排都可见且其中一排已定位时补读另一排。
    fewer, more = sorted(map(len, tall_columns))
    if rows == 2 and not best and 0 < fewer < 3 <= more:
        faint, _ = cv2.findContours(cv2.Canny(gray, 32, 80), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for columns, extra in zip(tall_columns, _tall_result_columns(map(cv2.boundingRect, faint)), strict=True):
            columns.update(extra)
    if len(tall_columns[0]) >= 3:
        # 重叠版式、按钮排数与外框不符或第二排只有局部可见，均等待新画面。
        if best or (rows == 1 and tall_columns[1]) or (rows == 2 and len(tall_columns[1]) < 3):
            return None
        return tuple(Point(x, y) for y in _TALL_RESULT_YS[:rows] for x in _TALL_RESULT_XS)
    if not best or rows == 1:
        first, second = _compressed_result_columns(gray)
        if rows == 1 and second:
            return None
        if not best:
            # 单排没有第二排可交叉验证，需多一列外框，排除物品揭示时的闪光。
            if (rows == 1 and first < 4) or (rows == 2 and min(first, second) < 3):
                return None
            return tuple(Point(x, y - 11) for y in ys for x in _RESULT_XS)
    observed = float(np.median([value[0] for value in best.values()]))
    # 压缩、抗锯齿或高亮会使轮廓跳动一像素；只接受已量测的两种排布。
    shift = min((-11, 0), key=lambda value: abs(value - observed))
    if abs(shift - observed) > 2:
        return None
    return tuple(Point(x, y + shift) for y in ys for x in _RESULT_XS)


@dataclass(frozen=True)
class SafeSlotIndices:
    """安全箱按原显示位置编号；挂锁不可用，时钟图标仍表示可用空格。"""

    occupied: tuple[int, ...]
    empty: tuple[int, ...]
    locked: tuple[int, ...]

    @property
    def capacity(self) -> int:
        """实际可用容量不包含锁定格。"""
        return len(self.occupied) + len(self.empty)


@lru_cache(maxsize=1)
def _safe_lock_template() -> MatLike | None:
    """读取已有挂锁模板；缺失或无有效纹理时不能继续判空。"""
    path = RESOURCE_ROOT / 'assets' / 'template' / 'bagel' / 'safe_slot_locked' / 'raw.png'
    image = cv2_utils.read_image(str(path)) if path.is_file() else None
    if image is None:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    if gray.shape != (56, 48) or float(np.std(gray)) < 1:
        return None
    return gray


def _warehouse_safe_centers(gray: MatLike) -> tuple[Point, ...] | None:
    """只校正有上下黑边且实测外框一致的仓库，不按客户区宽高比猜位置。"""
    # 过渡帧或夹具的黑底不算黑边，边界向内还须看到实际画面。
    for outside, inside in ((gray[46:51], gray[57:62]), (gray[1029:1034], gray[1018:1023])):
        if np.mean(outside > 12) > 0.05 or np.mean(inside > 12) < 0.10:
            return WAREHOUSE_SAFE_CENTERS
    edges = cv2.Canny(gray[790:930, 190:750], 40, 100)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    columns = set()
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (90 <= w <= 100 and 96 <= h <= 103):
            continue
        cx, cy = 190 + x + (w - 1) / 2, 790 + y + (h - 1) / 2
        for point in _LETTERBOX_SAFE_CENTERS:
            if abs(cx - point.x) <= 4 and abs(cy - point.y) <= 3:
                columns.add(point.x)
    # 黑边明确却无法定位时不能退回原高度，否则格子下边缘会把挂锁误判为物品。
    return _LETTERBOX_SAFE_CENTERS if len(columns) >= 3 else None


def inspect_safe_slots(
    screen: MatLike,
    centers: tuple[Point, ...] = SAFE_SLOT_CENTERS,
) -> SafeSlotIndices | None:
    """识别截图控制器已缩放到 1080p 的图像；默认格心仅适用于局内。

    Args:
        screen: 框架截图，RGB。
        centers: 非空的安全箱格心序列，数量不限定为五格。
    """
    if screen is None or screen.shape != (1080, 1920, 3) or not centers:
        return None
    template = _safe_lock_template()
    if template is None:
        return None
    gray = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
    if centers == WAREHOUSE_SAFE_CENTERS:
        centers = _warehouse_safe_centers(gray)
        if centers is None:
            return None
    occupied: list[int] = []
    empty: list[int] = []
    locked: list[int] = []
    for index, center in enumerate(centers):
        rgb = slot_crop(screen, center, half=48)
        if rgb is None or rgb.shape[:2] != (96, 96):
            return None
        search = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        crop = search[48 - _SLOT_HALF:48 + _SLOT_HALF, 48 - _SLOT_HALF:48 + _SLOT_HALF]
        score = float(cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED).max())
        if score >= _LOCK_MATCH_MIN:
            locked.append(index)
            continue
        if score >= _LOCK_UNCERTAIN_MIN:
            return None
        deviation = float(np.std(crop))
        if deviation >= _OCCUPIED_STD_MIN:
            occupied.append(index)
        elif (_EMPTY_MIN_STD <= deviation <= _EMPTY_MAX_STD
                and _EMPTY_MIN_MEAN <= float(np.mean(crop)) <= _EMPTY_MAX_MEAN):
            empty.append(index)
        else:
            return None
    return SafeSlotIndices(tuple(occupied), tuple(empty), tuple(locked))


def safe_occupied_indices(screen: MatLike) -> tuple[int, ...] | None:
    """仓库安全箱计数共用入口；未知与空箱必须区分。"""
    slots = inspect_safe_slots(screen, WAREHOUSE_SAFE_CENTERS)
    return None if slots is None else slots.occupied


def slot_crop(screen: MatLike, center: Point, half: int = _SLOT_HALF) -> MatLike | None:
    """裁出格子图像；越界时夹到画面内，无效则返回 None。

    Args:
        screen: 框架截图。
        center: 格子中心（1080p 游戏坐标）。
        half: 裁剪半边长。
    """
    x1 = max(0, int(center.x) - half)
    y1 = max(0, int(center.y) - half)
    x2 = min(screen.shape[1], int(center.x) + half)
    y2 = min(screen.shape[0], int(center.y) + half)
    if x2 <= x1 or y2 <= y1:
        return None
    return screen[y1:y2, x1:x2]


def slot_occupied(screen: MatLike, center: Point, half: int = _SLOT_HALF) -> bool:
    """用局部灰度方差判断格子是否有图标；空格接近纯色低方差。

    Args:
        screen: 框架截图，RGB 或 BGR 均可，只取亮度方差。
        center: 格子中心（1080p 游戏坐标）。
        half: 裁剪半边长。
    """
    crop = slot_crop(screen, center, half)
    if crop is None:
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) if crop.ndim == 3 else crop
    return float(np.std(gray)) >= _OCCUPIED_STD_MIN


def slot_max_channel(screen: MatLike, center: Point) -> int | None:
    """卡片底部方框内三通道的最大值；越界返回 None。

    方框只取卡片下沿内侧一条，横向以格心居中。结果格被选中时的光标亮条
    压在卡片左边缘，落不进这个方框，不会把空格读成有物品。

    Args:
        screen: 框架截图，RGB。
        center: 格心（1080p 游戏坐标）。
    """
    x1 = int(center.x) - _ITEM_BOX_HALF_W
    x2 = int(center.x) + _ITEM_BOX_HALF_W
    y1 = int(center.y) + _ITEM_BOX_TOP
    y2 = int(center.y) + _ITEM_BOX_BOTTOM
    if x1 < 0 or y1 < 0 or x2 > screen.shape[1] or y2 > screen.shape[0]:
        return None
    return int(screen[y1:y2, x1:x2].max())


def slot_state(screen: MatLike, center: Point) -> str | None:
    """按底部方框最大值分三档；越界返回 None。

    Args:
        screen: 框架截图，RGB。
        center: 格心（1080p 游戏坐标）。
    """
    value = slot_max_channel(screen, center)
    if value is None:
        return None
    if value >= _ITEM_MAX_CHANNEL:
        return SLOT_ITEM
    if value < _LOADING_MAX_CHANNEL:
        return SLOT_LOADING
    return SLOT_EMPTY


def result_slot_state(screen: MatLike, center: Point) -> str | None:
    """结果格登记用四态观察；收紧空格候选，动画与未知不能直接用于收尾。

    揭示首帧仍可能满足空格候选条件，因此调用方必须保留曾经加载的格号。
    本接口不改变安全箱、仓库和拖拽核验的占用判断。
    """
    state = slot_state(screen, center)
    if state != SLOT_EMPTY:
        return state
    crop = slot_crop(screen, center)
    if crop is None or crop.shape[:2] != (64, 64):
        return None
    value = slot_max_channel(screen, center)
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    if value <= _RESULT_EMPTY_MAX_CHANNEL and float(np.std(gray)) <= _RESULT_EMPTY_MAX_STD:
        return SLOT_EMPTY
    return SLOT_REVEALING


def result_slot_states(screen: MatLike, centers: tuple[Point, ...]) -> list[str | None]:
    """按已定位的结果格读取登记所需的状态。"""
    return [result_slot_state(screen, center) for center in centers]


def slot_appearance_changed(
    before: MatLike,
    after: MatLike,
    center: Point,
    min_mean_diff: float = _APPEARANCE_MEAN_DIFF_MIN,
) -> bool:
    """格子图像平均绝对差超过阈值则视为外观变了。"""
    first = slot_crop(before, center)
    second = slot_crop(after, center)
    if first is None or second is None or first.shape != second.shape:
        return True
    diff = np.mean(np.abs(first.astype(np.float32) - second.astype(np.float32)))
    return float(diff) >= min_mean_diff


def transfer_visually_ok(
    before: MatLike,
    after: MatLike,
    source: Point,
    destination: Point,
) -> bool:
    """核对一次拖入空格：源格清空且目标格由空变有。不认点击本身。"""
    return (
        slot_occupied(before, source)
        and not slot_occupied(after, source)
        and not slot_occupied(before, destination)
        and slot_occupied(after, destination)
    )


def swap_visually_ok(
    before: MatLike,
    after: MatLike,
    source: Point,
    destination: Point,
) -> bool:
    """核对一次对换：两边拖前拖后都占用，且两边外观都变。"""
    return (
        slot_occupied(before, source)
        and slot_occupied(after, source)
        and slot_occupied(before, destination)
        and slot_occupied(after, destination)
        and slot_appearance_changed(before, after, source)
        and slot_appearance_changed(before, after, destination)
    )
