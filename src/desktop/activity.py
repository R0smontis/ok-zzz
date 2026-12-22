"""Read progress without starting a context or changing the running task."""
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


def record_changes(previous, name, state, info):
    """Only append new values. Node rounds are already logged by Operation."""
    old_state, old_info = previous or ('', {})
    if state != old_state and (state or old_state):
        append_runtime_log(f'{name} · {state or "已结束"}')
    for key, value in info.items():
        if old_info.get(key) == value or key in ('当前步骤', '步骤状态') or key.endswith('执行计划'):
            continue
        level = logging.ERROR if key == '失败画面' or value.startswith('失败') else logging.INFO
        append_runtime_log(f'{name} · {key} · {value}', level)
    return state, info


# Tasks whose persisted completion is daily. Weekly reward flags and redemption
# histories must never be cleared through this action.
RESETTABLE = frozenset({
    'daily_signin', 'coffee', 'email', 'city_fund', 'engagement_reward', 'random_play',
    'suibian_temple', 'lost_void', 'withered_domain', 'life_on_line', 'world_patrol', 'charge_plan',
})


def reset_today(context, app_id, tasks):
    """Reset only the active instance, with no automation or game input."""
    if app_id not in RESETTABLE:
        raise ValueError('该任务不支持重置今日状态')
    idx = context.current_instance_idx
    run = context.run_context
    record = run.get_run_record(app_id, instance_idx=idx)
    if record is None:
        raise ValueError('找不到当前账号的任务记录')
    if app_id == 'charge_plan':
        import json
        config = run.get_config(app_id, instance_idx=idx)
        mirrors = []
        for task in tasks:
            if getattr(task, 'app_id', None) != app_id or not task.config.get('plan_list'):
                continue
            plans = json.loads(task.config['plan_list'])
            for plan in plans:
                plan['run_times'] = 0
                if 'fallback_single_runs' in plan:
                    plan['fallback_single_runs'] = 0
            mirrors.append((task, json.dumps(plans, ensure_ascii=False)))
        config.reset_plan_times_for_run()
        for task, value in mirrors:
            task.config['plan_list'] = value
        # Preserve the energy reading when only resetting the run counter.
        record.update_status(record.STATUS_WAIT, only_status=True)
    else:
        if app_id in ('lost_void', 'withered_domain'):
            record.daily_run_times = 0
        record.reset_record()
