"""Exercise the stdlib client through the loopback service and a substitute game."""
import argparse
import json
from types import SimpleNamespace
import time
from unittest.mock import Mock

import pytest

from src.live import agent
from src.live.check import SubstituteGame, wait_for_frame
from src.live.client import LiveClient, run
from src.live.service import LiveDebugService


@pytest.fixture
def session(tmp_path):
    game = SubstituteGame()
    service = LiveDebugService(game, tmp_path / 'live', interval=.05)
    game.service = service
    service.start()
    try:
        wait_for_frame(service)
        yield LiveClient(service.folder/'session.json'), game
    finally:
        service.stop()


def options(*argv):
    parser = argparse.ArgumentParser()
    agent.register(parser.add_subparsers(dest='operation'))
    return parser.parse_args(list(map(str, argv)))


def status(index=1, *, app='suibian_temple', task='OneDragonDailyTask', age=.1):
    window = {'hwnd': 101, 'geometry': [0, 0, 1920, 1080]}
    return dict(monitoring=True, control=True, frame={**window, 'id': index,
                'captured_at': time.time(), 'age_seconds': age},
                runtime=dict(window=window, current_task=task, application=app,
                             node='随便观', observed_at=time.time(),
                             step=dict(operation='游历', node='选择地点', seconds=8,
                                       stalled_seconds=6, status='移动')))


def test_snapshot_cli_with_roi_and_private_sidecar(session, tmp_path):
    client, game = session
    game.analyze = Mock(return_value={'ocr': [{'text': '开 工'}], 'private_field': 'omitted'})
    path = tmp_path/'test.png'
    assert run(['--session', str(client.session), 'snapshot', str(path), '--roi', '10', '20', '60', '50']) == 0
    data = json.loads(path.with_suffix('.json').read_text(encoding='utf8'))
    command = game.analyze.call_args.args[1]
    assert command['roi'] == [10, 20, 60, 50]
    assert data['result']['frame']['id'] == data['image_frame_id'] == command['frame_id']
    assert path.read_bytes().startswith(b'\x89PNG')
    assert data['result']['ocr'][0]['text'] == '开 工'
    assert not any(key in json.dumps(data) for key in ['session_id', 'token', 'private_field', 'hwnd'])
    assert not game.inputs


def test_map_inspection_pins_read_only_analysis(session):
    client, game = session
    location = dict(map='城郊幻境', position=[35, 521], dots=[[16, -1]])
    game.analyze = Mock(return_value={'bagel': location})
    result = agent.execute(client, options('inspect', '--bagel-map', '城郊幻境'))
    assert result['bagel'] == location
    command = game.analyze.call_args.args[1]
    assert command['bagel_map'] == '城郊幻境' and command['ocr'] is False
    assert not game.inputs
    with pytest.raises(ValueError, match='bagel_map'):
        client.command(dict(op='analyze', frame_id=command['frame_id'], bagel_map='其他'))
    with pytest.raises(ValueError, match='bagel_map'):
        client.command(dict(op='acquire', mode='gamepad', bagel_map='城郊幻境'))


def test_step_bagel_near_uses_one_press_and_stable_new_positions(session, tmp_path):
    client, game = session
    layer = '城郊幻境/05_1_0'
    locations = [dict(map='城郊幻境', layer=layer, hud=True, position=pos, heading=120.4)
                 for pos in ([994, 692], [980, 692], [993, 701], [994, 703])]
    game.analyze = Mock(side_effect=[{'bagel': p} for p in locations])
    result = agent.execute(client, options('step', 'move_w', tmp_path/'p', '--once', '--no-ocr',
                                          '--expect-bagel', layer, 994, 692, 8,
                                          '--until-bagel', layer, 994, 703, 3, '--settle', .1))
    assert result['matched'] and result['delivered'] and result['stable'] == 2 and result['observed'] == 3
    assert len(game.inputs) == 1 and not game.control_target
    for key, index in [('before', 0), ('after', -1)]:
        assert result[key]['bagel'] == locations[index]
        path = tmp_path/'p'/f'{key}.json'
        saved = json.loads(path.read_text(encoding='utf-8'))
        assert saved['result']['bagel'] == locations[index]
        assert saved['image_frame_id'] == result[key]['frame_id']


@pytest.mark.parametrize('override', [
    dict(layer='城郊幻境/05_1_1'), dict(position=[True, 702]), dict(position=None),
    dict(hud=False), dict(position=[996, 701]), dict(position=[994., 692]), dict(layer=None),
])
def test_step_bagel_near_rejects_unverified_location_before_input(session, tmp_path, override):
    client, game = session
    target = '城郊幻境/05_1_0'
    loc = dict(map='城郊幻境', hud=True, layer=target, position=[994, 692])
    game.analyze = Mock(return_value={'bagel': loc | override})
    game.acquire = Mock(wraps=game.acquire)
    result = agent.execute(client, options('step', 'move_w', tmp_path/'bad', '--once', '--no-ocr',
                                          '--expect-bagel', target, 994, 692, 8))
    assert not result['delivered'] and '定位' in result['error']
    assert not game.inputs
    game.acquire.assert_not_called()


@pytest.mark.parametrize('args', [
    ('--until-bagel','城郊幻境/05_1_0', 1, 1, 0),
    ('--expect-bagel','城郊幻境/05_1_0', -1, 1, 5),
    ('--expect-bagel','05_1_0', 1, 1, 5),
    ('--expect-bagel','城郊幻境/../foo', 1, 1, 5),
    ('--expect-bagel','城郊幻境/05_1_0', 1, 1, 5, '--bagel-map', '黑水基地'),
    ('--expect-bagel','城郊幻境/05_1_0', 1, 1, 5, '--patrol-near', 'x_3', 10, 15, 10),
    ('--expect-bagel','城郊幻境/05_1_0', 1, 1, 5, '--until-bagel','黑水基地/Custom1', 1, 2, 5),
])
def test_step_rejects_invalid_bagel_locations(tmp_path, args):
    client = Mock()
    with pytest.raises(ValueError, match='贝果'):
        agent.execute(client, options('step', 'move_w', tmp_path/'p', '--once', '--no-ocr', *args))
    client.command.assert_not_called()
    client.request.assert_not_called()


def test_patrol_probe_is_read_only_and_keeps_the_same_frame(session, tmp_path):
    client, game = session
    near = ['former_employee_community_3', 1410, 1050, 56]
    matched = dict(route=near[0], position=[1409, 1053], heading=252.7)
    game.analyze = Mock(return_value={'patrol': matched})
    info = agent.execute(client, options('inspect', '--patrol-near', *near))
    assert info['patrol'] == matched
    sent = game.analyze.call_args.args[1]
    assert sent['patrol_near'] == near and sent['frame_id'] == info['frame_id']
    assert not game.inputs and not info['control']
    game.analyze.return_value = {'patrol': dict(route=near[0], position=None)}
    result = agent.execute(client, options('step', 'move_w', tmp_path/'lost', '--once', '--no-ocr',
                                           '--patrol-near', *near))
    assert not result['delivered'] and '定位' in result['error']
    assert not game.inputs and not game.control_target


@pytest.mark.parametrize('near', [
    ['bad', 1, 1, 10], ['x_3', 1, 1, 0], ['x_3', True, 1, 20], ['x_3', -1, 1, 20], ['x_3', 1, 1],
])
def test_patrol_probe_rejects_malformed_ranges_before_input(session, near):
    client, game = session
    with pytest.raises(ValueError, match='patrol_near'):
        client.command(dict(op='analyze', frame_id=1, patrol_near=near))
    assert not game.inputs


@pytest.mark.parametrize('reply', [
    {}, {'patrol': {'route': 'x_2', 'position': [10, 15]}},
    {'patrol': {'route': 'x_3', 'position': [True, 15]}},
    {'patrol': {'route': 'x_3', 'position': [20, 25]}},
    {'patrol': {'route': 'x_3'}},
])
def test_patrol_probe_checks_service_reply_before_borrowing(session, tmp_path, reply):
    client, game = session
    game.analyze = Mock(return_value=reply)
    game.acquire = Mock(wraps=game.acquire)
    with pytest.raises(ValueError, match='定位'):
        agent.execute(client, options('step', 'move_w', tmp_path/'bad', '--once', '--no-ocr',
                                      '--patrol-near', 'x_3', 10, 15, 10))
    game.acquire.assert_not_called()
    assert not game.inputs


