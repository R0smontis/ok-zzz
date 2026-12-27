"""Controller navigation for the Bagel hub and map-selection screen."""
import re
import time
from math import ceil, floor, isfinite

import cv2
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press
from src.navigation.common import bump, focus_mask, in_rect, norm_text, ocr_rows
from src.runtime.frame_geometry import FrameGeometry

_HUB = Rect(120, 20, 520, 135)
_HUB_GO = Rect(1190, 770, 1740, 983)
_MAP = Rect(615, 195, 1120, 365)
_MAP_READY = Rect(1440, 835, 1750, 980)
_MAP_LOCK = Rect(930, 540, 1420, 760)
from zzz_od.application.bagel.defs import SELECT_PAGE_MAPS as _MAP_ORDER
_MAP_CARDS = {'城郊幻境': Rect(230, 277, 490, 359), '雅努斯幻境': Rect(230, 493, 490, 563),
              '黑水基地': Rect(250, 715, 470, 786), '拉力调查模式': Rect(240, 930, 480, 1000)}
_UNLOCK_TITLE = Rect(826, 449, 1094, 530)
_UNLOCK_BODY = Rect(461, 526, 1451, 597)
_UNLOCK_CONFIRM = Rect(830, 622, 1090, 673)
_UNLOCK_FOOTER = Rect(875, 698, 1045, 763)
_LEVELS = {5: '简易', 20: '常规', 40: '困难', 60: '高危'}

_ENTRY_CANCEL = Rect(685, 585, 961, 677)
_ENTRY_CONFIRM = Rect(974, 585, 1252, 677)
# The `A 选择` footer sits ~55 px lower on a native 16:9 client than on the 16:10 frame it was
# sampled from; the 16:10 band (663-730) clipped the row, so the crop read nothing and 确认 was
# never pressed (2026-11-25 19:03 live exit). This band holds the row on both clients.
_ENTRY_FOOTER = Rect(880, 640, 1120, 770)
_RUN_MAP_HEADER = Rect(1150, 10, 1750, 126)
_RUN_MAP_TABS = Rect(1320, 110, 1880, 220)
_RUN_MAP_BACK = Rect(89, 31, 140, 71)
# Wide title band: the pad recording shows `×VICTORY×` from x=784, the live frames from x=822.
_RESULT_TITLE = Rect(778, 85, 1135, 208)
_RESULT_TITLE_WIDE = Rect(690, 99, 1220, 245)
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
# 同一行在 16:10 画面向上移约 32–40 px；只读推荐价值，避开背包数量和出发按钮。
_MAP_VALUE = Rect(1090, 924, 1440, 982)
_PREPARE_VALUE = Rect(1550, 845, 1830, 900)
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


def _fresh_button_frame(op, marker):
    """OCR 处理和前台切换可能耗尽重按间隔，同一截图仍只允许一次操作。"""
    previous = op.__dict__.get(marker)
    current = op.last_screenshot_time
    return (type(current) in (int, float) and isfinite(current)
            and (previous is None or current > previous))


def handle_entry_overlay(op, screen):
    """Advance only observed Bagel onboarding pages; unknown dialogs stay untouched."""
    from onedragon.utils.log_utils import log
    if not _fresh_button_frame(op, '_bagel_intro_frame'):
        return op.round_wait('等待贝果引导新画面', wait=.3)
    unlock = handle_map_unlock(op, screen)
    if unlock is not None:
        return unlock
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
    presses = op.__dict__.get('_bagel_intro_presses', 0)
    if presses >= 20:
        return op.round_fail('贝果引导未能结束，停止并保留现场')
    log.info('贝果入口引导：已核验页面，手柄 %s', button.upper())
    if not press(op.ctx, button, hold):
        return op.round_retry('贝果引导输入未送达', wait=.5)
    op._bagel_intro_presses = presses + 1
    op._bagel_intro_frame = op.last_screenshot_time
    op._bagel_intro_pressed_at = time.monotonic()
    return op.round_wait('处理贝果入口引导，等待新画面', wait=.6)


def _map_header(op, screen):
    words = _words(op, screen, _MAP)
    # B 录像切换到城郊时，标题在多个清晰帧读成「城郑幻境」，等级冒号偶尔丢失。
    maps = {'城郊幻境' if word == '城郑幻境' else word for word in words} & set(_MAP_ORDER)
    levels = {int(match[1]) for word in words
              if (match := re.fullmatch(r'推荐等级[:：]?Lv\.?([0-9]+)', word, re.I))}
    if len(maps) != 1 or len(levels) != 1:
        return None
    tier = _LEVELS.get(levels.pop())
    if tier is None:
        return None
    return maps.pop(), tier


def _unlock_focus(op, screen, rect):
    box = _menu(op, rect)
    crop = screen[box.y1:box.y2, box.x1:box.x2]
    return float(focus_mask(crop).mean()) if crop.size else 0.


def map_obscured(op, screen):
    """解锁弹窗下的地图、等级、推荐金额、前往备战均仍可读。"""
    stamp = op.__dict__.get('_bagel_unlock_frame')
    if stamp is not None and op.last_screenshot_time <= stamp:
        return True
    return ('新关卡解锁' in _words(op, screen, _menu(op, _UNLOCK_TITLE))
            or _unlock_focus(op, screen, _UNLOCK_CONFIRM) > .25
            or any(word in ('确认', '取消') for word in _words(op, screen, _menu(op, _UNLOCK_CONFIRM))))


def handle_map_unlock(op, screen):
    """只关闭实测的城郊四难度通知。关闭后游戏会改变难度，必须重读选图。"""
    from zzz_od.application.bagel.defs import pad_driven

    stamp = op.__dict__.get('_bagel_unlock_frame')
    if stamp is not None and op.last_screenshot_time <= stamp:
        return op.round_wait('等待解锁提示后新画面', wait=.4)
    title = _words(op, screen, _menu(op, _UNLOCK_TITLE))
    if '新关卡解锁' not in title:
        return None
    if stamp is not None:
        return op.round_wait('等待解锁提示关闭', wait=.4)
    header = _map_header(op, screen)
    if (title != ['新关卡解锁'] or not header or header[0] != '城郊幻境'
            or ''.join(_words(op, screen, _menu(op, _UNLOCK_BODY))) != '城郊幻境简易常规困难高危'
            or _words(op, screen, _menu(op, _UNLOCK_CONFIRM)) != ['确认']
            or _unlock_focus(op, screen, _UNLOCK_CONFIRM) < .65
            or _unlock_focus(op, screen, Rect(670, 622, 800, 673)) > .1
            or _unlock_focus(op, screen, Rect(1120, 622, 1250, 673)) > .1):
        return op.round_wait('未核验新关卡解锁提示，未操作', wait=.4)
    if pad_driven(op.ctx):
        if ''.join(_words(op, screen, _menu(op, _UNLOCK_FOOTER))) != 'A确定':
            return op.round_wait('等待核验解锁提示按键', wait=.4)
        sent = press(op.ctx, 'a')
    else:
        sent = op.ctx.controller.click(_menu(op, _UNLOCK_CONFIRM).center)
    if not sent:
        return op.round_retry('解锁提示输入未送达', wait=.5)
    op._bagel_unlock_frame = op.last_screenshot_time
    return op.round_wait('已确认城郊幻境解锁，等待重新核对选图', wait=.6)


