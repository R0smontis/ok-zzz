"""Passive enemy evidence in a normalized 1920x1080 RGB frame.

The attack button alone is also present while exploring. Require an
enemy health panel or the chain-attack UI before handing over input. An orange
circle alone can be a Bangboo, scenery, or an objective marker.
"""
import cv2
import math
import numpy as np
from functools import lru_cache
import os

from onedragon.base.matcher.match_result import MatchResult
from src.desktop.preview_matches import match_session, record_match

_KERNEL_1X3 = np.ones((1, 3), np.uint8)
_KERNEL_1X7 = np.ones((1, 7), np.uint8)
_KERNEL_1X13 = np.ones((1, 13), np.uint8)
_KERNEL_3X3 = np.ones((3, 3), np.uint8)
_KERNEL_5X5 = np.ones((5, 5), np.uint8)
_PANEL_KERNELS = {3: _KERNEL_1X3, 7: _KERNEL_1X7}
# 方向箭头外围条带（含 >=80px 连通笔画余量），跳过画面中央和右上角目标框以减少像素转换
_ARROW_BANDS = (
    (0, 160, 440, 880),       # 左侧
    (1480, 300, 1920, 880),   # 右侧（排除 cx > 1550 且 cy < 360 的目标框）
    (240, 690, 1680, 880),    # 底部
)


