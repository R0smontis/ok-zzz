"""HDD controller entry and chapter selection, verified on current game frames."""
import re

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import bump, cjk_count, norm_text, ocr_rows, xbox_a_positions
from src.navigation.menus import focus_mask

CHAPTERS = ('序章', '第一章', '第二章', '第二章间章', '第三章', '第四章', '第五章',
            '第一季尾音上', '第一季尾音下')


def _text(value):
    return norm_text(value, 'hdd')


def _chapter(value):
    return re.fullmatch(r'第[一二三四五六七八九十]+章(?:间章)?|第[一二三四五六七八九十]+季.+|序章', value) is not None


def fairy_notice_step(op, screen):
    """在核验 HDD 入口或返回街区时翻过章节页的无选项 Fairy 横幅。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3):
        return None
    # 横框的两条完整灰边和虚化的金色 STORY 标志同时存在。
    for y in (886, 1032):
        if np.count_nonzero(screen[y, 390:1460].min(axis=1) > 95) < 1010:
            return None
    # 第二章间章的剧情委托在左上，第四章在右上。
    story = cv2.inRange(screen[140:470, 230:1580], (30, 19, 0), (99, 87, 15))
    if cv2.countNonZero(story) < 9500:
        return None

    def wait_for_change():
        if bump(op, '_hdd_notice_waits', 4):
            return op.round_fail('HDD 对话未推进，已停止操作')
        return op.round_retry('等待 HDD 对话变化或继续键', wait=.6)

    # 可选择的答复、悬浮确认窗等会在暗背景上增加明亮文字或图标。
    if screen[105:830].max() > 130:
        return wait_for_change()
    buttons = xbox_a_positions(screen, Rect(1520, 910, 1660, 1030), large=True)
    if len(buttons) != 1 or not (1608 <= buttons[0][0] <= 1628 and 985 <= buttons[0][1] <= 1007):
        return wait_for_change()
    rows = [r for r in ocr_rows(op, screen) if cjk_count(r.data)]
    if not rows or any(not (370 < r.center.x < 1550 and 910 < r.center.y < 1010) for r in rows):
        return wait_for_change()
    # 用字形而非 OCR 字符串判重，避免同一画面 OCR 抖动导致再次确认。
    glyphs = screen[910:1008:2, 370:1550:2].min(axis=2) > 175
    previous = getattr(op, '_hdd_notice_glyphs', None)
    if glyphs.sum() < 100 or (previous is not None and np.count_nonzero(glyphs ^ previous) < 100):
        return wait_for_change()
    if getattr(op, '_hdd_notice_count', 0) >= 6:
        return op.round_fail('HDD 对话超过 6 段，已停止操作')
    if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, 'a') is False:
        return op.round_retry('等待手柄恢复，重新核验 HDD 对话', wait=.5)
    op._hdd_notice_glyphs = glyphs
    op._hdd_notice_waits = 0
    op._hdd_notice_count = getattr(op, '_hdd_notice_count', 0) + 1
    return op.round_retry('继续 HDD 无选项对话，等待新画面', wait=1)


def hdd_state(op, screen):
    if not isinstance(screen, np.ndarray) or screen.shape[:2] != (1080, 1920):
        return None
    rows = ocr_rows(op, screen)
    words = {_text(r.data) for r in rows}
    if {'战斗设置', '预备编队', '出战'} <= words:
        return dict(page='deployment', rows=rows)
    footer = {_text(r.data) for r in rows if r.center.y > 980}
    if ('下一步' in footer or {'委托详情', 'Fairy代行模式'} <= footer) and any(
            950 < r.center.x < 1600 and 180 < r.center.y < 900 and '【' in _text(r.data).replace('[', '【')
            for r in rows):
        return dict(page='missions', rows=rows)
    # The controller hub no longer contains the old 「街区」 label.
    header = [r for r in rows if 1490 < r.center.x < 1840 and r.center.y < 85
              and any('一' <= c <= '鿿' for c in _text(r.data))]
    title = ''.join(_text(r.data) for r in sorted(header, key=lambda r: r.center.x))
    if not header or not any('委托' in _text(r.data) and 300 < r.center.y < 800 for r in rows):
        return None
    choices = [r for r in rows if 1490 < r.center.x < 1840 and 100 < r.center.y < 500 and _chapter(_text(r.data))]
    return dict(page='chapters' if len(choices) >= 2 else 'hub', rows=rows, title=title, choices=choices)


def enter_hdd(op, screen):
    """SUCCESS on a verified HDD page, else None so world interaction can be checked."""
    state = hdd_state(op, screen)
    return op.round_success('已核验HDD界面') if state is not None else None


def _send(op, key, *, counter, limit, failed, status, wait, chapter=False):
    count = getattr(op, counter, 0)
    if count >= limit:
        return op.round_fail(failed)
    if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, key) is False:
        return op.round_retry('HDD按键受阻，重新核验当前页和焦点', wait=.25)
    setattr(op, counter, count + 1)
    if chapter:
        op._hdd_chapter_rounds = getattr(op, '_hdd_chapter_rounds', 0) + 1
    return op.round_wait(status, wait=wait)


def choose_chapter(op, screen):
    count = getattr(op, '_hdd_chapter_rounds', 0)
    if count >= 24:
        return op.round_fail(f'手柄选择HDD章节未生效：{op.chapter}')
    state = hdd_state(op, screen)
    if state is None:
        return op.round_retry('未核验HDD章节页面，未操作', wait=.8)
    if state['page'] in ('missions', 'deployment'):
        return _send(op, 'b', counter='_hdd_backs', limit=3, failed='手柄返回HDD章节页面未生效',
                     status='从原委托页面返回章节选择，未出战', wait=1.2, chapter=True)
    target = _text(op.chapter)
    if state['page'] == 'hub':
        if state['title'] == target:
            return op.round_success(f'已核验HDD章节：{op.chapter}')
        return _send(op, 'l_thumb', counter='_hdd_chapter_opens', limit=3, failed='手柄打开HDD章节列表未生效',
                     status='手柄打开HDD章节列表', wait=1, chapter=True)
    mask = focus_mask(screen)
    focused = [r for r in state['choices'] if np.mean(mask[r.center.y-14:r.center.y+14, 1500:1830]) > .45]
    if len(focused) != 1:
        return op.round_retry('HDD章节焦点未唯一核验，未操作', wait=.6)
    here = focused[0]
    wanted = next((r for r in state['choices'] if _text(r.data) == target), None)
    if wanted is here:
        # A chooses only the chapter. A dialog or transition is not success.
        return _send(op, 'a', counter='_hdd_chapter_confirms', limit=3, failed='手柄选择HDD章节未生效',
                     status=f'手柄选择HDD章节 {op.chapter}，等待实际章节画面', wait=2, chapter=True)
    if wanted is not None:
        up = wanted.center.y < here.center.y
    else:
        name = _text(here.data)
        if name not in CHAPTERS or target not in CHAPTERS:
            return op.round_fail(f'未识别HDD章节顺序：{name} → {target}')
        up = CHAPTERS.index(target) < CHAPTERS.index(name)
    return _send(op, 'dpad_up' if up else 'dpad_down', counter='_hdd_chapter_moves', limit=24,
                 failed='手柄查找HDD章节未生效', status=f'手柄查找HDD章节：{here.data} → {op.chapter}',
                 wait=.6, chapter=True)


COMMISSIONS = ('剧情委托', '探索委托', '战斗委托')


def _card_focused(screen, label):
    """The hub marks the focused commission with a pulsing chevron ~130 px above its label."""
    # The window stops above the STORY logo, whose yellow would otherwise read as focus.
    part = screen[max(0, label.center.y - 165):label.center.y - 120, max(0, label.center.x - 30):label.center.x + 30]
    return bool(part.size) and int(focus_mask(part).sum()) > 150


def choose_mission_type(op, screen):
    """Hub → the commission card named op.mission_type (LB/RB would change the chapter)."""
    state = hdd_state(op, screen)
    if state is None:
        if bump(op,'_hdd_type_waits', 6):
            return op.round_fail('未核验HDD委托画面')
        return op.round_wait('等待HDD委托画面', wait=.8)
    if state['page'] == 'missions':
        return op.round_success('下一步')
    if state['page'] != 'hub':
        return op.round_retry('未核验HDD章节画面，未操作', wait=.8)
    cards = [r for r in state['rows'] if _text(r.data) in COMMISSIONS and 150 < r.center.y < 900]
    target = next((r for r in cards if _text(r.data) == op.mission_type), None)
    if target is None:
        if any('未解锁' in _text(r.data) for r in state['rows']):
            # Live 2026-10-13: 第二章间章 shows only 剧情/探索 and a LOCKED card on this account.
            return op.round_fail(f'{op.chapter} 的 {op.mission_type} 未解锁')
        return op.round_retry(f'未找到委托 {op.mission_type}，未操作', wait=.8)
    focused = [r for r in cards if _card_focused(screen, r)]
    if len(focused) != 1:
        return op.round_retry('委托焦点未唯一核验，未操作', wait=.6)
    if focused[0] is target:
        return _send(op, 'a', counter='_hdd_type_opens', limit=3, failed=f'手柄打开{op.mission_type}未生效',
                     status=f'手柄打开{op.mission_type}', wait=1.5)
    key = 'dpad_left' if target.center.x < focused[0].center.x else 'dpad_right'
    return _send(op, key, counter='_hdd_type_moves', limit=8, failed=f'手柄选择{op.mission_type}未生效',
                 status=f'手柄选择委托：{_text(focused[0].data)} → {op.mission_type}', wait=.6)


def _mission_key(value):
    name = re.sub(r'[\[\]【】\s·・:：]', '', value)
    return re.sub(r'(?:全搜集|已完成|完成)$', '', name)


def mission_rows(screen, rows):
    """The selected commission has a red (恶战) or cyan (作战) background."""
    lines = []
    for r in sorted((r for r in rows if 950 < r.center.x < 1600 and 180 < r.center.y < 880), key=lambda r: r.center.y):
        if lines and abs(lines[-1][1] - r.center.y) < 30:
            lines[-1][0].append(r)
        else:
            lines.append(([r], r.center.y))
    result = []
    for parts, y in lines:
        name = _mission_key(''.join(_text(p.data) for p in sorted(parts, key=lambda p: p.center.x)))
        band = screen[max(0, int(y) - 18):int(y) + 18, 1180:1500]
        red = (band[:, :, 0] > 170) & (band[:, :, 1] < 120) & (band[:, :, 2] < 100)
        cyan = (band[:, :, 0] < 100) & (band[:, :, 1] > 120) & (band[:, :, 2] > 160)
        if any('一' <= c <= '鿿' for c in name):
            result.append((name, parts[0].center, max(np.mean(red), np.mean(cyan)) > .3))
    return result


def choose_mission(op, screen):
    """Move the selection to op.mission_name. The list scrolls with the focus."""
    state = hdd_state(op, screen)
    if state is None or state['page'] != 'missions':
        if bump(op,'_hdd_list_waits', 6):
            return op.round_fail('未核验HDD副本列表')
        return op.round_wait('等待HDD副本列表', wait=.8)
    lines = mission_rows(screen, state['rows'])
    selected = [line for line in lines if line[2]]
    wanted = _mission_key(op.mission_name)
    targets = [line for line in lines if line[0] == wanted]
    if not wanted or len(selected) != 1 or len(targets) > 1:
        return op.round_retry('副本选择未唯一核验，未操作', wait=.6)
    target = targets[0] if targets else None
    if target is not None and target is selected[0]:
        return op.round_success(f'已选中副本 {op.mission_name}')
    down = target is None or target[1].y > selected[0][1].y
    return _send(op, 'dpad_down' if down else 'dpad_up', counter='_hdd_list_moves', limit=16,
                 failed=f'HDD副本列表中未找到 {op.mission_name}',
                 status=f'手柄选择副本：{selected[0][0]} → {wanted}', wait=.6)


def press_next(op, screen):
    """下一步 sits on the menu button (≡); success once the deployment page shows."""
    state = hdd_state(op, screen)
    if state is not None and state['page'] == 'deployment':
        return op.round_success('出战画面')
    if state is None or state['page'] != 'missions':
        if bump(op,'_hdd_next_waits', 6):
            return op.round_fail('下一步后未出现出战画面')
        return op.round_wait('等待出战画面', wait=.8)
    # 上一轮选中后仍可能滚动或切换焦点，下一步必须再核对当前帧。
    lines = mission_rows(screen, state['rows'])
    wanted = _mission_key(getattr(op, 'mission_name', ''))
    if (not wanted or [name for name, _, active in lines if active] != [wanted]
            or sum(name == wanted for name, _, _ in lines) != 1):
        return op.round_retry('下一步前未核验目标副本，未操作', wait=.5)
    return _send(op, 'start', counter='_hdd_next_presses', limit=3, failed='手柄下一步未生效',
                 status='手柄下一步，等待出战画面', wait=1.5)
