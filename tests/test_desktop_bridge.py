"""The Flutter interface exercises these operations without a Windows UI."""
import json
import logging
import socket
import threading
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.desktop.bridge import Desktop
from src.desktop.forms import bagel_choices, fields, plan, save
from src.desktop.host import _serve
from src.tasks.plan_model import parse_charge_plans


@pytest.fixture
def windows_desktop():
    from src.config import config

    devices = [dict(device='windows', connected=flag) for flag in (1, 0, None)]
    desktop = object.__new__(Desktop)
    desktop.manager = SimpleNamespace(config={}, get_preferred_device=lambda: devices[0],
                                      get_devices=lambda: devices, get_preferred_capture=lambda: 'WGC')
    desktop.engine = SimpleNamespace(config=config,
                                     headless_app=SimpleNamespace(overlay_state=lambda: {'boxes': False}))
    desktop.executor = SimpleNamespace(current_task=None, paused=True)
    desktop.start = SimpleNamespace(starting=False)
    desktop.vigem_bus = 'running'
    desktop.tasks = {}
    desktop._status_sequence = 0
    desktop._bagel_status = ''
    desktop.updates = SimpleNamespace(status=lambda: {})
    desktop.live = None
    desktop.exporting = False
    return desktop


def test_live_bagel_estimates_replace_each_other_and_completion_remains(windows_desktop, monkeypatch):
    from src.runtime import logging_bridge
    from src.runtime.status_hub import status_hub
    poll, append = Mock(), Mock()
    monkeypatch.setattr(status_hub, 'current', poll)
    monkeypatch.setattr(logging_bridge, 'append_runtime_log', append)
    windows_desktop.executor.current_task = SimpleNamespace(app_id='bagel')
    windows_desktop.executor.trigger_tasks = []
    for i in (1, 2):
        poll.return_value = SimpleNamespace(sequence=i, kind='bagel_value', message=f'估值 {i}')
        assert windows_desktop.status()['liveStatus'] == {'bagel': f'估值 {i}'}
    append.assert_not_called()
    poll.return_value = SimpleNamespace(sequence=3, kind='bagel_target_done', message='目标已达成')
    assert not windows_desktop.status()['liveStatus']
    windows_desktop.status()
    append.assert_called_once_with('目标已达成', logging.INFO)


def test_device_list_uses_json_booleans_for_native_window_flags(windows_desktop):
    status = windows_desktop.status()
    current, disconnected, missing = status['devices']
    assert current['connected'] is status['connected'] is True
    assert disconnected['connected'] is missing['connected'] is False


@pytest.mark.parametrize('saved,expected', [
    ('windows', 'WGC'), (None, 'WGC'), ('obsolete', 'WGC'),
    ('WGC', 'WGC'), ('BitBlt_RenderFull', 'BitBlt_RenderFull'), ('BitBlt', 'BitBlt'),
])
def test_capture_selection_ignores_temporary_backend(windows_desktop, saved, expected):
    manager = windows_desktop.manager
    manager.get_preferred_capture = lambda: saved
    for backend, actual in [('BitBlt_True', 'BitBlt_RenderFull'), ('BitBlt_False', 'BitBlt'),
                            ('Windows Graphics Capture', 'WGC')]:
        manager.capture_method = SimpleNamespace(get_name=lambda: backend)
        status = windows_desktop.status()
        assert status['capture'] == expected
        assert status['activeCapture'] == actual
    manager.get_preferred_device = lambda: {'connected': False}
    assert windows_desktop.status()['activeCapture'] == expected


@pytest.mark.parametrize('how', ['flag', 'env', 'request'])
def test_desktop_monitor_only_starts_on_request(windows_desktop, monkeypatch, tmp_path, how):
    from src.live import request
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('sys.argv', ['ok-zzz'])
    monkeypatch.delenv(request.ENV_FLAG, raising=False)
    client = windows_desktop
    client.monitor = Mock()
    client.poll_monitor(launch=True)
    client.monitor.assert_not_called()
    if how == 'flag':
        monkeypatch.setattr('sys.argv', ['ok-zzz', request.LAUNCH_FLAG])
    elif how == 'env':
        monkeypatch.setenv(request.ENV_FLAG, '1')
    else:
        request.write_request(tmp_path / 'debug/live')
    client.poll_monitor(launch=how != 'request')
    client.poll_monitor()
    client.monitor.assert_called_once_with('monitor')
    assert not request.request_path(tmp_path / 'debug/live').exists()


