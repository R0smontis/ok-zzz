"""Best-match selection retains threshold, ordering and non-finite semantics."""
from unittest.mock import Mock
import cv2
import numpy as np
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult, MatchResultList
from onedragon.utils.cv2_utils import crop_image, crop_image_only, match_template, read_image


@pytest.mark.parametrize('only_best', [True, False])
@pytest.mark.parametrize('scores,threshold,ignore_inf,expected', [
    ([[.5, .9], [.9, .8]], .9, False, (1, 0, .9)),
    ([[.5, .6], [.7, .8]], .9, False, None),
    ([[np.nan, np.inf], [.8, .9]], .8, True, (1, 1, .9)),
    ([[np.nan, np.inf], [np.inf, .9]], .8, False, (1, 0, np.inf)),
    ([[np.nan, np.inf], [-np.inf, np.nan]], 0, True, None),
    ([[np.nan, -np.inf], [-np.inf, np.nan]], -np.inf, False, (1, 0, -np.inf)),
])
def test_best_match_filters_before_selecting_first_maximum(monkeypatch, scores, threshold, ignore_inf, expected,
                                                            only_best):
    monkeypatch.setattr(cv2, 'matchTemplate', lambda *args, **kwargs: np.array(scores, dtype=np.float32))
    template = np.array([[0, 1], [1, 0]], np.uint8)
    result = match_template(np.zeros((3, 3), np.uint8), template, threshold,
                            only_best=only_best, ignore_inf=ignore_inf)
    if expected is None:
        assert result.max is None and list(result) == []
    else:
        x, y, confidence = expected
        assert len(result) == 1
        assert (result.max.x, result.max.y, result.max.w, result.max.h) == (x, y, 2, 2)
        assert result.max.confidence == pytest.approx(confidence)


@pytest.mark.parametrize('ignore_inf', [False, True])
def test_nan_in_masked_scores_does_not_hide_a_finite_peak(monkeypatch, ignore_inf):
    scores = np.zeros((311, 789), np.float32)
    scores[124, 448] = .95
    scores[268, 59] = .24
    scores[200:260, 432:456] = np.nan
    monkeypatch.setattr(cv2, 'matchTemplate', lambda *args, **kwargs: scores)
    template = np.array([[1, 0], [0, 1]], np.uint8)
    match = match_template(np.zeros((312, 790), np.uint8), template, .85,
                           mask=np.ones_like(template), ignore_inf=ignore_inf).max
    assert (match.x, match.y) == (448, 124)
    assert match.confidence == pytest.approx(.95)


def test_repeated_actual_template_keeps_first_peak_and_all_matches():
    template = np.random.default_rng(12).integers(0, 255, (8, 8), dtype=np.uint8)
    source = np.zeros((32, 60), np.uint8)
    source[3:11, 4:12] = template
    source[19:27, 40:48] = template
    best = match_template(source, template, .999)
    all_matches = match_template(source, template, .999, only_best=False)
    assert (best.max.x, best.max.y) == (4, 3)
    assert [(m.x, m.y) for m in all_matches] == [(4, 3), (40, 19)]


def test_template_larger_than_source_is_not_a_match():
    result = match_template(np.zeros((2, 2), np.uint8), np.zeros((3, 3), np.uint8), .8)
    assert result.max is None and list(result) == []


def test_stronger_merged_candidate_keeps_its_box_and_updates_the_peak_without_changing_the_source():
    first = MatchResult(.8, 0, 0, 4, 5)
    previous = MatchResult(.7, 20, 0, 2, 3, data='old')
    source = MatchResultList(only_best=False)
    source.append(previous)
    results = MatchResultList(only_best=False)
    results.append(first)
    results.extend(source)
    winner = MatchResult(.9, 26, 8, 10, 12, template_scale=1.5, data='new')  # Exactly 10 px away.
    results.append(winner)
    results.append(MatchResult(.9, 27, 9, 1, 1))

    assert list(results) == [first, winner]
    assert results.max is winner
    assert (results.max.center.x, results.max.center.y, results.max.data) == (31, 14, 'new')
    assert (source.max.x, source.max.y, source.max.confidence) == (20, 0, .7)


@pytest.mark.parametrize('only_best', [True, False])
@pytest.mark.parametrize('template', [None, np.empty((0, 2), np.uint8), np.zeros((3, 4), np.uint8),
                                      np.full((3, 4, 3), (20, 80, 190), np.uint8)])
