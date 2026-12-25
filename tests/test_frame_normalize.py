from pathlib import Path
from collections import deque
import gc
import weakref

import cv2
import numpy as np
import pytest
from src.runtime import frame_geometry
from src.runtime.frame_geometry import bgra_view, copy_bgr, normalize_bgr


def test_large_frame_downscales_to_rgb_exactly(ctx):
    from zzz_od.yolo.flash_classifier import FlashClassifier
    frame = cv2.imread(str(Path(__file__).parent/'fixtures/combat_recording/yellow_warning.png'))
    large = cv2.resize(frame, (2560, 1440))
    out = normalize_bgr(large)
    expected = cv2.cvtColor(cv2.resize(large, (1920, 1080), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
    assert out.shape == (1080, 1920, 3)
    assert np.array_equal(out, expected)
    model = FlashClassifier(model_download_url='', model_name=ctx.model_config.flash_classifier, gpu=True)
    assert model.run(out).class_idx == 2


def test_channel_swap_and_gray_and_invalid_input():
    frame = np.full((1440, 2560, 3), [1, 2, 3], np.uint8)
    assert np.array_equal(normalize_bgr(frame)[0, 0], [3, 2, 1])
    assert normalize_bgr(np.zeros((1080, 1920), np.uint8)).shape == (1080, 1920, 3)
    assert normalize_bgr(None) is None


def _wgc_like(width, height):
    # ok-script WGC: packed BGRA copy, cropped by crop_image, alpha sliced off by get_frame.
    bgra = np.random.default_rng(width).integers(0, 256, (height + 40, width + 16, 4), np.uint8)
    return bgra[32:32 + height, 8:8 + width, :3]


def test_rgb_storage_waits_for_last_view_and_buffer_export(monkeypatch):
    spare = deque(maxlen=1)
    monkeypatch.setattr(frame_geometry, '_idle_rgb', spare)
    frame = normalize_bgr(_wgc_like(1920, 1080))
    owner = weakref.ref(frame.base)
    addr = frame.ctypes.data
    crop = frame[80:138, 100:290]
    export = np.frombuffer(frame.base, np.uint8)
    expected = crop.copy()
    del frame
    gc.collect()
    assert owner() is not None and not spare
    other = normalize_bgr(_wgc_like(1920, 1080))
    other[:] = 0
    assert other.ctypes.data != addr
    np.testing.assert_array_equal(crop, expected)
    del crop
    gc.collect()
    assert owner() is not None and not spare
    np.testing.assert_array_equal(export.reshape(1080, 1920, 3)[80:138, 100:290], expected)
    del export
    gc.collect()
    assert owner() is None and len(spare) == 1
    assert spare[0].ctypes.data == addr and not spare[0].any()
    reused = normalize_bgr(_wgc_like(1920, 1080))
    assert reused.ctypes.data == addr
    del other, reused
    gc.collect()
    assert len(spare) == 1 and not spare[0].any()


@pytest.mark.parametrize('size', [None, (853, 480), (640, 360), (417, 215)])
def test_bgr_snapshot_preserves_pixels_and_owns_storage(size):
    view = _wgc_like(1280, 720)
    plain = view.copy()
    expected = plain if size is None else cv2.resize(plain, size, interpolation=cv2.INTER_AREA)
    for frame in (view, plain):
        frame.setflags(write=False)
        snapshot = copy_bgr(frame, downscale_to=size)
        assert snapshot.flags.writeable and snapshot.flags.c_contiguous
        assert not np.shares_memory(snapshot, frame)
        np.testing.assert_array_equal(snapshot, expected)


@pytest.mark.parametrize('size', [(3840, 2160), (2560, 1440), (2048, 1152), (1920, 1080), (1280, 720)])
def test_strided_bgra_frame_matches_contiguous_normalization(size):
    view = _wgc_like(*size)
    assert bgra_view(view) is not None
    assert np.array_equal(normalize_bgr(view), normalize_bgr(np.ascontiguousarray(view)))


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_packaged_converter_matches_opencv_including_ties_and_padding(size, monkeypatch):
    if not (Path(__file__).parents[1] / 'flutter_ui/ok_zzz_pixels.dll').is_file():
        pytest.skip('Windows helper is built with the desktop application')
    assert frame_geometry._frame_converter() is not None
    view = _wgc_like(*size)
    # Alternate even and odd quotients at exact halves. The 4:3 area path
    # rounds to even, while the 2:1 path rounds up.
    view[:32] = np.tile(np.array([1, 0, 1, 2, 0, 1, 2, 1], np.uint8), size[0] // 8)[None, :, None]
    original = view.copy()
    view.setflags(write=False)
    expected = cv2.cvtColor(cv2.resize(original, (1920, 1080), interpolation=cv2.INTER_AREA),
                            cv2.COLOR_BGR2RGB)
    monkeypatch.setattr(frame_geometry, 'resize_for_recognition',
                        lambda *_: pytest.fail('unexpected fallback to OpenCV'))
    result = normalize_bgr(view)
    np.testing.assert_array_equal(result, expected)
    assert result.flags.c_contiguous and result.flags.writeable
    result[:] = 0
    np.testing.assert_array_equal(view, original)


@pytest.mark.parametrize('converter', [None, lambda *_: 0])
def test_missing_or_unsupported_converter_preserves_opencv_path(converter, monkeypatch):
    monkeypatch.setattr(frame_geometry, '_frame_converter', lambda: converter)
    view = _wgc_like(2560, 1440)
    np.testing.assert_array_equal(normalize_bgr(view), normalize_bgr(view.copy()))


def test_converter_only_sees_supported_positive_pitches(monkeypatch):
    monkeypatch.setattr(frame_geometry, '_frame_converter', lambda: pytest.fail('invalid native layout'))
    view = _wgc_like(2560, 1440)
    for frame, size in ((view[::-1], (1920, 1080)), (view, (640, 360)), (view[1:], (1920, 1080))):
        np.testing.assert_array_equal(normalize_bgr(frame, *size), normalize_bgr(frame.copy(), *size))


def test_packed_half_scale_matches_original_order_for_odd_width_and_rounding_ties():
    view = _wgc_like(202, 114)
    view[::2, ::2] = 2
    view[1::2] = 0
    view[::2, 1::2] = 0
    view[:, 50:] = _wgc_like(152, 114)
    view.setflags(write=False)
    original = cv2.cvtColor(bgra_view(view), cv2.COLOR_BGRA2RGB)
    expected = cv2.resize(original, (101, 57), interpolation=cv2.INTER_AREA)
    result = normalize_bgr(view, 101, 57)
    np.testing.assert_array_equal(result, expected)
    assert result.flags.writeable and not np.shares_memory(result, view)


def test_view_without_trailing_alpha_byte_uses_plain_path():
    height, width = 720, 1280
    buffer = np.random.default_rng(3).integers(0, 256, height * width * 4 - 1, np.uint8)
    view = np.lib.stride_tricks.as_strided(buffer, (height, width, 3), (width * 4, 4, 1))
    assert bgra_view(view) is None
    assert np.array_equal(copy_bgr(view), view)
    assert np.array_equal(normalize_bgr(view), normalize_bgr(np.ascontiguousarray(view)))
