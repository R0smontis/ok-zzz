"""通知汇总只用内存通道，不读取实际渠道配置或发送网络请求。"""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from onedragon.base.operation.application.application_run_context import ApplicationRunContext
from onedragon.base.operation.application_run_record import AppRunRecord as Record
from src.live.guards import profile
from test_one_dragon_daily import daily_context  # noqa: F401
from test_runtime_interactions import task_factory  # noqa: F401
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.notify import notify_app
from zzz_od.application.notify.notify_app import NotifyApp


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2028, 1, 1, 1, 20, tzinfo=tz)


@pytest.fixture
def notice(monkeypatch):
    monkeypatch.setattr(notify_app, 'datetime', FixedClock)
    op = object.__new__(NotifyApp)
    op.last_screenshot = object()
    op._after_round_wait = Mock()
    run = Mock(spec=ApplicationRunContext)
    op.ctx = SimpleNamespace(current_instance_idx=2, run_context=run,
                             notify_config=SimpleNamespace(enable_notify=True, title='日常'),
                             push_service=Mock())
    op.ctx.push_service.push.return_value = True, ''
    run.get_group_app_ids.return_value = [('coffee', True), ('email', False), ('notify', True),
                                          ('removed', True), ('charge_plan', True)]
    run.get_application_name_map.return_value = {
        'coffee': '咖啡店', 'email': '邮件', 'notify': '通知', 'charge_plan': '体力刷本',
    }
    run.get_run_record.return_value = SimpleNamespace(run_time='12-31 23:40', run_status_under_now=Record.STATUS_SUCCESS)
    return op


def test_group_order_and_instance_without_legacy_manager(notice):
    result = notice.notify()
    assert result.is_success
    notice.ctx.run_context.get_group_app_ids.assert_called_once_with(instance_idx=2)
    assert notice.ctx.run_context.get_run_record.call_args_list == [
        call(app_id='coffee', instance_idx=2), call(app_id='charge_plan', instance_idx=2)]
    notice.ctx.push_service.push.assert_called_once_with(
        title='日常', content='一条龙运行完成\n成功任务  咖啡店、体力刷本', image=notice.last_screenshot)


@pytest.mark.parametrize('when, expected', [
    ('12-31 22:20', True), ('12-31 22:19', False), ('01-01 01:21', False),
    ('01-01 01:19', True), ('02-30 12:19', False), ('-', False), (None, False),
])
def test_record_window_is_three_hours_across_years(notice, when, expected):
    assert notice.is_within_time(when) is expected


def test_leap_day_record_is_valid(monkeypatch):
    class LeapDay(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2028, 3, 1, 0, 5, tzinfo=tz)

    monkeypatch.setattr(notify_app, 'datetime', LeapDay)
    assert NotifyApp.is_within_time('02-29 23:57')


@pytest.mark.parametrize('record', [None, SimpleNamespace(run_time='-', run_status_under_now=Record.STATUS_SUCCESS),
                                    SimpleNamespace(run_time='01-01 00:15', run_status_under_now=Record.STATUS_WAIT),
                                    SimpleNamespace(run_time='01-01 00:20', run_status_under_now=Record.STATUS_RUNNING)])
def test_no_recent_completed_records_skips_sending(notice, record):
    notice.ctx.run_context.get_run_record.return_value = record
    assert notice.notify().is_success
    notice.ctx.push_service.push.assert_not_called()


def test_failed_daily_is_separate_from_push_failure_and_resets(notice):
    record = Mock(spec=ChargePlanRunRecord)
    record.run_time = '01-01 00:51'
    record.run_status_under_now = Record.STATUS_FAIL
    record.get_estimated_charge_power.return_value = 19
    ok = notice.ctx.run_context.get_run_record.return_value
    notice.ctx.run_context.get_run_record.side_effect = [ok, record, ok, ok]
    result = notice.notify()
    assert result.is_fail and '通知已发送' in result.status
    message = notice.ctx.push_service.push.call_args.kwargs['content']
    assert '失败任务  体力刷本' in message and '成功任务  咖啡店' in message and '预计体力 19/' in message
    assert notice.notify().is_success
    assert not notice.exist_failure