def test_patrol_probe_links_both_saved_frames(session, tmp_path):
    client, game = session
    game.analyze = Mock(side_effect=[{'patrol': dict(route='x_3', position=p)}
                                    for p in ([10, 15], [16, 23])])
    result = agent.execute(client, options('step', 'move_w', tmp_path/'ok', '--once', '--no-ocr',
                                           '--patrol-near', 'x_3', 10, 15, 10, '--settle', .1))
    assert len(game.inputs) == 1 and result['delivered']
    for key, pos in (('before', [10, 15]), ('after', [16, 23])):
        assert result[key]['patrol']['position'] == pos
        saved = json.loads((tmp_path/'ok'/f'{key}.json').read_text(encoding='utf-8'))
        assert saved['result']['patrol'] == result[key]['patrol']
        assert saved['image_frame_id'] == result[key]['frame_id']


@pytest.mark.parametrize('analysis', [{}, {'bagel': {'map': '雅努斯幻境'}}])
def test_map_snapshot_rejects_missing_or_other_layer(tmp_path, analysis):
    path = tmp_path / 'incorrect.png'
    client = Mock(session=tmp_path / 'session.json')
    client.request.side_effect = [status(), (b'image', {'X-Frame-Id': '1'})]
    client.command.return_value = {'result': {'frame': status()['frame'], **analysis}}
    with pytest.raises(ValueError, match='定位结果'):
        agent.execute(client, options('snapshot', path, '--bagel-map', '城郊幻境', '--no-ocr'))
    assert not path.exists() and not path.with_suffix('.json').exists()


def test_snapshot_rejects_mismatched_analysis_before_writing(tmp_path):
    path = tmp_path / 'bad.png'
    client = Mock(session=tmp_path / 'session.json')
    client.request.side_effect = [status(), (b'image', {'X-Frame-Id': '1'})]
    client.command.return_value = {'result': {'frame': status(2)['frame']}}
    with pytest.raises(ValueError, match='识别帧'):
        agent.execute(client, options('snapshot', path))
    assert not path.exists() and not path.with_suffix('.json').exists()


def test_wait_for_squad_progress_uses_fresh_observations_and_traces_changes(tmp_path):
    frames = [status(i) for i in range(5)]
    for i, (frame, value) in enumerate(zip(frames, [1, 0, 0, 0, 0])):
        frame['runtime']['observed_at'] = time.time() - 1 + .05 * min(i, 3)
        frame['runtime']['step']['counter'] = dict(unit='队伍', current=value, total=4)
    client = Mock()
    client.request.side_effect = frames
    path = tmp_path/'progress.jsonl'
    result = agent.execute(client, options('wait', '--app', 'suibian_temple', '--counter', 0, 4,
                                           '--interval', .1, '--timeout', 2, '--trace', path))
    assert result['matched'] and client.request.call_count == 3
    records = [json.loads(line) for line in path.read_text('utf8').splitlines()]
    assert [event['counter']['current'] for event in records[:-1]] == [1, 0]
    client.command.assert_not_called()


@pytest.mark.parametrize('args', [('-1', '4'), ('5', '4'), ('0', '0'), ('1', '2', '--idle')])
def test_wait_rejects_invalid_counter_before_reading_status(args):
    client = Mock()
    with pytest.raises(ValueError):
        agent.execute(client, options('wait', '--counter', *args))
    client.request.assert_not_called()


def test_wait_matches_inner_node_and_timeout_is_structured():
    s = status()
    client = Mock()
    client.request.return_value = s
    args = options('wait', '--node', '选择地点', '--app', 'suibian_temple',
                   '--stalled', 5, '--stable', 1, '--timeout', .11, '--interval', .1)
    assert agent.execute(client, args)['matched']
    s['runtime']['step']['stalled_seconds'] = 2
    assert not agent.execute(client, args)['matched']
    s['runtime']['current_task'] = None
    result = agent.execute(client, args)
    assert result['matched'] is False and result['error'] and not result['app'] and not result['step']


def test_wait_requires_distinct_matching_frames_and_resets_streak(tmp_path):
    client = Mock(session=tmp_path/'session.json')
    frames = [status(i) for i in (1, 1, 2, 3, 4)]
    client.request.side_effect = [*frames, (b'last', {'X-Frame-Id': '4'})]
    client.command.side_effect = [{'result': {'frame': status(i)['frame'], 'ocr': [{'text': word}]}}
                                  for i, word in enumerate(('开 工', '请稍候', '开工中', '开工中'), 1)]
    result = agent.execute(client, options('wait', '--text', '开工', '--interval', .1,
                                           '--save', tmp_path/'last.png'))
    assert result['frame_id'] == 4 and client.command.call_count == 4
    assert (tmp_path/'last.png').read_bytes() == b'last'


def test_wait_idle_with_hit_and_no_active_app():
    client = Mock()
    s = status(task=None)
    s['dry_run'] = {'hits': [{'operation': '制造', 'node': '随便观-开始制造'}]}
    client.request.return_value = s
    result = agent.execute(client, options('wait', '--idle', '--hit', '随便观-开始制造', '--stable', 1))
    assert result['matched'] and result['app'] is None and result['hit'] == s['dry_run']['hits'][0]


def test_queued_launch_is_not_idle_and_hides_previous_outcome():
    client = Mock()
    s = status(task=None)
    s['runtime'].update(pending_tasks=['OneDragonDailyTask'], last_run={'reason': 'FAILED'})
    client.request.return_value = s
    result = agent.execute(client, options('inspect'))
    assert result['pending'] == ['OneDragonDailyTask'] and not result['last_run']
    assert not agent.execute(client, options('wait', '--idle', '--stable', 1, '--timeout', .1))['matched']


def test_output_collision_preserves_session_and_evidence(session, tmp_path):
    client, game = session
    raw = client.session.read_bytes()
    existing = tmp_path/'frame.json'
    existing.write_text('original', encoding='utf8')
    for output in (client.session, existing, tmp_path/'frame.png'):
        assert run(['--session', str(client.session), '--output', str(output),
                    'snapshot', str(tmp_path/'frame.png')]) == 1
    assert client.session.read_bytes() == raw and existing.read_text(encoding='utf8') == 'original'
    assert not (tmp_path/'frame.png').exists()
    assert run(['--session', str(client.session), 'frame', str(client.session.with_suffix('.png'))]) == 1
    assert client.session.read_bytes() == raw and not game.inputs


def test_run_output_cannot_overwrite_the_trace_being_recorded(session, tmp_path):
    client, game = session
    trace = tmp_path/'run.jsonl'
    folder = trace.with_suffix('.frames')
    for output in (trace, folder, folder/'1.jpg'):
        assert run(['--session', str(client.session), '--output', str(output),
                    'run', 'App_ShiyuDefense', '--trace', str(trace), '--trace-frames', '2']) == 1
        assert not trace.exists() and not folder.exists() and not game.inputs


def test_step_cannot_overwrite_its_own_evidence(session, tmp_path):
    client, game = session
    folder = tmp_path/'one'
    client.command({'op': 'acquire', 'mode': 'gamepad'})
    assert run(['--session', str(client.session), '--output', str(folder/'after.json'),
                'step', 'back', str(folder)]) == 1
    assert not game.inputs and not folder.exists()


def test_step_exact_match_and_no_implicit_control(session, tmp_path):
    client, game = session
    args = options('step', 'confirm', tmp_path/'one', '--expect', '确认')
    with pytest.raises(ValueError, match='接管'):
        agent.execute(client, args)
    client.command({'op': 'acquire', 'mode': 'gamepad'})
    game.analyze = Mock(return_value={'ocr': [{'text': '暂不确认'}]})
    result = agent.execute(client, args)
    assert result['error'] and result['delivered'] is False
    assert not game.inputs


def test_step_delivers_once_and_pins_both_frames(session, tmp_path):
    client, game = session
    client.command({'op': 'acquire', 'mode': 'gamepad'})
    game.analyze = Mock(return_value={'ocr': [{'text': '返 回'}]})
    args = options('step', 'back', tmp_path/'once', '--settle', .1, '--expect', '返回')
    result = agent.execute(client, args)
    assert result['delivered'] and len(game.inputs) == 1
    assert game.inputs[0]['frame_id'] == result['before']['frame_id'] < result['after']['frame_id']
    with pytest.raises(FileExistsError):
        agent.execute(client, args)
    assert len(game.inputs) == 1


def test_step_waits_for_new_matching_frames_without_sending_again(session, tmp_path):
    client, game = session
    texts = iter(('录 像 店', '', '地图', '地图说明', '地图', '地图'))
    game.analyze = Mock(side_effect=lambda *a, **kw: {'ocr': [{'text': next(texts)}], 'normal_world': True})
    args = options('step', 'back', tmp_path/'verify', '--once', '--settle', 0,
                   '--roi', 0, 1, 45, 56, '--expect', '录像店', '--expect-world',
                   '--after-roi', 100, 110, 220, 230, '--until', '地图', '--timeout', 5)
    result = agent.execute(client, args)
    assert result['delivered'] and result['matched'] and result['stable'] == 2 and result['observed'] == 5
    assert len(game.inputs) == 1 and not client.request('/status')['control']
    assert args.roi == [0, 1, 45, 56]
    for side, rect in (('before', args.roi), ('after', args.after_roi)):
        saved = json.loads((args.folder / (side + '.json')).read_text('utf8'))
        assert saved['roi'] == rect and saved['image_frame_id'] == result[side]['frame_id']
        assert not saved['runtime']['control']


