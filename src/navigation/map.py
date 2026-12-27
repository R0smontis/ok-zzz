"""Closed-loop navigation of the current controller map; no desktop pointer input."""
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import re
import cv2
import numpy as np
from onedragon.base.geometry.rectangle import Rect
from onedragon.utils import os_utils
from src.controls.gamepad import is_ds4, pad_key, press as pad
from src.navigation.common import MAP_CURSOR, focus_mask, has_cjk, norm_text, ocr_rows, outlined
from src.runtime.frame_geometry import FrameGeometry


def _text(value):
    text = norm_text(value, 'map').replace('芭萊大廈前', '芭莱大厦前')
    # 左上角小号标题的右方括号常被读成 1，只统一前缀，保留完整地名。
    text = re.sub(r'^[【\[]?空洞[1】\]](?=[\u4e00-\u9fff])', '[空洞]', text)
    return 'HDD' if text.upper().replace('.', '') == 'HDD' else text


_UNSET = object()


def _get_quick_nav_state(op, screen, grid=_UNSET):
    if grid is not _UNSET:
        return grid
    prefetched = getattr(op, '_prefetched_quick_nav', None)
    if type(prefetched) is tuple and len(prefetched) == 2 and prefetched[0] is screen:
        return prefetched[1]
    return quick_nav_state(op, screen)


