"""Deterministic incident/status tests; no game, input delivery, network, or Qt window."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import logging
import os
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import cv2
import numpy as np
import pytest

from src.diagnostics import error_report, incident, recorder as diagnostics
from src.runtime import logging_bridge, status_hub as statuses


class Clock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now

    def wall(self):
        return 1_790_000_000 + self.now


@pytest.fixture
def collectors(monkeypatch):
    instances = []
    monkeypatch.setattr(incident, 'system_snapshot', lambda: {'cpu_percent': 7, 'memory': {'percent': 30}})

    def create(**kwargs):
        instance = incident.IncidentCollector(**kwargs)
        instances.append(instance)
        return instance

    yield create
    for instance in instances:
        instance.close()


def test_padded_capture_produces_identical_masked_recording_and_incident_jpeg():
    raw = np.random.default_rng(32).integers(0, 256, (1091, 1941, 4), np.uint8)
    frame = raw[7:1087, 5:1925, :3]
    original = frame.copy()
    masked = diagnostics.private_frame(frame)
    np.testing.assert_array_equal(masked, diagnostics.private_frame(original))
    assert not masked[1059:, 1814:].any()
    assert incident.IncidentCollector._encode(frame) == incident.IncidentCollector._encode(original)
    np.testing.assert_array_equal(frame, original)


def test_rolling_window_retains_300_seconds_and_freezes_without_copying(collectors, monkeypatch):
    clock = Clock()
    buffer = collectors(clock=clock, wall_clock=clock.wall)
    encoder_threads = []

    def encode(frame):
        encoder_threads.append(threading.get_ident())
        return b'keyframe'

    monkeypatch.setattr(buffer, '_encode', encode)
    frame = np.zeros((12, 20, 3), np.uint8)
    samples = []
    for second in (0, 150, 300):
        clock.now = second
        buffer.record('phase', task='副本', phase=str(second))
        sample = buffer.observe(frame)
        assert sample.ready.wait(2)
        samples.append(sample)
    frozen = buffer.freeze()
    assert frozen.end - frozen.start == 300
    assert [json.loads(line)['phase'] for line in frozen.events] == ['0', '150', '300']
    assert frozen.frames == tuple(samples)
    assert all(sample.image is frozen.frames[index].image for index, sample in enumerate(samples))
    assert all(ident != threading.get_ident() for ident in encoder_threads)
    clock.now = 301
    buffer.record('phase', phase='new')
    assert [json.loads(line)['phase'] for line in buffer.freeze().events] == ['150', '300', 'new']
    assert [json.loads(line)['phase'] for line in frozen.events] == ['0', '150', '300']
    assert frozen.frames[0].image == b'keyframe'


def test_event_and_encoded_frame_caps_hold_under_a_burst(collectors, monkeypatch):
    clock = Clock()
    buffer = collectors(clock=clock, wall_clock=clock.wall, max_events=3,
                        max_event_bytes=300, max_frame_bytes=10)
    monkeypatch.setattr(buffer, '_encode', lambda _: b'123456')
    frame = np.zeros((4, 6, 3), np.uint8)
    for second in range(0, 10, 2):
        clock.now = second
        for index in range(40):
            buffer.record(f'event-{index}', phase='x' * 10_000, text='PRIVATE_TYPED_TEXT')
        sample = buffer.observe(frame)
        assert sample.ready.wait(2)
        usage = buffer.usage
        assert usage['events'] <= 3 and usage['event_bytes'] <= 300
        assert usage['frame_bytes'] <= 10 and usage['pending_frames'] <= 2
    assert buffer.usage['dropped_events'] > 0
    assert [sample.time for sample in buffer.freeze().frames] == [clock.wall()]


def test_idle_observer_neither_copies_nor_encodes_unsampled_frames(collectors, monkeypatch):
    clock = Clock()
    buffer = collectors(clock=clock, wall_clock=clock.wall)
    encode = Mock(return_value=b'frame')
    monkeypatch.setattr(buffer, '_encode', encode)
    frame = np.zeros((12, 20, 3), np.uint8)
    first = buffer.observe(frame)
    assert first.ready.wait(2)
    unsampled = SimpleNamespace(copy=Mock(side_effect=AssertionError('full-frame copy')))
    for _ in range(100):
        assert buffer.observe(unsampled) is None
    assert encode.call_count == 1
    unsampled.copy.assert_not_called()
    buffer.enabled = False
    assert buffer.observe(unsampled) is None
    assert buffer.usage['frames'] == 1


def test_recorder_observers_feed_history_without_explicit_recording(collectors, monkeypatch):
    buffer = collectors()
    monkeypatch.setattr(buffer, '_encode', lambda _: b'frame')
    monkeypatch.setattr(diagnostics, 'collector', buffer)
    monkeypatch.setattr(diagnostics, 'recorder', SimpleNamespace(active=False))
    monkeypatch.setattr(incident, 'collector', buffer)
    monkeypatch.setattr(logging_bridge, 'status_hub', statuses.StatusHub(interval=0))
    frame = np.zeros((12, 20, 3), np.uint8)
    original = Mock(return_value=frame)
    executor = SimpleNamespace(next_frame=original, _last_frame_time=123.)
    diagnostics.install_frame_observer(executor)
    diagnostics.install_frame_observer(executor)
    diagnostics.record_event('dialogue_detection', action='skip', text='PRIVATE_TYPED_TEXT')
    assert executor.next_frame(time_out=4) is frame
    original.assert_called_once_with(time_out=4)
    frozen = buffer.freeze()
    assert frozen.frames[0].time == 123.
    assert frozen.frames[0].ready.wait(2)
    records = [json.loads(line) for line in frozen.events]
    assert any(item['type'] == 'dialogue_detection' for item in records)
    assert any(item['type'] == 'status' for item in records)
    assert 'PRIVATE_TYPED_TEXT' not in str(records)


def test_auto_callback_is_async_and_deduplicated_and_survives_failure(monkeypatch):
    registry = error_report.FailureRegistry()
    entered, release, second_done = threading.Event(), threading.Event(), threading.Event()
    calls, notifications = [], []
    main_thread = threading.get_ident()

    def package(failure):
        assert threading.get_ident() != main_thread
        calls.append(failure)
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
            raise OSError('disk full')
        second_done.set()

    registry.set_auto_package(package)
    registry.listeners.append(lambda failure: notifications.append((failure, threading.get_ident())))
    try:
        first = registry.record('失败', task_name='副本', now=100)
        assert entered.wait(2)
        duplicate = registry.record('补充', task_name='副本', now=101)
        assert duplicate is first and len(calls) == 1
        assert notifications == [(first, main_thread), (first, main_thread)]
        next_failure = registry.record('下一次', task_name='副本', now=106)
        release.set()
        assert second_done.wait(2)
        assert calls == [first, next_failure]
        registry.set_auto_package(None)
        registry.record('已禁用', task_name='副本', now=120)
    finally:
        release.set()
        registry.close()
    assert len(calls) == 2


def test_auto_zip_has_private_300_second_evidence_and_shares_manual_report(collectors, monkeypatch, tmp_path):
    clock = Clock()
    buffer = collectors(clock=clock, wall_clock=clock.wall)
    registry = error_report.FailureRegistry()
    monkeypatch.setattr(incident, 'collector', buffer)
    monkeypatch.setattr(error_report, 'registry', registry)
    (tmp_path / 'logs').mkdir()
    (tmp_path / 'debug/live').mkdir(parents=True)
    (tmp_path / 'debug/live/session.json').write_text(json.dumps({'token': 'SESSIONTOKEN12345'}))
    (tmp_path / 'logs/runtime.log').write_text(
        'INFO UID=123456789\nINFO SESSIONTOKEN12345\nINFO 输入:PRIVATE_TYPED_TEXT\nERROR 副本失败\n',
        encoding='utf-8')
    frame = np.full((1080, 1920, 3), 100, np.uint8)
    frame[1059:, 1814:] = 255
    sample = buffer.observe(frame)
    assert sample.ready.wait(2)
    buffer.record('input_call', action='text', text='PRIVATE_TYPED_TEXT', input_text='PRIVATE_TYPED_TEXT')
    clock.now = 300
    buffer.record('phase', task='副本', phase='等待')
    incident.install_incident_collection(tmp_path, version='test')
    try:
        failure = registry.record('阶段超时 UID=123456789', task_name='副本', now=clock.wall(),
                                  runtime={'stage_timeout': {'stage': '等待'}, 'user_input': 'PRIVATE_TYPED_TEXT'})
        registry.close()
        assert failure.archive is not None and failure.archive.exists()
        assert frame[1070, 1900].max() == 255
        with zipfile.ZipFile(failure.archive) as archive:
            names = archive.namelist()
            top = names[0].split('/')[0]
            report = json.loads(archive.read(f'{top}/report.json'))
            events = [json.loads(line) for line in archive.read(f'{top}/incident/events.jsonl').splitlines()]
            window = json.loads(archive.read(f'{top}/incident/window.json'))
            system = json.loads(archive.read(f'{top}/incident/system.json'))
            stacks = archive.read(f'{top}/incident/threads.log').decode('utf-8')
            image = cv2.imdecode(np.frombuffer(archive.read(f'{top}/incident/frames/0000.jpg'), np.uint8),
                                 cv2.IMREAD_COLOR)
            text = '\n'.join(archive.read(name).decode('utf-8') for name in names if not name.endswith('.jpg'))
        assert window['seconds'] == 300 and system['cpu_percent'] == 7
        assert report['runtime']['user_input'] == '***'
        assert any(item['type'] == 'input_call' for item in events)
        assert 'Thread ' in stacks and any(name.endswith('/performance.jsonl') for name in names)
        assert image[476:480, 830:854].max() < 20
        assert all(value not in text for value in ('123456789', 'SESSIONTOKEN12345', 'PRIVATE_TYPED_TEXT'))
        distinct_failure = error_report.Failure(
            time=failure.time + 1, task_name='副本', message='阶段超时')
        distinct_archive = error_report.build_report(distinct_failure, tmp_path)
        assert distinct_archive != failure.archive
        with zipfile.ZipFile(distinct_archive) as distinct_zip:
            top = distinct_zip.namelist()[0].split('/')[0]
            report = json.loads(distinct_zip.read(f'{top}/report.json'))
        assert report['error'] == '阶段超时'
        assert len(list((tmp_path / 'debug/reports').glob('*.zip'))) == 2
    finally:
        registry.close()


def test_separate_reports_same_second_get_unique_archives(tmp_path):
    """同秒同任务的独立故障不能互相覆盖报告目录。"""
    first = error_report.Failure(time=1_790_000_000, task_name='副本', message='错误一')
    second = error_report.Failure(time=1_790_000_000, task_name='副本', message='错误二')

    first_archive = error_report.build_report(first, tmp_path)
    second_archive = error_report.build_report(second, tmp_path)

    assert first_archive != second_archive
    with zipfile.ZipFile(first_archive) as first_zip, zipfile.ZipFile(second_archive) as second_zip:
        first_top = first_zip.namelist()[0].split('/')[0]
        second_top = second_zip.namelist()[0].split('/')[0]
        first_report = json.loads(first_zip.read(f'{first_top}/report.json'))
        second_report = json.loads(second_zip.read(f'{second_top}/report.json'))
    assert first_report['error'] == '错误一'
    assert second_report['error'] == '错误二'


def test_disabled_auto_packaging_keeps_local_collection(collectors, monkeypatch, tmp_path):
    buffer = collectors()
    registry = error_report.FailureRegistry()
    monkeypatch.setattr(incident, 'collector', buffer)
    monkeypatch.setattr(error_report, 'registry', registry)
    incident.install_incident_collection(tmp_path, auto_package=False)
    registry.record('失败', task_name='副本')
    buffer.record('phase', phase='等待')
    assert buffer.freeze().events
    assert not (tmp_path / 'debug/reports').exists()
    registry.close()


def test_automatic_archive_quota_never_removes_manual_reports(tmp_path):
    reports = tmp_path / 'debug/reports'
    reports.mkdir(parents=True)
    manual = reports / 'manual-incident.zip'
    manual.write_bytes(b'manual')
    for index in range(3):
        folder = reports / f'{index}-incident'
        folder.mkdir()
        (folder / 'report.json').write_text('{}')
        (folder / 'automatic-incident.json').write_text('{}')
        archive = folder.with_suffix('.zip')
        archive.write_bytes(b'archive')
        marker = folder / 'automatic-incident.json'
        if index == 0:
            archive.unlink()  # Interrupted automatic write: there is no completed ZIP yet.
        os.utime(archive if archive.exists() else marker, (index + 1, index + 1))
    incident.prune_auto_reports(tmp_path, keep=1, max_bytes=100)
    assert manual.exists() and (reports / '2-incident.zip').exists()
    assert not (reports / '0-incident').exists() and not (reports / '1-incident.zip').exists()
    incident.prune_auto_reports(tmp_path, max_bytes=1)
    assert list(reports.iterdir()) == [manual]


def test_status_publication_throttles_and_is_thread_safe():
    clock = Clock()
    hub = statuses.StatusHub(clock=clock)
    received = []
    hub.subscribe(lambda _: (_ for _ in ()).throw(RuntimeError('listener failed')))
    unsubscribe = hub.subscribe(received.append)
    first = hub.publish('task', '副本 · 战斗', task='副本', phase='战斗', state='运行中')
    assert hub.snapshot() is first and first.phase == '战斗'
    clock.now = .1
    assert hub.publish('task', '副本 · 结束', task='副本') is None
    clock.now = .3
    second = hub.snapshot()
    assert hub.publish('task', '副本 · 结束', task='副本') is None
    assert second.sequence == 2 and received == [first, second]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda n: hub.publish(f'thread-{n}', f'state-{n}'), range(8)))
    assert sorted(item.sequence for item in results) == list(range(3, 11))
    assert hub.snapshot().sequence == 10
    unsubscribe()
    hub.publish('final', '完成')
    assert len(received) == 10


def test_runtime_events_and_important_logs_publish_compact_sanitized_status(monkeypatch):
    hub = statuses.StatusHub(interval=0)
    monkeypatch.setattr(logging_bridge, 'status_hub', hub)
    logging_bridge.log_runtime_event('operation_node', {'operation': '副本', 'node': '战斗', 'status': '等待'})
    latest = hub.snapshot()
    assert latest.task == '副本' and latest.phase == '战斗' and latest.state == '等待'
    logging_bridge.log_runtime_event('dialogue_detection', {'action': 'skip', 'text': 'PRIVATE_TYPED_TEXT'})
    assert '对话识别' in hub.snapshot().message and 'PRIVATE_TYPED_TEXT' not in hub.snapshot().message
    handler = logging_bridge.RuntimeStatusHandler()
    handler.emit(logging.LogRecord('ok', logging.ERROR, __file__, 1, '失败 token=SUPERSECRET123 UID=123456789', (), None))
    assert 'SUPERSECRET123' not in hub.snapshot().message and '123456789' not in hub.snapshot().message
    handler.emit(logging.LogRecord('ok', logging.INFO, __file__, 1, '输入:PRIVATE_TYPED_TEXT', (), None))
    assert hub.snapshot().message == '程序输入操作'
    sequence = hub.snapshot().sequence
    handler.emit(logging.LogRecord('ok', logging.DEBUG, __file__, 1, 'frame captured', (), None))
    assert hub.snapshot().sequence == sequence


def test_start_card_hook_is_idempotent_and_never_touches_widgets_on_worker(monkeypatch):
    main_thread = threading.get_ident()
    hub = statuses.StatusHub(interval=0)
    executor = SimpleNamespace(paused=False, connected=True)
    queued, calls = [], []
    monkeypatch.setattr(statuses, 'status_hub', hub)
    monkeypatch.setattr(statuses, '_executor', lambda: executor)
    monkeypatch.setattr(statuses, '_on_gui_thread', lambda _: threading.get_ident() == main_thread)
    monkeypatch.setattr(statuses, '_queue_update', lambda card: queued.append(card.update_status))
    timer = Mock(return_value=object())
    monkeypatch.setattr(statuses, '_start_timer', timer)

    class TitleLabel:
        def __init__(self):
            self._text = ''

        def text(self):
            return self._text

        def setText(self, text):
            assert threading.get_ident() == main_thread
            self._text = text

    class Bar:
        def __init__(self):
            self.titleLabel = TitleLabel()
            self.title = ''
            self.resize_calls = 0
            self.hidden, self.done = False, False

        def setTitle(self, title):
            assert threading.get_ident() == main_thread
            self.title = title
            self.titleLabel.setText(title)
            self.resize_calls += 1

    class Card:
        def __init__(self):
            self.status_bar = Bar()

        def update_status(self):
            assert threading.get_ident() == main_thread
            calls.append('original')
            self.status_bar.hidden = executor.paused
            self.status_bar.done = not executor.connected
            self.status_bar.setTitle(
                'Running: Trigger Tasks' if executor.connected else 'Game Window Disconnected')
            return 'original-result'

    statuses._augment_start_card(Card)
    statuses._augment_start_card(Card)
    card = Card()
    assert card.update_status() == 'original-result'
    assert card.status_bar.title == 'Running: Trigger Tasks'
    assert card.status_bar.resize_calls == 1
    hub.publish('task', '副本 · 等待')
    card.update_status()
    card.update_status()
    assert card.status_bar.titleLabel.text() == 'Running: Trigger Tasks · 副本 · 等待'
    assert card.status_bar.title == 'Running: Trigger Tasks · 副本 · 等待'
    assert card.status_bar.resize_calls == 6
    assert timer.call_count == 1
    before = len(calls)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(card.update_status).result(timeout=2)
    assert len(calls) == before and len(queued) == 1
    queued.pop()()
    executor.paused = True
    card.update_status()
    assert card.status_bar.hidden and card.status_bar.titleLabel.text() == 'Running: Trigger Tasks'
    executor.paused, executor.connected = False, False
    card.update_status()
    assert card.status_bar.done and card.status_bar.titleLabel.text().startswith('Game Window Disconnected · ')
    assert card.status_bar.resize_calls == 13
    hub.clear()
    card.update_status()
    assert card.status_bar.titleLabel.text() == 'Game Window Disconnected'
    assert card.status_bar.title == 'Game Window Disconnected'
    assert card.status_bar.resize_calls == 15


def test_system_sampling_uses_nonblocking_process_counters_and_cached_gpu(monkeypatch):
    process = SimpleNamespace(pid=123, oneshot=nullcontext,
        cpu_times=lambda: SimpleNamespace(user=1, system=2),
        memory_info=lambda: SimpleNamespace(rss=4096), num_threads=lambda: 3)
    cpu_percent = Mock(return_value=12)
    psutil = SimpleNamespace(Process=lambda: process, cpu_percent=cpu_percent,
        virtual_memory=lambda: SimpleNamespace(total=100, available=60, percent=40))
    gpu = Mock(side_effect=AssertionError('GPU discovery must not run'))
    gpu.cache_info.return_value = SimpleNamespace(currsize=0)
    inference = SimpleNamespace(runtime_status=lambda: {'model': {'provider': 'DmlExecutionProvider'}},
                                directml_adapter=gpu)
    monkeypatch.setitem(sys.modules, 'psutil', psutil)
    monkeypatch.setitem(sys.modules, 'src.runtime.inference', inference)
    snapshot = incident.system_snapshot()
    cpu_percent.assert_called_once_with(interval=None)
    gpu.assert_not_called()
    assert snapshot['process']['rss'] == 4096 and snapshot['memory']['available'] == 60
    assert snapshot['recognition']['model']['provider'] == 'DmlExecutionProvider'


@pytest.mark.parametrize('message', ['输入:PRIVATE_TYPED_TEXT', 'UID=123456789', 'text:PRIVATE_TYPED_TEXT'])
def test_private_text_and_uid_redaction_keeps_report_json_valid(message):
    payload = {'error': message, 'text': 'PRIVATE_TYPED_TEXT', 'uid': 123456789,
               'nested': ({'input_text': 'PRIVATE_TYPED_TEXT'},)}
    encoded = json.dumps(error_report.sanitize_config(payload), ensure_ascii=False)
    report = json.loads(error_report.sanitize_text(encoded))
    assert report['text'] == '***' and report['uid'] == '***'
    assert report['nested'] == [{'input_text': '***'}]
    assert 'PRIVATE_TYPED_TEXT' not in encoded and '123456789' not in encoded
