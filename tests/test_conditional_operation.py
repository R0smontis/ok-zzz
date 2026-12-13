"""条件操作的离线时序测试，不创建游戏上下文或输入设备。"""
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from onedragon.base.conditional_operation import operation_executor, operator, state_record_service
from onedragon.base.conditional_operation.execution_info import ExecutionInfo
from onedragon.base.conditional_operation.loader import ConditionalOperatorLoader
from onedragon.base.conditional_operation.operation_executor import OperationExecutor
from onedragon.base.conditional_operation.scene import Scene
from onedragon.base.conditional_operation.state_cal_tree import construct_state_cal_tree
from onedragon.base.conditional_operation.state_record_service import StateRecordService
from onedragon.base.conditional_operation.state_recorder import StateRecord, StateRecorder
from onedragon.base.controller.input_guard import execution_input_guard


class Records(StateRecordService):
    def __init__(self):
        super().__init__()
        self.records = {}

    def get_state_recorder(self, state_name):
        if state_name not in self.records:
            self.records[state_name] = StateRecorder(state_name)
        return self.records[state_name]


class Pending:
    """手动推进线程池边界，Future 的完成和取消回调仍由标准库执行。"""
    def __init__(self):
        self.jobs = deque()
        self.submitted = Event()

    def submit(self, fn, *args):
        future = Future()
        self.jobs.append((future, fn, args))
        self.submitted.set()
        return future

    def step(self):
        future, fn, args = self.jobs.popleft()
        if future.set_running_or_notify_cancel():
            try:
                future.set_result(fn(*args))
            except Exception as exc:
                future.set_exception(exc)
        return future

    def drain(self):
        while self.jobs:
            self.step().result()


@pytest.fixture
def scheduled(monkeypatch):
    queue = Pending()
    monkeypatch.setattr(state_record_service, '_state_record_service_executor', queue)
    monkeypatch.setattr(operator, '_od_conditional_op_executor', queue)
    monkeypatch.setattr(operation_executor, '_od_op_runner_executor', queue)
    engine = operator.ConditionalOperator([], 'offline', [], [], Records())
    monkeypatch.setattr(engine, 'load', lambda: None)
    engine.init()
    assert engine.start_running_async()
    try:
        yield engine, queue
    finally:
        engine.dispose()


def add_scene(engine, name, action, priority, interval=0, interrupt=None):
    scene = Scene({'triggers': [name], 'priority': priority, 'interval': interval})
    scene.match_execution = lambda now: ExecutionInfo([action], interrupt)
    engine.trigger_2_scene[name] = scene


@pytest.mark.parametrize('stage', ['queued', 'filter', 'select', 'interrupt'])
def test_pre_restart_state_cannot_trigger_or_interrupt_new_run(scheduled, monkeypatch, stage):
    engine, queue = scheduled
    service = engine.state_record_service
    old = Mock(async_op=False)
    current = Mock(async_op=False)
    add_scene(engine, 'old', old, 9)
    add_scene(engine, 'current', current, 1, interrupt=Mock(in_time_range=Mock(return_value=True)))
    service.update_state(StateRecord('other' if stage == 'interrupt' else 'old', 1))

    def restart():
        engine.stop_running()
        assert engine.start_running_async()
        engine._trigger_scene('current')

    if stage == 'queued':
        restart()
    elif stage == 'filter':
        # 子类先过滤事件，再进入 ConditionalOperator.batch_update_states。
        original = engine.batch_update_states

        def filter_then_dispatch(records):
            restart()
            original(records)

        monkeypatch.setattr(engine, 'batch_update_states', filter_then_dispatch)
    else:
        original = service.get_state_recorder

        def restart_during_selection(name):
            restart()
            return original(name)

        monkeypatch.setattr(service, 'get_state_recorder', restart_during_selection)

    queue.drain()
    old.execute.assert_not_called()
    current.execute.assert_called_once()
    current.stop.assert_not_called()


