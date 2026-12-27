"""Replay the 2560x1440 -> 3840x2160 interruption without touching a real window."""
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from ok.device.capture_methods import windows_graphics as wgc
from ok.task.TaskExecutor import TaskExecutor
from src.controls import capture_compat


def signature(width, height):
    return (101, 101, width, height, width, height, 0, 0, width, height, (101,))


@pytest.fixture
def resize(monkeypatch):
    cls = wgc.WindowsGraphicsCaptureMethod
    for name in ('close', 'reset_framepool', 'do_get_frame'):
        monkeypatch.setattr(cls, name, getattr(cls, name))
    for name in ('next_frame', 'can_capture'):
        monkeypatch.setattr(TaskExecutor, name, getattr(TaskExecutor, name))
    window = SimpleNamespace(hwnd=101, exists=True, visible=False, app_exit_event=threading.Event(),
                             capture_target_signature=signature(2560, 1440))
    starts = []
    size = SimpleNamespace(Width=3840, Height=2160)

    def start(method):
        if method.frame_pool is None:
            starts.append(window.capture_target_signature)
            if 1 < len(starts) <= getattr(window, 'fail_until', 2):
                # ok-script disposes partial objects on CreateFreeThreaded(E_INVALIDARG).
                method.close()
                return False
            method.capture_hwnd = window.hwnd
            method.capture_target_signature = window.capture_target_signature
            method.frame_pool = SimpleNamespace(Recreate=Mock(), Close=Mock())
            method.session = SimpleNamespace(Close=Mock())
            method.last_size = SimpleNamespace(Width=2560, Height=1440) if len(starts) == 1 else size
        assert method.capture_target_signature == window.capture_target_signature
        return True

    monkeypatch.setattr(cls, 'start_or_stop', start)
    monkeypatch.setattr(capture_compat, '_window_shown', lambda hwnd: hwnd == 101)
    capture_compat.install_wgc_close_outside_lock()
    capture_compat.install_executor_frozen_capture_guard()
    method = cls(window)
    executor = object.__new__(TaskExecutor)
    executor.device_manager = SimpleNamespace(
        capture_method=method, interaction=SimpleNamespace(should_capture=lambda: True),
        get_preferred_device=lambda: {'device': 'windows', 'real_hwnd': 101},
        get_preferred_capture=lambda: 'WGC', windows_capture_config={'capture_method': ['WGC', 'BitBlt']})
    executor.exit_event = window.app_exit_event
    executor.scene = executor.blur_overlay_processor = executor.current_task = None
    executor.paused = False
    executor.sleep = Mock(side_effect=AssertionError('unexpected wait for a frame'))
    executor._frame = object()
    fresh = np.full((32, 48, 3), 123, np.uint8)
    method._do_get_frame = lambda: fresh if method.start_or_stop() else None
    window.capture_target_signature = signature(3840, 2160)
    return method, size, executor, starts, fresh


@pytest.mark.parametrize('window_first', [True, False])
def test_same_window_resize_reuses_session_and_replaces_texture(resize, window_first):
    method, size, executor, starts, fresh = resize
    pool, session = method.frame_pool, method.session
    texture = method.cputex = SimpleNamespace(Release=Mock())
    if window_first:
        assert method.start_or_stop()
    method.reset_framepool(size)
    assert executor.next_frame(time_out=1) is fresh
    assert len(starts) == 1
    session.Close.assert_not_called()
    pool.Close.assert_not_called()
    pool.Recreate.assert_called_once()
    assert pool.Recreate.call_args.args[-1] is size
    texture.Release.assert_called_once()
    assert method.last_size is size and method.cputex is None
    assert method.capture_target_signature == signature(3840, 2160)


def test_zero_content_size_during_resize_waits_for_real_dimensions(resize):
    method, size, executor, starts, fresh = resize
    pool = method.frame_pool
    method.reset_framepool(SimpleNamespace(Width=0, Height=0))
    assert not method.start_or_stop()
    pool.Recreate.assert_not_called()
    method.reset_framepool(size)
    assert executor.next_frame(time_out=1) is fresh
    assert len(starts) == 1 and method.frame_pool is pool
    pool.Recreate.assert_called_once()


def test_failed_restart_can_retry_again_within_the_same_frame_request(resize):
    method, size, executor, starts, fresh = resize
    method.hwnd_window.fail_until = 3
    method.reset_framepool(size, reset_device=True)
    executor.sleep = Mock(side_effect=[None, None, AssertionError('retry was lost')])
    assert executor.next_frame(time_out=12) is fresh
    assert len(starts) == 4 and executor.sleep.call_count == 2