def test_step_does_not_press_outside_the_world(session, tmp_path):
    client, game = session
    game.analyze = Mock(return_value={'normal_world': False})
    args = options('step', 'back', tmp_path/'before', '--once', '--no-ocr', '--expect-world')
    result = agent.execute(client, args)
    assert not result['delivered'] and '大世界' in result['error'] and not game.inputs


def test_until_world_works_without_ocr_and_preserves_partial_input(session, tmp_path):
    from src.live.service import InterruptedAction
    client, game = session
    game.input = Mock(return_value=InterruptedAction(1, 1))
    game.analyze = Mock(return_value={'normal_world': True})
    args = options('step', 'back', tmp_path/'partial', '--once', '--no-ocr', '--settle', 0,
                   '--until-world', '--stable', 1)
    result = agent.execute(client, args)
    assert result['partial'] and not result['delivered'] and result['matched'] and '中途' in result['error']
    assert game.input.call_count == 1 and not result['after']['control']


def test_step_timeout_keeps_unmatched_evidence_and_delivery(session, tmp_path):
    client, game = session
    game.analyze = Mock(return_value={'normal_world': False})
    args = options('step', 'back', tmp_path/'unmatched', '--once', '--no-ocr', '--settle', 0,
                   '--until-world', '--timeout', 1.5)
    result = agent.execute(client, args)
    assert result['delivered'] and not result['matched'] and result['observed'] >= 1 and result['stable'] == 0
    assert result['error'] and result['after']['frame_id'] > result['before']['frame_id']
    assert (args.folder/'after.png').exists() and not result['after']['control'] and len(game.inputs) == 1


@pytest.mark.parametrize('flags', [
    ['--no-ocr', '--until', '确认'], ['--expect', '返回', '--until', ' '],
    ['--stable', '2'], ['--until-world', '--stable', '0'], ['--after-roi', '0', '20', '100', '1080'],
])
def test_step_rejects_bad_after_check_before_input(tmp_path, flags):
    client = Mock()
    args = options('step', 'back', tmp_path/'invalid', '--once', *flags)
    with pytest.raises(ValueError):
        agent.execute(client, args)
    assert not args.folder.exists()
    client.command.assert_not_called()


def test_one_shot_step_checks_text_before_borrowing_and_returns_the_pad(session, tmp_path):
    client, game = session
    game.acquire = Mock(wraps=game.acquire)
    result = agent.execute(client, options('step', 'back', tmp_path/'no', '--once', '--expect', '返回'))
    assert not result['delivered'] and not game.inputs
    game.acquire.assert_not_called()
    args = options('step', 'back', tmp_path/'yes', '--once', '--no-ocr', '--settle', .1)
    result = agent.execute(client, args)
    assert result['delivered'] and result['gamepad_type'] == 'xbox'
    game.acquire.assert_called_once_with('gamepad', idle_only=True)
    assert game.inputs[0]['op'] == 'action'
    assert result['before']['frame_id'] == game.inputs[0]['frame_id'] < result['after']['frame_id']
    assert not client.request('/status')['control'] and game.control_target is None
    with pytest.raises(FileExistsError):
        agent.execute(client, args)
    assert len(game.inputs) == 1


def test_once_reports_the_device_used_for_an_isolated_desktop(session, tmp_path):
    client, game = session
    acquire = game.acquire
    game.acquire = lambda *a, **kw: dict(acquire(*a, **kw), gamepad_fallback='isolated_desktop')
    result = agent.execute(client, options('step', 'back', tmp_path/'private', '--once', '--no-ocr', '--settle', .1))
    assert result['delivered'] and result['gamepad_type'] == 'xbox'
    assert result['gamepad_fallback'] == 'isolated_desktop'
    assert not client.request('/status')['control']


@pytest.mark.parametrize('failure', ['partial', 'exception', 'window'])
def test_one_shot_always_releases_and_never_retries(session, tmp_path, failure):
    from src.live.service import InterruptedAction
    client, game = session
    if failure == 'window':
        acquire = game.acquire

        def changed(mode, **kwargs):
            game.hwnd += 1
            return acquire(mode, **kwargs)
        game.acquire = changed
        game.input = Mock()
    elif failure == 'exception':
        game.input = Mock(side_effect=RuntimeError('模拟报告出错'))
    else:
        game.input = Mock(return_value=InterruptedAction(1, 1))
    result = agent.execute(client, options('step', 'back', tmp_path/'one', '--once', '--no-ocr', '--settle', .1))
    assert result['error'] and not result['delivered']
    if failure == 'partial':
        assert result['partial'] and result['after']['frame_id'] > result['before']['frame_id']
    elif failure == 'window':
        assert result['delivered'] is False and '未发送' in result['error']
    else:
        assert result['delivered'] is None
    assert game.input.call_count == (0 if failure == 'window' else 1)
    assert not client.request('/status')['control'] and game.control_target is None


def test_one_shot_rejects_an_existing_lease_and_old_service(session, tmp_path):
    client, game = session
    args = options('step', 'back', tmp_path/'one', '--once')
    client.command({'op': 'acquire'})
    with pytest.raises(ValueError, match='接管'):
        agent.execute(client, args)
    assert client.request('/status')['control'] and not game.inputs
    old = Mock()
    old.request.return_value = dict(status(task=None), control=False, commands=['action'])
    with pytest.raises(ValueError, match='版本'):
        agent.execute(old, args)
    old.command.assert_not_called()
    assert not args.folder.exists()


def test_one_shot_refreshes_only_the_expired_after_frame(session, tmp_path):
    client, game = session
    service = game.service
    execute = service._execute
    expired = []

    def age_one_analysis(command, generation):
        if command['op'] == 'analyze' and game.inputs and not expired:
            frame_id = command['frame_id']
            with service.lock:
                item = next(f for f in service.frames if f['id'] == frame_id)
                item['captured_at'] -= 5
                expired.append(frame_id)
        return execute(command, generation)

    service._execute = age_one_analysis
    game.acquire = Mock(wraps=game.acquire)
    result = agent.execute(client, options('step', 'move_w', tmp_path/'late', '--once', '--no-ocr',
                                           '--settle', .1, '--timeout', 3))
    assert len(game.inputs) == 1 and game.acquire.call_count == 1
    assert result['delivered'] and result['after']['frame_id'] > expired[0]
    assert not result['after']['control']
    assert {p.name for p in (tmp_path/'late').iterdir()} == {
        'before.png', 'before.json', 'after.png', 'after.json'}


def test_partial_step_keeps_after_frame_and_never_replays_input(session, tmp_path):
    from src.live.service import InterruptedAction
    client, game = session
    client.command({'op': 'acquire', 'mode': 'gamepad'})
    game.input = Mock(return_value=InterruptedAction(1, 1))
    result = agent.execute(client, options('step', 'back', tmp_path/'cut', '--settle', .1, '--no-ocr'))
    assert result['delivered'] is False and result['partial'] is True
    assert result['pressed_count'] == result['requested_count'] == 1
    assert '中途' in result['error'] and result['after']['frame_id'] > result['before']['frame_id']
    assert (tmp_path/'cut/after.png').exists() and game.input.call_count == 1


def test_step_rejects_changed_target_after_input(tmp_path):
    client = Mock(session=tmp_path/'session.json')
    before = status(task=None)
    after = status(3, task=None)
    after['frame']['hwnd'] = 900
    client.request.side_effect = [before, (b'before', {'X-Frame-Id': '1'}), after]
    client.command.side_effect = [{'result': {'frame': before['frame']}},
                                  {'finished_at': time.time(), 'result': {'delivered': True}}]
    result = agent.execute(client, options('step', 'back', tmp_path/'move', '--settle', 0))
    assert result['error'] and result['delivered'] and 'after' not in result


