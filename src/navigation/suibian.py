"""Verified controller flows for 随便观; its pages ignore window-message clicks.

Every press follows a page and focus read on the current frame. Counters bound each
flow, so an unexpected page ends it instead of pressing on.
"""
import re
from difflib import SequenceMatcher

import numpy as np

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.log_utils import log
from src.controls.gamepad import press as pad
from src.navigation.common import bump, in_rect, lit, norm_text, ocr_rows, slice_bounds
from src.navigation.menus import focus_mask, label_focused
from src.navigation.suibian_craft import craft_start_button, read_craft_order
from src.navigation.suibian_orders import (free_refresh_button, period_progress, period_submit_button,
                                          read_period_order)
from src.navigation.suibian_sales import (SHELF_X, empty_shelves, pickup_button_visible, read_sale_offer,
                                         sale_started, shelf_number)
from zzz_od.application.suibian_temple.suibian_temple_config import CraftBudget
from zzz_od.operation.zzz_operation import ZOperation

DURATIONS = ('3分钟', '15分钟', '1小时', '2小时', '6小时', '12小时', '20小时')
LOCATIONS = tuple(f'{area}{i}' for area in ('制造区', '社区旧址', '科研院旧址') for i in (1, 2, 3))


class SuibianPadFlow(ZOperation):
    """One looping node that runs `step(op, screen)` until it succeeds or fails."""

    def __init__(self, ctx, name, step, **state):
        ZOperation.__init__(self, ctx, op_name=name)
        self._step = step
        self.__dict__.update(state)

    @operation_node(name='手柄流程', is_start_node=True, node_max_retry_times=12, timeout_seconds=300)
    def run_step(self) -> OperationRoundResult:
        return self._step(self, self.last_screenshot)


def _text(value):
    return norm_text(value)


def _find(rows, word, rect=None):
    return next((r for r in rows if word in _text(r.data)
                 and (rect is None or in_rect(r.center, rect))), None)


_slice = slice_bounds  # 兼容旧名（测试直接导入）


def _guide(op, rows):
    """First-visit tutorials block every page with 「A 下一步」; advance them, logging what they say.

    The user asked for unexpected windows to be closed and the task continued. A guide can
    walk through a real action (the 开物 guide researches its first good), so this is bounded.
    """
    step = _find(rows, '下一步', Rect(1560, 70, 1860, 140))
    if step is None:
        return None
    if bump(op,'_guide_steps', 20):
        return op.round_fail('新手引导步骤过多，请在游戏中手动完成')
    text = next((_text(r.data) for r in rows if r.center.y < 75 and r.center.x > 900), '')
    log.info('随便观新手引导：%s', text)
    if not pad(op.ctx, 'a'):
        return op.round_retry('引导按键未送达，重新核对引导', wait=.6)
    return op.round_wait(f'手柄推进新手引导：{text}', wait=1.2)


def is_entry(rows):
    return _find(rows, '邻里街坊') is not None and (_find(rows, '派驻邦布') or _find(rows, '经营方针')) is not None


def entry_tile_focused(screen, label):
    """经营 / 游历 tiles light both side edges ±108 px around their label when focused."""
    mask = focus_mask(screen)
    x, y = label.center.x, label.center.y
    y0, y1 = slice_bounds(mask.shape[0], y-90, y+10)

    def edge(dx):
        values = []
        for d in (dx-4, dx, dx+4):
            x0, x1 = slice_bounds(mask.shape[1], x+d-4, x+d+4)
            part = mask[y0:y1, x0:x1]
            values.append(float(np.mean(part)) if part.size else 0.0)
        return max(values)
    return edge(-108) > .25 and edge(108) > .25


def open_entry_tile(op, screen, rows, name):
    """Move the entry focus onto 经营/游历 and press A; None while not on the entry page."""
    tiles = {_text(r.data): r for r in rows if 1240 < r.center.x < 1700 and 560 < r.center.y < 615
             and _text(r.data) in ('经营', '游历')}
    if len(tiles) != 2:
        return None
    focused = [name_ for name_, r in tiles.items() if entry_tile_focused(screen, r)]
    attempts = getattr(op, '_entry_presses', 0)
    if attempts >= 4:
        return op.round_fail(f'手柄打开{name}未生效')
    if focused == [name]:
        key, status = 'a', f'手柄打开{name}，等待实际画面'
    elif len(focused) != 1:
        key, status = 'dpad_down', '手柄显示随便观焦点'
    else:
        key = 'dpad_right' if tiles[name].center.x > tiles[focused[0]].center.x else 'dpad_left'
        status = f'手柄选择{name}'
    if not pad(op.ctx, key):
        return op.round_retry('随便观入口操作未送达，重新核对焦点', wait=.6)
    op._entry_presses = attempts + 1
    return op.round_wait(status, wait=1.5 if key == 'a' else .8)


def arrival_step(op, screen):
    """After the teleport: close the daily 经营日志 popup until the entry page is verified."""
    rows = ocr_rows(op, screen)
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    if is_entry(rows):
        return op.round_success('随便观-入口')
    if bump(op,'_arrival_rounds', 12):
        return op.round_fail('未核验随便观入口画面')
    reward = hosting_reward(op, rows)
    if reward and label_focused(screen, reward.center):
        if not pad(op.ctx, 'a'):
            return op.round_fail('托管收益按键未送达')
        op._hosting_received = _text(reward.data) == '领取收益'
        return op.round_wait('领取托管收益', wait=1.2)
    if _find(rows, '经营日志') and _find(rows, '7天内不再自动弹出'):
        pad(op.ctx, 'b')
        return op.round_wait('手柄关闭经营日志弹窗', wait=1.2)
    return op.round_wait('等待随便观入口画面', wait=1)


def _hosting_active(rows):
    return any(_text(r.data) in ('托管中', '自动托管中', '停止托管', '可关闭自动托管进行手动操作')
               for r in rows)


def hosting_reward(op, rows):
    """只领取托管收益，不据此开始或停止托管。"""
    labels = {_text(r.data) for r in rows}
    if labels.intersection(('停止托管', '开始托管', '自动托管', '自动托管中', '经营日志')):
        name = '领取收益'
        if getattr(op, '_hosting_received', False):
            return None
    elif getattr(op, '_hosting_received', False) and labels.intersection(('获得', '获得奖励')):
        name = '确认'
    else:
        return None
    buttons = [r for r in rows if _text(r.data) == name]
    return buttons[0] if len(buttons) == 1 else None


def auto_manage_step(op, screen):
    """读取游戏内托管状态。保留已开启的托管，未开启时执行手动经营。"""
    rows = ocr_rows(op, screen)
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    if bump(op,'_manage_rounds', 12):
        return op.round_fail('经营方针画面未核验')
    reward = hosting_reward(op, rows)
    if reward and label_focused(screen, reward.center):
        if not pad(op.ctx, 'a'):
            return op.round_fail('托管收益按键未送达')
        op._hosting_received = _text(reward.data) == '领取收益'
        return op.round_wait('领取托管收益', wait=1.2)
    log_tab = _find(rows, '经营日志', Rect(1150, 90, 1750, 190))
    if log_tab is not None:
        op._manage_locked = _find(rows, 'LOCKED', Rect(1350, 90, 1750, 190)) is not None
        op._hosting = not op._manage_locked and _hosting_active(rows)
        pad(op.ctx, 'b')
        return op.round_wait('已读取自动托管状态，关闭经营方针', wait=1.2)
    if is_entry(rows):
        if _hosting_active(rows) or getattr(op, '_hosting', False):
            return op.round_success('自动托管中')
        locked = getattr(op, '_manage_locked', None)
        if locked is not None:
            log.info('随便观：%s，执行手动经营流程', '自动托管未解锁（随便观 Lv.35）' if locked else '未检测到托管中')
            return op.round_success('未开启自动托管')
        if bump(op,'_manage_opens', 3):
            return op.round_fail('手柄打开经营方针未生效')
        pad(op.ctx, 'x')
        return op.round_wait('手柄打开经营方针', wait=1.5)
    if _find(rows, '未满足解锁条件'):
        op._manage_locked = True
        pad(op.ctx, 'a')
        return op.round_wait('关闭未解锁提示', wait=1)
    return op.round_wait('等待经营方针画面', wait=.8)


