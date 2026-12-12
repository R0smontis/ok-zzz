"""Controller navigation for the Bagel hub and map-selection screen."""
import re
import time
from math import ceil, floor

import cv2
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press
from src.navigation.common import bump, focus_mask, norm_text, ocr_rows
from src.runtime.frame_geometry import FrameGeometry

_HUB = Rect(120, 20, 520, 135)
_HUB_GO = Rect(1190, 770, 1740, 983)
_MAP = Rect(615, 195, 1120, 365)
_MAP_READY = Rect(1440, 835, 1750, 980)
_MAP_LOCK = Rect(900, 640, 1490, 780)
_MAPS = ('城郊幻境', '雅努斯幻境')
_LEVELS = {5: '简易', 20: '常规', 40: '困难', 60: '高危'}

_ENTRY_CANCEL = Rect(685, 585, 961, 677)
_ENTRY_CONFIRM = Rect(974, 585, 1252, 677)
# The `A 选择` footer sits ~55 px lower on a native 16:9 client than on the 16:10 frame it was
# sampled from; the 16:10 band (663-730) clipped the row, so the crop read nothing and 确认 was
# never pressed (2026-11-25 19:03 live exit). This band holds the row on both clients.
_ENTRY_FOOTER = Rect(880, 640, 1120, 770)
# Wide title band: the pad recording shows `×VICTORY×` from x=784, the live frames from x=822.
_RESULT_TITLE = Rect(778, 85, 1135, 208)
_RESULT_TITLES = ('VICTORY', 'DEFEAT')
_RESULT_MAP = Rect(500, 635, 1020, 815)
_RESULT_CONTINUE = Rect(815, 883, 1100, 1000)
_WAREHOUSE_DEPOSIT = Rect(190, 982, 445, 1060)
_WAREHOUSE_RETURN = Rect(1600, 982, 1855, 1060)
_WAREHOUSE_CAPACITY = Rect(1040, 184, 1280, 267)
_HUD_HEALTH = Rect(220, 45, 355, 113)
_HUD_PAD = Rect(1700, 1005, 1840, 1060)
_EXIT_TEXT = Rect(650, 469, 1290, 575)

# 结算页「继续」点按的补按间隔与上限：页面入场动画会吃掉第一次点按（2026-11-27 实机），
# 按间隔补按几次；每次点按前都重新核验标题与「继续」，进仓库后不会再按。
RESULT_CONTINUE_PRESS_SECONDS: float = 2.0
RESULT_CONTINUE_PRESS_LIMIT: int = 5

_PREPARE_PRESET = Rect(995, 835, 1290, 975)
_PREPARE_GO = Rect(1520, 835, 1850, 975)
# Include the reference and raised capacity lines, excluding the labels above them.
_PREPARE_BACKPACK = Rect(1493, 768, 1618, 849)
_PREPARE_SAFE = Rect(1670, 768, 1790, 849)

# Menu pages keep 16:9 around the frame centre. The wide rectangles above were checked on
# the 16:9 and 16:10 clients; the tight ones below are the 16:10 samples converted to a
# 16:9 client, so only their 16:10 reading is frame-proven and `_menu` maps them onto
# whichever client is running.
_PAUSE_TABS = Rect(1340, 4, 1910, 90)
_PAUSE_ACTIONS = Rect(1210, 993, 1610, 1070)
_PAUSE_EXIT = Rect(1495, 998, 1610, 1064)
_PREPARE_AGENT_ACTION = Rect(1440, 1003, 1640, 1065)
_PREPARE_UNLOAD = Rect(1280, 1003, 1480, 1065)
_PREPARE_SLOTS = Rect(1000, 194, 1830, 842)
_PRESET_TITLE = Rect(150, 4, 420, 83)
_CAPACITY = re.compile(r'[0-9]+/[0-9]+')


def _words(op, screen, rect):
    return [norm_text(row.data, fixes=(('宮', '宫'), ('郏', '郊'))) for row in ocr_rows(op, screen, rect)]


