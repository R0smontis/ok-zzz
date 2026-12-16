# -*- coding: utf-8 -*-
"""手柄焦点驱动的「放入安全箱」转存：RS 切焦点区、十字键导航、A 确认。

2026-11-27 手动 probe 实锤（`D:/Temp/bagel_live/nov27/probe.md` 突破节）：

- 「放入安全箱」在容器/背包两个面板的详情区都**永远没有键帽**，
  唯一触发路径 = RS（右摇杆按下，把焦点从格子区切到按钮区）
  → 十字键移到「放入安全箱」→ A 确认。鼠标坐标点击对手柄 UI 不生效。
- **按钮布局因物品类型而异**：可装备物品是 2×2（第 1 排「装备/放入背包」、
  第 2 排「放入安全箱/丢弃」）；**不可装备物品（材料/贵重物品——大头）没有
  「装备」**，第 1 排是「放入背包/放入安全箱」并排、第 2 排「丢弃」
  （2026-11-29 probe 事故帧 `BagelStoreSafe_1795791144641.png` 实测）。
  RS 后焦点落在按钮区左上角那枚——可装备时是「装备」，不可装备时是「放入背包」。
  所以锚点不写死：当场扫全部 OCR 按钮，谁带焦点黄框谁就是锚点。
- probe 里盲按 down 把物品误丢过——所以每一步方向都由当场 OCR 的相对位置决定，
  按完必须用焦点黄框复核，核不上就中止，绝不按 A。

坐标全部是 1920×1080 参考系（框架截图已归一化）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from cv2.typing import MatLike

    from zzz_od.context.zzz_context import ZContext

# 详情面板按钮区的检索窗：装备/放入背包/放入安全箱/丢弃 都落在里面，
# 页脚的 A 选择/B 返回/RS 功能选择在外面（y > 880），不会混进来。
BUTTON_SCAN_REGION: tuple[int, int, int, int] = (700, 600, 1200, 850)

#: 详情区按钮文字：「放入安全箱」是唯一必须 OCR 到的（导航终点），其余按钮
#: （装备/放入背包/丢弃，随物品类型有无）只作锚点候选，不逐个写常量。
BUTTON_TO_SAFE: str = '放入安全箱'

#: 焦点黄框遮罩：与导航层 `focus_mask` 同阈值（R>120,G>150,B<100）。
#: 焦点色在黄色 (≈247,219,0) 与黄绿 (≈152,190,0) 之间脉动，单帧落在哪端不定，
#: 阈值必须两头都罩住——2026-11-27 实测容器面板按钮焦点 0.116/背包面板 0.114，
#: 未聚焦按钮 ≤0.016（`p15/p16` 夹具，更严的 R>150 会在脉动黄绿端整环漏检）。
def strict_focus_mask(part: MatLike) -> MatLike:
    r = part[:, :, 0].astype(np.int32)
    g = part[:, :, 1].astype(np.int32)
    b = part[:, :, 2].astype(np.int32)
    return (r > 120) & (g > 150) & (b < 100)


#: 结果格焦点环采样：格心向外 half=(52,62) 的环带（外框内缩 8px 之前），
#: 实测聚焦格 0.285、未聚焦邻格 0.055、空格 0.0（`step_d1_confirm_safebox`）。
_GRID_RING_HX: int = 52
_GRID_RING_HY: int = 62
_GRID_RING_BAND: int = 8
_GRID_FOCUS_MIN: float = 0.15

#: 按钮焦点环采样：环带必须小于按钮间距——列距约 200px、行距约 61px，
#: 采样窗溢出到邻位会把邻位焦点错算到本按钮（宽窗实测把装备焦点误判给放入安全箱）。
#: half=(95,24)、带宽 5：probe 帧实测聚焦按钮 0.11、纵横邻位 ≤0.013（p15/p16 夹具）。
_BUTTON_RING_HX: int = 95
_BUTTON_RING_HY: int = 24
_BUTTON_RING_BAND: int = 5
_BUTTON_FOCUS_MIN: float = 0.05

#: 每一步手柄输入后的等待（秒）：导航层全程用 0.5-0.6，焦点跳转实测同量级。
#: RS 切入按钮区后要等界面切换与焦点环动画落地，0.45 秒实测仍有丢键。
STEP_WAIT_SECONDS: float = 0.60

#: 方向键未改变焦点时的重按次数与补帧等待（秒）。跨过切换/揭示动画的输入死窗；
#: 只有重新截图确认焦点仍停在原位才补按，绝不盲目连发。
_NAV_PRESS_ATTEMPTS: int = 2
_NAV_RETRY_WAIT_SECONDS: float = 0.30

#: 方向判定：OCR 文字中心的相对位移（像素）。两按钮同一排时 dy≈0、dx≈±190；
#: 同一列时 dx≈0、dy≈±60。主轴分量须明显大于次轴，否则布局读不懂、不动。
_DIRECTION_AXIS_MIN: int = 30
_DIRECTION_RATIO_MIN: float = 2.0

#: 一段式导航的最大步数；网格内或按钮区内一次转存不该超过这个数。
_NAV_STEP_LIMIT: int = 12


@dataclass
class ButtonLayout:
    """当场 OCR 出的按钮布局。

    ``to_safe`` 是唯一必须读到的按钮；其余全部收进 ``buttons`` 做锚点候选——
    布局随物品是否可装备变化（见模块 docstring），焦点落哪枚当场扫出来才算数。
    """

    to_safe: Point | None
    to_safe_rect: Rect | None
    buttons: list[tuple[str, Point]]


def _ring_density(mask: MatLike, cx: int, cy: int, hx: int, hy: int, band: int) -> float:
    """(cx,cy) 向外 half=(hx,hy) 的矩形环带（外框内缩 band 之前）上遮罩密度。"""
    height, width = mask.shape[:2]
    x1, x2 = max(0, cx - hx), min(width, cx + hx)
    y1, y2 = max(0, cy - hy), min(height, cy + hy)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    outer = mask[y1:y2, x1:x2]
    ix1, ix2 = x1 + band, x2 - band
    iy1, iy2 = y1 + band, y2 - band
    inner_area = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    inner_count = int(mask[iy1:iy2, ix1:ix2].sum()) if inner_area else 0
    ring_area = outer.size - inner_area
    if ring_area <= 0:
        return 0.0
    return float((int(outer.sum()) - inner_count) / ring_area)


def grid_slot_focused(screen: MatLike, center: Point) -> bool:
    """结果格心处是否有手柄焦点黄框。"""
    mask = strict_focus_mask(screen)
    density = _ring_density(
        mask, center.x, center.y, _GRID_RING_HX, _GRID_RING_HY, _GRID_RING_BAND,
    )
    return density >= _GRID_FOCUS_MIN


def grid_focus_index(screen: MatLike, centers: tuple[Point, ...], rows: int) -> int | None:
    """扫描全部结果格，返回唯一带焦点黄框的格子下标；零个或多个都返回 None。

    Args:
        centers: 结果格心（按行优先排列）。
        rows: 结果区排数，用来换算行列。
    """
    if not centers:
        return None
    hits: list[tuple[int, float]] = []
    mask = strict_focus_mask(screen)
    for index, center in enumerate(centers):
        density = _ring_density(
            mask, center.x, center.y, _GRID_RING_HX, _GRID_RING_HY, _GRID_RING_BAND,
        )
        if density >= _GRID_FOCUS_MIN:
            hits.append((index, density))
    if len(hits) != 1:
        return None
    return hits[0][0]


def button_focused(screen: MatLike, center: Point) -> bool:
    """按钮文字中心处是否有手柄焦点黄圈。"""
    mask = strict_focus_mask(screen)
    density = _ring_density(
        mask, center.x, center.y, _BUTTON_RING_HX, _BUTTON_RING_HY, _BUTTON_RING_BAND,
    )
    return density >= _BUTTON_FOCUS_MIN


def focused_button(screen: MatLike, candidates: list[tuple[str, Point]]) -> tuple[str, Point] | None:
    """相邻按钮可能共用一条亮边，最强信号须明显高于次强信号。"""
    mask = strict_focus_mask(screen)
    best: tuple[str, Point] | None = None
    strongest = runner_up = 0.0
    for text, center in candidates:
        density = _ring_density(
            mask, center.x, center.y, _BUTTON_RING_HX, _BUTTON_RING_HY, _BUTTON_RING_BAND,
        )
        if density > strongest:
            strongest, runner_up = density, strongest
            best = (text, center)
        else:
            runner_up = max(runner_up, density)
    if strongest < _BUTTON_FOCUS_MIN or runner_up >= strongest / 2:
        return None
    return best


def read_button_layout(ctx: ZContext, screen: MatLike) -> ButtonLayout:
    """OCR 详情面板按钮区，返回「放入安全箱」位置与全部按钮锚点候选。

    按钮在面板里的纵向位置随物品详情高度浮动（实测 718/779 与 650/689 都出现过），
    所以每次当场 OCR，不写死坐标。读不到「放入安全箱」就返回 None 字段，调用方不得继续。
    """
    x1, y1, x2, y2 = BUTTON_SCAN_REGION
    rows = ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(x1, y1, x2, y2),
    )
    to_safe = to_safe_rect = None
    buttons: list[tuple[str, Point]] = []
    seen: set[str] = set()
    for row in rows or []:
        text = str(row.data).replace(' ', '')
        if text == BUTTON_TO_SAFE:
            if to_safe is not None and to_safe.tuple() != row.center.tuple():
                return ButtonLayout(None, None, [])
            to_safe, to_safe_rect = row.center, row.rect
        if text and text not in seen:
            seen.add(text)
            buttons.append((text, row.center))
    return ButtonLayout(to_safe=to_safe, to_safe_rect=to_safe_rect, buttons=buttons)


def direction_between(anchor: Point, target: Point) -> str | None:
    """由两枚按钮的相对位置给出该按的十字键方向；主轴不明时返回 None。

    只输出四方向之一；斜对（超出网格相邻关系）说明布局读错了，不猜。
    """
    dx, dy = target.x - anchor.x, target.y - anchor.y
    if abs(dx) >= abs(dy) * _DIRECTION_RATIO_MIN and abs(dx) >= _DIRECTION_AXIS_MIN:
        return 'dpad_right' if dx > 0 else 'dpad_left'
    if abs(dy) >= abs(dx) * _DIRECTION_RATIO_MIN and abs(dy) >= _DIRECTION_AXIS_MIN:
        return 'dpad_down' if dy > 0 else 'dpad_up'
    return None


#: 按钮区内导航的最大步数：布局最大 2×2，任意锚点到「放入安全箱」至多 2 步，
#: 留一倍余量防 OCR/焦点读数抖动；走不到说明焦点模型失灵，中止。
_BUTTON_NAV_STEP_LIMIT: int = 4


def transfer_screenshot(ctx: ZContext, last_time: float):
    """每步导航都需要比上一步更新的画面。"""
    def capture() -> MatLike | None:
        nonlocal last_time
        stamp, screen = ctx.controller.screenshot()
        if screen is None or stamp is None or not stamp > last_time:
            log.warning('贝果手柄入箱：未取得新画面，停止本次转存')
            return None
        last_time = stamp
        return screen

    return capture


def pad_store_to_safe(
    ctx: ZContext,
    target_slot_center: Point,
    slot_centers: tuple[Point, ...],
    rows: int,
    *,
    screenshot,
    press,
) -> tuple[bool, int | None]:
    """把焦点已选中的容器物品通过 RS+十字键+A 直放安全箱。

    流程（每步都先核后按）：
    1. 焦点定位：调用方给不出可信焦点格子时当场扫描；扫不出唯一焦点格就不动。
    2. 网格内十字键导航到目标格，每按一步都复核焦点确实走了一格。
    3. 按 RS 把焦点切到按钮区，当场扫出焦点落在哪枚按钮（锚点不写死——
       布局随物品是否可装备变化，见模块 docstring）。
    4. 由锚点与「放入安全箱」的当场相对位置逐步导航（每步重新扫锚点、重算方向），
       焦点落在放入安全箱上为止。
    5. 按 A 确认。

    任何一步核不上都立即中止返回 False——宁可这次搬运失败重试，
    也不在错误按钮上按 A（「丢弃」就在旁边，probe 里盲按误丢过物品）。

    Args:
        ctx: 运行上下文。
        target_slot_center: 要搬运的结果格心。
        slot_centers: 全部结果格心（行优先）。
        rows: 结果区排数。
        screenshot: 无参 callable，返回最新 1080p 截图（会先触发新截图）。
        press: 手柄按键 callable，签名 press(button: str) -> bool。

    Returns:
        (是否已按 A 发出转存, 结束时焦点格子下标或 None)。True 不代表成功，
        画面核对由调用方负责；False 表示流程中止、焦点位置不明。
    """
    target_index = next(
        (index for index, center in enumerate(slot_centers) if center.tuple() == target_slot_center.tuple()),
        None,
    )
    if target_index is None:
        log.warning('贝果手柄入箱：目标格心不在结果格列表里，未操作')
        return False, None

    # 背包末排可能不足一行，按实际格心确定列号，不能用总格数反推列宽。
    columns = sorted({point.x for point in slot_centers})
    lines = sorted({point.y for point in slot_centers})

    def cell(index: int) -> tuple[int, int]:
        point = slot_centers[index]
        return columns.index(point.x), lines.index(point.y)

    # 焦点状态不跨次信任：上一轮的终止位置、搬运后的焦点落点都没有实机证据，
    # 每次都当场扫描；扫不出先按一次 RS、再补一步 dpad_up 尝试把焦点切回网格——
    # 2026-11-29 probe 实测 RS 在按钮区按多少次都切不回网格（焦点永久卡住），
    # 十字键不触发任何动作，按错无害，赌的是按钮区上沿能走回网格。
    screen = screenshot()
    if screen is None:
        return False, None
    focus = grid_focus_index(screen, slot_centers, rows)
    if focus is None:
        log.info('贝果手柄入箱：扫不出网格焦点，按 RS 尝试切回')
        if not press('r_thumb'):
            return False, None
        time.sleep(STEP_WAIT_SECONDS)
        screen = screenshot()
        if screen is None:
            return False, None
        focus = grid_focus_index(screen, slot_centers, rows)
    if focus is None:
        log.info('贝果手柄入箱：RS 未切回，补一步 dpad_up 再扫')
        if not press('dpad_up'):
            return False, None
        time.sleep(STEP_WAIT_SECONDS)
        screen = screenshot()
        if screen is None:
            return False, None
        focus = grid_focus_index(screen, slot_centers, rows)
    if focus is None:
        log.info('贝果手柄入箱：扫不出唯一的网格焦点，本次不操作')
        return False, None

    # 1. 网格内导航到目标格。
    steps = 0
    while focus != target_index and steps < _NAV_STEP_LIMIT:
        fx, fy = cell(focus)
        tx, ty = cell(target_index)
        if tx != fx:
            button = 'dpad_right' if tx > fx else 'dpad_left'
        else:
            button = 'dpad_down' if ty > fy else 'dpad_up'
        new_focus = None
        for attempt in range(_NAV_PRESS_ATTEMPTS):
            if not press(button):
                return False, focus
            time.sleep(STEP_WAIT_SECONDS)
            screen = screenshot()
            if screen is None:
                return False, None
            new_focus = grid_focus_index(screen, slot_centers, rows)
            if new_focus is None:
                log.info('贝果手柄入箱：按 %s 后焦点扫不出，中止', button)
                return False, None
            if new_focus != focus:
                break
            if attempt + 1 >= _NAV_PRESS_ATTEMPTS:
                break
            log.info('贝果手柄入箱：按 %s 后焦点未变化，等画面补稳后重试', button)
            time.sleep(_NAV_RETRY_WAIT_SECONDS)
            screen = screenshot()
            if screen is None:
                return False, None
            new_focus = grid_focus_index(screen, slot_centers, rows)
            if new_focus is None:
                log.info('贝果手柄入箱：重试前焦点扫不出，中止', button)
                return False, None
            if new_focus != focus:
                break
        if new_focus == focus:
            log.info('贝果手柄入箱：按 %s 焦点没动（停在 %s），中止', button, new_focus)
            return False, new_focus
        # 焦点必须朝指令方向走一格：走到别的方向说明焦点模型读错了，
        # 继续按只会离目标越来越远。
        ox, oy = cell(new_focus)
        moved_ok = (
            (button == 'dpad_right' and ox == fx + 1 and oy == fy)
            or (button == 'dpad_left' and ox == fx - 1 and oy == fy)
            or (button == 'dpad_down' and oy == fy + 1 and ox == fx)
            or (button == 'dpad_up' and oy == fy - 1 and ox == fx)
        )
        if not moved_ok:
            log.info('贝果手柄入箱：按 %s 焦点从 %s 跳到 %s，方向不符，中止', button, (fx, fy), (ox, oy))
            return False, new_focus
        focus = new_focus
        steps += 1
    if focus != target_index:
        log.info('贝果手柄入箱：网格内 %s 步没到目标格，中止', steps)
        return False, focus

    # 2. RS 切到按钮区，当场扫出焦点落在哪枚按钮作为锚点。
    if not press('r_thumb'):
        return False, focus
    time.sleep(STEP_WAIT_SECONDS)
    screen = screenshot()
    if screen is None:
        return False, None
    layout = read_button_layout(ctx, screen)
    if layout.to_safe is None:
        log.info('贝果手柄入箱：按钮区 OCR 读不到「放入安全箱」，中止')
        return False, focus
    anchor = focused_button(screen, layout.buttons)
    if anchor is None:
        log.info('贝果手柄入箱：RS 后按钮区扫不出焦点，中止（防盲按）')
        return False, focus

    # 3. 按钮区内逐步导航到「放入安全箱」：每步重新扫锚点、按当场相对位置重算方向。
    #    锚点连续两步不动说明焦点模型失灵（或按钮不可达），中止。
    nav_steps = 0
    while nav_steps < _BUTTON_NAV_STEP_LIMIT:
        anchor_text, anchor_center = anchor
        if anchor_text == BUTTON_TO_SAFE:
            break
        button = direction_between(anchor_center, layout.to_safe)
        if button is None:
            log.info(
                '贝果手柄入箱：%s %s 与放入安全箱 %s 的相对位置读不出方向，中止',
                anchor_text, anchor_center, layout.to_safe,
            )
            return False, focus
        new_anchor = None
        for attempt in range(_NAV_PRESS_ATTEMPTS):
            if not press(button):
                return False, focus
            time.sleep(STEP_WAIT_SECONDS)
            screen = screenshot()
            if screen is None:
                return False, None
            layout = read_button_layout(ctx, screen)
            if layout.to_safe is None:
                log.info('贝果手柄入箱：导航后读不到「放入安全箱」，中止')
                return False, focus
            new_anchor = focused_button(screen, layout.buttons)
            if new_anchor is None:
                log.info('贝果手柄入箱：按 %s 后按钮区扫不出焦点，中止（绝不按 A）', button)
                return False, focus
            if new_anchor[1].tuple() != anchor_center.tuple():
                break
            if attempt + 1 >= _NAV_PRESS_ATTEMPTS:
                break
            log.info('贝果手柄入箱：按 %s 后焦点未变化，等画面补稳后重试', button)
            time.sleep(_NAV_RETRY_WAIT_SECONDS)
            screen = screenshot()
            if screen is None:
                return False, None
            layout = read_button_layout(ctx, screen)
            if layout.to_safe is None:
                log.info('贝果手柄入箱：重试前读不到「放入安全箱」，中止')
                return False, focus
            new_anchor = focused_button(screen, layout.buttons)
            if new_anchor is None:
                log.info('贝果手柄入箱：重试前按钮区扫不出焦点，中止（绝不按 A）')
                return False, focus
            if new_anchor[1].tuple() != anchor_center.tuple():
                break
        if new_anchor[1].tuple() == anchor_center.tuple():
            log.info('贝果手柄入箱：按 %s 焦点没动（停在 %s），中止', button, anchor_text)
            return False, focus
        nav_steps += 1
        anchor = new_anchor
    if anchor[0] != BUTTON_TO_SAFE:
        log.info('贝果手柄入箱：按钮区 %s 步没到「放入安全箱」，中止', nav_steps)
        return False, focus

    # 4. 焦点确认在放入安全箱，按 A。
    if not press('a'):
        return False, focus
    log.info('贝果手柄入箱：焦点已核实在「放入安全箱」，按 A 发出转存')
    return True, focus