def _squads(rows):
    """('游历小队：n/m') -> (n, m): squads out, squads owned."""
    result = None
    for r in rows:
        if r.center.y >= 80:
            continue
        match = re.search(r'游历小队[:：]?(\d)/(\d)(?!\d)', _text(r.data))
        if match:
            out, owned = map(int, match.groups())
            if owned == 0 or out > owned or result not in (None, (out, owned)):
                return None
            result = out, owned
    return result


def _location_name(text):
    """OCR reads the stylised labels loosely (製造区1, 科研院旧址 without its digit)."""
    text = text.replace('製', '制')
    # 地图平移会裁掉左侧文字。仅在带编号的残余名称能唯一确定地点时合并。
    if len(text) >= 3 and text[-1].isdigit():
        matches = [name for name in LOCATIONS if name.endswith(text)]
        if len(matches) == 1:
            return matches[0]
    best = max(LOCATIONS, key=lambda name: SequenceMatcher(None, text, name).ratio())
    # Keep the read text as identity: a label missing its digit must not merge with another.
    return best if text == best else text if SequenceMatcher(None, text, best).ratio() >= .75 else None


def adventure_locations(screen, rows):
    """Location labels on the 游历 map: (name, center, unlocked, focused)."""
    mask = focus_mask(screen)
    pills = [r for r in rows if re.search(r'K.?D', _text(r.data).upper())]
    result = []
    for r in rows:
        name = _location_name(_text(r.data))
        if name is None:
            continue
        x, y = r.center.x, r.center.y
        locked = any(abs(p.center.x - x) < 120 and 40 < y - p.center.y < 130 for p in pills)
        # The focused location carries chevrons on both sides of its pill.
        top, bottom = slice_bounds(mask.shape[0], y-120, y-40)
        left0, left1 = slice_bounds(mask.shape[1], x-210, x-140)
        right0, right1 = slice_bounds(mask.shape[1], x+140, x+210)
        focused = (mask[top:bottom, left0:left1].sum() > 300
                   and mask[top:bottom, right0:right1].sum() > 300)
        result.append((name, r.center, not locked, bool(focused)))
    return result


def _red_badge(part):
    return ((part[:, :, 0] > 175) & (part[:, :, 1] < 65) & (part[:, :, 2] < 65)).sum() >= 75


def _trip_markers(screen, locations, out):
    """绿色编号配红叹号表示可收获，橙色编号表示游历中。地图平移时只看完整标记。"""
    ready, active = set(), set()
    for name, point, unlocked, _ in locations:
        if not unlocked:
            continue
        x, y = point.x, point.y
        if y < 158 or x < 90 or x + 90 > screen.shape[1]:
            continue
        badge = _red_badge(screen[y - 158:y - 120, max(0, x - 126):x - 86])
        if badge:
            strip = screen[y - 156:y - 122, x - 88:x + 88].astype(np.int16)
            green = ((strip[:, :, 1] > 80) & (strip[:, :, 1] > strip[:, :, 0] + 25)
                     & (strip[:, :, 1] > strip[:, :, 2] + 45))
            if green.sum() >= 220:
                ready.add(name)
            continue
        orange = 0
        for cx in (x - 69, x - 23, x + 23, x + 69):
            part = screen[y - 152:y - 124, cx - 14:cx + 14]
            pixels = ((part[:, :, 0] > 185) & (part[:, :, 1] > 76) & (part[:, :, 1] < 165)
                      & (part[:, :, 2] < 55))
            orange += pixels.sum() >= 165
        if orange == 1:
            active.add(name)
    # 只有所有占用名额都对应橙色编号，且右上角小队列表也无收获提示，才可跳过巡图。
    if ready or len(active) != out or _red_badge(screen[:40, 1475:1560]):
        active.clear()
    return ready, active


def _panel_button(rows):
    for word in ('可收获', '提前收获', '派遣'):
        row = _find(rows, word, Rect(1380, 860, 1700, 950))
        if row is not None and (word != '派遣' or _text(row.data) == '派遣'):
            return word
    return None


def duration_tiles(screen, rows):
    """Duration tiles in 游历时间选择: (label, center, unlocked, focused)."""
    mask = focus_mask(screen)
    tiles = []
    for r in rows:
        name = _text(r.data)
        if name not in DURATIONS or not (480 < r.center.y < 760):
            continue
        x, y = r.center.x, r.center.y
        y0, y1 = slice_bounds(screen.shape[0], y-12, y+12)
        x0, x1 = slice_bounds(screen.shape[1], x-30, x+30)
        text = screen[y0:y1, x0:x1].max(axis=2)
        unlocked = bool(text.size) and float(np.percentile(text, 95)) > 180  # locked labels are grey
        focused = lit(mask, x-140, x-128, y-50, y+50, .3) and lit(mask, x+128, x+140, y-50, y+50, .3)
        tiles.append((name, r.center, unlocked, focused))
    return tiles


def choose_trip_time(tiles, wanted):
    if wanted not in DURATIONS:
        return None
    fitting = [t for t in tiles if t[2] and DURATIONS.index(t[0]) <= DURATIONS.index(wanted)]
    if not fitting or len({t[0] for t in fitting}) != len(fitting):
        return None
    return max(fitting, key=lambda t: DURATIONS.index(t[0]))


def _choose_duration(op, screen, rows):
    tiles = duration_tiles(screen, rows)
    focused = [t for t in tiles if t[3]]
    wanted = getattr(op, 'duration', None)
    target = choose_trip_time(tiles, wanted) if op.dispatch else None
    if not target:
        if not bump(op, '_duration_no_fit', 1):
            return op.round_wait('核对可用游历时间', wait=.6)
        if not pad(op.ctx, 'b'):
            return op.round_retry('退出游历时间选择未送达，重新核对时长', wait=.6)
        op._duration_blocked = True
        return op.round_wait('没有符合配置的时长，跳过派遣', wait=1)
    op._duration_no_fit = 0
    if len(focused) != 1:
        return op.round_retry('游历时间选项或焦点未核验，未操作', wait=.6)
    current = focused[0]
    if current[0] == target[0]:
        if not pad(op.ctx, 'a'):
            return op.round_retry('游历时间确认未送达，重新核对时长', wait=.6)
        if target[0] != wanted:
            log.info('随便观：%s未开放，使用%s', wanted, target[0])
        op._duration_chosen = target[0]
        op._duration_warned = False
        return op.round_wait(f'手柄确认游历时间 {target[0]}', wait=1.2)
    dx, dy = target[1].x - current[1].x, target[1].y - current[1].y
    key = ('dpad_down' if dy > 0 else 'dpad_up') if abs(dy) > 60 else ('dpad_right' if dx > 0 else 'dpad_left')
    if not pad(op.ctx, key):
        return op.round_retry('游历时间选择未送达，重新核对焦点', wait=.6)
    return op.round_wait(f'手柄选择游历时间：{current[0]} → {target[0]}', wait=.6)