def map_selection(op, screen):
    header = _map_header(op, screen)
    return header if header and not map_obscured(op, screen) else None


def map_card_locked(op, screen):
    """只核对左栏的目标卡，难度标签和相邻地图也会显示 LOCKED。"""
    card = _MAP_CARDS.get(op.map_name)
    if card is None:
        return False
    words = _words(op, screen, _menu(op, card))
    return any(word.upper() == 'LOCKED' or word == '未解锁' for word in words)


def map_card_center(op, screen):
    """新列表的行距小于旧版。仅在目标卡名称吻合时使用新坐标。"""
    card = _MAP_CARDS.get(op.map_name)
    if card is not None:
        rect = _menu(op, card)
        if _words(op, screen, rect) == [op.map_name]:
            return rect.center
    return None


def prepare_visible(op, screen):
    return ('预设组合' in _words(op, screen, _PREPARE_PRESET)
            and '前往空洞' in _words(op, screen, _PREPARE_GO))


def _recommended_value(words: list[str], label: str) -> str | None:
    # 选图页的金币会贴在标签末尾、金额开头或单独成框。金额只能来自最后一个完整框。
    if not 1 <= len(words) <= 3 or not words[0].startswith(label):
        return None
    coin = '[⚽😂@]?' if label == '推荐装备价值' else ''
    if len(words) == 3 and words[1] not in ('⚽', '😂', '@'):
        return None
    match = re.fullmatch(rf'{label}[:：]?{coin}([0-9]{{5,6}})', ''.join(words))
    return match[1] if match and words[-1].endswith(match[1]) else None


def prepare_recommended_value(op, screen) -> str | None:
    words = _words(op, screen, _menu(op, _PREPARE_VALUE))
    # 城郊常规实帧的装备图标被读成了 ④。避开图标重读，两个完整金额必须一致。
    if len(words) == 1 and words[0].startswith('④推荐价值'):
        value = _recommended_value([words[0][1:]], '推荐价值')
        if value is None:
            return None
        text = _words(op, screen, _menu(op, Rect(1643, 850, 1830, 895)))
        return value if value == _recommended_value(text, '推荐价值') else None
    return _recommended_value(words, '推荐价值')


def handle_prepare_guide(op, screen):
    """推进已核验的备战引导，并取消自动启用助战物资。"""
    # 先核验弹窗，防止过渡帧右上角残留的「下一步」触发默认聚焦的确认。
    offer = ''.join(_words(op, screen, _menu(op, Rect(620, 284, 1310, 365))))
    cancel = _menu(op, Rect(675, 793, 952, 870))
    confirm = _menu(op, Rect(971, 793, 1265, 870))
    offer_terms = ('是否确认自动开启', '助战物资', '预使用功能')
    if any(text in offer for text in offer_terms):
        if not all(text in offer for text in offer_terms):
            return op.round_wait('等待核验助战物资弹窗', wait=.4)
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

    if '玩法引导' in _words(op, screen, _menu(op, Rect(320, 218, 530, 303))):
        heading = set(_words(op, screen, _menu(op, Rect(350, 335, 790, 404))))
        pages = set(_words(op, screen, _menu(op, Rect(900, 798, 1195, 874))))
        # 末页灰色的「下一页」也能被读出，必须让页码和小标题同时指向同一页。
        titles = heading & {'战备审核', '如何获得高价值物资'}
        numbers = {text for text in pages if _CAPACITY.fullmatch(text)}
        if titles == {'战备审核'} and numbers == {'01/02'} and '下一页' in pages:
            return _prepare_guide_step(op, '战备引导第一页', 'dpad_right', '手柄翻到战备引导第二页')
        if (titles == {'如何获得高价值物资'} and numbers == {'02/02'}
                and '返回' in _words(op, screen, _menu(op, Rect(905, 899, 1035, 963)))):
            return _prepare_guide_step(op, '战备引导第二页', 'b', '手柄关闭已翻完的战备引导')
        return op.round_wait('等待核验战备引导页码', wait=.4)

    hint = ''.join(_words(op, screen, _menu(op, Rect(1400, 20, 1870, 167))))
    if '下一步' in hint:
        for phrase in ('新增了', '原本的物资移入仓库', '可随时关闭预装备功能'):
            if phrase in hint and (phrase != '新增了' or '助战物资' in hint and '预使用功能' in hint):
                if '取消' in _words(op, screen, cancel) or '确认' in _words(op, screen, confirm):
                    return op.round_wait('等待核验助战物资弹窗', wait=.4)
                return _prepare_guide_step(op, phrase, 'a', '手柄推进助战物资引导')
    return None


def _prepare_guide_step(op, page, key, status):
    # 同一页只发一次输入。末页提示按 A 后会弹出默认聚焦「确认」的弹窗。
    sent = op.__dict__.setdefault('_bagel_prepare_guide_actions', set())
    if page in sent:
        return op.round_wait('等待备战引导切换', wait=.4)
    if not op._fresh_frame(op.__dict__.get('_bagel_menu_input_frame')):
        return op.round_wait('等待备战引导新画面', wait=.4)
    if not _pad_input_allowed(op):
        return op.round_fail('备战引导中断，请重新核对焦点')
    if not press(op.ctx, key):
        return op.round_retry('备战引导输入未送达', wait=.5)
    op._bagel_menu_input_frame = op.last_screenshot_time
    sent.add(page)
    return op.round_wait(status, wait=.6)


def prepare_containers(op, screen):
    values = {}
    for name, rect in (('背包数量', _PREPARE_BACKPACK), ('安全箱数量', _PREPARE_SAFE)):
        lines = [word for word in _words(op, screen, rect) if _CAPACITY.fullmatch(word)]
        values[name] = lines[0] if len(lines) == 1 else ''
    return values


def preset_panel_visible(op, screen):
    return screen is not None and preset_page(op, screen) is not None


_PREPARE_SHELF_COLUMNS = (470, 574, 679, 782)
_PREPARE_SHELF_LABELS = frozenset(('失衡', '伤害', '隐匿', '破盾', '异常', '搜索', '充能', '聚怪', '生命', '修复'))
_PREPARE_SHELF_CELL = re.compile(r'([\u4e00-\u9fff]{2})[×xX][1-3]')


