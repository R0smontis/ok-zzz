"""三段拖拽时序：按下等待、移动、松开前等待各自生效，未指定时保持原行为。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import win32con

from onedragon.base.controller import pc_controller_base as inputs
from onedragon.base.controller.drag_timing import DragTiming
from onedragon.base.geometry.point import Point
from src.controls.window_input import WindowMessageInput


@pytest.mark.parametrize('values', [(-1, 0, 0), (float('nan'), 0, 0), (0, float('inf'), 0), (0, 0, -.1)])
def test_invalid_timing_is_rejected_before_any_input(values):
    with pytest.raises(ValueError, match='必须是有限的非负数'):
        DragTiming(*values)


@pytest.fixture
def message_device():
    window = SimpleNamespace(get_hwnd=lambda: 101, is_win_valid=True, get_scaled_game_pos=lambda p: p)
    device = WindowMessageInput(window)
    events = []
    device._post = lambda hwnd, message, wparam=0, lparam=0: events.append(('post', message))
    device._pause = lambda seconds, epoch: events.append(('pause', seconds))
    return device, events


def test_window_drag_applies_three_phases_in_order(message_device):
    device, events = message_device
    assert device.drag(Point(20, 30), Point(500, 600), timing=DragTiming(.02, .6, .2))

    down = events.index(('post', win32con.WM_LBUTTONDOWN))
    assert events[down + 1] == ('pause', .02)
    assert events[-2] == ('pause', .2)
    assert events[-1] == ('post', win32con.WM_LBUTTONUP)
    move_pauses = [value for kind, value in events[down + 2:-2] if kind == 'pause']
    assert sum(move_pauses) == pytest.approx(.6)
    assert sum(1 for event in events if event == ('post', win32con.WM_LBUTTONUP)) == 1


def test_window_drag_without_timing_keeps_duration_budget(message_device):
    device, events = message_device
    assert device.drag(Point(20, 30), Point(500, 600), duration=.1)

    down = events.index(('post', win32con.WM_LBUTTONDOWN))
    assert events[down + 1][0] == 'post'
    assert sum(value for kind, value in events[down:] if kind == 'pause') == pytest.approx(.1)
    assert events[-1] == ('post', win32con.WM_LBUTTONUP)


@pytest.fixture
def desktop(monkeypatch):
    sleeps = []
    monkeypatch.setattr(inputs.pyautogui, 'moveTo', Mock())
    monkeypatch.setattr(inputs.pyautogui, 'mouseDown', Mock())
    monkeypatch.setattr(inputs.pyautogui, 'mouseUp', Mock())
    monkeypatch.setattr(inputs.ctypes.windll, 'user32',
                        SimpleNamespace(mouse_event=Mock(), GetSystemMetrics=Mock(return_value=0)))
    monkeypatch.setattr(inputs.time, 'sleep', sleeps.append)
    return sleeps


def test_foreground_drag_applies_three_phases_in_order(desktop):
    inputs.drag_mouse(Point(100, 80), Point(300, 100), timing=DragTiming(.3, .6, .25))

    assert desktop[0] == .3
    assert desktop[-1] == .25
    assert sum(desktop[1:-1]) == pytest.approx(.6)


def test_foreground_drag_without_timing_keeps_duration_budget(desktop):
    inputs.drag_mouse(Point(100, 80), Point(300, 100), duration=.5)

    assert desktop[-1] == inputs.PcControllerBase.SLEEP_BEFORE_DRAG_END
    assert sum(desktop) == pytest.approx(.5)


def test_controller_passes_timing_to_the_active_backend():
    timing = DragTiming(.02, .6, .2)
    start, end = Point(20, 30), Point(50, 60)
    controller = inputs.PcControllerBase.__new__(inputs.PcControllerBase)
    controller.background_mode, controller.message_mode = True, False
    controller.window_input = Mock(position=Point(1, 2))

    controller.drag_to(end, start, timing=timing)

    # Point 没有值相等比较，断言用同一批对象。
    controller.window_input.drag.assert_called_once_with(start, end, .5, timing=timing)