def test_desktop_monitor_failed_start_can_be_retried(windows_desktop, monkeypatch, tmp_path, caplog):
    from src.live.request import write_request
    monkeypatch.chdir(tmp_path)
    client = windows_desktop
    client.monitor = Mock(side_effect=[OSError('busy'), None])
    for _ in range(2):
        write_request(tmp_path / 'debug/live')
        client.poll_monitor()
    assert '实时监控启动失败' in caplog.text
    assert client.monitor.call_count == 2


def test_driver_recheck_after_install_preserves_active_bus(monkeypatch, windows_desktop):
    from onedragon.base.controller.pc_button import pc_button_utils
    from src.desktop import bridge

    probe = Mock(return_value='running')
    monkeypatch.setattr(bridge, 'vigem_bus_status', probe)
    monkeypatch.setattr(pc_button_utils, '_VGAMEPAD_INSTALLED', False)
    windows_desktop.vigem_bus = 'missing'
    windows_desktop.manager.refresh = Mock()
    assert windows_desktop.status()['vigemBus'] == 'missing'
    probe.assert_not_called()
    assert windows_desktop.call({'action': 'checkVigemBus'})['vigemBus'] == 'running'
    assert pc_button_utils._VGAMEPAD_INSTALLED is None
    windows_desktop.manager.refresh.assert_not_called()
    monkeypatch.setattr(pc_button_utils, '_VGAMEPAD_INSTALLED', True)
    windows_desktop.call({'action': 'refresh'})
    assert pc_button_utils._VGAMEPAD_INSTALLED is True
    windows_desktop.manager.refresh.assert_called_once()
    assert probe.call_count == 2


def test_driver_link_opens_official_release_on_request_only(monkeypatch, windows_desktop):
    opened = Mock()
    monkeypatch.setattr('os.startfile', opened)
    windows_desktop.vigem_bus = 'missing'
    windows_desktop.status()
    opened.assert_not_called()
    windows_desktop.call({'action': 'link', 'id': 'vigembus'})
    opened.assert_called_once_with('https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0')


def test_appearance_preserves_existing_qt_preferences(monkeypatch, tmp_path):
    from src.desktop import appearance
    path = tmp_path / 'ui_config.json'
    monkeypatch.setattr(appearance, '_FILE', path)
    assert appearance.appearance() == {'theme': 'Auto', 'language': 'Auto'}
    path.write_text('{"MainWindow":{"DpiScale":1.25,"Language":"zh_CN"}}', encoding='utf8')
    appearance.save_appearance('theme', 'Dark')
    assert appearance.appearance() == {'theme': 'Dark', 'language': 'zh_CN'}
    assert json.loads(path.read_text(encoding='utf8'))['MainWindow']['DpiScale'] == 1.25
    with pytest.raises(ValueError):
        appearance.save_appearance('language', 'invalid')
    path.write_text('{', encoding='utf8')
    with pytest.raises(ValueError):
        appearance.save_appearance('theme', 'Light')
    assert path.read_text(encoding='utf8') == '{'


def test_log_split_survives_restart_and_invalid_sizes_are_ignored(monkeypatch, tmp_path):
    from src.desktop import appearance
    path = tmp_path / 'ui_config.json'
    monkeypatch.setattr(appearance, '_FILE', path)
    path.write_text('{"MainWindow":{"MenuRatio":-1,"Language":"en_US"}}', encoding='utf8')
    assert 'menuRatio' not in appearance.appearance()
    desktop = object.__new__(Desktop)
    assert desktop.call(dict(action='appearance', id='menuRatio', value=615)) == {}
    appearance.save_appearance('theme', 'Dark')
    for bad in (50, 980, 400.0, False, '470', None):
        with pytest.raises(ValueError):
            appearance.save_appearance('menuRatio', bad)
    assert appearance.appearance() == {'menuRatio': 615, 'language': 'en_US', 'theme': 'Dark'}


def test_game_preview_only_enables_boxes_on_explicit_request(monkeypatch):
    from src.desktop import preview
    desktop = object.__new__(Desktop)
    desktop.executor = object()
    capture = Mock(return_value='image')
    monkeypatch.setattr(preview, 'thumbnail', capture)
    for msg in ({}, {'boxes': 'false'}, {'boxes': False}, {'boxes': True}):
        assert desktop.call(dict(action='thumbnail', **msg)) == {'frame': 'image'}
        capture.assert_called_with(desktop.executor, msg.get('boxes') is True)


