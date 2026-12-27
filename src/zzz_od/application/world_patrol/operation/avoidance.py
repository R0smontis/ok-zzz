"""Find a short alternate corridor around a verified temporary road barrier."""
import heapq
import math

import cv2
import numpy as np

from onedragon.base.geometry.point import Point


def has_thorns(screen, *, wide=False) -> bool:
    """正常行进只判断前方。绕行已经失败时，允许用两侧藤蔓补充失败原因。"""
    if (not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3)
            or screen.dtype != np.uint8):
        return False
    upper = screen[130:756:2, 120:1780:2] if wide else screen[170:650:2, 490:1430:2]
    red = cv2.inRange(cv2.cvtColor(upper, cv2.COLOR_RGB2HSV), (156, 125, 150), (177, 255, 255))
    pixels, width = (7500, 330) if wide else (5000, 235)
    return (cv2.countNonZero(red) > pixels
            and np.count_nonzero((red != 0).sum(axis=0) > 2) > width)


def alternate_corridor(road, start: Point, target: Point) -> list[Point]:
    """Mask a blocked entrance and return intermediate points on the same floor."""
    dx, dy = target.x - start.x, target.y - start.y
    length = math.hypot(dx, dy)
    if not 10 <= length <= 24 or not isinstance(road, np.ndarray) or road.ndim != 2:
        return []
    if not (0 <= start.x < road.shape[1] and 0 <= start.y < road.shape[0]):
        return []
    # Only explore the block around the current intersection.
    x0, y0 = max(0, start.x - 245), max(0, start.y - 245)
    mask = (road[y0:start.y+246, x0:start.x+246] > 127).astype('uint8')
    h, w = mask.shape
    a, b = (start.x - x0, start.y - y0), (target.x - x0, target.y - y0)
    if not all(0 <= x < w and 0 <= y < h and mask[y, x] for x, y in (a, b)):
        return []
    # The wall lies immediately ahead, across the narrow passage.
    if abs(dx) < abs(dy):
        ends = [(a[0] + s, a[1] + (5 if dy > 0 else -5)) for s in (-45, 45)]
    else:
        ends = [(a[0] + (5 if dx > 0 else -5), a[1] + s) for s in (-45, 45)]
    cv2.line(mask, ends[0], ends[1], 0, 2)
    clearance = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
    step = 3
    directions = [(i, j, math.hypot(i, j)) for i in (-step, 0, step) for j in (-step, 0, step) if i or j]
    costs, previous = {a: 0.}, {}
    queue = [(length, 0., a)]
    while queue and len(previous) < 18000:
        _, cost, p = heapq.heappop(queue)
        if cost > costs[p]:
            continue
        if math.dist(p, b) < 4:
            break
        for i, j, d in directions:
            x, y = p[0] + i, p[1] + j
            if not (0 <= x < w and 0 <= y < h) or clearance[y, x] < 3:
                continue
            price = cost + d * (1 + 3 / min(float(clearance[y, x]), 12))
            r = x, y
            if price > 850 or costs.get(r, math.inf) <= price:
                continue
            previous[r], costs[r] = p, price
            heapq.heappush(queue, (price + math.dist(r, b), price, r))
    else:
        return []
    trace = [b]
    while p != a:
        trace.append(p)
        p = previous[p]
    if len(trace) < 33:
        return []
    # Collapse straight segments, keeping corners clear of walls.
    trace.append(a)
    result = []
    while len(trace) > 1:
        x, y = trace.pop()
        for i in range(max(0, len(trace) - 20), len(trace)):
            tx, ty = trace[i]
            n = int(math.hypot(tx-x, ty-y)) + 1
            yy = np.rint(np.linspace(y, ty, n)).astype(int)
            xx = np.rint(np.linspace(x, tx, n)).astype(int)
            if np.min(clearance[yy, xx]) >= 3:
                break
        else:
            return []
        if i:
            result.append(Point(tx+x0, ty+y0))
        del trace[i+1:]
    return result if len(result) <= 16 and any(math.hypot(p.x - start.x, p.y - start.y) > 60 for p in result) else []