def test_live_progress_exposes_inner_step_then_only_the_outcome(monkeypatch):
    from src.live.runtime import application_progress
    from src.runtime import stage_watchdog
    monitor = stage_watchdog.StageWatchdog(lambda: {}, Mock())
    monkeypatch.setattr(stage_watchdog, 'active', monitor)
    run_ctx = SimpleNamespace(current_application=SimpleNamespace(_current_node=SimpleNamespace(cn='执行')),
                              current_app_id='suibian_temple',
                              progress_value={'当前步骤': '制造坊 · 开工', '步骤状态': 'UID: 123456789'}.get)
    op = SimpleNamespace(op_name='制造坊', ctx=SimpleNamespace(run_context=run_ctx),
                         _current_node=SimpleNamespace(cn='开工'), _current_node_start_time=time.time()-3)
    assert 'step' not in application_progress(run_ctx)
    monitor.enter(op)
    summary = application_progress(run_ctx)
    assert summary['step']['node'] == '开工' and summary['step']['seconds'] >= 3
    assert '123456789' not in summary['step']['status']
    op._current_node = SimpleNamespace(cn='收获')
    assert application_progress(run_ctx)['step']['status'] == ''
    run_ctx.current_application = None
    run_ctx.last_run_result = SimpleNamespace(app_id='suibian_temple', finish_reason='FAILED')
    run_ctx.last_application_result = SimpleNamespace(status='材料不足')
    assert application_progress(run_ctx) == {'last_run': {
        'application': 'suibian_temple', 'reason': 'FAILED', 'status': '材料不足'}}

@pytest.mark.parametrize('app_id,values,expected', [
    ('charge_plan', dict(restore_charge='不使用', plan_list=[{'name': 'private'}]),
     dict(restore_charge='不使用', plan_count=1)),
    ('coffee', dict(transport_point='布亚斯特城区 - 片刻闲', run_charge_plan_afterwards=False),
     dict(transport_point='布亚斯特城区 - 片刻闲', run_charge_plan_afterwards=False)),
    ('suibian_temple', dict(adventure_duration='HOUR_20', craft_quantity_limit=True,
                           good_goods_purchase_enabled=False, boo_box_purchase_enabled='true'),
     dict(adventure_duration='HOUR_20', good_goods_purchase_enabled=False)),
    ('bagel', dict(mode='extract', loadout_preset='private', map='private', auto_buy_keycard=False),
     dict(mode='extract', has_loadout_preset=True, auto_buy_keycard=False)),
    ('shiyu_defense', dict(critical_team_1=1, critical_team_2=123456789, critical_max_node_idx=4),
     dict(critical_team_1=1, critical_max_node_idx=4)),
    ('life_on_line', dict(daily_plan_times=1, predefined_team_idx=-1, name='private'),
     dict(daily_plan_times=1, predefined_team_idx=-1)),
    ('unknown', dict(mode='extract'), {}),
])
def test_live_settings_only_report_allowed_effective_options(app_id, values, expected, monkeypatch):
    from src.live.runtime import application_progress
    from src.runtime import stage_watchdog
    monkeypatch.setattr(stage_watchdog, 'active', None)
    app = SimpleNamespace(config=SimpleNamespace(**values, path='private'))
    progress = application_progress(SimpleNamespace(current_application=app, current_app_id=app_id))
    assert progress.get('settings', {}) == expected
    item = status(app=app_id)
    item['runtime'].update(progress)
    assert agent._summary(item)['settings'] == expected
    item['runtime']['current_task'] = None
    assert agent._summary(item)['settings'] == {}


def test_timeline_reports_settings_changes_once_and_filters_external_rows(tmp_path):
    from src.live.trace_summary import summarize
    path = tmp_path / 'settings.jsonl'
    with path.open('wb') as stream:
        timeline = agent._Timeline(stream)
        for index, limit in enumerate((1, 1, 0)):
            item = status(index)
            item['runtime']['settings'] = dict(craft_quantity_limit=limit, adventure_duration='private')
            timeline.observe(agent._summary(item))
        timeline.write(dict(frame_id=4, app='coffee', settings={'transport_point': 'private', 'path': 'private'}))
    rows = path.read_text(encoding='utf-8').splitlines()
    assert len(rows) == 3
    assert 'private' not in ''.join(rows[:2])
    assert summarize(path)['settings'] == {'suibian_temple': {'craft_quantity_limit': 0}}


def test_wait_and_step_reject_stale_or_queued_status(tmp_path):
    client = Mock()
    before = status(task=None)
    before['runtime']['observed_at'] -= 4
    client.request.return_value = before
    assert not agent.execute(client, options('wait', '--idle', '--stable', 1, '--timeout', .1))['matched']
    with pytest.raises(ValueError, match='接管'):
        agent.execute(client, options('step', 'back', tmp_path/'old'))
    before['runtime'].update(observed_at=time.time(), pending_tasks=['OneDragonDailyTask'])
    with pytest.raises(ValueError, match='接管'):
        agent.execute(client, options('step', 'back', tmp_path/'pending'))
    client.command.assert_not_called()


def test_guard_examples_always_target_registered_tasks():
    from src.config import config
    from src.live.guards import profile, profiles
    from zzz_od.application.app_options_data import APP_OPTIONS

    tasks = {task for _, task in config['onetime_tasks']}
    apps = {row.get('app_id') for row in APP_OPTIONS}
    for entry in profiles().values():
        parsed = options(*entry['argv'])
        assert parsed.task in tasks and parsed.guard
        assert entry['app'] in apps
        assert entry['before'] == list(profile(parsed.task, parsed.app))
        if parsed.task == 'OneDragonDailyTask':
            assert parsed.app == entry['app']


def test_run_guards_are_applied_on_server_and_wait_skips_previous_outcome(session, tmp_path):
    from onedragon.base.operation import dry_run
    client, game = session
    original = game.task
    calls = []

    def start(task, action, app=None):
        calls.append((task, action, app))
        assert '随便观-派遣' in dry_run.stop_before() and '处理制造坊' in dry_run.stop_before()
        dry_run.record_hit('随便观', '随便观-派遣')
        dry_run.end_run()
        return original(task, action, app=app)

    game.task = start
    try:
        profiles = agent.execute(client, options('guards'))
        assert len(profiles['App_SuibianTemple']['before']) == 9
        path = tmp_path/'result.png'
        result = agent.execute(client, options('run', 'OneDragonDailyTask', '--app', 'suibian_temple',
                               '--guard', '--before', '处理制造坊', '--timeout', 5, '--save', path,
                               '--trace', tmp_path/'steps.jsonl'))
        assert calls == [('OneDragonDailyTask', 'start', 'suibian_temple')]
        assert result['stopped_before'] == '随便观-派遣' and 'error' not in result
        assert '随便观-开始制造' in result['before']
        events = [json.loads(row) for row in (tmp_path/'steps.jsonl').read_text('utf8').splitlines()]
        assert any(e.get('hit') == '随便观-派遣' for e in events)
        assert events[-1]['reached_breakpoint'] and events[-1]['success']
        assert not dry_run.stop_before() and path.is_file()
        assert result['frame_id'] == json.loads(path.with_suffix('.json').read_text('utf8'))['image_frame_id']
    finally:
        dry_run.set_stop_before([])


@pytest.mark.parametrize('task,app,boundaries', [
    ('App_WitheredDomain', 'withered_domain', {'下一步', '检测编队', '出战', '自动运行', '购买'}),
    ('App_LostVoid', 'lost_void', {'矩阵行动-开始挑战', '选择调查战略', '下一步', '出战', '层间移动', '全部领取'}),
])
def test_hollow_guard_boundaries_are_shared_with_single_app_trials(task, app, boundaries):
    from src.live.guards import profile
    assert boundaries <= set(profile(task))
    assert profile(task) == profile('OneDragonDailyTask', app)


def test_run_rejects_unknown_profile_without_starting(session):
    client, game = session
    game.task = Mock()
    for task in ('OneDragonDailyTask', 'App_Unknown', 'AutoCombatTask'):
        with pytest.raises(ValueError, match='消费断点'):
            agent.execute(client, options('run', task, '--guard'))
    game.task.assert_not_called()


def test_run_timeout_does_not_restart_or_return_an_old_result():
    client = Mock()
    state = status(task=None)
    state.update(control=False, commands=['task_run'], launch_id='current')
    now = time.time()
    state['runtime'].update(last_run=dict(started_at=now-40, reason='COMPLETED'), observed_at=now)
    client.request.return_value = state
    client.command.return_value = dict(submitted_at=now-1, finished_at=now-.5,
                                       result=dict(launch_id='current', stop_before=[]))
    result = agent.execute(client, options('run', 'App_Bagel', '--timeout', .1))
    assert '超时' in result['error'] and result['last_run'] is None
    assert client.command.call_count == 1
    state['launch_id'] = 'next'
    result = agent.execute(client, options('run', 'App_Bagel', '--timeout', 1))
    assert '批次' in result['error']
    assert client.command.call_count == 2


@pytest.mark.parametrize('task,node', [
    ('App_PredefinedTeamChecker', '识别编队角色'), ('App_MouseSensitivityChecker', '结果统计'),
    ('App_ShiyuDefense', '选择配队'), ('App_ChargePlan', '实战模拟室-编辑方案'),
])
def test_server_offers_previews_for_team_and_calibration(task, node):
    from src.live.guards import profile
    assert node in profile(task)