def _menu_point(op, x, y):
    geometry = getattr(op.ctx.controller, 'frame_geometry', None)
    if not isinstance(geometry, dict) or not geometry.get('source'):
        return x, y
    return FrameGeometry(*geometry['source']).ui_point(x, y, anchor=(960, 540))


def _menu(op, rect):
    """Where a rectangle of the 16:9 menu lies in the stretched frame of this client."""
    x1, y1 = _menu_point(op, rect.x1, rect.y1)
    x2, y2 = _menu_point(op, rect.x2, rect.y2)
    return Rect(floor(x1), floor(y1), ceil(x2), ceil(y2))


_HUB_STATION = Rect(70, 395, 465, 825)
_GUIDE_HINT = Rect(1220, 25, 1860, 175)


def _guide_hint(op, screen):
    return ''.join(_words(op, screen, _GUIDE_HINT))


def hub_visible(op, screen):
    if '前往空洞' not in _words(op, screen, _HUB_GO):
        return False
    # New seasons replace the old title with 新人指南. Require independent station
    # controls, and reject the instructional overlay even when the hub shines through it.
    hint = _guide_hint(op, screen)
    if '下一步' in hint or '点击打开新人指南' in hint:
        return False
    if any(word.startswith('迷宫诡域') for word in _words(op, screen, _HUB)):
        return True
    station = set(_words(op, screen, _HUB_STATION))
    return {'智造工坊', '研发中心', '仓储枢纽'}.issubset(station)


def handle_entry_overlay(op, screen):
    """Advance only observed Bagel onboarding pages; unknown dialogs stay untouched."""
    from onedragon.utils.log_utils import log
    hint = _guide_hint(op, screen)
    header = ''.join(_words(op, screen, Rect(150, 15, 520, 100)))
    button = None
    hold = .12
    if '新人指南' in header or '图文指南' in header:
        if '点击打开新人指南' in hint:
            button, hold = 'lb', 1.0
        elif '点击查看详细教学' in hint and '下' in hint:
            button = 'y'
        elif '下' in hint and any(text in hint for text in (
                '新人指南功能已开放', '为了调查员新人更快上手',
                '指南分为多个阶段', '完成阶段所需委托数量',
                '完成阶段后', '完成委托后')):
            button = 'a'
        elif (getattr(op, '_bagel_guide_started', False) is True
              and '图文指南' in header and not ('下' in hint or '点击' in hint)):
            content = ''.join(_words(op, screen, Rect(180, 185, 1760, 560)))
            if ('出售物资' in content and '在研究站出售物资' in content
                    or '第1阶段' in content and '委托进度' in content):
                button = 'b'
        if button:
            op._bagel_guide_started = True
    if button is None:
        # End-of-season report: only the two observed report layouts with their
        # exact action labels; never accept a generic confirmation dialog.
        title = ''.join(_words(op, screen, Rect(640, 195, 1640, 265)))
        if '迷宫诡域' in title:
            body = ''.join(_words(op, screen, Rect(710, 275, 1700, 875)))
            footer = ''.join(_words(op, screen, Rect(790, 885, 1140, 970)))
            if ('赛季数据' in body and '赛季标签' in body and '下一页' in footer
                    or 'Z级贵重物品' in body and '确认' in footer):
                button = 'a'
        if button is None:
            title = ''.join(_words(op, screen, Rect(250, 230, 920, 350)))
            tabs = set(_words(op, screen, Rect(940, 210, 1690, 300)))
            footer = ''.join(_words(op, screen, Rect(650, 795, 1260, 875)))
            if ('迷宫诡域' in title and {'活动', '地图', '基建', '模式'}.issubset(tabs)
                    and '关闭' in footer and '前往' in footer):
                button = 'b'
    if button is None:
        return None
    now = time.monotonic()
    if now - op.__dict__.get('_bagel_intro_pressed_at', -100) < 1.2:
        return op.round_wait('等待贝果引导切换', wait=.3)
    if bump(op, '_bagel_intro_presses', 20):
        return op.round_fail('贝果引导未能结束，停止并保留现场')
    op._bagel_intro_pressed_at = now
    log.info('贝果入口引导：已核验页面，手柄 %s', button.upper())
    if not press(op.ctx, button, hold):
        return op.round_retry('贝果引导输入未送达', wait=.5)
    return op.round_wait('处理贝果入口引导，等待新画面', wait=.6)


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


