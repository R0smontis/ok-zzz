"""One mapping from Xbox button names to the configured virtual pad's registered keys."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.controls.gamepad import pad_key, press

# Every button the navigation and Lost Void code presses, with the key each pad must receive.
PAIRS = [('a', 'xbox_a', 'ds4_cross'), ('b', 'xbox_b', 'ds4_circle'),
         ('x', 'xbox_x', 'ds4_square'), ('y', 'xbox_y', 'ds4_triangle'),
         ('lb', 'xbox_lb', 'ds4_l1'), ('rb', 'xbox_rb', 'ds4_r1'),
         ('rt', 'xbox_rt', 'ds4_r2'), ('start', 'xbox_start', 'ds4_options'),
         ('dpad_up', 'xbox_dpad_up', 'ds4_dpad_up'), ('dpad_left', 'xbox_dpad_left', 'ds4_dpad_left'),
         ('ls_slow_left', 'xbox_ls_slow_left', 'ds4_ls_slow_left')]


def ctx(kind):
    return SimpleNamespace(game_config=SimpleNamespace(background_gamepad_type=kind),
                           controller=SimpleNamespace(btn_press=Mock()))


@pytest.mark.parametrize('button,xbox,ds4', PAIRS)
def test_button_maps_to_each_pad(button, xbox, ds4):
    assert pad_key(ctx('xbox'), button) == xbox
    assert pad_key(ctx('ds4'), button) == ds4


def test_press_uses_default_duration():
    c = ctx('ds4')
    press(c, 'b')
    c.controller.btn_press.assert_called_once_with('ds4_circle', press_time=.12)


@pytest.mark.parametrize('configured,isolated,actual,shortcut', [
    ('ds4', True, 'xbox', 'xbox_back'),
    ('ds4', False, 'ds4', 'ds4_touchpad'),
    ('xbox', True, 'xbox', 'xbox_back'),
])
def test_device_and_shortcuts_follow_the_same_desktop_without_saving(monkeypatch, configured, isolated, actual, shortcut):
    from src.controls import gamepad
    from zzz_od.config.game_config import GameConfig
    config = GameConfig.__new__(GameConfig)
    raw = {'background_gamepad_type': configured}
    config.get = raw.get
    config.update = Mock()
    probe = Mock(return_value=isolated)
    monkeypatch.setattr(gamepad, '_isolated_desktop', probe)
    gamepad.bind_gamepad_desktop(config, lambda: 123)
    assert config.background_gamepad_type == actual
    assert config.get_gamepad_action_keys()['minimap'] == [shortcut]
    assert gamepad.pad_key(SimpleNamespace(game_config=config), 'a') == (
        'ds4_cross' if actual == 'ds4' else 'xbox_a')
    if configured == 'xbox':
        probe.assert_not_called()
    else:
        probe.assert_called_once_with(123)
        for result in (None, OSError('desk locked')):
            probe.side_effect = [result]
            gamepad.bind_gamepad_desktop(config, lambda: 123)
            assert config.background_gamepad_type == actual
        probe.side_effect = [False]
        gamepad.bind_gamepad_desktop(config, lambda: 45)
        assert config.background_gamepad_type == 'ds4'
    config.update.assert_not_called()
    assert raw == {'background_gamepad_type': configured}


@pytest.mark.parametrize('name,active,window,expected', [
    ('Default', 'Default', 8, False),
    ('Default', 'Winlogon', 8, False),
    ('private', 'Default', 8, True),
    ('private', 'Default', 0, True),
    ('private', 'Default', 77, None),
    ('private', 'Winlogon', 8, None),
    ('private', 'private', 8, None),
])
def test_only_bind_a_verified_private_desktop(monkeypatch, name, active, window, expected):
    import win32service
    from src.controls.gamepad import _isolated_desktop
    game = Mock(label=name)
    game.EnumDesktopWindows.return_value = [8]
    opened = Mock(label=active)
    opener = Mock(return_value=opened)
    monkeypatch.setattr(win32service, 'GetThreadDesktop', lambda tid: game)
    monkeypatch.setattr(win32service, 'OpenInputDesktop', opener)
    monkeypatch.setattr(win32service, 'GetUserObjectInformation', lambda desk, _: desk.label)
    assert _isolated_desktop(window) is expected
    assert opened.CloseDesktop.call_count == opener.call_count
    game.CloseDesktop.assert_not_called()
