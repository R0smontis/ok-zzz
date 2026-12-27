"""式舆防卫战的剧变节点、出战编队和奖励手柄操作。"""
import re
import time
from dataclasses import dataclass, field
from typing import NamedTuple

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import bump, focus_mask, norm_text, ocr_rows
from src.navigation.menus import compendium_card, go_focused, panel_button_focused


def critical_card(op, screen):
    rows = ocr_rows(op, screen, Rect(180, 295, 1650, 950))
    previous_end = op.__dict__.pop('_critical_at_end', False)
    category = next((r for r in rows if r.center.x < 430
                     and norm_text(r.data) in ('式舆防卫战', '式輿防卫战', '式奥防卫战')), None)
    if category is None:
        return op.round_retry('等待式舆防卫战分类', wait=.6)
    y = category.center.y
    band = screen[y-22:y+22, 195:415].astype(np.int16)
    blue = (band[:, :, 2] > 120) & (band[:, :, 0] < 140) & (band[:, :, 2] - band[:, :, 0] > 40)
    titles = {norm_text(r.data) for r in rows if 490 < r.center.x < 1200}
    if not band.size or blue.mean() <= .35 or not titles.intersection(('稳定节点', '纷争节点', '剧变节点')):
        return op.round_retry('等待式舆防卫战列表稳定', wait=.6)

    # 列表底部的 EMPTY 后面没有卡片。先核对过列表顶部，再连续两帧确认末尾。
    if '稳定节点' in titles:
        op._critical_from_top = True
    if '剧变节点' not in titles and any(t.strip('-').upper() == 'EMPTY' for t in titles):
        if getattr(op, '_critical_from_top', False):
            if previous_end:
                return op.round_fail('式舆防卫战列表中未找到剧变节点')
            op._critical_at_end = True
            return op.round_wait('核对式舆防卫战列表末尾', wait=.6)
        op._pad_card_direction = 'dpad_up'
    if not any(norm_text(r.data) == '前往' and go_focused(screen, r.center.y) for r in rows):
        if getattr(op, '_critical_opening', False):
            return op.round_retry('等待前往按钮取得焦点', wait=.6)
        if not panel_button_focused(screen):
            op._critical_opening = True
    return compendium_card(op, screen, lambda title: title == '剧变节点', '剧变节点')


def _labels(rows, x1, y1, x2, y2):
    return {norm_text(r.data) for r in rows if x1 <= r.center.x < x2 and y1 <= r.center.y < y2}


def _press(op, button, status):
    if not pad(op.ctx, button):
        return op.round_fail('手柄输入失败，' + status)
    return op.round_wait(status, wait=.7)


def _outline(part):
    # 脉动的细描边会降到 RGB (133, 145, 10)，低于通用按钮填充的阈值。
    return cv2.inRange(part, (92, 105, 0), (255, 255, 75)) != 0


def at_nodes(screen, rows):
    return ('战报' in _labels(rows, 1490, 20, 1740, 90)
            and '剧变节点' in _labels(rows, 500, 835, 650, 895)
            and _outline(screen[808:826, 375:635]).mean() > .04)


def wait_nodes(op, screen):
    rows = ocr_rows(op, screen)
    if at_nodes(screen, rows):
        return op.round_success('剧变节点')
    if ('是否立即传送' in ''.join(_labels(rows, 730, 475, 1190, 565))
            and '确认' in _labels(rows, 980, 590, 1260, 670)
            and '取消' in _labels(rows, 650, 590, 950, 670)
            and focus_mask(screen[600:653, 989:1220]).mean() > .35
            and getattr(op, '_pad_go_sent', False)
            and not getattr(op, '_transport_sent', False)):
        op._transport_sent = True
        return _press(op, 'a', '确认传送至剧变节点')
    return op.round_retry('等待剧变节点画面', wait=1)


def parse_progress(texts):
    readings = set()
    for text in texts:
        label = norm_text(text).replace('／', '/')
        if not re.search('[0-9]', label):
            continue
        match = re.fullmatch(r'(?:剧变节点)?([0-9]{1,2})/([0-9]{1,2})', label)
        if match is None:
            return None
        current, total = map(int, match.groups())
        if not 0 <= current <= total or total < 1:
            return None
        readings.add((current, total))
    return readings.pop() if len(readings) == 1 else None


