# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_energy_barrier.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""能量屏障识别的离线回归。"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from zzz_od.application.bagel.vision.energy_barrier import (
    BARRIER_RATIO_MIN,
    BARRIER_RECT,
    barrier_ratio,
    has_energy_barrier,
)

DIRECTORY = Path(__file__).resolve().parents[1] / 'fixtures' / 'bagel' / 'energy_barrier'


def _frame(name: str) -> np.ndarray:
    """把取样矩形裁图放回 1080p 黑底整屏，转成截图用的 RGB。"""
    crop = cv2.imdecode(np.fromfile(DIRECTORY / f'{name}.webp', dtype=np.uint8), cv2.IMREAD_COLOR)
    x1, y1, x2, y2 = BARRIER_RECT
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[y1:y2, x1:x2] = crop
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize('name', ['barrier_d23_a', 'barrier_d23_b', 'barrier_tops'])
def test_barrier_detected(name: str) -> None:
    assert barrier_ratio(_frame(name)) >= BARRIER_RATIO_MIN * 1.4
    assert has_energy_barrier(_frame(name))


@pytest.mark.parametrize('name', ['blocked_wall_corner', 'blocked_console', 'cyan_hologram_sign'])
def test_other_scenes_not_barrier(name: str) -> None:
    assert not has_energy_barrier(_frame(name))


def test_scaled_frame() -> None:
    """2K 截图按比例换算取样矩形。"""
    frame = cv2.resize(_frame('barrier_d23_a'), (2560, 1440), interpolation=cv2.INTER_LINEAR)
    assert has_energy_barrier(frame)
