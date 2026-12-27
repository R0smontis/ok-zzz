"""Preview uses synthetic images only. No real window access or input."""
import base64
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from ok.device.capture_methods import bitblt_utils

from src.desktop import preview
from src.diagnostics import recorder
from src.diagnostics.incident import SensitiveCaptureGuard, sensitive_capture


@pytest.fixture
def engine(monkeypatch):
    window = SimpleNamespace(hwnd=17, width=960, height=540, window_width=980, window_height=580,
                             real_x_offset=0, real_y_offset=0, real_width=0, real_height=0,
                             capture_target_signature=(17, 960, 540))
    image = np.full((540, 960, 4), 180, dtype=np.uint8)[:, :, :3]
    method = SimpleNamespace(name='BitBlt', hwnd_window=window, get_frame=Mock(return_value=image),
                             connected=Mock(return_value=True), capture_hwnd=17)
    offscreen = Mock(return_value=np.full((540, 960, 4), 160, dtype=np.uint8))
    offscreen._zzz_offscreen = True
    cleanup = Mock()
    monkeypatch.setattr(bitblt_utils, 'capture_by_bitblt', offscreen)
    monkeypatch.setattr(bitblt_utils, 'clean_up_bitblt', cleanup)
    executor = SimpleNamespace(method=method, current_task=object(), paused=False,
                               get_all_tasks=lambda: [], next_frame=Mock(return_value=image),
                               offscreen=offscreen, cleanup=cleanup)
    monkeypatch.setattr(preview, 'og', SimpleNamespace(
        ok=SimpleNamespace(screenshot=SimpleNamespace(ui_dict={})), app=SimpleNamespace(),
        my_app=SimpleNamespace(window_hwnd=lambda: window.hwnd)))
    monkeypatch.setattr(preview, 'enable_matches', Mock())
    monkeypatch.setattr(preview, 'snapshot_matches', Mock(return_value=()))
    monkeypatch.setattr(preview, '_window_shown', lambda hwnd: bool(hwnd))
    monkeypatch.setattr(recorder, 'collector', Mock())
    monkeypatch.setattr(recorder, 'recorder', Mock())
    return executor


def decode(value):
    return cv2.imdecode(np.frombuffer(base64.b64decode(value), np.uint8), cv2.IMREAD_COLOR)


def test_active_preview_is_passive_masks_uid_and_obeys_box_toggle(engine, monkeypatch):
    # 直接覆盖 800 ms 有效期的两侧，避免把编码或进程调度耗时计入识别框年龄。
    now = [100.]
    monkeypatch.setattr(preview, 'time', SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0]))
    capture = engine.next_frame
    assert preview.thumbnail(engine, False) is None
    capture.assert_not_called()
    source = engine.next_frame()
    box = SimpleNamespace(x=80, y=110, width=150, height=170)
    entries = preview.og.ok.screenshot.ui_dict
    entries['hit'] = [[box], now[0], (255, 32, 32, 255)]
    plain = decode(preview.thumbnail(engine, False))
    assert plain.shape == (270, 480, 3)
    assert plain[-3:, -18:].max() < 15
    assert plain[55, 75].min() > 175
    preview.snapshot_matches.assert_not_called()
    preview.enable_matches.assert_called_with(0)
    now[0] += .79
    marked = decode(preview.thumbnail(engine, True))
    preview.enable_matches.assert_called_with(17)
    preview.snapshot_matches.assert_called_once_with(17)
    assert marked[55, 75, 2] > marked[55, 75, 1]
    now[0] += .02
    assert np.array_equal(decode(preview.thumbnail(engine, True)), plain)
    assert np.all(source == 180)
    engine.method.get_frame.assert_not_called()
    assert not engine.paused


def test_no_stale_images_after_login_or_window_change(engine):
    capture = engine.next_frame
    preview.thumbnail(engine, True)
    engine.next_frame()
    sensitive_capture.begin()
    try:
        assert preview.thumbnail(engine, True) is None
        engine.next_frame()
    finally:
        sensitive_capture.end()
    assert preview.thumbnail(engine, True) is None
    capture.return_value = capture.return_value.copy()
    engine.next_frame()
    assert preview.thumbnail(engine, True)