def test_status_probe_does_not_reconnect_outside_frame_request(resize):
    method, size, executor, starts, fresh = resize
    method.reset_framepool(size, reset_device=True)
    assert method.get_frame() is None
    assert not executor.can_capture() and len(starts) == 2
    assert executor.next_frame(time_out=1) is fresh


@pytest.mark.parametrize('device_lost', [False, True])
def test_executor_reconnects_after_failed_rebuild(resize, device_lost):
    method, size, executor, starts, fresh = resize
    old_pool = method.frame_pool
    old_pool.Recreate.side_effect = OSError('RPC_E_WRONG_THREAD')
    method.reset_framepool(size, reset_device=device_lost)

    def wait_once(_seconds):
        assert not method.connected() and executor._frame is None
        assert len(starts) == 2
        executor.sleep = Mock(side_effect=AssertionError('executor skipped the reconnect'))

    executor.sleep = wait_once
    assert executor.next_frame(time_out=3) is fresh
    assert len(starts) == 3 and method.connected()
    assert old_pool.Recreate.call_count == (0 if device_lost else 1)
    assert method.capture_hwnd == 101


@pytest.mark.parametrize('reason', ['switched', 'minimized', 'closed', 'exiting', 'backend', 'missing'])
def test_abandoned_rebuild_cannot_reopen_window(resize, monkeypatch, reason):
    method, size, executor, starts, _ = resize
    method.reset_framepool(size, reset_device=True)
    assert method.get_frame() is None
    if reason == 'switched':
        executor.device_manager.get_preferred_device = lambda: {'device': 'windows', 'real_hwnd': 102}
    elif reason == 'minimized':
        monkeypatch.setattr(capture_compat, '_window_shown', lambda hwnd: False)
    elif reason == 'closed':
        method.close()
    elif reason == 'exiting':
        method.exit_event = threading.Event()
        method.exit_event.set()
    elif reason == 'backend':
        executor.device_manager.get_preferred_capture = lambda: 'BitBlt'
    elif reason == 'missing':
        method.hwnd_window.exists = False
    executor.sleep = Mock(side_effect=InterruptedError('end probe'))
    with pytest.raises(InterruptedError, match='end probe'):
        executor.next_frame(time_out=1)
    assert len(starts) == 2


def test_capture_timeout_ends_both_battle_and_parent_without_replaying_nodes(monkeypatch):
    from ok import og
    from onedragon.base.operation.operation import Operation
    from src.globals import Globals

    def make_op(name):
        op = Operation.__new__(Operation)
        op.op_name = op.display_name = name
        op.timeout_seconds = -1
        op.operation_start_time = time.time()
        op.pause_total_time = 0
        op.ctx = SimpleNamespace(run_context=SimpleNamespace(is_context_stop=False, is_context_pause=False))
        op._init_before_execute = lambda: None
        op._after_round_wait = lambda **kwargs: None
        op._emit_debug_timeline = Mock()
        op.after_operation_done = Mock()
        op._current_node = op._previous_node = None
        op._emit_debug_round_perf = op._log_failure_screen = Mock()
        op.node_retry_times = 0
        op.node_max_retry_times = 3
        op.last_screenshot = None
        return op

    executor = SimpleNamespace(next_frame=Mock(return_value=None))
    monkeypatch.setattr(og, 'executor', executor)
    source = Globals.__new__(Globals)
    source._context = SimpleNamespace(auto_battle_context=SimpleNamespace(stop_auto_battle=Mock()),
                                      controller=SimpleNamespace(cancel_inputs=Mock()))
    battle, app = make_op('锋御演练'), make_op('体力刷本')
    battle._execute_one_round = Mock(side_effect=source._frame_provider)
    app._execute_one_round = Mock(side_effect=lambda: app.round_by_op_result(battle.execute()))
    result = app.execute()
    assert not result.success and '游戏画面' in result.status
    executor.next_frame.assert_called_once_with(time_out=12)
    source._context.auto_battle_context.stop_auto_battle.assert_called_once()
    source._context.controller.cancel_inputs.assert_called_once()
    battle._execute_one_round.assert_called_once()
    app._execute_one_round.assert_called_once()
    battle.after_operation_done.assert_called_once()
    app.after_operation_done.assert_called_once()
