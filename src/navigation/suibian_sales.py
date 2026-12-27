"""售卖铺只上架空货架，不替换已有货品和邦掌柜。"""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from src.navigation.common import controller_template, focus_mask, in_rect, lit, norm_text


SHELF_X = (446, 788, 1130, 1472)


def pickup_button_visible(screen):
    """RS 和拾遗紧贴时 OCR 容易合并或漏读，核对整组按键与文字。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3) or screen.dtype != np.uint8:
        return False
    template = controller_template('suibian', 'sales_pickup')
    if template is None or template.shape != (23, 87, 3):
        return False
    score = cv2.matchTemplate(screen[1019:1059, 1764:1871], template, cv2.TM_CCOEFF_NORMED)
    return bool(score.max() >= .89)


@dataclass(frozen=True)
class SaleOffer:
    shelf: int
    name: str
    stock: int
    base_rate: int
    rate: int
    duration: str


def _single(rows, rect):
    candidates = [r for r in rows if in_rect(r.center, rect)]
    return candidates[0] if len(candidates) == 1 else None


def _read(rows, rect, pattern):
    row = _single(rows, rect)
    return re.fullmatch(pattern, norm_text(row.data)) if row else None


def shelf_number(rows):
    title = _read(rows, Rect(155, 10, 465, 90), r'([1-4])号货架')
    return int(title[1]) if title else None


def empty_shelves(rows):
    shelves = {}
    for idx, x in enumerate(SHELF_X, 1):
        button = _single(rows, Rect(x - 110, 958, x + 110, 1015))
        if not button or norm_text(button.data) != '开始售卖':
            continue
        if any(abs(r.center.x - x) < 110 and 900 < r.center.y < 958 for r in rows):
            continue
        shelves[idx] = button
    return shelves


def sale_started(rows, offer):
    x = SHELF_X[offer.shelf - 1]
    timer = _read(rows, Rect(x - 110, 905, x + 110, 955), r'(\d+[天时分秒])+')
    rate = _read(rows, Rect(x - 110, 963, x + 110, 1015), r'(\d+)/[hH]')
    # 邦掌柜没电时，预览有邦布加成，实际营业效率为货品基础值。
    return bool(timer and rate and int(rate[1]) in (offer.base_rate, offer.rate))


def sale_start_button(rows):
    button = _single(rows, Rect(1420, 928, 1700, 1005))
    return button if button and norm_text(button.data) == '开始售卖' else None


def read_sale_offer(rows, screen, expected_shelf, *, gamepad):
    """货架号、左右商品、库存、效率与预计时长必须同时可读。"""
    if not expected_shelf or shelf_number(rows) != expected_shelf or not sale_start_button(rows):
        return None
    if any(norm_text(r.data) in ('取消售卖', '调整计划', '确认', '确认派驻', f'货架{expected_shelf}')
           for r in rows):
        return None
    name = _read(rows, Rect(1420, 230, 1800, 293), r'[一-鿿]{2,}')
    stock = _read(rows, Rect(1300, 753, 1700, 843), r'库存(\d+)')
    duration = _read(rows, Rect(1300, 865, 1700, 930), r'预计售卖((?:\d+[天时分秒])+)')
    base = _read(rows, Rect(1390, 600, 1560, 647), r'(\d+)/[hH]')
    total = _read(rows, Rect(1575, 650, 1810, 730), r'(\d+)/[hH]')
    if not all((name, stock, duration, base, total)) or not int(stock[1]) or not int(base[1]):
        return None
    labels = [r for r in rows if in_rect(r.center, Rect(320, 300, 785, 820)) and norm_text(r.data) == name[0]]
    if len(labels) != 1:
        return None
    y = labels[0].center.y
    if any(abs(r.center.y - y) < 35 and 940 < r.center.x < 1160 and '货架' in norm_text(r.data) for r in rows):
        return None
    left_stock = _read(rows, Rect(120, y + 85, 310, y + 135), r'库存(\d+)')
    left_rate = _read(rows, Rect(545, y + 52, 765, y + 103), r'(\d+)/[hH]')
    if (not left_stock or left_stock[1] != stock[1] or not left_rate or left_rate[1] != total[1]
            or int(base[1]) > int(total[1])):
        return None
    if gamepad:
        mask = focus_mask(screen)
        if not (lit(mask, 92, 104, y + 10, y + 130, .4) and lit(mask, 1140, 1152, y + 10, y + 130, .4)):
            return None
    return SaleOffer(expected_shelf, name[0], int(stock[1]), int(base[1]), int(total[1]), duration[1])