def handle_prepare_guide(op, screen):
    """推进已核验的备战引导，并取消自动启用助战物资。"""
    hint = ''.join(_words(op, screen, _menu(op, Rect(1400, 20, 1870, 167))))
    if '下一步' in hint:
        for phrase in ('新增了', '原本的物资移入仓库', '可随时关闭预装备功能'):
            if phrase in hint and (phrase != '新增了' or '助战物资' in hint and '预使用功能' in hint):
                return _prepare_guide_step(op, phrase, 'a', '手柄推进助战物资引导')

    offer = ''.join(_words(op, screen, _menu(op, Rect(620, 284, 1310, 365))))
    if all(text in offer for text in ('是否确认自动开启', '助战物资', '预使用功能')):
        cancel = _menu(op, Rect(675, 793, 952, 870))
        confirm = _menu(op, Rect(971, 793, 1265, 870))
        if '取消' not in _words(op, screen, cancel) or '确认' not in _words(op, screen, confirm):
            return op.round_wait('等待核验助战物资确认按钮', wait=.4)
        cancel_focus = _menu(op, Rect(714, 810, 930, 851))
        confirm_focus = _menu(op, Rect(1010, 810, 1235, 851))
        left = focus_mask(screen[cancel_focus.y1:cancel_focus.y2, cancel_focus.x1:cancel_focus.x2]).mean()
        right = focus_mask(screen[confirm_focus.y1:confirm_focus.y2, confirm_focus.x1:confirm_focus.x2]).mean()
        if left > .5 and right < .2:
            return _prepare_guide_step(op, '取消助战物资', 'a', '手柄取消自动启用助战物资')
        if right > .5 and left < .2:
            return _prepare_guide_step(op, '聚焦取消', 'dpad_left', '手柄移到取消助战物资')
        return op.round_wait('等待核验助战物资取消焦点', wait=.4)

    if '玩法引导' not in _words(op, screen, _menu(op, Rect(320, 218, 530, 303))):
        return None
    heading = set(_words(op, screen, _menu(op, Rect(350, 335, 790, 404))))
    pages = set(_words(op, screen, _menu(op, Rect(900, 798, 1195, 874))))
    if '战备审核' in heading and {'01/02', '下一页'}.issubset(pages):
        return _prepare_guide_step(op, '战备引导第一页', 'dpad_right', '手柄翻到战备引导第二页')
    if ('如何获得高价值物资' in heading and '02/02' in pages
            and '返回' in _words(op, screen, _menu(op, Rect(905, 899, 1035, 963)))):
        return _prepare_guide_step(op, '战备引导第二页', 'b', '手柄关闭已翻完的战备引导')
    return None


def _prepare_guide_step(op, page, key, status):
    # 同一页只发一次输入。末页提示按 A 后会弹出默认聚焦「确认」的弹窗。
    sent = op.__dict__.setdefault('_bagel_prepare_guide_actions', set())
    if page in sent:
        return op.round_wait('等待备战引导切换', wait=.4)
    if not press(op.ctx, key):
        return op.round_retry('备战引导输入未送达', wait=.5)
    sent.add(page)
    return op.round_wait(status, wait=.6)


def prepare_containers(op, screen):
    values = {}
    for name, rect in (('背包数量', _PREPARE_BACKPACK), ('安全箱数量', _PREPARE_SAFE)):
        lines = [word for word in _words(op, screen, rect) if _CAPACITY.fullmatch(word)]
        values[name] = lines[0] if len(lines) == 1 else ''
    return values


def preset_panel_visible(op, screen):
    return any(re.fullmatch(r'预设组合[(（][0-9]+/[0-9]+[)）]', word)
               for word in _words(op, screen, _menu(op, _PRESET_TITLE)))


