"""真·拿命验收手柄流程。清理计数达标后才会出现高坂的复命路标。"""
import re

import cv2
import numpy as np

from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import norm_text, ocr_rows


def cleared_count(op, screen):
    rows = ocr_rows(op, screen, Rect(1410, 112, 1820, 208))
    text = ''.join(norm_text(r.data) for r in rows)
    match = re.search(r'清理(\d{1,2})/80个侵蚀物资', text)
    if match and int(match[1]) <= 80:
        return int(match[1])
    return None


def objective(rows):
    """距离在画面边缘时位于路标内侧，转到正面后位于路标正下方。"""
    markers = []
    for r in rows:
        match = re.fullmatch(r'(\d{1,2}\.\d)m', norm_text(r.data))
        if match and 0 < float(match[1]) <= 60:
            markers.append((r.center.x, float(match[1])))
    return markers[0] if len(markers) == 1 else None


def near_npc(rows):
    return any(re.search('高[坂饭]', norm_text(r.data)) for r in rows)


def locate_npc(op, screen):
    # 远处的距离文字很小，OCR 在不同裁剪尺度下会漏读。
    for rect in (Rect(100, 300, 1820, 760), Rect(320, 260, 1600, 810)):
        rows = ocr_rows(op, screen, rect)
        if near_npc(rows):
            return True, None
        target = objective(rows)
        if target is not None:
            return False, target
    # 视野外的白圈固定在两侧。合并后判断唯一性，不能只看先读到的一侧。
    left = ocr_rows(op, screen, Rect(385, 420, 660, 600))
    right = ocr_rows(op, screen, Rect(1260, 420, 1535, 600))
    return False, objective([*left, *right])


def barrel_x(screen):
    """场内成组的蓝桶。只在任务进度已核验且停止增长时用作移动方向。"""
    if not isinstance(screen, np.ndarray) or screen.shape[:2] != (1080, 1920):
        return None
    roi = screen[432:808:2, 60:1860:2]
    # 塔架下的蓝色地面阴影与桶同色相，但亮度低于远处的桶。
    mask = cv2.inRange(cv2.cvtColor(roi, cv2.COLOR_RGB2HSV), (103, 98, 148), (110, 220, 245))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        # 排除上方建筑、碎片和贴近角色的特效，优先近处的大桶。
        if y == 0 or h < 14 or not .38 * h <= w <= 3 * h:
            continue
        if cv2.countNonZero(mask[y:y + h, x:x + w]) < w * h * .4:
            continue
        center = 60 + 2 * x + w
        candidates.append((h, -abs(center - 960), center))
    return max(candidates)[2] if candidates else None


