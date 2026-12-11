"""Concurrent popup/battle OCR must not block the sole DirectML worker."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.cv_process.cv_step import CvPipelineContext
from onedragon.base.cv_process.steps.step_ocr import CvStepOcr
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
from onedragon.base.screen.screen_area import ScreenArea
from onedragon.utils import gpu_executor
from src.runtime.recognition_queue import SingleFlightChecks
from zzz_od.auto_battle import auto_battle_context as battle_module


@pytest.mark.parametrize('kind', ['battle_end', 'distance', 'pipeline'])
def test_popup_and_battle_ocr_complete_with_queued_gpu_inference(monkeypatch, kind):
    gpu_held = threading.Event()
    release_gpu = threading.Event()
    popup_entered = threading.Event()
    release_popup = threading.Event()
    inference_queued = threading.Event()
    text = '12.5m' if kind == 'distance' else '完成'
    raw = [[[[[2, 2], [30, 2], [30, 16], [2, 16]], (text, .99)]]]
    inference_threads = []

    def infer(*args, **kwargs):
        inference_threads.append(threading.get_ident())
        return raw

    session = SimpleNamespace(get_providers=lambda: ['DmlExecutionProvider'], run=infer)

    def bounded_run_sync(function, *args, **kwargs):
        # Preserve production queue ordering, but fail instead of hanging pytest
        # when a regression restores the lock inversion.
        if gpu_executor.is_executor_thread():
            return function(*args, **kwargs)
        future = gpu_executor.submit(function, *args, **kwargs)
        inference_queued.set()
        return future.result(timeout=2)

    def recognize(image):
        if threading.current_thread().name.startswith('popup'):
            popup_entered.set()
            assert release_popup.wait(2)
        return gpu_executor.run_session(session, [], {'image': image})

    def hold_gpu():
        gpu_held.set()
        assert release_gpu.wait(2)

    matcher = OkOcrMatcher(lambda: SimpleNamespace(ocr=recognize), use_gpu=True)
    frame = np.zeros((48, 96, 3), np.uint8)
    area = ScreenArea(pc_rect=Rect(0, 0, 96, 48), text='完成')
    battle = battle_module.AutoBattleContext.__new__(battle_module.AutoBattleContext)
    battle.ctx = SimpleNamespace(
        model_config=SimpleNamespace(flash_classifier_gpu=True, ocr_use_gpu=True),
        controller=SimpleNamespace(), ocr_service=OcrService(matcher),
        screen_loader=SimpleNamespace(get_area=lambda *_: area),
        project_config=SimpleNamespace(screen_standard_width=1920))
    battle.state_record_service = Mock()
    battle.auto_op = None
    battle.auto_ultimate_enabled = True
    battle.directional_ultimate = None
    battle._blocked_buttons = set()
    battle.recognition_checks = SingleFlightChecks()
    battle._check_end_lock = threading.Lock()
    battle._check_distance_lock = threading.Lock()
    battle._last_check_end_time = battle._last_check_distance_time = 0
    battle._check_end_interval = battle._check_distance_interval = 0
    battle._check_distance_area = area
    battle.with_distance_times = battle.without_distance_times = 0
    battle.last_check_distance = -1
    battle.last_check_end_result = None
    battle.dodge_context = Mock()
    battle.agent_context = Mock()
    battle.target_context = Mock()
    battle.check_quick_assist = Mock()
    battle.check_switch_backup = Mock()

    with ThreadPoolExecutor(max_workers=1, initializer=gpu_executor._mark_executor_thread) as gpu, \
            ThreadPoolExecutor(max_workers=8) as checks, \
            ThreadPoolExecutor(max_workers=1, thread_name_prefix='popup') as popup:
        monkeypatch.setattr(gpu_executor, '_executor', gpu)
        monkeypatch.setattr(gpu_executor, 'run_sync', bounded_run_sync)
        monkeypatch.setattr(battle_module, '_battle_state_check_executor', checks)
        blocker = gpu.submit(hold_gpu)
        pending = None
        try:
            assert gpu_held.wait(1)
            popup_result = popup.submit(matcher.run_ocr, frame)
            assert popup_entered.wait(1)  # Popup now owns the actual OCR mutex.
            if kind == 'pipeline':
                context = CvPipelineContext(frame, service=SimpleNamespace(ocr=matcher), debug_mode=False)
                pending = checks.submit(CvStepOcr().execute, context)
            else:
                battle.check_battle_state(
                    frame, time.time(), attack_hud_visible=kind == 'distance',
                    chain_ui_visible=False, check_distance=kind == 'distance',
                    check_battle_end_normal_result=kind == 'battle_end')
                pending = battle.recognition_checks._pending[kind]
            release_popup.set()
            assert inference_queued.wait(1)  # Both requests precede GPU progress.
            release_gpu.set()
            assert popup_result.result(timeout=3)[text].max.data == text
            pending.result(timeout=3)
            blocker.result(timeout=1)
            if kind == 'battle_end':
                assert battle.last_check_end_result == '普通战斗-完成'
            elif kind == 'distance':
                assert battle.last_check_distance == 12.5
                assert battle.with_distance_times == 1
            else:
                assert context.is_success
                assert context.ocr_result[text].max.data == text
            assert len(inference_threads) == 2
            assert len(set(inference_threads)) == 1
        finally:
            release_popup.set()
            release_gpu.set()


def test_ok_ocr_color_conversion_does_not_hold_the_ocr_lock(monkeypatch):
    import cv2

    matcher = OkOcrMatcher(lambda: SimpleNamespace(ocr=lambda _image: [[]]))
    original = cv2.cvtColor
    conversion_lock_free = []

    def check_lock(image, code):
        acquired = matcher._lock.acquire(blocking=False)
        conversion_lock_free.append(acquired)
        if acquired:
            matcher._lock.release()
        return original(image, code)

    monkeypatch.setattr(cv2, 'cvtColor', check_lock)
    assert matcher._raw_ocr(np.zeros((8, 8, 3), dtype=np.uint8)) == []
    assert conversion_lock_free == [True]