# 预设卡卡头几何，按 p12-preset-panel 实机帧（16:10 客户区采样）逆换算到 16:9 参考系，
# 经 _menu 映射回当前客户区；只有 16:10 读数有实机帧核对（与 _PRESET_TITLE 同一 caveat）。
# 卡 0 左缘 x=60，卡距 770；页脚按钮间距核对：覆盖预设 180→948→1732，与卡距一致。
# 头带含序号/名称行与价值行；右卡常被屏幕右缘裁掉，仍按可见部分读。
_PRESET_CARD_X0: int = 60
_PRESET_CARD_PITCH: int = 770
_PRESET_CARD_WIDTH: int = 750
_PRESET_CARD_HEADER_Y: tuple[int, int] = (160, 261)
_PRESET_CARD_MAX: int = 3
# 卡头里不是名称也不是价值的固定行：键帽、详情标签、乘号。
_PRESET_HEADER_NOISE: frozenset[str] = frozenset({'LS', 'X', '×', '详情', 'x'})


def preset_page(op, screen) -> tuple[int, int] | None:
    """预设面板标题括号里的两个数字；面板不在或读不出时返回 None。

    注意：``(2/5)`` 的含义没有实机证据——可能是当前页/总页数，也可能是
    已应用件数/总件数，**不能当作可翻页的依据**。预设面板的 LS 键帽旁是
    铅笔图标（改名键），面板没有任何已核验的翻页手段。本函数只作原始读数，
    目前没有生产调用方。
    """
    for word in _words(op, screen, _menu(op, _PRESET_TITLE)):
        match = re.fullmatch(r'预设组合[(（]([0-9]+)/([0-9]+)[)）]', word)
        if match is not None:
            return int(match[1]), int(match[2])
    return None


def preset_cards(op, screen) -> list[tuple[str, str]]:
    """当前页每张可见预设卡的（显示名, 价值）；读不到的字段为空串。

    未改名的卡显示序号（`0`、`1`）或默认名 `未命名方案`，读到的就是这个显示文本；
    价值是卡头右侧的金币数，只作核对旁证，不作选择依据。
    """
    cards = []
    y1, y2 = _PRESET_CARD_HEADER_Y
    for index in range(_PRESET_CARD_MAX):
        x1 = _PRESET_CARD_X0 + index * _PRESET_CARD_PITCH
        if x1 >= 1920 - 100:
            break
        band = _menu(op, Rect(x1, y1, min(x1 + _PRESET_CARD_WIDTH, 1920), y2))
        rows = [row for row in ocr_rows(op, screen, band) if row.data]
        texts = [(norm_text(row.data), row) for row in rows]
        values = [(text, row) for text, row in texts if re.fullmatch(r'[0-9]{3,}', text)]
        value = max(values, key=lambda item: item[1].center.x)[0] if values else ''
        names = [
            (text, row) for text, row in texts
            if text and text not in _PRESET_HEADER_NOISE and not re.fullmatch(r'[0-9]{3,}', text)
        ]
        name = min(names, key=lambda item: item[1].center.x)[0] if names else ''
        if name or value:
            cards.append((name, value))
    return cards


def _lcs_length(a: str, b: str) -> int:
    """两个字符串的最长公共子序列长度。"""
    if len(a) < len(b):
        a, b = b, a
    previous = [0] * (len(b) + 1)
    for ca in a:
        current = [0]
        for j, cb in enumerate(b, 1):
            current.append(previous[j - 1] + 1 if ca == cb else max(previous[j], current[-1]))
        previous = current
    return previous[-1]


def preset_name_ratio(name: str, target: str) -> float:
    """归一化后的 LCS 相似度：lcs 长度占两者较长者的比例。"""
    a = norm_text(name)
    b = norm_text(target)
    if not a or not b:
        return 0.0
    return _lcs_length(a, b) / max(len(a), len(b))


