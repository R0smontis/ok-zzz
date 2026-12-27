"""识别贝果局内小地图上的追踪引导点。输入为 201×201 RGB 小地图。"""
from __future__ import annotations

import cv2
import numpy as np
from cv2.typing import MatLike

_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))


def _distance2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _adjacent(a, b):
    return 8 ** 2 <= _distance2(a, b) <= 16 ** 2


def _next_dot(current, points):
    candidates = [p for p in points if _adjacent(current, p)]
    if len(candidates) == 2 and _adjacent(*candidates):
        # 发夹弯的三个点相互都在一步内。先走只能通往另一候选的角点，
        # 避免抄近路后折回角点，丢掉后半段。
        for point in candidates:
            if not any(_adjacent(point, p) for p in points if p not in candidates):
                return point
    return min(candidates, key=lambda p: abs(_distance2(current, p) - 12.5 ** 2), default=None)


def tracking_path(rgb: MatLike) -> tuple[tuple[tuple[int, int], ...], MatLike | None]:
    """返回从角色向外的连续点（相对圆心）和追踪图标掩码。单个图标或散点不作路线。"""
    if rgb.shape != (201, 201, 3) or rgb.dtype != np.uint8:
        return (), None
    # 先筛除没有亮黄绿色的普通帧。手柄视野扇区内的点会偏黄。
    if cv2.countNonZero(cv2.inRange(rgb, (139, 192, 0), (227, 255, 84))) < 24:
        return (), None
    mask = cv2.inRange(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV), (30, 120, 154), (53, 255, 255))
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    points = []
    for (_, _, w, h, area), center in zip(stats[1:], centers[1:]):
        if not (3 <= w <= 8 and 3 <= h <= 8 and 9 <= area <= 40):
            continue
        x, y = round(float(center[0])) - 100, round(float(center[1])) - 100
        if 10 ** 2 <= x*x + y*y <= 86 ** 2:
            points.append((x, y))
    if not 3 <= len(points) <= 30:
        return (), None
    # 实帧点距约 12.5px。只沿相邻点连接，避免跳到折返路的另一侧。
    current = min(points, key=lambda p: p[0]**2 + p[1]**2)
    if current[0]**2 + current[1]**2 > 34**2:
        return (), None
    path = []
    while current:
        points.remove(current)
        path.append(current)
        current = _next_dot(current, points)
    if len(path) < 3:
        return (), None
    overlay = cv2.dilate(mask, _KERNEL)
    cv2.circle(overlay, (100, 100), 16, 255, -1)
    return tuple(path), overlay
