"""按当前对话设置送出一次经过核验的输入。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

import cv2

from onedragon.base.controller.input_guard import execution_input_allowed
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.diagnostics.recorder import record_event
from src.navigation.common import norm_text, xbox_a_positions
from src.navigation.menus import label_focused

if TYPE_CHECKING:
    from zzz_od.application.commission_assistant.story_dialogue import StoryAction


SENSITIVE_OPTIONS = ('购买', '支付', '消耗', '充值', '解锁', '拆解', '销毁', '兑换')


def _start_icon(screen, point):
    """手柄菜单键为三条横线，鼠标跳过按钮为橙色图标。"""
    if point.x < 1400 or not 24 <= point.y <= 260:
        return False
    crop = screen[point.y-24:point.y+24, point.x-143:point.x-66]
    mask = cv2.inRange(crop, (163, 163, 163), (255, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    bars = [(x, y) for x, y, w, h, size in stats[1:] if 13 <= w <= 28 and 1 <= h <= 5 and size >= w]
    return (len(bars) == 3 and max(x for x, _ in bars) - min(x for x, _ in bars) <= 3
            and 8 <= max(y for _, y in bars) - min(y for _, y in bars) <= 19)


def _story_button(screen, action):
    point = action.point
    if getattr(screen, 'shape', ()) != (1080, 1920, 3):
        return None
    if action.kind == 'advance':
        icons = xbox_a_positions(screen, Rect(1280, 878, 1650, 1075), dialogue=True)
        return 'a' if len(icons) == 1 else None
    if action.kind == 'option':
        # 只用本帧同时看见的焦点和目标。不能沿用鼠标模式短暂保留的旧坐标。
        points = action.option_points
        if sum(p.x == point.x and p.y == point.y for p in points) != 1:
            return None
        focused = [p for p in points if label_focused(screen, p, 100)]
        if len(focused) != 1:
            return None
        delta = point.y - focused[0].y
        if delta == 0 and point.x == focused[0].x:
            return 'a'
        if abs(delta) >= 38:
            return 'dpad_down' if delta > 0 else 'dpad_up'
        return None
    if action.kind == 'confirm_skip':
        return 'a' if label_focused(screen, point, 90) else None
    if action.kind in ('menu', 'skip') and _start_icon(screen, point):
        return 'start'
    if action.kind in ('skip', 'auto') and label_focused(screen, point, 70):
        return 'a'
    return None


def send_story_action(ctx, screen, action: StoryAction, *, expected_hwnd: int,
                      input_allowed: Callable[[], bool], gamepad_only: bool = False) -> bool:
    """只有实际发出目标动作才返回 True。移动选项焦点后等下一帧再确认。"""
    if action is None or screen is None:
        return False
    if action.kind not in ('advance', 'option', 'skip', 'confirm_skip', 'menu', 'auto'):
        return False
    point = action.point
    if not (0 <= point.x < 1920 and 0 <= point.y < 1080):
        return False
    if action.kind == 'option' and any(word in norm_text(action.text) for word in SENSITIVE_OPTIONS):
        return False
    controller = ctx.controller
    if controller is None or not expected_hwnd:
        return False

    def delivery_allowed():
        return (ctx.controller is controller and execution_input_allowed() and input_allowed()
                and controller.game_win.get_hwnd() == expected_hwnd
                and controller.game_win.is_win_valid)

    if not delivery_allowed():
        return False
    if gamepad_only:
        if not getattr(controller, 'background_mode', False):
            return False
        button = _story_button(screen, action)
        if not button or not delivery_allowed() or not controller.background_mode:
            return False
        sent = pad(ctx, button)
        record_event('dialogue_input', action=button, story_action=action.kind, delivered=sent)
        return sent and not button.startswith('dpad_')
    delivered = controller.click_dialogue_event(
        point, expected_hwnd=expected_hwnd, input_allowed=delivery_allowed) is True
    record_event('dialogue_input', action='click', story_action=action.kind,
                 x=point.x, y=point.y, delivered=delivered)
    return delivered