def without_prepare_shelf(op, screen, rows, text: str) -> str:
    """只排除备战货架上能完整核对的供应行，中央的「修复×3」仍是风险提示。"""
    if '修复' not in text or not prepare_visible(op, screen):
        return text
    # P12 的 16:10 货架最后一排有三格或四格。16:9 的入场提示区仅覆盖右段。
    for y, centers, names in (
        (358, (262, 367, 470), ('生命', '生命', '修复')),
        (358, (262, 367, 470, 575), ('生命', '生命', '生命', '修复')),
        (581, (472, 574, 679, 782), ('修复', '生命', '生命', '生命')),
        (706, (472, 574, 679, 782), ('生命', '生命', '修复', '修复')),
    ):
        line = sorted((row for row in rows if abs(row.center.y - y) <= 10), key=lambda row: row.center.x)
        if len(line) != len(names):
            continue
        words = [norm_text(row.data) for row in line]
        if all(abs(row.center.x - x) <= 8 and re.fullmatch(name + r'[×xX][1-3]', word)
               for row, x, name, word in zip(line, centers, names, words)):
            text = text.replace(''.join(words), '', 1)
    # 货架第四列在实机画面中可能是带数量的图标（OCR 不产出行），
    # 提示区实际只会读到右侧 574/679/782 三格；四格齐全时一并核对。
    ordered = sorted(rows, key=lambda row: (row.center.y, row.center.x))
    lines = []
    for row in ordered:
        if not lines or abs(row.center.y - lines[-1][0].center.y) > 10:
            lines.append([row])
        else:
            lines[-1].append(row)
    for line in lines:
        if len(line) == 3:
            centers = _PREPARE_SHELF_COLUMNS[1:]
        elif len(line) == 4:
            centers = _PREPARE_SHELF_COLUMNS
        else:
            continue
        line = sorted(line, key=lambda row: row.center.x)
        words = [norm_text(row.data) for row in line]
        cells = [_PREPARE_SHELF_CELL.fullmatch(word) for word in words]
        if (all(abs(row.center.x - x) <= 8 for row, x in zip(line, centers))
                and all(cell is not None and cell.group(1) in _PREPARE_SHELF_LABELS for cell in cells)):
            text = text.replace(''.join(words), '', 1)
    return text


def preset_dialog_visible(op, screen) -> bool:
    """检查面板和备战页中央的弹窗，避开卡底常驻的「覆盖预设」按钮。"""
    # 第三张卡移至中央时，右方空卡 x=1294 起会提示「点击覆盖预设」。
    right = 1270 if preset_shifted(op, screen) else 1435
    left = 210 if _menu_point(op, 0, 255)[1] > 265 else 420
    rows = ocr_rows(op, screen, _menu(op, Rect(left, 255, right, 865)))
    text = without_prepare_shelf(op, screen, rows, ''.join(norm_text(row.data) for row in rows))
    return any(word in text for word in (
        '取消', '确认', '确定', '是否', '请输入', '命名', '改名', '覆盖', '保存',
        '消耗', '购买', '扣除', '扣款', '支付', '花费', '付费', '收费', '出售', '兑换', '使用道具',
        '耐久', '修理', '维修', '修复', '不足', '替换',
    ))


# 16:9 实录中连续向右两次，第三张卡从 x=1626 移到 x=321。
# 左移再右移后同一张卡回到 x=843，不能由卡名或标题数字推算横移。
_PRESET_CARD_X0: int = 60
_PRESET_CARD_PITCH: int = 783
_PRESET_SHIFTED_X0: int = 321
_PRESET_CARD_WIDTH: int = 750
_PRESET_CARD_HEADER_Y: tuple[int, int] = (160, 261)
_PRESET_CARD_MAX: int = 3
# 卡头里不是名称也不是价值的固定行：键帽、详情标签、乘号。
_PRESET_HEADER_NOISE: frozenset[str] = frozenset({'LS', 'X', '×', '详情', 'x'})


def preset_focused_left(op, screen) -> int | None:
    """当前高亮卡片左缘（16:9 参考系）：未横移 60/843，横移后 321/1104。"""
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return None
    y1, y2 = _PRESET_FOCUS_BAND_Y
    scores = []
    for left in (_PRESET_CARD_X0, _PRESET_CARD_X0 + _PRESET_CARD_PITCH,
                 _PRESET_SHIFTED_X0, _PRESET_SHIFTED_X0 + _PRESET_CARD_PITCH):
        xa, ya = _menu_point(op, left + 30, y1)
        xb, yb = _menu_point(op, min(left + _PRESET_CARD_WIDTH - 40, 1920), y2)
        band = screen[floor(ya):ceil(yb), floor(xa):ceil(xb)]
        if band.size == 0:
            continue
        scores.append((float(focus_mask(band).mean()), left))
    if not scores:
        return None
    score, left = max(scores)
    return left if score >= _PRESET_FOCUS_MIN else None


def preset_shifted(op, screen) -> bool:
    """横移布局：当前高亮卡位于 321 或 1104 列（左右两格都可能是焦点卡）。"""
    return preset_focused_left(op, screen) in (
        _PRESET_SHIFTED_X0, _PRESET_SHIFTED_X0 + _PRESET_CARD_PITCH,
    )


def preset_page(op, screen) -> tuple[int, int] | None:
    """预设面板标题括号里的两个数字；面板不在或读不出时返回 None。

    注意：``(2/5)`` 的含义没有实机证据——可能是当前页/总页数，也可能是
    已应用件数/总件数，**不能当作可翻页的依据**。预设面板实际核验过的移动
    只有 dpad_right 逐张横移；LS 键帽旁是铅笔图标（改名键）。本函数只作原始读数。
    """
    titles = [match for word in _words(op, screen, _menu(op, _PRESET_TITLE))
              if (match := re.fullmatch(r'预设组合[(（]([0-9]+)/([0-9]+)[)）]', word))]
    return (int(titles[0][1]), int(titles[0][2])) if len(titles) == 1 else None


def _preset_short_name(op, screen, left: int) -> str:
    """整条卡头 OCR 易漏单数字。只在名称栏放大补读，避开详情和价值。"""
    rect = _menu(op, Rect(left + 20, 180, left + 240, 238))
    crop = screen[rect.y1:rect.y2, rect.x1:rect.x2]
    if not crop.size or not crop.any():
        return ''
    enlarged = cv2.resize(crop, None, fx=3, fy=3)
    height, width = enlarged.shape[:2]
    rows = ocr_rows(op, enlarged, Rect(0, 0, width, height), threshold=.9)
    if len(rows) != 1:
        return ''
    text = norm_text(rows[0].data)
    return text if re.fullmatch(r'[0-9]', text) else ''


