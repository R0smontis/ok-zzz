"""Targeted regression tests for concurrency, stability, and performance fixes."""
from __future__ import annotations

from collections import deque
import logging
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.conditional_operation.operation_executor import OperationExecutor
from onedragon.base.conditional_operation.state_record_service import StateRecordService
from onedragon.base.conditional_operation.state_recorder import StateRecord
from onedragon.base.controller.pc_button.virtual_gamepad_controller import VirtualGamepadController
from onedragon.base.cv_process.cv_pipeline import CvPipelineContext
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.template_loader import TemplateLoader
from onedragon.utils import cv2_utils, gpu_executor
from onedragon.yolo import onnx_utils
from src.live.service import LiveDebugService
from zzz_od.auto_battle.agent_state import agent_state_checker
from zzz_od.auto_battle.auto_battle_agent_context import AutoBattleAgentContext, CheckAgentState
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.auto_battle_dodge_context import AudioRecorder, AutoBattleDodgeContext
from zzz_od.auto_battle.battle_presence import align_combat_hud, find_enemy_direction_arrow


def test_live_debug_service_cancel_does_not_deadlock_with_live_log(tmp_path):
    """LiveDebugService.cancel must release outside self.lock to avoid AB-BA with LiveLog.lock."""
    release_called = threading.Event()
    log_done = threading.Event()
    logger = logging.getLogger('test.live.deadlock')
    logger.setLevel(logging.INFO)

    class Adapter:
        actions = ()
        PAD_BUTTONS = ()
        def release(self, reason='manual'):
            release_called.set()
            logger.info('releasing during cancel: %s', reason)
            return {'released': True}

    svc = LiveDebugService(Adapter(), tmp_path)
    logger.addHandler(svc.log_handler)

    errors = []
    def log_hammer():
        try:
            for i in range(50):
                logger.info('msg %d', i)
                svc.event('heartbeat', idx=i)
        except Exception as exc:
            errors.append(exc)
        finally:
            log_done.set()

    t = threading.Thread(target=log_hammer)
    t.start()
    try:
        for i in range(20):
            key = f'job-{i}'
            with svc.lock:
                svc.owned = True
                svc.jobs[key] = {'id': key, 'state': 'running'}
            svc.cancel(key)
    finally:
        t.join(timeout=2.0)
        logger.removeHandler(svc.log_handler)

    assert release_called.is_set()
    assert log_done.is_set()
    assert not errors


def test_operation_executor_no_nested_pool_deadlock_and_empty_resets_running():
    """Saturating runner pool must not deadlock child tasks; empty op_list resets running."""
    empty_exec = OperationExecutor([], trigger_time=0.0)
    assert empty_exec.run_async().result(timeout=2.0) is True
    assert empty_exec.running is False

    ran = []
    lock = threading.Lock()

    class FastOp(AtomicOp):
        def __init__(self, idx: int):
            super().__init__(op_name=f'op-{idx}')
            self.idx = idx
        def execute(self):
            time.sleep(0.01)
            with lock:
                ran.append(self.idx)

    executors = [OperationExecutor([FastOp(i)], trigger_time=float(i)) for i in range(8)]
    futures = [ex.run_async() for ex in executors]
    results = [f.result(timeout=3.0) for f in futures]
    assert all(results)
    assert sorted(ran) == list(range(8))
    assert all(not ex.running for ex in executors)


