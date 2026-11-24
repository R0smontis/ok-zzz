"""Controller navigation for the Bagel hub and map-selection screen."""
import re

import cv2
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press
from src.navigation.common import bump, focus_mask, norm_text, ocr_rows

_HUB = Rect(120, 20, 520, 135)
_HUB_GO = Rect(1190, 770, 1740, 983)
_MAP = Rect(615, 195, 1120, 365)
_MAP_READY = Rect(1440, 835, 1750, 980)
_MAP_LOCK = Rect(900, 640, 1490, 780)
_MAPS = ('城郊幻境', '雅努斯幻境')
_LEVELS = {5: '简易', 20: '常规', 40: '困难', 60: '高危'}

_PREPARE_PRESET = Rect(995, 835, 1290, 975)
_PREPARE_GO = Rect(1520, 835, 1850, 975)
# Include the reference and raised capacity lines, excluding the labels above them.
_PREPARE_BACKPACK = Rect(1493, 768, 1618, 849)
_PREPARE_SAFE = Rect(1670, 768, 1790, 849)
_CAPACITY = re.compile(r'[0-9]+/[0-9]+')


def _words(op, screen, rect):
    return [norm_text(row.data, fixes=(('宮', '宫'), ('郏', '郊'))) for row in ocr_rows(op, screen, rect)]


def hub_visible(op, screen):
    return ('前往空洞' in _words(op, screen, _HUB_GO)
            and any(word.startswith('迷宫诡域') for word in _words(op, screen, _HUB)))


def map_selection(op, screen):
    words = _words(op, screen, _MAP)
    maps = set(words) & set(_MAPS)
    levels = {int(match[1]) for word in words
              if (match := re.fullmatch(r'推荐等级[:：]Lv\.?([0-9]+)', word))}
    if len(maps) != 1 or len(levels) != 1:
        return None
    tier = _LEVELS.get(levels.pop())
    if tier is None:
        return None
    return maps.pop(), tier


def prepare_visible(op, screen):
    return ('预设组合' in _words(op, screen, _PREPARE_PRESET)
            and '前往空洞' in _words(op, screen, _PREPARE_GO))


def prepare_containers(op, screen):
    values = {}
    for name, rect in (('背包数量', _PREPARE_BACKPACK), ('安全箱数量', _PREPARE_SAFE)):
        lines = [word for word in _words(op, screen, rect) if _CAPACITY.fullmatch(word)]
        values[name] = lines[0] if len(lines) == 1 else ''
    return values


def _step(op, counter, key, status):
    if bump(op, counter, 6):
        return op.round_fail(f'{status}未生效')
    if not press(op.ctx, key):
        return op.round_retry('手柄输入未送达', wait=.5)
    return op.round_wait(status, wait=.6)


def open_map(op, screen):
    if map_selection(op, screen) is not None:
        return op.round_success('已到贝果选图')
    if not hub_visible(op, screen):
        return op.round_retry('未核验贝果主页面，未操作', wait=.5)
    area = screen[_HUB_GO.y1:_HUB_GO.y2, _HUB_GO.x1:_HUB_GO.x2]
    _, _, stats, _ = cv2.connectedComponentsWithStats(focus_mask(area).astype('uint8'))
    if not any(275 < w < 400 and 95 < h < 160 and area > 1400 for _, _, w, h, area in stats[1:]):
        return op.round_retry('未核验「前往空洞」焦点，未操作', wait=.5)
    return _step(op, '_bagel_hub_go', 'a', '手柄打开贝果选图')


def choose_map(op, screen):
    current = map_selection(op, screen)
    if current is None:
        return op.round_retry('未核验选中地图，未操作', wait=.5)
    if current[0] == op.map_name:
        return op.round_success(f'已核对{op.map_name}')
    return _step(op, '_bagel_map_steps', 'dpad_down' if op.map_name == _MAPS[1] else 'dpad_up',
                 f'手柄选择{op.map_name}')


def choose_difficulty(op, screen):
    current = map_selection(op, screen)
    if current is None or current[0] != op.map_name:
        return op.round_retry('未核验选中地图与难度，未操作', wait=.5)
    if current[1] == op.difficulty:
        for word in _words(op, screen, _MAP_LOCK):
            if '首要委托' in word and '解锁' in word:
                return op.round_fail(f'{op.map_name}·{op.difficulty}未解锁：{word}')
        if '前往备战' not in _words(op, screen, _MAP_READY):
            return op.round_retry('未核验「前往备战」，未操作', wait=.5)
        return op.round_success(f'已核对{op.map_name}·{op.difficulty}')
    order = tuple(_LEVELS.values())
    key = 'rb' if order.index(current[1]) < order.index(op.difficulty) else 'lb'
    return _step(op, '_bagel_difficulty_steps', key, f'手柄选择{op.difficulty}')


def open_prepare(op, screen):
    result = choose_difficulty(op, screen)
    if not result.is_success:
        return result
    # On this page A opens preparation from the selected map; it does not enter a run.
    return _step(op, '_bagel_prepare_steps', 'a', '手柄打开贝果备战')
