"""The Flutter interface exercises these operations without a Windows UI."""
import json
import logging
import socket
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.desktop.bridge import Desktop
from src.desktop.forms import bagel_choices, fields, plan, save
from src.desktop.host import _serve
from src.tasks.plan_model import parse_charge_plans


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


def test_status_log_is_redacted_and_sent_once(monkeypatch):
    from collections import deque
    from src.runtime import logging_bridge
    bridge = object.__new__(Desktop)
    bridge.status = Mock(return_value={'paused': True})
    bridge.init = Mock(return_value={'tasks': []})
    monkeypatch.setattr(logging_bridge, '_pending_logs', deque(maxlen=logging_bridge.LOG_CAPACITY))
    handler = logging_bridge.RuntimeStatusHandler()
    handler.handle(logging.LogRecord('ok', logging.INFO, __file__, 1, 'DeviceManager:update_pc_device pc_device: {}', (), None))
    handler.handle(logging.LogRecord('ok', logging.INFO, __file__, 1, '应用已启动', (), None))
    first, = bridge.call({'action': 'init'})['logs']
    assert first['text'] == '应用已启动' and first['level'] == logging.INFO
    assert len(first['time']) == 8
    handler.handle(logging.LogRecord('ok', logging.WARNING, __file__, 1, 'token=PRIVATE_TOKEN UID=123456789', (), None))
    record, = bridge.call({'action': 'status'})['logs']
    assert record['level'] == logging.WARNING
    assert 'PRIVATE_TOKEN' not in record['text'] and '123456789' not in record['text']
    assert not bridge.call({'action': 'status'})['logs']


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
    bridge.call.side_effect = [ValueError('选项无效'), {'name': '一条龙日常'}]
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
            assert json.loads(reader.readline())['value']['name'] == '一条龙日常'
        assert done.wait(3)
        worker.join(3)
        assert not worker.is_alive()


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
