import logging
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication



def test_installed_runtime_preserves_settings_and_refreshes_assets(tmp_path, monkeypatch):
    from src.runtime.startup import prepare_runtime_directory
    from onedragon.utils import os_utils
    installation = tmp_path / 'Program Files' / 'ok-zzz'
    installation.mkdir(parents=True)
    exe = installation / 'ok-zzz.exe'
    exe.write_bytes(b'')
    for name, content in {'config/00/game.yml': 'game_path: custom',
                          'configs/devices.json': '{"selected": "saved"}',
                          'config/auto_battle/default.sample.yml': 'template: true',
                          'assets/game_data/data.yml': 'old resource'}.items():
        path = installation / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(exe))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'user'))
    monkeypatch.chdir(tmp_path)
    previous = os_utils._work_dir
    try:
        work = prepare_runtime_directory()
        assert os_utils.get_work_dir() == str(work.resolve())
        game = work / 'config/00/game.yml'
        game.write_text('game_path: changed', encoding='utf-8')
        downloaded = work / 'assets/models/downloaded/model.onnx'
        downloaded.parent.mkdir(parents=True)
        downloaded.write_bytes(b'downloaded model')
        (installation / 'assets/game_data/data.yml').write_text('updated resource', encoding='utf-8')
        prepare_runtime_directory()
        assert game.read_text(encoding='utf-8') == 'game_path: changed'
        assert (work / 'configs/devices.json').read_text(encoding='utf-8') == '{"selected": "saved"}'
        assert (work / 'assets/game_data/data.yml').read_text(encoding='utf-8') == 'updated resource'
        assert downloaded.read_bytes() == b'downloaded model'
        assert (installation / 'config/00/game.yml').read_text(encoding='utf-8') == 'game_path: custom'
        from src.runtime.startup import ensure_output_streams
        monkeypatch.setattr(sys, 'stdout', None)
        monkeypatch.setattr(sys, 'stderr', None)
        ensure_output_streams()
        stream = sys.stdout
        try:
            print('PER_USER_STARTUP_OK')
            assert (work / 'logs/startup.log').read_text(encoding='utf-8') == 'PER_USER_STARTUP_OK\n'
        finally:
            stream.close()
        assert not (installation / 'logs').exists()
    finally:
        os_utils.set_work_dir(previous)


def test_source_startup_keeps_project_directory(monkeypatch, tmp_path):
    import os
    from src.runtime.startup import prepare_runtime_directory
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    monkeypatch.chdir(tmp_path)
    assert prepare_runtime_directory() is None
    assert os.getcwd() == str(tmp_path)


def test_source_startup_prepares_repository_for_relative_configs(monkeypatch, tmp_path):
    import os
    from src.runtime.startup import prepare_source_directory

    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    monkeypatch.chdir(tmp_path)
    root = prepare_source_directory()

    assert root == Path(__file__).resolve().parents[1]
    assert Path.cwd() == root

def test_windowed_startup_keeps_diagnostics_with_missing_stdio(tmp_path, monkeypatch):
    from src.runtime.startup import ensure_output_streams
    monkeypatch.setattr(sys, 'stdout', None)
    monkeypatch.setattr(sys, 'stderr', None)
    path = tmp_path / 'logs/startup.log'
    ensure_output_streams(path)
    stream = sys.stdout
    try:
        print('STARTUP_OK')
        handler = logging.StreamHandler(sys.stderr)
        handler.handle(logging.LogRecord('startup', logging.ERROR, __file__, 1, 'TEST_ERROR', (), None))
        stream.flush()
        assert path.read_text(encoding='utf-8') == 'STARTUP_OK\nTEST_ERROR\n'
    finally:
        stream.close()


def test_existing_console_output_is_preserved(monkeypatch):
    from src.runtime.startup import ensure_output_streams
    output, error = Mock(), Mock()
    monkeypatch.setattr(sys, 'stdout', output)
    monkeypatch.setattr(sys, 'stderr', error)
    ensure_output_streams()
    assert sys.stdout is output and sys.stderr is error