@pytest.mark.parametrize('name,allowed', [
    ('App_PredefinedTeamChecker', True), ('App_MouseSensitivityChecker', True), ('BattleDemoTask', True),
    ('App_OperationDebug', False), ('DiagnosticRecordingTask', False),
])
def test_single_debug_runs_allow_calibrators_and_timed_demo(monkeypatch, name, allowed):
    from src.live import runtime
    task = type(name, (), dict(debug_tool=True, enable=Mock()))()
    executor = Mock(current_task=None, onetime_tasks=[])
    executor.get_all_tasks.return_value = [task]
    monkeypatch.setattr(runtime, 'og', SimpleNamespace(executor=executor))
    adapter = SimpleNamespace(gui=SimpleNamespace(call=lambda fn: fn()))
    if allowed:
        assert runtime.GameRuntime.task(adapter, name, 'start')['task'] == name
        task.enable.assert_called_once()
        executor.start.assert_called_once()
    else:
        with pytest.raises(runtime.LiveError, match='调试工具'):
            runtime.GameRuntime.task(adapter, name, 'start')
        executor.start.assert_not_called()


def test_run_requires_new_protocol_and_fresh_output_path(tmp_path):
    client = Mock(session=tmp_path/'session.json')
    client.request.return_value = status(task=None)
    with pytest.raises(ValueError, match='版本'):
        agent.execute(client, options('run', 'App_SuibianTemple', '--guard'))
    path = tmp_path/'old.png'
    path.write_bytes(b'keep')
    with pytest.raises(ValueError, match='新的截图'):
        agent.execute(client, options('run', 'App_SuibianTemple', '--save', path))
    client.command.assert_not_called()
    assert path.read_bytes() == b'keep'


def test_owned_breakpoints_only_apply_during_queued_task_and_clear_on_error():
    from onedragon.base.operation import dry_run
    op = SimpleNamespace(op_name='随便观', ctx=SimpleNamespace(run_context=Mock()))

    class App_SuibianTemple:
        @dry_run.task_scope
        def run(self):
            assert dry_run.active_launch_id() == 'batch'
            dry_run.end_run(owner='App_SuibianTemple', pending_only=True)
            dry_run.end_run(unowned_only=True)
            assert dry_run.checkpoint(op, '随便观-派遣')
            raise ValueError('创建应用失败')

    try:
        dry_run.set_stop_before(['随便观-派遣'], owner='App_SuibianTemple', launch_id='batch')
        assert not dry_run.checkpoint(op, '随便观-派遣')
        assert dry_run.active_launch_id() is None
        with pytest.raises(ValueError, match='持有'):
            dry_run.set_stop_before([], launch_id='next')
        with pytest.raises(ValueError, match='创建应用失败'):
            App_SuibianTemple().run()
        assert dry_run.active_launch_id() is None and not dry_run.stop_before()
        assert not dry_run.checkpoint(op, '随便观-派遣')
        assert dry_run.snapshot()['launch_id'] == 'batch'
        assert dry_run.snapshot()['task_error'] == 'ValueError'
        assert dry_run.hits() == [dict(operation='随便观', node='随便观-派遣')]
        op.ctx.run_context.stop_running.assert_called_once()
        dry_run.set_stop_before([], launch_id='new')
        assert dry_run.snapshot()['task_error'] is None
    finally:
        dry_run.set_stop_before([])


def test_shiyu_squad_breakpoint_is_scoped_to_one_defense(session):
    from onedragon.base.operation import dry_run
    from src.navigation.shiyu import DefenseSquad
    client, game = session
    original = game.task
    squad = DefenseSquad(1, 2, (1, 2), ('克拉蕾', '佩洛伊斯'))
    op = SimpleNamespace(op_name='式舆防卫战', ctx=SimpleNamespace(run_context=Mock()), _verified_squad=squad)
    seen = []

    class App_ShiyuDefense:
        @dry_run.task_scope
        def run(self):
            seen.append(dry_run.resuming_squad('App_ShiyuDefense'))
            assert dry_run.resuming_squad('App_LostVoid') is None
            assert dry_run.checkpoint(op, '出战')

    def start(task, action, app=None):
        App_ShiyuDefense().run()
        return original(task, action, app=app)

    game.task = start
    try:
        args = ('run', 'App_ShiyuDefense', '--before', '出战', '--timeout', 5)
        assert agent.execute(client, options(*args))['squad_checkpoint'] == 'App_ShiyuDefense'
        result = agent.execute(client, options(*args, '--resume-squad'))
        assert {'多间-出战', '多间-选择房间', '选择配队', '出战'} <= set(result['before'])
        assert result['stopped_before'] == '出战'
        assert seen == [None, squad]
    finally:
        dry_run.end_run()
        dry_run.set_stop_before([])


def test_resume_squad_requires_previous_withdrawal_and_keeps_leader(session):
    from onedragon.base.operation import dry_run
    client, game = session
    original = game.task
    op = SimpleNamespace(op_name='枯萎之都', mission_name='旧都列车-内部', _hollow_leader='roxy',
                         ctx=SimpleNamespace(run_context=Mock()))
    observed = []

    class App_WitheredDomain:
        @dry_run.task_scope
        def run(self):
            from concurrent.futures import ThreadPoolExecutor
            observed.append(dry_run.resuming_squad())
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert pool.submit(dry_run.resuming_squad).result(timeout=2) is None
            assert dry_run.checkpoint(op, '出战')

    def start(task, action, app=None):
        App_WitheredDomain().run()
        return original(task, action, app=app)

    game.task = start
    try:
        normal = options('run', 'App_WitheredDomain', '--before', '出战', '--timeout', 5)
        resume = options('run', 'App_WitheredDomain', '--resume-squad', '--before', '出战', '--timeout', 5)
        assert agent.execute(client, normal)['stopped_before'] == '出战'
        first = game.service.launch_id
        result = agent.execute(client, resume)
        assert result['stopped_before'] == '出战'
        assert result['squad_checkpoint'] == 'App_WitheredDomain'
        assert {'下一步', '购买', '鸣徽催化'} <= set(result['before'])
        assert observed == [None, ('旧都列车-内部', 'roxy')]
        assert dry_run.resuming_squad() is None
        cmd = dict(op='task_resume_squad', task='App_WitheredDomain', squad_from=first)
        with pytest.raises(ValueError, match='过期'):
            game.service._execute(cmd, 0)
        with pytest.raises(ValueError, match='App_WitheredDomain'):
            game.service._validate(dict(cmd, task='App_SuibianTemple'))
        with pytest.raises(ValueError, match='App_WitheredDomain'):
            agent.execute(client, options('run', 'App_SuibianTemple', '--resume-squad'))
        with pytest.raises(ValueError, match='同一任务'):
            agent.execute(client, options('run', 'App_LostVoid', '--resume-squad'))
        dry_run.set_stop_before([], launch_id=game.service.launch_id)
        with pytest.raises(ValueError, match='出战前'):
            game.service._execute(dict(cmd, squad_from=game.service.launch_id), 0)
        assert len(observed) == 2
    finally:
        dry_run.end_run()
        dry_run.set_stop_before([])


def test_lost_void_squad_resume_is_same_launch_only_and_exposes_no_member_names(session):
    from onedragon.base.operation import dry_run
    client, game = session
    original = game.task
    token = SimpleNamespace(expired=False)
    op = SimpleNamespace(op_name='迷失之地', ctx=SimpleNamespace(run_context=Mock()), _verified_squad=token)
    observed = []

    class App_LostVoid:
        @dry_run.task_scope
        def run(self):
            observed.append(dry_run.resuming_squad('App_LostVoid'))
            assert dry_run.resuming_squad() is None
            assert dry_run.checkpoint(op, '出战')

    def start(task, action, app=None):
        App_LostVoid().run()
        return original(task, action, app=app)

    game.task = start
    try:
        normal = options('run', 'App_LostVoid', '--before', '出战', '--timeout', 5)
        resume = options('run', 'App_LostVoid', '--resume-squad', '--before', '出战', '--timeout', 5)
        assert agent.execute(client, normal)['squad_checkpoint'] == 'App_LostVoid'
        with pytest.raises(ValueError, match='同一任务'):
            agent.execute(client, options('run', 'App_WitheredDomain', '--resume-squad'))
        result = agent.execute(client, resume)
        assert result['squad_checkpoint'] == 'App_LostVoid'
        assert {'下一步', '选择预备编队', '矩阵行动-开始挑战'} <= set(result['before'])
        token.expired = True
        assert dry_run.snapshot()['squad_checkpoint'] is None
        with pytest.raises(ValueError, match='同一任务'):
            agent.execute(client, resume)
        assert observed == [None, token]
    finally:
        dry_run.end_run()
        dry_run.set_stop_before([])


