from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import yaml

from zzz_od.auto_battle.battle_presence import (
    align_combat_hud, detect_battle_presence, has_enemy_health_bar, has_target_reticle,
)


def frame():
    return np.zeros((1080, 1920, 3), np.uint8)


def test_partially_covered_portal_swords_are_not_an_arrow():
    from zzz_od.auto_battle.battle_presence import find_enemy_direction_arrow
    screen = frame()
    path = Path(__file__).parent / 'fixtures/lost_void/portal_swords.png'
    screen[170:280, 100:203] = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    assert find_enemy_direction_arrow(screen) is None


def asset_frame(name):
    root = Path(__file__).resolve().parents[1] / 'assets/template/target_state' / name
    config = yaml.safe_load((root / 'config.yml').read_text(encoding='utf-8'))
    x, y = map(int, config['point_list'][0].split(','))
    image = cv2.cvtColor(cv2.imread(str(root / 'raw.png')), cv2.COLOR_BGR2RGB)
    screen = frame()
    screen[y:y+image.shape[0], x:x+image.shape[1]] = image
    return screen


@pytest.mark.parametrize('name', ['161622-1463', '161623-1469'])
def test_stunned_enemy_with_damage_text_hiding_left_cap(name):
    from zzz_od.auto_battle.battle_presence import find_enemy_health_bar
    path = Path(__file__).parent / 'fixtures' / 'bagel' / f'stunned-{name}.png'
    rgb = cv2.cvtColor(cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    screenshot = frame()
    screenshot[400:500, 800:1120] = rgb
    panel = find_enemy_health_bar(screenshot)
    assert panel and panel['seed_kind'] == 'stunned'
    screenshot[465:500] = 0
    assert find_enemy_health_bar(screenshot) is None
    screenshot[400:500, 800:1120] = rgb
    screenshot[450:460] = 225
    assert find_enemy_health_bar(screenshot) is None


def test_existing_game_assets_provide_enemy_evidence():
    assert has_target_reticle(asset_frame('target_lock'))
    assert has_enemy_health_bar(asset_frame('target_context'))


def test_boss_health_does_not_require_a_filled_stun_gauge():
    screen = asset_frame('target_context')
    hsv = cv2.cvtColor(screen, cv2.COLOR_RGB2HSV)
    yellow = cv2.inRange(hsv, (20, 140, 150), (35, 255, 255))
    screen[yellow > 0] = (80, 80, 80)
    assert has_enemy_health_bar(screen)


def test_attack_hud_alone_is_not_a_fight():
    battle = SimpleNamespace(is_normal_attack_btn_available=Mock(return_value=True))
    assert detect_battle_presence(frame(), battle) is None
    assert not has_enemy_health_bar(frame())
    assert not has_target_reticle(frame())


@pytest.mark.parametrize('size', [(3024, 1898), (2560, 1080)])
def test_native_combat_hud_matches_reference_without_moving_the_scene(size):
    from onedragon.base.matcher.template_matcher import TemplateMatcher
    from onedragon.base.screen.template_loader import TemplateLoader
    from src.runtime.frame_geometry import FrameGeometry

    recording = Path(__file__).parent / 'fixtures/combat_recording/battle_169.jpg'
    reference = cv2.cvtColor(cv2.imread(str(recording)), cv2.COLOR_BGR2RGB)
    sx, sy = FrameGeometry(*size).ui_scale
    transform = np.float32([[sx, 0, 1919 * (1 - sx)], [0, sy, 1079 * (1 - sy)]])
    stretched = cv2.warpAffine(reference, transform, (1920, 1080))
    aligned = align_combat_hud(stretched, size)
    matcher = TemplateMatcher(TemplateLoader())

    def has_attack(screen):
        return matcher.match_template(screen[916:1017, 1403:1505],
                                      'battle', 'btn_normal_attack', threshold=.9).max is not None

    assert has_attack(reference)
    assert not has_attack(stretched)
    assert has_attack(aligned)
    np.testing.assert_array_equal(aligned[140:740], stretched[140:740])


def test_bright_enemy_panel_survives_green_scenery():
    root = Path(__file__).resolve().parents[1] / 'assets/template/target_state'
    panel = cv2.cvtColor(cv2.imread(str(root / 'enemy_health_panel_shape/raw.png')), cv2.COLOR_BGR2RGB)
    yellow = cv2.inRange(cv2.cvtColor(panel, cv2.COLOR_RGB2HSV), (10, 100, 100), (35, 255, 255))
    panel[yellow > 0] = (72, 72, 72)
    scene = np.full_like(frame(), (62, 117, 90))
    scene[480:480 + panel.shape[0], 1180:1180 + panel.shape[1]] = panel
    assert has_enemy_health_bar(scene)
    scene[480:480 + panel.shape[0], 1180:1180 + panel.shape[1]] = (62, 117, 90)
    assert not has_enemy_health_bar(scene)


def test_enemy_bar_pair_detected_but_isolated_effect_is_not():
    screen = frame()
    screen[400:404, 700:800] = (240, 20, 20)
    assert not has_enemy_health_bar(screen)
    screen[407:410, 700:800] = (20, 200, 240)
    assert not has_enemy_health_bar(screen)  # Colored stripes alone are effects too.
    icon = cv2.cvtColor(cv2.imread(str(Path(__file__).resolve().parents[1] /
                                     'assets/template/target_state/enemy_attribute_icon/raw.png')),
                        cv2.COLOR_BGR2RGB)
    screen[384:404, 810:830] = cv2.resize(icon, (20, 20))
    assert not has_enemy_health_bar(screen)  # A badge cannot turn effects into an enemy.
    # Local player/UI bars outside the enemy ROI are not enemy evidence.
    screen = frame()
    screen[100:104, 100:200] = (240, 20, 20)
    screen[107:110, 100:200] = (20, 200, 240)
    assert not has_enemy_health_bar(screen)


@pytest.mark.parametrize('shape', ['line', 'filled_circle', 'square_ring'])
def test_yellow_effects_are_not_lock_markers(shape):
    screen = frame()
    yellow = (255, 160, 0)
    if shape == 'line':
        cv2.line(screen, (800, 400), (800, 700), yellow, 5)
    elif shape == 'filled_circle':
        cv2.circle(screen, (800, 400), 13, yellow, -1)
    else:
        cv2.rectangle(screen, (785, 385), (815, 415), yellow, 4)
    assert not has_target_reticle(screen)


def test_chain_ui_counts_as_battle_without_publishing_or_input():
    cv_service = SimpleNamespace(run_pipeline=Mock(return_value=SimpleNamespace(
        is_success=True, contours=[object()])))
    match = Mock(return_value=object())
    battle = SimpleNamespace(
        is_normal_attack_btn_available=Mock(return_value=False),
        ctx=SimpleNamespace(cv_service=cv_service),
        area_chain_1=SimpleNamespace(rect=SimpleNamespace(x1=479, y1=828, x2=597, y2=946)),
        area_chain_2=SimpleNamespace(rect=SimpleNamespace(x1=1323, y1=828, x2=1441, y2=946)),
        agent_context=SimpleNamespace(get_possible_agent_list=lambda: []),
        _match_chain_agent_in=match,
    )
    assert detect_battle_presence(frame(), battle) == '连携技'
    match.return_value = None
    assert detect_battle_presence(frame(), battle) is None
    match.side_effect = [None, object()]
    assert detect_battle_presence(frame(), battle) == '连携技'


@pytest.mark.parametrize('kernel_size', [3, 7])
def test_panel_opening_preserves_full_frame_contours_and_order(kernel_size):
    from zzz_od.auto_battle.battle_presence import _world_panel_contours

    kernel = np.ones((1, kernel_size), np.uint8)
    mask = np.zeros((47, 73), np.uint8)
    assert not _world_panel_contours(mask, kernel_size)
    # Short runs at a crop edge must be removed, but true image edges have
    # OpenCV's original border behavior. Compare vertices and order, not just count.
    for left, right in ((0, 73), (1, 72), (12, 55)):
        mask.fill(0)
        mask[5:10, left:left+kernel_size-1] = 255
        mask[21:25, right-kernel_size+1:right] = 255
        mask[0:4, 28:48] = 255
        mask[31:35, 19:41] = 255
        opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        expected, _ = cv2.findContours(opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        observed = _world_panel_contours(mask, kernel_size)
        assert len(observed) == len(expected)
        for got, want in zip(observed, expected, strict=True):
            np.testing.assert_array_equal(got, want)


def test_cached_panel_window_respects_clip_and_seed_origin():
    from zzz_od.auto_battle.battle_presence import _panel_window

    assert _panel_window(28, 50, 12, 20, 10., 8.) == (slice(5, 23), slice(6, 34))
    assert _panel_window(19, 29, 12, 20, 10., 8.) == (slice(5, 19), slice(6, 29))
    assert _panel_window(28, 50, 12, 20, 1., 1.) == (slice(0, 16), slice(0, 25))
    assert _panel_window(16, 25, 12, 20, 10., 8.) is None


@pytest.mark.parametrize('seed_kind,height,seed_x,seed_y', [
    ('health', 17, 4, 5),
    ('daze', 7, 32, 14),
])
def test_same_height_candidates_preserve_first_matching_template_and_geometry(seed_kind, height, seed_x, seed_y):
    from zzz_od.auto_battle.battle_presence import _find_world_panel

    # Two candidates share a height; only the second contains a panel.
    hsv = np.full((120, 380, 3), 255, np.uint8)
    x, y = 200, 40
    large = np.random.default_rng(37).integers(0, 256, (12, 22), dtype=np.uint8)
    hsv[y-seed_y:y-seed_y+12, x-seed_x:x-seed_x+22, 2] = 255-large
    small = large[1:11, 1:21].astype(np.float32)
    large = large.astype(np.float32)
    contours = [np.array([[[left, y]], [[left+29, y]], [[left+29, y+height-1]],
                          [[left, y+height-1]]], np.int32) for left in (60, x)]
    panel = _find_world_panel(hsv, contours, seed_kind, shapes=[(1., small), (1., large)])
    assert panel == {'panel_kind': 'world', 'seed_kind': seed_kind, 'confidence': 1.,
                     'rect': [90+x-seed_x+1, 180+y-seed_y+1, 20, 10]}

    # A later call must use its own templates, even for the same height.
    panel = _find_world_panel(hsv, contours, seed_kind, shapes=[(1., large)])
    assert panel == {'panel_kind': 'world', 'seed_kind': seed_kind, 'confidence': 1.,
                     'rect': [90+x-seed_x, 180+y-seed_y, 22, 12]}


@pytest.mark.parametrize('contrast', [1, 24, 255])
def test_variant_search_matches_exhaustive_search_across_candidates(monkeypatch, contrast):
    from zzz_od.auto_battle import battle_presence as bp

    rng = np.random.default_rng(172)
    first = rng.integers(0, 2, (20, 32), dtype=np.uint8)
    second = first.copy()
    second[:, 30:] = 1 - second[:, 30:]
    shapes = [(1., first.astype(np.float32)), (1., second.astype(np.float32))]
    prepared = bp._prepare_health_shapes(shapes)
    monkeypatch.setattr(bp, '_health_shapes', lambda: prepared)
    hsv = np.full((80, 350, 3), 255, np.uint8)
    hsv[25:45, 196:228, 2] = 255 - second * contrast
    contours = [np.array([[[x, 30]], [[x+29, 46]]], np.int32) for x in (48, 200)]
    expected = bp._find_world_panel(hsv, contours, 'health', shapes=shapes, threshold=.95)
    assert expected['rect'] == [286, 205, 32, 20]
    assert bp._find_world_panel(hsv, contours, 'health', threshold=.95) == expected


def test_height_without_eligible_templates_is_not_enemy_evidence():
    from zzz_od.auto_battle.battle_presence import _find_world_panel

    hsv = np.zeros((100, 200, 3), np.uint8)
    contour = np.array([[[40, 30]], [[89, 30]], [[89, 57]], [[40, 57]]], np.int32)
    template = np.arange(200, dtype=np.float32).reshape(10, 20)
    assert _find_world_panel(hsv, [contour], 'health', shapes=[(1., template)]) is None


@pytest.mark.parametrize('right', [False, True])
def test_enemy_arrows_at_real_frame_edges_keep_their_full_frame_coordinates(right):
    from zzz_od.auto_battle.battle_presence import find_enemy_direction_arrow

    screen = frame()
    if right:
        points = np.array([[1920, 540], [1895, 528], [1895, 552]], np.int32)
    else:
        points = np.array([[0, 540], [25, 528], [25, 552]], np.int32)
    cv2.fillPoly(screen, [points], (255, 35, 25))
    found = find_enemy_direction_arrow(screen)
    assert found is not None
    assert found['rect'] == ([1895, 528, 25, 25] if right else [0, 528, 26, 25])


@pytest.mark.parametrize('points', [
    [[190, 140], [230, 140], [230, 184], [205, 160]],
    [[230, 855], [230, 900], [190, 900], [205, 879]],
])
def test_internal_band_edges_do_not_turn_clipped_effects_into_enemy_arrows(points):
    from zzz_od.auto_battle.battle_presence import find_enemy_direction_arrow

    screen = frame()
    cv2.fillPoly(screen, [np.array(points, np.int32)], (255, 35, 25))
    assert find_enemy_direction_arrow(screen) is None


def test_presence_template_reader_preserves_unicode_bgr_and_tolerates_read_failures(tmp_path, monkeypatch):
    from zzz_od.auto_battle import battle_presence

    image = np.array([[[17, 61, 203], [0, 128, 255]]], np.uint8)
    path = tmp_path / '血条模板.png'
    path.write_bytes(cv2.imencode('.png', image)[1].tobytes())
    np.testing.assert_array_equal(battle_presence._imread_bgr(str(path)), image)
    assert battle_presence._imread_bgr(str(tmp_path / 'missing.png')) is None
    for contents in (b'', b'invalid image'):
        path.write_bytes(contents)
        assert battle_presence._imread_bgr(str(path)) is None
    monkeypatch.setattr(battle_presence.np, 'fromfile', Mock(side_effect=PermissionError('file is locked')))
    assert battle_presence._imread_bgr(str(path)) is None


def test_unreadable_health_template_does_not_block_later_enemy_evidence(monkeypatch):
    from zzz_od.auto_battle import battle_presence

    battle_presence._health_shapes.cache_clear()
    battle_presence._filled_health_shapes.cache_clear()
    monkeypatch.setattr(battle_presence.np, 'fromfile', Mock(side_effect=OSError('file is unavailable')))
    try:
        assert battle_presence._health_shapes() == []
        assert battle_presence._filled_health_shapes() == []
        screen = frame()
        cv2.fillPoly(screen, [np.array([[205, 540], [230, 528], [230, 552]], np.int32)], (255, 35, 25))
        battle = SimpleNamespace(is_normal_attack_btn_available=Mock(return_value=True))
        assert battle_presence.detect_battle_presence(screen, battle) == '敌人方向箭头'
    finally:
        battle_presence._health_shapes.cache_clear()
        battle_presence._filled_health_shapes.cache_clear()