def test_standalone_update_has_no_worker_or_error(monkeypatch):
    from src.runtime.startup import install_update_compat
    from ok.ui.qt.about.UpdateCard import UpdateCard
    from ok.ui.qt.MainWindow import MainWindow
    qt = QApplication.instance() or QApplication([])
    install_update_compat()
    module = SimpleNamespace(pyappify_version=None, get_version_list=Mock(side_effect=RuntimeError('unsupported')))
    card = UpdateCard('0.1.0', module)
    try:
        card.check_for_updates()
        window = SimpleNamespace(about_tab=SimpleNamespace(update_card=card), update_check_timer=None)
        MainWindow._schedule_update_check(window)
        module.get_version_list.assert_not_called()
        assert window.update_check_timer is None
        assert not card.check_button.isEnabled()
        assert not card.update_button.isEnabled()
        assert not card._busy
        assert '独立安装版' in card.status_label.text()
    finally:
        card.deleteLater()
        qt.processEvents()


def test_launcher_managed_update_remains_available(monkeypatch):
    from src.runtime.startup import install_update_compat
    from ok.ui.qt.about.UpdateCard import UpdateCard
    qt = QApplication.instance() or QApplication([])
    install_update_compat()
    module = SimpleNamespace(pyappify_version='1.0', get_version_list=Mock(return_value=[]))
    card = UpdateCard('0.1.0', module)
    try:
        operations = []
        monkeypatch.setattr(card, '_run_in_background', lambda operation, *_: operations.append(operation))
        assert card.check_button.isEnabled()
        card.check_for_updates()
        assert len(operations) == 1
        assert operations[0]() == []
        module.get_version_list.assert_called_once()
    finally:
        card.deleteLater()
        qt.processEvents()


