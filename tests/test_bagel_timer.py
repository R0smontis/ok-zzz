"""离线验证撤离计时。偏移图由归档 HUD 构造，不作为录像原帧。"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from zzz_od.application.bagel.vision import timer


def test_timer_shifted_left_after_16_10_correction():
    ctx = SimpleNamespace(controller=SimpleNamespace(frame_geometry={'source': [1152, 720]}))
    screenshot = cv2.imread(str(Path(__file__).parent / 'fixtures/bagel/p1-run-hud.png'))
    assert timer.read_remaining_seconds(ctx, screenshot) == 24 * 60 + 46
    shifted = np.roll(screenshot, -6, axis=1)
    assert timer.read_remaining_seconds(ctx, shifted) == 24 * 60 + 46
    # 冒号与小数点须同时存在。
    shifted[48:96, 1645:1658] = 0
    assert timer.read_remaining_seconds(ctx, shifted) is None


@pytest.mark.parametrize('seconds', [1501, 601, 431, 430, 429, None])
def test_one_late_read_must_not_postpone_handoff(monkeypatch, seconds):
    budget = timer.ExtractionBudget(300, 120)
    monkeypatch.setattr(timer, 'read_remaining_seconds', Mock(side_effect=[430, seconds]))
    budget.observe(None, None, 10)
    assert budget.decision(10, 1) == 'skip'
    budget.observe(None, None, 15)
    assert budget.decision(15, 1) == 'skip'
    assert budget.decision(20, 0) == 'exit'


@pytest.mark.parametrize('seconds', [None, 870, 421, 432])
def test_inconsistent_or_missing_second_read_does_not_extend(monkeypatch, seconds):
    budget = timer.ExtractionBudget(300, 120)
    monkeypatch.setattr(timer, 'read_remaining_seconds', Mock(side_effect=[432, 431, seconds]))
    for now in (10, 15, 20):
        budget.observe(None, None, now)
    assert budget.decision(22, 0) == 'exit'


def test_missing_first_read_has_finite_grace_period(monkeypatch):
    budget = timer.ExtractionBudget(300, 120)
    reads = Mock(return_value=None)
    monkeypatch.setattr(timer, 'read_remaining_seconds', reads)
    for now in (10, 10.1, 11, 39):
        budget.observe(None, None, now)
        assert budget.decision(now, 1) is None
    assert reads.call_count == 3
    budget.observe(None, None, 40)
    assert budget.decision(40, 1) == 'exit'


def test_first_read_clears_grace_timer_but_later_missing_frames_still_count_down(monkeypatch):
    budget = timer.ExtractionBudget(300, 120)
    monkeypatch.setattr(timer, 'read_remaining_seconds', Mock(side_effect=[None, 480, None]))
    for now in (10, 37, 67):
        budget.observe(None, None, now)
        assert budget.decision(now, 1) is None
    assert budget.decision(77, 1) == 'skip'
    assert budget.decision(97, 0) == 'exit'


def test_shorter_timer_takes_effect_immediately(monkeypatch):
    budget = timer.ExtractionBudget(300, 120)
    monkeypatch.setattr(timer, 'read_remaining_seconds', Mock(side_effect=[1200, 420]))
    budget.observe(None, None, 10)
    budget.observe(None, None, 15)
    assert budget.decision(15, 0) == 'exit'


@pytest.mark.parametrize('now', [float('inf'), float('nan'), float('-inf')])
def test_invalid_clock_does_not_poison_next_read(monkeypatch, now):
    budget = timer.ExtractionBudget(300, 120)
    reads = Mock(return_value=480)
    monkeypatch.setattr(timer, 'read_remaining_seconds', reads)
    budget.observe(None, None, now)
    assert budget.decision(now, 0) == 'exit'
    reads.assert_not_called()
    budget.observe(None, None, 10)
    assert budget.decision(10, 0) is None
    assert budget.decision(70, 0) == 'exit'