def preset_cards(op, screen) -> list[tuple[str, str]]:
    """当前页每张可见预设卡的（显示名, 价值）；读不到的字段为空串。

    未改名的卡显示序号（`0`、`1`）或默认名 `未命名方案`，读到的就是这个显示文本；
    价值是卡头右侧的金币数，换装后须与武备、装备、道具合计一致。
    """
    shifted = preset_shifted(op, screen)
    cards = []
    y1, y2 = _PRESET_CARD_HEADER_Y
    if shifted:
        # 保留逻辑位置。上一张卡只剩右侧价格，用于和移动前的读数交叉核对。
        # 左侧边缘偶带装饰图标 OCR（实机出现「🌙」），只取唯一金币数字。
        previous = _words(op, screen, _menu(op, Rect(143, y1, 276, y2)))
        prices = [word for word in previous if re.fullmatch(r'[1-9][0-9]{2,5}', word)]
        price = prices[0] if len(prices) == 1 else ''
        cards.extend([('', ''), ('', price)])
    edges = _preset_card_edges(shifted)
    for index, (x1, x2) in enumerate(edges):
        # 2026-12-17 实机：横移到第二张后，末张空卡右侧单独的 `0` 在窄裁框里
        # 读不出；首轮保持原窄框，无值时才用带上下/右侧留白的宽框补读。
        scans = [Rect(x1, y1, x2, y2)]
        if shifted and index == len(edges) - 1:
            scans.append(Rect(x1, 150, 1920, 270))
        name, value = '', ''
        for scan in scans:
            band = _menu(op, scan)
            rows = [row for row in ocr_rows(op, screen, band) if row.data]
            texts = [(norm_text(row.data), row) for row in rows]
            # 数字名称、金币数和「详情」不能相互代替。多段名称不截取其中一段猜测。
            name_end, _ = _menu_point(op, x1 + 255, y1)
            values = [text for text, row in texts if row.center.x >= band.center.x
                      and re.fullmatch(r'0|[1-9][0-9]{2,}', text)]
            value = values[0] if len(values) == 1 else ''
            names = [
                text for text, row in texts if row.center.x < name_end and text
                and text not in _PRESET_HEADER_NOISE and not re.fullmatch(r'[0-9]{3,}', text)
            ]
            name = names[0] if len(names) == 1 else ''
            if not names and (value or x2 == 1920):
                name = _preset_short_name(op, screen, x1)
            if name and value:
                break
        if len(name) == 1 and not name.isdigit():
            # 聚焦时窄框偶把单个数字名称读成 A/S；名称栏放大复核一次。
            short = _preset_short_name(op, screen, x1)
            if short.isdigit():
                name = short
        # Keep one result per physical slot. Compacting unread cards shifts the
        # indices consumed by match_preset_card and can select a different card.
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


def _preset_card_edges(shifted: bool = False) -> list[tuple[int, int]]:
    """一页内各卡的 16:9 参考系 (左缘, 右缘)；与 preset_cards 同一套卡几何。"""
    edges = []
    for index in range(_PRESET_CARD_MAX):
        x1 = (_PRESET_SHIFTED_X0 if shifted else _PRESET_CARD_X0) + index * _PRESET_CARD_PITCH
        if x1 >= 1920 - 100:
            break
        edges.append((x1, min(x1 + _PRESET_CARD_WIDTH, 1920)))
    return edges


def preset_focused_card(op, screen) -> int | None:
    """唯一带卡头高亮带的卡序号（本页 0 起）；零张或多张都返回 None。

    证据：`p12-preset-panel` 实机帧第 0 卡卡头有横贯卡宽的黄色高亮带
    （y≈192-202 密度 0.59），其余卡同一位置为 0.00。

    16:9 第三张横移到中央时仍返回原逻辑序号 2。
    """
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return None
    shifted = preset_shifted(op, screen)
    hits = []
    y1, y2 = _PRESET_FOCUS_BAND_Y
    for index, (x1, x2) in enumerate(_preset_card_edges(shifted)):
        xa, ya = _menu_point(op, x1 + 20, y1)
        xb, yb = _menu_point(op, x2 - 20, y2)
        band = screen[floor(ya):ceil(yb), floor(xa):ceil(xb)]
        if band.size == 0:
            continue
        if float(focus_mask(band).mean()) >= _PRESET_FOCUS_MIN:
            hits.append(index)
    if len(hits) != 1:
        return None
    index = hits[0]
    # 右侧半张空卡也有「覆盖预设」。只认焦点卡自己右下的「应用预设」和绿色 A 键帽。
    left = (_PRESET_SHIFTED_X0 if shifted else _PRESET_CARD_X0) + index * _PRESET_CARD_PITCH
    if left + 745 > 1920:
        return None
    action = _menu(op, Rect(left + 450, 850, left + 745, 950))
    labels = _words(op, screen, action)
    if labels.count('应用预设') != 1 or any('覆盖' in word or '改名' in word for word in labels):
        return None
    key = _menu(op, Rect(left + 470, 882, left + 528, 918))
    glyph = screen[key.y1:key.y2, key.x1:key.x2]
    if not glyph.size or cv2.countNonZero(cv2.inRange(glyph, (0, 130, 35), (90, 255, 180))) < 40:
        return None
    return index + 2 if shifted else index


def preset_slot_centers(op, index: int, left: int | None = None):
    """仅在目标卡完整显示时读取。武备在每个头像的右方。"""
    from onedragon.base.geometry.point import Point
    if left is not None:
        offset = left - _PRESET_CARD_X0
    else:
        offset = _PRESET_SHIFTED_X0 - _PRESET_CARD_X0 if index == 2 else index * _PRESET_CARD_PITCH
    centers = ((357, 412), (357, 568), (357, 725),
               (505, 400), (607, 400), (709, 400),
               (530, 613), (684, 613), (530, 742), (684, 742))
    return tuple(Point(round(x), round(y)) for x, y in (
        _menu_point(op, cx + offset, cy) for cx, cy in centers
    ))


def preset_item_quantity(op, screen, center) -> int | None:
    """卡片道具格下方是单行数字，先裁出完整字符，避免取到其它格数量。"""
    _, y = _menu_point(op, 960, 595)
    y = center.y + round(y - 540)
    crop = screen[y - 13:y + 13, center.x - 20:center.x + 20]
    if crop.shape != (26, 40, 3):
        return None
    matcher = op.ctx.ocr_service.ocr_matcher
    # 40×26 原尺寸会把 2 误读成 3、漏掉 1；3× 放大后识别稳定，原图仅在放大失败时兜底。
    text = norm_text(matcher.run_ocr_single_line(
        cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
    ))
    if not re.fullmatch(r'[1-9][0-9]?', text):
        text = norm_text(matcher.run_ocr_single_line(crop))
    return int(text) if re.fullmatch(r'[1-9][0-9]?', text) else None


def prepare_preset_quantities(op, screen, occupied) -> tuple[int | None, ...]:
    """备战页的道具名称和数量同一行。读取乘号后的数量，保留空槽位置。"""
    counts = []
    for active, (x, y) in zip(occupied, ((1546, 560), (1710, 560), (1546, 700), (1710, 700))):
        if not active:
            counts.append(None)
            continue
        words = _words(op, screen, _menu(op, Rect(x - 70, y - 17, x + 70, y + 17)))
        match = re.fullmatch(r'[\u4e00-\u9fff]+[×xX]([1-9][0-9]?)', ''.join(words))
        counts.append(int(match[1]) if match else None)
    return tuple(counts)


def prepare_preset_value(op, screen) -> int | None:
    """三项分别为武备、装备、道具价值，均需唯一读到。"""
    total = 0
    for rect in (Rect(1285, 170, 1389, 225), Rect(1700, 170, 1816, 225), Rect(1700, 395, 1816, 451)):
        amounts = [word for word in _words(op, screen, _menu(op, rect)) if re.fullmatch(r'0|[1-9][0-9]{2,5}', word)]
        if len(amounts) != 1:
            return None
        total += int(amounts[0])
    return total