def test_state_record_service_skips_stopped_operators_and_is_thread_safe():
    class ConcreteStateService(StateRecordService):
        def get_state_recorder(self, state_name: str):
            return None

    svc = ConcreteStateService()
    live_events = []
    dead_events = []
    done_s2 = threading.Event()

    class DummyOp:
        def __init__(self, running: bool, sink: list, done_event: threading.Event | None = None):
            self.is_running = running
            self._sink = sink
            self._done = done_event
        def update_state(self, record):
            self._sink.append(record.state_name)
        def batch_update_states(self, records):
            self._sink.extend(r.state_name for r in records)
            if self._done is not None and any(r.state_name == 's2' for r in records):
                self._done.set()

    live_op = DummyOp(True, live_events, done_s2)
    dead_op = DummyOp(False, dead_events)
    svc.register_operator(live_op)
    svc.register_operator(dead_op)

    svc.update_state(StateRecord('s1', 1.0))
    svc.batch_update_states([StateRecord('s2', 2.0)])
    assert done_s2.wait(timeout=2.0)
    assert set(live_events) == {'s1', 's2'}
    assert dead_events == []

    # Concurrent register/unregister during updates must not raise RuntimeError.
    errors = []
    stop = threading.Event()
    def mutator():
        try:
            while not stop.is_set():
                op = DummyOp(True, [])
                svc.register_operator(op)
                svc.unregister_operator(op)
        except Exception as exc:
            errors.append(exc)

    t = threading.Thread(target=mutator)
    t.start()
    try:
        for i in range(100):
            svc.update_state(StateRecord(f'e{i}', float(i)))
    finally:
        stop.set()
        t.join(timeout=2.0)
    assert not errors


def test_virtual_gamepad_controller_thread_safe_close_and_turn_right_stick():
    class FakePad:
        def __init__(self):
            self.updates = 0
            self.stick_calls = []
            self.buttons = []
        def press_button(self, b):
            self.buttons.append(('down', b))
        def release_button(self, b):
            self.buttons.append(('up', b))
        def right_joystick_float(self, x, y):
            self.stick_calls.append((x, y))
        def update(self):
            self.updates += 1
        def reset(self):
            pass

    class DummyGamepad(VirtualGamepadController):
        def __init__(self):
            super().__init__()
            self.pad = FakePad()
            self.key_press_time = 0.005
            self._register_button('a', 1)

    gp = DummyGamepad()
    pad = gp.pad
    gp.turn_right_stick(1.0, 0.0, 0.01)
    assert pad.stick_calls == [(1.0, 0.0), (0, 0)]
    assert pad.updates >= 2

    # Concurrent tap / turn_right_stick while close() runs must never raise AttributeError.
    errors = []
    def worker():
        try:
            for _ in range(30):
                gp.tap('a')
                gp.turn_right_stick(-1.0, 0.0, 0.001)
        except Exception as exc:
            errors.append(exc)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.005)
    gp.close()
    t.join(timeout=2.0)
    assert gp.pad is None
    assert not errors


def test_agent_state_checker_empty_pixels_warns_and_returns_invalid():
    # Foreground gray with split_color_range removing all pixels -> total_cnt == 0
    template = SimpleNamespace(
        get_template_rect_by_point=lambda: SimpleNamespace(x1=0, y1=0, x2=10, y2=2),
        mask=np.zeros((2, 10), dtype=np.uint8),
        raw=np.zeros((2, 10, 3), dtype=np.uint8),
    )
    ctx = SimpleNamespace(template_loader=SimpleNamespace(get_template=lambda *_: template))
    screen = np.zeros((20, 20, 3), dtype=np.uint8)
    gray_def = SimpleNamespace(
        template_id='t',
        lower_color=0,
        upper_color=255,
        split_color_range=[0, 255],
        max_length=100,
    )
    with pytest.warns(RuntimeWarning):
        assert agent_state_checker.check_length_by_foreground_gray(ctx, screen, gray_def) == -1

    # Foreground color with zero-width crop -> total_cnt == 0
    empty_template = SimpleNamespace(
        get_template_rect_by_point=lambda: SimpleNamespace(x1=0, y1=0, x2=0, y2=2),
        mask=np.zeros((2, 0), dtype=np.uint8),
        raw=np.zeros((2, 0, 3), dtype=np.uint8),
    )
    ctx_empty = SimpleNamespace(template_loader=SimpleNamespace(get_template=lambda *_: empty_template))
    color_def = SimpleNamespace(
        template_id='t',
        hsv_color=None,
        hsv_color_diff=None,
        lower_color=(0, 0, 0),
        upper_color=(255, 255, 255),
        max_length=100,
    )
    with pytest.warns(RuntimeWarning):
        assert agent_state_checker.check_length_by_foreground_color(ctx_empty, screen, color_def) == -1


