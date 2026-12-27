"""Manual resets use isolated, real record files without starting a game context."""
import json
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from onedragon.utils import os_utils
from src.desktop.activity import RESET_PERIODS, reset_today, reset_week
from zzz_od.application.bagel.bagel_run_record import BagelRunRecord
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanConfig, ChargePlanItem
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.hollow_zero.lost_void.lost_void_run_record import LostVoidRunRecord
from zzz_od.application.hollow_zero.withered_domain.withered_domain_run_record import WitheredDomainRunRecord
from zzz_od.application.intel_board.intel_board_run_record import IntelBoardRunRecord
from zzz_od.application.life_on_line.life_on_line_run_record import LifeOnLineRunRecord
from zzz_od.application.notorious_hunt.notorious_hunt_config import NotoriousHuntConfig
from zzz_od.application.notorious_hunt.notorious_hunt_run_record import NotoriousHuntRunRecord
from zzz_od.application.ridu_weekly.ridu_weekly_run_record import RiduWeeklyRunRecord
from zzz_od.application.world_patrol.world_patrol_run_record import WorldPatrolRunRecord


@pytest.fixture(autouse=True)
def isolated_records(monkeypatch, tmp_path):
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))


def context(record, config=None):
    run = Obj(is_context_stop=True, get_run_record=Mock(return_value=record), get_config=Mock(return_value=config))
    return Obj(current_instance_idx=2, run_context=run)


def test_exposed_periods_are_explicit():
    assert {app for app, periods in RESET_PERIODS.items() if 'week' in periods} == {
        'intel_board', 'notorious_hunt', 'lost_void', 'withered_domain', 'bagel',
    }
    assert {app for app, periods in RESET_PERIODS.items() if 'today' in periods} == {
        'charge_plan', 'coffee', 'daily_signin', 'city_fund', 'email', 'engagement_reward', 'random_play',
        'life_on_line', 'world_patrol', 'suibian_temple', 'ridu_weekly', 'drive_disc_dismantle',
        'lost_void', 'withered_domain', 'bagel',
    }


@pytest.mark.parametrize('record_type, flags', [
    (LostVoidRunRecord, ('bounty_commission_complete', 'eval_point_complete', 'complete_task_force_with_up')),
    (WitheredDomainRunRecord, ('no_eval_point',)),
])
@pytest.mark.parametrize('period', ['today', 'week'])
def test_hollow_reset_preserves_the_other_period(record_type, flags, period):
    record = record_type(None, 2)
    record.daily_run_times = 3
    record.weekly_run_times = 7
    for flag in (*flags, 'period_reward_complete'):
        setattr(record, flag, True)
    record.update_status(record.STATUS_SUCCESS)
    ctx = context(record)
    reset = reset_today if period == 'today' else reset_week
    reset(ctx, record.app_id, [])
    ctx.run_context.get_run_record.assert_called_once_with(record.app_id, instance_idx=2)
    restored = record_type(None, 2)
    assert restored.run_status == record.STATUS_WAIT
    assert restored.daily_run_times == (0 if period == 'today' else 3)
    assert restored.weekly_run_times == (0 if period == 'week' else 7)
    for flag in (*flags, 'period_reward_complete'):
        assert getattr(restored, flag) is (period == 'today')


@pytest.mark.parametrize('previous', [0, 1, 19])
def test_hdd_completed_after_refresh_keeps_first_clear_and_respects_limit(previous):
    config = Obj(daily_plan_times=1)
    record = LifeOnLineRunRecord(config, 2)
    record.dt = '20010101'
    record.update('dt', record.dt)
    record.daily_run_times = previous
    record.add_times()
    record.check_and_update_status()
    assert record.is_finished_by_times()
    restored = LifeOnLineRunRecord(config, 2)
    assert restored.dt == record.get_current_dt()
    assert restored.daily_run_times == 1
    restored.add_times()
    assert LifeOnLineRunRecord(config, 2).daily_run_times == 2