_NODE_CENTERS = ((517, 569), (737, 320), (959, 569), (1180, 320), (1400, 569))


def _five_node_fraction(screen):
    """只有五个节点的金属外圈与进度栏的白斜杠同时出现，才允许将中间的 1 读回斜杠。"""
    stroke = cv2.inRange(screen[891:929, 586:603], (180, 165, 165), (255, 255, 255))
    ys, xs = np.nonzero(stroke)
    if (not 85 <= len(xs) <= 175 or not 7 <= np.ptp(xs) <= 14
            or not 22 <= np.ptp(ys) <= 31 or np.corrcoef(xs, ys)[0, 1] > -.70):
        return False
    yy, xx = np.ogrid[-80:81, -80:81]
    ring = (xx*xx + yy*yy > 68**2) & (xx*xx + yy*yy < 77**2)
    for x, y in _NODE_CENTERS:
        pixels = screen[y-80:y+81, x-80:x+81][ring]
        if ((np.ptp(pixels, axis=1) < 34) & (pixels.mean(axis=1) > 48)).mean() < .41:
            return False
    return True


def node_progress(op, screen):
    return _verified_progress(screen, ocr_rows(op, screen))


def _verified_progress(screen, rows):
    if not at_nodes(screen, rows):
        return None
    labels = _labels(rows, 515, 843, 650, 945)
    progress = parse_progress(labels)
    if progress is not None:
        return progress
    numbers = [label for label in labels if re.search('[0-9]', label)]
    if len(numbers) == 1 and re.fullmatch('[0-5]15', numbers[0]) and _five_node_fraction(screen):
        return int(numbers[0][0]), 5
    return None


def select_node(op, screen, index, total):
    if total != len(_NODE_CENTERS) or not 1 <= index <= total:
        return op.round_fail('剧变节点布局与已核验的五节点不符')
    focused = []
    for i, (x, y) in enumerate(_NODE_CENTERS, start=1):
        # 验证整圈焦点，排除徽章内评级和序号上的亮色。
        ring = _outline(screen[y-91:y+92, x-91:x+92])
        if all(band.sum() > 25 for band in (ring[:12], ring[-12:], ring[:, :12], ring[:, -12:])):
            focused.append(i)
    if not focused and not getattr(op, '_node_moves', 0):
        op._node_moves = 1
        return _press(op, 'dpad_right', '唤起剧变节点焦点')
    if len(focused) != 1:
        return op.round_retry('等待唯一节点焦点', wait=.5)
    if focused[0] != index:
        if bump(op, '_node_moves', 8):
            return op.round_fail('剧变节点焦点未到达目标')
        button = 'dpad_right' if index > focused[0] else 'dpad_left'
        return _press(op, button, f'选择剧变节点 {index:02d}')
    if not pad(op.ctx, 'a'):
        return op.round_fail('打开剧变节点失败')
    return op.round_success(f'已选择剧变节点 {index:02d}', wait=1)


def enter_preparation(op, screen, index):
    rows = ocr_rows(op, screen)
    expected = f'剧变节点第{"一二三四五"[index - 1]}防线'
    if (expected not in _labels(rows, 85, 195, 610, 285)
            or '下一步' not in _labels(rows, 1570, 980, 1850, 1065)
            or '交换配队' not in _labels(rows, 1250, 980, 1550, 1065)):
        return op.round_retry(f'等待{expected}双队界面', wait=.6)
    focused = [i for i, x in enumerate((760, 1300))
               if _outline(screen[194:217, x:x+470]).mean() > .09]
    if len(focused) != 1:
        return op.round_retry('等待唯一配队焦点', wait=.5)
    if focused[0] == 1:
        if bump(op, '_team_moves', 3):
            return op.round_fail('第一队焦点未生效')
        return _press(op, 'dpad_left', '选中第一队')
    if not pad(op.ctx, 'a'):
        return op.round_fail('进入编队界面失败')
    return op.round_success('角色头像', wait=1)


def _team_screen(rows):
    return ('预备编队' in _labels(rows, 350, 975, 620, 1065)
            and '出战' in _labels(rows, 1610, 975, 1850, 1065)
            and {'01', 'TEAM'} <= _labels(rows, 200, 100, 425, 225)
            and {'02', 'TEAM'} <= _labels(rows, 90, 545, 330, 690))


