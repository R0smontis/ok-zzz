import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.request import Request
from urllib.error import HTTPError

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from src.live.service import LiveDebugService, LiveError
from src.live.check import SubstituteGame, wait_for_frame, check_live_debug
from src.live.client import LiveClient


@pytest.fixture
def live(tmp_path):
    game = SubstituteGame()
    service = LiveDebugService(game, tmp_path/'live', interval=.05)
    game.service = service
    service.start()
    wait_for_frame(service)
    client = LiveClient(service.folder/'session.json')
    yield service, client, game
    service.stop()


def test_protocol_frozen_smoke(tmp_path):
    assert check_live_debug(tmp_path)['game_input'] == 'none'


def test_jpeg_stream_and_repeated_frame_encoding_cache(live, monkeypatch):
    import cv2
    import numpy as np
    service, client, _ = live
    frame = service.frame()
    data, _ = client.request('/frame.jpg?id='+str(frame['id']), binary=True)
    assert cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR).shape == (1080, 1920, 3)
    encoded, frame_id = service.screenshot(frame['id'])
    monkeypatch.setattr(cv2, 'imencode', lambda *args: pytest.fail('Repeated encoding'))
    assert service.screenshot(frame_id) == (encoded, frame_id)


def test_authentication_and_browser_origin(live):
    service, client, game = live
    for headers in ({}, {'Authorization': 'Bearer wrong'},
                    {'Authorization': 'Bearer '+client.token, 'Origin': 'http://hostile.example'},
                    {'Authorization': 'Bearer '+client.token, 'Host': 'hostile.example'}):
        with pytest.raises(HTTPError) as error:
            client.opener.open(Request(client.url+'/status', headers=headers))
        assert error.value.code == 403
    assert not game.inputs


def test_thread_stacks_are_authenticated_read_only_without_control_lease(live):
    service, client, game = live
    result = client.request('/threads')
    assert result['threads'] and result['captured_at'] > 0
    assert any(row['name'] == threading.current_thread().name for row in result['threads'])
    assert all(isinstance(row['stack'], list) and len(row['stack']) <= 32 for row in result['threads'])
    assert all(isinstance(row['native_id'], int) and row['native_id'] > 0 for row in result['threads'])
    assert service.token not in json.dumps(result)
    assert not service.owned and not game.inputs
    with pytest.raises(HTTPError) as error:
        client.opener.open(Request(client.url+'/threads'))
    assert error.value.code == 403


@pytest.mark.parametrize('command', [
    {'op':'shell', 'cmd':'anything'}, {'op':'click', 'x':-1, 'y':0},
    {'op':'click', 'x':1, 'y':1, 'duration':10}, {'op':'key', 'key':'invalid-key'},
    {'op':'action', 'action':'invalid'}, {'op':'acquire', 'mode':'foreground'},
    {'op':'analyze', 'roi':[0,0,99999,1]}, {'op':'click','x':float('nan'),'y':1},
    {'op':'click','x':True,'y':1}, {'op':'click','x':1920,'y':1080}])
def test_reject_invalid_without_input(live, command):
    service, client, game = live
    command = {'hwnd':101, 'frame_id':1, **command}
    with pytest.raises(LiveError):
        service.submit(command)
    assert game.inputs == [] and not service.owned


def test_requires_control_and_fresh_matching_frame(live):
    service, client, game = live
    command = {'op':'key','key':'w','duration':.01}
    with pytest.raises(ValueError, match='接管'):
        client.command(command)
    client.command({'op':'acquire'})
    with pytest.raises(ValueError, match='过期|改变'):
        client.command({**command, 'hwnd':202})
    game.capture_enabled = False
    time.sleep(.1)
    with service.lock:
        service.frames[-1]['captured_at'] = time.time()-10
    with pytest.raises(ValueError, match='过期'):
        client.command(command)
    assert not game.inputs


def test_resolution_change_releases_and_invalidates_queue(live):
    service, client, game = live
    client.command({'op':'acquire'})
    old = service.status()['frame']
    game.geometry = [0,0,2560,1440]
    deadline = time.monotonic()+2
    while service.owned and time.monotonic()<deadline:
        time.sleep(.01)
    assert not service.owned and game.control_target is None
    with pytest.raises(ValueError):
        client.command({'op':'click','x':1,'y':1,'frame_id':old['id'],'hwnd':101})
    assert not game.inputs


def test_request_id_prevents_duplicate_input(live):
    service, client, game = live
    client.command({'op':'acquire'})
    frame = service.status()['frame']
    c = {'op':'key', 'key':'w', 'duration':.01, 'hwnd':101, 'frame_id':frame['id'], 'request_id':'same'}
    first = client.command(c)
    second = client.command(c)
    assert first['id'] == second['id'] and len(game.inputs) == 1
    with pytest.raises(ValueError, match='另一条'):
        client.command({**c,'key':'s'})


def test_release_cancels_running_and_queued_inputs(live):
    service, client, game = live
    client.command({'op':'acquire'})
    frame = service.status()['frame']
    c = {'op':'key', 'key':'w', 'duration':2, 'hwnd':101, 'frame_id':frame['id']}
    first = service.submit(c)
    deadline = time.monotonic()+2
    while not game.inputs and time.monotonic()<deadline:
        time.sleep(.01)
    second = service.submit({**c, 'key':'s'})
    client.request('/release', {})
    time.sleep(.2)
    assert len(game.inputs) == 1 and not service.owned
    assert not service.job(first['id'])['result']['delivered']
    assert service.job(second['id'])['state'] == 'cancelled'


