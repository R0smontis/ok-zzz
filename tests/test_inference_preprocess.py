"""Model inputs retain pixels, padding, layout and numeric precision."""
import cv2
import numpy as np
import pytest

from onedragon.yolo.onnx_utils import scale_input_image_u


@pytest.mark.parametrize('shape,target', [
    ((108, 192), (64, 64)),
    ((192, 108), (64, 64)),
    ((32, 32), (32, 32)),
    ((17, 29), (63, 47)),
    ((84, 147), (49, 31)),   # 3x downscale with bottom padding
    ((195, 105), (65, 69)),  # rounded target width
    ((85, 145), (29, 17)),   # 5x downscale without padding
    ((109, 192), (64, 64)),  # only the width divides exactly
    ((128, 192), (96, 96)),  # even steps need interpolation
])
@pytest.mark.parametrize('dtype', [np.uint8, np.float32, np.uint16])
@pytest.mark.parametrize('layout', ['packed', 'bgra_view', 'reversed_rows', 'reversed_channels'])
def test_letterbox_preserves_exact_model_input(shape, target, dtype, layout):
    base = np.random.default_rng(91).integers(0, 256, (*shape, 4), dtype=np.uint8).astype(dtype)
    image = base[:, :, :3]
    if layout == 'packed':
        image = np.ascontiguousarray(image)
    elif layout == 'reversed_rows':
        image = image[::-1]
    elif layout == 'reversed_channels':
        image = image[:, :, ::-1]
    original = image.copy()
    image.setflags(write=False)
    width, height = target
    ratio = min(height / shape[0], width / shape[1])
    sh, sw = int(round(shape[0] * ratio)), int(round(shape[1] * ratio))
    if (height, width) == shape:
        expected_image = image
    else:
        expected_image = np.full((height, width, 3), 114, dtype=np.uint8)
        expected_image[:sh, :sw] = cv2.resize(image, (sw, sh), interpolation=cv2.INTER_LINEAR)
    expected = np.empty((1, 3, height, width), dtype=np.float32)
    expected[0] = expected_image.transpose(2, 0, 1)
    expected /= np.float32(255)

    tensor, actual_h, actual_w = scale_input_image_u(image, width, height)

    np.testing.assert_array_equal(tensor, expected)
    np.testing.assert_array_equal(image, original)
    assert (actual_h, actual_w) == (sh, sw)
    assert tensor.dtype == np.float32
    assert tensor.flags.c_contiguous
    assert not np.shares_memory(tensor, image)


def test_all_byte_values_keep_exact_normalization():
    image = np.repeat(np.arange(256, dtype=np.uint8).reshape(16, 16, 1), 3, axis=2)
    expected = image.transpose(2, 0, 1).astype(np.float32) / np.float32(255)
    tensor, _, _ = scale_input_image_u(image, 16, 16)
    np.testing.assert_array_equal(tensor[0], expected)


def test_input_reuse_rewrites_changed_padding_and_preserves_sources():
    out = np.full((1, 3, 64, 64), np.nan, np.float32)
    rng = np.random.default_rng(702)
    for h, w in [(108, 192), (192, 108), (64, 64), (67, 33)]:
        frame = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        expected, sh, sw = scale_input_image_u(frame, 64, 64)
        result, actual_h, actual_w = scale_input_image_u(frame, 64, 64, out=out)
        assert result is out and (actual_h, actual_w) == (sh, sw)
        np.testing.assert_array_equal(result, expected)
    image = out.reshape(64, 64, 3)
    before = image.copy()
    result, _, _ = scale_input_image_u(image, 64, 64, out=out)
    assert not np.shares_memory(result, image)
    np.testing.assert_array_equal(image, before)


def test_classifier_reuses_only_finished_inputs_and_discards_failed_calls(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from onedragon.yolo.yolov8_onnx_cls import Yolov8Classifier
    from onedragon.yolo.onnx_model_loader import OnnxModelLoader

    monkeypatch.setattr(OnnxModelLoader, '__init__', lambda self, **kwargs: None)
    model = Yolov8Classifier('test', '', '', keep_result_seconds=0)
    model.onnx_input_width = model.onnx_input_height = 64
    entered, release = threading.Event(), threading.Event()
    seen = []

    def infer(tensor):
        seen.append(tensor)
        if len(seen) == 2:
            before = tensor.copy()
            entered.set()
            assert release.wait(5)
            np.testing.assert_array_equal(tensor, before)
        if len(seen) == 4:
            raise ValueError('inference failed')
        return [np.array([[0., 1.]])]

    model.inference = infer
    image = np.full((64, 64, 3), 71, np.uint8)
    assert model.run(image).class_idx == 1
    assert not seen[0].any()
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(model.run, image)
        try:
            assert entered.wait(5)
            model.run(255 - image)
            assert seen[0] is seen[1]
            assert not np.shares_memory(seen[1], seen[2])
        finally:
            release.set()
        first.result(timeout=5)
    assert len(model._idle_inputs) == 1
    assert not seen[1].any() and not seen[2].any()
    with pytest.raises(ValueError, match='inference failed'):
        model.run(image)
    model.run(image)
    assert seen[3] is not seen[4]