def test_check_agent_states_aligned_preserves_slot_alignment_on_partial_failure():
    """Missing/failing state check on slot 0 must not shift slot 1's state into slot 0."""
    state_a = SimpleNamespace(state_name='能量A')
    state_b = SimpleNamespace(state_name='能量B')
    rec_b = StateRecord('能量B', 1.0, 75)

    ctx = AutoBattleAgentContext.__new__(AutoBattleAgentContext)
    def fake_check(screen, ts, item):
        if item.state is state_a:
            raise RuntimeError('slot 0 broken')
        return rec_b
    ctx._check_agent_state = fake_check

    screen = np.zeros((10, 10, 3), dtype=np.uint8)
    results = ctx._check_agent_states_aligned(
        screen, 1.0, [CheckAgentState(state_a), CheckAgentState(state_b)]
    )
    assert results == [None, rec_b]


def test_auto_battle_context_init_auto_op_cleans_up_on_failure(monkeypatch):
    ctx = SimpleNamespace(
        battle_assistant_config=SimpleNamespace(auto_battle_config='missing_cfg', use_merged_file=False),
        controller=SimpleNamespace(game_win=SimpleNamespace()),
        project_config=SimpleNamespace(),
    )
    bc = AutoBattleContext.__new__(AutoBattleContext)
    bc.ctx = ctx
    disposed = []
    old_op = SimpleNamespace(dispose=lambda: disposed.append('old'))
    bc.auto_op = old_op
    bc._op_cache = {}
    bc.custom_state_operators = []
    bc._active_auto_op_name = 'old'
    bc._active_auto_op_sub_dir = 'auto_battle'
    bc._active_auto_op_mtime = 1.0
    bc._get_auto_op_mtime = lambda *_: None

    class FailingOp:
        def __init__(self, *args, **kwargs):
            pass
        def init_before_running(self):
            raise RuntimeError('boom')
        def dispose(self):
            disposed.append('candidate')

    monkeypatch.setattr('zzz_od.auto_battle.auto_battle_context.AutoBattleOperator', FailingOp)
    with pytest.raises(RuntimeError, match='boom'):
        bc.init_auto_op('missing_cfg', 'auto_battle')
    assert bc.auto_op is None
    assert set(disposed) == {'old', 'candidate'}


def test_ocr_service_clear_cache_clears_lru_deque():
    svc = OcrService.__new__(OcrService)
    svc._cache_lock = threading.RLock()
    svc._cache = {1: 'a', 2: 'b'}
    svc._cache_list = deque([1, 2])
    svc.clear_cache()
    assert svc._cache == {}
    assert len(svc._cache_list) == 0