def test_one_shot_release_preserves_read_only_requests_and_cancels_queued_input(live):
    service, client, game = live
    frame = service.status()['frame']
    queued = []
    action = dict(op='action_once', action='move_w', duration=.01, hwnd=101, frame_id=frame['id'])

    def during_input(command, cancel):
        queued.append(service.submit(dict(op='analyze', frame_id=frame['id'])))
        queued.append(service.submit(action))
        return True

    game.input = Mock(side_effect=during_input)
    assert client.command(action)['result']['delivered']
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and service.job(queued[1]['id'])['state'] == 'queued':
        time.sleep(.01)
    assert service.job(queued[0]['id'])['state'] == 'done'
    assert service.job(queued[1]['id'])['state'] == 'cancelled'
    assert game.input.call_count == 1 and not service.owned


def test_read_only_analysis_and_event_ring(live):
    service, client, game = live
    result = client.command({'op':'analyze'})['result']
    assert result['enemy_detection_skipped'] and not game.inputs
    for i in range(1000):
        service.event('synthetic', i=i)
    events = client.request('/events?after=900')
    assert len(service.events) == 600
    assert all(e['seq']>900 for e in events['events'])

def test_analysis_rejects_frame_after_window_resize(tmp_path):
    game = SubstituteGame()
    service = LiveDebugService(game, tmp_path/'live')
    game.service = service
    service.publish(game.image, game.hwnd, time.time(), game.geometry)
    frame = service.frame()
    game.geometry = [0, 0, 1920, 1080]

    with pytest.raises(LiveError, match='画面过期'):
        service._execute({'op': 'analyze', 'frame_id': frame['id']}, service.generation)

    assert not game.inputs


def test_lease_expiry_releases(live):
    service, client, game = live
    client.command({'op':'acquire'})
    service.lease_until = time.monotonic()-1
    time.sleep(.15)
    assert not service.owned and game.control_target is None


def test_disconnected_game_still_reports_runtime(live):
    service, client, game = live
    game.hwnd = 0
    time.sleep(.15)
    status = client.request('/status')
    assert status['frame'] is None and status['capture_error']
    assert status['runtime']['window']['hwnd'] == 0
    assert 'tasks' in status['runtime'] and status['runtime']['observed_at'] > 0


def test_disconnect_releases_encoded_frames(live):
    service, _, game = live
    service.screenshot(preview=True)
    assert service.frames and service.encoded_frames

    game.hwnd = 0
    deadline = time.monotonic()+2
    while service.status()['frame'] is not None and time.monotonic() < deadline:
        time.sleep(.01)
    assert service.status()['frame'] is None
    assert not service.encoded_frames

def test_resolution_change_rejects_and_releases_stale_frame(live):
    service, _, game = live
    frame = service.frame()
    service.screenshot(frame['id'], preview=True)
    assert service.encoded_frames

    game.capture_enabled = False
    game.geometry = [0, 0, 1920, 1080]
    with pytest.raises(LiveError):
        service.screenshot(frame['id'], preview=True)

    deadline = time.monotonic()+2
    while service.status()['frame'] is not None and time.monotonic() < deadline:
        time.sleep(.01)
    assert service.status()['frame'] is None
    assert not service.encoded_frames


def test_stop_releases_frames_and_rejects_late_publish(live):
    service, _, game = live
    service.screenshot(preview=True)
    assert service.frames and service.encoded_frames

    service.stop()
    assert not service.frames and not service.encoded_frames
    service.publish(game.image, game.hwnd, time.time()+1, game.geometry)
    assert not service.frames and not service.encoded_frames


def test_service_can_restart_after_stop(live):
    service, _, game = live
    old_session = service.session_id
    service.stop()
    service.start()
    wait_for_frame(service)

    assert service.started
    assert service.server is not None
    assert service.session_id == old_session
    assert service.status()['capture_error'] == ''

    service.stop()

def test_service_does_not_restart_while_a_previous_monitor_is_blocked(tmp_path):
    entered = threading.Event()
    unblock = threading.Event()

    class BlockingSnapshot(SubstituteGame):
        def snapshot(self):
            entered.set()
            assert unblock.wait(5)
            return super().snapshot()

    game = BlockingSnapshot()
    service = LiveDebugService(game, tmp_path/'live', interval=.05)
    game.service = service
    service.start()
    assert entered.wait(2)
    old_monitor = next(thread for thread in service.threads if thread.name == 'LiveMonitor')

    service.stop()
    assert old_monitor.is_alive()
    with pytest.raises(LiveError, match='仍在退出'):
        service.start()
    assert not service.started
    assert service.server is None
    assert not (tmp_path/'live'/'session.json').exists()

    unblock.set()
    old_monitor.join(timeout=2)
    assert not old_monitor.is_alive()

    game.snapshot = SubstituteGame.snapshot.__get__(game)
    service.start()
    wait_for_frame(service)
    service.stop()


def test_observer_start_failure_rolls_back_service(tmp_path):
    from src.live.service import LiveDebugService

    class BrokenObserver(SubstituteGame):
        stopped = False

        def start_observing(self):
            raise RuntimeError('observer startup failed')

        def stop_observing(self):
            self.stopped = True

    game = BrokenObserver()
    folder = tmp_path/'live'
    service = LiveDebugService(game, folder, interval=.05)
    game.service = service
    with pytest.raises(RuntimeError, match='observer startup failed'):
        service.start()

    assert game.stopped
    assert not service.started and not service.threads
    assert not (folder/'session.json').exists()


def test_session_publish_failure_closes_listener(tmp_path, monkeypatch):
    from pathlib import Path
    from src.live.service import LiveDebugService

    game = SubstituteGame()
    folder = tmp_path/'live'
    service = LiveDebugService(game, folder, interval=.05)
    original_write_text = Path.write_text

    def fail_session_write(path, *args, **kwargs):
        if path.name == 'session.json.tmp':
            raise OSError('session write denied')
        return original_write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'write_text', fail_session_write)
    with pytest.raises(OSError, match='session write denied'):
        service.start()

    assert service.server is None and not service.started
    assert not (folder/'session.json').exists()
    assert not (folder/'session.json.tmp').exists()


