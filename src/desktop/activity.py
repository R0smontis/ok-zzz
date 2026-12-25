"""Desktop progress and explicit resets of local task records."""
import json
import logging

from src.runtime.logging_bridge import append_runtime_log


def _count(done, total):
    if total and total > 0 and done is not None:
        return dict(done=max(0, min(done, total)), total=total)
    return {}


def task_progress(task, context):
    """Return an indeterminate bar for open-ended tasks and branching operations."""
    if hasattr(task, 'queue_total'):
        return _count(task.queue_completed, task.queue_total)
    run = getattr(context, 'run_context', None)
    app = getattr(run, 'current_application', None)
    app_id = getattr(task, 'app_id', None)
    if not app_id or app is None or getattr(run, 'current_app_id', None) != app_id:
        return {}
    config = getattr(app, 'config', None)
    if app_id in ('charge_plan', 'notorious_hunt'):
        plans = tuple(getattr(config, 'plan_list', ()) or ())
        return _count(sum(min(p.run_times, p.plan_times) for p in plans),
                      sum(p.plan_times for p in plans))
    if app_id == 'bagel':
        target = getattr(config, 'target_profit', 0)
        if target > 0:
            return _count(getattr(app, 'earned_profit', 0), target)
        return _count(getattr(app, 'success_rounds', 0), getattr(config, 'max_success_rounds', 0))
    # A graph with a fork or a loop has no known step count. Count only a
    # single chain, once per successful node, regardless of wait/retry rounds.
    node = getattr(app, '_start_node', None)
    names = set()
    while node is not None:
        if node.cn in names:
            return {}
        names.add(node.cn)
        # The optional game-launch fallback and other failure paths aren't
        # planned steps. Don't infer a percentage for branching success paths.
        successors = {edge.node_to.cn: edge.node_to for edge in app._node_edges_map.get(node.cn, ())
                      if edge.success}
        if len(successors) > 1:
            return {}
        node = next(iter(successors.values()), None)
    completed = sum(bool(getattr(app.node_status.get(key), 'is_success', False)) for key in names)
    return _count(completed, len(names))


_LIVE_VALUES = frozenset(('助手状态', '截图样本', '已录制秒', '录制时长秒', '视频帧数', '事件记录', '用户输入记录'))


def live_status(output, name, active, info, record):
    """Only counters and current activity belong in the pinned status strip."""
    if record.get('state') in ('录制中', '已暂停', '保存中'):
        output['recording'] = {key: record[key] for key in
                               ('state', 'elapsed', 'duration', 'video_frames', 'images', 'events',
                                'user_inputs', 'dropped') if key in record}
        output['recording']['elapsed'] = int(record.get('elapsed', 0))
    if active and info.get('助手状态'):
        output.setdefault('assistants', {})[name] = info['助手状态']


def record_changes(previous, name, state, info):
    """Only append new values. Node rounds are already logged by Operation."""
    old_state, old_info = previous or ('', {})
    if state != old_state and (state or old_state):
        append_runtime_log(f'{name} · {state or "已结束"}')
    for key, value in info.items():
        if (old_info.get(key) == value or key in _LIVE_VALUES or key in ('当前步骤', '步骤状态')
                or key.endswith('执行计划') or (key == '错误' and value == '无')):
            continue
        failed = key in ('错误', '失败画面') or value.startswith(('失败', '初始化失败')) or value == '保存失败'
        level = logging.ERROR if failed else logging.INFO
        append_runtime_log(f'{name} · {key} · {value}', level)
    return state, info


# Only expose known record types. Ridu Weekly records a daily reward check.
# Shiyu node history is not a daily counter.
RESET_PERIODS = {
    **dict.fromkeys((
        'daily_signin', 'coffee', 'email', 'city_fund', 'engagement_reward', 'random_play',
        'suibian_temple', 'life_on_line', 'world_patrol', 'charge_plan', 'ridu_weekly',
        'drive_disc_dismantle',
    ), ('today',)),
    **dict.fromkeys(('notorious_hunt', 'intel_board'), ('week',)),
    **dict.fromkeys(('lost_void', 'withered_domain', 'bagel'), ('today', 'week')),
}
RESETTABLE = frozenset(key for key, periods in RESET_PERIODS.items() if 'today' in periods)