def support_loadout_visible(op, screen) -> bool:
    """16:9 常规助战：绿色启用标志与六把白锁必须同时存在，不能只认同价自有物资。"""
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return False
    indicator = cv2.cvtColor(screen[900:946, 1398:1444], cv2.COLOR_RGB2HSV)
    green = cv2.countNonZero(cv2.inRange(indicator, (34, 100, 100), (80, 255, 255)))
    if not 700 <= green <= 1150:
        return False
    for x, y in ((1396, 332), (1396, 537), (1396, 742), (1553, 312), (1609, 533), (1777, 533)):
        area = screen[y - 12:y + 12, x - 12:x + 12]
        mask = cv2.inRange(area, (157, 157, 157), (255, 255, 255))
        left, top, width, height = cv2.boundingRect(mask)
        if (abs(left - 5) > 1 or abs(top - 3) > 1 or width not in (14, 15) or height not in (18, 19)
                or not 170 <= cv2.countNonZero(mask) <= 210 or mask[7, 12]
                or not (mask[12, 7] and mask[12, 17])):
            return False
    return (prepare_preset_value(op, screen) == 700
            and prepare_preset_quantities(op, screen, (2, 1, None, None)) == (2, 1, None, None))


def _pad_input_allowed(op):
    from zzz_od.application.bagel.defs import pad_driven
    return (getattr(op, '_resume_check', False) is not True
            and op.ctx.run_context.is_context_running and pad_driven(op.ctx))


def open_presets(op, screen):
    """Held X opens the presets; a short X on a focused agent removes that agent, so leave the agent column first."""
    from zzz_od.application.bagel.vision.screen import zero_containers

    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return op.round_retry('未取得预设画面，未操作', wait=.5)
    if preset_dialog_visible(op, screen):
        return op.round_fail('检测到预设操作提示，停止并保留现场')
    if preset_panel_visible(op, screen):
        return op.round_success('已打开预设组合')
    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    if not zero_containers(prepare_containers(op, screen)):
        return op.round_fail('打开预设前未能确认背包与安全箱为空，停止并保留现场')
    # 焦点移动和长按都只发一次，避免在迟到的面板上补发 X（详情）或方向键。
    if op.__dict__.get('_bagel_preset_steps', 0):
        if bump(op, '_bagel_preset_steps', 3):
            return op.round_fail('长按 X 未打开预设组合')
        return op.round_wait('等待预设组合', wait=.8)
    focus = _prepare_focus(op, screen)
    agent = '取消出战' in _words(op, screen, _menu(op, _PREPARE_AGENT_ACTION))
    if not _pad_input_allowed(op):
        return op.round_fail('预设选择中断，停止并保留现场')
    if focus is None:
        return op.round_retry('未核验备战焦点，未操作', wait=.5)
    in_agent_column = focus[0] < _menu_point(op, 1300, 0)[0]
    if agent != in_agent_column:
        return op.round_retry('备战焦点与按键提示不符，未操作', wait=.5)
    if agent:
        if bump(op, '_bagel_preset_focus_steps', 1):
            return op.round_fail('未核验焦点离开代理人槽，停止并保留现场')
        if not press(op.ctx, 'dpad_right'):
            return op.round_fail('预设方向输入未确认送达，停止并保留现场')
        return op.round_wait('手柄离开代理人槽', wait=.6)
    op._bagel_preset_steps = 1
    if not press(op.ctx, 'x', 1.0):
        return op.round_fail('打开预设输入未确认送达，停止并保留现场')
    return op.round_wait('等待预设组合', wait=.8)


def _prepare_focus_boxes(op, screen):
    slots = _menu(op, _PREPARE_SLOTS)
    area = screen[slots.y1:slots.y2, slots.x1:slots.x2]
    _, _, stats, _ = cv2.connectedComponentsWithStats(focus_mask(area).astype('uint8'))
    return [(x + slots.x1, y + slots.y1, w, h) for x, y, w, h, _ in stats[1:] if w > 100 and h > 100]


def _prepare_focus(op, screen):
    boxes = _prepare_focus_boxes(op, screen)
    return boxes[0] if len(boxes) == 1 else None


def prepare_unload_focus(op, screen):
    """把四边黄框映射到已知槽位，框线脉动不影响连续帧比较。"""
    return _prepare_slot_center(op, screen, _prepare_focus(op, screen))


def _prepare_slot_center(op, screen, box):
    from zzz_od.application.bagel.operation.clear_loadout import LOADOUT_CENTERS

    if box is None:
        return None
    x, y, w, h = box
    if not 110 <= h <= 180:
        return None
    mask = focus_mask(screen[y:y + h, x:x + w])
    if mask.mean() > .5 or any(side.mean() < .35 for side in (mask[:7], mask[-7:], mask[:, :7], mask[:, -7:])):
        return None
    # 实帧的代理人槽宽 273–274，武备、装备、道具槽分别约 109、113、170。
    if 255 <= w <= 290:
        centers = ((1169, slot.y) for slot in LOADOUT_CENTERS[:3])
    elif 150 <= w <= 185:
        centers = (slot.tuple() for slot in LOADOUT_CENTERS[6:])
    elif w <= 130:
        centers = (slot.tuple() for slot in LOADOUT_CENTERS[:6])
    else:
        return None
    for center in centers:
        cx, cy = _menu_point(op, *center)
        if abs(cx - (x + w / 2)) <= 18 and abs(cy - (y + h / 2)) <= 30:
            return center
    return None


def unload_dialog_visible(op, screen):
    # 备战页左侧的货架可出现「修复×3」；仅检查货架与右侧武备之间的弹窗区。
    text = ''.join(_words(op, screen, _menu(op, Rect(840, 255, 1290, 870))))
    return any(word in text for word in (
        '取消', '确认', '确定', '是否', '不足', '消耗', '购买', '支付', '出售', '丢弃',
        '替换', '修复', '修理', '耐久', '放入背包', '放入安全箱', '获取途径', '已满',
    ))


