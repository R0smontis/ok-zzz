"""旧实录小地图。旅馆样本是已经上楼的单帧，从一楼开始的追踪状态由测试设置。"""
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.route.spawn import SPAWN_HIT, match_spawn
from zzz_od.application.bagel.vision.map_locator import (
    ACCEPT_SCORE, CROSS_MAP_SCORE, MultiMapLocator, load_map_locators,
)


@pytest.fixture(scope='module')
def layers():
    return load_map_locators()


@pytest.fixture(scope='module')
def images():
    with np.load(Path(__file__).parent / 'fixtures/bagel/map-layers.npz', allow_pickle=False) as images:
        yield images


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


def test_motel_changes_floor_despite_good_match_downstairs(images, layers):
    tracker = MultiMapLocator(layers)
    tracker.lock_map('城郊幻境')
    lower = next(i for i, m in enumerate(layers) if m.name == '城郊幻境/Custom3')
    tracker._accept(lower, (.5, (152, 317)))
    tile = images['minimap_motel_2f']
    old_score, old_position = layers[lower].locate(tile, (152, 317), tracker.near_radius)
    assert old_score >= ACCEPT_SCORE
    layer, score, position = tracker.locate(tile)
    assert position == old_position == (149, 313) and score > old_score
    assert layer.name == '城郊幻境/Custom3_1' and tracker.current is layer
    tracker.reset_tracking()
    assert tracker.current is None and tracker.map_id == '城郊幻境'
    assert tracker.locate(tile)[0] is layer


def test_covered_minimap_never_locks_to_padded_border(images, layers):
    tracker = MultiMapLocator(layers)
    tracker.lock_map('城郊幻境')
    town = next(m for m in layers if m.name == '城郊幻境/Custom4')
    # 此帧最强峰在 (1182, -10)，位于补齐区。剩余层没有达到切换分数的候选。
    assert town.locate(images['minimap_unlock_covered']) is None
    assert tracker.locate(images['minimap_unlock_covered']) is None and tracker.current is None


@pytest.mark.parametrize('base,other,expected', [(.2, .21, 0), (.4, .4, 0), (.21, .22, 1), (.3, .23, 0)])
def test_nearby_layers_must_beat_current_and_cross_threshold(images, base, other, expected):
    floors = [Mock(map_id=m) for m in ('城郊幻境', '城郊幻境', '雅努斯幻境', '城郊幻境')]
    for layer, score in zip(floors, (base, other, .99, .99)):
        layer.search_with_texture.return_value = (score, (149, 313))
        layer.intersects.return_value = True
    floors[-1].intersects.return_value = False
    tracker = MultiMapLocator(floors)
    tracker._accept(0, (.5, (152, 317)))
    assert tracker.locate(images['minimap_motel_2f'])[0] is floors[expected]
    for layer in floors[2:]:
        layer.search_with_texture.assert_not_called()
