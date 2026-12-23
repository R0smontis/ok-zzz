# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/vision/energy_barrier.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""能量屏障识别。

黑水基地部分门口每局随机出现青色能量屏障，角色顶在门前走不动，也不能交互。
屏障在画面中央是一大团高饱和的青色光效，按这团颜色在画面中央的占比判定。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from cv2.typing import MatLike

BARRIER_RECT: tuple[int, int, int, int] = (560, 80, 1360, 720)
"""1080p 下的取样矩形 (x1, y1, x2, y2)：角色前方的画面中央，避开左上任务栏和右上小地图。"""

_HUE_RANGE: tuple[int, int] = (80, 98)
"""青色色相范围（OpenCV 0–179）。黑水基地的蓝色墙面色相在 100 以上，不落进来。"""

_SATURATION_MIN: int = 90
_VALUE_MIN: int = 140

BARRIER_RATIO_MIN: float = 0.06
"""判为屏障的青色像素占比下限。

黑水实机录像中，55 个受阻时刻里屏障挡路的 40 个最低 0.091，墙角、楼梯、控制台等
其余 15 个最高 0.011。不在受阻时，青色全息标牌约 0.048，容器面板的蓝色物品框可到 0.17，
所以只在黑水基地、且已经判受阻时才用这项识别。
"""


def barrier_ratio(frame: MatLike) -> float:
    """画面中央青色光效像素的占比。

    Args:
        frame: RGB 截图；非 1080p 时按比例换算取样矩形。

    Returns:
        0–1 的占比。
    """
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = BARRIER_RECT
    sx, sy = width / 1920, height / 1080
    region = frame[int(y1 * sy):int(y2 * sy), int(x1 * sx):int(x2 * sx)]
    if region.size == 0:
        return 0.0
    hsv = cv2.cvtColor(region, cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    mask = (
        (hue >= _HUE_RANGE[0]) & (hue <= _HUE_RANGE[1])
        & (saturation >= _SATURATION_MIN) & (value >= _VALUE_MIN)
    )
    return float(np.count_nonzero(mask)) / mask.size


def has_energy_barrier(frame: MatLike) -> bool:
    """画面中央是否有能量屏障。只在角色已经走不动时调用，见 ``BARRIER_RATIO_MIN``。"""
    return barrier_ratio(frame) >= BARRIER_RATIO_MIN