def test_http_thread_start_failure_rolls_back_service(tmp_path, monkeypatch):
    import threading
    from src.live.service import LiveDebugService

    game = SubstituteGame()
    folder = tmp_path/'live'
    service = LiveDebugService(game, folder, interval=.05)
    game.service = service
    original_start = threading.Thread.start

    def fail_http_start(thread):
        if thread.name == 'LiveHTTP':
            raise RuntimeError('HTTP thread start failed')
        original_start(thread)

    monkeypatch.setattr(threading.Thread, 'start', fail_http_start)
    with pytest.raises(RuntimeError, match='HTTP thread start failed'):
        service.start()

    assert not service.started and not service.threads
    assert not (folder/'session.json').exists()
    assert service.server is None


def test_observer_stop_failure_still_closes_service(live, monkeypatch):
    service, _, game = live

    def fail_stop():
        raise RuntimeError('listener stop failed')

    monkeypatch.setattr(game, 'stop_observing', fail_stop, raising=False)
    service.stop()

    assert not service.started
    assert not (service.folder/'session.json').exists()


def test_live_panel_preserves_monitor_start_error(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from ok import og
    from onedragon.utils import os_utils
    from src.live import service as live_service
    from src.tasks.live_debug_panel import LiveDebugPanel

    class FailingService:
        started = False

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError('monitor startup failed')

    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(window_hwnd=lambda: 0))
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    monkeypatch.delenv('OK_ZZZ_LIVE_DEBUG', raising=False)
    monkeypatch.setattr('sys.argv', ['main.py'])
    monkeypatch.setattr(live_service, 'LiveDebugService', FailingService)
    panel = LiveDebugPanel()
    panel.timer.stop()
    panel.refresh()
    try:
        panel.start()
        panel.refresh()
        assert 'monitor startup failed' in panel.status_label.text()
        assert panel.preview.isHidden() and panel.mode.isHidden()
        assert panel.start_button.isEnabled()
        assert not panel.stop_button.isEnabled()
    finally:
        # These tests drive Qt without exec(). Dispose only the panel we own.
        panel.deleteLater()
        qt.sendPostedEvents(panel, QEvent.DeferredDelete)


def test_readonly_battle_context_stops_without_controller():
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
    battle = AutoBattleContext.__new__(AutoBattleContext)
    battle.ctx = SimpleNamespace(controller=None)
    battle.dodge_context = SimpleNamespace(stop_context=Mock())
    battle.stop_context()
    battle.dodge_context.stop_context.assert_called_once_with()


def test_debug_ownership_blocks_automatic_inputs_and_allows_release():
    from onedragon.base.controller.input_guard import debug_control_owned, execution_input_allowed
    from onedragon.base.controller.pc_controller_base import PcControllerBase
    controller = PcControllerBase.__new__(PcControllerBase)
    controller.btn_controller = Mock()
    debug_control_owned.set()
    try:
        assert not execution_input_allowed()
        assert controller.btn_tap('w') is False
        assert controller.btn_press('w', .1) is False
        assert controller.click() is False
        assert controller.drag_to(None) is False
        assert controller.scroll(1) is False
        assert controller.input_str('anything') is False
        assert controller.mouse_move(None) is False
        assert controller.keyboard_tap('w') is False
        controller.btn_release('w')
        controller.btn_controller.release.assert_called_once_with('w')
    finally:
        debug_control_owned.clear()


def test_gui_calls_run_on_gui_thread():
    qt = QApplication.instance() or QApplication([])
    from src.live.runtime import GuiCalls
    gui = GuiCalls()
    result = []
    thread = threading.Thread(target=lambda: result.append(gui.call(threading.get_ident)))
    thread.start()
    deadline = time.monotonic()+3
    while thread.is_alive() and time.monotonic()<deadline:
        qt.processEvents()
        time.sleep(.01)
    thread.join(timeout=.1)
    assert result == [threading.get_ident()]


