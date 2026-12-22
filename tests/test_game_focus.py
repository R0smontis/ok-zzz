from unittest.mock import Mock

import pytest
import win32gui

from src.runtime import game_focus as focus


@pytest.mark.parametrize('desktop,hwnd,valid', [('Default', 101, True), ('Default', 202, False),
                                                ('Default', 0, False), ('OK-ZZZ-BACKGROUND', 101, False)])
def test_require_non_input_desktop_and_exact_window(monkeypatch, desktop, hwnd, valid):
    desk = Mock()
    desk.EnumDesktopWindows.return_value = [101]
    monkeypatch.setattr(focus, '_desktop', lambda: desk)
    monkeypatch.setattr(focus, '_input_desktop', lambda: desktop)
    assert focus.isolated_window(hwnd) is valid


def test_fail_closed_when_desktop_cannot_be_verified(monkeypatch):
    monkeypatch.setattr(focus, '_desktop', Mock(side_effect=win32gui.error(5, 'CreateDesktop', 'denied')))
    start = Mock()
    monkeypatch.setattr(focus.win32process, 'CreateProcess', start)
    assert not focus.isolated_window(101)
    with pytest.raises(OSError):
        focus.launch_isolated('game.exe', [], 0)
    start.assert_not_called()


@pytest.mark.parametrize('hwnd,expected', [(101, True), (202, False), (0, False)])
def test_close_only_current_isolated_game(monkeypatch, hwnd, expected):
    monkeypatch.setattr(focus, 'isolated_game', lambda: 101)
    monkeypatch.setattr(focus, 'isolated_window', lambda h: h == 101)
    post = Mock()
    monkeypatch.setattr(win32gui, 'PostMessage', post)
    assert focus.close_isolated_game(hwnd) is expected
    if expected:
        post.assert_called_once_with(101, focus.win32con.WM_CLOSE, 0, 0)
    else:
        post.assert_not_called()


def test_no_launch_on_input_desktop(monkeypatch):
    monkeypatch.setattr(focus, '_desktop', Mock())
    monkeypatch.setattr(focus, '_input_desktop', lambda: 'ok-zzz-background')
    start = Mock()
    monkeypatch.setattr(focus.win32process, 'CreateProcess', start)
    with pytest.raises(OSError):
        focus.launch_isolated('game.exe', [], 0)
    start.assert_not_called()