def duration_warning_buttons(rows):
    title = _find(rows, '邦布电量不足', Rect(830, 465, 1090, 525))
    message = _find(rows, '部分邦布的电量无法进行当前时间的游历', Rect(745, 530, 1175, 575))
    cancel = _find(rows, '取消', Rect(735, 610, 915, 685))
    confirm = _find(rows, '确认', Rect(1040, 610, 1235, 685))
    if (not title or _text(title.data) != '邦布电量不足' or not message or not cancel or not confirm
            or not re.fullmatch(r'部分邦布的电量无法进行当前时间的游历[，,]是否继续选择该游历时间[?？]?',
                                _text(message.data))
            or _text(cancel.data) != '取消' or _text(confirm.data) != '确认'):
        return None
    return confirm.center, cancel.center


def _duration_warning(op, screen, rows):
    """选时后有低电量邦布时出现。仅同意保留所选时间，派遣仍需重新配队并核价。"""
    previous = op.__dict__.pop('_duration_warning', None)
    if not _find(rows, '邦布电量不足', Rect(830, 465, 1090, 525)):
        return None
    current = getattr(op, '_current', None)
    duration = getattr(op, '_duration_chosen', None)
    buttons = duration_warning_buttons(rows)
    if (not op.dispatch or not current or duration not in DURATIONS or getattr(op, '_auto_chosen', False)
            or current in getattr(op, '_dispatched', set()) or getattr(op, '_duration_warned', False)
            or not buttons or not label_focused(screen, buttons[0]) or label_focused(screen, buttons[1])):
        return op.round_retry('未核验游历选时提示，未操作', wait=.6)
    if previous != (current, duration):
        op._duration_warning = current, duration
        return op.round_wait(f'核对{duration}游历选时提示', wait=.5)
    if not pad(op.ctx, 'a'):
        return op.round_fail('保留游历时间未送达')
    op._duration_warned = True
    return op.round_wait(f'部分邦布电量不足，保留{duration}并重新配队', wait=1)


def adventure_step(op, screen):
    """游历: claim returned squads and dispatch free squads to configured locations.

    State on `op`: claim, dispatch, duration (config text); _done (finished locations),
    _current (location whose panel is open), _results (what happened, for the log).
    """
    previous_exit = op.__dict__.pop('_map_exit', None)
    previous_panel = op.__dict__.pop('_panel_reading', None)
    rows = ocr_rows(op, screen)
    op._debug_counter = None
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    if bump(op, '_adventure_rounds', 30):
        return op.round_fail('游历连续 30 轮未完成新地点，已停止')
    op.__dict__.setdefault('_done', set())
    op.__dict__.setdefault('_results', [])
    warning = _duration_warning(op, screen, rows)
    if warning is not None:
        return warning
    if (_find(rows, '游历完成', Rect(750, 285, 1170, 415))
            and _find(rows, '确认', Rect(810, 725, 1110, 875))):
        if bump(op, '_claim_confirms', 2) or not pad(op.ctx, 'a'):
            return op.round_fail('未能关闭游历收获结果')
        if op._claim_confirms == 1:
            op._results.append(f'{getattr(op, "_current", "")}收获')
        return op.round_wait('手柄确认游历收获', wait=1.2)
    op._claim_confirms = 0
    if _find(rows, '游历时间选择'):
        return _choose_duration(op, screen, rows)
    if _find(rows, '未满足解锁条件') and _find(rows, '确认'):
        if bump(op, '_lock_dialogs', 3) or not pad(op.ctx, 'a'):
            return op.round_fail('未解锁提示未关闭')
        current = getattr(op, '_current', None)
        if current:
            op._results.append(f'{current}未解锁，跳过')
            op._done.add(current)
            op._current = None
            op._last_closed = current
        return op.round_wait('关闭未解锁提示', wait=1)
    squads = _squads(rows)
    if squads is not None:
        return _adventure_map(op, screen, rows, squads, previous_exit, previous_panel)
    if is_entry(rows):
        if getattr(op, '_left_map', False):
            return op.round_success('；'.join(op._results) or '没有可收获或可派遣的游历')
        result = open_entry_tile(op, screen, rows, '游历')
        return result if result is not None else op.round_retry('未核验随便观入口按钮', wait=.8)
    return op.round_wait('等待游历画面', wait=.8)


def _map_direction(origin, target):
    dx, dy = target.x - origin.x, target.y - origin.y
    if abs(dy) > abs(dx):
        return 'dpad_down' if dy > 0 else 'dpad_up'
    return 'dpad_right' if dx > 0 else 'dpad_left'


def _adventure_levels(screen):
    available, selected = [], []
    for level, x in enumerate((1425, 1526, 1626, 1727), 1):
        red, green, blue = np.median(screen[112:134, x - 34:x + 33], axis=(0, 1))
        if red > 205 and green > 165 and blue < 75:
            selected.append(level)
            available.append(level)
        elif red > 140 and green > 110 and red - blue > 40:
            available.append(level)
    return available, selected[0] if len(selected) == 1 else None


def _trip_seconds(text):
    match = re.fullmatch(r'剩[余餘](?:(\d+)时)?(?:(\d+)分)?(?:(\d+)秒)?', text)
    if match:
        hours, minutes, seconds = (int(n or 0) for n in match.groups())
        return (hours * 60 + minutes) * 60 + seconds
    return None


def _dispatch_quote(op, screen, rows):
    if _find(rows, '邦布电量不足', Rect(1290, 830, 1730, 900)):
        return None
    times = [_trip_seconds(_text(r.data)) for r in rows
             if in_rect(r.center, Rect(1280, 375, 1580, 450)) and '剩' in _text(r.data)]
    wanted = dict(zip(DURATIONS, (180, 900, 3600, 7200, 21600, 43200, 72000))).get(op._duration_chosen)
    if not wanted or times != [wanted]:
        return None
    costs = []
    for x in (1340, 1514, 1688):
        fields = sorted((r.center.x, _text(r.data)) for r in rows
                        if abs(r.center.x - x) < 78 and 550 < r.center.y < 600)
        part = screen[565:587, x + 15:x + 69]
        red = ((part[:, :, 0] > 150) & (part[:, :, 1] < 96) & (part[:, :, 2] < 96)).sum()
        if not fields and red < 15:
            continue
        if red <= 40:
            return None
        # 蓝色闪电可能被单独识别为“4”。保留电量数字本身的 4。
        if len(fields) >= 2 and fields[0][0] < x - 32 and fields[0][1] == '4':
            fields = fields[1:]
        raw = ''.join(text for _, text in fields)
        match = re.fullmatch(r'[+↑]?(\d+)[-−](\d+)', raw)
        if not match:
            # 整图会漏读靠右的第三只邦布。按原位置重读，红色消耗和白色电量分列。
            crops = sorted(ocr_rows(op, screen, Rect(x - 69, 555, x + 71, 600)), key=lambda r: r.center.x)
            if len(crops) == 2 and crops[0].center.x < x + 20 < crops[1].center.x:
                raw = _text(crops[0].data).rstrip('-−') + '-' + _text(crops[1].data).lstrip('-−')
                match = re.fullmatch(r'[+↑]?(\d+)[-−](\d+)', raw)
        if not match:
            return None
        energy, cost = match.groups()
        if len(energy) > 4 and energy.startswith('4'):
            energy = energy[1:]  # 闪电图标会被识别成前缀 4
        if not 0 < int(cost) <= int(energy) < 10000:
            return None
        if wanted in (180, 900, 72000) and int(cost) != wanted // 90:
            return None  # 实帧：3 分钟、15 分钟、20 小时每只分别扣 2、10、800
        costs.append((int(energy), int(cost)))
    return (wanted, tuple(costs)) if costs else None