def prepare_storage_focus(op, screen, values):
    """区分右侧槽位、右下容器总览与左侧背包。只有左侧焦点会显示长按 X。"""
    from zzz_od.application.bagel.vision.screen import complete_containers

    if (getattr(screen, 'shape', None) != (1080, 1920, 3) or _menu_point(op, 0, 0) != (0, 0)
            or not complete_containers(values)
            or not prepare_visible(op, screen) or unload_dialog_visible(op, screen)):
        return None
    boxes = _prepare_focus_boxes(op, screen)
    mask = focus_mask(screen[78:780, 190:858]).astype('uint8')
    stats = cv2.connectedComponentsWithStats(mask)[2]
    grids = [(x, y) for x, y, w, h, area in stats[1:]
             if 98 <= w <= 114 and 113 <= h <= 128 and 900 <= area <= 3200]
    # 切换栏位时左右可能同时高亮，右侧多个框也不能当成左栏独占焦点。
    if len(boxes) + len(grids) != 1:
        return None
    if boxes:
        slot = _prepare_slot_center(op, screen, boxes[0])
        if slot is not None:
            return slot
    # 16:9 原生备战页的左栏与右侧总览各有一组读数，遮挡时不能只用其中一组。
    backpack = ''.join(_words(op, screen, Rect(190, 30, 490, 90)))
    safe = ''.join(_words(op, screen, Rect(190, 780, 500, 840)))
    if (not re.fullmatch(r'背包[（(]' + values['背包数量'] + r'[)）]', backpack)
            or not re.fullmatch(r'国?安全箱[（(]' + values['安全箱数量'] + r'[)）]', safe)):
        return None
    labels = _words(op, screen, Rect(185, 980, 450, 1078))
    footer = _words(op, screen, Rect(1260, 1000, 1915, 1075))
    if '选择' not in footer or '返回' not in footer:
        return None
    if boxes:
        x, y, w, h = boxes[0]
        edges = focus_mask(screen[y:y + h, x:x + w])
        if (labels == ['前往仓库'] and abs(x - 1449) <= 5 and abs(y - 741) <= 5
                and abs(w - 368) <= 6 and abs(h - 101) <= 4 and edges.mean() < .4
                and all(side.mean() > .35 for side in (edges[:7], edges[:, :7], edges[:, -7:]))):
            return '总览'
        return None
    if (abs(grids[0][0] - 23) > 5 or abs(grids[0][1] - 11) > 5
            or labels not in (['X', '前往仓库'], ['前往仓库'])):
        return None
    # 键鼠 B 和未选中时的相同文字均没有蓝色 X 和上方白色三角。
    icon = screen[1008:1041, 204:234]
    blue = (icon[:, :, 0] < 80) & (icon[:, :, 1] > 115) & (icon[:, :, 2] > 180)
    marker = screen[994:1006, 205:231].min(axis=2) > 210
    if 80 <= blue.sum() <= 220 and 30 <= marker.sum() <= 85:
        return '背包'
    return None


def unload_slot(op, screen, center):
    """调用方已核对容器、弹窗与两帧稳定性。代理人上的 X 是取消出战。"""
    from zzz_od.application.bagel.operation.transfer import carried_slot_state

    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    focus = prepare_unload_focus(op, screen)
    if focus is None:
        return op.round_retry('未核验备战焦点，未操作', wait=.5)
    if focus != center.tuple():
        if bump(op, '_bagel_unload_focus_steps', 10):
            return op.round_fail('手柄焦点未能移到待卸槽位')
        # 装备三列、道具两列，按横轴优先会在两件道具间来回移动，无法到达中间装备。
        dx, dy = center.x - focus[0], center.y - focus[1]
        key = (('dpad_right' if dx > 0 else 'dpad_left') if focus[0] < 1300 or abs(dx) >= abs(dy)
               else ('dpad_down' if dy > 0 else 'dpad_up'))
        if op.pause_generation or not op.ctx.run_context.is_context_running:
            return op.round_fail('卸装已暂停，请重新核对战备')
        if not press(op.ctx, key):
            return op.round_fail('移动焦点输入未确认送达，停止并保留现场')
        op._bagel_unload_origin = focus
        return op.round_wait('手柄移动备战焦点', wait=.6)
    if focus[0] < 1300 or carried_slot_state(screen, center) is not True:
        return op.round_fail('未核验焦点槽位有物品，未操作')
    footer = ''.join(_words(op, screen, _menu(op, _PREPARE_UNLOAD)))
    if not re.fullmatch('[Xx×]?放入仓储枢纽', footer):
        return op.round_fail('焦点槽位没有「放入仓储枢纽」，未操作')
    if '取消出战' in _words(op, screen, _menu(op, _PREPARE_AGENT_ACTION)):
        return op.round_fail('备战焦点与代理人按键提示冲突，未操作')
    if op.pause_generation or not op.ctx.run_context.is_context_running:
        return op.round_fail('卸装已暂停，请重新核对战备')
    if not press(op.ctx, 'x'):
        return op.round_fail('卸装输入未确认送达，停止并保留现场')
    op.__dict__['_bagel_unload_focus_steps'] = 0
    return op.round_success('手柄请求卸下')


def _step(op, counter, key, status, *, limit=6):
    if not _fresh_button_frame(op, '_bagel_menu_input_frame'):
        return op.round_wait('等待贝果菜单刷新', wait=.4)
    if bump(op, counter, limit):
        return op.round_fail(f'{status}未生效')
    if not press(op.ctx, key):
        return op.round_retry('手柄输入未送达', wait=.5)
    op._bagel_menu_input_frame = op.last_screenshot_time
    return op.round_wait(status, wait=.6)


def open_map(op, screen):
    switched = op.__dict__.get('_bagel_hub_pad_frame')
    if switched is not None and op.last_screenshot_time <= switched:
        return op.round_wait('等待哨站手柄焦点', wait=.4)
    unlock = handle_map_unlock(op, screen)
    if unlock is not None:
        return unlock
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
        # 插入手柄后哨站仍停留在键鼠界面。实测右键可唤出手柄焦点，只尝试一次。
        if (switched is None and not op.__dict__.get('_bagel_hub_go')
                and _words(op, screen, _menu(op, Rect(1240, 10, 1550, 90))) == ['哨站后勤']
                and not _words(op, screen, _menu(op, Rect(1600, 994, 1910, 1075)))
                and not map_obscured(op, screen)):
            if not press(op.ctx, 'dpad_right'):
                return op.round_retry('手柄输入未送达', wait=.5)
            op._bagel_hub_pad_frame = op.last_screenshot_time
            return op.round_wait('已切换手柄，等待核对前往空洞焦点', wait=.6)
        return op.round_retry('未核验「前往空洞」焦点，未操作', wait=.5)
    return _step(op, '_bagel_hub_go', 'a', '手柄打开贝果选图')


def choose_map(op, screen):
    if op.map_name not in _MAP_CARDS:
        return op.round_fail(f'不支持选择地图 {op.map_name}')
    current = map_selection(op, screen)
    if current is None:
        return op.round_retry('未核验选中地图，未操作', wait=.5)
    if current[0] == op.map_name:
        return op.round_success(f'已核对{op.map_name}')
    if map_card_locked(op, screen):
        return op.round_fail(f'{op.map_name}未解锁')
    down = _MAP_ORDER.index(current[0]) < _MAP_ORDER.index(op.map_name)
    return _step(op, '_bagel_map_steps', 'dpad_down' if down else 'dpad_up', f'手柄选择{op.map_name}')


def difficulty_lock_status(op, screen, current):
    # Only the central panel describes the selected tier. Other tabs can show LOCKED.
    order = tuple(_LEVELS.values())
    if current[0] != op.map_name or order.index(current[1]) > order.index(op.difficulty):
        return None
    words = _words(op, screen, _MAP_LOCK)
    reason = next((word for word in words if '首要委托' in word and '解锁' in word), None)
    if not reason and not any(re.fullmatch(r'.?LOCKED', word, re.I) for word in words):
        return None
    status = f'{op.map_name}·{current[1]}未解锁'
    if current[1] != op.difficulty:
        status += f'，无法切换至{op.difficulty}'
    return f'{status}：{reason}' if reason else status


