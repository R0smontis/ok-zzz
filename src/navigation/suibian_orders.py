"""饮茶仙的定期采办订单。只核对随便观货品，不提交邻里心愿。"""
import re
from dataclasses import dataclass

from onedragon.base.geometry.rectangle import Rect
from src.navigation.common import focus_mask, in_rect, lit, norm_text


def _unique(rows, rect, pattern):
    found = [m for r in rows if in_rect(r.center, rect) and (m := re.fullmatch(pattern, norm_text(r.data)))]
    return found[0] if len(found) == 1 else None


def period_progress(rows):
    if not (_unique(rows, Rect(1555, 90, 1835, 185), '定期采办')
            and _unique(rows, Rect(800, 185, 1180, 260), '周期内百通宝获取上限')
            and not any(185 < r.center.y < 260 and '邻里心愿' in norm_text(r.data) for r in rows)):
        return None
    match = _unique(rows, Rect(1430, 190, 1650, 260), r'(\d+)/(\d+)')
    if match and int(match[1]) <= int(match[2]) and int(match[2]) > 0:
        return int(match[1]), int(match[2])
    return None


@dataclass(frozen=True)
class PeriodOrder:
    name: str
    materials: tuple[tuple[int, int], ...]
    reward: int
    progress: tuple[int, int]

    @property
    def sufficient(self):
        return all(have > need for have, need in self.materials)


def read_period_order(rows, screen, *, gamepad):
    progress = period_progress(rows)
    if progress is None or not _unique(rows, Rect(790, 320, 1150, 370), '.*订单[-－]随便观货品.*'):
        return None
    title = _unique(rows, Rect(785, 265, 1150, 320), r'[^一-鿿]*([一-鿿]{2,})')
    if not title or not _unique(rows, Rect(800, 505, 1140, 565), '订单材料'):
        return None
    # 切换委托时右侧光标和左侧详情会先后更新，只读同名且唯一的卡片。
    # 订单前的绿色感叹号在实帧中会被读成“0”“日”或标点。
    cards = [r for r in rows if in_rect(r.center, Rect(1310, 270, 1660, 710))
             and re.fullmatch(r'[^一-鿿]*日?' + title[1], norm_text(r.data))]
    if len(cards) != 1:
        return None
    y = cards[0].center.y
    if gamepad:
        mask = focus_mask(screen)
        if not (lit(mask, 1188, 1200, y, y + 85, .25) and lit(mask, 1788, 1801, y, y + 85, .25)):
            return None
    goods = _unique(rows, Rect(1320, y + 20, 1755, y + 85), r'.*随便观货品[\]】 ]?([一-鿿、,，]+)')
    reward = _unique(rows, Rect(1660, y - 20, 1790, y + 20), r'②?[xX×](\d+)')
    if not goods or not reward or int(reward[1]) <= 0:
        return None
    names = re.split('[、,，]', goods[1])
    if not 1 <= len(names) <= 3 or any(len(name) < 2 for name in names):
        return None
    costs = []
    for idx, cy in enumerate((590, 644, 698)):
        parts = [norm_text(r.data) for r in rows if in_rect(r.center, Rect(854, cy - 24, 1145, cy + 24))]
        if idx >= len(names):
            if parts not in ([], ['EMPTY']):
                return None
            continue
        match = re.fullmatch(r'(\d+)/(\d+)', parts[0]) if len(parts) == 1 else None
        if not match or int(match[2]) <= 0:
            return None
        costs.append((int(match[1]), int(match[2])))
    return PeriodOrder(title[1], tuple(costs), int(reward[1]), progress)


def period_submit_button(rows, screen, *, gamepad):
    """付费刷新、追踪和提交是三个独立动作。仅操作亮起的提交按钮。"""
    labels = [r for r in rows if in_rect(r.center, Rect(1450, 930, 1705, 1005))
              and norm_text(r.data) == '提交']
    if len(labels) != 1:
        return None
    part = screen[945:992, 1480:1680]
    if not part.size or ((part[:, :, 0] > 200) & (part[:, :, 2] < 135)).mean() < .55:
        return None
    if not gamepad:
        return labels[0].center
    # 只接受提交按钮内的 X。OCR 常漏掉小图标，额外检查蓝色 X 和黑色圆底。
    if _unique(rows, Rect(1436, 938, 1505, 1000), 'X'):
        return 'x'
    icon = screen[954:986, 1447:1481]
    blue = (icon[:, :, 0] < 80) & (icon[:, :, 1] > 105) & (icon[:, :, 2] > 160)
    if blue.sum() > 40 and (icon.max(axis=2) < 65).sum() > 270:
        return 'x'
    return None


def free_refresh_button(rows):
    free = [r for r in rows if in_rect(r.center, Rect(830, 930, 1110, 1005))
            and re.fullmatch(r'(免费刷新|刷新免费)([1-9]\d*/[1-9]\d*)?', norm_text(r.data))]
    if len(free) != 1 or any(in_rect(r.center, Rect(845, 880, 1100, 936)) and re.search(r'\d', str(r.data))
                             for r in rows):
        return None
    return free[0].center