def test_sensitive_frame_cleanup_can_reenter_the_capture_guard():
    guard = SensitiveCaptureGuard()
    finished = threading.Event()

    def release_frame():
        frame = np.zeros((1, 1, 3), np.uint8)
        guard.begin()
        assert not guard.allows(frame)
        # Simulate a collection during the next allows() critical section.
        with guard._lock:
            del frame
        guard.end()
        finished.set()

    threading.Thread(target=release_frame, daemon=True).start()
    assert finished.wait(2)
    assert not guard._frames


def test_repeated_plain_thumbnail_reuses_jpeg_only_for_the_same_approved_frame(engine, monkeypatch):
    encode = Mock(wraps=cv2.imencode)
    monkeypatch.setattr(cv2, 'imencode', encode)
    preview.thumbnail(engine, False)
    engine.next_frame()
    plain = preview.thumbnail(engine, False)
    assert plain and preview.thumbnail(engine, False) == plain
    assert encode.call_count == 1
    assert preview.thumbnail(engine, True)
    assert encode.call_count == 2
    engine.next_frame()
    assert preview.thumbnail(engine, False)
    assert encode.call_count == 3
    sensitive_capture.begin()
    try:
        assert preview.thumbnail(engine, False) is None
        assert engine._desktop_preview.encoded is None
    finally:
        sensitive_capture.end()