def choose_difficulty(op, screen):
    from zzz_od.application.bagel.defs import DIFFICULTY_RECOMMENDED_VALUES

    current = map_selection(op, screen)
    if current is None or current[0] != op.map_name or op.map_name not in _MAP_CARDS:
        return op.round_retry('未核验选中地图与难度，未操作', wait=.5)
    locked = difficulty_lock_status(op, screen, current)
    if locked:
        return op.round_fail(locked)
    # 切换页签时等级和金额可能不同步。只与当前页签核对，目标难度可能还隔着一档。
    # 简易、部分旧画面无推荐金额，仍可依等级选图；进局前再强制核验备战页的数字。
    words = _words(op, screen, _menu(op, _MAP_VALUE))
    if words:
        value = _recommended_value(words, '推荐装备价值')
        if value is None or value != DIFFICULTY_RECOMMENDED_VALUES.get(current[1]):
            return op.round_retry(f'未核验{current[1]}推荐装备价值，未操作', wait=.5)
    if current[1] == op.difficulty:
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


def return_to_map(op, screen):
    if map_selection(op, screen) is not None:
        return op.round_success()
    if not prepare_visible(op, screen):
        return op.round_retry('等待备战返回选图', wait=.5)
    return _step(op, '_bagel_prepare_back', 'b', '手柄从备战返回选图', limit=3)


def _press_entry(op, button, status):
    # 同一设备在拦截期间完全没有发出按下报告，才允许从新帧重读提示或备战。
    # 短按后被打断也可能已经生效，不能再次发送。
    pad = getattr(op.ctx.controller, 'btn_controller', None)
    before = getattr(pad, 'pressed_reports', None)
    if press(op.ctx, button):
        return op.round_success(status)
    if (type(before) is int and op.gamepad_interrupted and _pad_input_allowed(op)
            and op.ctx.controller.btn_controller is pad and pad.pressed_reports == before):
        op._entry_frame_time = op.last_screenshot_time
        message = '重新核对入场提示' if button == 'a' else '重新核对备战和携带'
        return op.round_retry('入场按键已拦截，' + message, wait=.3)
    return op.round_fail('无法确认手柄入场请求是否生效，保留现场')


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
    if not _pad_input_allowed(op):
        return op.round_fail('手柄确认中断，停止并保留现场')
    if getattr(op, '_entry_use_pad', None) is True:
        return _press_entry(op, 'a', status)
    if not press(op.ctx, 'a'):
        return op.round_retry('手柄输入未送达', wait=.25)
    return op.round_success(status)