def test_priority_only_blocks_while_running_and_cooldown_only_within_run(scheduled, monkeypatch):
    engine, queue = scheduled
    high, low = Mock(async_op=True), Mock(async_op=False)
    add_scene(engine, 'high', high, 100, interval=1.5)
    add_scene(engine, 'low', low, 1)
    monkeypatch.setattr(operator, 'time', Mock(time=lambda: 100.0))
    engine._trigger_scene('high')
    engine._trigger_scene('low')
    queue.drain()
    low.execute.assert_not_called()
    engine._trigger_scene('high')
    engine._trigger_scene('low')
    queue.drain()
    high.execute.assert_called_once()
    high.stop.assert_called_once()
    low.execute.assert_called_once()

    engine.stop_running()
    assert engine.start_running_async()
    engine.state_record_service.update_state(StateRecord('high', 100))
    queue.drain()
    assert high.execute.call_count == 2


@pytest.mark.parametrize('cancel', [False, True])
def test_failed_or_cancelled_task_yields_scheduler_slot(scheduled, cancel):
    engine, queue = scheduled
    failed = Mock(async_op=False)
    failed.execute.side_effect = RuntimeError('action failed')
    next_action = Mock(async_op=False)
    add_scene(engine, 'failed', failed, 9)
    add_scene(engine, 'next', next_action, 1)
    engine._trigger_scene('failed')
    if cancel:
        assert queue.jobs[0][0].cancel()
        queue.step()
    else:
        with pytest.raises(RuntimeError, match='action failed'):
            queue.step().result()
    assert engine.running_executor_cnt.get() == 0
    engine._trigger_scene('next')
    queue.drain()
    next_action.execute.assert_called_once()


def test_replaced_task_completion_cannot_unblock_normal_scene(scheduled):
    engine, queue = scheduled
    old, high = Mock(async_op=False), Mock(async_op=False)
    add_scene(engine, 'old', old, 1)
    add_scene(engine, 'high', high, 2)
    engine._trigger_scene('old')
    # 旧任务已执行完，在 Future 通知调度器之前，高优先级任务抢到锁。
    future, run, args = queue.jobs.popleft()
    result = run(*args)
    engine._trigger_scene('high')
    future.set_result(result)
    old.execute.assert_called_once()
    assert engine.running_executor_cnt.get() == 1
    queue.drain()
    high.execute.assert_called_once()
    assert engine.running_executor_cnt.get() == 0


@pytest.mark.parametrize('normal', [True, False])
def test_rejected_submission_does_not_latch_running_or_consume_cooldown(scheduled, monkeypatch, normal):
    engine, queue = scheduled
    action = Mock(async_op=False)
    add_scene(engine, 'event', action, 1, interval=60)
    if normal:
        engine.stop_running()
        engine.normal_scene = Scene({})
    with monkeypatch.context() as rejected:
        rejected.setattr(queue, 'submit', Mock(side_effect=RuntimeError('pool closed')))
        with pytest.raises(RuntimeError, match='pool closed'):
            if normal:
                engine.start_running_async()
            else:
                engine._trigger_scene('event')
    if normal:
        engine.normal_scene = None
        assert engine.start_running_async()
    engine._trigger_scene('event')
    queue.drain()
    action.execute.assert_called_once()


def test_failed_normal_loop_is_restartable_and_old_cancellation_is_ignored(scheduled):
    engine, queue = scheduled
    engine.stop_running()
    engine.normal_scene = Scene({'interval': 0})
    engine.normal_scene.match_execution = Mock(side_effect=ValueError('invalid state'))
    assert engine.start_running_async()
    with pytest.raises(ValueError, match='invalid state'):
        queue.step().result()
    assert not engine.is_running
    assert engine.start_running_async()
    engine.stop_running()
    engine.normal_scene = None
    assert engine.start_running_async()
    assert queue.jobs[0][0].cancel()
    assert engine.is_running


def test_stop_wakes_normal_cooldown_and_revokes_its_input_guard(scheduled, monkeypatch):
    engine, queue = scheduled
    engine.stop_running()
    engine.normal_scene = Scene({'interval': 60})
    waiting = Event()
    wait = engine._cooldown.wait

    def cooldown(timeout):
        waiting.set()
        return wait(min(timeout, 3))

    monkeypatch.setattr(engine._cooldown, 'wait', cooldown)
    monkeypatch.setattr(operator, 'time', Mock(time=lambda: 100.0))
    assert engine.start_running_async()
    guard = engine._make_input_guard()
    assert guard()
    engine.last_trigger_time[id(engine.normal_scene)] = 100
    with ThreadPoolExecutor(max_workers=1) as pool:
        loop = pool.submit(queue.step)
        try:
            assert waiting.wait(2)
            engine.stop_running()
            engine.normal_scene = None
            assert engine.start_running_async()
            assert not guard()
            loop.result(timeout=2).result()
            assert engine.is_running
        finally:
            engine.stop_running()