def test_marked_thumbnail_reuses_only_unchanged_layers_on_same_frame(engine, monkeypatch):
    encode = Mock(wraps=cv2.imencode)
    monkeypatch.setattr(cv2, 'imencode', encode)
    now = 10.
    monkeypatch.setattr(preview, 'time', SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    preview.thumbnail(engine, True)
    engine.next_frame()
    color = [220, 30, 20, 255]
    box = SimpleNamespace(x=80, y=110, width=150, height=170, name='A')
    preview.og.ok.screenshot.ui_dict['hit'] = [[box], now, color]
    first = preview.thumbnail(engine, True)
    assert first and preview.thumbnail(engine, True) == first
    assert encode.call_count == 1
    box.name = 'B'
    preview.thumbnail(engine, True)
    assert encode.call_count == 2
    color[2] = 200
    changed = preview.thumbnail(engine, True)
    assert changed != first
    preview.snapshot_matches.return_value = (((.6, .2, .8, .5), 'C', (77, 255, 135)),)
    both = preview.thumbnail(engine, True)
    assert both != changed and preview.thumbnail(engine, True) == both
    assert encode.call_count == 4
    now += .9
    remaining = preview.thumbnail(engine, True)
    assert remaining != both
    preview.snapshot_matches.return_value = ()
    assert preview.thumbnail(engine, True) != remaining
    assert encode.call_count == 6
    engine.next_frame()
    assert preview.thumbnail(engine, True)
    assert encode.call_count == 7


def test_cached_marked_frame_rechecks_window_after_reading_matches(engine):
    preview.thumbnail(engine, True)
    engine.next_frame()
    assert preview.thumbnail(engine, True)

    def switch(hwnd):
        engine.method.hwnd_window.hwnd = 18
        return ()

    preview.snapshot_matches.side_effect = switch
    assert preview.thumbnail(engine, True) is None


@pytest.mark.parametrize('change', ['resize', 'hwnd', 'time', 'unselected', 'foreground', 'disconnected', 'wgc'])
def test_changed_or_unsafe_source_is_hidden(engine, change):
    if change == 'wgc':
        engine.method.name = 'Windows Graphics Capture'
    preview.thumbnail(engine, False)
    engine.next_frame()
    if change == 'resize':
        engine.method.hwnd_window.width += 1
    elif change == 'hwnd':
        engine.method.hwnd_window.hwnd += 1
    elif change == 'unselected':
        preview.og.my_app.window_hwnd = lambda: 0
    elif change == 'foreground':
        engine.method.name = 'ForegroundBitBlt'
    elif change == 'disconnected':
        engine.method.connected.return_value = False
    elif change == 'wgc':
        engine.method.capture_hwnd = 19
    else:
        cache = engine._desktop_preview
        cache.latest = (*cache.latest[:3], time.monotonic() - 5)
    assert preview.thumbnail(engine, False) is None
    assert engine._desktop_preview.latest is None


@pytest.mark.parametrize('hook', ['source', 'observe'])
def test_preview_errors_never_interrupt_capture_or_diagnostics(engine, hook):
    expected = engine.next_frame.return_value
    preview.thumbnail(engine, True)
    setattr(engine._desktop_preview, hook, Mock(side_effect=RuntimeError('device closed')))
    assert engine.next_frame() is expected
    recorder.collector.observe.assert_called_once()
    recorder.recorder.observe.assert_called_once()


def test_disconnected_source_does_not_break_polling_or_tasks(engine):
    expected = engine.next_frame.return_value
    preview.thumbnail(engine, True)
    preview.og.my_app.window_hwnd = Mock(side_effect=RuntimeError('device closed'))
    assert engine.next_frame() is expected
    assert preview.thumbnail(engine, True) is None
    preview.enable_matches.assert_called_with(0)


def test_switch_while_encoding_drops_frame_and_unscoped_boxes(engine, monkeypatch):
    preview.thumbnail(engine, True)
    engine.next_frame()
    box = SimpleNamespace(x=80, y=110, width=150, height=170)
    preview.og.ok.screenshot.ui_dict['hit'] = [[box], time.time() - .1, (255, 32, 32, 255)]
    encode = cv2.imencode

    def switch(*args):
        engine.method.hwnd_window.hwnd = 18
        return encode(*args)

    with monkeypatch.context() as scoped:
        scoped.setattr(cv2, 'imencode', switch)
        assert preview.thumbnail(engine, True) is None
    assert preview.thumbnail(engine, True) is None
    engine.next_frame()
    assert np.array_equal(decode(preview.thumbnail(engine, False)), decode(preview.thumbnail(engine, True)))


def test_stopped_idle_capture_cannot_supply_next_task(engine):
    engine.current_task = None

    def capture(*args):
        engine.current_task = object()
        return engine.offscreen.return_value

    engine.offscreen.side_effect = capture
    assert preview.thumbnail(engine, True) is None
    engine._desktop_preview.worker.join(2)
    engine.offscreen.assert_called_once()
    engine.method.get_frame.assert_not_called()
    assert engine._desktop_preview.latest is None
    assert preview.thumbnail(engine, True) is None


def test_inactive_preview_releases_reference_and_stops_observing(engine):
    preview.thumbnail(engine, False)
    engine.next_frame()
    cache = engine._desktop_preview
    assert cache.latest is not None
    cache.until = time.monotonic() - 1
    cache.expire()
    assert cache.latest is None
    engine.next_frame()
    assert cache.latest is None


@pytest.mark.parametrize('busy', ['starting', 'live', 'queued'])
def test_idle_capture_never_competes_with_tasks(engine, busy):
    engine.current_task = None
    if busy == 'starting':
        preview.og.app.start_controller = SimpleNamespace(starting=True)
    elif busy == 'live':
        engine._live_debug = SimpleNamespace(started=True)
    elif busy == 'queued':
        engine.get_all_tasks = lambda: [SimpleNamespace(enabled=True)]
    assert preview.thumbnail(engine, False) is None
    assert engine._desktop_preview.worker is None
    engine.offscreen.assert_not_called()
    engine.method.get_frame.assert_not_called()


def test_paused_capture_is_nonblocking_and_bounded(engine):
    next_frame = engine.next_frame
    engine.paused = True
    waiting = threading.Event()
    release = threading.Event()

    engine._zzz_capture_frame_lock = threading.Lock()

    def capture(*args):
        waiting.set()
        release.wait(2)
        return engine.offscreen.return_value

    engine.offscreen.side_effect = capture
    try:
        assert preview.thumbnail(engine, False) is None
        assert waiting.wait(1)
        assert preview.thumbnail(engine, False) is None
        engine.offscreen.assert_called_once()
        engine.method.get_frame.assert_not_called()
        assert engine._zzz_capture_frame_lock.acquire(blocking=False)
        engine._zzz_capture_frame_lock.release()
    finally:
        release.set()
        engine._desktop_preview.worker.join(2)
    assert decode(preview.thumbnail(engine, False)).shape == (270, 480, 3)
    engine._desktop_preview.worker.join(2)
    engine.paused = False
    assert preview.thumbnail(engine, False) is None
    next_frame.assert_not_called()
    assert not hasattr(engine, '_frame')


@pytest.mark.parametrize('offset', [True, False])
def test_idle_bitblt_owns_context_and_preserves_selected_capture(engine, offset):
    engine.current_task = None
    window = engine.method.hwnd_window
    if offset:
        window.real_x_offset, window.real_y_offset = 14, 23
        window.real_width, window.real_height = 800, 450
        engine.offscreen.return_value = np.full((450, 800, 4), 160, dtype=np.uint8)
    bounds = (800, 450, 14, 23) if offset else (960, 540, 10, 30)
    threads = []

    def capture(*args):
        threads.append(threading.current_thread())
        return engine.offscreen.return_value

    engine.offscreen.side_effect = capture
    engine.cleanup.side_effect = lambda ctx: threads.append(threading.current_thread())
    assert preview.thumbnail(engine, False) is None
    worker = engine._desktop_preview.worker
    worker.join(2)
    context = engine.offscreen.call_args.args[0]
    assert isinstance(context, bitblt_utils.BitBltCtxDummy)
    engine.offscreen.assert_called_once_with(context, 17, *bounds, True)
    engine.cleanup.assert_called_once_with(context)
    assert threads == [worker, worker]
    assert engine.method.name == 'BitBlt'
    assert engine._desktop_preview.latest[1] is engine.offscreen.return_value
    assert not hasattr(engine, '_zzz_capture_frame_lock')
    engine.method.get_frame.assert_not_called()


@pytest.mark.parametrize('failure', ['unsupported', 'error', 'empty', 'black', 'wrong_size'])
def test_unavailable_offscreen_path_waits_for_normal_frames(engine, failure):
    engine.current_task = None
    if failure == 'unsupported':
        engine.offscreen._zzz_offscreen = False
    elif failure == 'error':
        engine.offscreen.side_effect = RuntimeError('GDI failure')
    elif failure == 'empty':
        engine.offscreen.return_value = None
    elif failure == 'black':
        engine.offscreen.return_value[:, :, :3] = 0
    else:
        engine.offscreen.return_value = engine.offscreen.return_value[:-1]
    assert preview.thumbnail(engine, False) is None
    worker = engine._desktop_preview.worker
    worker.join(2)
    assert preview.thumbnail(engine, False) is None
    assert engine._desktop_preview.worker is worker
    if failure == 'unsupported':
        engine.offscreen.assert_not_called()
        engine.cleanup.assert_not_called()
    else:
        engine.cleanup.assert_called_once_with(engine.offscreen.call_args.args[0])
    engine.current_task = object()
    engine.next_frame()
    assert decode(preview.thumbnail(engine, False))[0, 0, 0] == 180
    engine.method.get_frame.assert_not_called()


@pytest.mark.parametrize('change', ['window', 'crop', 'minimized', 'login', 'expired', 'task_frame'])
def test_pending_offscreen_results_are_checked_again_after_cleanup(engine, monkeypatch, change):
    engine.current_task = None

    def cleanup(context):
        if change == 'window':
            engine.method.hwnd_window.hwnd = 18
        elif change == 'crop':
            engine.method.hwnd_window.capture_target_signature = (17, 980, 540)
        elif change == 'minimized':
            monkeypatch.setattr(preview, '_window_shown', lambda hwnd: False)
        elif change == 'login':
            sensitive_capture.begin()
            sensitive_capture.end()
        elif change == 'expired':
            engine._desktop_preview.until = 0
        else:
            engine.next_frame()

    engine.cleanup.side_effect = cleanup
    assert preview.thumbnail(engine, False) is None
    engine._desktop_preview.worker.join(2)
    engine.cleanup.assert_called_once()
    latest = engine._desktop_preview.latest
    if change == 'task_frame':
        assert latest[1] is engine.method.get_frame.return_value
    else:
        assert latest is None


def test_capture_rate_counts_only_accepted_task_frames_and_expires(engine, monkeypatch):
    now = 50.
    monkeypatch.setattr(preview, 'time', SimpleNamespace(monotonic=lambda: now, time=time.time))
    assert preview.thumbnail(engine, False) is None
    cache = engine._desktop_preview
    for i in range(21):
        now = 50 + i / 20
        engine.next_frame()
    assert cache.metrics() == dict(width=960, height=540, fps=20.)
    assert preview.thumbnail(engine, False)
    assert cache.metrics()['fps'] == 20.
    source, token = cache.session
    cache.observe(engine, source, cache.latest[1], token, idle_revision=cache._task_revision)
    assert cache.metrics()['fps'] is None
    now += preview._VIEW_TIMEOUT + .1
    cache.expire()
    assert cache.metrics() is None


@pytest.mark.parametrize('interval', [1.8, 2.5, 3.0])
def test_visible_preview_survives_slow_tasks_then_clears_stalled_source(engine, monkeypatch, interval):
    now = 50.
    monkeypatch.setattr(preview, 'time', SimpleNamespace(monotonic=lambda: now, time=time.time))
    preview.thumbnail(engine, False)
    cache = engine._desktop_preview
    for n in range(4):
        now = 50 + n * interval
        engine.next_frame()
        for i in range(1, 6):
            now = 50 + n * interval + i * interval / 5
            assert preview.thumbnail(engine, False)
            if n:
                assert cache.metrics(engine) == dict(width=960, height=540, fps=round(1 / interval, 1))
    # Continued polling must never renew the frame's timestamp.
    for _ in range(10):
        now += .4
        frame = preview.thumbnail(engine, False)
    assert frame is None and cache.metrics(engine) is None


def test_idle_capture_retries_after_a_blank_sample_and_reports_its_own_rate(engine, monkeypatch):
    now = 50.
    monkeypatch.setattr(preview, 'time', SimpleNamespace(monotonic=lambda: now, time=time.time))
    engine.current_task = None
    valid = engine.offscreen.return_value
    engine.offscreen.return_value = None
    assert preview.thumbnail(engine, False) is None
    cache = engine._desktop_preview
    cache.worker.join(2)
    engine.offscreen.return_value = valid
    for i in range(5):
        now = 52 + i * .5
        preview.thumbnail(engine, False)
        cache.worker.join(2)
    assert cache.metrics(engine) == dict(width=960, height=540, fps=None, idleFps=2.)
    engine.current_task = object()
    assert cache.metrics(engine) is None
    assert preview.thumbnail(engine, False) is None
    engine.next_frame()
    assert cache.metrics(engine) == dict(width=960, height=540, fps=None)


def test_metrics_reject_stale_window_and_sensitive_frames_before_the_next_thumbnail(engine):
    preview.thumbnail(engine, False)
    engine.next_frame()
    cache = engine._desktop_preview
    assert cache.metrics(engine)
    engine.method.hwnd_window.width += 5
    assert cache.metrics(engine) is None
    engine.method.hwnd_window.width -= 5
    sensitive_capture.begin()
    try:
        assert cache.metrics(engine) is None
    finally:
        sensitive_capture.end()
    assert cache.metrics(engine) is None


def test_switch_to_wgc_drops_old_bitblt_before_device_thread_updates(engine):
    engine.current_task = None
    engine.method.hwnd_window.device_manager = SimpleNamespace(
        windows_capture_config={'capture_method': ['WGC', 'BitBlt']}, get_preferred_capture=lambda: 'WGC')
    assert preview.thumbnail(engine, False) is None
    assert engine._desktop_preview.worker is None
    engine.offscreen.assert_not_called()


@pytest.mark.parametrize('change', ['active', 'resize', 'login', 'hidden', 'empty', 'valid'])
def test_idle_wgc_owns_a_separate_session_and_rechecks_before_publication(engine, monkeypatch, change):
    from ok.device.capture_methods import windows_graphics
    engine.current_task = None
    engine.method.name = 'Windows Graphics Capture'
    wgc = Mock(capture_hwnd=17)
    wgc.connected.return_value = True
    wgc.exit_event.wait.return_value = True
    create = Mock(return_value=wgc)
    monkeypatch.setattr(windows_graphics, 'WindowsGraphicsCaptureMethod', create)
    image = engine.method.get_frame.return_value

    def sample():
        if change == 'active':
            engine.current_task = object()
        elif change == 'resize':
            engine.method.hwnd_window.capture_target_signature = (17, 1280, 720)
        elif change == 'login':
            sensitive_capture.begin()
            sensitive_capture.end()
        elif change == 'hidden':
            engine._desktop_preview.until = 0
        elif change == 'empty':
            return None
        return image

    wgc.get_frame.side_effect = sample
    assert preview.thumbnail(engine, False) is None
    cache = engine._desktop_preview
    cache.worker.join(2)
    create.assert_called_once_with(engine.method.hwnd_window)
    wgc.get_frame.assert_called_once_with()
    wgc.close.assert_called_once_with()
    engine.offscreen.assert_not_called()
    engine.cleanup.assert_not_called()
    engine.method.get_frame.assert_not_called()
    if change == 'valid':
        assert cache.latest[1] is image and cache.latest[4]
    else:
        assert cache.latest is None