def test_daily_records_reset_their_own_counters():
    life = LifeOnLineRunRecord(None, 2)
    life.daily_run_times = 9
    reset_today(context(life), life.app_id, [])
    assert LifeOnLineRunRecord(None, 2).daily_run_times == 0

    patrol = WorldPatrolRunRecord(2)
    patrol.set_routes_per_round(1)
    patrol.add_record('route')
    patrol.inc_completed_rounds()
    reset_today(context(patrol), patrol.app_id, [])
    restored = WorldPatrolRunRecord(2)
    assert (restored.finished, restored.completed_rounds, restored.routes_per_round) == ([], 0, 1)

    ridu = RiduWeeklyRunRecord(2)
    ridu.update_status(ridu.STATUS_SUCCESS)
    reset_today(context(ridu), ridu.app_id, [])
    assert RiduWeeklyRunRecord(2).run_status == ridu.STATUS_WAIT


def test_intel_week_resets_completion_and_experience():
    record = IntelBoardRunRecord(None, 2)
    record.progress_complete = True
    record.base_exp = 3000
    record.notorious_hunt_count = 3
    record.expert_challenge_count = 2
    record.update_status(record.STATUS_SUCCESS)
    reset_week(context(record), record.app_id, [])
    restored = IntelBoardRunRecord(None, 2)
    assert restored.run_status == record.STATUS_WAIT
    assert not restored.progress_complete and restored.total_exp == 0


@pytest.mark.parametrize('reset, config_type, record_type', [
    (reset_today, ChargePlanConfig, ChargePlanRunRecord),
    (reset_week, NotoriousHuntConfig, NotoriousHuntRunRecord),
])
def test_plan_clears_partial_runs_and_mirror_preserving_targets(reset, config_type, record_type):
    record = record_type(instance_idx=2)
    config = config_type(2, 'one_dragon')
    if reset is reset_week:
        plan = ChargePlanItem(category_name='恶名狩猎', run_times=1, plan_times=3, notorious_hunt_buff_num=2)
        record.left_times = 0
    else:
        plan = ChargePlanItem(category_name='专业挑战室', run_times=1, plan_times=3, double_times=2,
                              double_fallback='等体力单倍', fallback_single_runs=1)
        record.charge_power_snapshot = [120, 123]
    config.add_plan(plan)
    record.update_status(record.STATUS_SUCCESS)
    task = Obj(app_id=record.app_id, config={'plan_list': json.dumps([plan.to_dict()])})
    other = Obj(app_id='other', config=dict(task.config))
    expected = dict(plan.to_dict(), run_times=0, fallback_single_runs=0)
    ctx = context(record, config)
    reset(ctx, record.app_id, [task, other])
    ctx.run_context.get_config.assert_called_once_with(record.app_id, instance_idx=2)
    assert json.loads(task.config['plan_list']) == [expected]
    assert json.loads(other.config['plan_list'])[0]['run_times'] == 1
    assert config_type(2, 'one_dragon').plan_list[0].to_dict() == expected
    restored = record_type(instance_idx=2)
    assert restored.run_status == record.STATUS_WAIT
    if reset is reset_week:
        assert restored.left_times == 3
    else:
        assert restored.charge_power_snapshot == [120, 123]


@pytest.mark.parametrize('malformed', ['[null]', '{'])
def test_bad_mirror_aborts_before_changing_plan_or_record(malformed):
    record = NotoriousHuntRunRecord(instance_idx=2)
    record.left_times = 1
    ctx = context(record)
    task = Obj(app_id=record.app_id, config={'plan_list': malformed})
    with pytest.raises(ValueError, match='计划列表格式错误'):
        reset_week(ctx, record.app_id, [task])
    assert record.left_times == 1
    ctx.run_context.get_config.assert_not_called()


@pytest.mark.parametrize('reset', [reset_today, reset_week])
def test_bagel_resets_only_selected_period(reset):
    record = BagelRunRecord(2)
    record.update_status(record.STATUS_SUCCESS)
    record.mark_auction_coin_claimed()
    record.record_auction_card_miss()
    record.record_auction_card_miss()
    record.update('retry_summary', {'count': 2})
    reset(context(record), 'bagel', [])
    restored = BagelRunRecord(2)
    assert restored.is_auction_coin_claimed_today is (reset is reset_week)
    assert restored.is_auction_card_capped() is (reset is reset_today)
    assert restored.auction_card_miss_streak == (2 if reset is reset_today else 0)
    assert restored.get('retry_summary') == {'count': 2}
    assert restored.run_status == (record.STATUS_WAIT if reset is reset_today else record.STATUS_SUCCESS)