def test_patrol_catalog_reports_runtime_routes_and_rejects_unknown_ids(session, monkeypatch):
    client, game = session
    routes = agent.execute(client, options('patrol-routes'))['routes']
    south = [r for r in routes if r['id'] == 'former_employee_community_3']
    assert len(south) == 1 and south[0]['instructions'] == 5 and south[0]['start'] == '职工宿舍南区'
    assert set(south[0]) == {'id', 'area', 'start', 'instructions'}
    game.task = Mock()
    for catalogue in ([], south + south):
        monkeypatch.setattr('src.live.service.patrol_catalog', lambda: catalogue)
        with pytest.raises(ValueError, match='不存在或编号重复'):
            client.command(dict(op='task_patrol_route', task='App_WorldPatrol', route=south[0]['id']))
    game.task.assert_not_called()


def test_patrol_catalog_does_not_create_missing_route_folders(tmp_path, monkeypatch):
    from onedragon.utils import os_utils
    from src.live.route_progress import patrol_catalog
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    folder = tmp_path / 'assets/game_data'
    folder.mkdir(parents=True)
    (folder/'map_area_all.yml').write_text(
        'full_list: [{entry_name: test, entry_id: test, area_list: [{area_name: town, area_id: town}]}]',
        encoding='utf-8')
    assert patrol_catalog() == []
    assert not (tmp_path / 'config').exists()


def test_patrol_trial_is_scoped_to_a_single_launch_and_known_service(tmp_path):
    from onedragon.base.operation import dry_run
    route = 'former_employee_community_3'
    client = Mock(session=tmp_path/'session.json')
    client.request.return_value = dict(status(task=None), commands=['task_run'])
    with pytest.raises(ValueError, match='版本'):
        agent.execute(client, options('run', 'App_WorldPatrol', '--patrol-route', route))
    with pytest.raises(ValueError, match='App_WorldPatrol'):
        agent.execute(client, options('run', 'App_Coffee', '--patrol-route', route))
    client.command.assert_not_called()
    game = SubstituteGame()
    game.task = Mock(return_value={})
    service = LiveDebugService(game, tmp_path)

    class App_WorldPatrol:
        @dry_run.task_scope
        def run(self):
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert pool.submit(dry_run.patrol_route).result(timeout=2) is None
            return dry_run.patrol_route()

    cmd = dict(op='task_patrol_route', task='App_WorldPatrol', route=route)
    try:
        for changes in (dict(op='task_run'), dict(task='App_Coffee'), dict(app='world_patrol'),
                        dict(route='../01.yml'), dict(route=1), dict(route=None), dict(route=''),
                        dict(route='x_0'), dict(guard=True)):
            with pytest.raises(ValueError):
                service._validate(dict(cmd, **changes))
        service._validate(cmd)
        service._execute(cmd, 0)
        assert dry_run.patrol_route() is None
        assert App_WorldPatrol().run() == route
        assert App_WorldPatrol().run() is None
        service._execute(cmd, 0)
        service._execute(dict(op='task_stop', task='App_WorldPatrol'), 0)
        assert App_WorldPatrol().run() is None
    finally:
        dry_run.end_run()
        dry_run.set_stop_before([])


def test_resume_anchor_reports_automatic_protection(session):
    from onedragon.base.operation import dry_run
    client, game = session
    original = game.task

    def start(task, action, app=None):
        assert '贝果-确认入场' in dry_run.stop_before()
        dry_run.record_hit('贝果-撤离', '长按撤离锚点')
        dry_run.end_run()
        return original(task, action, app=app)

    game.task = start
    try:
        result = agent.execute(client, options('run', 'App_Bagel', '--resume-anchor',
                                               '--before', '长按撤离锚点', '--timeout', 5))
        assert result['guarded'] and result['stopped_before'] == '长按撤离锚点'
    finally:
        dry_run.set_stop_before([])


def test_resume_anchor_is_single_use_and_cannot_fall_back_to_a_normal_run(tmp_path):
    from onedragon.base.operation import dry_run
    client = Mock(session=tmp_path/'session.json')
    client.request.return_value = dict(status(task=None), commands=['task_run'])
    with pytest.raises(ValueError, match='版本'):
        agent.execute(client, options('run', 'App_Bagel', '--resume-anchor'))
    with pytest.raises(ValueError, match='App_Bagel'):
        agent.execute(client, options('run', 'App_SuibianTemple', '--resume-anchor'))
    client.command.assert_not_called()
    game = SubstituteGame()
    game.task = Mock(return_value={})
    service = LiveDebugService(game, tmp_path)

    class App_Bagel:
        @dry_run.task_scope
        def run(self):
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert not pool.submit(dry_run.resuming_anchor).result(timeout=2)
            return dry_run.resuming_anchor()

    cmd = dict(op='task_resume_anchor', task='App_Bagel')
    try:
        with pytest.raises(ValueError, match='App_Bagel'):
            service._validate(dict(cmd, task='App_Coffee'))
        with pytest.raises(ValueError, match='App_Bagel'):
            service._validate(dict(cmd, app='bagel'))
        service._validate(cmd)
        launched = service._execute(cmd, 0)
        assert {'零携带入场', '贝果-确认入场', '贝果-出售'} <= set(launched['stop_before'])
        assert not dry_run.resuming_anchor()
        assert App_Bagel().run()
        assert not App_Bagel().run()
        service._execute(cmd, 0)
        service._execute(dict(op='task_stop', task='App_Bagel'), 0)
        assert not App_Bagel().run()
    finally:
        dry_run.set_stop_before([])


def test_timed_demo_runs_without_application_nodes(tmp_path):
    from onedragon.base.operation import dry_run
    from src.live.service import LiveError
    game = SubstituteGame()
    game.task = Mock(return_value={})
    service = LiveDebugService(game, tmp_path)
    command = dict(op='task_run', task='BattleDemoTask')
    try:
        for extra in (dict(guard=True), dict(stop_before=['出战']), dict(app='charge_plan')):
            with pytest.raises(LiveError):
                service._execute(dict(command, **extra), 0)
        game.task.assert_not_called()
        result = service._execute(command, 0)
        assert result['launch_id'] and result['stop_before'] == []
        game.task.assert_called_once_with('BattleDemoTask', 'start')
    finally:
        dry_run.set_stop_before([])


def test_cancel_queued_trial_drops_only_its_own_breakpoints(tmp_path):
    from onedragon.base.operation import dry_run
    game = SubstituteGame()
    game.task = Mock(return_value={})
    service = LiveDebugService(game, tmp_path)
    try:
        service._execute(dict(op='task_run', task='App_Bagel', guard=True), 0)
        service._execute(dict(op='task_stop', task='App_Coffee'), 0)
        assert '贝果-确认入场' in dry_run.stop_before()
        service._execute(dict(op='task_stop', task='App_Bagel'), 0)
        assert not dry_run.stop_before()
        assert not dry_run.hits()
    finally:
        dry_run.set_stop_before([])


def test_step_during_shell_focus_and_invalid_roi_send_nothing(tmp_path):
    client = Mock(session=tmp_path/'session.json')
    s = status(task=None)
    s['runtime'].update(gamepad_blocked=True, gamepad_interruptions=1)
    client.request.return_value = s
    with pytest.raises(ValueError, match='系统界面'):
        agent.execute(client, options('step', 'back', tmp_path/'in-menu'))
    with pytest.raises(ValueError, match='识别区域'):
        agent.execute(client, options('run', 'App_Bagel', '--roi', 1, 1, 1920, 1079))
    assert not (tmp_path/'in-menu').exists()
    client.command.assert_not_called()
    s['runtime']['current_task'] = 'App_Bagel'
    result = agent.execute(client, options('wait', '--stalled', 2, '--stable', 1, '--timeout', .1))
    assert not result['matched'] and result['gamepad_blocked']


@pytest.mark.parametrize('mode', ['blocked', 'resumed'])
def test_wait_for_gamepad_transitions_needs_two_fresh_observations_from_one_interruption(mode):
    client = Mock()
    samples = [status(i, task=None) for i in range(6)]
    for i, sample in enumerate(samples):
        sample['runtime']['observed_at'] = time.time() - .7 + .01 * i
        if i:
            sample['runtime'].update(gamepad_blocked=(mode == 'blocked' if i >= 3 else mode != 'blocked'),
                                     gamepad_interruptions=0 if i < 3 else 1 if i == 3 else 2)
    client.request.side_effect = samples
    result = agent.execute(client, options('wait', '--gamepad', mode, '--interval', .1, '--timeout', 2))
    assert result['matched'] and result['frame_id'] == 5 and result['gamepad_interruptions'] == 2
    client.command.assert_not_called()


def test_wait_for_gamepad_resume_does_not_assume_old_server_has_a_pad():
    client = Mock()
    client.request.return_value = status()
    result = agent.execute(client, options('wait', '--gamepad', 'resumed', '--stable', 1, '--timeout', .1))
    assert not result['matched']
    with pytest.raises(ValueError, match='手柄拦截'):
        agent.execute(client, options('wait', '--gamepad', 'blocked', '--stalled', 1))