def test_live_panel_controls_without_game(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    from ok import og
    from src.tasks.live_debug_panel import LiveDebugPanel
    monkeypatch.setattr(og, 'my_app', SimpleNamespace())
    panel = LiveDebugPanel()
    service = LiveDebugService(SubstituteGame(), tmp_path/'ui', interval=.05)
    panel.service = service
    try:
        service.start()
        panel.refresh()
        assert panel.stop_button.isEnabled() and panel.acquire_button.isEnabled()
        panel.acquire_button.click()
        deadline = time.monotonic()+2
        while not service.owned and time.monotonic()<deadline:
            time.sleep(.01)
        panel.refresh()
        assert panel.release_button.isEnabled() and not panel.acquire_button.isEnabled()
        panel.release_button.click()
        assert not service.owned
        panel.stop_button.click()
        assert panel.start_button.isEnabled() and not (tmp_path/'ui/session.json').exists()
    finally:
        service.stop()
        panel.timer.stop()
        panel.deleteLater()
        qt.sendPostedEvents(panel, QEvent.DeferredDelete)


def test_hidden_preview_resumes_latest_frame_without_stopping_monitor(live):
    qt = QApplication.instance() or QApplication([])
    from src.tasks.live_debug_panel import LiveDebugPanel
    from ok import og
    original_app = og.my_app
    og.my_app = SimpleNamespace()
    panel = LiveDebugPanel()
    og.my_app = original_app
    service, client, game = live
    panel.service = service
    panel.timer.stop()
    try:
        panel.refresh()
        assert panel.last_frame == 0
        assert panel.preview.pixmap() is None or panel.preview.pixmap().isNull()
        assert client.request('/status')['monitoring']
        panel.show()
        qt.processEvents()
        panel.refresh()
        assert panel.last_frame > 0 and not panel.preview.pixmap().isNull()
        previous = panel.last_frame
        panel.hide()
        qt.processEvents()
        with service.lock:
            service.publish(game.image, game.hwnd, service.frames[-1]['captured_at'] + 1, game.geometry)
        panel.refresh()
        assert panel.last_frame == previous
        data, latest = service.screenshot(preview=True)
        assert latest > previous
        panel.show()
        qt.processEvents()
        panel.refresh()
        assert panel.last_frame == latest and not panel.preview.pixmap().isNull()
        assert not service.owned and game.inputs == []
    finally:
        panel.close()
        panel.deleteLater()
        qt.sendPostedEvents(panel, QEvent.DeferredDelete)


def test_publish_resizes_without_blocking_events(live, monkeypatch):
    import cv2
    import numpy as np
    from src.live import service as live_debug
    service, _, game = live
    real_resize = cv2.resize
    acquired = []

    def resize(*args, **kwargs):
        probe = threading.Thread(target=lambda: acquired.append(service.lock.acquire(timeout=1)
                                                                and service.lock.release() is None))
        probe.start()
        probe.join()
        return real_resize(*args, **kwargs)

    game.capture_enabled = False  # stop _monitor from publishing (and resizing) concurrently
    monkeypatch.setattr(live_debug.cv2, 'resize', resize)
    before = service.frame()['id']
    service.publish(np.full((1440, 2560, 3), 7, np.uint8), game.hwnd,
                    service.frame()['captured_at'] + 1, game.geometry)
    item = service.frame()
    assert acquired == [True]
    assert item['id'] > before and item['image'].shape == (1080, 1920, 3)
    assert item['source_size'] == [2560, 1440] and int(item['image'][0, 0, 0]) == 7


def test_publish_strided_bgra_frame_matches_contiguous_resize(tmp_path):
    import cv2
    import numpy as np
    bgra = np.random.default_rng(5).integers(0, 256, (1480, 2576, 4), np.uint8)
    view = bgra[32:1472, 8:2568, :3]
    service = LiveDebugService(SubstituteGame(), tmp_path / 'live')
    service.publish(view, 101, 1.0, None)
    expected = cv2.resize(np.ascontiguousarray(view), (1920, 1080), interpolation=cv2.INTER_AREA)
    assert np.array_equal(service.frame()['image'], expected)


@pytest.mark.parametrize('stop, expected', [('入口', []), ('拆解确认', ['入口'])])
def test_dry_run_stops_before_named_node_without_running_it(stop, expected):
    from types import SimpleNamespace
    from onedragon.base.operation import dry_run
    from onedragon.base.operation.operation import Operation
    from onedragon.base.operation.operation_edge import node_from
    from onedragon.base.operation.operation_node import operation_node
    ran = []

    class Probe(Operation):
        @operation_node(name='入口', is_start_node=True)
        def entry(self):
            ran.append('入口')
            return self.round_success()

        @node_from(from_name='入口')
        @operation_node(name='拆解确认')
        def spend(self):
            ran.append('拆解确认')
            return self.round_success()

    stopped = Mock()
    run_context = SimpleNamespace(is_context_stop=False, is_context_pause=False, is_context_running=True,
                                  stop_running=stopped, event_bus=Mock())
    ctx = SimpleNamespace(run_context=run_context, unlisten_all_event=Mock(), controller=None,
                          is_game_window_ready=True)
    op = Probe(ctx, op_name='演练', need_check_game_win=False)
    op.screenshot = lambda: None
    dry_run.set_stop_before([stop])
    try:
        result = op.execute()
    finally:
        hits = dry_run.hits()
        dry_run.set_stop_before(())
    assert ran == expected
    assert not result.success and stop in result.status
    stopped.assert_called_once()
    assert hits == [{'operation': '演练', 'node': stop}]


def test_action_breakpoint_records_before_notifying_stop():
    from types import SimpleNamespace
    from onedragon.base.operation import dry_run
    seen = []
    run = SimpleNamespace(stop_running=lambda: seen.extend(dry_run.hits()))
    op = SimpleNamespace(op_name='制造', ctx=SimpleNamespace(run_context=run))
    dry_run.set_stop_before(['随便观-开始制造'])
    try:
        assert not dry_run.checkpoint(op, '随便观-派遣')
        assert dry_run.checkpoint(op, '随便观-开始制造')
        assert seen == [{'operation': '制造', 'node': '随便观-开始制造'}]
        dry_run.end_run()
        assert not dry_run.checkpoint(op, '随便观-开始制造')
        assert dry_run.hits() == seen
    finally:
        dry_run.set_stop_before(())


def test_failed_start_does_not_leave_breakpoint(tmp_path):
    from onedragon.base.operation import dry_run
    game = SubstituteGame()
    game.task = Mock(side_effect=ValueError('不存在的任务'))
    service = LiveDebugService(game, tmp_path)
    with pytest.raises(ValueError, match='不存在的任务'):
        service._execute(dict(op='task_start', task='App_X', stop_before=['出战']), 0)
    assert not dry_run.stop_before()


def test_busy_task_preserves_existing_breakpoint(tmp_path):
    from onedragon.base.operation import dry_run
    game = SubstituteGame()
    game.snapshot = lambda: {'current_task': 'App_X'}
    game.task = Mock()
    service = LiveDebugService(game, tmp_path)
    dry_run.set_stop_before(['出战'])
    try:
        with pytest.raises(LiveError, match='已有任务'):
            service._execute(dict(op='task_start', task='App_Y'), 0)
        game.task.assert_not_called()
        assert dry_run.stop_before() == {'出战'}
    finally:
        dry_run.set_stop_before(())


def test_dry_run_gate_does_not_leak_into_next_normal_run():
    from types import SimpleNamespace
    from onedragon.base.operation import dry_run
    from onedragon.base.operation.application.application_run_context import ApplicationRunContext
    from onedragon.base.operation.operation import Operation
    from onedragon.base.operation.operation_edge import node_from
    from onedragon.base.operation.operation_node import operation_node
    ran = []
    ctx = SimpleNamespace(controller=None, current_instance_idx=0, unlisten_all_event=Mock(),
                          is_game_window_ready=True)
    ctx.run_context = ApplicationRunContext(ctx)

    class Charge(Operation):
        @operation_node(name='选择预备编队', is_start_node=True)
        def team(self):
            return self.round_success()

        @node_from(from_name='选择预备编队')
        @operation_node(name='出战')
        def deploy(self):
            ran.append('出战')
            return self.round_success()

    def create(*_):
        op = Charge(ctx, op_name='体力刷本')
        op.screenshot = lambda: None
        return op
    ctx.run_context.get_application = create
    dry_run.set_stop_before(['出战'])
    try:
        ctx.run_context.run_application('charge_plan')
        assert ran == [] and dry_run.hits() == [{'operation': '体力刷本', 'node': '出战'}]
        ctx.run_context.run_application('charge_plan')
    finally:
        dry_run.set_stop_before(())
    assert ran == ['出战']
    assert ctx.run_context.last_application_result.success


def test_dry_run_list_is_only_accepted_on_task_start(tmp_path):
    service = LiveDebugService(SubstituteGame(), tmp_path / 'live')
    for bad in ({'op': 'task_stop', 'task': 'X', 'stop_before': ['a']},
                {'op': 'task_start', 'task': 'X', 'stop_before': 'a'},
                {'op': 'task_start', 'task': 'X', 'stop_before': [1]}):
        with pytest.raises(LiveError):
            service._validate(bad)
    service._validate({'op': 'task_start', 'task': 'X', 'stop_before': ['点击拆解确认']})


def test_single_application_id_is_only_accepted_on_task_start(tmp_path):
    service = LiveDebugService(SubstituteGame(), tmp_path / 'live')
    for bad in ({'op': 'task_stop', 'task': 'X', 'app': 'scratch_card'},
                {'op': 'task_start', 'task': 'X', 'app': 'Scratch Card'},
                {'op': 'task_start', 'task': 'X', 'app': 3}):
        with pytest.raises(LiveError):
            service._validate(bad)
    service._validate({'op': 'task_start', 'task': 'OneDragonDailyTask', 'app': 'scratch_card'})
    assert service._execute({'op': 'task_start', 'task': 'OneDragonDailyTask', 'app': 'scratch_card'},
                            service.generation) == {'task': 'OneDragonDailyTask', 'action': 'start', 'app': 'scratch_card'}


def test_diagonal_gamepad_command_preserves_key_order():
    from src.live.runtime import GameRuntime
    from src.live.service import pad_combo, supported_action
    assert supported_action(GameRuntime, 'pad_ls_up+ls_right')
    assert pad_combo('pad_ls_up+ls_right', GameRuntime.PAD_BUTTONS) == ['ls_up', 'ls_right']
    assert not supported_action(GameRuntime, 'pad_ls_up+unknown')


class _FakeLeasePad:
    pad = object()
    combo_press_time = .05

    def reset(self):
        pass


class _FakeLeaseController:
    """前台模式（键盘）账号：enable_xbox() 会替换 btn_controller 与按键映射。"""

    def __init__(self):
        self.keyboard = object()
        self.btn_controller = self.keyboard
        self.action_keys = {'dodge': 'shift'}
        self.gamepad_action_keys = None
        self.xbox_controller = None

    def enable_xbox(self):
        self.xbox_controller = _FakeLeasePad()
        self.btn_controller = self.xbox_controller
        self.action_keys = {'dodge': 'xbox_b'}
        self.gamepad_action_keys = {'dodge': 'xbox_b'}


def _lease_runtime():
    from src.live.runtime import GameRuntime
    from types import SimpleNamespace
    controller = _FakeLeaseController()
    context = SimpleNamespace(controller=controller, init_controller=lambda **_: None)
    return GameRuntime(SimpleNamespace(), None), context, controller


@pytest.mark.parametrize('mode', ['gamepad', 'messages'])
def test_elevation_mismatch_rejects_lease_before_interrupting_tasks(monkeypatch, mode):
    from src.controls import window_input
    runtime, _, controller = _lease_runtime()
    runtime.gui = Mock()
    runtime.target = lambda: {'hwnd': 101}
    monkeypatch.setattr(window_input, 'input_blocked_by_elevation', lambda hwnd: hwnd == 101)
    with pytest.raises(LiveError, match='管理员权限'):
        runtime.acquire(mode)
    runtime.gui.call.assert_not_called()
    assert controller.xbox_controller is None and runtime.control_target is None


def test_gamepad_lease_restores_the_account_controller_mode():
    """接管切到 Xbox 手柄后，释放控制要还原账号原本的控制器与按键映射（前台模式/DS4 账号）。"""
    runtime, context, controller = _lease_runtime()
    pad = runtime._acquire_gamepad(context)
    assert pad is controller.xbox_controller and controller.btn_controller is pad
    assert controller.action_keys == {'dodge': 'xbox_b'}
    runtime.release()
    assert controller.btn_controller is controller.keyboard
    assert controller.action_keys == {'dodge': 'shift'}
    assert controller.gamepad_action_keys is None


@pytest.mark.parametrize('busy', ['run', 'active', 'queue', 'battle', 'assistant'])
def test_idle_only_pad_rejects_a_busy_game_without_disabling_anything(monkeypatch, busy):
    from src.live import runtime as mod
    from src.controls import window_input
    from onedragon.base.controller.input_guard import debug_control_owned
    runtime, context, controller = _lease_runtime()
    context.run_context = SimpleNamespace(is_context_stop=busy != 'run', stop_running=Mock())
    context._auto_battle_context = SimpleNamespace(auto_op=SimpleNamespace(is_running=busy == 'battle'))
    runtime.app.context = context
    runtime.service = SimpleNamespace(stop_event=threading.Event())
    runtime.target = lambda: {'hwnd': 101}
    runtime.gui = SimpleNamespace(call=lambda fn: fn())
    task = Mock(enabled=busy in ('queue', 'assistant'), recording_controls=False)
    exe = Mock(current_task=task if busy == 'active' else None)
    exe.get_all_tasks.return_value = [task]
    monkeypatch.setattr(mod, 'og', SimpleNamespace(executor=exe))
    monkeypatch.setattr(window_input, 'input_blocked_by_elevation', lambda hwnd: False)
    with pytest.raises(LiveError, match='空闲'):
        runtime.acquire('gamepad', idle_only=True)
    assert controller.xbox_controller is None and not debug_control_owned.is_set()
    task.disable.assert_not_called()
    exe.pause.assert_not_called()
    context.run_context.stop_running.assert_not_called()


def test_release_keeps_a_controller_the_task_already_switched():
    runtime, context, controller = _lease_runtime()
    runtime._acquire_gamepad(context)
    controller.btn_controller = controller.keyboard  # 任务自行切回前台模式
    runtime.release()
    assert controller.action_keys == {'dodge': 'xbox_b'}  # 不覆盖任务当前的模式


@pytest.mark.parametrize('action,expected', [
    ('confirm', ['ds4_cross']), ('menu', ['ds4_options']), ('turn_up', ['ds4_rs_up']),
    ('map', ['ds4_touchpad']), ('pad_back', ['ds4_share']),
    ('compendium', ['ds4_l2', 'ds4_cross']), ('pad_ls_up+ls_right', ['ds4_ls_up', 'ds4_ls_right']),
    ('pad_lb+x', ['ds4_l1', 'ds4_square']), ('move_w', ['ds4_ls_up']),
])
def test_debug_reuses_configured_ds4_and_maps_every_button(monkeypatch, action, expected):
    from src.controls import window_input
    from onedragon.base.controller.pc_game_window import PcGameWindow
    runtime, context, controller = _lease_runtime()
    runtime.target = lambda: dict(hwnd=101, geometry=(0, 0, 1920, 1080))
    runtime._stop_automation = lambda: context
    runtime.gui = SimpleNamespace(call=lambda call: call())
    runtime.app.sync_game_hotkeys = Mock()
    pad = controller.ds4_controller = Mock(combo_press_time=.001, focus_guard=None)
    context.game_config = SimpleNamespace(
        background_gamepad_type='ds4', get_action_keys=Mock(return_value={'move_w': 'ds4_ls_up'}),
        get_gamepad_action_keys=Mock(return_value={
            'minimap': ['ds4_touchpad'], 'map': ['ds4_dpad_right'],
            'menu': ['ds4_options'], 'compendium': ['ds4_l2', 'ds4_cross']}))
    monkeypatch.setattr(window_input, 'input_blocked_by_elevation', lambda hwnd: False)
    monkeypatch.setattr(window_input, 'WindowMessageInput', Mock())
    monkeypatch.setattr(PcGameWindow, 'init_win', lambda self: None)
    result = runtime.acquire('gamepad')
    try:
        assert runtime.pad is pad and controller.xbox_controller is None
        assert result['gamepad_type'] == 'ds4'
        context.game_config.get_action_keys.assert_called_once_with('ds4')
        context.game_config.get_gamepad_action_keys.assert_called_once_with('ds4')
        assert runtime.input(dict(op='action', action=action, duration=.001), threading.Event())
        assert [c.args[0] for c in pad.press.call_args_list] == expected
        assert [c.args[0] for c in pad.release.call_args_list] == expected[::-1]
    finally:
        runtime.release()
    assert controller.btn_controller is controller.keyboard
    pad.reset.assert_called_once_with()


def test_first_ds4_lease_restores_the_original_controller():
    runtime, context, controller = _lease_runtime()
    context.game_config = SimpleNamespace(background_gamepad_type='ds4')
    controller.ds4_controller = None

    def enable_ds4():
        controller.btn_controller = controller.ds4_controller = _FakeLeasePad()
        controller.action_keys = {'dodge': 'ds4_circle'}

    controller.enable_ds4 = enable_ds4
    pad = runtime._acquire_gamepad(context)
    assert pad is controller.ds4_controller and controller.xbox_controller is None
    runtime.release()
    assert controller.btn_controller is controller.keyboard and controller.action_keys == {'dodge': 'shift'}


@pytest.fixture
def opt_in_panel(tmp_path, monkeypatch):
    """A panel inside the app (my_app has window_hwnd) whose start() only records the call."""
    qt = QApplication.instance() or QApplication([])
    from ok import og
    from onedragon.utils import os_utils
    from src.tasks.live_debug_panel import LiveDebugPanel
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(window_hwnd=lambda: 0))
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    monkeypatch.delenv('OK_ZZZ_LIVE_DEBUG', raising=False)
    monkeypatch.setattr('sys.argv', ['main.py'])
    starts = []
    monkeypatch.setattr(LiveDebugPanel, 'start', lambda self: starts.append(self))
    panels = []

    def build():
        panel = LiveDebugPanel()
        panel.timer.stop()
        panels.append(panel)
        return panel
    yield build, starts, tmp_path/'debug/live'
    for panel in panels:
        panel.deleteLater()
        qt.sendPostedEvents(panel, QEvent.DeferredDelete)