PRESET_NAME_MATCH_MIN: float = 0.8
"""预设名命中阈值：LCS 相似度达到它才算同一张卡。"""


def match_preset_card(cards: list[tuple[str, str]], target: str) -> int | None:
    """按显示名找唯一命中的卡序号（列表下标）；零命中或双命中都返回 None。

    反幻觉护栏：匹配不唯一或缺失时调用方不得按 A，宁可停止也不猜位置。
    """
    hits = [
        index for index, (name, _value) in enumerate(cards)
        if name and preset_name_ratio(name, target) >= PRESET_NAME_MATCH_MIN
    ]
    return hits[0] if len(hits) == 1 else None

# 预设卡焦点：聚焦卡的卡头顶缘有一条横贯整个卡宽的黄色高亮带。
# 实测 `p12-preset-panel`（16:10 实机帧归一化到 1920×1080）第 0 卡在帧内
# y 194-198 横贯 x 86-789 密度 0.94-0.98，其余卡同一位置为 0.00；
# 按 ui_point 逆映射回 16:9 参考系是 y≈154-158（卡头矩形 y 160-261 的正上方贴边）。
# 采样带取参考系 y 150-163：密度约 5/13≈0.38（聚焦）对 0.00（未聚焦），阈值 0.2。
# 金色价值数字（6600/29500）颜色与焦点黄相近，但价值行在它下方 40+ 像素，采样带错开。
_PRESET_FOCUS_BAND_Y: tuple[int, int] = (150, 163)
#: 聚焦带宽高亮密度的下限：实测聚焦卡约 0.38、未聚焦卡 0.00，阈值取中间偏下。
_PRESET_FOCUS_MIN: float = 0.2


def _preset_card_edges() -> list[tuple[int, int]]:
    """一页内各卡的 16:9 参考系 (左缘, 右缘)；与 preset_cards 同一套卡几何。"""
    edges = []
    for index in range(_PRESET_CARD_MAX):
        x1 = _PRESET_CARD_X0 + index * _PRESET_CARD_PITCH
        if x1 >= 1920 - 100:
            break
        edges.append((x1, min(x1 + _PRESET_CARD_WIDTH, 1920)))
    return edges


def preset_focused_card(op, screen) -> int | None:
    """唯一带卡头高亮带的卡序号（本页 0 起）；零张或多张都返回 None。

    证据：`p12-preset-panel` 实机帧第 0 卡卡头有横贯卡宽的黄色高亮带
    （y≈192-202 密度 0.59），其余卡同一位置为 0.00。

    TODO(unverified): 高亮带随焦点移动的行为（是否立刻切换、是否有动画）
    没有实机帧；只保证静态下唯一聚焦卡可读。
    """
    hits = []
    y1, y2 = _PRESET_FOCUS_BAND_Y
    for index, (x1, x2) in enumerate(_preset_card_edges()):
        xa, ya = _menu_point(op, x1 + 20, y1)
        xb, yb = _menu_point(op, x2 - 20, y2)
        band = screen[floor(ya):ceil(yb), floor(xa):ceil(xb)]
        if band.size == 0:
            continue
        if float(focus_mask(band).mean()) >= _PRESET_FOCUS_MIN:
            hits.append(index)
    return hits[0] if len(hits) == 1 else None


def open_presets(op, screen):
    """Held X opens the presets; a short X on a focused agent removes that agent, so leave the agent column first."""
    if preset_panel_visible(op, screen):
        return op.round_success('已打开预设组合')
    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    if '取消出战' in _words(op, screen, _menu(op, _PREPARE_AGENT_ACTION)):
        return _step(op, '_bagel_preset_focus_steps', 'dpad_right', '手柄离开代理人槽')
    if bump(op, '_bagel_preset_steps', 3):
        return op.round_fail('长按 X 未打开预设组合')
    if not press(op.ctx, 'x', 1.0):
        return op.round_retry('手柄输入未送达', wait=.5)
    return op.round_wait('等待预设组合', wait=.8)


