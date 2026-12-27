"""离线时间线检查无须启动游戏或调试服务。"""
import json

import pytest

from src.live import client
from src.live.trace_summary import summarize


def point(at, step='移动', **details):
    return dict(elapsed=at, task='App_LostVoid', operation='识别寻路', step=step, frame_id=100+at,
                gamepad_blocked=False, fresh=True, fighting=False) | details


def trace(tmp_path, *events):
    path = tmp_path / 'route.jsonl'
    path.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in events), encoding='utf-8')
    return path


def test_last_navigation_keeps_the_actual_target_without_raw_fields(tmp_path):
    path = trace(tmp_path, point(0), point(1, navigation=dict(
        position=[11, 13], target=[16, 25], mode='backtrack', distance=4, secret='raw')), point(5))
    assert summarize(path)['last_navigation'] == dict(
        elapsed=1, position=[11, 13], target=[16, 25], mode='backtrack', distance=13)
    with pytest.raises(ValueError):
        summarize(trace(tmp_path, point(0, navigation=dict(position=[11, True], target=[2, 3], mode='route'))))


def test_cli_needs_no_session_and_separates_breakpoint_from_task(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(client, 'find_session', lambda *_: pytest.fail('不应连接实时会话'))
    path = trace(tmp_path, point(0), point(17, hit='出战'),
                 dict(elapsed=18, end=True, workflow='run', success=True, task_reason='STOPPED',
                      reached_breakpoint=True))
    assert client.run(['trace-summary', str(path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary['finished'] and summary['hit'] == '出战'
    assert summary['result']['task_reason'] == 'STOPPED'
    assert summary['result']['success'] and summary['result']['reached_breakpoint']
    assert summary['longest_steps'][0]['seconds'] == 18


def test_repeated_steps_separate_combat_input_wait_and_stale_frame(tmp_path):
    points = [point(i, step=('移动', '转向')[i % 2]) for i in range(6)]
    points.extend([point(6, fighting=True), point(25, gamepad_blocked=True, interruption='任务栏'),
                   point(31, fresh=False), point(40, counter=1), point(43, counter=2), point(52, counter=2)])
    path = trace(tmp_path, *points)
    with path.open('ab') as stream:
        stream.write(b'{"frame_id":')
    summary = summarize(path, 1)
    assert not summary['finished'] and summary['result'] is None
    assert summary['observed_seconds'] == {'step': 18, 'battle': 19, 'gamepad': 6, 'stale': 9}
    assert summary['longest_steps'][0]['seconds'] == 9
    assert summary['gamepad_waits'][0]['reason'] == '任务栏'
    loop, = summary['repeated_steps']
    assert (loop['visits'], loop['seconds'], loop['frame_id']) == ({'移动': 3, '转向': 3}, 6, 100)


def test_battle_clock_samples_do_not_merge_team_transitions_and_input_waits(tmp_path):
    path = trace(tmp_path, point(0, fighting=True, countdown_seconds=520, image='100.jpg'),
                 point(15, fighting=True, countdown_seconds=506, image='115.jpg'),
                 point(19), point(22, fighting=True), point(25, fighting=True, gamepad_blocked=True),
                 point(28, fighting=True, countdown_seconds=480), point(38, fighting=True, countdown_seconds=472))
    summary = summarize(path)
    first, second, third = summary['battles']
    assert (first['seconds'], first['first_countdown'], first['last_countdown']) == (19, 520, 506)
    assert (first['first_image'], first['last_image']) == ('100.jpg', '115.jpg')
    assert second['seconds'] == 3 and 'first_countdown' not in second
    assert third['seconds'] == 10 and third['last_countdown'] == 472
    assert summary['longest_steps'][0]['seconds'] == 3
    assert summarize(path, 1)['battles'] == [third]
    with pytest.raises(ValueError):
        summarize(trace(tmp_path, point(0, fighting=True, countdown_seconds=True)))


def test_frame_references_identify_first_and_last_image_of_a_step(tmp_path):
    path = trace(tmp_path, point(0, image='100.jpg'), point(1, image='101.jpg'), point(2, '转向'))
    summary = summarize(path)
    assert summary['images'] == 2
    assert summary['longest_steps'][0]['first_image'] == '100.jpg'
    assert summary['longest_steps'][0]['last_image'] == '101.jpg'
    for invalid in ('../100.jpg', '101.jpg', 'abc'):
        with pytest.raises(ValueError):
            summarize(trace(tmp_path, point(0, image=invalid)))


def test_gamepad_delta_excludes_old_interruptions_and_splits_back_to_back_waits(tmp_path):
    def sample(t, events, seconds, blocked=False):
        return point(t, gamepad_interruptions=events, gamepad_wait_seconds=seconds, gamepad_blocked=blocked)

    path = trace(tmp_path, sample(0, 7, 25.59), sample(1, 8, 25.97, True),
                 sample(4, 9, 27.12, True), sample(6, 9, 28), sample(9, 10, 28.21),
                 sample(10, 0, 0), sample(12, 1, 1.05))
    summary = summarize(path)
    assert summary['gamepad_delta'] == {'interruptions': 4, 'seconds': 3.67}
    assert [wait['seconds'] for wait in summary['gamepad_waits']] == [3, 2]


@pytest.mark.parametrize('bad', [{'gamepad_interruptions': -1}, {'gamepad_wait_seconds': '2'},
                                {'gamepad_wait_seconds': float('inf')}])
def test_invalid_gamepad_totals_are_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        summarize(trace(tmp_path, point(0, **bad)))


def test_action_totals_only_include_increments_within_round(tmp_path):
    def round_point(t, index, n, skipped):
        return point(t, fighting=True, battle_actions=dict(index=index, sent={'dodge': n},
                                                            skipped={'dodge': skipped}))

    path = trace(tmp_path, round_point(0, 2, 3, 1), round_point(6, 2, 7, 1),
                 round_point(8, 2, 7, 1), round_point(10, 3, 4, 0))
    assert summarize(path)['battle_actions'] == {'sent': {'dodge': 11}, 'skipped': {'dodge': 1}}


@pytest.mark.parametrize('events', [[point(1), point(0)], [point(0), {'unrelated': True}],
                                    [{'elapsed': 0, 'end': True}, point(1)], [point(float('nan'))]])
def test_invalid_trace_reports_line(tmp_path, events):
    with pytest.raises(ValueError, match='行'):
        summarize(trace(tmp_path, *events))


@pytest.mark.parametrize('fields', [dict(step=[]), dict(fighting='false'), dict(end=1),
                                    dict(battle_actions=['dodge']), dict(battle_actions={'index': 2, 'sent': []}),
                                    dict(battle_actions={'index': 2, 'skipped': {'switch': -1}})])
def test_invalid_sample_fields_report_the_source_line(tmp_path, fields):
    with pytest.raises(ValueError, match='第 2 行'):
        summarize(trace(tmp_path, point(0), point(1, **fields)))


def test_progress_starts_a_new_group_even_if_steps_repeat(tmp_path):
    rounds = [point(i, step=('进入', '结算')[i % 2], counter={'current': i // 2, 'total': 5})
              for i in range(10)]
    assert not summarize(trace(tmp_path, *rounds))['repeated_steps']


def test_trace_output_cannot_overwrite_input_or_session(tmp_path):
    path = trace(tmp_path, point(0))
    session = tmp_path / 'session.json'
    session.write_text('{}')
    for target in [path, session]:
        before = target.read_bytes()
        assert client.run(['--output', str(target), 'trace-summary', str(path)]) == 1
        assert target.read_bytes() == before



def test_contact_sheet_preserves_whole_trace_and_samples_selected_frames(tmp_path):
    from PIL import Image

    path = trace(tmp_path, *[point(i, step='商店' if i else '寻路', image=f'{100+i}.jpg') for i in range(6)])
    folder = path.with_suffix('.frames')
    folder.mkdir()
    for i in range(6):
        Image.new('RGB', (640, 360), (230, 15, i)).save(folder / f'{100+i}.jpg')
    output = tmp_path / 'out' / '组图.jpg'
    data = summarize(path, sheet=output, match='商店', between=(1, 4), tiles=2)
    assert data['images'] == 6 and data['sheet']['matched'] == 4
    assert [it['image'] for it in data['sheet']['frames']] == ['101.jpg', '104.jpg']
    with Image.open(output) as image:
        assert image.format == 'JPEG'
        assert image.width > image.height * 2
        assert image.getpixel((100, 100))[0] > 220
    with pytest.raises(ValueError):
        summarize(path, sheet=output)
    with pytest.raises(ValueError):
        summarize(path, sheet=folder / '1000.jpg')
    with pytest.raises(ValueError):
        summarize(path, sheet=tmp_path / 'no.jpg', match='无关')
    assert not (tmp_path / 'no.jpg').exists()


def test_sheet_labels_without_named_steps_and_fallback_font():
    from src.live.trace_sheet import _label
    assert _label({'phase': 'battle', 'step': None}, True) == '战斗中'
    assert _label({'phase': 'gamepad', 'step': ''}, True) == '手柄拦截'
    assert _label({'phase': 'battle', 'step': '自动战斗'}, True) == '自动战斗'
    assert _label({'phase': 'battle', 'step': '自动战斗'}, False) == 'battle'


def test_invalid_sheet_files_and_output_conflicts_leave_evidence(tmp_path, capsys):
    path = trace(tmp_path, point(0, image='100.jpg'))
    folder = path.with_suffix('.frames')
    folder.mkdir()
    img = folder / '100.jpg'
    output = tmp_path / 'sheet.jpg'
    for bad in (None, b'corrupt'):
        if bad:
            img.write_bytes(bad)
        with pytest.raises(ValueError, match='关键帧'):
            summarize(path, sheet=output)
        assert not output.exists()
    for destined in (img, output):
        assert client.run(['--output', str(destined), 'trace-summary', str(path), '--sheet', str(output)]) == 1
        assert 'error' in json.loads(capsys.readouterr().out)
    assert img.read_bytes() == b'corrupt' and not output.exists()


@pytest.mark.parametrize('kwargs', [dict(tiles=0), dict(tiles=25), dict(between=[-1, 4]),
                                    dict(between=[4, 2]), dict(between=[0, float('nan')])])
def test_sheet_filters_have_bounded_inputs(tmp_path, kwargs):
    path = trace(tmp_path, point(0))
    with pytest.raises(ValueError):
        summarize(path, sheet=tmp_path / 'test.jpg', **kwargs)
    with pytest.raises(ValueError):
        summarize(path, **kwargs)



def test_match_battle_without_steps_and_only_current_gamepad_waits():
    from src.live.trace_summary import matches_focus

    row = dict(task='BattleDemoTask', node=None, step=None, fighting=True, interruption='资源管理器')
    assert matches_focus(row, '战斗中')
    assert matches_focus(row, '战斗')
    assert matches_focus(row, 'battledemo')
    assert not matches_focus(row, '中')
    assert not matches_focus(row, '资源管理器')
    row.update(fighting=False, gamepad_blocked=True)
    assert not matches_focus(row, '战斗中')
    assert matches_focus(row, '手柄拦截')
    assert matches_focus(row, '资源管理器')