def test_audio_recorder_ring_buffer_wraparound_and_silence_skip():
    rec = AudioRecorder()
    rec._ring = np.zeros(10, dtype=np.float64)
    rec._ring_pos = 0
    rec._write_seq = 0

    rec._append_chunk(np.array([[1.0, 2.0, 3.0, 4.0]]))
    seq1, snap1 = rec.get_audio_snapshot()
    assert snap1.tolist() == [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    assert rec.get_audio_snapshot(last_seq=seq1) == (seq1, None)

    rec._append_chunk(np.array([5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0]))
    seq2, snap2 = rec.get_audio_snapshot(last_seq=seq1)
    assert seq2 > seq1
    assert snap2.tolist() == [3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0]
    assert rec.latest_audio.tolist() == snap2.tolist()

    # Exact silence skip in AutoBattleDodgeContext.check_dodge_audio
    dodge = AutoBattleDodgeContext.__new__(AutoBattleDodgeContext)
    dodge._check_audio_lock = threading.Lock()
    dodge._last_check_audio_time = 0.0
    dodge._check_audio_interval = [0.0, 0.0]
    dodge._audio_recorder = AudioRecorder()
    dodge._audio_recorder.running = True
    dodge._audio_recorder._ring = np.zeros(100, dtype=np.float64)
    dodge._audio_recorder._write_seq = 1
    dodge._last_audio_seq = None
    dodge._audio_template = np.ones(10, dtype=np.float64)
    dodge._audio_template_scaled = np.ones(10, dtype=np.float64)
    dodge.check_dodge_audio_threshold = 0.05
    dodge.ensure_audio_template_loaded = lambda: dodge._audio_template
    assert dodge.check_dodge_audio(1.0) is False
    assert dodge._last_audio_seq == 1

@pytest.mark.parametrize('dtype', [np.uint8, np.float32])
def test_gray_mask_strict_thresholds_on_cropped_rgb(dtype):
    frame = np.zeros((3, 8, 3), dtype=dtype)
    # Each pair straddles the dark, light or channel spread threshold.
    frame[1, 1:7] = [(54, 0, 0), (55, 0, 0), (255, 201, 255), (255, 200, 255),
                     (100, 100, 119), (100, 100, 120)]
    rect = Rect(1, 1, 7, 2)
    assert cv2_utils.is_in_gray_mask(frame, rect, percent_rate=.49)
    assert not cv2_utils.is_in_gray_mask(frame, rect, percent_rate=.5)


def test_cv2_utils_and_onnx_utils_bit_exact_parity():
    rng = np.random.default_rng(42)

    # connection_erase parity vs reference loop
    mask = np.zeros((120, 160), dtype=np.uint8)
    mask[5:10, 5:10] = 255      # area 25 (kept)
    mask[30:33, 30:33] = 255    # area 9 (erased if threshold=10)
    mask[60:80, 60:80] = 255    # area 400 (kept)
    got = cv2_utils.connection_erase(mask, 10)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    expected = np.zeros_like(mask)
    for i in range(1, num_labels):
        if stats[i, cv2.CC_STAT_AREA] >= 10:
            expected[labels == i] = 255
    assert np.array_equal(got, expected)

    # is_in_gray_mask parity vs original 3D channel formula
    for low, high in ((0, 40), (210, 255), (80, 140), (0, 255)):
        img = rng.integers(low, high, size=(80, 100, 3), dtype=np.uint8)
        got_gray = cv2_utils.is_in_gray_mask(img, threshold=55, rgb_diff_threshold=20, percent_rate=0.9)
        cond1 = np.all(img < 55, axis=-1) | np.all(img > 200, axis=-1)
        cond2 = (img.max(axis=-1) - img.min(axis=-1)) < 20
        expected_gray = bool(np.sum(cond1 | cond2) / (80 * 100) > 0.9)
        assert got_gray is expected_gray
    # scale_input_image_u parity against np.full(..., 114)
    sample = rng.integers(0, 256, size=(540, 960, 3), dtype=np.uint8)
    tensor, sh, sw = onnx_utils.scale_input_image_u(sample, 640, 640)
    ref_img = np.full((640, 640, 3), fill_value=114, dtype=np.uint8)
    ref_img[:sh, :sw, :] = cv2.resize(sample, (sw, sh), interpolation=cv2.INTER_LINEAR)
    ref_tensor = (ref_img.transpose(2, 0, 1).astype(np.float32) / np.float32(255))[None, ...]
    assert np.array_equal(tensor, ref_tensor)


def test_battle_presence_peripheral_bands_and_align_subset():
    # Synthetic red arrow on right band is detected; center red triangle is ignored.
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    center_pts = np.array([[950, 530], [950, 554], [974, 542]], dtype=np.int32)
    cv2.fillPoly(screen, [center_pts], (245, 25, 25))  # Center (ignored)
    assert find_enemy_direction_arrow(screen) is None

    # Place outward-pointing red triangle in right band (x ~ 1810, y ~ 502)
    pts = np.array([[1810, 490], [1810, 514], [1834, 502]], dtype=np.int32)
    cv2.fillPoly(screen, [pts], (245, 25, 25))
    found = find_enemy_direction_arrow(screen)
    assert found is not None
    assert found['rect'][0] >= 1760

    # align_combat_hud single-region subset matches bottom-right slice of full align
    ultrawide_stretched = (np.arange(1080 * 1920 * 3, dtype=np.uint32).reshape(1080, 1920, 3) % 255).astype(np.uint8)
    full = align_combat_hud(ultrawide_stretched, (2560, 1080))
    br_only = align_combat_hud(
        ultrawide_stretched, (2560, 1080), regions=((1340, 755, 580, 325, 1919, 1079),)
    )
    assert np.array_equal(full[755:1080, 1340:1920], br_only[755:1080, 1340:1920])


def test_cv_pipeline_context_skips_copy_when_not_debug():
    img = np.zeros((64, 64, 3), dtype=np.uint8)
    ctx_prod = CvPipelineContext(img, debug_mode=False)
    assert ctx_prod.display_image is img
    ctx_dbg = CvPipelineContext(img, debug_mode=True)
    assert ctx_dbg.display_image is not img


def test_gpu_executor_caches_session_providers():
    calls = 0
    class FakeSession:
        def get_providers(self):
            nonlocal calls
            calls += 1
            return ['DmlExecutionProvider', 'CPUExecutionProvider']

    s = FakeSession()
    assert gpu_executor.should_serialize_session(s) is True
    assert gpu_executor.should_serialize_session(s) is True
    assert calls == 1


def test_template_loader_negative_cache_and_missing_mask_safety(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import onedragon.base.screen.template_loader as source

    now = [100.0]
    monkeypatch.setattr(source.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(source, 'get_template_dir_path', lambda *_: str(tmp_path / 'missing'))
    exists = Mock(return_value=False)
    stat = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(source, 'is_template_existed', exists)
    loader = TemplateLoader()
    with monkeypatch.context() as probes:
        probes.setattr(source.os, 'stat', stat)
        assert loader.get_template('nonexistent_dir_xyz', 'nonexistent_id_xyz') is None
        assert 'nonexistent_dir_xyz:nonexistent_id_xyz' in loader._missing
        initial_stats = stat.call_count
        for offset in (0.0, .25, .99):
            now[0] = 100.0 + offset
            assert loader.get_template('nonexistent_dir_xyz', 'nonexistent_id_xyz') is None
            assert loader.get_template_mask('nonexistent_dir_xyz', 'nonexistent_id_xyz') is None
            assert loader.load_template('nonexistent_dir_xyz', 'nonexistent_id_xyz') is None
        assert stat.call_count == initial_stats
        exists.assert_called_once()



def test_template_loader_negative_cache_rechecks_after_template_directory_appears(tmp_path, monkeypatch):
    import onedragon.base.screen.template_loader as source

    exists = [False]
    checks = []
    now = [100.0]
    monkeypatch.setattr(source.time, 'monotonic', lambda: now[0])
    template_dir = tmp_path / 'sub' / 'template'
    monkeypatch.setattr(source, 'get_template_dir_path', lambda *_: str(template_dir))
    monkeypatch.setattr(source, 'is_template_existed',
                        lambda *args, **kwargs: checks.append(args) or exists[0])
    monkeypatch.setattr(source, 'TemplateInfo', lambda *_args, **_kwargs: SimpleNamespace(mask='mask'))

    loader = source.TemplateLoader()
    assert loader.get_template_mask('sub', 'template') is None
    assert loader.get_template_mask('sub', 'template') is None
    assert len(checks) == 1

    template_dir.parent.mkdir()
    exists[0] = True
    assert loader.get_template_mask('sub', 'template') is None
    assert len(checks) == 1
    now[0] += source._MISSING_RECHECK_SECONDS
    assert loader.get_template_mask('sub', 'template') == 'mask'
    assert len(checks) == 2

def test_suibian_craft_step_resets_counters_across_multiple_idle_stations(monkeypatch):
    from src.navigation import suibian

    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    rows = [
        SimpleNamespace(data='制造坊', center=Point(1450, 505)),
        SimpleNamespace(data='开物', center=Point(120, 515)),
        SimpleNamespace(data='售卖', center=Point(1760, 515)),
        SimpleNamespace(data='开工', center=Point(500, 950)),
        SimpleNamespace(data='开工', center=Point(900, 950)),
    ]
    monkeypatch.setattr(suibian, 'ocr_rows', lambda op, s: rows)
    monkeypatch.setattr(suibian, 'slot_focused', lambda s, r: r is rows[3])
    pressed = []
    monkeypatch.setattr(suibian, 'pad', lambda ctx, btn: pressed.append(btn))

    op = SimpleNamespace(
        ctx=SimpleNamespace(),
        _craft_tried=2,
        _slot_moves=5,
        _craft_starts=1,
        _good_moves=4,
        _craft_last_idle=3,  # Dropped from 3 -> 2 idle stations
        round_wait=lambda msg, wait=0.0: SimpleNamespace(is_success=False, msg=msg),
        round_success=lambda msg: SimpleNamespace(is_success=True, msg=msg),
        round_fail=lambda msg: SimpleNamespace(is_success=False, msg=msg),
    )
    res = suibian.craft_step(op, screen)
    assert res.is_success is False
    assert op._craft_last_idle == 2
    assert op._slot_moves == 0
    assert op._good_moves == 0
    assert op._craft_starts == 0
    assert op._craft_tried == 1
    assert pressed == ['a']


def test_bagel_input_worker_shutdown_stops_backward(monkeypatch):
    from zzz_od.application.bagel.route import input_worker
    from zzz_od.application.bagel.route.input_worker import BagelInputWorker

    events = []
    ctx = Mock()
    ctx.controller.move_w = lambda **kw: None
    ctx.controller.move_s = lambda press=False, release=False: events.append('down' if press else 'up')
    ctx.controller.move_a = lambda **kw: None
    ctx.controller.move_d = lambda **kw: None
    ctx.controller.interact = lambda **kw: None
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)

    w = BagelInputWorker(ctx)
    w.hold_backward()
    deadline = time.time() + 1.0
    while 'down' not in events and time.time() < deadline:
        time.sleep(0.002)
    assert 'down' in events
    w.shutdown()
    assert events[-1] == 'up'
    assert not w._backward_thread.is_alive()
    assert not w._forward_thread.is_alive()


def test_ocr_color_filter_rejects_inverted_bounds():
    service = OcrService(Mock())
    image = np.zeros((8, 8, 3), dtype=np.uint8)

    with pytest.raises(ValueError, match='下界不能高于上界'):
        service._apply_color_filter(image, [[2, 0, 0], [1, 255, 255]])


def test_ocr_cache_snapshots_mutable_color_range():
    matcher = Mock()
    matcher.ocr.side_effect = lambda image, *_: ['visible'] if np.any(image) else []
    service = OcrService(matcher)
    image = np.full((8, 8, 3), 10, dtype=np.uint8)
    color_range = [[0, 0, 0], [20, 20, 20]]

    assert service.get_ocr_result_list(image, color_range=color_range) == ['visible']
    color_range[1][0] = 5
    assert service.get_ocr_result_list(image, color_range=color_range) == []
    assert matcher.ocr.call_count == 2


@pytest.mark.parametrize('thresholds', [(.5, .9), (.9, .5)])
def test_ocr_threshold_does_not_depend_on_earlier_call_on_same_frame(thresholds):
    library = Mock()
    library.ocr.return_value = [[[[[1, 1], [6, 1], [6, 5], [1, 5]], ('确认', .75)]]]
    service = OcrService(OkOcrMatcher(lambda: library))
    frame = np.zeros((10, 10, 3), np.uint8)
    for threshold in thresholds:
        words = service.get_ocr_result_map(frame, threshold=threshold)
        assert set(words) == ({'确认'} if threshold == .5 else set())


def test_ocr_full_frame_is_reused_for_different_post_filters():
    matcher = Mock(debug_trace_bus=None)
    matcher.ocr.return_value = [OcrMatchResult(.9, i * 4, 0, 3, 4, data=text)
                                for i, text in enumerate(('每日', '免费'))]
    service = OcrService(matcher)
    frame = np.zeros((10, 12, 3), np.uint8)
    assert set(service.get_ocr_result_map(frame)) == {'每日', '免费'}
    assert set(service.get_ocr_result_map(frame, rect=Rect(4, 0, 10, 6), crop_first=False)) == {'免费'}
    assert set(service.get_ocr_result_map(frame, rect=Rect(0, 0, 4, 6), crop_first=False)) == {'每日'}
    assert matcher.ocr.call_count == 1


def test_moving_crop_on_same_frame_does_not_reuse_old_ocr_coordinates():
    matcher = Mock(debug_trace_bus=None)
    matcher.ocr.side_effect = lambda image, *_: [OcrMatchResult(.9, 0, 0, 2, 2, data=str(image[0, 0, 0]))]
    service = OcrService(matcher)
    frame = np.zeros((4, 8, 3), np.uint8)
    frame[:, 4:] = 5
    rect = Rect(0, 0, 4, 4)
    for x, text in ((0, '0'), (4, '5'), (0, '0')):
        rect.add_offset(Point(x - rect.x1, 0))
        row, = service.get_ocr_result_list(frame, rect=rect)
        assert (row.x, row.data) == (x, text)
    assert service.get_ocr_result_list(frame, rect=Rect(8, 0, 9, 4),
                                       color_range=[[0, 0, 0], [255, 255, 255]]) == []
    assert matcher.ocr.call_count == 2


def test_template_loader_negative_cache_is_published_after_metadata(monkeypatch, tmp_path):
    import onedragon.base.screen.template_loader as source

    monkeypatch.setattr(source, 'get_template_dir_path', lambda *_: str(tmp_path / 'missing'))
    monkeypatch.setattr(source, 'is_template_existed', lambda *_args, **_kwargs: False)
    loader = TemplateLoader()
    signature = loader._missing_directory_signature
    signature_entered = threading.Event()
    continue_first = threading.Event()

    def delayed_signature(sub_dir, template_id):
        result = signature(sub_dir, template_id)
        if threading.current_thread().name == 'template-cache-first':
            signature_entered.set()
            assert continue_first.wait(2)
        return result

    loader._missing_directory_signature = delayed_signature
    errors = []
    results = []

    def load():
        try:
            results.append(loader.get_template('category', 'missing'))
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=load, name='template-cache-first')
    first.start()
    try:
        assert signature_entered.wait(1)
        second = threading.Thread(target=load, name='template-cache-second')
        second.start()
        second.join(timeout=1)
        assert not second.is_alive()
    finally:
        continue_first.set()
        first.join(timeout=1)

    assert not first.is_alive()
    assert not errors
    assert results == [None, None]


def test_binary_area_with_empty_crop_returns_false_without_ocr():
    from onedragon.base.geometry.rectangle import Rect
    from onedragon.base.screen.screen_area import ScreenArea
    from onedragon.base.screen.screen_utils import FindAreaResultEnum, find_area_in_screen_binary

    ocr_service = Mock()
    ctx = SimpleNamespace(ocr_service=ocr_service)
    area = ScreenArea(text='目标', pc_rect=Rect(200, 0, 300, 100))

    assert find_area_in_screen_binary(ctx, np.zeros((100, 100, 3), dtype=np.uint8), area) == FindAreaResultEnum.FALSE
    ocr_service.get_ocr_result_list.assert_not_called()