def _prepare_focus(op, screen):
    slots = _menu(op, _PREPARE_SLOTS)
    area = screen[slots.y1:slots.y2, slots.x1:slots.x2]
    _, _, stats, _ = cv2.connectedComponentsWithStats(focus_mask(area).astype('uint8'))
    boxes = [(x + slots.x1, y + slots.y1, w, h) for x, y, w, h, _ in stats[1:] if w > 100 and h > 100]
    return boxes[0] if len(boxes) == 1 else None


def unload_slot(op, screen, center):
    """Short X on the focused, occupied slot sends it to storage; Y on the same slot would sell it."""
    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    box = _prepare_focus(op, screen)
    if box is None:
        return op.round_retry('未核验备战焦点，未操作', wait=.5)
    x, y, w, h = box
    cx, cy = _menu_point(op, center.x, center.y)
    in_column, in_row = x <= cx <= x + w, y <= cy <= y + h
    if not (in_column and in_row):
        if bump(op, '_bagel_unload_focus_steps', 10):
            return op.round_fail('手柄焦点未能移到待卸槽位')
        key = (('dpad_right' if cx > x else 'dpad_left') if not in_column
               else ('dpad_down' if cy > y else 'dpad_up'))
        if not press(op.ctx, key):
            return op.round_retry('手柄输入未送达', wait=.5)
        return op.round_wait('手柄移动备战焦点', wait=.6)
    if '放入仓储枢纽' not in _words(op, screen, _menu(op, _PREPARE_UNLOAD)):
        return op.round_fail('焦点槽位没有「放入仓储枢纽」，未操作')
    if not press(op.ctx, 'x'):
        return op.round_retry('手柄输入未送达', wait=.5)
    op.__dict__['_bagel_unload_focus_steps'] = 0
    return op.round_success('手柄请求卸下')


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
        # Leaving the settlement warehouse fades through a black loading screen for ~8 s;
        # burning the node's three retries there killed a live entry (2026-11-25 19:21).
        # Wait for the hub instead, still pressing nothing.
        return op.round_wait('等待贝果主页面加载', wait=.5)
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


def confirm_focused_dialog(op, screen, status, retry_status='未核验贝果入场提示，未操作'):
    """Send A only when the confirm button, not cancel, is uniquely highlighted."""
    if ('取消' not in _words(op, screen, _ENTRY_CANCEL)
            or '确认' not in _words(op, screen, _ENTRY_CONFIRM)
            or '选择' not in _words(op, screen, _ENTRY_FOOTER)):
        return op.round_retry(retry_status, wait=.25)
    cancel = screen[_ENTRY_CANCEL.y1:_ENTRY_CANCEL.y2, _ENTRY_CANCEL.x1:_ENTRY_CANCEL.x2]
    confirm = screen[_ENTRY_CONFIRM.y1:_ENTRY_CONFIRM.y2, _ENTRY_CONFIRM.x1:_ENTRY_CONFIRM.x2]
    if focus_mask(confirm).mean() < .35 or focus_mask(cancel).mean() >= .1:
        return op.round_retry('未核验入场确认焦点，未操作', wait=.25)
    if not press(op.ctx, 'a'):
        return op.round_retry('手柄输入未送达', wait=.25)
    return op.round_success(status)


def start_from_prepare(op, screen):
    """Start is the entry shortcut; X can cancel a selected agent instead."""
    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    if not press(op.ctx, 'start'):
        return op.round_retry('手柄输入未送达', wait=.5)
    return op.round_success('手柄请求入场')


def field_visible(op, screen):
    from zzz_od.application.bagel.vision.timer import read_remaining_seconds
    return (read_remaining_seconds(op.ctx, screen) is not None
            and any(_CAPACITY.fullmatch(word) for word in _words(op, screen, _HUD_HEALTH))
            and 'RB' in _words(op, screen, _HUD_PAD))


def pause_visible(op, screen):
    return ({'战况', '设置'} <= set(_words(op, screen, _menu(op, _PAUSE_TABS)))
            and {'脱离卡死', '退出'} <= set(_words(op, screen, _menu(op, _PAUSE_ACTIONS))))


