"""Account queues and daily results must reach the selected applications."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onedragon.base.config.one_dragon_config import InstanceRun
from onedragon.base.operation.application.application_run_context import ApplicationRunContext, RunFinishReason
from onedragon.base.operation.operation_base import OperationResult
from onedragon.utils import os_utils
from src.tasks.daily_task import OneDragonDailyTask
from zzz_od.application.one_dragon_app.zzz_one_dragon_app import ZOneDragonApp, STATUS_ALL_DONE
from test_runtime_interactions import task_factory  # noqa: F401 (pytest fixture)


@pytest.fixture
def daily_context(tmp_path, monkeypatch):
    monkeypatch.setattr(os_utils, '_work_dir', tmp_path)
    instances=[SimpleNamespace(idx=1),SimpleNamespace(idx=2)]
    ctx=SimpleNamespace(current_instance_idx=1, controller=Mock(), game_account_config=Mock(),
        one_dragon_config=SimpleNamespace(instance_run=InstanceRun.ALL.value.value,
            current_active_instance=instances[0]),instance_list_in_od=instances,
        init_for_application=Mock())
    ctx.run_context=ApplicationRunContext(ctx)
    # Reproduce an empty group opened before registration, plus another account.
    ctx.run_context.get_group_config(1)
    ctx.run_context.get_group_config(2)
    factories={}
    for priority, (app_id,name) in enumerate([('email','邮件'),('coffee','咖啡店')]):
        app=SimpleNamespace(op_name=name,execute=Mock(return_value=OperationResult(True,'已核验')))
        factory=SimpleNamespace(app_id=app_id,app_name=name,default_group=True,priority=priority,
            need_notify=False,create_application=Mock(return_value=app),
            get_run_record=Mock(return_value=None))
        ctx.run_context.registry_application(factory)
        factories[app_id]=factory
    def switch(index):ctx.current_instance_idx=index
    ctx.switch_instance=Mock(side_effect=switch)
    monkeypatch.setattr('zzz_od.application.one_dragon_app.zzz_one_dragon_app.GameAccountConfig.is_different_game_path',lambda *_:False)
    return ctx,factories


def queue(ctx):
    app=ZOneDragonApp(ctx)
    app._after_round_wait=lambda **_:None
    return app


def drain_account(app):
    for _ in range(5):
        if app.run_app().status==STATUS_ALL_DONE:return
    raise AssertionError('Queue did not terminate')


def test_default_groups_follow_actual_account_and_repopulate_cached_empty_groups(daily_context):
    ctx,_=daily_context
    assert ctx.run_context.current_instance_idx==1
    for index in (1,2,3):
        assert ctx.run_context.get_group_app_ids(index)==[('email',False),('coffee',False)]
    ctx.current_instance_idx=2
    assert ctx.run_context.get_group_config() is ctx.run_context.get_group_config(2)


def test_daily_selection_reaches_actual_account_and_executes_in_user_order(daily_context,task_factory):
    ctx,factories=daily_context
    task=task_factory(OneDragonDailyTask,ctx)
    task.config['启用应用']=['邮件','咖啡店']
    task.config['执行顺序']=['咖啡店','邮件']
    task._sync_group_config()
    assert ctx.run_context.get_group_app_ids(1)==[('coffee',True),('email',True)]
    assert not any(enabled for _,enabled in ctx.run_context.get_group_app_ids(2))
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    assert app.finish().is_success
    assert app._executed_app_count==app._success_app_count==2
    factories['email'].create_application.return_value.execute.assert_called_once()
    factories['coffee'].create_application.return_value.execute.assert_called_once()


def test_daily_group_preserves_order_and_runs_each_saved_project_at_most_once(daily_context):
    from pathlib import Path
    from onedragon.base.operation.application.application_group_config import ApplicationGroupConfig
    from onedragon.base.operation.application import application_const

    ctx, factories = daily_context
    group_id = application_const.DEFAULT_GROUP_ID
    path = Path(ctx.run_context.get_group_config(1).file_path)
    path.write_text('app_list:\n'
                    '- {app_id: coffee, enabled: true}\n'
                    '- {app_id: email, enabled: true}\n'
                    '- {app_id: coffee, enabled: false}\n'
                    '- {app_id: email, enabled: true}\n', encoding='utf-8')
    group = ApplicationGroupConfig(1, group_id)
    group.update_full_app_list(['email', 'coffee'])
    group.set_app_order(['email', 'email', 'unregistered'])
    reloaded = ApplicationGroupConfig(1, group_id)
    reloaded.update_full_app_list(['email', 'coffee'])
    ctx.run_context.get_group_config = Mock(return_value=reloaded)
    assert ctx.run_context.get_group_app_ids(1) == [('email', True), ('coffee', False)]
    app = queue(ctx)
    app.switch_instance()
    drain_account(app)
    factories['email'].create_application.return_value.execute.assert_called_once()
    factories['coffee'].create_application.return_value.execute.assert_not_called()


@pytest.mark.parametrize('with_mail', [False, True])
def test_empty_charge_plan_skips_only_that_item_and_preserves_record(daily_context, with_mail):
    ctx, factories = daily_context
    app = queue(ctx)
    app._group_app_list = lambda: [('charge_plan', True), ('email', with_mail)]
    charge = SimpleNamespace(op_name='体力刷本', config=SimpleNamespace(plan_list=[]), execute=Mock())
    ctx.run_context.get_application = Mock(side_effect=[charge, factories['email'].create_application.return_value])
    ctx.run_context.get_run_record = Mock(return_value=None)
    drain_account(app)
    result = app.finish()
    assert result.is_success and '未配置体力计划' in result.status and '跳过 1 项' in result.status
    assert app._executed_app_count == app._success_app_count == int(with_mail)
    assert not charge.execute.called
    assert all(call.args[0] != 'charge_plan' for call in ctx.run_context.get_run_record.call_args_list)


def test_unselected_or_disabled_queue_is_not_success(daily_context):
    ctx,_=daily_context
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    assert app.finish().is_fail
    assert '未启用' in app.finish().status
    ctx.instance_list_in_od=[]
    assert queue(ctx).switch_instance().is_fail


def test_completed_records_are_skipped_with_explicit_no_work_result(daily_context):
    ctx,factories=daily_context
    ctx.run_context.get_group_config(1).set_app_enable('coffee',True)
    record=SimpleNamespace(check_and_update_status=Mock(),is_done=True)
    factories['coffee'].get_run_record.return_value=record
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    assert app.finish().is_success
    assert '本次无需执行' in app.finish().status
    record.check_and_update_status.assert_called_once()
    factories['coffee'].create_application.return_value.execute.assert_not_called()


def test_unreadable_run_record_does_not_hide_failed_app_or_skip_the_next(daily_context):
    ctx, factories = daily_context
    group = ctx.run_context.get_group_config(1)
    group.set_app_order(['coffee', 'email'])
    group.set_app_enable('coffee', True)
    group.set_app_enable('email', True)
    factories['coffee'].get_run_record.side_effect = OSError('运行记录被占用')
    app = queue(ctx)
    app.switch_instance()
    drain_account(app)
    result = app.finish()
    assert result.is_fail and '咖啡店：初始化失败：运行记录被占用' in result.status
    assert '执行 2 项，成功 1 项，已完成跳过 0 项，失败 1 项' in result.status
    factories['coffee'].create_application.return_value.execute.assert_not_called()
    factories['email'].create_application.return_value.execute.assert_called_once()


@pytest.mark.parametrize('failure',['result','exception','initialization'])
def test_child_failure_is_preserved_across_accounts(daily_context,failure):
    ctx,factories=daily_context
    for index in (1,2):ctx.run_context.get_group_config(index).set_app_enable('email',True)
    factory=factories['email']
    if failure=='result':factory.create_application.return_value.execute.return_value=OperationResult(False,'领取失败')
    elif failure=='exception':factory.create_application.return_value.execute.side_effect=RuntimeError('异常')
    else:factory.create_application.side_effect=RuntimeError('初始化失败')
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    failures=list(app._fail_app_list)
    app.switch_instance()
    drain_account(app)
    assert app._fail_app_list[:len(failures)]==failures
    assert len(app._fail_app_list)==2 and app.finish().is_fail


def test_summary_names_each_failure_reason_and_low_charge_notice(daily_context):
    # Report 2026-10-22: the result only listed failed app names, so users could not tell why.
    ctx,factories=daily_context
    group=ctx.run_context.get_group_config(1)
    group.set_app_enable('email',True); group.set_app_enable('coffee',True)
    factories['email'].create_application.return_value.execute.return_value=OperationResult(False,'领取失败')
    coffee=factories['coffee'].create_application.return_value
    coffee.result_notice='电量不足：实战模拟室 音擎改装需要 20，本次未刷本；剩余电量 10'
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    result=app.finish()
    assert result.is_fail
    assert '账号 01 邮件：领取失败' in result.status
    assert '账号 01 咖啡店：电量不足：实战模拟室 音擎改装需要 20' in result.status
    # A successful app's notice alone does not turn the run into a failure.
    factories['email'].create_application.return_value.execute.return_value=OperationResult(True,'已核验')
    app=queue(ctx)
    app.switch_instance()
    drain_account(app)
    result=app.finish()
    assert result.is_success and '电量不足' in result.status and '领取失败' not in result.status


@pytest.mark.parametrize('current_only',[False,True])
def test_daily_start_syncs_exactly_selected_accounts(daily_context,task_factory,monkeypatch,current_only):
    ctx,_=daily_context
    if current_only:ctx.one_dragon_config.instance_run=InstanceRun.CURRENT.value.value
    task=task_factory(OneDragonDailyTask,ctx)
    task.config['启用应用']=['邮件']
    task._run_application=Mock()
    monkeypatch.setattr('src.tasks.daily_task.application_inputs',lambda _:nullcontext())
    task.run()
    assert dict(ctx.run_context.get_group_app_ids(1))['email']
    assert dict(ctx.run_context.get_group_app_ids(2))['email']==(not current_only)
    task._run_application.assert_called_once()


@pytest.mark.parametrize('reason',[RunFinishReason.FAILED,RunFinishReason.NOT_STARTED])
def test_failed_daily_result_is_reported_as_failure_and_never_finalized(daily_context,task_factory,monkeypatch,reason):
    ctx,_=daily_context
    ctx.run_context.run_application=Mock(return_value=SimpleNamespace(finish_reason=reason))
    ctx.run_context.last_application_result=OperationResult(False,'未启用任何日常应用')
    finalizer=Mock()
    monkeypatch.setattr('onedragon.base.operation.one_dragon_finalizer.execute_after_done',finalizer)
    task=task_factory(OneDragonDailyTask,ctx)
    task.config['结束后']='关闭游戏'
    with pytest.raises(RuntimeError,match='未启用'):
        task._run_application()
    assert '未启用' in task.info['执行结果']
    finalizer.assert_not_called()


def test_unchecked_daily_cannot_start(daily_context,task_factory):
    ctx,_=daily_context
    task=task_factory(OneDragonDailyTask,ctx)
    task.config['启用应用']=[]
    task._run_application=Mock()
    with pytest.raises(ValueError,match='未启用'):task.run()
    task._run_application.assert_not_called()


@pytest.mark.parametrize('current_only',[False,True])
def test_real_queue_graph_visits_every_selected_account_before_finishing(daily_context,current_only):
    ctx,factories=daily_context
    if current_only:ctx.one_dragon_config.instance_run=InstanceRun.CURRENT.value.value
    for index in (1,2):ctx.run_context.get_group_config(index).set_app_enable('email',True)
    app=queue(ctx)
    app._init_network()
    app._current_node=app._node_map['切换到下一个实例']
    for _ in range(20):
        result=app._current_node.op_method(app)
        next_node=app._get_next_node(result)
        if next_node is None:break
        app._current_node=next_node
    else:raise AssertionError('Account graph did not terminate')
    expected=[1] if current_only else [1,2]
    assert [call.args[0] for call in ctx.switch_instance.call_args_list]==expected
    assert factories['email'].create_application.return_value.execute.call_count==len(expected)
    assert result.is_success and app._current_node.cn=='一条龙结束'


def test_stopped_daily_does_not_finalize_or_report_completion(daily_context,task_factory,monkeypatch):
    ctx,_=daily_context
    ctx.run_context.run_application=Mock(return_value=SimpleNamespace(finish_reason=RunFinishReason.STOPPED))
    ctx.run_context.last_application_result=OperationResult(False,'停止')
    finalizer=Mock()
    monkeypatch.setattr('onedragon.base.operation.one_dragon_finalizer.execute_after_done',finalizer)
    task=task_factory(OneDragonDailyTask,ctx)
    task._run_application()
    assert task.info['执行结果']=='已停止，尚未完成一条龙'
    finalizer.assert_not_called()


@pytest.mark.parametrize('app_id', ['city_fund', 'ridu_weekly', 'engagement_reward', 'email'])
def test_reward_apps_recheck_live_rewards_even_after_prior_success(daily_context, app_id):
    ctx, factories = daily_context
    app = SimpleNamespace(op_name=app_id, execute=Mock(return_value=OperationResult(True, '已核验奖励')))
    record = SimpleNamespace(check_and_update_status=Mock(), is_done=True)
    if app_id in factories:
        factory = factories[app_id]
        factory.create_application.return_value = app
        factory.get_run_record.return_value = record
    else:
        factory = SimpleNamespace(app_id=app_id, app_name=app_id, default_group=True, priority=20,
            need_notify=False, create_application=Mock(return_value=app), get_run_record=Mock(return_value=record))
        ctx.run_context.registry_application(factory)
    ctx.run_context.get_group_config(1).set_app_enable(app_id, True)
    run = queue(ctx)
    run.switch_instance()
    drain_account(run)
    assert run.finish().is_success
    app.execute.assert_called_once()
    assert run._skipped_done_count == 0


@pytest.mark.parametrize('legacy, close', [('关闭游戏', True), ('关机', False)])
def test_daily_migrates_only_close_game_and_only_once(task_factory, legacy, close):
    task = task_factory(OneDragonDailyTask)
    task.config['结束后'] = legacy
    task.post_init()
    assert task.close_after_daily is close
    assert task.config['结束后'] == '无'
    task.config['关闭游戏'] = not close
    task.post_init()
    assert task.close_after_daily is not close


@pytest.mark.parametrize('fail', [False, True])
def test_daily_live_application_temporarily_allows_launch(daily_context, task_factory, monkeypatch, fail):
    ctx, _ = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    assert task.allow_game_launch
    task.config['启动游戏'] = False
    assert not task.allow_game_launch

    def run_single(app_id):
        assert app_id == 'email' and task.allow_game_launch
        if fail:
            raise RuntimeError('单项失败')

    monkeypatch.setattr(task, 'run_single_application', run_single)
    task.live_application = 'email'
    assert task.allow_game_launch
    with pytest.raises(RuntimeError, match='单项失败') if fail else nullcontext():
        task.run()
    assert task.live_application is None and not task.allow_game_launch


@pytest.mark.parametrize('start, close, reason, hwnd', [
    (True, True, RunFinishReason.COMPLETED, 123),
    (False, True, RunFinishReason.COMPLETED, None),
    (True, False, RunFinishReason.COMPLETED, 123),
    (False, False, RunFinishReason.COMPLETED, 123),
    (True, True, RunFinishReason.STOPPED, 123),
    (True, True, RunFinishReason.FAILED, 123),
])
def test_daily_launch_and_close_wrap_the_whole_queue_once(
        daily_context, task_factory, monkeypatch, start, close, reason, hwnd):
    ctx, _ = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    task.config.update({'启动游戏': start, '关闭游戏': close, '启用应用': ['邮件', '咖啡店'],
                        '执行顺序': ['启动游戏', '咖啡店', '邮件', '关闭游戏']})
    assert {'启动游戏', '关闭游戏'}.isdisjoint(task._all_app_names())
    monkeypatch.setattr('src.tasks.daily_task.application_inputs', lambda _: nullcontext())
    ctx.controller.game_win.get_hwnd.return_value = hwnd

    def run_accounts(app_id, instance_idx):
        assert (app_id, instance_idx) == ('one_dragon', 1)
        assert task.queue_total == 4 + start + close
        assert task.queue_completed == int(start)
        app = queue(ctx)
        for index in (1, 2):
            assert ctx.run_context.get_group_app_ids(index) == [('coffee', True), ('email', True)]
            app.switch_instance()
            drain_account(app)
            assert task.queue_completed == 2 * index + start
            ctx.controller.close_game.assert_not_called()
        return SimpleNamespace(finish_reason=reason)

    monkeypatch.setattr(ctx.run_context, 'run_application', run_accounts)
    with pytest.raises(RuntimeError, match='一条龙运行失败') if reason == RunFinishReason.FAILED else nullcontext():
        task.run()
    closed = close and reason == RunFinishReason.COMPLETED
    assert task.completion_notice == ('序列任务已完成' if reason == RunFinishReason.COMPLETED else None)
    assert task.queue_completed == 4 + start + closed
    assert ctx.controller.close_game.call_count == int(closed and hwnd is not None)


@pytest.mark.parametrize('start_at', [None, '邮件'])
def test_sequence_notifies_only_after_all_accounts_finish(daily_context, task_factory, monkeypatch, start_at):
    from collections import deque
    from ok.core.events import communicate
    from src.desktop import bridge

    ctx, _ = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    task.config.update({'启用应用': ['咖啡店', '邮件'], '执行顺序': ['咖啡店', '邮件'], '启动游戏': False})
    if start_at:
        task.prepare_run('from', start_at)
    monkeypatch.setattr('src.tasks.daily_task.application_inputs', lambda _: nullcontext())
    client = object.__new__(bridge.Desktop)
    client._notifications = deque()
    client.status = Mock(return_value={})
    monkeypatch.setattr(bridge, 'display_logs', lambda _: [])

    def poll():
        return client.call({'action': 'status'}).get('notification')

    def run_accounts(app_id, instance_idx):
        app = queue(ctx)
        for _ in ctx.instance_list_in_od:
            app.switch_instance()
            for _ in range(1 if start_at else 2):
                assert app.run_app().status != STATUS_ALL_DONE
                assert task.completion_notice is None
                assert poll() is None
            assert app.run_app().status == STATUS_ALL_DONE
        assert task.queue_completed == task.queue_total == (2 if start_at else 4)
        assert app.finish().is_success
        return SimpleNamespace(finish_reason=RunFinishReason.COMPLETED)

    monkeypatch.setattr(ctx.run_context, 'run_application', run_accounts)
    with communicate.task_done.subscribed(client._task_done):
        task.run()
        assert poll() is None
        communicate.task_done.emit(task)
        assert poll() == '序列任务已完成'
        assert poll() is None


@pytest.mark.parametrize('reason', [RunFinishReason.COMPLETED, RunFinishReason.STOPPED, RunFinishReason.FAILED])
def test_from_here_is_one_run_only_on_every_account(daily_context, task_factory, monkeypatch, reason):
    ctx, factories = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    task.config.update({'启用应用': ['邮件', '咖啡店'], '执行顺序': ['咖啡店', '每日签到', '邮件'],
                        '关闭游戏': True, '启动游戏': False})
    monkeypatch.setattr('src.tasks.daily_task.application_inputs', lambda _: nullcontext())
    for idx in (1, 2):
        task._sync_group_config(idx)
    before = [ctx.run_context.get_group_app_ids(idx) for idx in (1, 2)]
    assert before == [[('coffee', True), ('email', True)]] * 2

    def run(app_id, instance_idx):
        assert app_id == 'one_dragon'
        app = queue(ctx)
        for _ in range(2):
            app.switch_instance()
            assert app._group_app_list() == [('email', True)]
            drain_account(app)
        return SimpleNamespace(finish_reason=reason)

    monkeypatch.setattr(ctx.run_context, 'run_application', run)
    task.prepare_run('from', '每日签到')
    with pytest.raises(RuntimeError, match='一条龙运行失败') if reason == RunFinishReason.FAILED else nullcontext():
        task.run()
    assert task.queue_total == 3
    assert task.queue_completed == 2 + (reason == RunFinishReason.COMPLETED)
    assert ctx.controller.close_game.call_count == int(reason == RunFinishReason.COMPLETED)
    assert factories['email'].create_application.return_value.execute.call_count == 2
    assert task.completion_notice == ('序列任务已完成' if reason == RunFinishReason.COMPLETED else None)
    factories['coffee'].create_application.return_value.execute.assert_not_called()
    assert ctx.run_context.daily_app_ids is None
    assert before == [ctx.run_context.get_group_app_ids(idx) for idx in (1, 2)]
    assert task.config['启用应用'] == ['邮件', '咖啡店']
    assert task.config['执行顺序'] == ['咖啡店', '每日签到', '邮件']
    monkeypatch.setattr(task, '_run_application', lambda: queue(ctx)._group_app_list())
    assert task.run() == before[0]


@pytest.mark.parametrize('reason', [RunFinishReason.COMPLETED, RunFinishReason.STOPPED, RunFinishReason.FAILED,
                                    RunFinishReason.NOT_STARTED])
def test_single_unchecked_daily_uses_current_account_without_closing(daily_context, task_factory, monkeypatch, reason):
    ctx, _ = daily_context
    ctx.current_instance_idx = 2
    task = task_factory(OneDragonDailyTask, ctx)
    task.config.update({'启用应用': [], '关闭游戏': True})
    monkeypatch.setattr('src.tasks.daily_task.application_inputs', lambda _: nullcontext())
    run = Mock(return_value=SimpleNamespace(finish_reason=reason))
    monkeypatch.setattr(ctx.run_context, 'run_application', run)
    task.prepare_run('single', '咖啡店')
    failure = reason in (RunFinishReason.FAILED, RunFinishReason.NOT_STARTED)
    with pytest.raises(RuntimeError, match='咖啡店') if failure else nullcontext():
        task.run()
    run.assert_called_once_with('coffee', instance_idx=2)
    assert task.completion_notice == ('任务已完成 · 咖啡店' if reason == RunFinishReason.COMPLETED else None)
    assert task.queue_total == 1 and task.queue_completed == int(reason == RunFinishReason.COMPLETED)
    ctx.controller.close_game.assert_not_called()
    assert task.config['启用应用'] == []
    with pytest.raises(ValueError, match='请先勾选'):
        task.prepare_run()


def test_removed_daily_items_stay_out_of_full_and_partial_runs(task_factory, daily_context):
    from src.desktop.forms import save
    ctx, _ = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    task.config.update({'启用应用': ['邮件', '兑换码', '咖啡店', '邮件'],
                        '执行顺序': ['兑换码', '邮件', '咖啡店', '已退役']})
    task.post_init()
    assert task.config['执行顺序'] == task.config['启用应用'] == ['邮件', '咖啡店']
    for invalid in [['邮件', '邮件'], ['启动游戏'], ['未知'], [{}]]:
        with pytest.raises(ValueError):
            save(task, task.config, {'已移除应用': invalid})
    save(task, task.config, {'已移除应用': ['咖啡店']})
    assert task.selected_names() == ['邮件']
    task._sync_group_config()
    assert ctx.run_context.get_group_app_ids(1) == [('email', True), ('coffee', False)]
    for mode, name in [('single', '咖啡店'), ('from', '咖啡店'), ('other', '邮件'), ('single', '关闭游戏'),
                       ('from', '录像店营业'), (None, '邮件')]:
        with pytest.raises(ValueError):
            task.prepare_run(mode, name)
    save(task, task.config, {'已移除应用': [], '启用应用': ['邮件']})
    assert task.selected_names('single', '咖啡店') == ['咖啡店']
    assert task.selected_names() == ['邮件']


def test_desktop_row_start_is_scoped_and_cleared_on_errors(daily_context, task_factory):
    from src.desktop.bridge import Desktop, DAILY
    ctx, _ = daily_context
    task = task_factory(OneDragonDailyTask, ctx)
    task.config['启用应用'] = ['邮件']
    bridge = object.__new__(Desktop)
    bridge.tasks = {DAILY: task}
    bridge.start = Mock(starting=False)
    bridge.executor = Mock(trigger_tasks=[])
    bridge.init = Mock(return_value={})
    bridge.notify = Mock()
    start = dict(action='start', id=DAILY, confirmed=True)
    msg = dict(start, mode='single', name='咖啡店')
    bridge.start.start.side_effect = RuntimeError('连接失败')
    with pytest.raises(RuntimeError):
        bridge.call(msg)
    assert task._pending_run is None
    bridge.start.start.side_effect = None
    bridge.call(msg)
    assert task._pending_run == ('single', ['咖啡店'])
    bridge._start_result(True, '启动失败')
    assert task._pending_run is None
    bridge.call(dict(start, mode='from', name='邮件'))
    assert task._pending_run == ('from', ['邮件'])
    task._enabled = True
    with pytest.raises(ValueError, match='排队'):
        bridge.call(msg)
    assert task._pending_run == ('from', ['邮件'])
    task.disable()
    assert task._pending_run is None
    bridge.call(start)
    assert task._pending_run is None
    with pytest.raises(ValueError, match='仅序列任务'):
        bridge.task_command(Mock(first_run_alert=None), 'start', True, mode='single', name='邮件')