def _prepare_start_key_visible(op, screen):
    """手柄与键鼠共用备战文字，只有手柄的「前往空洞」左侧有三横线键帽。"""
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return False
    # 旧版和第四赛季的键帽横向相差 15 像素，16:10 实帧的中心上移至 y=883。
    rect = _menu(op, Rect(1565, 909, 1619, 937))
    part = screen[rect.y1:rect.y2, rect.x1:rect.x2]
    mask = cv2.inRange(part, (165, 165, 165), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(mask)[2]
    lines = sorted((y + h / 2, x + w / 2) for x, y, w, h, area in stats[1:]
                   if 16 <= w <= 21 and 1 <= h <= 4 and area >= 16)
    if len(lines) != 3:
        return False
    (top, left), (middle, center), (bottom, right) = lines
    return (4 <= middle - top <= 7 and 4 <= bottom - middle <= 7
            and abs(middle - part.shape[0] / 2) <= 2
            and max(abs(left - center), abs(right - center)) <= 1
            and any(abs(center + rect.x1 - x) <= 2 for x in (1584, 1599)))


def start_from_prepare(op, screen):
    """Start is the entry shortcut; X can cancel a selected agent instead."""
    if not prepare_visible(op, screen):
        return op.round_retry('未核验备战页，未操作', wait=.5)
    value = prepare_recommended_value(op, screen)
    if value is None:
        return op.round_retry('未读清备战推荐价值，未操作', wait=.5)
    if value != op.target_recommended_value:
        return op.round_fail(f'备战推荐价值 {value} 与{op.difficulty}的 {op.target_recommended_value} 不符，停止入场')
    if not _pad_input_allowed(op):
        return op.round_fail('手柄入场中断，请重新核对选图与携带')
    if not _prepare_start_key_visible(op, screen):
        return op.round_retry('未识别手柄出发按键，未操作', wait=.5)
    return _press_entry(op, 'start', '手柄请求入场')


_GAMEPLAY_GUIDE_TITLE = Rect(300, 200, 550, 320)
_GAMEPLAY_GUIDE_PAGER = Rect(860, 760, 1060, 880)
_INVESTMENT_TUTORIAL_NEXT = Rect(1600, 80, 1790, 200)


def gameplay_guide_state(op, screen):
    """高风险首局的玩法引导：标题与页码同时成立才返回 (当前页, 总页数)。"""
    title = ''.join(_words(op, screen, _menu(op, _GAMEPLAY_GUIDE_TITLE)))
    if '玩法引导' not in title:
        return None
    pager = ''.join(_words(op, screen, _menu(op, _GAMEPLAY_GUIDE_PAGER))).replace(' ', '')
    match = re.fullmatch(r'(\d{1,2})[/／](\d{1,2})', pager)
    if match is None:
        return (0, 0)
    return int(match[1]), int(match[2])


def investment_tutorial_visible(op, screen):
    """高危投资页首次教学右上角的 A 下一步；OCR 可能把三个字拆成两段。"""
    from src.navigation.common import ocr_rows
    rows = ocr_rows(op, screen, _menu(op, _INVESTMENT_TUTORIAL_NEXT), crop_first=True)
    text = ''.join(norm_text(row.data) for row in sorted(
        rows, key=lambda row: (row.center.y, row.center.x),
    ))
    return '下一步' in text


def investment_controls(op, screen):
    """仅接受录像中三处文字同时完整、唯一的投资页，不用模糊匹配授权点击。"""
    controls = {}
    for name, text in (('投资标题', '投资金额'), ('投资最小值', 'MIN'), ('零投资前往空洞', '前往空洞')):
        area = op.ctx.screen_loader.get_area('贝果-入场确认', name)
        if area is None:
            return None
        rows = ocr_rows(op, screen, area.pc_rect, crop_first=True)
        if len(rows) != 1 or norm_text(rows[0].data) != text or not in_rect(rows[0].center, area.pc_rect):
            return None
        controls[name] = rows[0].center
    return controls


def _opening_map_seconds(header):
    timers = [int(match[1]) for word in header if (match := re.fullmatch(r'即将开始00[:：]([0-5][0-9])', word))]
    return timers[0] if len(timers) == 1 and header.count('图例') == 1 else None


def run_map_visible(op, screen):
    """手柄的图例在键鼠识别框左侧，16:10 的顶栏还会整体下移。"""
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return False
    header = _words(op, screen, _RUN_MAP_HEADER)
    seconds = _opening_map_seconds(header)
    if seconds is not None:
        from src.runtime import stage_watchdog
        monitor = stage_watchdog.active
        if monitor is not None:
            monitor.countdown(op, seconds)
    return '图例' in header


def opening_map_back(op, screen):
    """局中大地图和撤离过渡也有图例及任务页签，只有开局显示「即将开始」。"""
    header = _words(op, screen, _RUN_MAP_HEADER)
    seconds = _opening_map_seconds(header)
    if seconds is None or seconds <= 2:
        return None
    if _words(op, screen, _RUN_MAP_TABS) != ['任务', '愿望单']:
        return None
    back = _menu(op, _RUN_MAP_BACK)
    arrow = screen[back.y1:back.y2, back.x1:back.x2]
    # 键鼠两种画幅下红色箭头占约 20% 至 25%。箭头消失或整块变色时等待自动关图。
    red = cv2.inRange(arrow, (90, 0, 0), (255, 75, 75))
    return back.center if .12 <= cv2.countNonZero(red) / red.size <= .32 else None


def field_visible(op, screen):
    # 前台录制按键会让游戏 HUD 从手柄图标切到键盘图标（右下攻击键 Space），
    # 任务仍用后台手柄打开暂停菜单；两套 HUD 都要能识别为局内画面。
    from zzz_od.application.bagel.vision.timer import read_remaining_seconds
    pad_words = {word.upper() for word in _words(op, screen, _HUD_PAD)}
    return (read_remaining_seconds(op.ctx, screen) is not None
            and any(_CAPACITY.fullmatch(word) for word in _words(op, screen, _HUD_HEALTH))
            and bool({'RB', 'SPACE'} & pad_words))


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
    # 风蚀公路结算标题的末字母在窄框里持续误读为 U，扩框重读仍须完整命中 VICTORY。
    if not titles and 'VICTORU' in words:
        wide = _words(op, screen, _RESULT_TITLE_WIDE)
        if any('VICTORY' in word for word in wide) and not any('DEFEAT' in word for word in wide):
            titles = ['VICTORY']
    if len(titles) != 1 or '地图' not in _words(op, screen, _RESULT_MAP):
        return None
    return titles[0]


def result_continue_visible(op, screen):
    return '继续' in _words(op, screen, _RESULT_CONTINUE)


def settlement_notice(op, screen) -> tuple[str, str] | None:
    """只取消破损出售或关闭已到账通知。连续两个通知都用 A，按通知而非按键去重。"""
    title = _words(op, screen, _menu(op, Rect(654, 286, 1256, 364)))
    if len(title) == 1 and title[0].rstrip('？?') == '是否确认出售下列已破损道具':
        buttons = _words(op, screen, _menu(op, Rect(640, 778, 1270, 872)))
        if buttons in (['B', '取消', '确认'], ['B', '取消', 'A', '确认']):
            return '取消破损道具出售', 'b'
        return None
    title = ''.join(_words(op, screen, _menu(op, Rect(770, 402, 1150, 486))))
    if title == '自动转化':
        body = ''.join(_words(op, screen, _menu(op, Rect(520, 479, 1385, 530))))
        if body != '已自动将背包、安全箱、撤离奖励中的齿轮硬币存放至仓储枢纽':
            return None
        buttons = _words(op, screen, _menu(op, Rect(796, 648, 1131, 805)))
        if buttons not in (['确认', 'A', '选择'], ['确认', '选择']):
            return None
        rect = _menu(op, Rect(886, 668, 1044, 711))
        status = '关闭齿轮硬币到账提示'
    elif title == '获得UP代理人奖励':
        if _words(op, screen, _menu(op, Rect(893, 690, 1057, 769))) != ['确认']:
            return None
        footer = _words(op, screen, _menu(op, Rect(840, 783, 1115, 849)))
        if footer not in (['切换选中', 'A', '选择'], ['切换选中', '选择']):
            return None
        rect = _menu(op, Rect(887, 713, 1043, 749))
        status = '关闭UP代理人奖励到账提示'
    else:
        return None
    if focus_mask(screen[rect.y1:rect.y2, rect.x1:rect.x2]).mean() <= .55:
        return None
    return status, 'a'


def warehouse_visible(op, screen):
    return ('长按入库' in _words(op, screen, _WAREHOUSE_DEPOSIT)
            and '返回研究站' in _words(op, screen, _WAREHOUSE_RETURN))


def prepare_warehouse_visible(op, screen):
    """仅接受有长按 A 和普通返回的仓库。结算、筛选或确认页不沿用备战操作。"""
    if (getattr(screen, 'shape', None) != (1080, 1920, 3) or _menu_point(op, 0, 0) != (0, 0)
            or _words(op, screen, _WAREHOUSE_DEPOSIT) not in (['长按入库'], ['A', '长按入库'])):
        return False
    footer = _words(op, screen, Rect(1580, 980, 1915, 1065))
    if footer not in (['返回'], ['B', '返回']) or not warehouse_capacity(op, screen):
        return False
    # 长按入库的 A 和白色长按标记沿用 16:9 结算仓库实帧，备战仓库仍待实测。
    icon = screen[1008:1040, 204:234]
    green = (icon[:, :, 0] < 100) & (icon[:, :, 1] > 135) & (icon[:, :, 2] < 185)
    marker = screen[994:1008, 204:231].min(axis=2) > 205
    return (80 <= green.sum() <= 220 and 30 <= marker.sum() <= 85
            and not unload_dialog_visible(op, screen))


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
    if not _fresh_button_frame(op, '_bagel_result_a_frame'):
        return op.round_wait('等待结算新画面', wait=.6)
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
    op._bagel_result_a_frame = op.last_screenshot_time
    op._bagel_result_a_at = time.monotonic()
    return op.round_wait('等待结算仓库', wait=.6)


def warehouse_capacity(op, screen):
    words = _words(op, screen, _WAREHOUSE_CAPACITY)
    pattern = r'全部[（(]([0-9]+/[1-9][0-9]*)[）)]'
    if len(words) == 2 and words[0] == '全部':
        # 入仓后的 34/70 实帧把标题和括号拆成两行，换框复核完整标题。
        split = re.fullmatch(pattern, ''.join(words))
        if not split:
            return ''
        words = _words(op, screen, Rect(1035, 195, 1325, 272))
        if len(words) != 1 or not (check := re.fullmatch(pattern, words[0])) or check[1] != split[1]:
            return ''
    if len(words) != 1 or not (match := re.fullmatch(pattern, words[0])):
        return ''
    used, total = map(int, match[1].split('/'))
    return match[1] if used <= total else ''


def return_from_warehouse(op, screen):
    if not warehouse_visible(op, screen):
        return op.round_retry('未核验结算仓库，未操作', wait=.5)
    if not press(op.ctx, 'start'):
        return op.round_retry('手柄输入未送达', wait=.5)
    return op.round_success('已请求返回研究站', wait=1)