def test_missing_empty_or_flat_templates_do_not_match_everywhere(template, only_best):
    shape = (12, 16, 3) if template is not None and template.ndim == 3 else (12, 16)
    source = np.random.default_rng(13).integers(0, 256, shape, dtype=np.uint8)
    result = match_template(source, template, .8, only_best=only_best)
    assert result.max is None and not result


def test_wrong_sized_mask_cannot_match_even_an_exact_template():
    source = np.arange(25, dtype=np.uint8).reshape(5, 5)
    result = match_template(source, source[:3, :3], .8, mask=np.ones((2, 3), np.uint8))
    assert result.max is None and not result


@pytest.mark.parametrize('raw', [None, np.empty((0, 3, 3), np.uint8), np.arange(27, dtype=np.uint8).reshape(3, 3, 3)])
def test_binary_match_rejects_missing_empty_or_thresholded_flat_template(raw):
    from onedragon.base.matcher.template_matcher import TemplateMatcher

    loader = Mock()
    loader.get_template.return_value = Mock(raw=raw, mask=None)
    result = TemplateMatcher(loader).match_template_binary(np.full((8, 8, 3), 200, np.uint8), 'screen', 'icon')
    assert result.max is None and not result


@pytest.mark.parametrize('rect', [Rect(10, 1, 17, 4), Rect(-6, 1, -1, 4), Rect(0, -8, 8, -1)])
def test_binary_match_outside_screen_is_a_miss(rect):
    from onedragon.base.matcher.template_matcher import TemplateMatcher

    loader = Mock()
    raw = np.array([[0, 255], [255, 0]], np.uint8)
    loader.get_template.return_value = Mock(raw=raw, mask=None)
    source = np.zeros((5, 8, 3), np.uint8)
    source[1:3, 1:3] = raw[:, :, None]
    result = TemplateMatcher(loader).crop_and_match_template_binary(source, rect, 'screen', 'icon', only_best=False)
    assert result.max is None and not result


@pytest.mark.parametrize('rect,visible', [
    (Rect(-7, 1, -1, 4), Rect(0, 1, 0, 4)),
    (Rect(1, -7, 4, -2), Rect(1, 0, 4, 0)),
    (Rect(9, 1, 11, 4), Rect(8, 1, 8, 4)),
    (Rect(1, 7, 5, 8), Rect(1, 5, 5, 5)),
    (Rect(6, 3, 1, 2), Rect(6, 3, 6, 3)),
    (Rect(-2, -1, 5, 3), Rect(0, 0, 5, 3)),
    (Rect(6, 3, 10, 7), Rect(6, 3, 8, 5)),
])
def test_crop_rect_matches_visible_pixels_on_strided_frame(rect, visible):
    image = np.arange(5 * 16 * 3, dtype=np.uint8).reshape(5, 16, 3)[:, ::2]
    expected = image[visible.y1:visible.y2, visible.x1:visible.x2]
    cropped, actual = crop_image(image, rect)
    assert actual == visible
    np.testing.assert_array_equal(cropped, expected)
    copied = crop_image_only(image, rect, copy=True)
    np.testing.assert_array_equal(copied, expected)
    if expected.size:
        assert np.shares_memory(cropped, image) and not np.shares_memory(copied, image)


@pytest.mark.parametrize('binary', [False, True])
def test_clipped_match_keeps_local_coordinates_and_traces_actual_screen_position(binary):
    from onedragon.base.debug.debug_trace_bus import DebugTraceBus
    from onedragon.base.matcher.template_matcher import TemplateMatcher

    raw = np.random.default_rng(71).integers(0, 2, (4, 5), dtype=np.uint8) * 255
    image = np.zeros((12, 14), np.uint8)
    image[4:8, 3:8] = raw
    loader = Mock()
    loader.get_template.return_value = Mock(raw=raw, mask=None, get_image=Mock(return_value=raw))
    bus = DebugTraceBus()
    bus.set_crop_offset(12, 34)
    matcher = TemplateMatcher(loader, bus)
    match = matcher.crop_and_match_template_binary if binary else matcher.crop_and_match_template
    result = match(image, Rect(-2, 2, 10, 10), 'screen', 'icon', threshold=.99)

    assert result.max.rect == Rect(3, 2, 8, 6)
    item, = bus.snapshot().vision_items
    assert (item.x1, item.y1, item.x2, item.y2) == (15, 38, 20, 42)
    assert bus.crop_offset == (12, 34)


def test_empty_template_file_is_unreadable(tmp_path):
    path = tmp_path / 'raw.png'
    path.touch()
    assert read_image(str(path)) is None


