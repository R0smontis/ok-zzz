# -*- coding: utf-8 -*-
"""贝果图鉴扫描：只读取已拥有的红色物品，不领取任何图鉴奖励。

入口为贝果主页面（由入场节点在打开选图前调用）。手柄进入图鉴，
按网格蛇形遍历贵重物品、门禁卡和战术道具；只在焦点卡为已拥有的红色（Z）
品质时 OCR 右侧物品名，并与内置资料库匹配。完整扫描并返回主页面后才写盘。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..red_collection import RedCollectionCatalog, RedCollectionTracker, normalize_item_name
from ..vision.pad_transfer import strict_focus_mask
from ..status import publish_status
from .operation import BagelOperation

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

# 1920×1080 图鉴列表实测布局：8 列 × 4 行可见卡片，槽心间距列 153、行 158。
COMPENDIUM_GRID_RECT: Rect = Rect(105, 165, 1380, 835)
GRID_COL_STEP: int = 153
GRID_ROW_STEP: int = 158
GRID_CENTER_X0: int = 200
GRID_CENTER_Y0: int = 264
GRID_COLS: int = 8
GRID_ROWS: int = 4
HUB_COMPENDIUM_CENTER: tuple[int, int] = (1403, 540)
HUB_COMPENDIUM_BOX: tuple[int, int, int, int] = (1309, 448, 176, 176)
TITLE_OCR_RECT: Rect = Rect(1380, 180, 1880, 236)
"""右侧物品标题行；底边截在类型与金币行之前，避免把类型/价格读进名称。"""
# 顶部页签选中态的金色圆形高亮中心：贵重物品、代理人武备、队伍装备、门禁卡、战术道具。
TAB_CENTERS_X: tuple[int, ...] = (1129, 1255, 1375, 1500, 1625)
TAB_HIGHLIGHT_RECT: Rect = Rect(1040, 10, 1700, 100)
TAB_VALUABLE: int = 0
TAB_KEYCARD: int = 3
TAB_TACTICAL: int = 4
LIST_FOOTER_RECT: Rect = Rect(90, 890, 500, 1000)
CATEGORY_OCR_RECT: Rect = Rect(90, 250, 1830, 980)

# 3.4 实机图鉴分类页。重扫会覆盖拥有集合，不能漏掉有可拾取红品的页签。
_SCAN_TABS = (
    (TAB_VALUABLE, 'valuable', '贵重物品', 127),
    (TAB_KEYCARD, 'keycard', '门禁卡', 19),
    (TAB_TACTICAL, 'tactical', '战术道具', 30),
)
STEP_WAIT_SECONDS: float = 0.16
STEP_RETRY_WAIT_SECONDS: float = 0.25
HUB_STEP_WAIT_SECONDS: float = 0.22
PAGE_WAIT_SECONDS: float = 0.35
SCAN_TOTAL_SECONDS: float = 260.0
_INVERSE: dict[str, str] = {
    'dpad_up': 'dpad_down', 'dpad_down': 'dpad_up',
    'dpad_left': 'dpad_right', 'dpad_right': 'dpad_left',
}
_ALL_DPAD: tuple[str, ...] = ('dpad_up', 'dpad_down', 'dpad_left', 'dpad_right')


@dataclass(frozen=True)
class FocusBox:
    """黄绿色手柄焦点外框的像素包围盒。"""

    x: int
    y: int
    w: int
    h: int
    area: int

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0


def focus_boxes(screen: MatLike, *, min_area: int = 400) -> list[FocusBox]:
    """列出画面中所有较大的黄绿色焦点外框，按面积从大到小排序。"""
    if screen is None or getattr(screen, 'ndim', 0) != 3:
        return []
    mask = strict_focus_mask(screen).astype(np.uint8)
    if not mask.any():
        return []
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    boxes: list[FocusBox] = []
    for index in range(1, count):
        x, y, w, h, area = (int(value) for value in stats[index])
        if area >= min_area:
            boxes.append(FocusBox(x=x, y=y, w=w, h=h, area=area))
    boxes.sort(key=lambda box: (-box.area, box.y, box.x))
    return boxes


def list_focus_box(screen: MatLike) -> FocusBox | None:
    """图鉴列表页当前聚焦卡片的黄框；不把右侧详情边框当卡片焦点。"""
    candidates = [
        box for box in focus_boxes(screen, min_area=1000)
        if box.x < 1380 and box.y > 160 and 140 <= box.w <= 170 and 135 <= box.h <= 175
    ]
    return candidates[0] if candidates else None


def hub_focus_box(screen: MatLike) -> FocusBox | None:
    """贝果主页面的当前焦点框（按钮大小不一，取面积最大的焦点轮廓）。"""
    candidates = [
        box for box in focus_boxes(screen, min_area=1200)
        if box.w >= 100 and box.h >= 70
    ]
    return candidates[0] if candidates else None


def _card_center(col: int, row: int) -> tuple[int, int]:
    return GRID_CENTER_X0 + GRID_COL_STEP * col, GRID_CENTER_Y0 + GRID_ROW_STEP * row


def focused_card_is_red(screen: MatLike, box: FocusBox) -> bool:
    """只看焦点卡片内沿色带是否为红色（Z）品质底色。

    不能整卡统计红色像素：普通卡的金色/灰色底上也可能带红色图案
    （如番茄摆件、赭石结晶），实测会把已拥有的非红品质误当红品。
    已拥有红色品质卡的四条内沿色带为红色（HSV 色相 0–10 或 170–180）。
    """
    x, y, w, h = box.x, box.y, box.w, box.h
    if w < 120 or h < 120:
        return False
    left = max(0, x + 16)
    right = max(left + 1, x + w - 16)
    top = max(0, y + 18)
    bottom = max(top + 1, y + h - 18)
    bands = [
        screen[top:bottom, left:min(right, left + 13)],
        screen[top:bottom, max(left, right - 13):right],
        screen[max(0, y + 15):max(1, y + 15 + 12), max(0, x + 22):min(screen.shape[1], x + w - 22)],
        screen[max(0, y + h - 27):max(1, y + h - 15), max(0, x + 22):min(screen.shape[1], x + w - 22)],
    ]
    pixels = [band for band in bands if band is not None and band.size > 0]
    if not pixels:
        return False
    hsv = cv2.cvtColor(np.concatenate([band.reshape(-1, 3) for band in pixels], axis=0).reshape(-1, 1, 3), cv2.COLOR_RGB2HSV).reshape(-1, 3)
    red = (((hsv[:, 0] <= 10) | (hsv[:, 0] >= 170))
           & (hsv[:, 1] > 60) & (hsv[:, 2] > 60))
    return int(red.sum()) >= 700 and float(red.mean()) >= 0.55


def grid_inner_signature(screen: MatLike) -> np.ndarray | None:
    """取全部可见卡片内部缩略图；用于判断滚动/焦点是否真的发生了变化。"""
    if screen is None or screen.shape[:2] != (1080, 1920):
        return None
    patches: list[np.ndarray] = []
    for row in range(GRID_ROWS):
        cy = GRID_CENTER_Y0 + GRID_ROW_STEP * row
        for col in range(GRID_COLS):
            cx = GRID_CENTER_X0 + GRID_COL_STEP * col
            patch = screen[max(0, cy - 38):cy + 38, max(0, cx - 38):cx + 38]
            if patch.shape[:2] != (76, 76):
                return None
            patches.append(cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype(np.float32))
    return np.stack(patches)


def _signature_changed(before: np.ndarray | None, after: np.ndarray | None) -> bool:
    if before is None or after is None:
        return False
    return float(np.mean(np.abs(before - after))) > 2.0


def list_active_tab(screen: MatLike) -> int | None:
    """从顶部页签的金色选中圆盘中心判断当前列表页签下标。"""
    if screen is None or screen.shape[:2] != (1080, 1920):
        return None
    x1, y1, x2, y2 = (int(v) for v in (TAB_HIGHLIGHT_RECT.x1, TAB_HIGHLIGHT_RECT.y1, TAB_HIGHLIGHT_RECT.x2, TAB_HIGHLIGHT_RECT.y2))
    crop = screen[y1:y2, x1:x2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    mask = ((hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 38)
            & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 120))
    count, _, stats, centers = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    candidates: list[tuple[int, float]] = []
    for index in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[index])
        if 45 <= w <= 85 and 45 <= h <= 85 and area >= 600:
            candidates.append((area, float(centers[index][0]) + x1))
    if not candidates:
        return None
    cx = max(candidates, key=lambda pair: pair[0])[1]
    return min(range(len(TAB_CENTERS_X)), key=lambda idx: abs(TAB_CENTERS_X[idx] - cx))


class BagelScanCompendium(BagelOperation):
    """扫描图鉴已拥有的红色物品并把结果写进跟踪器。"""

    def __init__(self, ctx: ZContext, tracker: RedCollectionTracker) -> None:
        super().__init__(ctx, op_name='贝果-扫描红色图鉴', timeout_seconds=SCAN_TOTAL_SECONDS)
        self.tracker: RedCollectionTracker = tracker

    @operation_node(name='扫描红色图鉴', is_start_node=True, timeout_seconds=SCAN_TOTAL_SECONDS)
    def scan(self) -> OperationRoundResult:
        tracker: RedCollectionTracker | None = getattr(self, 'tracker', None)
        if tracker is None:
            return self.round_fail('缺少红色图鉴跟踪器')
        catalog = tracker.catalog
        started = time.monotonic()
        try:
            screen = self._capture()
            screen = self._ensure_hub_main(screen)
            publish_status(
                f'图鉴扫描：进入图鉴，待收集 {len(tracker.missing)} 件红品',
                phase='图鉴扫描', kind='bagel_scan',
            )
            screen = self._open_compendium(screen)
            screen = self._open_valuable_list(screen)
            found: list[str] = []
            for tab, category, label, total in _SCAN_TABS:
                screen = self._switch_tab(screen, tab)
                screen = self._wait_list_ready(screen)
                self._wait_top_left_focus(screen)
                self._scan_category(catalog, found, category, total)
                self._log_progress(label, len(found), started)
                screen = self._capture()
            self._return_to_hub(screen)
            tracker.apply_scan(found)
            tracker.publish(phase='图鉴扫描')
            log.info(
                '贝果图鉴扫描完成：识别已拥有红品 %s 件，%s；用时 %.1f 秒',
                len(found), tracker.summary_text(), time.monotonic() - started,
            )
            publish_status(
                f'图鉴扫描完成：已拥有红品 {len(found)} 件｜{tracker.summary_text()}'
                f'｜待收集：{tracker.missing_preview()}',
                phase='图鉴扫描', kind='bagel_scan',
            )
            return self.round_success('红色图鉴扫描完成', data={'found': found, 'summary': tracker.summary_text()})
        except _ScanFailure as error:
            log.warning('贝果图鉴扫描中止：%s', error)
            publish_status(f'图鉴扫描中止：{error}', phase='图鉴扫描', kind='bagel_scan')
            return self.round_fail(f'红色图鉴扫描失败：{error}')
        except Exception as error:  # noqa: BLE001 - 扫描节点必须留现场并明确失败
            log.error('贝果图鉴扫描异常', exc_info=True)
            return self.round_fail(f'红色图鉴扫描异常：{error}')

    def _capture(self) -> MatLike:
        """同步取新帧并同步本操作的 last_screenshot 供 OCR 使用。"""
        stamp, frame = self.ctx.controller.screenshot()
        if frame is None or getattr(frame, 'shape', None) != (1080, 1920, 3):
            raise _ScanFailure('未取得 1920×1080 游戏画面')
        self.last_screenshot = frame
        self.last_screenshot_time = stamp
        return frame

    def _press(self, button: str) -> bool:
        from src.controls import gamepad
        if not self.ctx.run_context.is_context_running:
            raise _ScanFailure('扫描已中断，保留上次图鉴记录')
        result = gamepad.press(self.ctx, button)
        if result is False:
            return False
        time.sleep(STEP_WAIT_SECONDS)
        return True

    def _press_wait(self, button: str, wait: float = HUB_STEP_WAIT_SECONDS) -> MatLike:
        if not self._press(button):
            raise _ScanFailure(f'手柄按键 {button} 未送达')
        time.sleep(max(0.0, wait - STEP_WAIT_SECONDS))
        return self._capture()

    def _ocr_rows(self, screen: MatLike, rect: Rect) -> list:
        try:
            rows = self.ctx.ocr_service.get_ocr_result_list(image=screen, rect=rect)
        except Exception:
            log.error('贝果图鉴扫描 OCR 失败', exc_info=True)
            return []
        return list(rows or ())

    def _ocr_text(self, screen: MatLike, rect: Rect) -> str:
        return ''.join(str(getattr(row, 'data', '')) for row in self._ocr_rows(screen, rect))

    def _is_hub_main(self, screen: MatLike) -> bool:
        self.last_screenshot = screen
        try:
            if self._at_main_page():
                return True
        except Exception:
            log.debug('主页面判断异常', exc_info=True)
        return False

    def _ensure_hub_main(self, screen: MatLike) -> MatLike:
        """兼容从选图或备战进入任务：B 返回主页；未知画面不盲按。"""
        from src.navigation.bagel import map_selection, prepare_visible
        for _ in range(4):
            if self._is_hub_main(screen):
                return screen
            if map_selection(self, screen) is not None or prepare_visible(self, screen):
                screen = self._press_wait('b', wait=0.4)
                continue
            raise _ScanFailure('当前不在贝果主页面，无法打开图鉴')
        raise _ScanFailure('无法返回贝果主页面')

    def _category_page_ready(self, screen: MatLike) -> bool:
        text = normalize_item_name(self._ocr_text(screen, CATEGORY_OCR_RECT))
        names = ('贵重物品', '代理人武备', '门禁卡')
        return sum(1 for name in names if name in text) >= 2

    def _list_ready(self, screen: MatLike) -> bool:
        text = self._ocr_text(screen, LIST_FOOTER_RECT)
        return '收集奖励' in text or bool(re.search(r'\d+/\d+', text))

    @staticmethod
    def _hub_state_key(box: FocusBox) -> tuple[int, int]:
        cx, cy = box.center
        return round(cx / 24.0), round(cy / 24.0)

    def _navigate_hub_focus(self, screen: MatLike, is_target, label: str) -> MatLike:
        """用焦点 DFS 在主页面找到指定按钮；每步看新帧焦点外框可核验。"""
        box = hub_focus_box(screen)
        for _ in range(3):
            if box is not None:
                break
            time.sleep(0.25)
            screen = self._capture()
            box = hub_focus_box(screen)
        if box is None:
            raise _ScanFailure('主页面未识别到手柄焦点外框')
        if is_target(box):
            return screen
        visited: dict[tuple[int, int], set[str]] = {}
        history: list[tuple[str, tuple[int, int]]] = []
        key = self._hub_state_key(box)
        for _ in range(40):
            if time.monotonic() > self._deadline:
                raise _ScanFailure(f'定位主页面{label}超时')
            tried = visited.setdefault(key, set())
            cx, cy = box.center
            tx, ty = HUB_COMPENDIUM_CENTER if label == '图鉴' else (1424, 891)
            order = self._ordered_hub_directions(tx - cx, ty - cy)
            action = next((item for item in order if item not in tried), None)
            if action is None:
                if not history:
                    break
                back_action, _parent = history.pop()
                screen = self._press_wait(_INVERSE[back_action], wait=0.3)
                box = hub_focus_box(screen)
                if box is None:
                    raise _ScanFailure(f'主页面焦点回溯后丢失（{label}）')
                key = self._hub_state_key(box)
                continue
            tried.add(action)
            screen = self._press_wait(action, wait=0.3)
            new_box = hub_focus_box(screen)
            if new_box is None:
                time.sleep(0.2)
                screen = self._capture()
                new_box = hub_focus_box(screen)
            if new_box is None:
                raise _ScanFailure(f'主页面焦点移动后丢失（{label}）')
            new_key = self._hub_state_key(new_box)
            if new_key == key:
                box = new_box
                continue
            if is_target(new_box):
                return screen
            if new_key in visited:
                screen = self._press_wait(_INVERSE[action], wait=0.3)
                back_box = hub_focus_box(screen)
                if back_box is None:
                    raise _ScanFailure(f'主页面焦点回退后丢失（{label}）')
                box = back_box
                key = self._hub_state_key(box)
                continue
            history.append((action, key))
            visited.setdefault(new_key, set())
            box = new_box
            key = new_key
        raise _ScanFailure(f'未能在主页面定位{label}焦点')

    def _open_compendium(self, screen: MatLike) -> MatLike:
        """在主页面聚焦「图鉴」卡并按 A 打开图鉴。"""
        screen = self._navigate_hub_focus(screen, self._hub_target, '图鉴')
        box = hub_focus_box(screen)
        if box is None or not self._hub_target(box):
            raise _ScanFailure('图鉴焦点未确认，未按 A')
        screen = self._press_wait('a', wait=0.6)
        for _ in range(15):
            if self._category_page_ready(screen):
                return screen
            time.sleep(0.25)
            screen = self._capture()
        raise _ScanFailure('按 A 后未进入图鉴分类页')

    def _hub_target(self, box: FocusBox) -> bool:
        cx, cy = box.center
        tx, ty = HUB_COMPENDIUM_CENTER
        return abs(cx - tx) <= 70 and abs(cy - ty) <= 70 and box.h >= 140

    def _hub_go_target(self, box: FocusBox) -> bool:
        cx, cy = box.center
        return abs(cx - 1424) <= 80 and abs(cy - 892) <= 65 and box.w >= 250 and box.h >= 90

    @staticmethod
    def _ordered_hub_directions(dx: float, dy: float) -> list[str]:
        """按目标相对位置优先尝试方向，再补齐其余方向。"""
        ordered: list[str] = []
        vertical = 'dpad_down' if dy > 0 else 'dpad_up'
        horizontal = 'dpad_right' if dx > 0 else 'dpad_left'
        if abs(dy) >= abs(dx):
            ordered.extend([vertical, horizontal])
        else:
            ordered.extend([horizontal, vertical])
        ordered.extend(direction for direction in _ALL_DPAD if direction not in ordered)
        return ordered

    def _open_valuable_list(self, screen: MatLike) -> MatLike:
        """分类页默认焦点在赛季徽章；按下进入「贵重物品」并按 A。"""
        screen = self._press_wait('dpad_down', wait=0.4)
        if not self._valuable_focused(screen):
            # 若进入页面时焦点不在徽章，再从当前焦点向下找一次；不连环盲按。
            moved = self._press_wait('dpad_down', wait=0.4)
            if self._valuable_focused(moved):
                screen = moved
            else:
                screen = moved
                if not self._valuable_focused(screen):
                    raise _ScanFailure('图鉴分类页焦点未定位到「贵重物品」')
        screen = self._press_wait('a', wait=0.6)
        return self._wait_list_ready(screen)

    @staticmethod
    def _valuable_focused(screen: MatLike) -> bool:
        boxes = focus_boxes(screen, min_area=1500)
        return any(box.x < 1200 and box.y > 450 and box.h >= 300 and box.w >= 100 for box in boxes)

    def _wait_list_ready(self, screen: MatLike) -> MatLike:
        for _ in range(15):
            if self._list_ready(screen):
                return screen
            time.sleep(0.25)
            screen = self._capture()
        raise _ScanFailure('未能进入图鉴物品列表')

    def _switch_tab(self, screen: MatLike, target: int) -> MatLike:
        """RB 切换页签并核对顶部选中圆盘确实到达目标；动画吃键时补按。"""
        for _ in range(12):
            active = list_active_tab(screen)
            if active == target:
                return screen
            if active is None:
                # 画面处于过渡/未就绪，等待后重读，不盲按。
                time.sleep(0.25)
                screen = self._capture()
                continue
            if not self._press('rb'):
                raise _ScanFailure('切换图鉴页签失败：手柄输入未送达')
            time.sleep(PAGE_WAIT_SECONDS)
            screen = self._capture()
        raise _ScanFailure(f'图鉴页签未能切换到目标 {target}')

    def _wait_top_left_focus(self, screen: MatLike) -> None:
        """切换页签后确认焦点回到首排首列；焦点不在左上不开始蛇形遍历。"""
        for _ in range(3):
            box = list_focus_box(screen)
            if box is not None and box.x < 280 and box.y < 360:
                return
            time.sleep(0.25)
            screen = self._capture()
        raise _ScanFailure('切换页签后焦点未回到列表左上角')

    def _scan_category(
        self, catalog: RedCollectionCatalog, found: list[str], category: str, total: int,
    ) -> None:
        """蛇形遍历一页图鉴；只对已拥有红色焦点 OCR 标题。"""
        row, col = 0, 0
        for index in range(total):
            if time.monotonic() > self._deadline:
                raise _ScanFailure(f'扫描{category}超时')
            screen = self._capture()
            box = list_focus_box(screen)
            if box is None:
                # 焦点可能仍在切换动画中：短等一次再复核，不盲按 A/X。
                time.sleep(0.25)
                screen = self._capture()
                box = list_focus_box(screen)
            if box is None:
                raise _ScanFailure(f'{category} 第 {index + 1} 格未识别到焦点')
            if focused_card_is_red(screen, box):
                item = self._read_focused_title(screen, catalog)
                if item is None:
                    time.sleep(0.2)
                    screen = self._capture()
                    box2 = list_focus_box(screen)
                    if box2 is not None:
                        item = self._read_focused_title(screen, catalog)
                if item is not None and item.category == category:
                    if item.name not in found:
                        found.append(item.name)
                        log.info('贝果图鉴扫描：已拥有红品「%s」（%s）', item.name, category)
                else:
                    log.warning(
                        '贝果图鉴扫描：%s 第 %s 格为红色但未匹配到资料库物品名（OCR=%r），保留未识别',
                        category, index + 1, getattr(self, '_last_title_ocr', ''),
                    )
            if index % 12 == 11:
                self._log_progress(category, len(found), self._scan_started)
            if index == total - 1:
                break
            # 蛇形移动：偶数行向右，奇数行向左；最后一行不足 8 格时
            # 在上一行先横向对齐到实际存在的列再按一次下，避免焦点落到空格。
            if row % 2 == 0:
                if col < GRID_COLS - 1:
                    action, next_pos = 'dpad_right', (row, col + 1)
                else:
                    action, next_pos = 'dpad_down', (row + 1, col)
            else:
                if col > 0:
                    action, next_pos = 'dpad_left', (row, col - 1)
                else:
                    action, next_pos = 'dpad_down', (row + 1, col)
            if action == 'dpad_down':
                next_row = row + 1
                next_size = min(GRID_COLS, max(0, total - next_row * GRID_COLS))
                if next_row % 2 == 1 and 0 < next_size < GRID_COLS:
                    shift = GRID_COLS - next_size
                    for _ in range(shift):
                        screen = self._move_focus(screen, 'dpad_left')
                    self._move_focus(screen, 'dpad_down')
                    row, col = next_row, next_size - 1
                    continue
            self._move_focus(screen, action)
            row, col = next_pos

    def _move_focus(self, previous: MatLike, action: str) -> MatLike:
        """方向键移动焦点，并在新帧核实焦点框或网格内容确实改变。"""
        before_box = list_focus_box(previous)
        before_sig = grid_inner_signature(previous)
        for attempt in range(2):
            if not self._press(action):
                raise _ScanFailure(f'手柄方向键 {action} 未送达')
            wait = STEP_WAIT_SECONDS if attempt == 0 else STEP_RETRY_WAIT_SECONDS
            time.sleep(wait)
            screen = self._capture()
            after_box = list_focus_box(screen)
            if after_box is not None:
                if before_box is not None:
                    dx = abs(after_box.center[0] - before_box.center[0])
                    dy = abs(after_box.center[1] - before_box.center[1])
                    if dx > 20 or dy > 20:
                        return screen
                if _signature_changed(before_sig, grid_inner_signature(screen)):
                    return screen
            # 方向键可能被切换动画吃掉；只有确认画面未变时才补按一次。
            if attempt == 0:
                time.sleep(0.2)
                confirm = self._capture()
                confirm_box = list_focus_box(confirm)
                if confirm_box is not None and before_box is not None:
                    if (abs(confirm_box.center[0] - before_box.center[0]) > 20
                            or abs(confirm_box.center[1] - before_box.center[1]) > 20
                            or _signature_changed(before_sig, grid_inner_signature(confirm))):
                        return confirm
        raise _ScanFailure(f'方向键 {action} 后焦点与网格均未变化')

    def _read_focused_title(self, screen: MatLike, catalog: RedCollectionCatalog):
        """OCR 右侧标题：过滤类型标签，逐行/拼接/唯一模糊匹配资料库。"""
        self._last_title_ocr = ''
        rows = self._ocr_rows(screen, TITLE_OCR_RECT)
        if not rows:
            return None
        ordered = sorted(rows, key=lambda row: getattr(getattr(row, 'center', None), 'y', 0))
        labels = {normalize_item_name(word) for word in ('贵重物品', '门禁卡', '战术道具', '代理人武备', '队伍装备')}
        title_parts: list[str] = []
        for row in ordered:
            row_center = getattr(row, 'center', None)
            row_y = getattr(row_center, 'y', 0) if row_center is not None else 0
            if row_y and row_y >= 236:
                continue
            text = str(getattr(row, 'data', '') or '')
            key = normalize_item_name(text)
            if not key or key in labels:
                continue
            # OCR 偶尔把右侧类型标签与标题连成一行，去掉已知类型后缀。
            for label in labels:
                if key.endswith(label) and len(key) > len(label):
                    text = text.replace(label, '')
                    key = normalize_item_name(text)
                    break
            if key:
                title_parts.append(text)
        joined = ''.join(title_parts)
        item = catalog.match(joined)
        if item is not None:
            return item
        for part in title_parts:
            item = catalog.match(part)
            if item is not None:
                return item
        self._last_title_ocr = joined or ' | '.join(str(getattr(row, 'data', '')) for row in ordered)
        return None

    def _return_to_hub(self, screen: MatLike) -> MatLike:
        """列表页按 B 返回分类页/主页面；看到主页面即停并把焦点归位「前往空洞」。"""
        for _ in range(3):
            if self._is_hub_main(screen):
                break
            screen = self._press_wait('b', wait=0.45)
        if not self._is_hub_main(screen):
            raise _ScanFailure('扫描结束后未返回贝果主页面')
        screen = self._navigate_hub_focus(screen, self._hub_go_target, '前往空洞')
        return screen

    def _log_progress(self, label: str, found: int, started: float) -> None:
        elapsed = time.monotonic() - started
        publish_status(
            f'图鉴扫描（{label}）：已识别红品 {found} 件，用时 {elapsed:.0f} 秒',
            phase='图鉴扫描', kind='bagel_scan',
        )

    @property
    def _deadline(self) -> float:
        deadline = getattr(self, '_scan_deadline', None)
        if deadline is None:
            deadline = time.monotonic() + SCAN_TOTAL_SECONDS - 5
            self._scan_deadline = deadline
        return deadline

    def handle_init(self) -> None:
        super().handle_init()
        self._scan_deadline = time.monotonic() + SCAN_TOTAL_SECONDS - 5
        self._scan_started = time.monotonic()


class _ScanFailure(Exception):
    """可恢复的扫描流程中止；保留现场并报错。"""
