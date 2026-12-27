# -*- coding: utf-8 -*-
"""导航层共用小工具：OCR 读取、文本归一化、有界计数、遮罩与切片。

每个 navigation 模块都在重复同一套循环：读当前帧 → 归一化 OCR 文本 → 核验唯一焦点 →
按一次手柄键 → 用各自的计数器设上限。这里把其中逐字重复的部分收成一处，
各模块的公开函数与返回语义保持不变（移植代码与测试都从原模块导入）。
"""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from onedragon.utils import cv2_utils, os_utils


WHOLE_SCREEN = Rect(0, 0, 1920, 1080)
MAP_CURSOR = (695, 540)

# 各模块的 OCR 误读修正表（与迁移前逐文件写法一一对应）。
OCR_FIXES = {
    'hdd': (('·', ''),),
    'hollow': (('枯菱', '枯萎'), ('廈', '厦'), ('・', '-'), ('·', '-')),
    'hollow_events': (('【', '['), ('】', ']')),
    'map': (('「', ''), ('」', '')),
    # 2026-11-01: OCR read 「儲蓄电量×24」 on the quick-use page and the restore stopped.
    'restore_charge': (('儲', '储'), ('電', '电'), ('兌', '兑'), ('換', '换'), ('數', '数'),
                       ('確', '确'), ('認', '认'), ('復', '复'), ('費', '费')),
}


def norm_text(value, module=None, fixes=()):
    """去空格并按模块修正 OCR 误读；调用方各自补充 strip 等额外处理。"""
    text = str(value).replace(' ', '')
    for old, new in (OCR_FIXES[module] if module else fixes):
        text = text.replace(old, new)
    return text


def ocr_rows(op, screen, rect=None, **kwargs):
    """当前帧的 OCR 行；未知画面时读取器可能返回 None，统一成列表。"""
    rows = op.ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=WHOLE_SCREEN if rect is None else rect, **kwargs)
    return rows if isinstance(rows, (list, tuple)) else []


def mission_completed(ctx, screen):
    """手柄结算页同时核对左上角标题和右下角完成键，避开旁边的规则说明。"""
    def labels(rect):
        rows = ctx.ocr_service.get_ocr_result_list(image=screen, rect=rect)
        return [norm_text(r.data) for r in rows] if isinstance(rows, (list, tuple)) else []

    header = ''.join(labels(Rect(25, 15, 560, 108)))
    return 'MISSIONCOMPLETE' in header.upper() and '完成' in labels(Rect(1720, 970, 1915, 1056))


def bump(op, name, limit):
    """流程内计数器：超过 `limit` 后返回 True（调用方据此报失败）。"""
    value = op.__dict__.get(name, 0) + 1
    op.__dict__[name] = value
    return value > limit


def cjk_count(text):
    return sum('一' <= c <= '鿿' for c in str(text))


def has_cjk(row, minimum=2):
    return cjk_count(getattr(row, 'data', '')) >= minimum


def in_rect(point, rect):
    return rect.x1 <= point.x < rect.x2 and rect.y1 <= point.y < rect.y2


@lru_cache(maxsize=8)
def controller_template(group, name):
    path = Path(os_utils.get_resource_path('assets', 'template', group, name, 'raw.png'))
    if not path.exists():
        path = Path(__file__).resolve().parents[2] / 'assets/template' / group / name / 'raw.png'
    return cv2_utils.read_image(str(path))


def xbox_green_pixels(screen, x, y):
    """计数暗色手柄键位内的绿色笔画，避免将明亮底图当成按键。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3):
        return None
    patch = screen[y-11:y+12, x-12:x+11].astype(np.int16)
    if patch.shape != (23, 23, 3) or np.count_nonzero(patch.max(axis=2) < 60) < 240:
        return None
    r, g, b = np.moveaxis(patch, 2, 0)
    return np.count_nonzero((g > 90) & (g - r > 45) & (g - b > 22))


def xbox_interact_ready(screen):
    """街区接近柜台时，绿色 A 会从移动键下方移至交互键下方。"""
    interact, move = xbox_green_pixels(screen, 1455, 1034), xbox_green_pixels(screen, 1565, 1034)
    return interact is not None and move is not None and 95 <= interact <= 215 and move < 25


def xbox_a_positions(screen, rect, *, dialogue=False, large=False):
    template = controller_template('hollow', 'dialog_continue_a')
    part = screen[rect.y1:rect.y2, rect.x1:rect.x2]
    if template is None or part.shape[0] < template.shape[0] or part.shape[1] < template.shape[1]:
        return []
    if large:
        # HDD 的横幅对白使用放大一档的继续键，去掉会透出底图的图标外圈。
        template = cv2.resize(template, (50, 51))[5:-5, 5:-5]
    elif dialogue:
        # 台词框背景会透过图标的四角，4K 缩放也会使字母边缘变软。
        template = cv2.GaussianBlur(template, (5, 5), .75)[3:-3, 3:-3]
    scores = cv2.matchTemplate(part, template, cv2.TM_SQDIFF_NORMED)
    positions = []
    for _ in range(4):
        score, _, (x, y), _ = cv2.minMaxLoc(scores)
        if score > .08:
            break
        positions.append((rect.x1 + x + template.shape[1] // 2, rect.y1 + y + template.shape[0] // 2))
        scores[max(0, y - 25):y + 26, max(0, x - 25):x + 26] = 1
    return positions


def focus_mask(part):
    """手柄焦点填充：在黄色(≈247,219,0)与黄绿(≈152,190,0)之间脉动。"""
    if part.size and part.dtype == np.uint8 and part.ndim == 3 and part.shape[2] == 3:
        return cv2.inRange(part, (121, 151, 0), (255, 255, 99)) != 0
    return (part[:, :, 0] > 120) & (part[:, :, 1] > 150) & (part[:, :, 2] < 100)


def lit(mask, x0, x1, y0, y1, minimum):
    """窗口（越界部分按边界收缩）内遮罩均值是否高于 `minimum`。"""
    part = mask[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    return bool(part.size) and float(np.mean(part)) > minimum


def slice_bounds(limit, start, end):
    """取正的切片边界；负值会从另一侧回卷，必须截断。"""
    limit = int(limit)
    return max(0, min(int(start), limit)), max(0, min(int(end), limit))


def outlined(mask, y0, y1, x0, x1, minimum=.4):
    """地图格子/点位的外框：窗口内遮罩均值是否高于阈值（默认 .4）。"""
    return lit(mask, x0, x1, y0, y1, minimum)
