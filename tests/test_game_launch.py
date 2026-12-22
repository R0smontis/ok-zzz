"""使用真实框架的启动入口，在创建游戏进程前截取参数。"""
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import win32con
import win32process
from ok import og
from ok.core import start_controller

from src.controls.interaction import BackgroundGamepad, Pynput
from src.runtime.game_launch import install_game_launch
from test_charge_plan_empty_targets import operation
from zzz_od.operation.enter_game import open_game

GAME = r'D:\ZenlessZoneZero Game\ZenlessZoneZero.exe'


@pytest.fixture
def launcher(monkeypatch):
    options = {'Launch with DX11': False}
    manager = SimpleNamespace(
        win_interaction_class=BackgroundGamepad,
        get_preferred_device=lambda: {'connected': False, 'device': 'windows'},
        get_exe_path=lambda device: GAME,
    )
    monkeypatch.setattr(og, 'device_manager', manager, raising=False)
    monkeypatch.setattr(og, 'global_config', SimpleNamespace(get_config=lambda key: options), raising=False)
    monkeypatch.setattr(start_controller, 'is_admin', lambda: True)
    monkeypatch.setattr(start_controller, 'communicate', Mock())
    original = Mock(return_value=True)
    monkeypatch.setattr(start_controller, 'execute', original)
    monkeypatch.setattr(open_game, 'DisableAutoHDR', Mock())
    popen = Mock()
    monkeypatch.setattr('src.runtime.game_focus._desktop', Mock())
    monkeypatch.setattr('src.runtime.game_focus._input_desktop', lambda: 'Default')
    monkeypatch.setattr(win32process, 'CreateProcess', Mock(return_value=(Mock(), Mock(), 10, 11)))
    monkeypatch.setattr(subprocess, 'Popen', popen)
    install_game_launch()
    return options, popen, original


@pytest.mark.parametrize('background', [True, False])
def test_framework_reads_live_setting_each_launch(launcher, background):
    options, popen, _ = launcher
    og.device_manager.win_interaction_class = BackgroundGamepad if background else Pynput
    controller = start_controller.StartController.__new__(start_controller.StartController)
    controller.start_method = 'start'
    controller._wait_until_started_window_stable = Mock(return_value=True)
    controller._wait_until_device_ready = Mock(return_value=True)
    for enabled, flag in [(False, '-use-d3d12'), (True, '-force-d3d11'), (False, '-use-d3d12')]:
        options['Launch with DX11'] = enabled
        assert controller.start_device()
        if background:
            args = win32process.CreateProcess.call_args.args
            assert args[0] == GAME and args[1] == subprocess.list2cmdline([GAME, flag])
            assert args[-2] == r'D:\ZenlessZoneZero Game'
            assert args[-1].lpDesktop == r'WinSta0\ok-zzz-background'
            assert args[-1].wShowWindow == win32con.SW_SHOWNOACTIVATE
            popen.assert_not_called()
        else:
            assert popen.call_args.args == ([GAME, flag],)
            assert popen.call_args.kwargs['cwd'] == r'D:\ZenlessZoneZero Game'
            win32process.CreateProcess.assert_not_called()
    assert (win32process.CreateProcess if background else popen).call_count == 3


def test_framework_hook_is_scoped_and_reports_launch_errors(launcher):
    _, popen, original = launcher
    installed = start_controller.execute
    install_game_launch()
    assert start_controller.execute is installed
    assert installed('other.exe', '-test', start_method='start')
    original.assert_called_once_with('other.exe', '-test', start_method='start')
    popen.assert_not_called()
    win32process.CreateProcess.side_effect = OSError('missing')
    assert not installed(GAME)


@pytest.mark.parametrize('enabled', [True, False])
@pytest.mark.parametrize('advanced', [True, False])
def test_daily_launch_preserves_other_arguments(launcher, enabled, advanced):
    options, popen, _ = launcher
    options['Launch with DX11'] = enabled
    op = operation(open_game.OpenGame)
    op.ctx.controller = SimpleNamespace(is_game_window_ready=False, is_background_input=True)
    op.ctx.game_account_config = SimpleNamespace(game_path=GAME)
    op.ctx.game_config = SimpleNamespace(
        launch_argument=advanced, screen_size='1920x1080', popup_window=True, full_screen=0, monitor=2,
        launch_argument_advance=r'-DX11 -d3d11 -force-d3d11 -use-d3d12 -force-d3d12 -logFile "D:\my logs\zzz.log"',
    )
    assert op.open_game().is_success
    expected = [GAME, '-force-d3d11' if enabled else '-use-d3d12']
    if advanced:
        expected.extend(['-logFile', r'D:\my logs\zzz.log', '-screen-width', '1920', '-screen-height', '1080',
                         '-screen-fullscreen', '0', '-popupwindow', '-monitor', '2'])
    args = win32process.CreateProcess.call_args.args
    assert args[1] == subprocess.list2cmdline(expected)
    assert args[-1].lpDesktop == r'WinSta0\ok-zzz-background'
    popen.assert_not_called()


def test_daily_spawn_error_restores_hdr(launcher, monkeypatch):
    _, popen, _ = launcher
    win32process.CreateProcess.side_effect = OSError('missing')
    restore = Mock()
    monkeypatch.setattr(open_game, 'EnableAutoHDR', restore)
    op = operation(open_game.OpenGame)
    op.ctx.controller = None
    op.ctx.game_account_config = SimpleNamespace(game_path=GAME)
    op.ctx.game_config = SimpleNamespace(launch_argument=False)
    result = op.open_game()
    assert result.is_fail and 'missing' in result.status
    restore.return_value.enable_auto_hdr.assert_called_once()


@pytest.mark.parametrize('background', [True, False])
def test_daily_reentry_reuses_window_and_honors_input_mode(launcher, background):
    _, popen, _ = launcher
    op = operation(open_game.OpenGame)
    controller = op.ctx.controller = Mock(is_game_window_ready=True, is_background_input=background)
    assert op.open_game().is_success
    assert op.wait_game().is_success
    controller.init_game_win.assert_called_once()
    assert controller.active_window.call_count == int(not background)
    popen.assert_not_called()