def map_state(op, screen, *, grid=_UNSET):
    if not isinstance(screen, np.ndarray) or screen.shape[:2] != (1080, 1920):
        return None
    rows = ocr_rows(op, screen,Rect(1390, 15, 1870, 965))
    words = [_text(row.data) for row in rows]
    if '快捷导航' in words:
        info = '区域信息' in words and '区域切换' in words
        detail = '前往' in words or '追踪' in words
        if not info and not detail:
            # Other icons under the cursor open the same panel with a status button instead, e.g.
            # 「物资收集点」 with 已完成. It is a map with a non-teleport detail.
            header = any(125 < r.center.y < 180 and 1480 < r.center.x < 1800 and has_cjk(r) for r in rows)
            button = any(860 < r.center.y < 940 and 1480 < r.center.x < 1770 and has_cjk(r) for r in rows)
            detail = header and button
        if info or detail:
            title_rows = ocr_rows(op, screen,Rect(170, 20, 550, 78))
            title = min((r for r in title_rows if any('\u4e00' <= c <= '\u9fff' for c in str(r.data))),
                        key=lambda r: abs(r.center.x - 225) + abs(r.center.y - 50), default=None)
            # Read the name separately so the adjacent icon cannot become part of OCR.
            point_rows = ocr_rows(op, screen,Rect(1480, 125, 1800, 180)) if detail else []
            point = ''.join(_text(r.data) for r in point_rows if r.center.y < 180)
            selected = None
            part = screen[330:955, 1395:1850]
            color = ((part[:, :, 0] > 125) & (part[:, :, 1] > 150) & (part[:, :, 2] < 105)).astype(np.uint8)
            contours, _ = cv2.findContours(color, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            boxes = [cv2.boundingRect(c) for c in contours]
            boxes = [b for b in boxes if b[2] > 370 and 40 < b[3] < 105]
            if info and len(boxes) == 1:
                y = 330 + boxes[0][1] + boxes[0][3] / 2
                selected = next((_text(r.data) for r in rows if abs(r.center.y-y) < 24 and r.center.x < 1720), None)
            title_text = _text(title.data).replace('绿像店', '录像店') if title else ''
            locked = any('未解锁' in word for word in words)
            return dict(info=info, detail=detail, title=title_text,
                        point=point, can_go='前往' in words and not locked, locked=locked,
                        selected=selected, rows=rows)
    if grid is _UNSET:
        grid = _get_quick_nav_state(op, screen)
    if grid is not None and not grid['dialog']:
        selected = [tile for tile in grid['tiles'] if tile[2]]
        return dict(info=False, detail=False, title='', point='', can_go=False,
                    selected=selected[0][0] if len(selected) == 1 else None,
                    rows=[], grid=grid)
    return None


def _press(op, button, duration=.12) -> bool:
    return pad(op.ctx, {'back': 'b', 'confirm': 'a'}.get(button, button), duration)


def _move_failed(op, status):
    # 仅对能从画面重新定位的移动重读一帧，确认和交易有各自的核验逻辑。
    if getattr(op, 'gamepad_interrupted', False) is True:
        return op.round_wait('地图移动因系统界面中断，等待重新定位', wait=.4)
    return op.round_fail(status)


def _match(value, target):
    return _text(value) == _text(target) or SequenceMatcher(None, _text(value), _text(target)).ratio() >= .85


def _area_match(state, target):
    if state['info'] and state['selected'] and _match(state['selected'], target):
        return True
    title = state['title']
    # Small stylized three-character area titles regularly lose one glyph.
    # Destination identity is still independently verified before pressing A.
    return _match(title, target) or (len(title) == len(target) == 3
                                    and SequenceMatcher(None, title, target).ratio() >= 2/3)


def _initial_region_direction(op, current):
    """巡逻数据的顶层区域只决定首次搜索方向，仍逐步核对画面及列表边界。"""
    service = getattr(op.ctx, 'world_patrol_service', None)
    areas = getattr(service, 'area_list', ())
    if current and isinstance(areas, (list, tuple)):
        names = [a.area_name for a in areas if a.parent_area is None]
        if names.count(current) == names.count(op.area_name) == 1:
            return 'down' if names.index(current) < names.index(op.area_name) else 'up'
    return 'up'


def choose_area(op, screen):
    state = map_state(op, screen)
    if state is None:
        return op.round_retry('未核验新版区域地图，未操作', wait=.5)
    if state.get('grid') is not None:
        grid = state['grid']
        tiles = [tile for tile in grid['tiles'] if tile[2]]
        points = [point for point in grid['points'] if point[2]]
        target = next((tile for tile in grid['tiles'] if _match(tile[0], op.area_name)), None)
        if len(tiles) != 1 or len(points) > 1:
            return op.round_retry('快捷导航区域焦点未唯一核验，未操作', wait=.6)
        current = tiles[0]
        if points:
            if current is target:
                op.__dict__.pop('_quick_nav_region_search', None)
                area = op.ctx.map_service.area_name_map.get(op.area_name)
                visible = [point[0] for point in grid['points']]
                if area is None or not all(any(_match(name, expected) for expected in area.tp_list) for name in visible):
                    return op.round_retry('区域九宫格点位列表尚未核验目标区域，未操作', wait=.6)
                return op.round_success(f'已核验地图区域及传送点列表：{op.area_name}')
            if not _press(op, 'back'):
                return op.round_fail('退出传送点列表未送达')
            return op.round_retry('传送点列表不属于目标区域，返回区域选择', wait=.8)
        if target is None:
            return _search_quick_nav_region(op, grid['tiles'], current)
        prior, unchanged, total = getattr(op, '_background_region_search', (None, 0, 0))
        unchanged = unchanged + 1 if current[0] == prior else 0
        if unchanged >= 3 or total >= 18:
            return op.round_fail(f'区域九宫格切换未生效：{current[0]} → {op.area_name}')
        if current is target:
            if not _press(op, 'confirm'):
                return op.round_fail('地图区域选择未送达')
            message = f'选择地图区域 {op.area_name}，等待实际传送点列表'
        else:
            dx, dy = target[1].x - current[1].x, target[1].y - current[1].y
            direction = ('down' if dy > 0 else 'up') if abs(dy) > 140 else ('right' if dx > 0 else 'left')
            if not _press(op, 'dpad_' + direction):
                return _move_failed(op, '地图区域切换未送达')
            message = f'手柄选择区域：{current[0]} → {op.area_name}'
        op._background_region_search = (current[0], unchanged, total + 1)
        return op.round_retry(message, wait=.6)
    current = state['selected'] or state['title']
    if _match(current, op.area_name):
        return op.round_success(f'已核验地图区域：{op.area_name}')
    if state['detail']:
        if not _press(op, 'back'):
            return op.round_fail('关闭传送点详情未送达')
        return op.round_retry('关闭传送点详情，等待区域列表', wait=.8)
    visible = [(r.center.y, _text(r.data)) for r in state['rows'] if 380 < r.center.y < 950]
    target_y = next((y for y, name in visible if _match(name, op.area_name)), None)
    current_y = next((y for y, name in visible if _match(name, current)), None)
    if target_y is not None and current_y is not None:
        direction = 'up' if target_y < current_y else 'down'
    else:
        direction = getattr(op, '_background_region_direction', None) or _initial_region_direction(op, current)
    prior, unchanged, total = getattr(op, '_background_region_search', (None, 0, 0))
    unchanged = unchanged + 1 if current == prior else 0
    if unchanged >= 3 and target_y is None and not getattr(op, '_background_region_reversed', False):
        direction = 'down' if direction == 'up' else 'up'
        op._background_region_reversed = True
        op._background_region_sweep = set()
        # 从列表顶端开始单独计算本次遍历。两次定位列表边界各需三次复核。
        unchanged = total = 0
    elif unchanged >= 3 or total >= 45:
        sweep = getattr(op, '_background_region_sweep', set())
        if unchanged >= 3 and target_y is None and current and len(sweep) >= 10:
            return op.round_fail(f'从首项到末项未找到地图区域：{op.area_name}',
                                 data={'area_list_exhausted': op.area_name})
        return op.round_fail(f'后台区域切换未生效或未找到目标：{current} → {op.area_name}')
    if current and hasattr(op, '_background_region_sweep'):
        op._background_region_sweep.add(current)
    if not _press(op, 'dpad_' + direction):
        return _move_failed(op, '地图区域切换未送达')
    op._background_region_search = (current, unchanged, total + 1)
    op._background_region_direction = direction
    return op.round_retry(f'手柄查找地图区域：{current} → {op.area_name}', wait=.6)


def _read_color_template(path: Path):
    """Read a map template as an 8-bit RGB image, including Unicode paths."""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        if data.size == 0:
            return None
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    except (OSError, ValueError, cv2.error):
        return None
    return None if image is None else cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

@lru_cache(maxsize=12)
def _template(name):
    base = Path(os_utils.get_work_dir()) / 'assets/template/map' / name
    try:
        raw_exists = (base / 'raw.png').exists()
    except OSError:
        raw_exists = False
    if not raw_exists:
        base = Path(__file__).resolve().parents[2] / 'assets/template/map' / name
    raw_path = base / 'raw.png'
    mask_path = base / 'mask.png'
    raw = _read_color_template(raw_path)
    mask = None
    try:
        data = np.fromfile(str(mask_path), dtype=np.uint8)
        if data.size > 0:
            mask = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    except (OSError, ValueError, cv2.error):
        return None
    if raw is None or mask is None or mask.shape != raw.shape[:2] or not cv2.countNonZero(mask):
        return None
    return raw, mask


def _icon_distances(roi, pixel_energy, template, mask):
    """计算二值掩码内的归一化平方差，结果坐标仍对应完整模板的左上角。"""
    x, y, w, h = cv2.boundingRect(mask)
    rows = roi.shape[0] - template.shape[0] + 1
    cols = roi.shape[1] - template.shape[1] + 1
    if not w or not h or rows <= 0 or cols <= 0:
        return None
    crop = np.s_[y:y + h, x:x + w]
    search = np.s_[y:y + h + rows - 1, x:x + w + cols - 1]
    mask = mask[crop]
    target = cv2.bitwise_and(template[crop], template[crop], mask=mask)
    target_energy = cv2.norm(target, cv2.NORM_L2SQR)
    if not target_energy:
        return None

    # ||I-T||² = ||I||² + ||T||² - 2<I,T>。先合并 RGB 的平方和，
    # 各尺度只需对单通道做掩码求和，不重复展开整帧的三个通道。
    energy = cv2.matchTemplate(pixel_energy[search], (mask != 0).astype(np.float32), cv2.TM_CCORR)
    np.maximum(energy, 1, out=energy)  # 全黑窗口无匹配，避免零除和浮点舍入产生的负值。
    distances = cv2.matchTemplate(roi[search], target, cv2.TM_CCORR)
    distances *= -2
    distances += target_energy
    distances += energy
    energy *= target_energy
    cv2.sqrt(energy, energy)
    distances /= energy
    np.maximum(distances, 0, out=distances)
    return distances


def _candidates_for_template(screen, name, point, many=False):
    loaded = _template(name)
    if loaded is None:
        return []
    raw, mask = loaded
    roi = screen[100:955, 40:1370]
    if not roi.size or not cv2.norm(roi, cv2.NORM_INF):
        return []
    pixels = roi.astype(np.float32)
    np.square(pixels, out=pixels)
    pixel_energy = cv2.transform(pixels, np.ones((1, 3), np.float32))
    del pixels
    candidates = []
    threshold = .05 if point == '吼吼饼铺' else .1
    scales = ((.65, .75, .85, .95, 1., 1.05, 1.15, 1.25, 1.35, 1.45, 1.55, 1.65, 1.75)
              if point == '咖啡店' else (.85, .95, 1., 1.05, 1.15))
    for scale in scales:
        template = cv2.resize(raw, None, fx=scale, fy=scale)
        scaled_mask = cv2.resize(mask, (template.shape[1], template.shape[0]), interpolation=cv2.INTER_NEAREST)
        values = _icon_distances(roi, pixel_energy, template, scaled_mask)
        if values is None:
            continue
        for _ in range(12 if many or point in ('柜台', '房间') else 1):
            minimum, _, pos, _ = cv2.minMaxLoc(values)
            if minimum > threshold:
                break
            x, y = pos[0]+40+template.shape[1]/2, pos[1]+100+template.shape[0]/2
            if not any(abs(x-c[0]) < 40 and abs(y-c[1]) < 40 for c in candidates):
                candidates.append((x, y, 1-minimum))
            values[max(0,pos[1]-35):pos[1]+35, max(0,pos[0]-35):pos[0]+35] = 10
    return candidates


ICON_POINTS = {'吼吼饼铺': 'daily_bakery', '咖啡店': 'daily_coffee',
               '柜台': '3d_map_tp_icon_1', '房间': '3d_map_tp_icon_1'}
"""Points that can also be found by their map icon, the fallback when 快捷导航 lacks them."""


def point_candidates(screen, point):
    name = ICON_POINTS.get(point)
    if name is None:
        return []
    candidates = _candidates_for_template(screen, name, point)
    if point == '吼吼饼铺':
        # The idle chef-head symbol and the focused illustrated symbol differ.
        # A small structural template avoids including neighboring cafe icons.
        loaded=_template('daily_bakery_idle')
        if loaded is not None:
            raw,_=loaded
            roi=cv2.cvtColor(screen[80:955,40:1370],cv2.COLOR_RGB2GRAY)
            for scale in (.85,.95,1.,1.05,1.15):
                raw_gray=cv2.cvtColor(cv2.resize(raw,None,fx=scale,fy=scale),cv2.COLOR_RGB2GRAY)
                values=cv2.matchTemplate(roi,raw_gray,cv2.TM_CCOEFF_NORMED)
                _,score,_,pos=cv2.minMaxLoc(values)
                if score>=.72:
                    candidates.append((pos[0]+40+raw_gray.shape[1]/2,pos[1]+80+raw_gray.shape[0]/2,score))
    return candidates


def _player_marker_candidates(screen):
    """The orange "you are here" cone covers the teleport icon the player stands on, so that icon no
    longer matches its template. The covered icon's centre is just below-right of the cone."""
    part = screen[100:955, 40:1370]
    mask = ((part[:, :, 0] > 200) & (part[:, :, 1] > 110) & (part[:, :, 1] < 190)
            & (part[:, :, 2] < 110)).astype(np.uint8)
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    return [(float(cx)+40+23, float(cy)+100+31, .6) for (x, y, w, h, area), (cx, cy) in zip(stats[1:], centers[1:])
            if 250 < area < 900 and 25 < w < 80 and 12 < h < 50]


def _coffee_occlusion_candidates(screen, focused_ramen=False):
    loaded = _template('daily_coffee_ramen_anchor')
    if loaded is None:
        return []
    raw, _ = loaded
    if focused_ramen:
        anchor_x, anchor_y = MAP_CURSOR
        best_score = 1.
    else:
        gray = cv2.cvtColor(screen[100:955, 40:1370], cv2.COLOR_RGB2GRAY)
        best_score = 0.
        for scale in (.65, .75, .85, .95, 1., 1.05, 1.15, 1.25, 1.35, 1.45, 1.55):
            template = cv2.cvtColor(cv2.resize(raw, None, fx=scale, fy=scale), cv2.COLOR_RGB2GRAY)
            _, score, _, pos = cv2.minMaxLoc(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED))
            if score > best_score:
                best_score = score
                anchor_x = pos[0] + 40 + template.shape[1]/2
                anchor_y = pos[1] + 100 + template.shape[0]/2
        if best_score < .82:
            return []
    # Map zoom changes landmark spacing while icons keep nearly constant size.
    # Locate the occluding circular portrait itself instead of scaling spacing
    # from the ramen icon's dimensions.
    x1, x2 = max(40, int(anchor_x-600)), min(1370, int(anchor_x-80))
    y1, y2 = max(100, int(anchor_y-140)), min(955, int(anchor_y+100))
    if x1 >= x2 or y1 >= y2:
        return []
    part = cv2.cvtColor(screen[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    circles = cv2.HoughCircles(part, cv2.HOUGH_GRADIENT, 1, 50,
                               param1=100, param2=27, minRadius=25, maxRadius=70)
    rims = []
    if circles is not None:
        angles = np.linspace(0, 2*np.pi, 128)
        for x, y, radius in circles[0]:
            rim = []
            for offset in (-2, 0, 2):
                xs = np.clip((x+(radius+offset)*np.cos(angles)).astype(int), 0, part.shape[1]-1)
                ys = np.clip((y+(radius+offset)*np.sin(angles)).astype(int), 0, part.shape[0]-1)
                pixels = screen[y1+ys, x1+xs].astype(np.int16)
                rim.extend((pixels.min(axis=1)>100) & (pixels.max(axis=1)-pixels.min(axis=1)<50))
            if np.mean(rim) > .35:
                rims.append((x1+float(x), y1+float(y), float(radius)))
    # The portrait and its speech bubble form two overlapping rims; overlapping
    # rims are one occluder. Separate occluders remain ambiguous.
    if not rims or any(np.hypot(a[0]-b[0], a[1]-b[1]) >= a[2]+b[2]
                       for i, a in enumerate(rims) for b in rims[i+1:]):
        return []
    # The event portrait sits below and covers the lower cup. Aim at its upper
    # edge, where the cafe marker remains selectable; the destination name is
    # still verified on a fresh frame before any confirm.
    return [(float(np.mean([x for x, _, _ in rims])),
             float(np.mean([y-r*.8 for _, y, r in rims])), best_score)]


def choose_point(op, screen):
    # Read the quick-navigation grid once and pass the result through both routes when it exists.
    grid = _get_quick_nav_state(op, screen)
    if grid is not None or getattr(op, '_quick_nav_steps', 0):
        result = quick_nav(op, screen, grid=grid)
        if result.is_success:
            op._background_go_requests = 1
        return result
    previous_prefetch = getattr(op, '_prefetched_quick_nav', _UNSET)
    op._prefetched_quick_nav = (screen, grid)
    try:
        state = map_state(op, screen)
    finally:
        if previous_prefetch is _UNSET:
            try:
                del op._prefetched_quick_nav
            except AttributeError:
                pass
        else:
            op._prefetched_quick_nav = previous_prefetch
    if state is None:
        return op.round_retry('未核验地图，暂停传送点搜索', wait=.5)
    if not _area_match(state, op.area_name):
        return op.round_fail(f'搜索传送点时地图区域未核验：{state["title"]} / {state["selected"]}')
    if state['detail'] and _match(state['point'], op.tp_name) and state['can_go']:
        return op.round_success(f'已核验目标传送点：{op.area_name} / {op.tp_name}')
    count = getattr(op, '_background_point_steps', 0)
    if count >= 22:
        return op.round_fail(f'后台未找到目标传送点：{op.tp_name}；当前：{state["point"]}')
    op._background_point_steps = count + 1
    # 已核验的相邻焦点遮挡饼铺，直接使用对应偏移，避免先搜索再丢弃结果。
    if op.tp_name == '吼吼饼铺' and state['point'] == '片刻闲':
        candidates = [(695., 495., 1.)]
    elif op.tp_name == '吼吼饼铺' and state['point'] == '录像店营业点':
        candidates = [(730., 555., 1.)]
    else:
        candidates = point_candidates(screen, op.tp_name)
    if not candidates and op.tp_name == '咖啡店' and op.area_name == '六分街':
        # A trust-event portrait can completely cover the cafe cup. The ramen
        # shop is a separate, visible landmark on the same street. Use it only
        # to uncover the nearby destination; its exact name and go button must
        # still be read on a fresh frame before any transport confirmation.
        anchors = _coffee_occlusion_candidates(screen, state['point'] == '拉面店')
        if anchors:
            candidates = anchors
    if not candidates and op.tp_name=='吼吼饼铺' and op.area_name=='布亚斯特城区':
        anchors=_candidates_for_template(screen,'daily_random_play_anchor','anchor')
        if anchors:
            x,y,score=max(anchors,key=lambda c:c[2])
            candidates=[(x+35,y+35,score)]
    if not candidates and op.tp_name in ('柜台', '房间'):
        # Standing on the target: its icon is covered by the player cone. The panel still names it.
        candidates = _player_marker_candidates(screen)
    partner = {'柜台': '房间', '房间': '柜台'}.get(op.tp_name)
    if partner and state['point'] and _match(state['point'], partner):
        # 柜台 and 房间 share one icon. Once the panel has named the partner, the target lies on its side:
        # the room above, the counter below. A focused icon also stops matching the template.
        op._background_partner_seen = True
    if partner and getattr(op, '_background_partner_seen', False):
        upward = op.tp_name == '房间'
        candidates = [c for c in candidates if (c[1] < 500 if upward else c[1] > 580)]
        if candidates:
            op._background_partner_seen = False  # Target-side icon found: track it normally from here.
        else:
            candidates = [(695., 290. if upward else 790., .5)]  # Keep scrolling toward the target's side.
    expected = getattr(op, '_background_expected_point', None)
    lost = getattr(op, '_background_lost_steps', 0)
    if (not candidates and expected is not None and lost < 4
            and state['point'] and not _match(state['point'], op.tp_name)):
        # Right after a move the cursor often rests on a neighbouring destination whose enlarged focus
        # marker covers the target. Keep steering toward where the last move should have put the icon;
        # zooming in does not remove this occlusion. The destination name is still read before confirming.
        op._background_lost_steps = lost + 1
        candidates = [(expected[0], expected[1], .5)]
    elif candidates:
        op._background_lost_steps = 0
    if not candidates:
        # Map symbols can overlap and fade. Increase map spacing only after
        # verifying the map's zoom control, then inspect a fresh frame.
        zooms = getattr(op, '_background_map_zooms', 0)
        footer = ocr_rows(op, screen,Rect(650, 980, 1250, 1060))
        zoom_button = _template('daily_map_zoom')
        zoom_visible = any(_text(r.data) in ('RT', 'R2') for r in footer)
        if not zoom_visible and zoom_button is not None:
            raw, mask = zoom_button
            values = cv2.matchTemplate(screen[975:1060, 1150:1250], raw, cv2.TM_SQDIFF_NORMED, mask=mask)
            zoom_visible = cv2.minMaxLoc(np.nan_to_num(values, nan=10, posinf=10, neginf=10))[0] < .18
        if (op.tp_name in ('吼吼饼铺', '咖啡店', '柜台', '房间') and zooms < 3 and zoom_visible):
            if not _press(op, 'rt', .2):
                return _move_failed(op, '地图缩放未送达')
            op._background_map_zooms = zooms + 1
            return op.round_retry(f'目标图标被遮挡，放大地图后重新识别：{op.tp_name}', wait=.8)
        return op.round_retry(f'未识别 {op.tp_name} 图标，未发送移动', wait=.6)
    if op.tp_name in ('柜台', '房间'):
        candidate = sorted(candidates, key=lambda c:c[1], reverse=op.tp_name == '柜台')[0]
    else:
        candidate = max(candidates, key=lambda c:c[2])
    x, y, _ = candidate
    return steer_to(op, state, x, y)


def steer_to(op, state, x, y):
    """Pan the map so the icon at (x, y) moves toward the cursor at (695, 540); one stick press."""
    dx, dy = MAP_CURSOR[0]-x, MAP_CURSOR[1]-y
    axis = 'x' if abs(dx) >= abs(dy) else 'y'
    velocity = getattr(op, '_background_map_velocity', {'x': 600. if op.area_name=='录像店' else 2800.,
                                                       'y': 500. if op.area_name=='录像店' else 1400.})
    # The slow stick is learned on its own: short pulses moved ~210 px/s in x and ~100-235 px/s
    # in y (live 2026-10-17), far below 35 % of the full stick, so fans stopped ~35 px short.
    velocity.setdefault('x_slow', 260.)
    velocity.setdefault('y_slow', 220.)
    previous = getattr(op, '_background_map_motion', None)
    if previous:
        old_axis, old_pos, duration, *kind = previous
        key = kind[0] if kind and isinstance(kind[0], str) else old_axis
        moved = abs((x, y)[old_axis=='y']-old_pos)
        op._background_map_stalls = (getattr(op, '_background_map_stalls', 0) + 1
                                    if moved < 3 else 0)
        observed = moved / duration
        if (40 if key.endswith('_slow') else 80) < observed < 6000:
            velocity[key] = .4*velocity[key]+.6*observed
    op._background_map_velocity = velocity
    delta = dx if axis=='x' else dy
    slow=(abs(delta)<100 and op.area_name!='录像店'
          and getattr(op, '_background_map_stalls', 0) < 2)
    key = axis + '_slow' if slow else axis
    duration = min(.24, max(.08 if slow else .025, abs(delta)/velocity[key]*.75))
    if getattr(op, '_background_map_stalls', 0) >= 2:
        duration = max(.10, duration)
    action = ('move_a' if delta>0 else 'move_d') if axis=='x' else ('move_w' if delta>0 else 'move_s')
    keys = op.ctx.game_config.get_action_keys('ds4' if is_ds4(op.ctx) else 'xbox')
    button = keys[action]
    if slow:
        direction={'move_a':'left','move_d':'right','move_w':'up','move_s':'down'}[action]
        button = pad_key(op.ctx, 'ls_slow_' + direction)
    if op.ctx.controller.btn_press(button, press_time=duration) is False:
        op.__dict__.pop('_background_map_motion', None)
        op.__dict__.pop('_background_expected_point', None)
        return _move_failed(op, '地图移动未送达')
    op._background_map_motion = (axis, x if axis=='x' else y, duration, key)
    # The press is sized to cover about 75% of the distance; where the icon should be on the next frame.
    op._background_expected_point = (x+.75*dx, y) if axis=='x' else (x, y+.75*dy)
    return op.round_retry(f'手柄定位 {op.tp_name}：图标 ({int(x)}, {int(y)})，当前详情 {state["point"] or "无"}', wait=.65)


def confirm_point(op, screen):
    state = map_state(op, screen)
    attempts = getattr(op, '_background_go_requests', 0)
    if attempts and state is None:
        # A confirmed destination has left the map. Transport's next node still
        # verifies the actual world; unrelated map pages are not accepted here.
        rows = ocr_rows(op, screen,Rect(1390, 15, 1870, 100))
        if any(_text(r.data)=='快捷导航' for r in rows):
            return op.round_fail('确认后地图层级改变，未核验传送')
        return op.round_success('已离开已核验目标的地图，等待加载')
    if not state or not state['detail'] or not state['can_go'] or not _match(state['point'], op.tp_name) or not _area_match(state, op.area_name):
        return op.round_fail('传送目标或前往按钮未通过核验，未操作')
    if attempts >= 3:
        return op.round_fail(f'目标 {op.tp_name} 的传送确认未生效')
    if not _press(op, 'confirm'):
        op.__dict__.pop('_background_go_requests', None)
        return op.round_fail('手柄传送确认未送达')
    op._background_go_requests = attempts + 1
    return op.round_wait(f'手柄确认传送至 {op.area_name} / {op.tp_name}，等待实际画面', wait=2)


def return_from_map(op, screen):
    if map_state(op, screen) is None:
        return None
    attempts = getattr(op, '_background_map_back', 0)
    if attempts >= 4:
        return op.round_fail('后台关闭地图未生效')
    if not _press(op, 'back'):
        return op.round_fail('关闭地图未送达')
    op._background_map_back = attempts + 1
    return op.round_retry('手柄关闭地图，等待实际大世界画面', wait=1)


def _quick_nav_frame(op, screen):
    # The quick-navigation canvas is centered and keeps its aspect ratio, unlike
    # the full client frame delivered to recognition. All its coordinates are
    # local to the canvas; no callers use these points for mouse input.
    geometry = getattr(op.ctx.controller, 'frame_geometry', None)
    if not isinstance(geometry, dict) or not geometry.get('source'):
        return screen
    sx, sy = FrameGeometry(*geometry['source']).ui_scale
    if sx == sy == 1:
        return screen
    x = round(960 * (1 - sx))
    y = round(540 * (1 - sy))
    return cv2.resize(screen[y:1080-y, x:1920-x], (1920, 1080), interpolation=cv2.INTER_LINEAR)


_QUICK_NAV_COLUMNS = 7
_QUICK_NAV_VISIBLE_COLUMNS = 3
_QUICK_NAV_COLUMN_WIDTH = 636
_QUICK_NAV_ROW_CENTERS = (312, 591, 870)
_QUICK_NAV_EDGE_RETRIES = 3


def _quick_nav_cell(center):
    col = int(center.x // _QUICK_NAV_COLUMN_WIDTH)
    row = next((i for i, y in enumerate(_QUICK_NAV_ROW_CENTERS) if abs(center.y - y) < 40), None)
    return row, col


def quick_nav_state(op, screen):
    """快捷导航 shows three columns of a three-row, seven-column region grid above the point strip.

    The controller focus is an outline: a tile lights both side edges, a point has a
    rounded card outline around its image and label. Returns None for any other page.
    """
    if not isinstance(screen, np.ndarray) or screen.shape[:2] != (1080, 1920):
        return None
    screen = _quick_nav_frame(op, screen)
    rows = ocr_rows(op, screen,Rect(0, 90, 1920, 1075))
    from src.navigation.menus import label_focused
    if any('是否传送至该地点' in _text(r.data) for r in rows):
        ok = next((r for r in rows if _text(r.data) == '确认' and 560 < r.center.y < 700), None)
        return dict(dialog=True, confirm_focused=ok is not None and label_focused(screen, ok.center, 120))
    point_rows = [r for r in rows if 1000 < r.center.y < 1065 and (has_cjk(r) or _text(r.data) == 'HDD')]
    if not point_rows:
        return None
    labels = {}
    for r in rows:
        row, col = _quick_nav_cell(r.center)
        col_left = _QUICK_NAV_COLUMN_WIDTH * col
        if (row is None or not has_cjk(r) or col >= _QUICK_NAV_VISIBLE_COLUMNS
                or r.center.x - col_left < 300):
            continue  # Tile names sit at the bottom right of their tile.
        key = row, col
        prior = labels.get(key)
        name = _text(r.data)
        # A tile may contain printed artwork text above its region name.
        if prior is None or (name in QUICK_NAV_REGIONS, r.center.y) > (prior[0] in QUICK_NAV_REGIONS, prior[1].y):
            labels[key] = name, r.center
    # 先排除其他九宫格页面。常见的完整区域名不需要逐一做模糊匹配。
    names = {name for name, _ in labels.values()}
    if len(names.intersection(QUICK_NAV_REGIONS)) < 3:
        visible_regions = {region for region in QUICK_NAV_REGIONS
                           if any(_match(name, region) for name in names)}
        if len(visible_regions) < 3:
            return None
    tiles = []
    for (row, col), (name, center) in sorted(labels.items()):
        x0, x1 = 12 + _QUICK_NAV_COLUMN_WIDTH * col, _QUICK_NAV_COLUMN_WIDTH * (col + 1)
        y0, y1 = 102 + 279 * row, 368 + 279 * row
        edges = screen[y0 + 20:y1 - 20]
        lit = (np.mean(focus_mask(edges[:, x0 - 2:x0 + 10])) > .4
               and np.mean(focus_mask(edges[:, x1 - 10:x1 + 2])) > .4)
        tiles.append((name, center, bool(lit)))
    # Real point cards are ~291x130 at y=938, with only five lit rows in the old
    # 1060:1071 bottom probe. A single dim/antialiased row loses that focus. Match
    # both tall side edges instead; yellow artwork inside an unfocused card is not focus.
    mask = focus_mask(screen[925:1075])
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = [cv2.boundingRect(contour) for contour in contours]
    # The A hint interrupts the top edge; losing the bottom edge splits the
    # outline into two halves. Pair aligned tall halves before checking sides.
    halves = [box for box in boxes if 110 < box[3] < 145]
    for x, y, w, h in halves:
        for right, other_y, other_w, other_h in halves:
            if x < right and abs(y - other_y) < 15 and abs(h - other_h) < 25:
                boxes.append((x, y, right + other_w - x, max(h, other_h)))
    point_outlines = []
    for x, y, w, h in boxes:
        if not (260 < w < 315 and 110 < h < 145 and 930 <= y + 925 <= 950):
            continue
        if outlined(mask, y + 20, y + h - 20, x, x + 7) and outlined(mask, y + 20, y + h - 20, x + w - 7, x + w):
            point_outlines.append((x, y + 925, w, h))
    points = sorted(((_text(r.data), r.center,
                      any(x + 15 < r.center.x < x + w - 15 and y + 85 < r.center.y < 1075
                          for x, y, w, h in point_outlines))
                     for r in point_rows),
                    key=lambda p: p[1].x)
    return dict(dialog=False, tiles=tiles, points=points)


QUICK_NAV_REGIONS = (
    '布凯斯特城区', '[管制区]布亚斯特', '[空洞]斯卡莫空洞',
    '布亚斯特城区', '维尔乌姆城区', '奥蒙德研究站',
    '澄辉坪', '[空洞]航天城', '录像店',
    '六分街', '热望角', 'HIA俱乐部',
    '斯科特哨站', '光映广场', '绮梦度假村',
    '黑雁工地旧址', '芭莱大厦前', '野火镇',
    'HAND总部', '厄匹斯港', '星环',
)
"""Region names used to identify the quick-navigation page, independent of their order."""


def _search_quick_nav_region(op, tiles, current):
    names = ', '.join(name for name, _, _ in tiles)
    if not any(_match(name, op.area_name) for name in QUICK_NAV_REGIONS):
        return op.round_fail(f'快捷导航中没有区域 {op.area_name}：{names}')

    # Focus can move within the same viewport before the page starts scrolling.
    seen = (_quick_nav_cell(current[1]), tuple((_quick_nav_cell(center), name) for name, center, _ in tiles))
    direction, prior, unchanged, presses = getattr(op, '_quick_nav_region_search', ('right', None, 0, 0))
    unchanged = unchanged + 1 if seen == prior else 0
    max_presses = _QUICK_NAV_COLUMNS - 1 + _QUICK_NAV_EDGE_RETRIES
    if unchanged >= _QUICK_NAV_EDGE_RETRIES or presses >= max_presses:
        if direction == 'left':
            return op.round_fail(f'快捷导航中没有区域 {op.area_name}：{names}')
        direction, unchanged, presses = 'left', 0, 0
    if not _press(op, 'dpad_' + direction):
        return _move_failed(op, '快捷导航区域切换未送达')
    op._quick_nav_region_search = direction, seen, unchanged, presses + 1
    return op.round_wait(f'手柄向{"右" if direction == "right" else "左"}查找区域：{current[0]} → {op.area_name}', wait=.6)


def leave_quick_nav(op, screen):
    """B out of 快捷导航 back to the map; None once the map itself is showing."""
    if quick_nav_state(op, screen) is None:
        return None
    presses = getattr(op, '_quick_nav_leaves', 0)
    if presses >= 4:
        return op.round_fail('手柄退出快捷导航未生效')
    if not _press(op, 'back'):
        return op.round_fail('退出快捷导航未送达')
    op._quick_nav_leaves = presses + 1
    return op.round_wait('手柄退出快捷导航，改用地图图标', wait=.8)


def quick_nav(op, screen, *, grid=_UNSET):
    """Teleport to op.area_name / op.tp_name by name: map → 快捷导航 → region → point → 确认.

    Each press needs the current focus verified on a fresh frame; the final confirm is only
    pressed on the dialog that a verified press on the target point opened.
    """
    steps = getattr(op, '_quick_nav_steps', 0)
    # Allow both the seven-column grid and the longer point strip to be swept in both directions.
    if steps >= 72:
        return op.round_fail(f'快捷导航未能到达 {op.area_name} / {op.tp_name}')
    op._quick_nav_steps = steps + 1
    confirms = getattr(op, '_quick_nav_confirms', 0)
    state = _get_quick_nav_state(op, screen, grid=grid)
    if state is None:
        in_map = map_state(op, screen, grid=None) is not None
        if in_map:
            if confirms:
                return op.round_fail('确认传送后仍停留在地图，未核验传送')
            opens = getattr(op, '_quick_nav_opens', 0)
            if opens >= 3:
                return op.round_fail('手柄打开快捷导航未生效')
            op._quick_nav_chosen = None
            if not _press(op, 'start'):
                return _move_failed(op, '打开快捷导航未送达')
            op._quick_nav_opens = opens + 1
            return op.round_wait('手柄打开快捷导航，等待实际画面', wait=1.2)
        if confirms:
            return op.round_success(f'已确认传送至 {op.area_name} / {op.tp_name}，等待加载')
        return op.round_wait('未核验地图或快捷导航画面，未操作', wait=.8)
    if state['dialog']:
        if getattr(op, '_quick_nav_chosen', None) != op.tp_name:
            if not _press(op, 'back'):
                return op.round_fail('关闭传送确认未送达')
            return op.round_wait('关闭未经核验的传送确认', wait=.8)
        if confirms >= 3:
            return op.round_fail(f'{op.tp_name} 的传送确认未生效')
        if not state['confirm_focused']:
            if not _press(op, 'dpad_right'):
                return _move_failed(op, '传送确认焦点切换未送达')
            return op.round_wait('手柄移至确认按钮', wait=.6)
        if not _press(op, 'confirm'):
            op.__dict__.pop('_quick_nav_confirms', None)
            op._quick_nav_chosen = None
            return op.round_fail('手柄传送确认未送达')
        op._quick_nav_confirms = confirms + 1
        return op.round_wait(f'手柄确认传送至 {op.area_name} / {op.tp_name}，等待实际画面', wait=2)
    op._quick_nav_chosen = None
    if confirms:
        op.__dict__.pop('_quick_nav_confirms', None)
        return op.round_fail('确认传送后仍在快捷导航，未核验传送')
    names = ', '.join(name for name, _, _ in state['tiles'])
    target_tile = next((t for t in state['tiles'] if _match(t[0], op.area_name)), None)
    lit_tiles = [t for t in state['tiles'] if t[2]]
    focused_points = [p for p in state['points'] if p[2]]
    if len(lit_tiles) != 1 or len(focused_points) > 1:
        return op.round_wait(f'快捷导航焦点未唯一核验，未操作：{names}', wait=.6)
    if focused_points:
        # The page may open with focus already on a tracked region's point strip.
        if lit_tiles[0] is not target_tile:
            if not _press(op, 'back'):
                return op.round_fail('退出传送点列表未送达')
            op._quick_nav_pending_area = None
            op.__dict__.pop('_quick_nav_strip', None)
            op.__dict__.pop('_quick_nav_strip_direction', None)
            op.__dict__.pop('_quick_nav_focus_history', None)
            return op.round_wait('点位列表不属于目标区域，返回区域选择', wait=.8)
        op.__dict__.pop('_quick_nav_region_search', None)
        op._quick_nav_pending_area = op.area_name
        op._quick_nav_pending_waits = 0
        current = focused_points[0]
        if _match(current[0], op.tp_name):
            if not _press(op, 'confirm'):
                return op.round_fail('传送点选择未送达')
            op._quick_nav_chosen = op.tp_name
            return op.round_wait(f'手柄选择传送点 {op.tp_name}，等待传送确认', wait=1.2)
        wanted = next((p for p in state['points'] if _match(p[0], op.tp_name)), None)
        if wanted is not None:
            op.__dict__.pop('_quick_nav_focus_history', None)
            direction = 'right' if wanted[1].x > current[1].x else 'left'
        else:
            # Off-screen points scroll in; sweep right first, then left once the strip stops moving.
            visible = tuple(p[0] for p in state['points'])
            seen = visible, current[0], round(current[1].x / 30)
            prior, unchanged = getattr(op, '_quick_nav_strip', (None, 0))
            unchanged = unchanged + 1 if seen == prior else 0
            direction = getattr(op, '_quick_nav_strip_direction', 'right')
            # Short strips wrap instead of stopping at the edge. Require two full
            # passes over the same visible cards before trying the map icons.
            if prior is None or len(prior[0]) != len(visible):
                op._quick_nav_focus_history = []
            history = op.__dict__.setdefault('_quick_nav_focus_history', [])
            # OCR on the same card can vary between frames.
            cursor = state['points'].index(current)
            if not history or history[-1] != cursor:
                history.append(cursor)
            count = len(visible)
            del history[:-2 * count]
            if (count >= 2 and len(history) >= 2 * count
                    and history[-count:] == history[-2 * count:-count]
                    and len(set(history[-count:])) == count):
                return op.round_fail(f'{op.area_name} 中没有传送点 {op.tp_name}：{", ".join(visible)}')
            if unchanged >= 6:
                if direction == 'left':
                    return op.round_fail(f'{op.area_name} 中没有传送点 {op.tp_name}：{", ".join(visible)}')
                direction, unchanged = 'left', 0
                history.clear()
            op._quick_nav_strip = (seen, unchanged)
            op._quick_nav_strip_direction = direction
        if not _press(op, 'dpad_' + direction):
            return _move_failed(op, '传送点切换未送达')
        return op.round_wait(f'手柄查找传送点：{current[0]} → {op.tp_name}', wait=.6)
    current = lit_tiles[0]
    if target_tile is None:
        return _search_quick_nav_region(op, state['tiles'], current)
    if current is target_tile:
        if getattr(op, '_quick_nav_pending_area', None) == op.area_name:
            waits = getattr(op, '_quick_nav_pending_waits', 0) + 1
            op._quick_nav_pending_waits = waits
            if waits < 3:
                return op.round_wait('等待目标区域点位焦点核验，未重复确认区域', wait=.6)
            refocuses = getattr(op, '_quick_nav_refocuses', 0)
            if refocuses >= 3:
                return op.round_fail(f'{op.area_name} 选择后未核验传送点焦点')
            # A can be consumed by a page/input-mode transition. Move focus
            # instead of confirming a point whose outline is unreadable.
            if not _press(op, 'dpad_right'):
                return _move_failed(op, '快捷导航焦点切换未送达')
            op._quick_nav_refocuses = refocuses + 1
            op._quick_nav_pending_waits = 0
            return op.round_wait('区域选择未切换到点位，重新核验快捷导航焦点', wait=.6)
        if not _press(op, 'confirm'):
            return op.round_fail('快捷导航区域选择未送达')
        op._quick_nav_pending_area = op.area_name
        op._quick_nav_pending_waits = 0
        return op.round_wait(f'手柄选择区域 {op.area_name}，等待传送点列表', wait=1.2)
    # A fresh, uniquely focused different region proves that the previous
    # region confirmation no longer describes the current input focus.
    op._quick_nav_pending_area = None
    op._quick_nav_pending_waits = 0
    dx, dy = target_tile[1].x - current[1].x, target_tile[1].y - current[1].y
    direction = ('down' if dy > 0 else 'up') if abs(dy) > 140 else ('right' if dx > 0 else 'left')
    if not _press(op, 'dpad_' + direction):
        return _move_failed(op, '快捷导航区域切换未送达')
    return op.round_wait(f'手柄选择区域：{current[0]} → {op.area_name}', wait=.6)
