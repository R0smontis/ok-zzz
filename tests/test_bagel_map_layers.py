"""旧实录小地图。旅馆样本是已经上楼的单帧，从一楼开始的追踪状态由测试设置。"""
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from PIL import Image

from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.route.spawn import SPAWN_HIT, match_spawn
from zzz_od.application.bagel.vision.map_locator import (
    ACCEPT_SCORE, CROSS_MAP_SCORE, EDGE_ACCEPT_SCORE, MIN_WINDOW_ENERGY, MapLocator,
    MultiMapLocator, base_texture, high_pass, load_map_locators,
)


@pytest.fixture(scope='module')
def layers():
    return load_map_locators()


@pytest.fixture(scope='module')
def images():
    with np.load(Path(__file__).parent / 'fixtures/bagel/map-layers.npz', allow_pickle=False) as images:
        yield images


@pytest.fixture(scope='module')
def town_edge_minimap():
    path = Path(__file__).parent / 'fixtures/bagel/town-edge-minimap.png'
    return np.asarray(Image.open(path).convert('RGB'))


def test_window_mask_tracks_template_size_and_reuses_same_size(tmp_path, monkeypatch):
    rgba = np.random.default_rng(12).integers(0, 256, (22, 31, 4), dtype=np.uint8)
    rgba[..., 3] = np.where(rgba[..., 3] > 128, 129, 128)
    rgb = rgba[:, :, :3].copy()
    rgb[rgba[:, :, 3] <= 128] = 0
    expected = high_pass(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32))
    assert np.array_equal(base_texture(rgba), expected)
    path = tmp_path / 'layer.png'
    Image.fromarray(rgba).save(path)
    layer = MapLocator('测试', path)
    integral = Mock(wraps=cv2.integral2)
    monkeypatch.setattr(cv2, 'integral2', integral)
    for height, width in [(20, 21), (20, 21), (21, 20), (20, 21)]:
        valid = layer._valid_windows(height, width)
        assert valid.shape == (layer._texture.shape[0] - height + 1, layer._texture.shape[1] - width + 1)
        for y, x in [(0, 0), (100, 100), (110, 115), (140, 123)]:
            patch = layer._texture[y:y + height, x:x + width]
            assert valid[y, x] == (patch.var(dtype=np.float64) * patch.size > MIN_WINDOW_ENERGY)
    assert integral.call_count == 3


@pytest.mark.parametrize('image,spawn_id', [
    ('video_store_hud', 'janus_video_store'), ('worksite_station_hud', 'janus_worksite_station'),
    ('south_station_hud', 'janus_south_station'), ('construction_hud', 'janus_construction'),
    ('south_corridor_hud', 'janus_worksite_depths'), ('south_corridor_after', 'janus_worksite_depths'),
])
def test_janus_minimaps_locate_the_registered_spawn(images, layers, tmp_path, image, spawn_id):
    spawns = BagelRouteStore(None, data_dir=tmp_path).load_spawns()
    tracker = MultiMapLocator(layers)
    tracker.lock_map('雅努斯幻境')
    layer, score, center = tracker.locate(images[image])
    assert score >= CROSS_MAP_SCORE
    match = match_spawn(spawns, layer.name, center)
    assert match.kind == SPAWN_HIT and match.spawn.spawn_id == spawn_id
    assert (match.spawn.x, match.spawn.y) == center


def test_current_floor_kept_while_still_matching_and_reset_switches(images, layers):
    tracker = MultiMapLocator(layers)
    tracker.lock_map('城郊幻境')
    lower = next(i for i, m in enumerate(layers) if m.name == '城郊幻境/Custom3')
    tracker._accept(lower, (.5, (152, 317)))
    tile = images['minimap_motel_2f']
    old_score, old_position = layers[lower].locate(tile, (152, 317), tracker.near_radius)
    assert old_score >= ACCEPT_SCORE
    layer, score, position = tracker.locate(tile)
    assert layer.name == '城郊幻境/Custom3' and score >= ACCEPT_SCORE
    assert position == old_position == (149, 313)
    tracker.reset_tracking()
    assert tracker.current is None and tracker.map_id == '城郊幻境'
    layer, score, position = tracker.locate(tile)
    assert layer.name == '城郊幻境/Custom3_1' and position == (149, 313)