def test_capture_logs_show_the_selected_backend_without_lifecycle_messages(monkeypatch):
    from src.desktop import bridge
    records = [
        (0, logging.INFO, 'windows_graphics:start_or_stop start WGC capture'),
        (1, logging.INFO, 'update:use WGC capture'),
        (2, logging.INFO, 'windows_graphics:destroy windows capture'),
        (3, logging.WARNING, 'windows_graphics:start_or_stop failed'),
        (4, logging.INFO, 'update:use BitBlt_RenderFull capture render_full: True'),
    ]
    monkeypatch.setattr(bridge, 'take_runtime_logs', lambda: records)
    assert [row['text'] for row in bridge.display_logs()] == [
        '截图方式 · WGC', 'windows_graphics:start_or_stop failed', '截图方式 · BitBlt_RenderFull',
    ]


def test_status_log_is_redacted_and_sent_once(monkeypatch):
    from src.runtime import logging_bridge
    bridge = object.__new__(Desktop)
    bridge._notifications = deque()
    bridge.status = Mock(return_value={'paused': True})
    bridge.init = Mock(return_value={'tasks': []})
    bridge.live = SimpleNamespace(token='SESSIONVALUE')
    monkeypatch.setattr(logging_bridge, '_pending_logs', deque(maxlen=logging_bridge.LOG_CAPACITY))
    handler = logging_bridge.RuntimeStatusHandler()
    handler.handle(logging.LogRecord('ok', logging.INFO, __file__, 1, 'DeviceManager:update_pc_device pc_device: {}', (), None))
    handler.handle(logging.LogRecord('ok', logging.INFO, __file__, 1, '应用已启动', (), None))
    first, = bridge.call({'action': 'init'})['logs']
    assert first['text'] == '应用已启动' and first['level'] == logging.INFO
    assert len(first['time']) == 8
    handler.handle(logging.LogRecord('ok', logging.WARNING, __file__, 1,
                                     'token=PRIVATE_TOKEN UID=123456789 trace SESSIONVALUE', (), None))
    record, = bridge.call({'action': 'status'})['logs']
    assert record['level'] == logging.WARNING
    assert record['text'] == 'token=*** UID=*** trace ***'
    assert not bridge.call({'action': 'status'})['logs']


def test_desktop_only_delivers_successful_task_and_update_events_once(monkeypatch):
    from ok.core.events import EventBus
    from src.desktop import bridge
    from src.tasks.app_tasks import App_ChargePlan
    from onedragon.base.operation.application.application_run_context import RunFinishReason
    from ok import og

    bus = EventBus()
    monkeypatch.setattr(bridge, 'communicate', bus)
    monkeypatch.setattr(bridge, 'vigem_bus_status', lambda: 'running')
    engine = Mock(config={'version': '1.0.0'}, exit_event=threading.Event())
    engine.task_executor.get_all_tasks.return_value = []
    engine.global_config.get_all_visible_configs.return_value = []
    client = Desktop(engine)
    client.status = Mock(return_value={'paused': True})
    client.init = Mock(return_value={'tasks': []})
    monkeypatch.setattr(bridge, 'display_logs', lambda live: [])
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(context=Mock()))
    task = object.__new__(App_ChargePlan)
    task.name = '体力刷本'
    task.info = {}
    task.log_error = task.log_info = Mock()
    task.ctx.run_context.last_application_result = SimpleNamespace(status='已核验')

    def poll():
        return client.call({'action': 'status'}).get('notification')

    client.updates.on_available('v1.2.0')
    task.report_run_result(SimpleNamespace(finish_reason=RunFinishReason.COMPLETED))
    bus.task_done.emit(task)
    bus.task_done.emit(task)
    assert 'notification' not in client.call({'action': 'init'})
    assert poll() == '检测到新版本 v1.2.0'
    assert poll() == '任务已完成 · 体力刷本'
    assert poll() is None
    for reason in (RunFinishReason.STOPPED, RunFinishReason.FAILED, RunFinishReason.NOT_STARTED):
        task.report_run_result(SimpleNamespace(finish_reason=reason))
        bus.task_done.emit(task)
        assert poll() is None
    bus.task_done.emit(SimpleNamespace())
    assert poll() is None


def test_log_view_masks_session_and_bounds_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    desktop = object.__new__(Desktop)
    assert desktop.call({'action': 'log'}) == {'text': '暂无日志'}
    session = tmp_path / 'debug/live/session.json'
    session.parent.mkdir(parents=True)
    session.write_text('{"token":"SESSIONVALUE"}', encoding='utf-8')
    path = tmp_path / 'logs/ok-script.log'
    path.parent.mkdir()
    path.write_text('old\n' * 300 + 'session SESSIONVALUE\n输入:PRIVATE\n', encoding='utf-8')
    result = desktop.call({'action': 'log'})['text']
    assert len(result.splitlines()) == 250
    assert result.endswith('session ***\n输入:***')