def _full_roster(rows):
    if '6/6' not in _labels(rows, 1650, 10, 1790, 95):
        return False
    for x, y in ((410, 500), (885, 500), (1355, 500), (280, 946), (755, 946), (1220, 946)):
        if not any(re.fullmatch(r'等级[0-9]{1,2}', t)
                   for t in _labels(rows, x-120, y-28, x+120, y+28)):
            return False
    return True


class _Card(NamedTuple):
    focused: bool
    order: int | None
    full: bool
    empty: bool
    selected: bool


def _preset_cards(rows, screen, names):
    """标题用于识别队号，黄框确定焦点，选择栏内 TEAM 01/02 确定选择顺序。"""
    cards = {}
    for row in rows:
        x, y = row.center.x, row.center.y
        if not 90 < y < 965 or not (145 <= x < 580 or 960 <= x < 1400):
            continue
        title = re.sub(r'(?:RS|/)+$', '', norm_text(row.data))
        if title not in names:
            continue
        index = names[title]
        if index in cards:
            return {}
        left = 147 if x < 580 else 963
        # 已勾选的卡片保留暗黄边 (165, 145, 0)，此处只认高亮焦点。
        focused = focus_mask(screen[y-40:y-26, left+55:left+710]).mean() > .1
        tag_x = left + 713
        labels = _labels(rows, tag_x-65, y+65, tag_x+65, y+185)
        labels_on = _outline(screen[y+90:y+175, tag_x-40:tag_x+40]).sum() > 500
        order = None
        if labels_on and 'TEAM' in labels and len(labels & {'01', '02'}) == 1:
            order = int(next(iter(labels & {'01', '02'})))
        elif not labels_on and any('SELECT' in text for text in labels):
            order = 0
        # 3/3 文字经常被读成 313，逐个识别三张代理人卡左下角的等级。
        full = all(any(re.fullmatch(r'[0-9]{1,2}', t)
                       for t in _labels(rows, xp-35, y+175, xp+35, y+220))
                   for xp in (left+47, left+201, left+355))
        size = _labels(rows, left+578, y-23, left+721, y+23)
        empty = not full and bool(size & {'0/0', '010'})
        cards[index] = _Card(focused, order, full, empty, 'SELECTED' in labels)
    return cards


def _move_to_preset(op, selector, current, target):
    if bump(selector, 'moves', 25):
        return op.round_fail('预备编队焦点未到达目标')
    if current // 2 != target // 2:
        key = 'dpad_down' if current < target else 'dpad_up'
    else:
        key = 'dpad_right' if current < target else 'dpad_left'
    return _press(op, key, f'定位预备编队 {target+1}')


class DoublePresetSelector:
    """A 只在空白选择格按一次，等待对应队标出现后再操作下一个编队。"""

    def __init__(self, teams, targets):
        self.targets = tuple(targets)
        self.names = {norm_text(team.name): team.idx for team in teams}
        self.opened = False
        self.submitted = False
        self.chosen = 0
        self.pending = False
        self.moves = 0
        self.empty_presets = set()

    def advance(self, op, screen):
        rows = ocr_rows(op, screen)
        if self.submitted:
            if _team_screen(rows) and _full_roster(rows):
                return op.round_success('已核验两队共六人')
            return op.round_retry('等待出战页两队共六人', wait=.6)
        if not self.opened and _team_screen(rows):
            self.opened = True
            return _press(op, 'x', '打开预备编队')
        if not self.opened or '预备出战' not in _labels(rows, 1620, 980, 1865, 1060):
            return op.round_retry('等待式舆预备出战界面', wait=.6)
        cards = _preset_cards(rows, screen, self.names)
        focus = [idx for idx, card in cards.items() if card.focused]
        if len(focus) != 1:
            return op.round_retry('等待唯一预备编队焦点', wait=.6)
        for idx, card in cards.items():
            if card.empty:
                self.empty_presets.add(idx)
            if card.full:
                self.empty_presets.discard(idx)
            if card.order and self.targets[card.order-1] != idx:
                return op.round_fail('预备编队顺序与配置不符')
        for number, idx in enumerate(self.targets[:self.chosen], start=1):
            if idx in cards and cards[idx].order != number:
                return op.round_retry(f'等待第 {number} 队标签', wait=.5)
        target = self.targets[self.chosen]
        if self.pending:
            if target not in cards or cards[target].order != self.chosen + 1:
                return op.round_retry(f'等待预备编队 {target+1} 的选择结果', wait=.6)
            self.pending = False
            self.chosen += 1
            if self.chosen == 2:
                self.submitted = True
                return _press(op, 'start', '应用已核验的两队编队')
            target = self.targets[self.chosen]
        current = focus[0]
        if current != target:
            return _move_to_preset(op, self, current, target)
        if cards[target].empty:
            return op.round_fail(f'预备编队 {target+1} 为空，请先配置三名代理人')
        if cards[target].order != 0 or not cards[target].full:
            return op.round_retry(f'等待预备编队 {target+1} 的三名代理人与选择按钮', wait=.6)
        self.pending = True
        return _press(op, 'a', f'选择预备编队 {target+1} 为第 {self.chosen+1} 队')