def test_preferred_layers_ignore_higher_overlapping_floor(images):
    current = Mock(map_id='城郊幻境')
    other = Mock(map_id='城郊幻境')
    current.name = '城郊幻境/05_1_0'
    other.name = '城郊幻境/Custom1_1'
    current.search_with_texture.return_value = (.188, (1119, 737))
    other.search_with_texture.return_value = (.277, (1116, 738))
    current.intersects.return_value = True
    other.intersects.return_value = True
    tracker = MultiMapLocator([current, other])
    tracker.lock_map('城郊幻境')
    tracker._accept(0, (.5, (1120, 743)))
    layer, score, center = tracker.locate(
        images['minimap_motel_2f'], preferred_layers=('城郊幻境/05_1_0',),
    )
    assert layer is current and score == pytest.approx(.188) and center == (1119, 737)
    other.search_with_texture.assert_not_called()


def test_preferred_layers_use_adjacent_overlay_coordinate_when_expected_score_dips(images):
    current = Mock(map_id='城郊幻境')
    other = Mock(map_id='城郊幻境')
    current.name = '城郊幻境/05_1_0'
    other.name = '城郊幻境/Custom1_1'
    current.search_with_texture.return_value = (.174, (1117, 739))
    other.search_with_texture.return_value = (.258, (1114, 740))
    tracker = MultiMapLocator([current, other])
    tracker.lock_map('城郊幻境')
    tracker._accept(0, (.5, (1124, 747)))
    layer, score, center = tracker.locate(
        images['minimap_motel_2f'], preferred_layers=('城郊幻境/05_1_0',),
    )
    assert layer is current and score == pytest.approx(.258) and center == (1114, 740)
    # 本层一次近邻和一次全层搜索，覆盖层复核直接复用本层低分坐标。
    assert current.search_with_texture.call_count == 2
    other.search_with_texture.assert_called_once()


def test_covered_minimap_never_locks_to_padded_border(images, layers):
    tracker = MultiMapLocator(layers)
    tracker.lock_map('城郊幻境')
    town = next(m for m in layers if m.name == '城郊幻境/Custom4')
    # 此帧最强峰在 (1182, -10)，位于补齐区。剩余层没有达到切换分数的候选。
    assert town.locate(images['minimap_unlock_covered']) is None
    assert tracker.locate(images['minimap_unlock_covered']) is None and tracker.current is None


@pytest.mark.parametrize('base,other,expected', [
    (.2, .21, 0), (.4, .4, 0), (.21, .22, 0), (.3, .23, 0),
    (.17, .23, 1), (.17, .21, None),
])
def test_nearby_layers_must_beat_current_and_cross_threshold(images, base, other, expected):
    floors = [Mock(map_id=m) for m in ('城郊幻境', '城郊幻境', '雅努斯幻境', '城郊幻境')]
    for layer, score in zip(floors, (base, other, .99, .99)):
        layer.search_with_texture.return_value = (score, (149, 313))
        layer.intersects.return_value = True
    floors[-1].intersects.return_value = False
    tracker = MultiMapLocator(floors)
    tracker._accept(0, (.5, (152, 317)))
    result = tracker.locate(images['minimap_motel_2f'])
    if expected is None:
        assert result is None
    else:
        assert result[0] is floors[expected]
    for layer in floors[2:]:
        layer.search_with_texture.assert_not_called()


@pytest.mark.parametrize('preferred', [None, ('城郊幻境/05_1_0',)])
def test_boundary_tracking_tolerates_lower_score_without_global_fallback(
    layers, town_edge_minimap, preferred,
):
    tracker = MultiMapLocator(layers)
    tracker.lock_map('城郊幻境')
    index = next(i for i, layer in enumerate(layers) if layer.name == '城郊幻境/05_1_0')
    tracker._accept(index, (0.5, (864, 707)))
    layer, score, center = tracker.locate(town_edge_minimap, preferred_layers=preferred)
    assert layer.name == '城郊幻境/05_1_0'
    assert EDGE_ACCEPT_SCORE <= score < ACCEPT_SCORE
    assert abs(center[0] - 863) <= 2 and abs(center[1] - 707) <= 2
    tracker.reset_tracking()
    assert tracker.locate(town_edge_minimap, preferred_layers=preferred) is None