def test_settings_never_return_credentials_and_keep_webhook_switch():
    owner = SimpleNamespace(default_config={'Telegram Bot Token': '', 'Enterprise WeChat Webhook Notification': False,
                            'Discord Webhook': '', '_internal': 0}, config_type={})
    values = {'Telegram Bot Token': 'abc123', 'Discord Webhook': 'secret-url',
              'Enterprise WeChat Webhook Notification': True}
    options = fields(owner, values)
    assert len(options) == 3
    assert options[0]['configured'] and options[0]['value'] == ''
    assert options[1]['value'] is True and not options[1]['secret']
    assert 'abc123' not in str(options) and 'secret-url' not in str(options)
    save(owner, values, {'Enterprise WeChat Webhook Notification': False})
    assert values['Telegram Bot Token'] == 'abc123'


def test_edits_validate_before_writing_and_restore_config_after_failed_apply():
    owner = SimpleNamespace(default_config={'a': 1, 'b': 'WGC'},
                            config_type={'b': {'type': 'drop_down', 'options': ['WGC', 'BitBlt']}})
    original = owner.config = dict(owner.default_config)
    for bad in [{'a': 2, 'b': 'invalid'}, {'a': False}, {'hidden': 1}]:
        with pytest.raises(ValueError):
            save(owner, original, bad)
    owner.apply_options = Mock(side_effect=ValueError('error'))
    with pytest.raises(ValueError, match='error'):
        save(owner, original, {'a': 3}, apply=True)
    assert original is owner.config and original == owner.default_config
    owner.running = True
    with pytest.raises(ValueError):
        save(owner, original, {'a': 2})
    assert original['a'] == 1


@pytest.mark.parametrize('hunt', [True, False])
def test_plan_defaults_can_be_saved(hunt):
    result = plan(hunt, None)
    assert result['choices']['mission_type_name']
    assert parse_charge_plans(json.dumps([result['row']]))[0]['plan_id'] == result['row']['plan_id']


def test_start_confirmation_and_task_controls():
    bridge = object.__new__(Desktop)
    bridge.start = Mock(starting=False)
    bridge.executor = Mock(trigger_tasks=[])
    task = Mock(first_run_alert='请确认', config={}, recording_controls=False)
    with pytest.raises(ValueError):
        bridge.task_command(task, 'start', False)
    bridge.start.start.assert_not_called()
    bridge.task_command(task, 'start', True)
    bridge.start.start.assert_called_once_with(task)
    assert task.config['_first_run_alert'] == '请确认'
    for action in ['pause', 'resume', 'stop']:
        bridge.task_command(task, action, False)
    task.pause.assert_called_once()
    task.disable.assert_called_once()
    bridge.executor.start.assert_called_once()


def test_map_choices_have_default_routes():
    from zzz_od.application.bagel.defs import MODE_RUN
    choices = bagel_choices({'mode': MODE_RUN})
    assert choices['route_override'][0]['value'] == ''
    assert choices['keycard_room'][0]['value'] == ''
    assert choices['difficulty']


def test_local_channel_requires_token_and_survives_validation_errors():
    bridge = Mock()
    bridge.call.side_effect = [ValueError('选项无效'), {'name': '序列任务'}]
    done = threading.Event()
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        address = server.getsockname()
        server.listen(1)
        worker = threading.Thread(target=_serve, args=(server, 'token', bridge, Mock(poll=lambda: None), done),
                                  daemon=True)
        worker.start()
        with socket.create_connection(address, timeout=3) as client:
            client.sendall(b'wrong\n')
            assert client.recv(1) == b''
        bridge.call.assert_not_called()
        with socket.create_connection(address, timeout=3) as client, client.makefile('rb') as reader:
            client.sendall(b'token\n{"action":"save"}\n{"action":"init"}\n')
            assert json.loads(reader.readline()) == {'error': '选项无效'}
            assert json.loads(reader.readline())['value']['name'] == '序列任务'
        assert done.wait(3)
        worker.join(3)
        assert not worker.is_alive()


def test_normal_window_close_does_not_create_incident(monkeypatch, caplog):
    from src.tasks import error_report_ui
    record = Mock()
    monkeypatch.setattr(error_report_ui, 'record_notification', record)
    desktop = object.__new__(Desktop)
    desktop.executor = Mock(current_task=None, paused=True)
    with caplog.at_level(logging.INFO, logger='ok'):
        desktop.notify('Game Exited', error=True)
        assert caplog.records[-1].levelno == logging.INFO
        desktop.executor = Mock(current_task=object(), paused=False)
        desktop.notify('Game Exited', error=True)
        assert caplog.records[-1].levelno == logging.WARNING
    record.assert_not_called()