def _finish_trip(op, name, note):
    """仅在关闭详情的按键送达或画面已返回地图时结算地点。"""
    if note:
        op._results.append(note)
    if name not in op._done:
        op._done.add(name)
        op._adventure_rounds = op._map_moves = 0
    op._last_closed = name
    op._current, op._duration_chosen, op._auto_chosen = None, None, False
    op._duration_blocked, op._duration_no_fit = False, 0
    op._level_noted, op._level_moves = False, 0
    op._closing_trip = None


def _close_trip(op, current, note):
    if not pad(op.ctx, 'b'):
        op._closing_trip = (current, note)
        return op.round_retry('关闭游历详情未送达，重新核对地图', wait=.6)
    _finish_trip(op, current, note)
    return op.round_wait(f'{current} 已处理，关闭详情', wait=1)


def _adventure_map(op, screen, rows, squads, previous_exit=None, previous_panel=None):
    out, owned = squads
    op._debug_counter = ('队伍', out, owned)
    panel = _find(rows, '探索进程')
    button = _panel_button(rows) if panel else None
    if panel and button is None:
        op._panel_reading = None
        return op.round_retry('等待游历详情按钮', wait=.6)
    current = getattr(op, '_current', None)
    missions = getattr(op, 'missions', None)
    requested = missions.get(current) if missions else None
    dispatch = (button == '派遣' and op.dispatch and out < owned
                and (missions is None or requested) and current not in getattr(op, '_dispatched', set()))
    levels, selected = _adventure_levels(screen) if dispatch and requested else ([], None)
    quote = _dispatch_quote(op, screen, rows) if dispatch and getattr(op, '_auto_chosen', False) else None
    reading = (button, out, owned, selected, tuple(levels), quote)
    if button is not None and previous_panel != reading:
        # The panel slides in and refreshes its button: act on a reading two frames agree on.
        op._panel_reading = reading
        return op.round_wait('等待游历详情稳定', wait=.5)
    op._panel_reading = None
    closing = getattr(op, '_closing_trip', None)
    if closing and button is not None:
        return _close_trip(op, *closing)
    if button is not None and current is not None:
        note = None
        if button == '可收获' and op.claim:
            if getattr(op, '_claims', 0) >= 6:
                return op.round_fail('游历收获未生效')
            if not pad(op.ctx, 'start'):
                return op.round_retry('游历收获未送达，重新核对详情', wait=.6)
            op._claims = getattr(op, '_claims', 0) + 1
            return op.round_wait(f'手柄收获 {current}', wait=1.5)
        if dispatch and getattr(op, '_duration_blocked', False):
            note = f'{current}没有符合配置的时长，跳过派遣'
            dispatch = False
        if dispatch and requested:
            target = max((n for n in levels if n <= requested), default=None)
            if not selected or not target:
                dispatch = False
                note = f'{current}子区域未核验，跳过派遣'
            elif target != selected:
                if getattr(op, '_level_moves', 0) >= 4:
                    dispatch = False
                    note = f'{current}子区域选择未生效，跳过派遣'
                else:
                    op._duration_chosen, op._auto_chosen = None, False
                    if not pad(op.ctx, 'rb' if target > selected else 'lb'):
                        return op.round_retry('切换游历子区域未送达，重新核对选区', wait=.6)
                    op._level_moves = getattr(op, '_level_moves', 0) + 1
                    return op.round_wait(f'选择{current}第{target}区', wait=.8)
            elif target != requested and not getattr(op, '_level_noted', False):
                op._level_noted = True
                op._results.append(f'{current}第{requested}区未解锁，使用第{target}区')
                log.info('随便观：%s', op._results[-1])
        if dispatch:
            if getattr(op, '_duration_chosen', None) is None:
                if not pad(op.ctx, 'a'):
                    return op.round_retry('打开游历时间选择未送达，重新核对详情', wait=.6)
                return op.round_wait('手柄打开游历时间选择', wait=1.2)
            if not getattr(op, '_auto_chosen', False):
                if not pad(op.ctx, 'y'):
                    return op.round_fail('自动选择邦布未送达')
                op._auto_chosen = True
                return op.round_wait('手柄自动选择邦布', wait=1)
            if quote:
                log.info('随便观游历预览 %s %s，邦布电量合计消耗 %d，分项 %s',
                         current, op._duration_chosen, sum(cost for _, cost in quote[1]), quote[1])
                if dry_run.checkpoint(op, '随便观-派遣'):
                    return op.round_fail('调试演练停止')
                op.__dict__.setdefault('_dispatched', set()).add(current)
                if not pad(op.ctx, 'start'):
                    return op.round_fail('派遣确认未送达')
                return op.round_wait(f'手柄派遣 {current}（{op._duration_chosen}）', wait=1.5)
            note = f'{current}时间或邦布电量未核验，跳过派遣'
        if current in getattr(op, '_dispatched', set()):
            note = f'{current}派遣' if button == '提前收获' else f'{current}派遣未生效'
        return _close_trip(op, current, note)
    if button is not None:
        if not pad(op.ctx, 'b'):
            return op.round_retry('关闭未经核验的详情未送达，重新核对', wait=.6)
        return op.round_wait('关闭未经核验的游历详情', wait=1)
    locations = adventure_locations(screen, rows)
    if closing:
        if not locations:
            return op.round_retry('等待核对游历详情关闭结果', wait=.6)
        marker = ('closing', current, squads)
        if previous_exit != marker:
            op._map_exit = marker
            return op.round_wait('再次核对游历详情关闭结果', wait=.6)
        _finish_trip(op, *closing)
        current = None
    ready, active = _trip_markers(screen, locations, out) if op.claim and out else (set(), set())
    needs_claim = op.claim and out > 0 and not active
    pending = [loc for loc in locations if loc[2] and loc[0] not in op._done and loc[0] not in active]
    if missions is not None and op.dispatch:
        sequence = list(missions)
        pending = [loc for loc in pending if loc[0] in missions or needs_claim]
        pending.sort(key=lambda loc: sequence.index(loc[0]) if loc[0] in missions else len(sequence))
    if ready:
        # 优先检查距焦点最近的可收获地点，实际收获仍须核对详情页。
        origin = next((loc[1] for loc in locations if loc[3]), None)
        pending.sort(key=lambda loc: ((loc[1].x - origin.x)**2 + (loc[1].y - origin.y)**2 if origin else 0)
                     if loc[0] in ready else float('inf'))
    finished = current is None and not needs_claim and (not op.dispatch or out == owned)
    if finished or not pending:
        if not locations:
            return op.round_retry('未识别游历地点', wait=.8)
        reading = squads, finished, active
        if previous_exit != reading:
            op._map_exit = reading
            return op.round_wait(f'游历小队 {out}/{owned}，再次核验本轮已完成', wait=.6)
        if getattr(op, '_map_backs', 0) >= 4:
            return op.round_fail('手柄返回随便观未生效')
        if not pad(op.ctx, 'b'):
            return op.round_retry('退出游历未送达，重新核对地图', wait=.6)
        op._map_backs = getattr(op, '_map_backs', 0) + 1
        if getattr(op, '_left_map', False):
            return op.round_wait('等待返回随便观', wait=1.2)
        op._left_map = True
        if active:
            op._results.append(f'{out} 支游历小队仍在途中')
        if missions and op.dispatch and out < owned:
            for name in missions:
                if name not in op._done and name not in active:
                    reason = '未解锁' if any(n == name and not unlocked for n, _, unlocked, _ in locations) else '未识别'
                    op._results.append(f'{name}{reason}，跳过派遣')
        return op.round_wait('游历处理完成，返回随便观', wait=1.2)
    focused = [loc for loc in locations if loc[3]]
    if not focused:
        # 详情关闭后地图会平移。按本帧的地点位置找方向，避免在最上方继续向上。
        last = getattr(op, '_last_closed', None)
        origin = next((loc[1] for loc in locations if loc[0] == last), None)
        directions = [_map_direction(origin, loc[1]) for loc in pending] if origin else ['dpad_up']
        tried = op.__dict__.setdefault('_focus_directions', set())
        for direction in directions:
            if direction not in tried:
                if not pad(op.ctx, direction):
                    return op.round_retry('唤起游历焦点未送达，重新核对地图', wait=.6)
                tried.add(direction)
                return op.round_wait('手柄显示游历地点焦点', wait=.8)
    if len(focused) != 1:
        return op.round_retry('游历地点焦点未核验，未操作', wait=.6)
    op._focus_directions = set()
    op._last_closed = None
    target, here = pending[0], focused[0]
    if here[0] == target[0]:
        if not pad(op.ctx, 'a'):
            return op.round_retry('打开游历地点未送达，重新核对焦点', wait=.6)
        op._current = target[0]
        return op.round_wait(f'手柄打开游历地点 {target[0]}', wait=1.2)
    if getattr(op, '_map_moves', 0) >= 8:
        return op.round_fail(f'手柄选择游历地点 {target[0]} 未生效')
    if not pad(op.ctx, _map_direction(here[1], target[1])):
        return op.round_retry('切换游历地点未送达，重新核对焦点', wait=.6)
    op._map_moves = getattr(op, '_map_moves', 0) + 1
    return op.round_wait(f'手柄选择游历地点：{here[0]} → {target[0]}', wait=.8)