@dataclass(frozen=True)
class DefenseSquad:
    instance: int
    node: int
    presets: tuple[int, int]
    leaders: tuple[str, str]
    created: float = field(default_factory=time.monotonic)

    @property
    def expired(self):
        return time.monotonic() - self.created > 600


def _leaders(rows):
    if not (_team_screen(rows) and _full_roster(rows)):
        return None
    leaders = []
    for x, y in ((410, 466), (300, 910)):
        names = _labels(rows, x-115, y-21, x+115, y+21)
        if len(names) != 1 or not re.fullmatch(r'[\u4e00-\u9fff·]{1,12}', next(iter(names))):
            return None
        leaders.append(names.pop())
    return tuple(leaders) if leaders[0] != leaders[1] else None


def capture_squad(op, screen):
    leaders = _leaders(ocr_rows(op, screen))
    if leaders and len(op.phase_team_list) == 2:
        return DefenseSquad(op.ctx.current_instance_idx, op.current_node_idx,
                            tuple(t.team_idx + 1 for t in op.phase_team_list), leaders)
    return None


def resume_squad(op, screen, squad):
    """临时调整队员后，通过关卡详情复核防线，防止在别的编队页出战。"""
    rows = ocr_rows(op, screen)
    if op._resume_check == '详情':
        if ('关卡详情' not in _labels(rows, 380, 185, 620, 270)
                or '返回' not in _labels(rows, 900, 910, 1090, 1000)):
            return op.round_retry('等待关卡详情', wait=.5)
        expected = f'剧变节点第{"一二三四五"[squad.node - 1]}防线'
        if expected not in _labels(rows, 400, 280, 765, 360):
            return op.round_fail('当前防线与出战断点不符')
        op._resume_check = '返回'
        return _press(op, 'b', f'已核验{expected}')
    if _leaders(rows) != squad.leaders:
        return op.round_retry('等待原两位队长及六人满编', wait=.5)
    if op._resume_check == '返回':
        return op.round_success('已复核防线和两队队长')
    if '关卡详情' not in _labels(rows, 1380, 980, 1580, 1060):
        return op.round_retry('等待关卡详情入口', wait=.5)
    op._resume_check = '详情'
    return _press(op, 'y', '核对当前防线')


def ready_for_deploy(op, screen, squad=None):
    rows = ocr_rows(op, screen)
    if squad is not None:
        return not squad.expired and _leaders(rows) == squad.leaders
    return _team_screen(rows) and _full_roster(rows)


def leave_preparation(op, screen):
    """选队失败时沿已核验的页面退出，阵容保存弹窗只选择左侧的退出。"""
    rows = ocr_rows(op, screen)
    if at_nodes(screen, rows):
        return op.round_success('已回到剧变节点')
    if ('是否保存当前出战角色阵容' in ''.join(_labels(rows, 650, 475, 1290, 567))
            and '退出' in _labels(rows, 680, 586, 930, 675)
            and '保存并退出' in _labels(rows, 990, 586, 1270, 675)):
        discard = focus_mask(screen[599:659, 681:927]).mean() > .45
        save = focus_mask(screen[599:659, 993:1226]).mean() > .45
        if discard != save:
            if discard and not getattr(op, '_discard_sent', False):
                op._discard_sent = True
                return _press(op, 'a', '退出临时阵容')
            if save and not getattr(op, '_discard_focused', False):
                op._discard_focused = True
                return _press(op, 'dpad_left', '选择退出临时阵容')
        return op.round_retry('等待退出按钮焦点', wait=.6)
    footer = _labels(rows, 300, 971, 1910, 1060)
    if ({'编辑', '预备出战', '返回'} <= footer or {'预备编队', '出战'} <= footer
            or {'交换配队', '下一步'} <= footer or room_layout(rows)):
        if bump(op, '_preparation_backs', 5):
            return op.round_fail('退出编队页面未生效')
        return _press(op, 'b', '退出式舆编队页面')
    return op.round_retry('等待式舆编队页面', wait=.6)