def test_disabled_notify_reads_no_records_and_calls_no_service(notice):
    notice.ctx.notify_config.enable_notify = False
    assert notice.notify().status == '通知已关闭'
    notice.ctx.run_context.get_run_record.assert_not_called()
    notice.ctx.push_service.push.assert_not_called()


def test_unavailable_or_failed_channels_are_reported(notice):
    service = notice.ctx.push_service
    notice.ctx.push_service = None
    assert notice.notify().is_fail
    notice.ctx.push_service = service
    service.push.return_value = False, 'secret'
    failed = notice.notify()
    assert failed.is_fail and 'secret' not in failed.status
    service.push.return_value = True, 'one channel failed'
    partial = notice.notify()
    assert partial.is_success and '部分渠道' in partial.status
    service.push.side_effect = OSError('secret')
    error = notice.notify()
    assert error.is_fail and 'secret' not in error.status
    assert service.push.call_count == 3


def test_notify_guard_applies_before_the_start_node():
    assert profile('OneDragonDailyTask', 'notify') == ('发送通知',)
    with pytest.raises(ValueError):
        profile('App_Notify')


def test_daily_notify_preview_stops_before_the_service(daily_context, task_factory, monkeypatch):
    from onedragon.base.operation import dry_run
    from onedragon.base.operation.application.application_run_context import RunFinishReason
    from src.tasks.daily_task import OneDragonDailyTask
    from zzz_od.application.notify.notify_app_factory import NotifyAppFactory

    ctx, factories = daily_context
    ctx.is_game_window_ready = True
    ctx.screen_loader = Mock()
    ctx.unlisten_all_event = Mock()
    ctx.dispatch_event = Mock()
    monkeypatch.setattr(NotifyApp, 'check_game_window', lambda self: self.round_success())
    ctx.notify_config = SimpleNamespace(enable_notify=True, title='日常')
    ctx.push_service = Mock()
    ctx.run_context.registry_application(NotifyAppFactory(ctx))
    ctx.run_context.get_group_config(1).set_app_enable('coffee', True)
    task = task_factory(OneDragonDailyTask, ctx)
    task.live_application = 'notify'
    owner = type(task).__name__
    dry_run.set_stop_before(profile(owner, 'notify'), owner=owner, launch_id='notify-preview')
    try:
        task.run()
        assert ctx.run_context.last_run_result.finish_reason == RunFinishReason.STOPPED
        assert dry_run.hits() == [{'operation': '通知', 'node': '发送通知'}]
        assert task.live_application is None
        factories['coffee'].get_run_record.assert_not_called()
        ctx.push_service.push.assert_not_called()
    finally:
        dry_run.set_stop_before([])


def test_registered_application_uses_actual_group_and_image_policy(daily_context, monkeypatch):
    from onedragon.base.push.push_service import PushService
    from zzz_od.application.notify.notify_app_factory import NotifyAppFactory

    ctx, factories = daily_context
    ctx.notify_config = SimpleNamespace(enable_notify=True, title='日常')
    ctx.run_context.registry_application(NotifyAppFactory(ctx))
    ctx.run_context.get_group_config(1).set_app_enable('coffee', True)
    factories['coffee'].get_run_record.return_value = SimpleNamespace(
        run_time=Record.app_record_now_time_str(), run_status_under_now=Record.STATUS_SUCCESS)
    channel = Mock()
    channel.validate_config.return_value = True, ''
    channel.push.return_value = True, ''
    # 保留实际的渠道选择和图片开关，内存通道没有网络配置。
    service = object.__new__(PushService)
    service._id_2_channels = {'local': channel}
    service.get_channel_config = lambda _: {}
    service.get_proxy = lambda: None
    monkeypatch.setattr(PushService, 'push_config', SimpleNamespace(send_image=False))
    ctx.push_service = service
    op = ctx.run_context.get_application('notify', instance_idx=1)
    op._after_round_wait = Mock()
    op.last_screenshot = object()
    assert op.notify().is_success
    channel.push.assert_called_once_with(config={}, title='日常', content='一条龙运行完成\n成功任务  咖啡店',
                                         image=None, proxy_url=None)
    factories['email'].get_run_record.assert_not_called()