def neighbourhood_focused(screen, label):
    """邻里街坊 tiles: a bright yellow outline ±162 px around the label; the panel itself is orange."""
    x, y = label.center.x, label.center.y
    top, bottom = slice_bounds(screen.shape[0], y-300, y-20)
    part = screen[top:bottom]
    yellow = focus_mask(part)

    def edge(dx):
        x0, x1 = slice_bounds(screen.shape[1], x+dx-5, x+dx+5)
        column = yellow[:, x0:x1]
        return bool(column.size) and float(np.mean(column)) > .25
    return edge(-162) and edge(162)


def open_neighbourhood(op, screen, rows, name):
    if is_entry(rows):
        if bump(op, '_street_opens', 3):
            return op.round_fail('手柄打开邻里街坊未生效')
        pad(op.ctx, 'start')
        return op.round_wait('手柄打开邻里街坊', wait=1.5)
    tiles = [r for r in rows if 640 < r.center.y < 720 and _text(r.data) in ('饮茶仙', '好物铺', '德丰大押', '邦巢')]
    wanted = [r for r in tiles if _text(r.data) == name]
    focused = [r for r in tiles if neighbourhood_focused(screen, r)]
    if len(tiles) < 2 or len(wanted) != 1 or len(focused) != 1:
        return op.round_retry('邻里街坊焦点未核验，未操作', wait=.6)
    if bump(op, '_street_moves', 6):
        return op.round_fail(f'手柄选择{name}未生效')
    if focused[0] is wanted[0]:
        if not pad(op.ctx, 'a'):
            return op.round_retry(f'打开{name}未送达，重新核对街坊焦点', wait=.6)
        op.shop_opened = True
        return op.round_wait(f'手柄打开{name}', wait=1.5)
    pad(op.ctx, 'dpad_left' if wanted[0].center.x < focused[0].center.x else 'dpad_right')
    return op.round_wait(f'手柄选择{name}', wait=.6)


def _leave_yum(op, reason):
    done = getattr(op, '_yum_completed', 0)
    op._yum_result = (f'已提交{done}单，' if done else '') + reason
    if bump(op, '_yum_backs', 4) or not pad(op.ctx, 'b'):
        return op.round_fail('手柄离开饮茶仙未生效')
    return op.round_wait(f'饮茶仙：{op._yum_result}，返回', wait=1.2)


def _period_step(op, screen, rows):
    cfg = getattr(op, 'config', None)
    progress = period_progress(rows)
    if progress is None:
        if (_find(rows, '邻里心愿', Rect(1260, 90, 1530, 180))
                and _find(rows, '定期采办', Rect(1560, 90, 1830, 180))
                and _find(rows, 'RB', Rect(1830, 90, 1910, 180))
                and not getattr(op, '_period_switched', False)):
            op._period_switched = True
            pad(op.ctx, 'rb')
            return op.round_wait('切换至定期采办', wait=1.2)
        return _leave_yum(op, '定期采办入口未核验')
    if progress[0] == progress[1]:
        return _leave_yum(op, '定期采办已达上限')
    order = read_period_order(rows, screen, gamepad=True)
    if getattr(cfg, 'yum_cha_submit_enabled', False) is not True:
        reason = '材料不足' if order and not order.sufficient else '未开启提交'
        return _leave_yum(op, f'定期采办{reason}')
    button = period_submit_button(rows, screen, gamepad=True)
    previous = op.__dict__.pop('_yum_quote', None)
    if not order:
        if bump(op, '_yum_unread', 3):
            return _leave_yum(op, '订单或材料未核验')
        return op.round_wait('核对定期采办订单', wait=.6)
    op._yum_unread = 0
    if previous != (order, button):
        op._yum_quote = order, button
        return op.round_wait(f'核对定期采办 {order.name}', wait=.6)
    seen = op.__dict__.setdefault('_yum_seen', set())
    if order.name in seen or len(seen) >= 15:
        if (getattr(cfg, 'yum_cha_sin_period_refresh', False) is True and free_refresh_button(rows)
                and not getattr(op, '_yum_refreshed', False)):
            if dry_run.checkpoint(op, '随便观-刷新采办'):
                return op.round_fail('调试演练停止')
            op._yum_refreshed = True
            if not pad(op.ctx, 'y'):
                return op.round_fail('免费刷新未送达')
            return op.round_wait('免费刷新定期采办', wait=1.2)
        return _leave_yum(op, '定期采办检查完毕')
    seen.add(order.name)
    if order.sufficient and button:
        if dry_run.checkpoint(op, '随便观-提交采办'):
            return op.round_fail('调试演练停止')
        op._yum_pending = order
        if not pad(op.ctx, button):
            return op.round_fail('定期采办提交未送达')
        return op.round_wait(f'提交定期采办 {order.name}', wait=1.2)
    if not pad(op.ctx, 'dpad_down'):
        return op.round_fail('切换定期采办订单未送达')
    return op.round_wait(f'检查下一单，跳过{order.name}', wait=.7)


