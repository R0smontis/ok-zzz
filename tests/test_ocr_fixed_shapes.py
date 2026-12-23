"""Offline safeguards for application-scoped PP-OCRv5 DirectML detection."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.utils import gpu_executor
from src.runtime import inference
from src.runtime.gpu_ocr import GpuPaddleOcr, RESULT_SHAPE, UPDATE_SHAPE, application_ocr

DML = 'DmlExecutionProvider'
CPU = 'CPUExecutionProvider'
SYMBOLS = ('batch', 3, 'height', 'width')


@pytest.fixture
def backend(monkeypatch):
    state = SimpleNamespace(provider=DML, created=[], failures={})

    def options():
        overrides = {}
        return SimpleNamespace(overrides=overrides, add_session_config_entry=Mock(),
                               add_free_dimension_override_by_name=overrides.__setitem__)

    class Session:
        def __init__(self, path, *, sess_options, providers):
            self.provider = providers[0][0] if isinstance(providers[0], tuple) else providers[0]
            self.shape = tuple(sess_options.overrides.get(dim, dim) for dim in SYMBOLS)
            self.calls = []
            if self.provider == DML:
                assert gpu_executor.is_executor_thread()
                assert sess_options.enable_mem_pattern is False
                assert providers[0][1] == {'device_id': '1'}
            if sess_options.overrides:
                assert 'det' in str(path)
                failure = state.failures.get(self.shape)
                if failure == 'init':
                    raise RuntimeError('compile failed')
                if failure == 'provider':
                    self.provider = CPU
                if failure == 'dimensions':
                    self.shape = SYMBOLS
            state.created.append(self)

        def get_providers(self):
            return [self.provider]

        def get_inputs(self):
            return [SimpleNamespace(name='x', type='tensor(float)', shape=self.shape)]

        def get_outputs(self):
            return [SimpleNamespace(name='out')]

        def run(self, names, feed, **kwargs):
            if self.provider == DML:
                assert gpu_executor.is_executor_thread()
            self.calls.append((names, feed))
            failure = state.failures.get(self.shape) if self.provider == DML else None
            if failure == 'run':
                raise RuntimeError('device lost')
            result = np.array([1.0], np.float32)
            if failure == 'drift':
                result[0] += np.finfo(np.float32).eps
            return [result]

    monkeypatch.setattr(inference.ort, 'SessionOptions', options)
    monkeypatch.setattr(inference.ort, 'InferenceSession', Session)
    monkeypatch.setattr(inference.ort, 'get_available_providers', lambda: [state.provider, CPU])
    monkeypatch.setattr(inference, 'directml_adapter', lambda: {'device_id': 1, 'name': 'test GPU'})
    return state


def feed(shape=UPDATE_SHAPE, dtype=np.float32):
    return {'x': np.zeros(shape, dtype)}


@pytest.mark.parametrize('app', ['auto_battle', 'dodge_assistant', 'commission_assistant', 'email', 'unknown'])
def test_short_and_resident_apps_leave_ocr_lazy(app):
    getter = Mock()
    with application_ocr(app, getter):
        pass
    getter.assert_not_called()


@pytest.mark.parametrize('provider', [CPU, 'CUDAExecutionProvider'])
def test_other_providers_keep_only_original_sessions(backend, provider):
    backend.provider = provider
    lib = GpuPaddleOcr(use_angle_cls=False)
    with application_ocr('bagel', lambda: lib):
        lib.text_detector.run(None, feed())
    assert len(backend.created) == 2
    assert len(backend.created[0].calls) == 1


def test_only_exact_detector_inputs_use_warmed_graphs(backend):
    lib = GpuPaddleOcr(use_angle_cls=True)
    det = lib.text_detector
    original = det.session.session
    assert len(backend.created) == 3
    det.run(None, feed())
    with application_ocr('bagel', lambda: lib):
        update, result = backend.created[3:]
        assert (update.shape, result.shape) == (UPDATE_SHAPE, RESULT_SHAPE)
        assert len(update.calls) == len(result.calls) == 1
        assert update.calls[0][1] is original.calls[1][1]
        data = feed()
        det.run(['out'], data)
        assert update.calls[-1][1] is data
        det.run(None, feed(RESULT_SHAPE))
        for other in (feed((1, 3, 64, 352)), feed(dtype=np.float16), {'other': data['x']},
                      {**data, 'y': data['x']}, {}):
            det.run(None, other)
            assert original.calls[-1][1] is other
        for predictor in (lib.text_recognizer, lib.text_classifier):
            predictor.run(None, data)
            assert predictor.session.session.calls[-1][1] is data
        assert len(update.calls) == len(result.calls) == 2
        assert det.session.fixed_hits == {UPDATE_SHAPE: 1, RESULT_SHAPE: 1}
    det.run(None, data)
    assert original.calls[-1][1] is data
    assert not det.session._fixed and len(backend.created) == 5


@pytest.mark.parametrize('failure', ['init', 'provider', 'dimensions', 'drift', 'run'])
def test_bad_graph_does_not_disable_other_sizes_or_recompile(backend, failure):
    lib = GpuPaddleOcr(use_angle_cls=False)
    backend.failures[UPDATE_SHAPE] = failure
    det = lib.text_detector
    with application_ocr('bagel', lambda: lib):
        created = len(backend.created)
        for _ in range(2):
            data = feed()
            det.run(None, data)
            assert det.session.session.calls[-1][1] is data
            det.run(None, feed(RESULT_SHAPE))
        assert det.session.fixed_hits == {UPDATE_SHAPE: 0, RESULT_SHAPE: 2}
        assert det.session.get_providers() == [DML] and len(backend.created) == created
    with application_ocr('bagel', lambda: lib):
        det.run(None, feed())
        assert not det.session.fixed_hits[UPDATE_SHAPE] and len(backend.created) == created


def test_graphs_survive_task_switches_but_routing_does_not(backend):
    lib = GpuPaddleOcr(use_angle_cls=False)
    det = lib.text_detector
    for app, expected_graphs in [('one_dragon', 1), ('bagel', 2), ('charge_plan', 2), ('bagel', 2)]:
        with application_ocr(app, lambda: lib):
            det.run(None, feed())
            det.run(None, feed(RESULT_SHAPE))
            assert det.session.fixed_hits[UPDATE_SHAPE] == 1
            assert det.session.fixed_hits.get(RESULT_SHAPE, 0) == int(app == 'bagel')
        assert not det.session._fixed and not det.session.fixed_hits
        assert len(backend.created) == 2 + expected_graphs
        assert list(det.session._graphs.values()) == backend.created[2:]
        data = feed()
        det.run(None, data)
        assert det.session.session.calls[-1][1] is data


def test_runtime_failure_retries_dynamic_then_existing_cpu_policy(backend):
    lib = GpuPaddleOcr(use_angle_cls=False)
    det = lib.text_detector
    with application_ocr('bagel', lambda: lib):
        original, _, update, result = backend.created
        backend.failures[UPDATE_SHAPE] = 'run'
        data = feed()
        det.run(None, data)
        assert original.calls[-1][1] is update.calls[-1][1] is data
        assert det.session.get_providers() == [DML]
        backend.failures[SYMBOLS] = 'run'
        det.run(None, data)
        assert len(update.calls) == 2  # One probe and one failed call.
        cpu = det.session.session
        assert cpu.get_providers() == [CPU] and cpu.calls[-1][1] is data
        det.run(None, feed(RESULT_SHAPE))
        assert len(cpu.calls) == 2 and len(result.calls) == 1
        assert len(backend.created) == 5


@pytest.mark.parametrize('login', [False, True])
def test_outer_application_prepares_after_window_check_and_deactivates_on_error(backend, monkeypatch, login):
    from zzz_od.application import zzz_application as apps

    lib = GpuPaddleOcr(use_angle_cls=False)
    app = apps.ZApplication.__new__(apps.ZApplication)
    app.app_id = 'one_dragon'
    child = apps.ZApplication.__new__(apps.ZApplication)
    child.app_id = 'charge_plan'
    run = SimpleNamespace(current_application=app, is_context_stop=False)
    app.ctx = child.ctx = SimpleNamespace(run_context=run, _get_ocr_lib=Mock(return_value=lib))
    app.screenshot = child.screenshot = lambda: object()
    ready = SimpleNamespace(is_success=True)
    monkeypatch.setattr(apps.Application, 'check_game_window', lambda _: ready)
    monkeypatch.setattr(apps.Application, 'open_and_enter_game', lambda _: ready)
    monkeypatch.setattr(apps.game_startup, 'startup_seconds', lambda _: None)
    monkeypatch.setattr(apps.game_startup, 'mark_game_entered', Mock())
    monkeypatch.setattr(apps, 'at_title_screen', lambda *_: False)
    monkeypatch.setattr(apps, 'update_message_visible', lambda *_: False)

    def execute(current):
        if current is app:
            assert len(backend.created) == 2
            assert (current.open_and_enter_game() if login else current.check_game_window()) is ready
            assert backend.created[-1].shape == UPDATE_SHAPE
            assert child.execute() is ready
            current.check_game_window()
            app.ctx._get_ocr_lib.assert_called_once_with()
            assert len(backend.created) == 3
            assert lib.text_detector.session.fixed_hits == {UPDATE_SHAPE: 1}
            raise RuntimeError('app failed')
        assert current.check_game_window() is ready
        lib.text_detector.run(None, feed())
        return ready

    monkeypatch.setattr(apps.Application, 'execute', execute)
    with pytest.raises(RuntimeError, match='app failed'):
        app.execute()
    assert not lib.text_detector.session._fixed and app._ocr_scope is None


def test_ocr_getter_error_does_not_swallow_task_exception():
    with pytest.raises(ValueError, match='task error'):
        with application_ocr('bagel', Mock(side_effect=RuntimeError('not ready'))):
            raise ValueError('task error')


@pytest.mark.parametrize('stop', [False, True])
def test_run_context_deactivates_graphs_on_completion_or_stop(backend, monkeypatch, stop):
    from onedragon.base.operation.application.application_run_context import ApplicationRunContext, RunFinishReason
    from onedragon.base.operation.operation_node import operation_node
    from zzz_od.application import zzz_application as apps

    lib = GpuPaddleOcr(use_angle_cls=False)
    ctx = SimpleNamespace(is_game_window_ready=True, current_instance_idx=1, controller=Mock(),
                          screen_loader=Mock(), dispatch_event=Mock(), unlisten_all_event=Mock(),
                          _get_ocr_lib=lambda: lib)
    ctx.run_context = ApplicationRunContext(ctx)
    observed = []

    class OfflineApp(apps.ZApplication):
        @operation_node(name='识别', is_start_node=True, screenshot_before_round=False)
        def check(self):
            lib.text_detector.run(None, feed(RESULT_SHAPE))
            observed.append(lib.text_detector.session.fixed_hits.copy())
            if stop:
                ctx.run_context.stop_running()
            return self.round_success()

    app = OfflineApp(ctx, 'bagel', op_name='回放', op_to_enter_game=Mock())
    monkeypatch.setattr(ctx.run_context, 'get_application', lambda *_: app)
    monkeypatch.setattr(app, 'screenshot', lambda: object())
    monkeypatch.setattr(apps.game_startup, 'startup_seconds', lambda _: None)
    monkeypatch.setattr(apps, 'at_title_screen', lambda *_: False)
    monkeypatch.setattr(apps, 'update_message_visible', lambda *_: False)
    result = ctx.run_context.run_application('bagel')
    assert result.finish_reason == (RunFinishReason.STOPPED if stop else RunFinishReason.COMPLETED)
    assert observed == [{UPDATE_SHAPE: 0, RESULT_SHAPE: 1}]
    assert not lib.text_detector.session._fixed
