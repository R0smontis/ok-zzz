"""贝果小地图的任务标记、跨零扇区和无效信号。"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from zzz_od.application.bagel.vision.minimap_angle import analyze


@pytest.mark.parametrize(('frame', 'expected'), [(1231, 116), (1265, 121), (1303, 48), (1310, 317)])
def test_janus_objective_marker_does_not_steer_camera(frame, expected):
    path = Path(__file__).parent / 'fixtures' / 'bagel' / f'janus-angle-{frame}.png'
    rgb = cv2.cvtColor(cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    assert analyze(rgb)[2] == pytest.approx(expected, abs=5)


def test_central_dot_and_flat_background_have_no_heading():
    rgb = np.zeros((201, 201, 3), dtype=np.uint8)
    cv2.circle(rgb, (100, 100), 15, (255, 200, 0), -1)
    assert analyze(rgb)[2] is None
    rgb[:] = (255, 200, 0)
    assert analyze(rgb)[2] is None


@pytest.mark.parametrize('angle', [359, 0, 1, 175, 275])
def test_clear_sector_on_blue_background(angle):
    y, x = np.indices((201, 201)) - 100
    rgb = np.empty((201, 201, 3), dtype=np.uint8)
    rgb[:] = (50, 130, 160)
    delta = (np.rad2deg(np.arctan2(-y, x)) - angle + 180) % 360 - 180
    rgb[np.abs(delta) <= 58] = (255, 205, 8)
    actual = analyze(rgb)[2]
    assert abs((actual - angle + 180) % 360 - 180) < 2
