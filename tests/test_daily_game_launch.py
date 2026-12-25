"""A daily without a launch step must never create a game process."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from ok import og
from ok.core import events, start_controller
from ok.device.capture_methods.hwnd_window import HwndWindow

from src.runtime.game_launch import GAME_REQUIRED
from src.runtime.window_resolution import install_window_resolution
from test_charge_plan_empty_targets import operation
from zzz_od.application.one_dragon_app.zzz_one_dragon_app import ZOneDragonApp
from zzz_od.application.world_patrol.world_patrol_app import WorldPatrolApp
from zzz_od.operation.enter_game import open_game


@pytest.fixture
def launcher(monkeypatch):
    cls = start_controller.StartController
    for method in ('_do_start', 'check_resolution'):
        target = getattr(cls, method)
        monkeypatch.setattr(cls, method, getattr(target, '__wrapped__', target))
    monkeypatch.setattr(HwndWindow, 'try_resize_to', HwndWindow.try_resize_to)
    original = Mock(return_value=True)
    monkeypatch.setattr(cls, 'start_device', original)
    messages = Mock()
    monkeypatch.setattr(events, 'communicate', messages)
    monkeypatch.setattr(start_controller, 'communicate', messages)
    device = {'connected': False, 'device': 'windows'}
    manager = SimpleNamespace(get_preferred_device=lambda: device, do_refresh=Mock(), capture_method=None)
    task = SimpleNamespace(allow_game_launch=False, enabled=True, paused=False)
    executor = SimpleNamespace(onetime_tasks=[task], current_task=None,
                               get_all_tasks=lambda: [task], start=Mock())
    monkeypatch.setattr(og, 'device_manager', manager)
    monkeypatch.setattr(og, 'executor', executor)
    install_window_resolution()
    controller = cls.__new__(cls)
    controller.start_exe = True
    controller.start_timeout = 1
    controller._wait_until_device_ready = Mock(return_value=True)
    controller.check_gpu_driver_post_processing = Mock()
    return controller, manager, executor, original, messages


@pytest.mark.parametrize('connected', [False, True])
def test_launcher_uses_refreshed_device_and_preserves_manual_start(launcher, connected):
    controller, manager, executor, original, messages = launcher
    device = manager.get_preferred_device()
    device['connected'] = not connected
    manager.do_refresh.side_effect = lambda _: device.update(connected=connected)
    assert controller.do_start(0) is connected
    original.assert_not_called()
    assert controller.start_exe is True
    if connected:
        controller._wait_until_device_ready.assert_called_once_with(refresh_first=False)
        executor.start.assert_called_once()
    else:
        messages.starting_emulator.emit.assert_called_with(True, GAME_REQUIRED, 0)
        executor.start.assert_not_called()
    assert controller.do_start() is True
    original.assert_called_once_with(controller, initial_refresh_done=True)


@pytest.mark.parametrize('allow_launch', [False, True])
def test_wait_for_capture_without_relaunching_an_existing_game(launcher, allow_launch):
    controller, manager, executor, launch, _ = launcher
    manager.get_preferred_device()['real_hwnd'] = 17
    executor.onetime_tasks[0].allow_game_launch = allow_launch
    controller._wait_until_device_ready.return_value = False
    assert not controller.do_start(0)
    launch.assert_not_called()
    controller._wait_until_device_ready.assert_called_once_with(refresh_first=False)
    executor.start.assert_not_called()


def test_reentry_reuses_open_window_but_never_launches_or_changes_hdr(monkeypatch):
    monkeypatch.setattr(og, 'executor', SimpleNamespace(current_task=SimpleNamespace(allow_game_launch=False)))
    monkeypatch.setattr(open_game, 'launch_game', Mock())
    monkeypatch.setattr(open_game, 'DisableAutoHDR', Mock())
    op = operation(open_game.OpenGame)
    op.ctx.controller.is_game_window_ready = True
    assert op.open_game().is_success
    op.ctx.controller.is_game_window_ready = False
    result = op.open_game()
    assert result.is_fail and result.status == GAME_REQUIRED
    open_game.launch_game.assert_not_called()
    open_game.DisableAutoHDR.assert_not_called()


def test_no_close_for_restarts_that_are_not_allowed(monkeypatch):
    monkeypatch.setattr(og, 'executor', SimpleNamespace(current_task=SimpleNamespace(allow_game_launch=False)))
    monkeypatch.setattr('zzz_od.application.one_dragon_app.zzz_one_dragon_app.GameAccountConfig.is_different_game_path',
                        lambda *_: True)
    app = operation(ZOneDragonApp)
    app._instance_list = lambda: [SimpleNamespace(idx=1), SimpleNamespace(idx=2)]
    app.current_instance_idx = 0
    app.ctx.current_instance_idx = 1
    app.ctx.controller.close_game = Mock()
    assert app.switch_instance().is_fail
    patrol = operation(WorldPatrolApp)
    patrol.ctx = app.ctx
    patrol.op_to_enter_game = Mock()
    patrol._stop_route_actions = Mock()
    assert patrol._restart_game_for_ui_disappeared().is_fail
    app.ctx.controller.close_game.assert_not_called()