def _imread_bgr(path: str):
    """支持非 ASCII 路径的 BGR 读图（保持与 cv2.imread 相同的通道顺序）。"""
    if not path:
        return None
    try:
        data = np.fromfile(path, dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except (OSError, ValueError, cv2.error):
        return None


def align_combat_hud(screen, source_size, regions=None):
    """Restore reference geometry in the edge HUD crops used by battle recognizers."""
    from src.runtime.frame_geometry import FrameGeometry

    height, width = screen.shape[:2]
    geometry = FrameGeometry(*source_size, width, height)
    sx, sy = geometry.ui_scale
    if sx == sy == 1 or (width, height) != (1920, 1080):
        return screen

    aligned = screen.copy()
    # Party portraits and boss health are anchored to the top corners. Skill
    # buttons and their gauges are anchored to the lower right corner.
    if regions is None:
        regions = ((0, 0, 980, 135, 0, 0),
                   (1048, 0, 872, 110, width - 1, 0),
                   (1340, 755, 580, 325, width - 1, height - 1))
    for x, y, w, h, ax, ay in regions:
        source_x, source_y = geometry.ui_point(x, y, anchor=(ax, ay))
        matrix = np.array([[sx, 0, source_x], [0, sy, source_y]], dtype=np.float32)
        cv2.warpAffine(screen, matrix, (w, h), dst=aligned[y:y+h, x:x+w],
                       flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    return aligned


@lru_cache(maxsize=1)
def _defeated_agent_template():
    from onedragon.utils import os_utils
    image = _imread_bgr(os_utils.get_path_under_work_dir('assets', 'template', 'battle', 'agent_dead', 'raw.png'))
    return None if image is None else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def both_teammates_defeated(screen):
    """三人队两个后场位置同时出现 404 ERROR，低血量和单人阵亡仍可切换。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3):
        return False
    for x in (830, 648):
        # 正常血条/能量条直接排除，避免在常规战斗逐帧跑模板。
        if screen[48:82, x+8:x+90].max() > 100:
            return False
        template = _defeated_agent_template()
        if template is None:
            return False
        panel = cv2.cvtColor(screen[40:87, x:x+100], cv2.COLOR_RGB2GRAY)
        if cv2.matchTemplate(panel, template, cv2.TM_CCOEFF_NORMED).max() < .78:
            return False
    return True


@lru_cache(maxsize=1)
def _health_shapes():
    """Color-free left edge of the L-shaped health/daze panel (no badge)."""
    from onedragon.utils import os_utils
    image = _imread_bgr(os_utils.get_path_under_work_dir('assets', 'template', 'target_state',
                                                         'enemy_health_panel_shape', 'raw.png'))
    if image is None:
        return []
    outline = (image.max(axis=2) < 55).astype(np.float32)
    empty = outline.copy()
    # Empty daze is grey, filled daze is bright. Both share the same outline.
    empty[14:23, 25:] = np.where(empty[14:23, 25:] > 0, 1, 0.65)
    empty_health = outline.copy()
    empty_health[5:20, 4:25] = np.where(empty_health[5:20, 4:25] > 0, 1, .55)
    patterns = [outline, empty, empty_health]
    empty_image = _imread_bgr(os_utils.get_path_under_work_dir('assets', 'template', 'target_state',
                                                               'enemy_health_panel_shape', 'empty.png'))
    if empty_image is not None:
        empty_hsv = cv2.cvtColor(empty_image, cv2.COLOR_BGR2HSV)
        pattern = (empty_hsv[:, :, 2] < 55).astype(np.float32)
        grey = (empty_hsv[:, :, 1] < 85) & (empty_hsv[:, :, 2] >= 55)
        pattern[grey] = .6
        patterns.append(pattern)
        # Partly depleted health has a short bright fill followed by grey.
        # Preserve the outline while varying only the fill, never the badge.
        for fill_width in (10, 16, 22):
            partial = pattern.copy()
            fill = partial[5:20, 4:fill_width]
            fill[fill == .6] = 0
            patterns.append(partial)
    return _prepare_health_shapes(
        (scale, cv2.resize(pattern, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_LINEAR if scale < 1 else cv2.INTER_NEAREST))
        for pattern in patterns
        for scale in (.45, .5, .55, .6, .65, .7, .75, .8, .85, .9, .95, 1, 1.05, 1.1, 1.2)
    )


def _prepare_health_shapes(shapes):
    # Only equal geometry shares a search window. Store the cosine between
    # the first template (anchor) and each variant after centering.
    anchors = {}
    prepared = []
    for scale, template in shapes:
        key = (scale, template.shape)
        centered = template.astype(np.float64) - template.mean(dtype=np.float64)
        norm = np.linalg.norm(centered)
        if not norm:
            prepared.append((scale, template, None, None))
            continue
        centered /= norm
        anchor = anchors.get(key)
        if anchor is None:
            anchors[key] = centered
            similarity = None
        else:
            similarity = float(np.sum(centered * anchor))
        prepared.append((scale, template, key, similarity))
    return prepared


@lru_cache(maxsize=512)
def _minimum_anchor_score(similarity, threshold):
    # TM_CCOEFF_NORMED is the cosine of the angle between centered windows.
    # A match for B implies angle(X,A) <= acos(threshold) + angle(A,B).
    if similarity is None:
        return None
    if not (0 <= similarity <= 1 and 0 < threshold <= 1):
        return -1.
    # Keep slack for OpenCV's float32 correlation on low-contrast patches.
    return math.cos(math.acos(threshold) + math.acos(similarity)) - .05


@lru_cache(maxsize=1)
def _filled_health_shapes():
    """A filled daze row uses lighter borders; retain only luminance geometry."""
    from onedragon.utils import os_utils
    image = _imread_bgr(os_utils.get_path_under_work_dir('assets', 'template', 'target_state',
                                                         'enemy_health_panel_shape', 'filled.png'))
    if image is None:
        return []
    pattern = (255-image.max(axis=2)).astype(np.float32)/255
    return [(scale, cv2.resize(pattern, None, fx=scale, fy=scale,
                              interpolation=cv2.INTER_LINEAR if scale < 1 else cv2.INTER_NEAREST))
            for scale in (.45,.5,.55,.6,.65,.7,.75,.8,.85,.9,.95,1,1.05,1.1,1.2)]


def _bars(mask, min_width, max_height):
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    result = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w >= min_width and 2 <= h <= max_height and w / h >= 6:
            if cv2.countNonZero(mask[y:y+h, x:x+w]) / (w*h) >= 0.65:
                result.append((x, y, w, h))
    return result


def has_target_reticle(screen):
    # Lock marker uses the existing pipeline's ROI/geometry. Keep the thin
    # anti-aliased ring: erosion can erase it or merge it into bright effects.
    hsv = cv2.cvtColor(screen[274:852, 432:1490], cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, (10, 80, 100), (35, 255, 255))
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return False
    # Only holes inside another contour can be the center of a lock ring.
    for index in np.flatnonzero(hierarchy[0, :, 3] >= 0):
        contour = contours[index]
        area = cv2.contourArea(contour)
        if not 60 <= area <= 1200:
            continue
        _, _, w, h = cv2.boundingRect(contour)
        if 0.8 <= w / max(h, 1) <= 1.2:
            hull = cv2.convexHull(contour)
            hull_area = cv2.contourArea(hull)
            perimeter = cv2.arcLength(hull, True)
            if (perimeter and area / max(hull_area, 1) >= 0.55
                    and 4*math.pi*hull_area / (perimeter*perimeter) >= 0.88):
                return True
    return False


def find_boss_health_bar(screen):
    """右上角首领血条。部分关卡的生命槽和右侧竖直段连成一个轮廓。"""
    if screen is None or screen.shape[:2] != (1080, 1920):
        return None
    boss = screen[25:100, 1050:1888]
    hsv = cv2.cvtColor(boss, cv2.COLOR_RGB2HSV)
    green = cv2.inRange(hsv, (35, 90, 90), (90, 255, 255))
    # 旧都列车的末端下沿比主槽低 17 像素。用两条黑色分隔线和主槽
    # 交叉核验。残血时主槽大部分为灰色，末端仍保留绿色。
    # 矩阵行动的首领残血时只剩最右侧的窄条，必须同时看到下方的失衡槽。
    solid_end = cv2.countNonZero(green[29:52, 610:645]) >= 23 * 35 * .85
    narrow_end = (cv2.countNonZero(green[29:52, 625:651]) >= 23 * 26 * .50
                  and np.mean(np.max(boss[44:52, 523:572], axis=2) > 135) >= .85)
    if solid_end or narrow_end:
        borders = boss[[23, 40, 57], 120:575]
        track = boss[30:35, 120:575]
        if (np.all(np.mean(np.max(borders, axis=2) < 60, axis=1) >= .88)
                and np.mean(np.max(track, axis=2) > 40) >= .88):
            return {'panel_kind': 'boss', 'rect': [1141, 51, 571, 29]}
    for x, y, w, h in _bars(green, 70, 16):
        if y > 0 and y+h < boss.shape[0]:
            edges = np.concatenate((boss[y-1, x:x+w], boss[y+h, x:x+w]))
            if np.mean(np.max(edges, axis=1) < 100) >= 0.7:
                return {'panel_kind': 'boss', 'rect': [1050+x, 25+y, w, h]}
    return None


def find_enemy_health_bar(screen):
    boss = find_boss_health_bar(screen)
    if boss is not None:
        return boss
    return find_world_health_bar(screen)


def find_world_health_bar(screen):
    """只读取场内目标，忽略固定在右上角的区域状态条。"""
    # Use the left cap, stepped divider and two rows inside the panel. The
    # attribute badge is deliberately outside this template and is never read.
    # Correlation tolerates the panel's transparency/brightness changing with
    # distance; filled width is not a minimum-health requirement.
    roi = screen[180:852, 90:1850]
    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
    health = cv2.inRange(hsv, (0, 90, 90), (10, 255, 255))
    high_red = cv2.inRange(hsv, (170, 90, 90), (179, 255, 255))
    health |= high_red
    green = cv2.inRange(hsv, (35, 60, 80), (90, 255, 255), dst=high_red)
    health |= green
    health_contours = _world_panel_contours(health, 7)
    panel = _find_world_panel(hsv, health_contours, 'health')
    if panel is not None:
        return panel
    daze = cv2.inRange(hsv, (10, 100, 100), (35, 255, 255))
    daze_contours = _world_panel_contours(daze, 7)
    panel = _find_world_panel(hsv, daze_contours, 'daze')
    if panel is not None:
        return panel
    # Green scenery can enclose the health fill in the broad mask. Isolate
    # the luminous fill and verify the same two-row outline around it.
    if cv2.hasNonZero(green):
        bright_green = cv2.inRange(hsv, (35, 90, 140), (90, 255, 255), dst=green)
        contours = _world_panel_contours(bright_green, 7)
        if contours:
            panel = _find_world_panel(hsv, contours, 'health')
            if panel is not None:
                return panel
    # avoids connecting distant panels to nearby colored effects.
    panel = _find_world_panel(hsv, _world_panel_contours(health, 3), 'health', small_only=True)
    if panel is not None:
        return panel
    # Filled pink/white daze can erase the dark divider used by the older
    # template. This variant still requires the complete two-row cap geometry,
    # uses a stricter confidence, and never includes the attribute badge.
    # Reuse this frame's contours; preserve template and candidate priority.
    for contours, seed_kind in ((health_contours, 'health'), (daze_contours, 'daze')):
        if not contours:
            continue
        panel = _find_world_panel(hsv, contours, seed_kind, shapes=_filled_health_shapes(), threshold=.84)
        if panel is not None:
            return panel
    return _find_stunned_panel(hsv, health_contours)


def _find_stunned_panel(hsv, contours):
    """伤害数字遮住左端时，核实失衡条右侧的黄绿渐变、黑框、灰槽和下方倍率。"""
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (4 <= h <= 10 and 7 * h <= w <= 260):
            continue
        end = x + w
        if end < 9 * h or y < h or y + 7 * h > hsv.shape[0] or end + 7 * h > hsv.shape[1]:
            continue
        band = hsv[y+h//2, end-5*h:end-h]
        if not (34 <= np.median(band[:, 0]) <= 49 and np.min(band[:, 2]) >= 185):
            continue
        # 绿色上沿与下方分隔线为黑色，第二行是灰槽，避免把绿色景物和黄色浮字当敌人。
        strip = hsv[:, end-5*h:end-h, 2]
        border, divider, trough = (np.median(strip[y+offset]) for offset in (-2, h+2, 2*h))
        if max(border, divider) >= 60 or not (55 <= trough <= 110 and trough > divider + 18):
            continue
        label = hsv[y+2*h:y+7*h, end-9*h:end+7*h]
        gold = cv2.inRange(label, (12, 130, 140), (38, 255, 255))
        lx, ly, lw, lh = cv2.boundingRect(gold)
        if (7*h <= lw <= 14*h and 1.4*h <= lh <= 3.6*h and .4*h <= ly <= 2.7*h
                and lx <= 5*h and .22 <= cv2.countNonZero(gold) / (lw * lh) <= .78):
            return {'panel_kind': 'world', 'seed_kind': 'stunned', 'rect': [90+x, 180+y, w, h]}
    return None


def _world_panel_contours(mask, kernel_size):
    x, y, w, h = cv2.boundingRect(mask)
    if not w:
        return ()
    # Preserve a zero margin for the horizontal opening. A crop at the
    # foreground itself would treat a short run as touching the image edge.
    margin = kernel_size // 2
    left = max(0, x - margin)
    region = mask[y:y+h, left:x+w+margin]
    kernel = _PANEL_KERNELS.get(kernel_size)
    if kernel is None:
        kernel = np.ones((1, kernel_size), np.uint8)
    horizontal = cv2.morphologyEx(region, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(horizontal, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE, offset=(left, y))
    return contours


@lru_cache(maxsize=2048)
def _panel_window(patch_height, patch_width, th, tw, sx, sy):
    # The seed must start in the cap. Cache only geometry, including edge
    # clipping, never image data, match scores or the order of candidates.
    lx, rx = max(0, int(sx-4)), min(patch_width-tw+1, int(sx+5))
    ty, by = max(0, int(sy-3)), min(patch_height-th+1, int(sy+4))
    if lx >= rx or ty >= by:
        return None
    return slice(ty, by+th-1), slice(lx, rx+tw-1)


def _find_world_panel(hsv, contours, seed_kind, small_only=False, shapes=None, threshold=.74):
    # Same-height contours use the same ordered templates within this call.
    templates_by_height = {}
    is_health = seed_kind == 'health'
    min_width = 3 if small_only else 18
    pad_x, pad_y = (16, 12) if is_health else (40, 24)
    seed_x, seed_y = (4, 5) if is_health else (32, 14)
    row_height = 17 if is_health else 7
    width = hsv.shape[1]
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if small_only and w >= 18:
            continue
        if not (min_width <= w <= 350 and 2 <= h <= 28 and (w/h >= 1.3 or small_only)):
            continue
        templates = templates_by_height.get(h)
        if templates is None:
            variants = (_health_shapes() if shapes is None else
                        ((scale, template, None, None) for scale, template in shapes))
            templates = templates_by_height[h] = [
                (template, *template.shape, seed_x*scale, seed_y*scale, key,
                 _minimum_anchor_score(similarity, threshold))
                for scale, template, key, similarity in variants
                if .7 <= h / (row_height*scale) <= 1.35
            ]
        if not templates:
            continue
        x0, y0 = max(0, x-pad_x), max(0, y-pad_y)
        patch = (255-hsv[y0:y+h+16, x0:min(x+90, width), 2]).astype(np.float32)
        patch_height, patch_width = patch.shape
        peaks = {}
        for template, th, tw, offset_x, offset_y, key, minimum in templates:
            if minimum is not None and peaks.get(key, 1.) < minimum:
                continue
            window = _panel_window(patch_height, patch_width, th, tw, x-x0-offset_x, y-y0-offset_y)
            if window is None:
                continue
            scores = cv2.matchTemplate(patch[window], template, cv2.TM_CCOEFF_NORMED)
            _, confidence, _, point = cv2.minMaxLoc(scores)
            if key is not None and minimum is None:
                peaks[key] = confidence
            if confidence >= threshold:
                ty, lx = window[0].start, window[1].start
                return {'panel_kind': 'world', 'seed_kind': seed_kind, 'confidence': round(confidence, 3),
                        'rect': [90+x0+lx+point[0], 180+y0+ty+point[1], tw, th]}
    return None


def has_enemy_health_bar(screen):
    return find_enemy_health_bar(screen) is not None


def _find_flashing_arrow(hsv, bx, by):
    """橙红色受击箭头，尖端偏橙，底边偏红，外圈为深色。"""
    warm = cv2.inRange(hsv, (0, 100, 112), (20, 255, 255))
    warm |= cv2.inRange(hsv, (174, 100, 112), (179, 255, 255))
    contours, _ = cv2.findContours(warm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (12 <= min(w, h) and 24 <= max(w, h) <= 40):
            continue
        if x < 5 or y < 5 or x + w + 5 > hsv.shape[1] or y + h + 5 > hsv.shape[0]:
            continue
        if not .38 <= cv2.contourArea(contour) / (w * h) <= .65:
            continue
        vertices = cv2.approxPolyDP(contour, .07 * cv2.arcLength(contour, True), True).reshape(-1, 2)
        if len(vertices) != 3:
            continue
        # 等腰三角形的短边是底边。判断从底边中点到尖端的方向，排除指向屏幕内的标记。
        lengths = np.linalg.norm(vertices - np.roll(vertices, 1, axis=0), axis=1)
        i = int(np.argmin(lengths))
        short, middle, long = sorted(lengths)
        if not .30 <= short / long <= .83 or middle < .76 * long:
            continue
        base = (vertices[i - 1] + vertices[i]) * .5
        ray = vertices[(i + 1) % 3] - base
        radial = np.array([bx + x + w * .5 - 960, by + y + h * .5 - 610])
        if ray @ radial < .64 * np.linalg.norm(ray) * np.linalg.norm(radial):
            continue
        sy, sx = y - 5, x - 5
        tile = hsv[sy:y + h + 5, sx:x + w + 5]
        shape = np.zeros(tile.shape[:2], np.uint8)
        cv2.drawContours(shape, [contour], -1, 255, -1, offset=(-sx, -sy))
        edge = cv2.dilate(shape, _KERNEL_5X5, iterations=2) > cv2.dilate(shape, _KERNEL_3X3)
        border = tile[edge]
        dark = border[:, 2] < 100
        blue = (border[:, 0] >= 80) & (border[:, 0] <= 150)
        if np.mean(dark) < .72 or np.mean(dark & blue) < .32:
            continue
        # 伤害数字也有红橙渐变，要求颜色按照底边到箭头尖端的方向连续变化。
        ys, xs = np.nonzero(shape)
        hue = tile[ys, xs, 0]
        red = (hue < 8) | (hue >= 174)
        orange = (hue >= 10) & (hue <= 20)
        if min(np.count_nonzero(red), np.count_nonzero(orange)) < .12 * len(hue):
            continue
        along = (xs * ray[0] + ys * ray[1]) / (ray @ ray)
        if along[orange].mean() - along[red].mean() >= .30:
            return {'rect': [bx + x, by + y, w, h], 'confidence': 'gradient'}
    return None


def find_enemy_direction_arrow(screen):
    """Peripheral red triangular enemy indicators, excluding objective/HUD zones.

    A compact filled triangle, dark outline and outward pointing tip are all
    required. The assistant also requires multiple frames before activation.
    """
    for bx1, by1, bx2, by2 in _ARROW_BANDS:
        band = screen[by1:by2, bx1:bx2]
        hsv = cv2.cvtColor(band, cv2.COLOR_RGB2HSV)
        red = cv2.inRange(hsv, (0, 135, 150), (9, 255, 255))
        red |= cv2.inRange(hsv, (172, 135, 150), (179, 255, 255))
        if not cv2.hasNonZero(red):
            continue
        band_h, band_w = red.shape
        contours, _ = cv2.findContours(red, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            lx, ly, w, h = cv2.boundingRect(contour)
            if not (8 <= w <= 45 and 8 <= h <= 45 and .45 <= w / h <= 2.2):
                continue
            # A band can end at the real frame edge, but an internal crop edge
            # may contain only a clipped fragment of a larger red shape.
            if ((bx1 > 0 and lx <= 0) or (by1 > 0 and ly <= 0)
                    or (bx2 < screen.shape[1] and lx + w >= band_w)
                    or (by2 < screen.shape[0] and ly + h >= band_h)):
                continue
            x, y_abs = bx1 + lx, by1 + ly
            cy, cx = y_abs + h / 2, x + w / 2
            # Ignore central hit effects, top/bottom controls and the objective box.
            if not (cx < 320 or cx > 1600 or cy > 760):
                continue
            if cx > 1550 and cy < 360:
                continue
            perimeter = cv2.arcLength(contour, True)
            vertices = cv2.approxPolyDP(contour, .07 * perimeter, True).reshape(-1, 2)
            if len(vertices) != 3 or not cv2.isContourConvex(vertices):
                continue
            area = cv2.contourArea(contour)
            if not .32 <= area / (w * h) <= .72:
                continue
            # NPC route badges (e.g. crossed swords) contain disconnected red
            # triangle fragments. Join nearby strokes locally before accepting a
            # fragment as a standalone offscreen arrow.
            sx, sy = max(0, lx - 8), max(0, ly - 8)
            ex, ey = min(band_w, lx + w + 8), min(band_h, ly + h + 8)
            joined = cv2.dilate(red[sy:ey, sx:ex], _KERNEL_5X5)
            joined_contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            seed = tuple(float(v) for v in contour[0, 0] - np.array([sx, sy]))
            fragment = False
            for joined_contour in joined_contours:
                if cv2.pointPolygonTest(joined_contour, seed, False) < 0:
                    continue
                _, _, jw, jh = cv2.boundingRect(joined_contour)
                fragment = jw - 4 > w * 1.6 or jh - 4 > h * 1.6
                break
            if fragment:
                continue
            x0, y0, x1, y1 = max(0, lx - 3), max(0, ly - 3), min(band_w, lx + w + 3), min(band_h, ly + h + 3)
            shape = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.drawContours(shape, [contour - np.array([[[x0, y0]]])], -1, 255, -1)
            # 遮住上沿的交叉剑图标，三角轮廓的包围框内仍有另一把剑的红色笔画。
            inside = shape[ly-y0:ly-y0+h, lx-x0:lx-x0+w]
            if cv2.countNonZero(red[ly:ly+h, lx:lx+w] & ~inside) > .12 * w * h:
                continue
            edge = cv2.dilate(shape, _KERNEL_5X5) > shape
            if np.mean(hsv[y0:y1, x0:x1, 2][edge] < 100) < .65:
                continue
            center = np.array([cx, cy])
            direction = center - np.array([960.0, 540.0])
            direction /= max(np.linalg.norm(direction), 1)
            offsets = (vertices + np.array([bx1, by1])) - center
            projections = offsets @ direction
            tip = offsets[np.argmax(projections)]
            if (np.max(projections) < .3 * max(w, h)
                    or np.dot(tip, direction) / max(np.linalg.norm(tip), 1) < .85):
                continue
            return {'rect': [x, y_abs, w, h], 'confidence': 'geometry'}
    # 背后受击箭头闪烁时只有底部保留红色，形状比常规红色箭头窄。
    bottom = cv2.cvtColor(screen[690:920, 240:1680], cv2.COLOR_RGB2HSV)
    return _find_flashing_arrow(bottom, 240, 690)


def has_directional_ultimate_wheel(screen, source_size=(1920, 1080)):
    """Four equally spaced round branches; independent of keyboard/gamepad glyphs."""
    from src.runtime.frame_geometry import FrameGeometry

    geometry = FrameGeometry(*source_size)
    x1, y1 = geometry.ui_point(1240, 520, anchor=(1920, 1080))
    x2, y2 = geometry.ui_point(1850, 990, anchor=(1920, 1080))
    crop = screen[round(y1):round(y2), round(x1):round(x2)]
    grey = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (305, 235),
                      interpolation=cv2.INTER_AREA)
    circles = cv2.HoughCircles(grey, cv2.HOUGH_GRADIENT, 1, 35,
                               param1=80, param2=22, minRadius=18, maxRadius=32)
    if circles is None:
        return False
    for top in circles[0]:
        for bottom in circles[0]:
            gap = bottom[1] - top[1]
            if not (70 <= gap <= 115 and abs(top[0] - bottom[0]) <= 7
                    and abs(top[2] - bottom[2]) <= 7):
                continue
            x, y, half = (top[0] + bottom[0]) / 2, (top[1] + bottom[1]) / 2, gap / 2
            if all(any(abs(c[0] - (x + side * half)) <= 9 and abs(c[1] - y) <= 7
                       and abs(c[2] - top[2]) <= 7 for c in circles[0]) for side in (-1, 1)):
                return True
    return False


def has_chain_timer(screen):
    """The outlined bottom-center timer, including current pink/red fills."""
    bar = screen[873:903, 607:1314]
    hsv = cv2.cvtColor(bar, cv2.COLOR_RGB2HSV)
    dark = hsv[:, :, 2] < 95
    if (np.max(np.mean(dark[:6, 25:-25], axis=1)) < .7
            or np.max(np.mean(dark[-6:, 25:-25], axis=1)) < .7):
        return False
    fill = cv2.inRange(hsv, (0, 110, 100), (179, 255, 255))
    fill = cv2.morphologyEx(fill, cv2.MORPH_CLOSE, _KERNEL_1X13)
    if any(w >= 30 and 6 <= h <= 23 for x, y, w, h in _bars(fill, 30, 23)):
        return True
    # Near expiry the fill disappears, while the grey track and portraits stay.
    grey = (hsv[8:22, 25:-25, 1] < 80) & (hsv[8:22, 25:-25, 2] >= 45)
    return bool(np.max(np.mean(grey, axis=1)) >= .7)


def detect_battle_presence(screen, battle_ctx, attack_hud_visible: bool | None = None):
    if screen is None or screen.shape[:2] != (1080, 1920):
        return None
    if attack_hud_visible is None:
        attack_hud_visible = battle_ctx.is_normal_attack_btn_available(screen)
    if attack_hud_visible:
        session = match_session()
        panel = find_enemy_health_bar(screen)
        if panel:
            if session and panel.get('rect'):
                record_match(session, battle_ctx.ctx, screen, MatchResult(panel.get('confidence', -1), *panel['rect']),
                             label='敌人血条', anchor=(1919, 0) if panel.get('panel_kind') == 'boss' else None)
            from src.diagnostics.recorder import record_event
            record_event('enemy_panel', **panel, throttle='enemy_panel')
            return '敌人血条'
        arrow = find_enemy_direction_arrow(screen)
        if arrow:
            if session and arrow.get('rect'):
                record_match(session, battle_ctx.ctx, screen, MatchResult(-1, *arrow['rect']), label='敌人方向箭头')
            from src.diagnostics.recorder import record_event
            record_event('enemy_direction_arrow', **arrow, throttle='enemy_direction_arrow')
            return '敌人方向箭头'
        return None
    return detect_chain_presence(screen, battle_ctx)


def has_boss_clash(screen):
    """1920×1080 RGB. Require both the tug-of-war gauge and the central fist."""
    if screen.shape[:2] != (1080, 1920):
        return False
    # The moving spark obscures the middle of the gauge.
    r, g, b = cv2.mean(screen[110:119, 620:690])[:3]
    if not (b > 145 and r > g + 55 and b > g + 80):
        return False
    r, g, b = cv2.mean(screen[110:119, 1230:1300])[:3]
    if not (r > 145 and r > max(g, b) + 80):
        return False
    # Three light vertical strokes with dark gaps inside the fist. Ignore
    # the pulsing outer ring and the keyboard/gamepad glyph below it.
    strokes = [cv2.mean(screen[796:812, x-1:x+2])[1] for x in range(936, 985, 12)]
    return min(strokes[::2]) > max(strokes[1::2]) + 60


def has_chain_portrait_slot(avatar):
    """The selectable circular frame is independent of the agent drawn inside it."""
    grey = cv2.cvtColor(avatar, cv2.COLOR_RGB2GRAY)
    circles = cv2.HoughCircles(grey, cv2.HOUGH_GRADIENT, 1, 30,
                               param1=100, param2=24, minRadius=42, maxRadius=58)
    return circles is not None and any(abs(x - 59) <= 12 and abs(y - 59) <= 12
                                      for x, y, _ in circles[0])


def detect_chain_presence(screen, battle_ctx, timer_confirmed=False):
    """Separate UI-only probe; never scans enemies when attack HUD is absent."""
    timer = timer_confirmed or has_chain_timer(screen)
    if not timer:
        result = battle_ctx.ctx.cv_service.run_pipeline(
            '战斗-连携条', screen, debug_mode=False, timeout=0.1)
        timer = bool(result is not None and result.is_success and result.contours)
    if timer:
        agents = battle_ctx.agent_context.get_possible_agent_list()
        for chain_area in (battle_ctx.area_chain_1, battle_ctx.area_chain_2):
            area = chain_area.rect
            avatar = screen[area.y1:area.y2, area.x1:area.x2]
            if (battle_ctx._match_chain_agent_in(avatar, agents) is not None
                    or has_chain_portrait_slot(avatar)):
                return '连携技'
    return None