_ROOM_Y = (316, 540, 764)


def room_layout(rows):
    """按三间选择界面的总分标题和三行属性文字核验布局。"""
    if not any('总分' in t for t in _labels(rows, 80, 160, 590, 298)):
        return False
    return all(any('属性' in t or '强敌抗性' in t
                   for t in _labels(rows, 1245, y-105, 1830, y+105)) for y in _ROOM_Y)


def defense_mode(op, screen, index):
    rows = ocr_rows(op, screen)
    if room_layout(rows):
        return '多间模式'
    expected = f'剧变节点第{"一二三四五"[index-1]}防线'
    if expected in _labels(rows, 85, 195, 610, 285) and '交换配队' in _labels(rows, 1250, 980, 1550, 1065):
        return '双队'
    return None


def select_room(op, screen, target):
    rows = ocr_rows(op, screen)
    controls = _labels(rows, 475, 964, 1915, 1060)
    if not room_layout(rows) or not controls.intersection({'选择', '前往', '挑战'}):
        return op.round_retry('等待三间挑战的选择提示', wait=.7)
    # 只识别与某一行对齐的整张卡片，底部的重置按钮不属于房间焦点。
    mask = _outline(screen[165:930, 510:1850]).astype(np.uint8)
    focused = set()
    for _, y, w, h, _ in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if w >= 400 and 125 <= h <= 230:
            focused.update(i for i, center in enumerate(_ROOM_Y) if abs(y+165+h//2-center) <= 50)
    if len(focused) != 1:
        return op.round_retry('等待唯一房间焦点', wait=.6)
    current = focused.pop()
    if current != target:
        if bump(op, '_room_moves', 5):
            return op.round_fail('房间焦点未到达目标')
        return _press(op, 'dpad_down' if current < target else 'dpad_up', f'定位第 {target+1} 间')
    if not pad(op.ctx, 'a'):
        return op.round_fail('选择房间失败')
    return op.round_success('已选择房间', wait=1)


class RoomPresetSelector:
    """三间各自出战。独立核验单队选中标记与三人出战状态。"""

    def __init__(self, teams, target):
        self.target = target
        self.names = {norm_text(team.name): team.idx for team in teams}
        self.opened = self.pending = self.applied = False
        self.moves = 0

    def advance(self, op, screen):
        rows = ocr_rows(op, screen)
        footer = _labels(rows, 100, 976, 1890, 1060)
        if {'预备编队', '出战'} <= footer and not _team_screen(rows):
            if self.pending or self.applied:
                if '3/3' in _labels(rows, 1630, 5, 1810, 100):
                    return op.round_success('预备编队完成')
                return op.round_retry('等待房间出战页三名代理人', wait=.6)
            if not self.opened:
                self.opened = True
                return _press(op, 'x', '打开房间预备编队')
        if not self.opened or '预备出战' not in footer or self.applied:
            return op.round_retry('等待房间预备编队画面', wait=.6)
        cards = _preset_cards(rows, screen, self.names)
        focus = [idx for idx, card in cards.items() if card.focused]
        if len(focus) != 1:
            return op.round_retry('等待房间预备编队焦点', wait=.6)
        if focus[0] != self.target:
            if self.pending:
                return op.round_retry('核验房间编队选中标记', wait=.6)
            return _move_to_preset(op, self, focus[0], self.target)
        card = cards[self.target]
        if card.empty:
            return op.round_fail(f'三间挑战所需的预备编队 {self.target+1} 为空')
        if card.full and card.selected:
            self.applied = True
            return _press(op, 'start', '应用房间预备编队')
        if self.pending or not card.full or card.order != 0:
            return op.round_retry('等待房间编队选择结果', wait=.6)
        self.pending = True
        return _press(op, 'a', f'选择房间预备编队 {self.target+1}')


def _countdown_mask(screen):
    """第二波出现首领血条时，六位倒计时在原位置下方 80 像素。"""
    for y in (79, 159):
        timer = screen[y:y+29, 1626:1765]
        if timer.shape != (29, 139, 3):
            continue
        white = cv2.inRange(timer, (168, 168, 168), (255, 255, 255))
        if not .055 < cv2.countNonZero(white) / white.size < .37 or timer.mean() >= 125:
            continue
        # 两处分隔符均应有上下两个点，防止把血条或战斗特效当成时间。
        if any(cv2.countNonZero(white[row:row+5, col:col+4]) < 4
               for col in (46, 92) for row in (7, 15)):
            continue
        if sum(cv2.countNonZero(white[14:25, x:x+17]) >= 12 for x in (6, 25, 52, 72, 98, 117)) >= 5:
            return white
    return None


def countdown_visible(screen):
    return _countdown_mask(screen) is not None


def countdown_seconds(screen):
    """读取式舆右上角的 HH:MM:SS。数字缺段时保留上次已验证的进度。"""
    white = _countdown_mask(screen)
    if white is None:
        return None
    digits = []
    for x in (7, 26, 53, 73, 99, 119):
        # 自上而下，水平段和左右竖段分开投票。
        bars = [white[y:y+2, x+4:x+11] for y in (4, 13, 22)]
        bars.extend(white[y:y+4, i:i+4] for y in (7, 16) for i in (x, x+12))
        pattern = sum((cv2.countNonZero(b) >= 4) << i for i, b in enumerate(bars))
        digit = _SEGMENTS.get(pattern)
        if digit is None:
            return None
        digits.append(digit)
    h, m, s = [10*a+b for a, b in zip(digits[::2], digits[1::2])]
    return (h*60+m)*60+s if m < 60 and s < 60 else None

_SEGMENTS = {0b1111101: 0, 0b1010000: 1, 0b0110111: 2, 0b1010111: 3, 0b1011010: 4,
             0b1001111: 5, 0b1101111: 6, 0b1010001: 7, 0b1111111: 8, 0b1011111: 9}


def portal_available(screen):
    # 传送门前，绿色 A 从闪避位置移到原普通攻击位置，原闪避和特殊技变灰。
    first = screen[1020:1048, 1441:1469]
    second = screen[1020:1048, 1549:1577]
    return (cv2.countNonZero(cv2.inRange(first, (0, 107, 22), (92, 255, 190))) > 80
            and cv2.countNonZero(cv2.inRange(second, (0, 107, 22), (92, 255, 190))) < 25
            and cv2.countNonZero(cv2.inRange(first, (0, 0, 0), (50, 50, 50))) > 300
            and cv2.countNonZero(cv2.inRange(second, (0, 0, 0), (50, 50, 50))) > 340)


def marker(op, screen):
    rows = ocr_rows(op, screen, Rect(100, 135, 1820, 850))
    markers = []
    for r in rows:
        text = norm_text(r.data).lower()
        match = re.fullmatch(r'([0-9]{1,2})[.,:：]([0-9])m', text)
        if not match:
            continue
        distance = int(match[1]) + int(match[2]) / 10
        if .1 <= distance <= 60:
            markers.append((r.center.x, distance))
    if len(markers) == 1:
        return markers[0]
    return None


def distant_portal_x(screen):
    """换队阶段的远处紫色传送门。距离文字丢失时仅用于短距离接近。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3) or screen.dtype != np.uint8:
        return None
    region = screen[85:600:2, 70:1850:2]
    purple = cv2.inRange(cv2.cvtColor(region, cv2.COLOR_RGB2HSV), (119, 90, 89), (151, 235, 255))
    solid = cv2.morphologyEx(purple, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    _, _, stats, centers = cv2.connectedComponentsWithStats(solid)
    candidates = []
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if area < 3500 or not 55 <= h <= 210 or not .60 <= w/h <= 1.85:
            continue
        count = cv2.countNonZero(purple[y:y+h, x:x+w])
        if count >= 2500 and .32 <= count / (w*h) <= .88:
            candidates.append(round(70 + centers[i, 0]*2))
    return candidates[0] if len(candidates) == 1 else None


def nearby_portal_x(screen):
    """近距离数字可能被遮挡，用白心、深色内圈和浅色外圈定位传送门。"""
    gray = cv2.cvtColor(screen[180:850, 120:1800], cv2.COLOR_RGB2GRAY)
    contours, _ = cv2.findContours(cv2.inRange(gray, 190, 255), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    for contour in contours:
        if not 100 <= cv2.contourArea(contour) <= 270:
            continue
        (xc, yc), radius = cv2.minEnclosingCircle(contour)
        if not 6.0 < radius < 10.5:
            continue
        x, y = round(xc), round(yc)
        patch = gray[y-21:y+22, x-21:x+22]
        if patch.shape != (43, 43):
            continue
        yy, xx = np.ogrid[-21:22, -21:22]
        rr = xx*xx + yy*yy
        if (patch[rr < 36].mean() > 175 and patch[(rr >= 100) & (rr < 169)].mean() < 100
                and patch[(rr >= 225) & (rr < 289)].mean() > 134):
            candidates.append(x+120)
    return candidates[0] if len(candidates) == 1 else None


def _back_prompt(screen, x, y):
    button = screen[y-16:y+16, x-16:x+16]
    return cv2.countNonZero(cv2.inRange(button, (135, 0, 0), (255, 80, 85))) > 65


def retreat_available(op, screen):
    # 撤退页 A 是重播。文字和按键位置同时匹配才退出，加载期间不重复按 B。
    if not _back_prompt(screen, 495, 880):
        return False
    rows = ocr_rows(op, screen)
    return ('撤退' in _labels(rows, 565, 835, 758, 925)
            and '重播' in _labels(rows, 908, 835, 1095, 925)
            and '分析' in _labels(rows, 1250, 835, 1450, 925))


def nodes_exit_available(op, screen):
    rows = ocr_rows(op, screen)
    return (_verified_progress(screen, rows) is not None
            and '退出' in _labels(rows, 1795, 992, 1905, 1063)
            and _back_prompt(screen, 1787, 1029))


def cleared(op, screen):
    rows = ocr_rows(op, screen)
    return ('挑战结果' in _labels(rows, 680, 130, 1240, 290)
            and '消灭所有敌人' in _labels(rows, 80, 784, 465, 852)
            and '1/1' in _labels(rows, 465, 784, 640, 852)
            and '退出' in _labels(rows, 1540, 980, 1860, 1065))


def room_result(op, screen):
    rows = ocr_rows(op, screen)
    return ('挑战结果' in _labels(rows, 680, 130, 1240, 290)
            and any('得分' in t or '评分' in t for t in _labels(rows, 60, 280, 1810, 960))
            and '退出' in _labels(rows, 1540, 980, 1860, 1065))


def reward_badge(screen):
    return cv2.countNonZero(cv2.inRange(screen[940:978, 139:183], (174, 0, 0), (255, 78, 65))) > 80


def claim_reward(op, screen):
    rows = ocr_rows(op, screen)
    if at_nodes(screen, rows) and not getattr(op, '_reward_opened', False):
        if not reward_badge(screen):
            return op.round_success('剧变节点没有待领取奖励')
        op._reward_opened = True
        return _press(op, 'x', '查看剧变节点奖励')
    if not getattr(op, '_reward_opened', False):
        return op.round_retry('等待剧变节点奖励入口', wait=.5)
    if ('获得' in _labels(rows, 830, 365, 1090, 470)
            and '确认' in _labels(rows, 855, 690, 1080, 766)
            and focus_mask(screen[706:753, 854:1060]).mean() > .45
            and getattr(op, '_reward_claimed', False)
            and not getattr(op, '_reward_acknowledged', False)):
        op._reward_acknowledged = True
        return _press(op, 'a', '确认已获得剧变节点奖励')
    if ('剧变节点奖励领取' not in _labels(rows, 405, 196, 740, 280)
            or '全部领取' not in _labels(rows, 1250, 311, 1456, 393)):
        return op.round_retry('等待剧变节点奖励画面', wait=.6)
    enabled = focus_mask(screen[328:370, 1310:1430]).sum() > 160
    if enabled and not getattr(op, '_reward_claimed', False):
        op._reward_claimed = True
        return _press(op, 'x', '领取剧变节点奖励')
    if not enabled and '已领取' in _labels(rows, 1230, 461, 1490, 890):
        if not pad(op.ctx, 'b'):
            return op.round_fail('关闭奖励页失败')
        return op.round_success('剧变节点奖励已领取', wait=1)
    return op.round_retry('核验剧变节点领取状态', wait=.6)