def test_launcher_shutdown_is_idempotent_after_confirmed_success(monkeypatch):
    import pyappify
    from src.runtime.startup import install_launcher_shutdown_compat
    calls = []
    monkeypatch.setattr(pyappify, 'kill_pyappify', lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    install_launcher_shutdown_compat()
    pyappify.kill_pyappify()
    pyappify.kill_pyappify()
    assert len(calls) == 1


def test_launcher_shutdown_retries_after_failure(monkeypatch):
    import pyappify
    from src.runtime.startup import install_launcher_shutdown_compat
    calls = []
    def kill(*args, **kwargs):
        calls.append(1)
        return len(calls) > 1
    monkeypatch.setattr(pyappify, 'kill_pyappify', kill)
    install_launcher_shutdown_compat()
    assert pyappify.kill_pyappify() is False
    assert pyappify.kill_pyappify() is True
    assert len(calls) == 2


def test_exit_callback_stops_existing_resources_once(monkeypatch):
    from ok import og
    from ok.util.handler import ExitEvent
    from src.globals import Globals
    from src.diagnostics.recorder import recorder
    task = SimpleNamespace(_stop_engine=Mock())
    context = SimpleNamespace(run_context=SimpleNamespace(stop_running=Mock()), after_app_shutdown=Mock())
    globals_ = Globals.__new__(Globals)
    globals_._shutdown_lock = threading.Lock()
    globals_._stopped = False
    globals_._context = context
    monkeypatch.setattr(og, 'executor', SimpleNamespace(trigger_tasks=[task]))
    stop_recording = Mock()
    monkeypatch.setattr(recorder, 'stop', stop_recording)
    event = ExitEvent()
    event.bind_stop(globals_)
    event.set()
    globals_.stop()
    task._stop_engine.assert_called_once()
    context.run_context.stop_running.assert_called_once()
    context.after_app_shutdown.assert_called_once()
    stop_recording.assert_called_once_with('程序退出', wait=True)


def test_exit_during_context_initialization_never_publishes_or_leaks_the_new_context(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from ok import og
    from src.globals import Globals
    from zzz_od.application import app_registry
    from zzz_od.context import zzz_context

    app = Globals.__new__(Globals)
    app._context, app._context_callbacks, app._stopped = None, [], False
    app._context_lock, app._shutdown_lock = threading.Lock(), threading.Lock()
    started, resume = threading.Event(), threading.Event()

    def initialize():
        started.set()
        assert resume.wait(3)

    context = SimpleNamespace(init=initialize, run_context=Mock(), after_app_shutdown=Mock(), controller=Mock())
    monkeypatch.setattr(og, 'executor', None)
    monkeypatch.setattr(zzz_context, 'ZContext', lambda **_: context)
    monkeypatch.setattr(app_registry, 'discover_factories', lambda _: None)
    monkeypatch.setattr(app, '_adopt_game_path', Mock())
    for name in ('src.diagnostics.recorder.recorder.stop', 'src.diagnostics.incident.collector.close',
                 'src.diagnostics.error_report.registry.close', 'src.runtime.window_resolution.restore_game_window'):
        monkeypatch.setattr(name, Mock())
    callback = Mock()
    app.when_context_ready(callback)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(lambda: app.context)
        try:
            assert started.wait(2)
            app.stop()
        finally:
            resume.set()
        with pytest.raises(RuntimeError, match='正在退出'):
            pending.result(timeout=2)
    app.stop()
    assert app.context_if_ready() is None
    callback.assert_not_called()
    context.after_app_shutdown.assert_called_once()
    context.controller.disconnect_virtual_gamepad_bus.assert_called_once()


def test_monitor_shutdown_failure_still_releases_controller_and_restores_window(monkeypatch):
    from src.globals import Globals
    from ok import og
    app = Globals.__new__(Globals)
    app._shutdown_lock, app._stopped = threading.Lock(), False
    app._stage_watchdog = Mock()
    app._stage_watchdog.stop.side_effect = RuntimeError('无法等待监控线程')
    app.live_debug = Mock()
    app.live_debug.stop.side_effect = OSError('停止失败')
    app._context = SimpleNamespace(run_context=Mock(), after_app_shutdown=Mock(), controller=Mock())
    monkeypatch.setattr(og, 'executor', None)
    for name in ('src.diagnostics.recorder.recorder.stop', 'src.diagnostics.incident.collector.close',
                 'src.diagnostics.error_report.registry.close'):
        monkeypatch.setattr(name, Mock())
    restore = Mock()
    monkeypatch.setattr('src.runtime.window_resolution.restore_game_window', restore)
    app.stop()
    app.stop()
    app.live_debug.stop.assert_called_once()
    app._context.controller.disconnect_virtual_gamepad_bus.assert_called_once()
    restore.assert_called_once()


def test_uninitialized_context_is_not_created_during_exit(monkeypatch):
    from zzz_od.context.zzz_context import ZContext
    context = ZContext.__new__(ZContext)
    context.after_app_shutdown()
    assert '_auto_battle_context' not in context.__dict__


def test_realtime_dodge_switch_waits_for_context_instead_of_building_it(monkeypatch, tmp_path):
    """Creating the assistant at startup used to build ZzzContext and the battle engine on the UI thread."""
    from ok import og
    from ok.util.config import Config
    from src.globals import Globals
    from src.tasks.auto_combat_task import AutoCombatTask
    import zzz_od.application.app_registry as registry
    import zzz_od.context.zzz_context as zzz_context
    app = Globals.__new__(Globals)
    app._context, app._context_lock, app._context_callbacks, app._stopped = None, threading.Lock(), [], False
    app._shutdown_lock = threading.Lock()
    monkeypatch.setattr(og, 'my_app', app)
    monkeypatch.setattr(og, 'executor', None)
    task = AutoCombatTask(executor=SimpleNamespace(scene=None, get_all_tasks=lambda: []), app=og.app)
    task.config = Config(type(task).__name__, task.default_config, folder=str(tmp_path), validator=task.validate)
    created = []

    class FakeContext:
        def __init__(self, **_):
            self.auto_battle_context = SimpleNamespace(realtime_dodge_enabled_provider=None)
            created.append(self)

        def init(self):
            pass

    monkeypatch.setattr(zzz_context, 'ZContext', FakeContext)
    monkeypatch.setattr(registry, 'discover_factories', lambda context: None)
    monkeypatch.setattr(Globals, '_adopt_game_path', staticmethod(lambda context: None))
    task.on_create()
    try:
        assert created == [] and app.context_if_ready() is None
        provider = app.context.auto_battle_context.realtime_dodge_enabled_provider
        assert provider() is True
        task.config['优先实时闪避'] = False
        assert provider() is False  # The switch is read live, not captured at creation.
    finally:
        task.on_destroy()


def test_audio_stop_precedes_executor_shutdown(monkeypatch):
    from zzz_od.auto_battle import auto_battle_dodge_context as module
    order = []
    dodge = module.AutoBattleDodgeContext.__new__(module.AutoBattleDodgeContext)
    dodge._audio_recorder = SimpleNamespace(stop_running=lambda: order.append('audio_stop'))
    dodge.event_listener = Mock()
    executor = Mock()
    executor.shutdown.side_effect = lambda **_: order.append('pool_shutdown')
    monkeypatch.setattr(module, '_dodge_check_executor', executor)
    dodge.after_app_shutdown()
    assert order == ['audio_stop', 'pool_shutdown']
    assert dodge.event_listener is None


@pytest.mark.parametrize('width', [700, 1200])
def test_short_update_status_is_not_broken_into_lines(width):
    from src.runtime.startup import install_update_compat
    from ok.ui.qt.about.UpdateCard import UpdateCard
    qt = QApplication.instance() or QApplication([])
    install_update_compat()
    module = SimpleNamespace(pyappify_version='1.0', get_version_list=Mock(return_value=[]))
    card = UpdateCard('0.2.2', module)
    try:
        card._set_version_controls_visible(True)
        card.resize(width, 200)
        card.show()
        label = card.status_label
        for text in ('已是最新版本。', '点击检查更新'):
            card._set_status(text)
            qt.processEvents()
            card.layout().activate()
            qt.processEvents()
            assert label.width() >= label.fontMetrics().horizontalAdvance(text)
            assert label.heightForWidth(label.width()) <= label.fontMetrics().lineSpacing() * 1.5
        card._set_status('检查失败：网络错误', error=True)
        assert label.toolTip() == '检查失败：网络错误'  # The wrapper keeps the framework's error styling.
    finally:
        card.close()
        card.deleteLater()
        qt.processEvents()


def test_quarantined_launcher_error_becomes_actionable_hint():
    from src.runtime.startup import LAUNCHER_MISSING_HINT, install_update_compat, update_status_text
    from ok.ui.qt.about.UpdateCard import UpdateCard
    raw = ('检查更新失败：PyAppify executable was not found. Set PYAPPIFY_EXECUTABLE to an existing '
           'executable or place <app_name>.exe between the working directory and the app root.')
    assert update_status_text(raw) == LAUNCHER_MISSING_HINT
    assert 'ok-zzz.exe' in LAUNCHER_MISSING_HINT and '安全软件' in LAUNCHER_MISSING_HINT
    assert update_status_text('检查更新失败：网络错误') == '检查更新失败：网络错误'
    qt = QApplication.instance() or QApplication([])
    install_update_compat()
    module = SimpleNamespace(pyappify_version='1.0', get_version_list=Mock(return_value=[]))
    card = UpdateCard('0.2.2', module)
    try:
        card._set_version_controls_visible(True)
        card._set_status(raw, error=True)
        assert card.status_label.text() == LAUNCHER_MISSING_HINT
        assert card.status_label.toolTip() == LAUNCHER_MISSING_HINT
    finally:
        card.close()
        card.deleteLater()
        qt.processEvents()
