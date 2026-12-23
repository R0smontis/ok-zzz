"""Project-owned ONNX OCR backend; keep ok-script and onnxocr unchanged."""
from contextlib import contextmanager
import logging
from pathlib import Path
from time import perf_counter

import numpy as np
from onnxocr.onnx_paddleocr import ONNXPaddleOcr
from onnxocr.predict_base import PredictBase
from onnxocr.predict_det import TextDetector
from onnxocr.predict_rec import TextRecognizer
from onnxocr.predict_cls import TextClassifier
from onedragon.utils import gpu_executor
from src.runtime.inference import ManagedSession, gpu_requested

log = logging.getLogger(__name__)
_DML = 'DmlExecutionProvider'
# PP-OCRv5 预处理后的 NCHW，只匹配原始输入，不再缩放或补边。
UPDATE_SHAPE = (1, 3, 64, 384)
RESULT_SHAPE = (1, 3, 128, 352)
_LONG_APPS = frozenset({
    'one_dragon', 'charge_plan', 'lost_void', 'withered_domain', 'world_patrol',
    'shiyu_defense', 'notorious_hunt', 'intel_board', 'bagel',
})


class _DetectorSession(ManagedSession):
    """Compile at most two optional DirectML graphs per detector, outside combat."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Releasing a DML graph while sibling sessions are live caused a native
        # crash on their next Run (ORT 1.24.4). Keep even rejected graphs alive
        # with the detector. Only routing and counters are task-local.
        self._graphs = {}
        self._disabled = set()
        self._fixed = {}
        self.fixed_hits = {}

    def _prepare(self, dynamic, shapes):
        # Already on the shared GPU worker. Never acquire the OCR matcher lock here.
        tensor, = dynamic.get_inputs()
        if tensor.type != 'tensor(float)' or not any(isinstance(d, str) for d in tensor.shape):
            return {}
        fixed = {}
        for shape in shapes:
            key = (tensor.name, shape)
            if key in self._disabled:
                continue
            if key in self._graphs:
                fixed[key] = self._graphs[key]
                continue
            try:
                overrides = {d: size for d, size in zip(tensor.shape, shape, strict=True) if isinstance(d, str)}
                session = self._create(_DML, dimension_overrides=overrides)
                self._graphs[key] = session
                if _DML not in session.get_providers() or tuple(session.get_inputs()[0].shape) != shape:
                    raise RuntimeError('固定尺寸或 DirectML 未生效')
                # Reject even small numerical changes before publishing a graph.
                probe = np.random.default_rng(0).uniform(-2, 2, shape).astype(np.float32)
                feed = {tensor.name: probe}
                expected, = dynamic.run(None, feed)
                actual, = session.run(None, feed)
                if (actual.dtype != expected.dtype or not np.array_equal(expected, actual)
                        or not np.isfinite(actual).all()):
                    raise RuntimeError('检测热图与动态会话不一致')
                fixed[key] = session
            except Exception as exc:
                self._disabled.add(key)
                log.warning('OCR 检测 %s 预热失败，保留动态推理：%s', shape, exc)
        return fixed

    @contextmanager
    def fixed_shapes(self, *, include_result):
        dynamic = self.session
        if self._fixed or _DML not in dynamic.get_providers():
            yield
            return
        shapes = (UPDATE_SHAPE, RESULT_SHAPE) if include_result else (UPDATE_SHAPE,)
        started = perf_counter()
        try:
            fixed = gpu_executor.run_sync(self._prepare, dynamic, shapes)
            if fixed and self.session is dynamic:
                self.fixed_hits = dict.fromkeys(shapes, 0)
                self._fixed = fixed
                log.info('OCR 固定检测尺寸 %s，预热 %.0f ms', list(fixed), (perf_counter() - started) * 1000)
        except Exception as exc:
            log.warning('OCR 固定尺寸初始化失败，保留动态推理：%s', exc)
        try:
            yield
        finally:
            self._fixed = {}
            if self.fixed_hits:
                log.info('OCR 固定尺寸检测命中次数 %s', self.fixed_hits)
                self.fixed_hits = {}

    @staticmethod
    def _input_key(feed):
        if isinstance(feed, dict) and len(feed) == 1:
            name, value = next(iter(feed.items()))
            if isinstance(value, np.ndarray) and value.dtype == np.float32:
                return name, value.shape
        return None

    def _run(self, session, output_names, input_feed, **kwargs):
        fixed, hits = self._fixed, self.fixed_hits
        key = self._input_key(input_feed) if fixed else None
        specialized = fixed.get(key)
        if specialized is not None and _DML in session.get_providers():
            try:
                result = gpu_executor.run_session(specialized, output_names, input_feed, **kwargs)
            except Exception as exc:
                fixed.pop(key, None)
                self._disabled.add(key)
                log.warning('OCR 检测 %s 失败，停用该尺寸并改用动态推理：%s', key, exc)
            else:
                if key[1] in hits:
                    hits[key[1]] += 1
                return result
        return super()._run(session, output_names, input_feed, **kwargs)


class GpuPredictBase(PredictBase):
    session_type = ManagedSession

    def __init__(self, model_dir, use_openvino=False, use_npu=False, logger=None, *args):
        self.is_openvino = False
        self.session = self.session_type(model_dir, gpu=True, label=f'OCR-{Path(model_dir).parent.name}')


class GpuTextDetector(TextDetector, GpuPredictBase):
    session_type = _DetectorSession


class GpuTextRecognizer(TextRecognizer, GpuPredictBase):
    pass


class GpuTextClassifier(TextClassifier, GpuPredictBase):
    pass


class GpuPaddleOcr(ONNXPaddleOcr):
    def __init__(self, **kwargs):
        kwargs.update(use_openvino=False, use_npu=False)
        super().__init__(**kwargs)

    def _initialize_models(self, params):
        self.text_detector = GpuTextDetector(params)
        self.text_recognizer = GpuTextRecognizer(params)
        self.use_angle_cls = params.use_angle_cls
        self.drop_score = params.drop_score
        if self.use_angle_cls:
            self.text_classifier = GpuTextClassifier(params)
        self.args = params
        self.crop_image_res_index = 0


@contextmanager
def application_ocr(app_id, get_ocr_lib):
    """Prepare graphs before a long application starts, never on an OCR frame."""
    lib = None
    if app_id in _LONG_APPS and get_ocr_lib is not None:
        try:
            lib = get_ocr_lib()
        except Exception as exc:
            log.warning('OCR 预热不可用，首次识别时重试：%s', exc)
    if not isinstance(lib, GpuPaddleOcr):
        yield
        return
    with lib.text_detector.session.fixed_shapes(include_result=app_id == 'bagel'):
        yield


def install_gpu_ocr():
    """幂等：main.py 在 OCR 初始化前调用一次，Globals 再次调用只重复线程限制。"""
    from src.runtime.performance_policy import limit_loaded_blas
    limit_loaded_blas()
    import cv2
    # Agent checks already run concurrently; avoid a full OpenCV worker pool
    # per recognition operation, which otherwise oversubscribes CPU cores.
    cv2.setNumThreads(2)
    from ok.task.TaskExecutor import TaskExecutor
    if getattr(TaskExecutor._create_ocr_lib, '_zzz_gpu', False) is True:
        return
    original = TaskExecutor._create_ocr_lib

    def create(executor, name):
        options = executor.config['ocr'][name]
        if options.get('lib') != 'onnxocr' or not gpu_requested():
            return original(executor, name)
        params = dict(options.get('params') or {})
        params.update(use_angle_cls=False)
        return GpuPaddleOcr(**params)
    create._zzz_gpu = True
    TaskExecutor._create_ocr_lib = create