def test_snapshot_rejects_hardlinked_evidence_and_session(tmp_path):
    client = Mock(session=tmp_path/'session.json')
    client.session.write_bytes(b'private')
    target = tmp_path/'shared.png'
    target.hardlink_to(client.session)
    with pytest.raises(ValueError, match='会话'):
        agent.execute(client, options('snapshot', target))
    target = tmp_path/'pair.png'
    target.write_bytes(b'keep')
    target.with_suffix('.json').hardlink_to(target)
    with pytest.raises(ValueError, match='同一文件'):
        agent.execute(client, options('snapshot', target))
    assert client.session.read_bytes() == b'private' and target.read_bytes() == b'keep'


@pytest.mark.parametrize('batch,expected', [('older', False), ('ours', True)])
def test_run_saved_evidence_also_excludes_previous_batches(batch, expected, tmp_path):
    client = Mock(session=tmp_path/'session.json')
    now = time.time()
    current = status(task=None)
    current.update(control=False, commands=['task_run'], launch_id='ours',
                   dry_run=dict(launch_id='older', hits=[dict(node='出战')]))
    def read(path, **_):
        if path.startswith('/frame'):
            return b'image', {'X-Frame-Id': '1'}
        current['runtime'].update(observed_at=time.time(), last_run={
            'launch_id': batch, 'application': 'charge_plan', 'reason': 'COMPLETED', 'started_at': now})
        return current
    client.request.side_effect = read
    client.command.side_effect = [dict(submitted_at=now-.1, finished_at=now,
                                      result=dict(launch_id='ours', stop_before=['出战'])),
                                  dict(result={'frame':current['frame']})]
    target = tmp_path/'result.png'
    result = agent.execute(client, options('run', 'App_ChargePlan', '--guard', '--save', target,
                                           '--timeout', 1 if expected else .1))
    saved = json.loads(target.with_suffix('.json').read_text(encoding='utf-8'))['runtime']
    for record in (result, saved):
        assert bool(record['last_run']) is expected
        assert record['hit'] is None
    assert not result['reached_breakpoint']
    assert '未到达' in result['notice'] if expected else '超时' in result['error']


@pytest.mark.parametrize('change', [None, 'session', 'launch', 'resolution', 'task', 'control', 'hit', 'outcome',
                                    'same-frame', 'stale', 'wrong-image'])
def test_run_stale_terminal_capture_never_relaunches_or_combines_frames(tmp_path, change, monkeypatch):
    now = time.time()
    clock = SimpleNamespace(at=now)
    def advance(delay):
        clock.at += delay
    monkeypatch.setattr(agent, 'time', SimpleNamespace(time=lambda: clock.at, monotonic=lambda: clock.at,
                                                      sleep=advance))
    client = Mock(session=tmp_path/'session.json')
    target = tmp_path / 'result.png'
    calls = []

    def sample(index):
        item = status(index, task=None)
        count, seconds = [(19, 61.5), (20, 64.1), (39, 124.96), (40, 125.8)][min(len(calls) - 1, 3)]
        item['runtime'].update(observed_at=clock.at, gamepad_interruptions=count, gamepad_wait_seconds=seconds)
        item.update(control=False, session_id='one', launch_id='ours', commands=['task_run'],
                    dry_run=dict(launch_id='ours', hits=[dict(node='发送通知')]))
        item['runtime']['last_run'] = dict(launch_id='ours', application='notify', started_at=now,
                                           reason='STOPPED')
        return item

    def request(path, **_):
        if path.startswith('/frame'):
            index = path.split('=')[-1]
            return index.encode(), {'X-Frame-Id': '9' if change == 'wrong-image' else index}
        calls.append(path)
        if len(calls) <= 3:
            return sample(1)
        item = sample(1 if change == 'same-frame' else 2)
        if change == 'session':
            item['session_id'] = 'another'
        if change == 'launch':
            item['launch_id'] = 'another'
        if change == 'resolution':
            item['frame']['geometry'] = item['runtime']['window']['geometry'] = [0, 0, 1280, 720]
        if change == 'control':
            item['control'] = True
        if change == 'hit':
            item['dry_run']['hits'] = []
        if change == 'task':
            item['runtime']['current_task'] = 'App_Bagel'
        if change == 'outcome':
            item['runtime']['last_run']['reason'] = 'FAILED'
        if change == 'stale':
            item['frame']['age_seconds'] = 10
        return item

    def command(payload):
        if payload['op'] == 'task_run':
            return dict(submitted_at=now-.1, finished_at=now,
                        result=dict(launch_id='ours', stop_before=['发送通知']))
        assert payload['op'] == 'analyze'
        if payload['frame_id'] == 1:
            raise ValueError('画面过期，请等待新截图')
        return dict(result={'frame': sample(2)['frame']})

    client.request.side_effect = request
    client.command.side_effect = command
    result = agent.execute(client, options('run', 'OneDragonDailyTask', '--app', 'notify', '--guard',
                                           '--save', target, '--timeout', 3))
    assert [c.args[0]['op'] for c in client.command.call_args_list].count('task_run') == 1
    assert result['reached_breakpoint']
    assert result['gamepad_delta'] == {'interruptions': 20, 'seconds': 63.46}
    if change is None:
        saved = json.loads(target.with_suffix('.json').read_text(encoding='utf-8'))
        assert target.read_bytes() == b'2'
        assert result['frame_id'] == saved['image_frame_id'] == saved['result']['frame']['id'] == 2
        assert saved['runtime']['frame_id'] == 2
        assert saved['runtime']['gamepad_delta'] == result['gamepad_delta']
    else:
        assert 'capture_error' in result and not target.exists()
        if change == 'wrong-image':
            assert len(calls) == 4


def test_wait_for_assistant_only_counts_sent_actions_from_same_round(monkeypatch):
    client = Mock()
    samples = []
    for i, (index, sent) in enumerate([(1, 4), (2, 0), (2, 2), (2, 3), (3, 3), (3, 4)]):
        item = status(i, task=None, app=None)
        item['runtime'].update(
            observed_at=time.time() - .7 + i * .1,
            tasks=[{'class': 'DodgeAssistantTriggerTask', 'enabled': True, 'paused': i == 0,
                    'info': {'data': 'private-task-info'}}],
            battle=dict(operator_running=True, actions=dict(index=index, sent={'dodge': sent}, skipped={'dodge': 10})))
        samples.append(item)
    client.request.side_effect = samples
    monkeypatch.setattr(agent.time, 'sleep', lambda _: None)
    result = agent.execute(client, options('wait', '--assistant', 'DodgeAssistantTriggerTask',
                                           '--battle-action', 'dodge', '--min-actions', 3, '--stable', 2))
    assert result['matched'] and result['fighting'] and result['frame_id'] == 5
    assert result['assistants'] == ['DodgeAssistantTriggerTask']
    assert 'private-task-info' not in json.dumps(result)
    client.command.assert_not_called()


@pytest.mark.parametrize('extra', [('--min-actions', 1), ('--battle-action', 'dodge', '--min-actions', 0)])
def test_action_wait_requires_a_positive_count_and_action_name(extra):
    client = Mock()
    with pytest.raises(ValueError, match='动作次数'):
        agent.execute(client, options('wait', *extra))
    client.request.assert_not_called()


def test_battle_counts_do_not_create_a_trace_event_per_press():
    import io
    stream = io.BytesIO()
    timeline = agent._Timeline(stream)
    for n in range(5):
        item = status(n)
        item['runtime']['step']['countdown_seconds'] = 520 - n
        item['runtime']['battle'] = dict(operator_running=n < 4, expression='private-script',
                                         actions=dict(index=3, sent=dict(normal_attack=n), skipped={}))
        timeline.observe(agent._summary(item))
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert len(records) == 2
    assert [row['countdown_seconds'] for row in records] == [520, 516]
    assert records[-1]['battle_actions']['sent'] == {'normal_attack': 4}
    assert b'private-script' not in stream.getvalue()


def test_timeline_exports_only_verified_map_pixels_and_throttles_motion(monkeypatch):
    import io
    stream = io.BytesIO()
    tick = [0.]
    monkeypatch.setattr(agent.time, 'monotonic', lambda: tick[0])
    timeline = agent._Timeline(stream)
    for i, at in enumerate((0., .3, .6, 1.1, 1.2, 2.4)):
        tick[0] = at
        item = status(i)
        item['runtime']['step']['navigation'] = dict(
            mode='route', position=[10 + i, 45], target=[15, 45], raw='private', distance=123)
        timeline.observe(agent._summary(item))
    rows = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [row['navigation']['distance'] for row in rows] == [5., 2., 0.]
    assert b'private' not in stream.getvalue()


