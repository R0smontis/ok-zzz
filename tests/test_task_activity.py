"""Desktop progress snapshots and local daily resets must not start automation."""
import json
import logging
from types import SimpleNamespace as Record
from unittest.mock import Mock

import pytest

from src.desktop.activity import live_status, record_changes, reset_today, task_progress


def test_progress_counts_all_instances_not_attempts():
    task = Record(queue_completed=4, queue_total=6)
    assert task_progress(task, None) == {'done': 4, 'total': 6}
    task.queue_total = 0
    assert task_progress(task, None) == {}
    assert task_progress(Record(), None) == {}


def test_progress_does_not_guess_branch_lengths():
    start, end = Record(cn='start'), Record(cn='end')
    edges = [Record(success=True, node_to=end), Record(success=False, node_to=start)]
    app = Record(_start_node=start, _node_edges_map={'start': edges},
                 node_status={'start': Record(is_success=True), 'end': Record(is_success=False)})
    ctx = Record(run_context=Record(current_app_id='email', current_application=app))
    task = Record(app_id='email')
    assert task_progress(task, ctx) == {'done': 1, 'total': 2}
    edges.append(Record(success=True, node_to=Record(cn='other')))
    assert task_progress(task, ctx) == {}
    edges.pop()
    app._node_edges_map['end'] = [Record(success=True, node_to=start)]
    assert task_progress(task, ctx) == {}
    ctx.run_context.current_app_id = 'other'
    assert task_progress(task, ctx) == {}


def test_task_plan_and_earnings_progress():
    plans = [Record(run_times=4, plan_times=3), Record(run_times=1, plan_times=2)]
    app = Record(config=Record(plan_list=plans))
    run = Record(current_application=app, current_app_id='charge_plan')
    ctx = Record(run_context=run)
    assert task_progress(Record(app_id='charge_plan'), ctx) == {'done': 4, 'total': 5}
    run.current_app_id = 'bagel'
    app.config = Record(target_profit=400, max_success_rounds=5)
    app.earned_profit, app.success_rounds = 150, 2
    assert task_progress(Record(app_id='bagel'), ctx) == {'done': 150, 'total': 400}
    app.config.target_profit = 0
    assert task_progress(Record(app_id='bagel'), ctx) == {'done': 2, 'total': 5}


def test_live_counters_never_push_history_and_errors_survive(monkeypatch):
    write = Mock()
    monkeypatch.setattr('src.desktop.activity.append_runtime_log', write)
    previous = None
    for i in range(16):
        live = {}
        info = {'截图样本': str(i), '已录制秒': str(i), '录制时长秒': '60', '视频帧数': str(i * 10),
                '用户输入记录': str(i), '事件记录': str(i), '错误': '无'}
        live_status(live, '诊断', True, info, dict(state='录制中', elapsed=i + .5, video_frames=i * 10))
        assert live['recording'] == dict(state='录制中', elapsed=i, video_frames=i * 10)
        previous = record_changes(previous, '诊断', '运行中', info)
    write.assert_called_once_with('诊断 · 运行中')
    record_changes(previous, '诊断', '', {'错误': '写入失败'})
    write.assert_called_with('诊断 · 错误 · 写入失败', logging.ERROR)
    live = {}
    live_status(live, '诊断', False, {}, dict(state='已保存'))
    live_status(live, '战斗', True, {'助手状态': '战斗中：剩余 7 秒'}, {})
    assert live == {'assistants': {'战斗': '战斗中：剩余 7 秒'}}


def test_log_only_records_changed_values(monkeypatch):
    write = Mock()
    monkeypatch.setattr('src.desktop.activity.append_runtime_log', write)
    info = {'当前应用': '邮件', '当前步骤': '领取'}
    snapshot = record_changes(None, '一条龙', '运行中', info)
    snapshot = record_changes(snapshot, '一条龙', '运行中', dict(info))
    assert write.call_count == 2
    record_changes(snapshot, '一条龙', '', {'失败画面': '背包'})
    write.assert_called_with('一条龙 · 失败画面 · 背包', logging.ERROR)
    assert write.call_count == 4


@pytest.mark.parametrize('app_id', ['daily_signin', 'lost_void', 'withered_domain'])
def test_reset_targets_active_account_preserves_weekly(app_id):
    record = Mock(daily_run_times=3, weekly_run_times=9)
    run = Mock()
    run.get_run_record.return_value = record
    reset_today(Record(current_instance_idx=2, run_context=run), app_id, [])
    run.get_run_record.assert_called_once_with(app_id, instance_idx=2)
    record.reset_record.assert_called_once_with()
    record.reset_for_weekly.assert_not_called()
    assert record.weekly_run_times == 9
    if app_id != 'daily_signin':
        assert record.daily_run_times == 0


def test_reset_plan_preserves_targets_and_energy():
    run = Mock()
    plan = dict(run_times=1, fallback_single_runs=2, plan_times=4, mission='A')
    task = Record(app_id='charge_plan', config={'plan_list': json.dumps([plan])})
    reset_today(Record(current_instance_idx=3, run_context=run), 'charge_plan', [task])
    run.get_config.assert_called_once_with('charge_plan', instance_idx=3)
    run.get_config.return_value.reset_plan_times_for_run.assert_called_once_with()
    record = run.get_run_record.return_value
    record.update_status.assert_called_once_with(record.STATUS_WAIT, only_status=True)
    assert json.loads(task.config['plan_list']) == [dict(plan, run_times=0, fallback_single_runs=0)]


def test_reset_rejects_weekly_or_unknown_task():
    with pytest.raises(ValueError, match='不支持'):
        reset_today(None, 'notorious_hunt', [])


@pytest.mark.parametrize('confirmed,busy,live,enabled', [
    (False, False, False, False), (True, True, False, False),
    (True, False, True, False), (True, False, False, True),
])
def test_running_or_unconfirmed_reset_rejected(confirmed, busy, live, enabled):
    from src.desktop.bridge import Desktop
    desktop = Record(executor=Record(current_task=busy, paused=True), start=Record(starting=False),
                     live=Record(started=live), tasks={'task': Record(running=False, enabled=enabled)})
    with pytest.raises(ValueError, match='停止'):
        Desktop.call(desktop, {'action': 'resetToday', 'id': 'daily_signin', 'confirmed': confirmed})