def test_bagel_ignores_markers_outside_the_selected_period():
    record = BagelRunRecord(2)
    record.update('auction_coin_claimed_dt', '20200101')
    record.update('auction_card_cap_week', record.current_week())
    record.update('auction_card_miss_week', '20200106')
    record.update('auction_card_miss_streak', 1)
    reset_today(context(record), 'bagel', [])
    reset_week(context(record), 'bagel', [])
    restored = BagelRunRecord(2)
    assert restored.auction_coin_claimed_dt == '20200101'
    assert restored.auction_card_cap_week == ''
    assert (restored.auction_card_miss_week, restored.auction_card_miss_streak) == ('20200106', 1)


def test_bagel_does_not_rewrite_records_from_other_periods():
    record = BagelRunRecord(2)
    record.dt = '20200101'
    record.update('auction_coin_claimed_dt', record.dt)
    record.update('auction_card_cap_week', '20200106')
    record.save = Mock()
    reset_today(context(record), 'bagel', [])
    reset_week(context(record), 'bagel', [])
    record.save.assert_not_called()


@pytest.mark.parametrize('reset, app_id', [
    (reset_today, 'notorious_hunt'), (reset_week, 'ridu_weekly'), (reset_week, 'charge_plan'),
    (reset_today, 'redemption_code'), (reset_today, 'shiyu_defense'), (reset_week, 'unknown'),
])
def test_unsupported_resets_do_not_access_records(reset, app_id):
    with pytest.raises(ValueError, match='不支持'):
        reset(None, app_id, [])


def test_rejects_busy_context_wrong_account_and_unreadable_records():
    record = IntelBoardRunRecord(None, 2)
    record.progress_complete = True
    ctx = context(record)
    ctx.run_context.is_context_stop = False
    with pytest.raises(ValueError, match='停止'):
        reset_week(ctx, 'intel_board', [])
    ctx.run_context.get_run_record.assert_not_called()
    ctx.run_context.is_context_stop = True
    ctx.current_instance_idx = 3
    with pytest.raises(ValueError, match='当前账号'):
        reset_week(ctx, 'intel_board', [])
    ctx.current_instance_idx = 2
    record._load_failed = True
    with pytest.raises(ValueError, match='当前账号'):
        reset_week(ctx, 'intel_board', [])
    assert record.progress_complete


def desktop_for(record):
    from src.desktop.bridge import DAILY
    task = Obj(ctx=context(record), enabled=False, running=False)
    return Obj(tasks={DAILY: task}, editors={}, start=Obj(starting=False), live=Obj(started=False),
               executor=Obj(current_task=None, paused=True), init=Mock(return_value={'refreshed': True}))


@pytest.mark.parametrize('action', ['resetToday', 'resetWeek'])
@pytest.mark.parametrize('blocker', [
    'unconfirmed', 'non_boolean', 'current_task', 'starting', 'unpaused', 'monitor', 'enabled', 'running',
])
def test_desktop_reset_requires_confirmation_and_idle_executor(action, blocker):
    from src.desktop.bridge import DAILY, Desktop
    desktop = desktop_for(None)
    desktop.executor.current_task = object() if blocker == 'current_task' else None
    desktop.executor.paused = blocker != 'unpaused'
    desktop.start.starting = blocker == 'starting'
    desktop.live.started = blocker == 'monitor'
    desktop.tasks['other'] = Obj(enabled=blocker == 'enabled', running=blocker == 'running')
    confirmed = 1 if blocker == 'non_boolean' else blocker != 'unconfirmed'
    with pytest.raises(ValueError, match='停止'):
        Desktop.call(desktop, {'action': action, 'id': 'lost_void', 'confirmed': confirmed})
    desktop.tasks[DAILY].ctx.run_context.get_run_record.assert_not_called()
    desktop.init.assert_not_called()


@pytest.mark.parametrize('action, expected', [('resetToday', (0, 7)), ('resetWeek', (3, 0))])
def test_confirmed_desktop_reset_dispatches_only_selected_period(action, expected):
    from src.desktop.bridge import Desktop
    record = LostVoidRunRecord(None, 2)
    record.daily_run_times = 3
    record.weekly_run_times = 7
    desktop = desktop_for(record)
    result = Desktop.call(desktop, {'action': action, 'id': 'lost_void', 'confirmed': True})
    assert result == {'refreshed': True}
    assert (record.daily_run_times, record.weekly_run_times) == expected