def test_live_debug_is_off_until_requested(opt_in_panel):
    build, starts, _ = opt_in_panel
    panel = build()
    panel.refresh()
    assert starts == [] and panel.start_button.isEnabled()
    assert '默认关闭' in panel.status_label.text()


@pytest.mark.parametrize('how', ['flag', 'env'])
def test_agent_launch_switch_starts_live_debug(opt_in_panel, monkeypatch, how):
    build, starts, _ = opt_in_panel
    if how == 'flag':
        monkeypatch.setattr('sys.argv', ['main.py', '--live-debug'])
    else:
        monkeypatch.setenv('OK_ZZZ_LIVE_DEBUG', '1')
    panel = build()
    assert starts == [panel]


def test_agent_request_file_starts_a_running_app_once(opt_in_panel):
    from src.live.request import write_request
    build, starts, folder = opt_in_panel
    panel = build()
    panel.refresh()
    assert starts == []
    write_request(folder)
    panel.refresh()
    assert starts == [panel] and not (folder/'request').exists()  # Consumed: not repeated.
    panel.refresh()
    assert starts == [panel]


def test_find_session_handles_session_disappearing_during_sort(tmp_path, monkeypatch):
    from pathlib import Path
    from src.live.client import find_session

    session = tmp_path/'debug/live/session.json'
    session.parent.mkdir(parents=True)
    session.write_text('{}', encoding='utf-8')
    original_stat = Path.stat
    calls = 0

    def remove_before_sort(path, *args, **kwargs):
        nonlocal calls
        if path == session:
            calls += 1
            if calls == 2:
                path.unlink()
                raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'stat', remove_before_sort)
    with pytest.raises(ValueError, match='没有运行中的实时调试接口'):
        find_session(tmp_path)