def test_error_is_logged_locally_without_a_notification_feed(monkeypatch, caplog):
    from src.tasks import error_report_ui
    record = Mock()
    monkeypatch.setattr(error_report_ui, 'record_notification', record)
    desktop = object.__new__(Desktop)
    with caplog.at_level(logging.ERROR, logger='ok'):
        desktop.notify('连接失败', '测试', error=True)
    assert '测试 · 连接失败' in caplog.text
    record.assert_called_once_with('连接失败', '测试', None)
    assert not hasattr(desktop, 'messages')


def test_daily_details_read_current_account_without_creating_editors(monkeypatch, tmp_path):
    from onedragon.utils import os_utils
    from src.desktop import bridge

    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    ready = Mock(return_value=None)
    monkeypatch.setattr(bridge, 'og', SimpleNamespace(my_app=SimpleNamespace(context_if_ready=ready)))
    monkeypatch.setattr(bridge, 'appearance', lambda: {})
    desktop = object.__new__(Desktop)
    desktop.engine = SimpleNamespace(config={'version': 'test', 'links': {'default': {}}})
    desktop.tasks, desktop.options = {}, {}
    desktop.updates = SimpleNamespace(installed=False)
    desktop.status = lambda: {}
    assert desktop.init()['dailyDetails'] == {}

    sign = SimpleNamespace(selected_sign='scratch_card')
    coffee = SimpleNamespace(transport_point='澄辉坪 - 汀曼咖啡', run_charge_plan_afterwards=False)
    configs = {'daily_signin': sign, 'coffee': coffee}
    read = Mock(side_effect=lambda app, instance_idx: configs[app])
    ready.return_value = SimpleNamespace(current_instance_idx=3, run_context=SimpleNamespace(get_config=read))
    assert desktop.init()['dailyDetails'] == {}
    assert not list(tmp_path.iterdir())
    folder = tmp_path / 'config' / '03' / 'one_dragon'
    folder.mkdir(parents=True)
    details = desktop.init()['dailyDetails']
    read.assert_any_call('coffee', instance_idx=3)
    target, = details['daily_signin']
    assert target['value'] == 'scratch_card'
    assert {'value': 'scratch_card', 'label': '刮刮卡'} in target['choices']
    point, follow_up = details['coffee']
    assert point['value'] == coffee.transport_point and point['label'] == '传送点'
    assert {'value': coffee.transport_point, 'label': coffee.transport_point} in point['choices']
    assert follow_up['key'] == 'run_charge_plan_afterwards' and follow_up['value'] is False

    coffee.run_charge_plan_afterwards = True
    del configs['daily_signin']
    updated = desktop.init()['dailyDetails']
    assert set(updated) == {'coffee'} and updated['coffee'][1]['value'] is True
    assert not list(folder.iterdir())
    (folder.parent / 'coffee.yml').touch()
    read.reset_mock()
    assert desktop.init()['dailyDetails'] == {}
    read.assert_called_once_with('daily_signin', instance_idx=3)


def test_binding_a_shortcut_does_not_toggle_the_assistant(windows_desktop, monkeypatch):
    import win32api
    state = Mock(return_value=0)
    monkeypatch.setattr(win32api, 'GetAsyncKeyState', state)
    client = windows_desktop
    client.down = False
    client.options = {'Basic Options': (None, {'Start/Stop': 'F9'})}
    client.toggle = Mock()
    client.call(dict(action='keyBinding', active=True))
    client.hotkey()
    state.return_value = 0x8000
    client.hotkey()
    client.call(dict(action='keyBinding', active=False))
    client.hotkey()
    client.toggle.assert_not_called()
    state.return_value = 0
    client.hotkey()
    state.return_value = 0x8000
    client.hotkey()
    client.toggle.assert_called_once()


def test_inline_save_returns_only_the_shared_task_and_preserves_invalid_inputs(windows_desktop):
    client = windows_desktop
    task = SimpleNamespace(config={'number': 1}, default_config={'number': 1}, config_type={},
                           name='数字', app_id='demo', first_run_alert=None, running=False)
    client.tasks = {'SimpleNamespace': task}
    client.executor.trigger_tasks = []
    client.init = Mock(side_effect=AssertionError('no full model reload'))
    request = dict(action='save', scope='task', id='SimpleNamespace', partial=True)
    result = client.call(dict(request, values={'number': 5}))
    assert list(result) == ['savedTask']
    assert result['savedTask']['fields'][0]['value'] == 5
    with pytest.raises(ValueError):
        client.call(dict(request, values={'number': ''}))
    assert task.config['number'] == 5
