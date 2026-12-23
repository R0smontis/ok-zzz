# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/keycard_pack.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""邦邦卡包（3.4）的画面几何与读数解析。

卡包在备战仓库、结算仓库左下角的钥匙按钮里打开，按地图分页汇总全部门禁卡的持有张数，
张数包含仓库与安全箱里的卡。坐标取自 1920×1080 实机截图，截图见 docs/materials/keycard/keycard_pack_blackwater.webp。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import cv2
import numpy as np
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.utils import str_utils

from .template import load_template

if TYPE_CHECKING:
    from cv2.typing import MatLike

FILTER_ALL_POS: Point = Point(1100, 50)
"""仓库网格上方类型筛选的「全部」。"""
PACK_BUTTON_POS: Point = Point(116, 1025)
"""仓库页左下角的钥匙按钮，点它打开卡包。"""
PACK_CLOSE_POS: Point = Point(1525, 237)
"""卡包右上角的关闭按钮。"""
MAP_TAB_POS: dict[str, Point] = {
    '城郊幻境': Point(488, 481),
    '雅努斯幻境': Point(488, 553),
    '黑水基地': Point(488, 625),
}
"""卡包左栏的地图页签中心。"""
CELL_XS: tuple[int, ...] = (720, 846, 972, 1099)
"""卡包每页卡格 4 列的格心横坐标。"""
CELL_YS: tuple[int, ...] = (468, 618)
"""卡包每页卡格 2 行的图标中心纵坐标；每页最多 8 格（黑水基地正好 8 格）。"""
CELL_COUNT: int = len(CELL_XS) * len(CELL_YS)
DETAIL_TITLE_RECT: Rect = Rect(1200, 400, 1440, 445)
"""点中卡格后，右侧详情的卡名；右边是卡面图标，不进范围。"""
_COUNT_HALF_WIDTH: int = 45
_COUNT_TOP: int = 48
_COUNT_BOTTOM: int = 80
_TEMPLATE_SIZE: int = 75
_SEARCH_MARGIN: int = 15
_LETTER_RECT: Rect = Rect(12, 8, 44, 35)
_MATCH_MIN: float = 0.90
_MATCH_LEAD: float = 0.08


def cell_center(index: int) -> Point:
    """第 ``index`` 个卡格（从左到右、从上到下，从 0 起）的图标中心。"""
    if not 0 <= index < CELL_COUNT:
        raise ValueError(f'卡格序号超出范围：{index}')
    return Point(CELL_XS[index % len(CELL_XS)], CELL_YS[index // len(CELL_XS)])


def count_rect(index: int) -> Rect:
    """第 ``index`` 个卡格下方的持有张数文字区域。"""
    center = cell_center(index)
    return Rect(center.x - _COUNT_HALF_WIDTH, center.y + _COUNT_TOP,
                center.x + _COUNT_HALF_WIDTH, center.y + _COUNT_BOTTOM)


def match_pack_card(screen: MatLike | None, room_id: str) -> int | None:
    """在已核对地图的卡包截图中找目标卡格，分数不够或候选接近时返回 None。"""
    if screen is None or screen.shape != (1080, 1920, 3):
        return None
    loaded = load_template(f'pack_keycard_{room_id}') or load_template(f'keycard_{room_id}')
    if loaded is None or loaded[0].shape != (_TEMPLATE_SIZE, _TEMPLATE_SIZE, 3):
        return None
    raw = loaded[0]
    letter = _LETTER_RECT
    letter_template = raw[letter.y1:letter.y2, letter.x1:letter.x2]
    scores: list[tuple[float, int]] = []
    for index in range(CELL_COUNT):
        center = cell_center(index)
        margin = _SEARCH_MARGIN
        x = center.x - _TEMPLATE_SIZE // 2 - margin
        y = center.y - _TEMPLATE_SIZE // 2 - margin
        side = _TEMPLATE_SIZE + 2 * margin
        region = screen[y:y + side, x:x + side]
        whole_scores = cv2.matchTemplate(region, raw, cv2.TM_CCOEFF_NORMED)
        letter_region = region[letter.y1:letter.y2 + 2 * margin,
                               letter.x1:letter.x2 + 2 * margin]
        letter_scores = cv2.matchTemplate(letter_region, letter_template, cv2.TM_CCOEFF_NORMED)
        # 同一位移下，整图与字母都要匹配。只取整图容易混淆同图案的卡。
        scores.append((float(np.minimum(whole_scores, letter_scores).max()), index))
    scores.sort(reverse=True)
    best, best_index = scores[0]
    if best >= _MATCH_MIN and best - scores[1][0] >= _MATCH_LEAD:
        return best_index
    return None


def _highlight_mask(region: MatLike) -> MatLike:
    """高亮随输入状态在黄和黄绿之间变化。"""
    hsv = cv2.cvtColor(region, cv2.COLOR_RGB2HSV)
    return cv2.inRange(hsv, (21, 120, 145), (42, 255, 255))


def selected_pack_map(screen: MatLike | None) -> str | None:
    """读卡包左栏唯一的高亮地图页签。"""
    if screen is None or screen.shape != (1080, 1920, 3):
        return None
    selected: list[str] = []
    for name, point in MAP_TAB_POS.items():
        # 只测页签左侧底色，避开中央文字。
        mask = _highlight_mask(screen[point.y - 8:point.y + 8, 370:393])
        if cv2.countNonZero(mask) / mask.size >= 0.8:
            selected.append(name)
    return selected[0] if len(selected) == 1 else None


def selected_pack_cell(screen: MatLike | None) -> int | None:
    """读卡包唯一的高亮卡格，上下边框都须连续点亮。"""
    if screen is None or screen.shape != (1080, 1920, 3):
        return None
    selected: list[int] = []
    for index in range(CELL_COUNT):
        point = cell_center(index)
        left, right = point.x - 35, point.x + 35
        top = _highlight_mask(screen[point.y - 64:point.y - 53, left:right])
        bottom = _highlight_mask(screen[point.y + 73:point.y + 86, left:right])
        if (np.count_nonzero(np.count_nonzero(top, axis=1) >= 50) >= 2
                and np.count_nonzero(np.count_nonzero(bottom, axis=1) >= 50) >= 2):
            selected.append(index)
    return selected[0] if len(selected) == 1 else None


def parse_pack_count(text: str) -> int | None:
    """从卡格下方的文字读出持有张数；空格显示「EMPTY」、读不到数字时返回 None。"""
    match = re.fullmatch(r'\D*?(\d{1,3})\D*', text.replace(' ', ''))
    if match is None or 'EMPTY' in text.upper():
        return None
    return int(match.group(1))


def title_matches(title: str, name: str) -> bool:
    """详情里的卡名与房间名一致：允许 OCR 错漏一个字，不允许多出别的房间名。"""
    compact = ''.join(title.split())
    if not compact:
        return False
    common = str_utils.longest_common_subsequence_length(name, compact)
    return common >= len(name) - 1 and len(compact) <= len(name) + 2