@pytest.mark.parametrize('cache_kind', ['automatic_mock', 'dict_mock'])
def test_binary_template_cache_ignores_mock_attributes_and_keeps_thresholds(monkeypatch, cache_kind):
    from onedragon.base.matcher.template_matcher import TemplateMatcher
    from onedragon.utils import cv2_utils

    raw = np.random.default_rng(58).choice(np.array([30, 180, 250], np.uint8), (8, 9))
    source = np.zeros((30, 40), np.uint8)
    source[7:15, 11:20] = raw
    template = Mock(raw=raw, mask=None)
    if cache_kind == 'dict_mock':
        template._binary_cache = Mock(spec=dict)
    loader = Mock()
    loader.get_template.return_value = template
    matcher = TemplateMatcher(loader)
    convert = Mock(wraps=cv2_utils.to_binary)
    monkeypatch.setattr(cv2_utils, 'to_binary', convert)

    for threshold in (127, 220, 127):
        result = matcher.match_template_binary(source, 'screen', 'icon', threshold=.999,
                                               binary_threshold=threshold)
        assert (result.max.x, result.max.y) == (11, 7)
    assert type(template._binary_cache) is dict
    assert set(template._binary_cache) == {127, 220}
    assert convert.call_count == 5  # Three source frames, two distinct template thresholds.


@pytest.mark.parametrize('filename', ['raw.png', 'mask.png'])
def test_negative_template_cache_recovers_when_a_file_appears_in_an_existing_directory(
        tmp_path, monkeypatch, filename):
    from onedragon.base.screen import template_info, template_loader

    directory = tmp_path / '分类' / '模板'
    directory.mkdir(parents=True)
    get_directory = lambda *_args, **_kwargs: str(directory)
    monkeypatch.setattr(template_info, 'get_template_dir_path', get_directory)
    monkeypatch.setattr(template_loader, 'get_template_dir_path', get_directory)
    template_info.clear_template_path_caches()
    now = [100.0]
    monkeypatch.setattr(template_loader.time, 'monotonic', lambda: now[0])
    exists = Mock(wraps=template_loader.is_template_existed)
    monkeypatch.setattr(template_loader, 'is_template_existed', exists)
    loader = template_loader.TemplateLoader()
    try:
        assert loader.get_template_mask('分类', '模板') is None
        previous_mtime = directory.stat().st_mtime_ns
        image = np.array([[0, 64, 255], [255, 127, 0]], np.uint8)
        (directory / filename).write_bytes(cv2.imencode('.png', image)[1].tobytes())
        template_loader.os.utime(directory, ns=(previous_mtime, previous_mtime + 1_000_000_000))
        assert loader.get_template('分类', '模板') is None
        assert loader.load_template('分类', '模板') is None
        exists.assert_called_once()

        now[0] += template_loader._MISSING_RECHECK_SECONDS
        loaded = loader.get_template('分类', '模板')
        np.testing.assert_array_equal(loaded.raw if filename == 'raw.png' else loaded.mask, image)
        assert loader.get_template('分类', '模板') is loaded
        assert loader.get_template_mask('分类', '模板') is loaded.mask
        assert exists.call_count == 2
        assert not loader._missing and not loader._missing_signatures and not loader._missing_checked_at
    finally:
        template_info.clear_template_path_caches()


def test_negative_template_cache_uses_pre_probe_directory_signature(tmp_path, monkeypatch):
    from onedragon.base.screen import template_info, template_loader

    directory = tmp_path / '分类' / '模板'
    directory.parent.mkdir()
    get_directory = lambda *_args, **_kwargs: str(directory)
    monkeypatch.setattr(template_info, 'get_template_dir_path', get_directory)
    monkeypatch.setattr(template_loader, 'get_template_dir_path', get_directory)
    template_info.clear_template_path_caches()
    now = [100.0]
    monkeypatch.setattr(template_loader.time, 'monotonic', lambda: now[0])
    original_exists = template_loader.is_template_existed
    probes = 0

    def create_during_probe(*args, **kwargs):
        nonlocal probes
        probes += 1
        if probes == 1:
            directory.mkdir()
            raw = cv2.imencode('.png', np.full((2, 3), 127, np.uint8))[1]
            (directory / 'raw.png').write_bytes(raw.tobytes())
            return False
        return original_exists(*args, **kwargs)

    monkeypatch.setattr(template_loader, 'is_template_existed', create_during_probe)
    loader = template_loader.TemplateLoader()
    try:
        assert loader.get_template('分类', '模板') is None
        now[0] += template_loader._MISSING_RECHECK_SECONDS
        loaded = loader.get_template('分类', '模板')
        assert loaded is not None and loaded.raw is not None
        assert probes == 2
    finally:
        template_info.clear_template_path_caches()