def yum_cha_step(op, screen):
    """仅提交核验过的定期采办，邻里心愿和付费刷新保持原状。"""
    rows = ocr_rows(op, screen)
    if getattr(op, '_yum_result', None) is not None:
        return back_to_entry(op, rows, op._yum_result)
    pending = getattr(op, '_yum_pending', None)
    if pending:
        progress = period_progress(rows)
        before, total = pending.progress
        if progress == (min(before + pending.reward, total), total):
            op._yum_completed = getattr(op, '_yum_completed', 0) + 1
            op._yum_pending = None
            op._yum_checks = 0
        elif bump(op, '_yum_checks', 4):
            return _leave_yum(op, '提交结果未核验')
        elif (_find(rows, '获得', Rect(730, 350, 1210, 470))
              and _find(rows, '确认', Rect(740, 650, 1180, 830))
              and any(_text(r.data) == str(pending.reward) and 500 < r.center.y < 650 for r in rows)):
            pad(op.ctx, 'a')
            return op.round_wait('确认定期采办奖励', wait=1)
        else:
            return op.round_wait('核对定期采办进度', wait=.6)
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    if bump(op,'_yum_rounds', 55):
        return op.round_fail('饮茶仙处理轮数过多，已停止')
    tiles = [r for r in rows if 640 < r.center.y < 720 and _text(r.data) in ('饮茶仙', '好物铺', '德丰大押', '邦巢')]
    if _find(rows, '邻里心愿', Rect(1250, 80, 1900, 180)) or _find(rows, '定期采办', Rect(1250, 80, 1900, 180)):
        return _period_step(op, screen, rows)
    op.__dict__.pop('_yum_quote', None)
    if len(tiles) >= 2 or is_entry(rows):
        return open_neighbourhood(op, screen, rows, '饮茶仙')
    return op.round_wait('等待饮茶仙画面', wait=.8)


_PAGES = {'制造': '制造坊', '售卖': '售卖铺', '开物': '开物'}
_PAGE_SIDES = {'制造坊': ('开物', '售卖'), '售卖铺': ('制造', '开物'), '开物坊': ('售卖', '制造')}


def manage_page(rows):
    """中间招牌与至少一个相邻页名称一致才接受，标签冲突时等待新帧。"""
    titles, left, right = set(), set(), set()
    for r in rows:
        name = _text(r.data).replace('製', '制')
        x, y = r.center.x, r.center.y
        if 1380 < x < 1600 and 480 < y < 530 and name in _PAGE_SIDES:
            titles.add(name)
        if name in _PAGES and 485 < y < 557:
            if x < 260:
                left.add(name)
            elif x > 1650:
                right.add(name)
    if len(titles) != 1 or not (left or right):
        return None
    title = titles.pop()
    expected_left, expected_right = _PAGE_SIDES[title]
    if left - {expected_left} or right - {expected_right}:
        return None
    return title, expected_left, expected_right


def card_focused(screen, label):
    """经营 cards: the focused card's side edges turn bright yellow; the page itself is orange."""
    x = label.center.x
    part = screen[300:800]
    # 边缘在亮黄和黄绿色之间脉动。未选中的装饰边只有 1~2 列宽。
    yellow = focus_mask(part) & (part[:, :, 2] < 45)
    column = yellow.mean(axis=0)
    def edge(x0, x1):
        return np.count_nonzero(column[max(0, x0):max(0, x1)] > .55) >= 4
    return edge(x - 240, x - 195) and edge(x + 195, x + 240)


def goto_manage_page(op, screen, rows, target):
    """From the entry or any 经营 page to the target sub-page (制造坊 / 售卖铺); None once there."""
    page = manage_page(rows)
    if page is not None:
        if page[0] == target:
            return None
        if getattr(op, '_page_switches', 0) >= 4:
            return op.round_fail(f'手柄切换到{target}未生效')
        button = 'lb' if _PAGES[page[1]] == target else 'rb'
        if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, button) is False:
            return op.round_retry('切换经营页面受阻，重新核验招牌', wait=.5)
        op._page_switches = getattr(op, '_page_switches', 0) + 1
        return op.round_wait(f'手柄切换经营页面：{page[0]} → {target}', wait=1.2)
    cards = [r for r in rows if 680 < r.center.y < 730 and _text(r.data) in ('开物清单', '制造台', '货架')]
    if len(cards) == 3:
        wanted = next((r for r in cards
                       if _text(r.data) == {'制造坊': '制造台', '售卖铺': '货架'}[target]), None)
        if wanted is None or len({_text(r.data) for r in cards}) != 3:
            # OCR merged one card with its neighbour and dropped another: decide on a new frame.
            return op.round_retry(f'未识别{target}卡片，未操作', wait=.6)
        focused = [r for r in cards if card_focused(screen, r)]
        if len(focused) != 1:
            return op.round_retry('等待唯一的经营卡片焦点，未操作', wait=.6)
        if getattr(op, '_card_moves', 0) >= 5:
            return op.round_fail(f'手柄选择{target}未生效')
        button = 'a' if focused[0] is wanted else (
            'dpad_right' if wanted.center.x > focused[0].center.x else 'dpad_left')
        if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, button) is False:
            return op.round_retry('经营卡片按键受阻，重新核验焦点', wait=.5)
        op._card_moves = getattr(op, '_card_moves', 0) + 1
        if button != 'a':
            return op.round_wait(f'手柄选择{target}', wait=.6)
        return op.round_wait('手柄进入经营页面', wait=1.5)
    if is_entry(rows):
        result = open_entry_tile(op, screen, rows, '经营')
        return result if result is not None else op.round_retry('未核验随便观入口按钮', wait=.8)
    return op.round_wait('等待经营画面', wait=.8)


def back_to_entry(op, rows, result):
    """B until the entry page shows, then succeed with the given result."""
    if is_entry(rows):
        return op.round_success(result)
    if bump(op,'_entry_backs', 5):
        return op.round_fail('手柄返回随便观入口未生效')
    pad(op.ctx, 'b')
    return op.round_wait('手柄返回随便观入口', wait=1.2)


def slot_focused(screen, label):
    """制造台 / 货架 slots: outline on both edges, 160 px either side of the slot centre."""
    mask = focus_mask(screen)
    x = label.center.x
    return lit(mask, x-166, x-154, 700, 1020, .3) and lit(mask, x+154, x+166, 700, 1020, .3)