def _active_record(context, app_id, period):
    if not isinstance(app_id, str) or period not in RESET_PERIODS.get(app_id, ()):
        raise ValueError('该任务不支持重置今日状态' if period == 'today' else '该任务不支持重置本周状态')
    idx = context.current_instance_idx
    run = context.run_context
    if type(idx) is not int or idx < 1:
        raise ValueError('找不到当前账号的任务记录')
    if not run.is_context_stop:
        raise ValueError('请先停止任务和监控')
    record = run.get_run_record(app_id, instance_idx=idx)
    if (record is None or context.current_instance_idx != idx or vars(record).get('instance_idx', idx) != idx
            or vars(record).get('app_id', app_id) != app_id or getattr(record, '_load_failed', False) is True):
        raise ValueError('找不到当前账号的任务记录')
    return record, idx


def _reset_plans(context, app_id, idx, tasks):
    # Parse all desktop copies before changing the persisted plan or its record.
    mirrors = []
    for task in tasks:
        if getattr(task, 'app_id', None) != app_id or not task.config.get('plan_list'):
            continue
        try:
            plans = json.loads(task.config['plan_list'])
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError('计划列表格式错误') from exc
        if not isinstance(plans, list) or not all(isinstance(plan, dict) for plan in plans):
            raise ValueError('计划列表格式错误')
        for plan in plans:
            plan['run_times'] = 0
            if app_id == 'charge_plan' and 'fallback_single_runs' in plan:
                plan['fallback_single_runs'] = 0
        mirrors.append((task, json.dumps(plans, ensure_ascii=False)))
    config = context.run_context.get_config(app_id, instance_idx=idx)
    if config is None or getattr(config, '_load_failed', False) is True or context.current_instance_idx != idx:
        raise ValueError('找不到当前账号的任务记录')
    if app_id == 'charge_plan':
        config.reset_plan_times_for_run()
    elif any(plan.run_times for plan in config.plan_list):
        # NotoriousHuntConfig.reset_plans() only subtracts complete loops.
        for plan in config.plan_list:
            plan.run_times = 0
        config.save()
    for task, value in mirrors:
        task.config['plan_list'] = value


def reset_today(context, app_id, tasks):
    """Reset only the active instance's daily progress, retaining weekly flags."""
    record, idx = _active_record(context, app_id, 'today')
    if app_id == 'charge_plan':
        _reset_plans(context, app_id, idx, tasks)
        # Preserve the energy reading when only resetting the run counter.
        record.update_status(record.STATUS_WAIT, only_status=True)
        return
    if app_id in ('lost_void', 'withered_domain'):
        record.daily_run_times = 0
    elif app_id == 'bagel':
        today = record.get_current_dt()
        if record.auction_coin_claimed_dt == today:
            record.update('auction_coin_claimed_dt', '', save=record.dt != today)
        if record.dt != today:
            return
    record.reset_record()


def reset_week(context, app_id, tasks):
    """Reset local week counters only. A manual reset is not a day rollover."""
    record, idx = _active_record(context, app_id, 'week')
    if app_id == 'bagel':
        week = record.current_week()
        if week not in (record.auction_card_cap_week, record.auction_card_miss_week):
            return
        if record.auction_card_cap_week == week:
            record.update('auction_card_cap_week', '', False)
        if record.auction_card_miss_week == week:
            record.update('auction_card_miss_week', '', False)
            record.update('auction_card_miss_streak', 0, False)
        record.save()
        return
    if app_id == 'notorious_hunt':
        _reset_plans(context, app_id, idx, tasks)
    elif app_id in ('lost_void', 'withered_domain'):
        # Native reset_for_weekly() also erases today's runs. Stage just the
        # weekly fields and persist them together with STATUS_WAIT below.
        record.update('weekly_run_times', 0, False)
        record.update('period_reward_complete', False, False)
        flags = (('bounty_commission_complete', 'eval_point_complete', 'complete_task_force_with_up')
                 if app_id == 'lost_void' else ('no_eval_point',))
        for flag in flags:
            record.update(flag, False, False)
    record.reset_record()
