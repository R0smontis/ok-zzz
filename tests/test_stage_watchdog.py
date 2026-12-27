from types import SimpleNamespace
import threading
from concurrent.futures import ThreadPoolExecutor

from src.runtime.stage_watchdog import StageWatchdog


def setup_watch():
    now = [0.]
    config = {'启用': True, '阶段超时秒数': 30, '自动打包错误记录': False}
    reports = []
    watch = StageWatchdog(lambda: config, lambda *args: reports.append(args), clock=lambda: now[0])
    op = SimpleNamespace(op_name='迷失之地', _current_node=SimpleNamespace(cn='选择'),
                         ctx=SimpleNamespace(run_context=SimpleNamespace(is_context_pause=False, is_context_stop=False)))
    return watch, op, now, reports, config


def test_saved_settings_reload_and_invalid_timeout_recovers(tmp_path):
    import json
    from ok.util.config import Config
    from src.runtime.stage_watchdog import option
    path = tmp_path / (option.name + '.json')
    values = {'启用': True, '阶段超时秒数': 60, '自动打包错误记录': True}
    path.write_text(json.dumps(values), encoding='utf-8')
    loaded = Config(option.name, option.default_config, folder=str(tmp_path), validator=option.validator)
    assert dict(loaded) == values
    values['阶段超时秒数'] = 0
    path.write_text(json.dumps(values), encoding='utf-8')
    loaded = Config(option.name, option.default_config, folder=str(tmp_path), validator=option.validator)
    assert loaded['阶段超时秒数'] == 300
    assert loaded['自动打包错误记录'] is True


def test_stage_timeout_reports_once_and_new_stage_gets_new_deadline():
    watch, op, now, reports, _ = setup_watch()
    entry = watch.enter(op)
    watch.tick()
    now[0] = 30
    watch.tick()
    watch.tick()
    assert len(reports) == 1
    assert reports[0][1] == {'operation': '迷失之地', 'stage': '选择', 'elapsed_seconds': 30}
    op._current_node = SimpleNamespace(cn='战斗')
    watch.tick()
    now[0] = 59
    watch.tick()
    assert len(reports) == 1
    now[0] = 60
    watch.tick()
    assert len(reports) == 2
    watch.leave(entry)
    now[0] = 100
    watch.tick()
    assert len(reports) == 2


def test_nested_operation_pause_and_disabled_monitor_do_not_false_alarm():
    watch, op, now, reports, config = setup_watch()
    parent = watch.enter(op)
    watch.tick()
    child = watch.enter(op)
    watch.tick()
    now[0] = 29
    watch.leave(child)
    watch.tick()
    assert not reports
    op.ctx.run_context.is_context_pause = True
    now[0] = 100
    watch.tick()
    op.ctx.run_context.is_context_pause = False
    now[0] = 101
    watch.tick()
    assert not reports
    config['启用'] = False
    now[0] = 200
    watch.tick()
    assert not reports
    watch.leave(parent)


def test_blocked_operation_thread_still_reports_from_monitor():
    watch, op, now, reports, _ = setup_watch()
    entered, release = threading.Event(), threading.Event()
    def blocked():
        entry = watch.enter(op)
        entered.set()
        try:
            assert release.wait(5)
        finally:
            watch.leave(entry)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(blocked)
        try:
            assert entered.wait(5)
            watch.tick()
            now[0] = 31
            watch.tick()
            assert len(reports) == 1
        finally:
            release.set()
        future.result(timeout=5)


def test_step_counter_uses_compact_numeric_progress_and_keeps_timeout():
    watch, op, now, reports, _ = setup_watch()
    run = op.ctx.run_context
    watch.enter(op)
    op._debug_counter = ('路点', 7, 30)
    assert watch.current_step(run)['counter'] == dict(unit='路点', current=7, total=30)
    op._debug_counter = ('物资', 80, 80)
    assert watch.current_step(run)['counter'] == dict(unit='物资', current=80, total=80)
    for value in (None, 1, ('备注', 0, 4), ('队伍', True, 4), ('路点', 2, 1), ('指令', -1, 3)):
        op._debug_counter = value
        assert 'counter' not in watch.current_step(run)
    op._debug_counter = ('队伍', 0, 4)
    now[0] = 32
    assert watch.current_step(run)['counter'] == dict(unit='队伍', current=0, total=4)
    watch.tick()
    assert len(reports) == 1


