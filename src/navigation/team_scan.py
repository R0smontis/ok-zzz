"""预备编队列表只读扫描。按可见行和滚动条确认 20 个位置，跳过空队。"""

import re

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press
from src.navigation.common import focus_mask, norm_text, ocr_rows
from zzz_od.operation.agent_template_matcher import match_team_agent_template

_COLUMNS = (160, 977)
_ROWS = (116, 399, 682)


def _window(screen):
    """返回顶部可见行序号及当前焦点行。暂停在滚屏动画时不接受。"""
    bar = screen[138:943, 1874:1881]
    if bar.shape[:2] != (805, 7):
        return None
    thumb = np.flatnonzero(bar.mean(axis=(1, 2)) > 65)
    if not 233 <= len(thumb) <= 249 or thumb[-1] - thumb[0] > 250:
        return None
    row = (int(thumb[0]) - 7) / 78.5
    if abs(round(row) - row) > .12 or not 0 <= round(row) <= 7:
        return None
    mask = focus_mask(screen[100:974, 115:1800]).astype(np.uint8)
    focused = [int(y) + 100 for x, y, w, h, _ in cv2.connectedComponentsWithStats(mask)[2][1:]
               if 788 <= w <= 830 and 260 <= h <= 294]
    if len(focused) != 1:
        return None
    for i, top in enumerate(_ROWS):
        if abs(focused[0] - top) <= 10:
            return round(row), i
    return None


def _matches_name(text, name):
    value = norm_text(text).rstrip('/／')
    return value == name or re.sub(r'RS$', '', value).rstrip('/／') == name


def _members(op, left, top):
    """三个代理人头像各自匹配，右侧邦布与相邻卡片都排除在外。"""
    screen = op.last_screenshot
    centers = [left + 101 + i * 193 for i in range(3)]
    occupied = []
    for i, x in enumerate(centers):
        avatar = screen[top+108:top+221, x-65:x+65]
        if avatar.mean() < 42 and avatar.std() < 16:
            continue
        occupied.append(i)
    if not occupied:
        return []
    if occupied != list(range(len(occupied))):
        return None
    matches = match_team_agent_template(op.ctx, screen, Rect(left, top+63, left+570, top+264))
    agents = []
    for index in occupied:
        candidates = {hit.data.agent_id: hit.data for hit in matches
                      if abs(hit.center.x - centers[index]) < 58 and abs(hit.center.y - (top + 161)) < 42}
        if len(candidates) != 1:
            return None
        agents.append(next(iter(candidates.values())))
    return agents if len({a.agent_id for a in agents}) == len(agents) else None


class TeamScan:
    def __init__(self):
        self.seen = set()
        self.teams = {}
        self.moves = 0
        self.last_focus = None

    def advance(self, op):
        screen = op.last_screenshot
        window = _window(screen)
        if window is None:
            return op.round_retry('等待预备编队列表', wait=.45)
        first, focus = window
        rows = ocr_rows(op, screen, Rect(108, 105, 1870, 1056))
        footer = {norm_text(row.data) for row in rows if row.center.y > 987}
        if not {'编辑', '选择', '返回'} <= footer:
            return op.round_retry('等待预备编队按钮', wait=.45)
        if self.last_focus == window:
            return op.round_retry('等待编队列表翻页', wait=.45)
        if first and not self.seen:
            return self._move(op, window, 'dpad_up')
        teams = op.ctx.team_config.team_list
        names = [norm_text(team.name) for team in teams]
        for i, y in enumerate(_ROWS):
            for column, x in enumerate(_COLUMNS):
                idx = (first+i)*2 + column
                if idx in self.seen:
                    continue
                agents = _members(op, x, y)
                if agents is None:
                    return op.round_retry(f'等待第 {idx+1} 队角色识别完整', wait=.45)
                if agents:
                    name = names[idx] if idx < len(names) else ''
                    if not name or names.count(name) != 1:
                        return op.round_fail(f'第 {idx+1} 队名称重复或配置缺失')
                    if not any(x <= r.center.x < x+465 and abs(r.center.y - y - 36) <= 24
                               and _matches_name(r.data, name) for r in rows):
                        return op.round_retry(f'第 {idx+1} 队名称与配置不符', wait=.5)
                    self.teams[idx] = agents
                self.seen.add(idx)
        if first < 7:
            return self._move(op, window, 'dpad_down')
        if len(self.seen) != 20:
            return op.round_fail('编队列表存在跳页，保留原配置')
        if not self.teams:
            return op.round_fail('预备编队均为空，保留原配置')
        for idx, agents in self.teams.items():
            op.ctx.team_config.update_team_members(teams[idx].name, agents)
        return op.round_success(f'已检查 20 队，识别 {len(self.teams)} 队共 {sum(map(len, self.teams.values()))} 名角色')

    def _move(self, op, window, button):
        if self.moves >= 22 or not press(op.ctx, button):
            return op.round_fail('预备编队翻页未完成，保留原配置')
        self.moves += 1
        self.last_focus = window
        return op.round_wait(f'已检查 {len(self.seen)}/20 队', wait=.65)