def test_timeline_only_records_changes_and_omits_session_details(tmp_path):
    path = tmp_path/'progress.jsonl'
    frames = [status(i) for i in range(4)]
    for item in frames:
        item['session_id'] = 'private-session'
        item['runtime']['step']['status'] = 'private-ocr'
    frames[2]['runtime'].update(gamepad_blocked=True, gamepad_interruptions=1,
                                gamepad_last_interruption=dict(at=10, reason='系统界面'))
    frames[3]['runtime'].update(current_task=None, gamepad_interruptions=1)
    client = Mock()
    client.request.side_effect = frames
    result = agent.execute(client, options('wait', '--idle', '--timeout', 4, '--interval', .1,
                                           '--stable', 1, '--trace', path))
    data = path.read_text(encoding='utf-8')
    records = [json.loads(line) for line in data.splitlines()]
    assert len(records) == result['trace_entries'] == 4
    assert all(word not in data for word in ('private-ocr', 'private-session', 'hwnd', 'geometry'))
    assert records[0]['step'] == '选择地点' and records[1]['interruption'] == '系统界面'
    assert records[1]['gamepad_blocked'] and not records[2]['gamepad_blocked']
    assert records[-1]['end'] and records[-1]['success']
    assert records[-1]['workflow'] == 'wait' and records[-1]['matched']
    client.command.assert_not_called()


def test_instant_preparation_failure_does_not_wait_for_timeout(tmp_path):
    client = Mock()
    now = time.time()
    frames = [status(task=None) for _ in range(3)]
    for i, item in enumerate(frames):
        item.update(commands=['task_run'], control=False, launch_id='current',
                    dry_run=dict(launch_id='current', task_error='ValueError'))
        item['runtime'].update(observed_at=now - .5 + i * .1)
    client.request.side_effect = frames
    client.command.return_value = dict(submitted_at=now-1, finished_at=now-.6,
                                       result=dict(launch_id='current', stop_before=[]))
    path = tmp_path / 'failed.jsonl'
    result = agent.execute(client, options('run', 'App_NotoriousHunt', '--timeout', 10, '--trace', path))
    assert 'ValueError' in result['error'] and not result['reached_breakpoint']
    end = json.loads(path.read_text(encoding='utf-8').splitlines()[-1])
    assert end['workflow'] == 'run' and end['task_error'] == 'ValueError' and not end['success']
    client.command.assert_called_once()


def test_trace_cannot_overwrite_a_file_before_launch(tmp_path):
    client = Mock()
    path = tmp_path/'existing.jsonl'
    path.write_bytes(b'keep')
    with pytest.raises(FileExistsError):
        agent.execute(client, options('run', 'App_Bagel', '--trace', path))
    with pytest.raises(ValueError):
        agent.execute(client, options('run', 'App_Bagel', '--trace', tmp_path/'session.json'))
    client.command.assert_not_called()
    assert path.read_bytes() == b'keep'


def test_trace_frames_are_pinned_to_changes_and_bounded(tmp_path):
    path = tmp_path/'walk.jsonl'
    frames = [status(i) for i in (10, 11, 12, 13)]
    frames[2]['runtime']['step']['node'] = '交互'
    frames[3]['runtime']['current_task'] = None
    requests = []

    def read(route, *, binary=False):
        if route == '/status':
            return frames.pop(0)
        assert binary and route.startswith('/frame.jpg?id=')
        number = route.split('=')[1]
        requests.append(number)
        return b'\xff\xd8JPEG\xff\xd9', {'X-Frame-Id': number}

    client = Mock()
    client.request.side_effect = read
    result = agent.execute(client, options('wait', '--idle', '--timeout', 4, '--interval', .1,
                                           '--stable', 1, '--trace', path, '--trace-frames', 2))
    assert result['trace_frames']['saved'] == 2
    assert requests == ['10', '12']
    folder = path.with_suffix('.frames')
    data = path.read_text(encoding='utf-8')
    assert str(folder) not in data
    rows = [json.loads(line) for line in data.splitlines()]
    assert [row.get('image') for row in rows] == ['10.jpg', '12.jpg', None, None]
    assert {f.name for f in folder.iterdir()} == {'10.jpg', '12.jpg'}
    client.command.assert_not_called()


@pytest.mark.parametrize('limit', [0, -1, 1001])
def test_invalid_trace_frame_limits_block_launch(tmp_path, limit):
    client = Mock()
    with pytest.raises(ValueError):
        agent.execute(client, options('run', 'App_Bagel', '--trace', tmp_path/'x.jsonl', '--trace-frames', limit))
    client.command.assert_not_called()


def test_trace_frames_require_new_folder_and_trace_before_launch(tmp_path):
    client = Mock()
    with pytest.raises(ValueError):
        agent.execute(client, options('run', 'App_Bagel', '--trace-frames', 2))
    (tmp_path/'x.frames').mkdir()
    with pytest.raises(FileExistsError):
        agent.execute(client, options('run', 'App_Bagel', '--trace', tmp_path/'x.jsonl', '--trace-frames', 2))
    assert not (tmp_path/'x.jsonl').exists()
    client.command.assert_not_called()


def test_trace_frames_skip_stale_wrong_and_duplicate_images_without_overwriting(tmp_path):
    client = Mock()
    image = b'\xff\xd8JPEG\xff\xd9'
    client.request.side_effect = [(image, {'X-Frame-Id': '9'}), (b'damaged', {'X-Frame-Id': '5'}),
                                  ValueError('expired'), (image, {'X-Frame-Id': '5'}),
                                  (image, {'X-Frame-Id': '6'})]
    frames = agent._TraceFrames(client, tmp_path, 10)
    assert frames.capture(agent._summary(status(1, age=8))) is None
    for _ in range(3):
        assert frames.capture(agent._summary(status(5))) is None
    assert not list(tmp_path.iterdir()) and frames.missed == 3
    assert frames.capture(agent._summary(status(5))) == '5.jpg'
    assert frames.capture(agent._summary(status(5))) == '5.jpg'
    (tmp_path/'6.jpg').write_bytes(b'keep')
    assert frames.capture(agent._summary(status(6))) is None
    assert frames.error and (tmp_path/'6.jpg').read_bytes() == b'keep'
    assert client.request.call_count == 5


def test_timeline_has_heartbeat_and_storage_failure_is_reported(monkeypatch):
    import io
    now = [0.]
    monkeypatch.setattr(agent.time, 'monotonic', lambda: now[0])
    stream = io.BytesIO()
    trace = agent._Timeline(stream)
    event = agent._summary(status())
    for t in (0., 1., 14., 15., 15.1, 30.):
        now[0] = t
        trace.observe(event)
    assert [json.loads(row)['elapsed'] for row in stream.getvalue().splitlines()] == [0., 15., 30.]
    stream = Mock()
    stream.write.side_effect = OSError('disk full')
    trace = agent._Timeline(stream)
    trace.observe(event)
    trace.write(dict(end=True))
    assert 'disk full' in trace.error and trace.count == 0 and stream.write.call_count == 1



def test_focused_frames_only_use_matching_steps_and_transient_status(tmp_path):
    path = tmp_path / 'shopping.jsonl'
    frames = [status(i) for i in range(6)]
    for frame, state in zip(frames[1:5], ['报价A', '报价A', '确认B', '扣费C']):
        frame['runtime']['step'].update(node='购买藏品', status=state)
    frames[-1]['runtime']['current_task'] = None
    images = []

    def read(route, *, binary=False):
        if route == '/status':
            return frames.pop(0)
        number = route.split('=')[1]
        images.append(number)
        return b'\xff\xd8JPEG\xff\xd9', {'X-Frame-Id': number}

    c = Mock()
    c.request.side_effect = read
    result = agent.execute(c, options('wait', '--idle', '--timeout', 5, '--interval', .1, '--stable', 1,
                                      '--trace', path, '--trace-frames', 3,
                                      '--trace-focus', '结算', '--trace-focus', '购买'))
    assert result['trace_frames']['saved'] == 3
    assert images == ['1', '3', '4']
    data = path.read_text(encoding='utf-8')
    assert '报价A' not in data and '确认B' not in data and '扣费C' not in data
    first = json.loads(data.splitlines()[0])
    assert first['step'] == '选择地点' and 'image' not in first
    c.command.assert_not_called()


@pytest.mark.parametrize('extra', [('--trace-focus', '商店'), ('--trace-frames', 1, '--trace-focus', ' ')])
def test_focus_requires_nonempty_text_and_storage_before_launch(tmp_path, extra):
    c = Mock()
    with pytest.raises(ValueError):
        agent.execute(c, options('run', 'App_LostVoid', '--trace', tmp_path / 'x.jsonl', *extra))
    c.command.assert_not_called()
    assert not (tmp_path / 'x.jsonl').exists()