class Cleanup:
    # 从起点进入箱堆，往返横穿场地。每段前重新核对任务，场内受击也会改变朝向。
    directions = 'wwddwaaasssdddwww'
    escape = 'aaassswwwdddwww'

    def __init__(self):
        self.steps = 0
        self.best = -1
        self.stalled = 0
        self.scans = 0
        self.last_distance = None
        self.interrupted_distance = None
        self.blocked = 0
        self.turns = 0

    def step(self, op, screen):
        count = cleared_count(op, screen)
        op._debug_counter = ('物资', count, 80) if count is not None else None
        if count is None:
            return op.round_retry('等待侵蚀物资清理进度', wait=.4)
        if count == 80:
            return self.approach(op, screen)
        if op.gamepad_interrupted:
            return op.round_retry('清理操作受阻，重新核验进度', wait=.25)
        if count > self.best:
            self.stalled = self.scans = 0
        stalled = self.stalled + int(count <= self.best and not self.scans)
        self.best = max(count, self.best)
        if self.steps >= 80 or stalled >= 3 + len(self.escape):
            # 此时刚核实仍在战场，停下后角色也会持续受击。
            if pad(op.ctx, 'start') is False:
                return op.round_retry(f'暂停按键受阻，重新核验清理进度 {count}/80', wait=.25)
            return op.round_fail(f'清理进度停在 {count}/80，已请求暂停，请接管')
        controller = op.ctx.controller
        direction = self.directions[self.steps % len(self.directions)]
        if stalled >= 3:
            direction = self.escape[stalled - 3]
            target = barrel_x(screen)
            if stalled in (6, 12):
                # 视野里的桶可能在塔架另一侧。先只移动，不用攻击打断绕行。
                sidestep = controller.move_s if stalled == 6 else controller.move_d
                if sidestep(press=True, press_time=1.2) is False:
                    return op.round_retry('绕行受阻，重新定位清理目标', wait=.25)
                self.stalled = stalled
                self.steps += 1
                return op.round_wait('绕开清理路线障碍', wait=.2)
            if target is not None:
                if abs(target - 960) > 170:
                    if pad(op.ctx, 'rs_right' if target > 960 else 'rs_left',
                           min(.3, abs(target - 960) / 3100)) is False:
                        return op.round_retry('转向受阻，重新定位清理目标', wait=.25)
                # 受击会改变镜头，对准后直接冲向桶堆。
                direction = 'w'
            elif stalled >= 4 and self.scans < 4:
                # 贴墙时前冲会一直打空。分段转动镜头，每次看清前方后再移动。
                if pad(op.ctx, 'rs_right', .48) is False:
                    return op.round_retry('寻找物资受阻，重新核验画面', wait=.25)
                self.stalled = stalled
                self.scans += 1
                return op.round_wait('寻找侵蚀物资', wait=.25)
        move = getattr(controller, 'move_' + direction)
        if op.gamepad_interrupted or move(press=True) is False:
            return op.round_retry('清理移动受阻，重新核验进度', wait=.25)
        try:
            if op.gamepad_interrupted or controller.dodge(
                    press=True, press_time=.65 if stalled >= 3 else .2) is False:
                return op.round_retry('闪避受阻，重新核验清理位置', wait=.25)
            self.stalled, self.scans = stalled, 0
            self.steps += 1
            for _ in range(4):
                if op.gamepad_interrupted or controller.normal_attack(press=True, press_time=.24) is False:
                    return op.round_wait('攻击中断，重新核验清理进度', wait=.25)
        finally:
            move(release=True)
        return op.round_wait(f'清理侵蚀物资 {count}/80', wait=.2)

    def approach(self, op, screen):
        arrived, target = locate_npc(op, screen)
        if arrived:
            return op.round_success('已到达高坂')
        if target is None:
            return op.round_retry('等待复命路标', wait=.4)
        if op.gamepad_interrupted:
            return op.round_retry('复命操作受阻，重新核验路标', wait=.25)
        x, distance = target
        if abs(x - 960) > 95:
            if self.turns >= 22:
                return op.round_fail('无法对准复命路标，请接管')
            if pad(op.ctx, 'rs_right' if x > 960 else 'rs_left', min(.32, abs(x - 960) / 2500)) is False:
                return op.round_retry('复命转向受阻，重新核验路标', wait=.25)
            self.turns += 1
            return op.round_wait(f'对准复命路标 {distance}m', wait=.35)
        if self.last_distance is not None and distance >= self.last_distance - .3:
            if self.blocked >= 5:
                return op.round_fail('复命路线受阻，请接管')
            if op.ctx.controller.normal_attack(press=True, press_time=.35) is False:
                return op.round_retry('复命攻击受阻，重新核验路标', wait=.25)
            # 高坂前方有塔架。横移后距离可能增大，重新对准并前进后再判断受阻。
            sidestep = op.ctx.controller.move_a if x < 960 else op.ctx.controller.move_d
            if op.gamepad_interrupted or sidestep(press=True, press_time=.85) is False:
                return op.round_retry('复命绕行受阻，重新核验路标', wait=.25)
            self.blocked += 1
            self.last_distance = None
            return op.round_wait('绕开复命路线障碍', wait=.3)
        if op.ctx.controller.move_w(press=True, press_time=min(1.8, max(.2, (distance - 1) / 6))) is False:
            # 长按中途被系统打断仍可能已走出几米。只有下一帧确认更近才清除重试，
            # 相同或来回抖动的读数继续受节点重试上限约束。
            if self.interrupted_distance is None:
                self.interrupted_distance = distance
            elif distance < self.interrupted_distance - .3:
                self.interrupted_distance = distance
                return op.round_wait(f'已接近高坂 {distance}m，重新核验路标', wait=.25)
            return op.round_retry(f'前进受阻，重新核验复命距离 {distance}m', wait=.25)
        self.interrupted_distance = None
        self.last_distance = distance
        return op.round_wait(f'前往高坂 {distance}m', wait=.3)