def test_client_enable_waits_for_the_requested_session(tmp_path):
    from src.live.client import enable_session
    folder = tmp_path/'debug/live'
    services = []

    def app():  # Stands in for the running ok-zzz noticing the request file.
        deadline = time.monotonic()+5
        while not (folder/'request').exists() and time.monotonic() < deadline:
            time.sleep(.05)
        (folder/'request').unlink()
        service = LiveDebugService(SubstituteGame(), folder, interval=.05)
        services.append(service)
        service.start()
    thread = threading.Thread(target=app)
    thread.start()
    try:
        session = enable_session(tmp_path, timeout=10)
        assert session == folder/'session.json'
        assert LiveClient(session).request('/status')['monitoring']
        assert enable_session(tmp_path, timeout=1) == session  # Already on: no new request.
        assert not (folder/'request').exists()
    finally:
        thread.join(timeout=6)
        for service in services:
            service.stop()


def test_client_enable_reports_and_cleans_up_when_no_app_answers(tmp_path):
    from src.live.client import enable_session
    with pytest.raises(ValueError, match='未开启实时调试'):
        enable_session(tmp_path, timeout=1)
    assert not (tmp_path/'debug/live/request').exists()


def test_save_frame_keeps_the_status_frame_when_capture_advances(tmp_path, monkeypatch):
    client = LiveClient.__new__(LiveClient)
    client.session = tmp_path/'session.json'
    frames = {42: b'frame-42', 43: b'frame-43'}
    current_id = 42

    def request(path, *, binary=False):
        nonlocal current_id
        latest = current_id
        current_id = 43  # A new frame arrives between the two requests.
        if path == '/status':
            return {'frame': {'id': latest, 'hwnd': 101}, 'control': False}
        prefix, _, pinned = path.partition('?id=')
        assert prefix == '/frame.png' and binary
        selected = int(pinned) if pinned else latest
        return frames[selected], {'X-Frame-Id': str(selected)}

    monkeypatch.setattr(client, 'request', request)
    destination = tmp_path/'frame.png'
    result = client.save_frame(destination)
    saved = json.loads(destination.with_suffix('.json').read_text(encoding='utf-8'))

    assert destination.read_bytes() == frames[42]
    assert result['frame_id'] == saved['image_frame_id'] == saved['status']['frame']['id'] == 42


