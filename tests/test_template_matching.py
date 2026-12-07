"""Best-match selection retains threshold, ordering and non-finite semantics."""
from unittest.mock import Mock
import cv2
import numpy as np
import pytest

from onedragon.utils.cv2_utils import match_template


@pytest.mark.parametrize('scores,threshold,ignore_inf,expected', [
    ([[.5, .9], [.9, .8]], .9, False, (1, 0, .9)),
    ([[.5, .6], [.7, .8]], .9, False, None),
    ([[np.nan, np.inf], [.8, .9]], .8, True, (1, 1, .9)),
    ([[np.nan, np.inf], [np.inf, .9]], .8, False, (1, 0, np.inf)),
    ([[np.nan, np.inf], [-np.inf, np.nan]], 0, True, None),
    ([[np.nan, -np.inf], [-np.inf, np.nan]], -np.inf, False, (1, 0, -np.inf)),
])
def test_best_match_filters_before_selecting_first_maximum(monkeypatch, scores, threshold, ignore_inf, expected):
    monkeypatch.setattr(cv2, 'matchTemplate', lambda *args, **kwargs: np.array(scores, dtype=np.float32))
    result = match_template(np.zeros((3, 3), np.uint8), np.zeros((2, 2), np.uint8),
                            threshold, ignore_inf=ignore_inf)
    if expected is None:
        assert result.max is None and list(result) == []
    else:
        x, y, confidence = expected
        assert len(result) == 1
        assert (result.max.x, result.max.y, result.max.w, result.max.h) == (x, y, 2, 2)
        assert result.max.confidence == pytest.approx(confidence)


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