def craft_step(op, screen):
    """制造坊: collect finished goods (Y 一键收获), then start the first craftable good on idle 开工 slots."""
    rows = ocr_rows(op, screen)
    goods_list = _find(rows, '号制造台的目标货品')
    if not goods_list:
        op.__dict__.pop('_craft_quote', None)
    if bump(op,'_craft_rounds', 60):
        return op.round_fail('制造处理轮数过多，已停止')
    op.__dict__.setdefault('_craft_results', [])
    if not hasattr(op, 'craft_budget'):
        op.craft_budget = CraftBudget(1)
    if getattr(op, '_craft_done', False):
        return back_to_entry(op, rows, '；'.join(op._craft_results) or '没有可收获或可开工的制造台')
    if goods_list:
        return _choose_good(op, screen, rows)
    if (getattr(op, '_craft_collects', 0) and _find(rows, '获得', Rect(700, 360, 1220, 460))
            and _find(rows, '确认', Rect(740, 650, 1180, 830))):
        if bump(op, '_craft_collect_confirms', 2) or not pad(op.ctx, 'a'):
            return op.round_fail('制造收获确认未生效')
        return op.round_wait('手柄确认制造收获', wait=1.2)
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    moving = goto_manage_page(op, screen, rows, '制造坊')
    if moving is not None:
        return moving
    idle = [r for r in rows if _text(r.data) == '开工' and r.center.y > 900]
    prev_idle = getattr(op, '_craft_last_idle', None)
    if getattr(op, '_craft_sent', False):
        # 只在原来的制造台已显示倒计时或完工后记成功。漏读开工按钮不算开工。
        slot = getattr(op, '_craft_slot_x', None)
        running = any(r.center.y > 900 and (slot is None or abs(slot - r.center.x) < 110)
                      and re.search(r'待制造|制造完毕|\d+[天时分秒]', _text(r.data)) for r in rows)
        if not running or (prev_idle is not None and len(idle) >= prev_idle):
            if bump(op, '_craft_starts', 4):
                return _leave_goods(op, '开工结果未核验，跳过其余制造')
            return op.round_wait('等待制造台数量更新，已发送确认', wait=.6)
        op._craft_results.append(f'开始制造{op._craft_pending.name}')
    if getattr(op, '_craft_sent', False) or (prev_idle is not None and len(idle) < prev_idle):
        # 其他制造台的状态也可能在选货期间改变。为新空闲台重置导航计数，额度仍整轮共用。
        op._craft_tried = 0
        op._slot_moves = 0
        op._craft_sent = False
        op._craft_starts = 0
        op._craft_rounds = 0
        op._good_moves = 0
        op._craft_uncertain = 0
        op._craft_target = None
        op._craft_adjustments = 0
        op._craft_scrolled = set()
    if any('制造完毕' in _text(r.data) for r in rows):
        if (not _find(rows, '一键收获') or bump(op, '_craft_collects', 3)
                or not pad(op.ctx, 'y')):
            return op.round_fail('一键收获未生效')
        return op.round_wait('手柄一键收获制造台', wait=1.5)
    if getattr(op, '_craft_collects', 0):
        op._craft_results.append('制造收获')
        op._craft_collects = op._craft_collect_confirms = 0
    op._craft_last_idle = len(idle)
    if op.craft_budget.remaining <= 0 or getattr(op, '_craft_tried', 0) >= len(idle):
        if idle and op.craft_budget.remaining <= 0 and not op._craft_results:
            op._craft_results.append('本轮剩余开工份数为 0，保留空闲制造台')
        op._craft_done = True
        return op.round_wait('制造台已处理', wait=.3)
    slot = idle[0]
    if not slot_focused(screen, slot):
        if bump(op,'_slot_moves', 6):
            return op.round_fail('手柄选择制造台未生效')
        focused = [r for r in rows if r.center.y > 900 and slot_focused(screen, r)]
        pad(op.ctx, 'dpad_left' if not focused or focused[0].center.x > slot.center.x else 'dpad_right')
        return op.round_wait('手柄选择空闲制造台', wait=.6)
    op._craft_tried = getattr(op, '_craft_tried', 0) + 1
    op._craft_slot_x = slot.center.x
    if not pad(op.ctx, 'a'):
        return op.round_fail('开工按键未送达')
    return op.round_wait('手柄打开制造台货品列表', wait=1.5)


def _good_name(rows, marker):
    # 同一行可能读成「适性符」和「2（可制造）」。只用该行唯一的完整货名。
    names = set()
    for row in rows:
        if not 300 < row.center.x <= marker.center.x or abs(row.center.y - marker.center.y) >= 20:
            continue
        name = re.sub(r'[\d（(].*$', '', _text(row.data))
        if re.fullmatch(r'[一-鿿]{2,}', name) and name != '可制造':
            names.add(name)
    return names.pop() if len(names) == 1 else None


def _leave_goods(op, reason):
    op._craft_results.append(reason)
    op._craft_done = True
    pad(op.ctx, 'b')
    return op.round_wait(f'{reason}，返回', wait=1.2)


def _adjust_craft_quantity(op, order, target):
    if bump(op, '_craft_adjustments', 12):
        return _leave_goods(op, '未能调到指定份数，跳过制造')
    op._craft_target = order.name, target
    gap = target - order.quantity
    # 已选最大数量时先尝试绕回最小值。每次按键后重新核对待制造与库存增量。
    wrap = op._craft_adjustments == 1 and order.quantity > 2 * target
    button = 'dpad_right' if wrap or gap > 0 else 'dpad_left'
    duration = .12 if wrap or abs(gap) < 6 else min(1.5, .3 + abs(gap) * .03)
    if not pad(op.ctx, button, duration):
        return _leave_goods(op, '制造数量调节未送达')
    return op.round_wait(f'调节{order.name}制造数量 {order.quantity} → {target}', wait=.6)


def _choose_good(op, screen, rows):
    previous = op.__dict__.pop('_craft_quote', None)
    if getattr(op, '_craft_sent', False):
        if bump(op, '_craft_starts', 4):
            return _leave_goods(op, '开工结果未核验，跳过其余制造')
        return op.round_wait('等待制造台开工，已发送确认', wait=.6)
    if op.craft_budget.remaining <= 0:
        return _leave_goods(op, '已达制造上限')
    craftable = [r for r in rows if re.search(r'[(（]可制造[)）]$|^可制造$', _text(r.data))
                 and 300 < r.center.x < 1150 and 250 < r.center.y < 820]
    # 列表刚打开时邦布和可制造标志尚未加载，先等待画面稳定。
    unstaffed = (_find(rows, '请先选择邦布', Rect(1150, 140, 1490, 270))
                 or _find(rows, '未选择邦布', Rect(1300, 840, 1700, 950)))
    mask = focus_mask(screen)
    focused = next((r for r in rows if 300 < r.center.x < 1150 and re.search(r'[一-鿿]{2,}', _text(r.data))
                    and 250 < r.center.y < 820 and lit(mask, 92, 104, r.center.y + 10, r.center.y + 130, .4)
                    and lit(mask, 1140, 1152, r.center.y + 10, r.center.y + 130, .4)), None)
    if unstaffed or not craftable:
        reason = '制造台未选择邦布' if unstaffed else '没有可制造的货品'
        selected_name = _good_name(rows, focused) if focused else None
        if previous != (reason, selected_name):
            op._craft_quote = reason, selected_name
            return op.round_wait('等待制造台加载', wait=.6)
        # 仅在当前列表确实无可制造商品时向下浏览，返回已看过的货品即结束。
        seen = op.__dict__.setdefault('_craft_scrolled', set())
        if (not unstaffed and selected_name and not getattr(op, '_craft_target', None)
                and selected_name not in seen and len(seen) < getattr(op, 'craft_drag_times', 0)):
            seen.add(selected_name)
            if not pad(op.ctx, 'dpad_down'):
                return _leave_goods(op, '制造商品下拉未送达')
            return op.round_wait('向下查找可制造货品', wait=.6)
        return _leave_goods(op, reason)
    start = craft_start_button(rows)
    target = min(craftable, key=lambda r: r.center.y)
    name = _good_name(rows, target)
    same_row = focused is not None and abs(target.center.y - focused.center.y) < 20
    adjusting = getattr(op, '_craft_target', None)
    if adjusting and (not same_row or name != adjusting[0]):
        return _leave_goods(op, '调节数量时货品改变，跳过制造')
    if same_row and name:
        order = read_craft_order(rows, op, screen)
        if (order and order.name == name
                and ((order.quantity > 0 and start is not None) or (order.quantity == 0 and adjusting))):
            quantity = order.quantity
            if previous != order:
                op._craft_quote = order
                return op.round_wait(order.preview(), wait=.6)
            wanted = adjusting[1] if adjusting else min(op.craft_budget.remaining, quantity)
            if quantity != wanted:
                return _adjust_craft_quantity(op, order, wanted)
            if not 0 < quantity <= op.craft_budget.remaining:
                return _leave_goods(op, '制造数量超出本轮上限')
            if dry_run.checkpoint(op, '随便观-开始制造'):
                return op.round_fail('调试演练停止')
            op.craft_budget.remaining -= quantity
            op._craft_sent = True
            op._craft_pending = order
            if not pad(op.ctx, 'a'):
                return op.round_fail('制造确认未送达')
            return op.round_wait(f'手柄开始制造 {name} × {quantity}', wait=1.5)
    if focused is None or not name or same_row:
        if bump(op, '_craft_uncertain', 3):
            return _leave_goods(op, '货品或数量未核验，跳过制造')
        return op.round_wait('核验货品和制造数量', wait=.6)
    op._craft_uncertain = 0
    if bump(op,'_good_moves', 12):
        return op.round_fail(f'手柄选择货品 {name} 未生效')
    pad(op.ctx, 'dpad_down' if target.center.y > focused.center.y else 'dpad_up')
    return op.round_wait(f'手柄选择货品 {name}', wait=.6)