@pytest.mark.parametrize(('frame', 'error'), [
    (None, '尚无游戏画面'),
    ({'id': 42}, '截图帧与状态帧不一致'),
])
def test_save_frame_does_not_write_output_without_a_matching_frame(tmp_path, frame, error):
    client = LiveClient.__new__(LiveClient)
    client.session = tmp_path/'session.json'
    client.request = Mock(side_effect=[{'frame': frame}, (b'other-frame', {'X-Frame-Id': '43'})])
    destination = tmp_path/'frame.png'

    with pytest.raises(ValueError, match=error):
        client.save_frame(destination)

    assert not destination.exists()
    assert not destination.with_suffix('.json').exists()


def test_live_preview_rejects_frozen_capture_and_stops_inputs(monkeypatch):
    import numpy as np
    from ok import og
    from src.live import runtime as live_runtime
    from src.runtime import frozen_capture

    frame = np.full((32, 32, 3), 80, np.uint8)
    current = [frame]
    clock = [100.0]
    method = SimpleNamespace(name='Windows Graphics Capture',
        hwnd_window=SimpleNamespace(hwnd=101), get_frame=Mock(side_effect=lambda: current[0]),
        close=Mock())
    stop_assistant = Mock()
    executor = SimpleNamespace(method=method, trigger_tasks=[SimpleNamespace(_stop_engine=stop_assistant)],
                               _frame=frame)
    battle = SimpleNamespace(stop_auto_battle=Mock())
    controller = SimpleNamespace(cancel_inputs=Mock())
    context = SimpleNamespace(_auto_battle_context=battle, controller=controller)
    monkeypatch.setattr(og, 'executor', executor)
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(context_if_ready=lambda: context))
    monkeypatch.setattr(live_runtime.win32gui, 'IsWindow', lambda hwnd: hwnd == 101)
    monkeypatch.setattr(live_runtime.win32gui, 'IsWindowVisible', lambda hwnd: True)
    monkeypatch.setattr(live_runtime.win32gui, 'IsIconic', lambda hwnd: False)
    monkeypatch.setattr(live_runtime.win32gui, 'GetClientRect', lambda hwnd: (0, 0, 640, 360))
    monkeypatch.setattr(live_runtime.win32gui, 'GetWindowText', lambda hwnd: 'game')
    monkeypatch.setattr(live_runtime.win32gui, 'GetForegroundWindow', lambda: 0)
    monkeypatch.setattr(frozen_capture, 'time', SimpleNamespace(time=lambda: clock[0]))
    recorder = Mock()
    monkeypatch.setattr('src.diagnostics.recorder.recorder.observe', recorder)

    runtime = live_runtime.GameRuntime(SimpleNamespace(window_hwnd=lambda: 101), None)
    runtime.service = SimpleNamespace(frames=[])
    preview = executor._desktop_preview = Mock()
    captured = runtime.capture()
    assert captured[0] is frame
    recorder.assert_called_once_with(frame, captured_at=captured[2])
    preview.observe.assert_called_once()
    assert preview.observe.call_args.args[2] is frame

    # Reuse frames recently published by the automation, but refresh the idle preview
    # before a short interaction or countdown has already disappeared.
    runtime.service = LiveDebugService(runtime, '.')
    runtime.service.publish(*captured)
    monkeypatch.setattr(live_runtime, 'time', SimpleNamespace(time=lambda: captured[2] + .04))
    assert runtime.capture() is None
    method.get_frame.assert_called_once_with()
    monkeypatch.setattr(live_runtime, 'time', SimpleNamespace(time=lambda: captured[2] + .15))
    clock[0] = 116
    assert runtime.capture() is None
    assert method.get_frame.call_count == 2
    assert executor._frame is None
    method.close.assert_called_once()
    stop_assistant.assert_called_once()
    battle.stop_auto_battle.assert_called_once()
    controller.cancel_inputs.assert_called_once()
    assert recorder.call_count == 1
    assert preview.observe.call_count == 1

    current[0] = np.full_like(frame, 81)
    clock[0] = 117
    recovered = runtime.capture()
    assert recovered[0] is current[0]
    assert recorder.call_count == 2
    assert preview.observe.call_count == 2