def exit_prompt_visible(op, screen):
    words = _words(op, screen, _EXIT_TEXT)
    return (any('确认退出战斗' in word for word in words)
            and any('仅保留安全箱内物资' in word for word in words))


def result_title(op, screen):
    """`VICTORY` or `DEFEAT`; both result pages share one layout and differ in the title.

    A run that ends on the time limit also shows `VICTORY`, so the title is the only
    outcome evidence. `撤离点` is misread on some frames (`微离点`); the `地图` label of
    the same block reads cleanly on every captured result page.
    """
    words = _words(op, screen, _RESULT_TITLE)
    titles = [title for title in _RESULT_TITLES if any(title in word for word in words)]
    if len(titles) != 1 or '地图' not in _words(op, screen, _RESULT_MAP):
        return None
    return titles[0]


def result_continue_visible(op, screen):
    return '继续' in _words(op, screen, _RESULT_CONTINUE)


def warehouse_visible(op, screen):
    return ('长按入库' in _words(op, screen, _WAREHOUSE_DEPOSIT)
            and '返回研究站' in _words(op, screen, _WAREHOUSE_RETURN))


def exit_from_pause(op, screen):
    # The Y keycap is a coloured glyph: 0 of 52 edge-swept crops of the only pause frame read it
    # (the full-frame read does), so gate on 退出 from the same row instead. That band starts
    # right of 脱离卡死, whose key is X.
    if not pause_visible(op, screen) or '退出' not in _words(op, screen, _menu(op, _PAUSE_EXIT)):
        return op.round_retry('未核验贝果暂停菜单，未操作', wait=.5)
    if not press(op.ctx, 'y'):
        return op.round_retry('手柄输入未送达', wait=.5)
    op._bagel_exit_y = 1
    return op.round_wait('等待退出确认', wait=.6)


def continue_result(op, screen):
    # The 继续 keycap is a single glyph the crop OCR reads only in the 1-px-exact rectangle it
    # was sampled with; one pixel off it is gone, and it is absent on every third-party
    # VICTORY frame, while the title and 继续 read everywhere. Those two decide instead.
    #
    # 2026-11-27 实机：结算页入场动画吃掉第一次点按（送达≠生效），DEFEAT 页停留 40 秒
    # 直到超时；手动补按同一枚 xbox_a 立刻进仓库。页面仍在就按间隔补按，上限后到点
    # 由节点超时判失败。补按只在标题与「继续」同时可见时发出，进到仓库后不会再按。
    if result_title(op, screen) is None or not result_continue_visible(op, screen):
        return op.round_retry('未核验结算页与继续键，未操作', wait=.5)
    now = time.monotonic()
    presses = getattr(op, '_bagel_result_a', 0)
    if presses:
        if presses >= RESULT_CONTINUE_PRESS_LIMIT:
            return op.round_wait('结算页点按继续未生效，等待节点超时', wait=.6)
        if now - getattr(op, '_bagel_result_a_at', 0.0) < RESULT_CONTINUE_PRESS_SECONDS:
            return op.round_wait('等待结算仓库', wait=.6)
    if not press(op.ctx, 'a'):
        return op.round_retry('手柄输入未送达', wait=.5)
    op._bagel_result_a = presses + 1
    op._bagel_result_a_at = now
    return op.round_wait('等待结算仓库', wait=.6)


def warehouse_capacity(op, screen):
    words = _words(op, screen, _WAREHOUSE_CAPACITY)
    counts = [match[1] for word in words if (match := re.fullmatch(r'全部[（(]([0-9]+/[0-9]+)[）)]', word))]
    return counts[0] if len(counts) == 1 else ''


def return_from_warehouse(op, screen):
    if not warehouse_visible(op, screen):
        return op.round_retry('未核验结算仓库，未操作', wait=.5)
    if not press(op.ctx, 'start'):
        return op.round_retry('手柄输入未送达', wait=.5)
    return op.round_success('已请求返回研究站', wait=1)