def _finish_sales(op, reason):
    pickup = getattr(op, '_pickup_result', None)
    if pickup:
        reason = f'{pickup}，{reason}'
    op._sales_done = reason
    return op.round_wait(reason, wait=.3)


def _pickup_count(rows):
    counts = set()
    for row in rows:
        if not (1380 < row.center.x < 1870 and 65 < row.center.y < 157):
            continue
        match = re.fullmatch(r'(?:今日)?拾遗次数[:：]?(\d{1,2})/(\d{1,2})', _text(row.data))
        if match:
            counts.add(tuple(map(int, match.groups())))
    if len(counts) == 1:
        count, total = counts.pop()
        if 0 <= count <= total and total:
            return count, total
    return None


def _sales_pickup(op, screen, rows):
    if getattr(op, '_picked', False) or getattr(op, '_pickup_result', None):
        return None
    current = _pickup_count(rows)
    if current is None:
        current = _pickup_count([*rows, *ocr_rows(op, screen, Rect(1440, 79, 1915, 152))])
    before = getattr(op, '_pickup_before', None)
    if before is None:
        if current and current[0] == current[1]:
            op._pickup_result = f'今日拾遗已达上限（{current[0]}/{current[1]}）'
            return None

        def action_visible(items):
            return any(r.center.x > 1660 and 1005 < r.center.y < 1062
                       and _text(r.data).upper() in ('拾遗', 'RS拾遗', 'R拾遗') for r in items)

        if current is None or not (action_visible(rows) or pickup_button_visible(screen)):
            field = '拾遗次数' if current is None else '拾遗键提示'
            if not bump(op, '_pickup_reads', 2):
                return op.round_wait(f'等待核验{field}', wait=.5)
            op._pickup_result = f'{field}未核验，跳过拾遗'
            return None
        if getattr(op, 'gamepad_interrupted', False) is True or not pad(op.ctx, 'r_thumb'):
            return op.round_retry('拾遗未送达，重新核对次数', wait=.7)
        op._pickup_before = current
        return op.round_wait(f'手柄拾遗，等待核验次数（{current[0]}/{current[1]}）', wait=1.5)
    # 按下摇杆后即使没有掉落也会留在本页。核对同一上限的计数，避免重复按键。
    if current and current[1] == before[1] and current[0] > before[0]:
        op._picked = True
        op._pickup_result = f'今日拾遗从 {before[0]} 增至 {current[0]}/{current[1]}'
    elif not bump(op, '_pickup_checks', 2):
        return op.round_wait('核对拾遗次数', wait=.5)
    elif current == before:
        op._pickup_result = f'拾遗次数未变（{before[0]}/{before[1]}）'
    else:
        op._pickup_result = '拾遗结果未核验'
    return None


def _confirm_sale(op, screen, rows, previous):
    shelf = getattr(op, '_sales_chosen', None)
    if not shelf or getattr(op, 'restock', False) is not True:
        return _finish_sales(op, '货架未核验，跳过补货')
    offer = read_sale_offer(rows, screen, shelf, gamepad=True)
    if not offer:
        if bump(op, '_sales_unread', 3):
            return _finish_sales(op, '货品或库存未核验，跳过补货')
        return op.round_wait('核对货架、货品和库存', wait=.6)
    if previous != offer:
        op._sales_quote = offer
        return op.round_wait(f'核对{offer.shelf}号货架 {offer.name} × {offer.stock}', wait=.6)
    if dry_run.checkpoint(op, '随便观-上架'):
        return op.round_fail('调试演练停止')
    op._sales_pending = offer
    if not pad(op.ctx, 'a'):
        return op.round_fail('补货确认未送达')
    return op.round_wait(f'开始售卖 {offer.name} × {offer.stock}', wait=1.2)


def sales_step(op, screen):
    """拾遗后仅向核验过的空货架补货，已有货品和邦掌柜保持原状。"""
    rows = ocr_rows(op, screen)
    previous = op.__dict__.pop('_sales_quote', None)
    if bump(op, '_sales_rounds', 45):
        return op.round_fail('售卖处理轮数过多，已停止')
    if getattr(op, '_sales_done', None) is not None:
        return back_to_entry(op, rows, op._sales_done)
    pending = getattr(op, '_sales_pending', None)
    if pending:
        page = manage_page(rows)
        if not page or page[0] != '售卖铺' or not sale_started(rows, pending):
            if bump(op, '_sales_checks', 4):
                return _finish_sales(op, '上架结果未核验，跳过其余货架')
            return op.round_wait('核对货架售卖进度', wait=.6)
        op._sales_pending = None
        return _finish_sales(op, f'{pending.shelf}号货架已上架{pending.name} × {pending.stock}')
    if shelf_number(rows) or _find(rows, '预计售卖', Rect(1250, 860, 1750, 930)):
        return _confirm_sale(op, screen, rows, previous)
    if getattr(op, '_sales_chosen', None):
        if bump(op, '_sales_open_wait', 4):
            return _finish_sales(op, '货架未打开，跳过补货')
        return op.round_wait('等待货架详情', wait=.6)
    guide = _guide(op, rows)
    if guide is not None:
        return guide
    moving = goto_manage_page(op, screen, rows, '售卖铺')
    if moving is not None:
        return moving
    pickup = _sales_pickup(op, screen, rows)
    if pickup is not None:
        return pickup
    short = any('库存不足' in _text(r.data) for r in rows)
    shelves = empty_shelves(rows)
    if getattr(op, 'restock', False) is not True:
        if short:
            return _finish_sales(op, '货架库存不足，保留原货品')
        return _finish_sales(op, '未开启货架补货' if shelves else '货架售卖中')
    target = next(iter(shelves), None)
    if target is None:
        return _finish_sales(op, '保留库存不足的原货品' if short else '没有可补货的空货架')
    focused = {idx for idx, x in enumerate(SHELF_X, 1)
               for r in rows if r.center.y > 900 and abs(r.center.x - x) < 20 and slot_focused(screen, r)}
    if len(focused) != 1 or bump(op, '_sales_moves', 6):
        if bump(op, '_sales_unread', 2):
            return _finish_sales(op, '货架焦点未核验，跳过补货')
        return op.round_wait('核对货架焦点', wait=.6)
    current = focused.pop()
    if current == target:
        op._sales_chosen = target
        if not pad(op.ctx, 'a'):
            return op.round_fail('打开货架按键未送达')
        return op.round_wait(f'打开{target}号空货架', wait=1.2)
    pad(op.ctx, 'dpad_left' if target < current else 'dpad_right')
    return op.round_wait(f'选择{target}号空货架', wait=.6)