@pytest.mark.parametrize('when,action,expected_count', [
    ('before', 'move_w', 0), ('report', 'move_w', 1),
    ('hold', 'move_w', 1), ('second', 'pad_ls_up+ls_right', 1)])
def test_interrupted_gamepad_input_distinguishes_partial_hold_from_refusal(when, action, expected_count):
    from src.live.runtime import GameRuntime
    runtime = GameRuntime(SimpleNamespace(), None)
    runtime.window_input = Mock()
    runtime.control_target = dict(hwnd=101)
    runtime.control_target_valid = Mock(return_value=True)
    runtime.keys = {'move_w': 'xbox_ls_up'}
    guard = SimpleNamespace(interruptions=0)
    pad = runtime.pad = Mock(focus_guard=guard, pressed_reports=0)
    cancel = threading.Event()

    def press(key):
        if when == 'report':
            pad.pressed_reports += 1
            return False
        if when == 'hold':
            guard.interruptions += 1
        return when != 'before' and key != 'xbox_ls_right'

    pad.press.side_effect = press
    result = runtime.input(dict(op='action', action=action, duration=.1), cancel)
    assert not result and pad.release.call_count == expected_count
    if expected_count:
        assert result.pressed_count == expected_count
        assert result.requested_count == (2 if when == 'second' else 1)
        pad.release.assert_called_once_with('xbox_ls_up')
    else:
        assert result is False


def test_analyze_uses_the_frames_source_size_for_hud_alignment(ctx, monkeypatch):
    """The frame record's source size, not the 1920x1080 preview shape, drives HUD alignment."""
    from pathlib import Path

    import cv2
    from ok import og
    from onedragon.base.screen import screen_utils
    from src.live import runtime as live_runtime

    frame = cv2.imread(str(Path(__file__).parent/'fixtures/bagel/p1-run-hud.png'))
    assert frame.shape == (1080, 1920, 3)
    context = SimpleNamespace(auto_battle_context=ctx.auto_battle_context,
                              screen_loader=ctx.screen_loader, ocr=None, controller=None)
    monkeypatch.setattr(screen_utils, 'is_target_screen', lambda *args, **kwargs: False)
    monkeypatch.setattr(og, 'executor', SimpleNamespace(can_capture=lambda: False))
    monkeypatch.setattr(og, 'device_manager', SimpleNamespace(interaction=SimpleNamespace()))
    runtime = live_runtime.GameRuntime(SimpleNamespace(context=context),
                                       SimpleNamespace(call=lambda callback: callback()))
    command = {'op': 'analyze', 'ocr': False}
    assert runtime.analyze(frame, command, (3024, 1898))['attack_hud_visible'] is True
    assert runtime.analyze(frame, command, (1920, 1080))['attack_hud_visible'] is False

@pytest.mark.parametrize(('visible', 'minimized', 'expected_hwnd'), [
    (False, False, 0),
    (True, True, 0),
    (True, False, 101),
])
def test_live_runtime_target_requires_a_visible_non_minimized_window(monkeypatch, visible, minimized,
                                                                    expected_hwnd):
    from src.live import runtime as live_runtime

    monkeypatch.setattr(live_runtime.win32gui, 'IsWindow', lambda hwnd: hwnd == 101)
    monkeypatch.setattr(live_runtime.win32gui, 'IsWindowVisible', lambda hwnd: visible)
    monkeypatch.setattr(live_runtime.win32gui, 'IsIconic', lambda hwnd: minimized)
    monkeypatch.setattr(live_runtime.win32gui, 'GetClientRect', lambda hwnd: (0, 0, 1920, 1080))
    monkeypatch.setattr(live_runtime.win32gui, 'GetWindowText', lambda hwnd: 'game')
    monkeypatch.setattr(live_runtime.win32gui, 'GetForegroundWindow', lambda: 0)
    runtime = live_runtime.GameRuntime(SimpleNamespace(window_hwnd=lambda: 101), None)

    assert runtime.target()['hwnd'] == expected_hwnd