def test_only_forward_patrol_instructions_with_valid_map_position_renew_the_deadline():
    watch, op, now, reports, _ = setup_watch()
    run = op.ctx.run_context
    op._current_node.cn = '运行指令'
    op._debug_counter = ('指令', 1, 12)
    op._debug_navigation = dict(mode='route', position=(100, 200), target=(103, 204))
    watch.enter(op)
    watch.tick()
    now[0] = 23
    op._debug_counter = ('指令', 3, 12)
    watch.tick()
    now[0] = 34
    assert watch.current_step(run)['stalled_seconds'] == 11
    for counter in [('指令', 2, 12), ('指令', 3, 12), ('指令', 4, 22), ('指令', True, 12)]:
        op._debug_counter = counter
        op._debug_navigation['position'] = (102, 203)
        watch.tick()
        assert not reports
    op._debug_counter = ('指令', 4, 12)
    op._debug_navigation = None
    now[0] = 53
    watch.tick()
    assert len(reports) == 1
    op._debug_navigation = dict(mode='detour', position=(100, 200), target=(103, 204))
    watch.tick()
    assert watch.current_step(run)['stalled_seconds'] == 0
    now[0] = 83
    watch.tick()
    assert len(reports) == 2


def test_only_decreasing_time_extends_stage_deadline():
    watch, op, now, reports, _ = setup_watch()
    run = op.ctx.run_context
    watch.enter(op)
    watch.tick()
    watch.countdown(op, 590)
    now[0] = 29
    watch.countdown(op, 563)
    now[0] = 45
    watch.countdown(op, 563)
    watch.countdown(op, 565)
    watch.tick()
    assert not reports
    assert watch.current_step(run)['countdown_seconds'] == 563
    assert watch.current_step(run)['stalled_seconds'] == 16
    assert watch.current_step(object()) is None
    now[0] = 59
    watch.tick()
    assert len(reports) == 1
    watch.countdown(op, 562)
    assert watch.current_step(run)['stalled_seconds'] == 0
    op._current_node_start_time = 123
    assert 'countdown_seconds' not in watch.current_step(run)


def test_patrol_coordinates_require_active_instruction_and_valid_map_pixels():
    watch, op, now, _, _ = setup_watch()
    watch.enter(op)
    run = op.ctx.run_context
    op._current_node.cn = '运行指令'
    op._debug_counter = ('指令', 7, 12)
    op._debug_navigation = dict(mode='detour', position=(100, 200), target=(103, 204), raw='private')
    assert watch.current_step(run)['navigation'] == dict(
        mode='detour', position=[100, 200], target=[103, 204], distance=5.)
    op._current_node.cn = '自动战斗'
    assert 'navigation' not in watch.current_step(run)
    op._current_node.cn = '运行指令'
    for value in ((True, 12), (3.5, 22), (999999, 0), (-1, 5), (2, 5, 6), '省略'):
        op._debug_navigation['position'] = value
        assert 'navigation' not in watch.current_step(run)


def test_child_operation_ignores_parent_countdown():
    watch, op, now, reports, _ = setup_watch()
    watch.enter(op)
    child = SimpleNamespace(ctx=op.ctx, op_name='选择目标', _current_node=SimpleNamespace(cn='中断'))
    watch.enter(child)
    watch.tick()
    now[0] = 10
    watch.countdown(op, 2)
    now[0] = 29
    watch.countdown(op, 1)
    now[0] = 30
    watch.tick()
    assert reports[0][1]['operation'] == '选择目标'


def test_pad_cooldown_freezes_deadline_preserves_countdown_and_reports_once():
    watch, op, now, reports, _ = setup_watch()
    op._current_node_start_time = op._current_node_entered_at = 1000.
    watch.enter(op)
    watch.countdown(op, 140)
    run = op.ctx.run_context
    for i in range(3):
        now[0] += 10
        op._gamepad_waiting = True
        watch.tick()
        now[0] += 17
        op._current_node_start_time += 17
        watch.tick()
        assert not reports
        op._gamepad_waiting = False
        status = watch.current_step(run)
        assert status['countdown_seconds'] == 140
        assert status['stalled_seconds'] == (i + 1) * 10
        watch.tick()
    assert len(reports) == 1 and reports[0][1]['elapsed_seconds'] == 30
    op._current_node_start_time += 8
    now[0] += 45
    watch.tick()
    assert len(reports) == 1
    op._current_node_start_time = op._current_node_entered_at = 1110.
    assert watch.current_step(run)['stalled_seconds'] == 0
    assert 'countdown_seconds' not in watch.current_step(run)
