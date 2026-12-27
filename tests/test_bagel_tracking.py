"""实机小地图追踪引导、定位与只读调试。"""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.live.bagel import inspect_map
from zzz_od.application.bagel.vision.map_locator import _texture_candidates
from zzz_od.application.bagel.vision.track_path import tracking_path


def minimap(name='guide'):
    path = Path(__file__).parent / 'fixtures/bagel/screens' / f'wind_{name}_minimap.png'
    return cv2.cvtColor(cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)


def test_guide_and_character_are_excluded_from_texture():
    rgb = minimap()
    original = rgb.copy()
    dots, overlay = tracking_path(rgb)
    assert dots[:2] == ((16, -1), (20, -10))
    assert len(dots) == 11
    (_, first_valid), (texture, valid) = _texture_candidates(rgb)
    assert first_valid[100, 100] == 1
    for x, y in (*dots, (0, 0)):
        assert overlay[100+y, 100+x] and valid[100+y, 100+x] == texture[100+y, 100+x] == 0
    assert valid[110, 60] == 1
    assert np.array_equal(rgb, original)


def test_hairpin_turn_never_jumps_over_the_corner():
    points, _ = tracking_path(minimap('turn'))
    assert points[:5] == ((-5, -16), (-10, -28), (-15, -40), (-15, -51), (-4, -46))
    assert len(points) == 12
    assert points[-1] == (79, -15)


@pytest.mark.parametrize('xs', [[], [14, 26], [12, 24, 49], [45, 58, 71]])
def test_disconnected_or_distant_icons_do_not_change_localization(xs):
    image = np.zeros((201, 201, 3), np.uint8)
    for x in xs:
        cv2.circle(image, (100+x, 100), 2, (190, 255, 0), -1)
    assert tracking_path(image) == ((), None)
    [(_, valid)] = _texture_candidates(image)
    assert valid[100, 100] == 1


def test_debug_map_is_read_only_and_uses_the_given_geometry():
    rect = SimpleNamespace(x1=1533, y1=206, x2=1734, y2=407)
    area = SimpleNamespace(pc_rect=rect)
    ctx = SimpleNamespace(controller=SimpleNamespace(frame_geometry={'source': [2560, 1080]}),
                          screen_loader=SimpleNamespace(get_area=lambda *_: area))
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[206:407, 1533:1734] = minimap()
    result = inspect_map(ctx, frame, (3840, 2160), '城郊幻境', True)
    assert result['layer'] == '城郊幻境/Custom3'
    assert np.allclose(result['position'], [35, 520], atol=2)
    assert result['score'] >= .2
    assert result['heading'] == pytest.approx(30.5, abs=1)
    assert result['dots'][0] == [16, -1]
    assert inspect_map(None, frame, None, '城郊幻境', False)['position'] is None
    with pytest.raises(ValueError, match='未知贝果地图'):
        inspect_map(None, frame, None, '错误地图', True)
    ctx.screen_loader.get_area = lambda *_: None
    with pytest.raises(ValueError, match='缺少贝果'):
        inspect_map(ctx, frame, None, '城郊幻境', True)