def test_duplicate_launch_does_not_share_the_same_action_chain(monkeypatch):
    queue = Pending()
    monkeypatch.setattr(operation_executor, '_od_op_runner_executor', queue)
    action = Mock(async_op=False)
    executor = OperationExecutor([action], 0)
    first = executor.run_async()
    with pytest.raises(RuntimeError):
        executor.run_async()
    queue.drain()
    assert first.result()
    action.execute.assert_called_once()


def test_stopped_worker_cannot_publish_or_resume_after_executor_restart(monkeypatch):
    queue = Pending()
    monkeypatch.setattr(operation_executor, '_od_op_runner_executor', queue)
    service = Records()
    held, tail = Mock(async_op=True), Mock(async_op=False)
    executor = OperationExecutor([held, tail], 0, input_guard=lambda: True)
    permissions = []
    published = Event()

    def interrupt():
        assert not executor.stop()
        executor.run_async()
        permissions.append(execution_input_guard.get()())
        service.update_state(StateRecord('late', 1))
        published.set()

    held.execute.side_effect = interrupt
    first = executor.run_async()
    queue.step()
    assert first.result() is False
    assert published.wait(2)
    assert permissions == [False]
    assert service.get_state_recorder('late').last_record_time == -1
    held.stop.assert_called_once()
    tail.execute.assert_not_called()
    held.execute.side_effect = None
    queue.drain()
    tail.execute.assert_called_once()
    assert executor.stop()


@pytest.mark.parametrize('stop', [True, False])
def test_interruption_does_not_release_or_execute_a_queued_press(monkeypatch, stop):
    tasks = Pending()
    monkeypatch.setattr(operation_executor, '_od_op_task_executor', tasks)
    press = Mock(async_op=True)
    allowed = Event()
    allowed.set()
    executor = OperationExecutor([press], 0, input_guard=allowed.is_set)
    future = executor.run_async()
    try:
        assert tasks.submitted.wait(2)
        if stop:
            executor.stop()
        else:
            allowed.clear()
        tasks.drain()
        assert future.result(timeout=2) is False
    finally:
        executor.stop()
    press.execute.assert_not_called()
    press.stop.assert_not_called()


def test_immediate_action_timeout_aborts_chain_and_releases_previous_hold(monkeypatch):
    def immediate(fn, *args):
        tasks = Pending()
        tasks.submit(fn, *args)
        return tasks.step()

    monkeypatch.setattr(operation_executor, '_od_op_task_executor', Mock(submit=immediate))
    held, failed, tail = Mock(async_op=True), Mock(async_op=True), Mock(async_op=False)
    failed.execute.side_effect = TimeoutError('operation timed out')
    failed.stop.side_effect = RuntimeError('cleanup failed')
    executor = OperationExecutor([held, failed, tail], 0)
    with pytest.raises(TimeoutError, match='operation timed out'):
        executor.run_async().result(timeout=2)
    assert executor.stop()
    held.stop.assert_called_once()
    failed.stop.assert_called_once()
    tail.execute.assert_not_called()


def test_condition_value_cleared_during_range_comparison():
    class ClearedDuringRead:
        last_record_time = 100

        @property
        def last_value(self):
            if self.last_record_time == 0:
                return None
            self.last_record_time = 0
            return 2

    record = ClearedDuringRead()
    condition = construct_state_cal_tree('[event, 0, 1]{1, 2}', lambda name: record)
    assert condition.in_time_range(100)
    assert not condition.in_time_range(100)


def test_reinit_replaces_templates_and_cached_states(monkeypatch):
    data = {'scenes': [{'triggers': ['old']}]}
    monkeypatch.setattr(ConditionalOperatorLoader, 'load_yaml_config', lambda *args: data)
    engine = operator.ConditionalOperator([], 'offline', [], [], Records())
    try:
        engine.init()
        assert engine.usage_states == {'old'}
        engine.dispose()
        assert not engine.start_running_async()
        data['scenes'] = [{'triggers': ['new']}]
        engine.init()
        assert engine.usage_states == {'new'}
        assert set(engine.trigger_2_scene) == {'new'}
    finally:
        engine.dispose()
