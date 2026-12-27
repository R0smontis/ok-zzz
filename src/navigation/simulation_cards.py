"""实战模拟室的手柄卡片编辑。只增减同一种敌人，每个输入都等待画面回执。"""

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from src.controls.gamepad import press
from src.navigation.common import focus_mask, norm_text, ocr_rows
from src.navigation.menus import label_focused, mission_tile_boxes, mission_tile_rows
from zzz_od.operation.compendium.charge_power import read_charge_pair


def _menu_focus(op):
    """弹出菜单默认焦点是开始战斗。只接受三行位置、文字、焦点一致的菜单。"""
    screen = op.last_screenshot
    labels = ('开始战斗', '编辑', '重命名')
    rows = [r for r in ocr_rows(op, screen, Rect(40, 670, 1880, 970)) if norm_text(r.data) in labels]
    rows.sort(key=lambda r: r.center.y)
    if tuple(norm_text(r.data) for r in rows) != labels:
        return None
    edit = rows[1].center
    if any(abs(row.center.x - edit.x) > 20 or abs(row.center.y - edit.y - (i - 1) * 82) > 22
           for i, row in enumerate(rows)):
        return None
    lit = [labels[i] for i, row in enumerate(rows) if label_focused(screen, row.center, 102)]
    return lit[0] if len(lit) == 1 else None


def _outer(op):
    """返回带手柄编辑提示的当前副本及电量。弹出菜单时铅笔旁边的 A 提示消失。"""
    screen, plan = op.last_screenshot, op.plan
    boxes = mission_tile_boxes(screen)
    if len(boxes) != 1:
        return None
    left, right, top, bottom = boxes[0]
    missions = op.ctx.compendium_service.get_mission_list_data(
        plan.tab_name, plan.category_name, plan.mission_type_name)
    row = mission_tile_rows(op, screen, [m.mission_name for m in missions]).get(plan.mission_name)
    if row is None or not (left < row.center.x < right and top < row.center.y < bottom):
        return None
    y = row.center.y
    hint = screen[y - 19:y + 19, right - 113:right - 72]
    pen = screen[y - 19:y + 19, right - 70:right - 23]
    if not (hint.size and pen.size and cv2.countNonZero(cv2.inRange(hint, (0, 75, 0), (80, 255, 180))) > 55
            and cv2.countNonZero(cv2.inRange(pen, (185, 185, 185), (255, 255, 255))) > 55):
        return None
    return read_charge_pair(op, Rect(1460, 985, 1620, 1058))


def _slot_count(screen):
    """已选栏从上往下连续排列。拒绝间断、混合敌人或槽位动画中的帧。"""
    template = screen[140:230, 275:410]
    if template.size == 0 or template.std() < 15:
        return None
    count = 0
    for index in range(5):
        top = 120 + index * 155
        slot = screen[top:top + 128, 260:430]
        if slot.shape[:2] != (128, 170):
            return None
        if slot[14:114, 10:160].std() < 8 and slot.mean() < 45:
            continue
        if count != index or cv2.matchTemplate(slot, template, cv2.TM_CCOEFF_NORMED).max() < .9:
            return None
        count += 1
    return count or None


def _in_editor(op):
    screen = op.last_screenshot
    labels = {norm_text(r.data) for r in ocr_rows(op, screen, Rect(1400, 978, 1900, 1058))}
    if not {'保存方案', '取消选中', '选中'} <= labels:
        return None
    # 唯一高亮的大卡片必须带已选数量徽章，避免把其他敌人加入玩家方案。
    mask = focus_mask(screen[90:960, 490:1910]).astype(np.uint8)
    boxes = [box for box in cv2.connectedComponentsWithStats(mask)[2][1:]
             if 230 <= box[2] <= 275 and 390 <= box[3] <= 435]
    if len(boxes) != 1:
        return None
    x, y, w, _, _ = boxes[0]
    badge = mask[y:y+44, x+w-44:x+w]
    rings = [r for r in cv2.connectedComponentsWithStats(badge)[2][1:]
             if 31 <= r[2] <= 43 and 31 <= r[3] <= 43 and 290 < r[4] < 740]
    count = _slot_count(screen)
    charge = read_charge_pair(op, Rect(1220, 985, 1415, 1058))
    if len(rings) != 1 or count is None or charge is None or charge[1] != 20 * count:
        return None
    return count


class CardEditor:
    def __init__(self, target):
        self.target = int(target)
        self.expected = None
        self.phase = '入口'
        self.last_check = None

    def _stable(self, op, key):
        stamp = op.last_screenshot_time
        previous, self.last_check = self.last_check, (key, stamp)
        return previous is not None and previous[0] == key and stamp > previous[1]

    def _send(self, op, button, phase):
        if not press(op.ctx, button):
            return op.round_fail('手柄未送达，结束卡片编辑')
        self.phase = phase
        self.last_check = None
        return op.round_wait('等待核验' + phase, wait=.55)

    def open(self, op, skip):
        if self.target not in range(1, 6) or op.plan.is_agent_plan or op.plan.mission_type_name == '自定义模板':
            return op.round_fail('当前方案无法核验卡片数量')
        if self.phase == '入口':
            charge = _outer(op)
            if charge is None or charge[1] not in (20, 40, 60, 80, 100):
                self.last_check = None
                return op.round_retry('等待副本焦点和电量', wait=.4)
            if not self._stable(op, charge[1]):
                return op.round_wait('复核副本与电量', wait=.25)
            self.expected = charge[1] // 20
            if self.expected == self.target:
                return op.round_success(skip)
            if dry_run.checkpoint(op, '实战模拟室-编辑方案'):
                return op.round_fail('调试演练停止于：实战模拟室-编辑方案')
            return self._send(op, 'a', '菜单')
        if self.phase == '编辑器':
            return op.round_success('等待卡片编辑器')
        focus = _menu_focus(op)
        if focus == '开始战斗' and self.phase == '菜单':
            return self._send(op, 'dpad_down', '编辑')
        if self.phase != '编辑' or focus != '编辑':
            self.last_check = None
            return op.round_retry('未核验编辑焦点', wait=.4)
        if not self._stable(op, focus):
            return op.round_wait('复核编辑焦点', wait=.25)
        return self._send(op, 'a', '编辑器')

    def adjust(self, op):
        if self.phase == '保存结果':
            charge = _outer(op)
            if charge and charge[1] == self.target * 20:
                return op.round_success(f'已核验保存 {self.target} 张卡片')
            return op.round_retry('等待副本和保存后的耗电量', wait=.5)
        count = _in_editor(op)
        if count is None or count != self.expected:
            self.last_check = None
            return op.round_retry(f'等待核验 {self.expected} 张同类卡片及耗电量', wait=.45)
        if count == self.target:
            if not self._stable(op, count):
                return op.round_wait('复核卡片及耗电量', wait=.25)
            if dry_run.checkpoint(op, '实战模拟室-保存方案'):
                return op.round_fail('调试演练停止于：实战模拟室-保存方案')
            return self._send(op, 'x', '保存结果')
        delta = 1 if count < self.target else -1
        self.expected = count + delta
        return self._send(op, 'a' if delta > 0 else 'y', f'{self.expected} 张卡片')

    def verify_cost(self, op):
        charge = _outer(op)
        return charge is not None and charge[1] == self.target * 20
