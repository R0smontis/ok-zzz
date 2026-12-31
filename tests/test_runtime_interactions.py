"""任务 UI 到运行逻辑的回归测试；所有输入均使用替身设备。"""
import copy
import gettext
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from ok import BaseTask, og
from src.tasks.auto_combat_task import AutoCombatTask, DodgeAssistantTriggerTask
from src.tasks.daily_task import OneDragonDailyTask


@pytest.fixture
def task_factory(monkeypatch):
    tasks = []
    executor = SimpleNamespace(
        scene=None, get_all_tasks=lambda: tasks,
        interaction=SimpleNamespace(on_run=Mock()),
        enqueue_onetime_task=Mock(), remove_onetime_task=Mock(), _wake_executor=Mock(),
        pause=Mock(), start=Mock(), is_executor_thread=lambda: False,
    )
    app = SimpleNamespace(tr=lambda text: text)
    monkeypatch.setattr(BaseTask, 'ensure_capture', lambda self: None)
    monkeypatch.setattr(BaseTask, 'log_info', Mock())
    monkeypatch.setattr(BaseTask, 'log_error', Mock())

    def create(cls, ctx=None):
        task = cls(executor=executor, app=app)
        task.config = copy.deepcopy(task.default_config)
        tasks.append(task)
        if ctx is not None:
            monkeypatch.setattr(og, 'my_app', SimpleNamespace(context=ctx))
        return task
    return create


def battle_context():
    battle = SimpleNamespace(auto_op=None, auto_ultimate_enabled=True,
                             last_check_end_result=None, stop_auto_battle=Mock(),
                             dodge_context=SimpleNamespace(event_listener=None),
                             init_battle_context=Mock(), clear_all_states=Mock(),
                             start_context_async=Mock(),
                             state_record_service=SimpleNamespace(update_state=Mock(), batch_update_states=Mock()),
                             is_normal_attack_btn_available=Mock(return_value=True),
                             match_boss_blocked_buttons=Mock(return_value=(False, False)))
    battle.start_actions = Mock()
    battle.stop_actions = Mock()
    def load(name, sub_dir):
        battle.auto_op = SimpleNamespace(name=name, sub_dir=sub_dir,
                                        start_running_async=battle.start_actions,
                                        stop_running=battle.stop_actions,
                                        _task_lock=threading.Lock(), _stop_running_task=Mock())
    def start(auto_ultimate_enabled=True):
        battle.auto_ultimate_enabled = auto_ultimate_enabled
    battle.init_auto_op = Mock(side_effect=load)
    battle.start_auto_battle = Mock(side_effect=start)
    battle.check_battle_state = Mock(return_value=False)
    controller = SimpleNamespace(init_game_win=Mock(return_value=True),
                                 normalize_frame=lambda frame: frame, battle_input_guard=None,
                                 background_mode=False, game_win=SimpleNamespace(
                                     get_hwnd=lambda: 101, is_win_valid=True, is_win_active=True),
                                 btn_controller=SimpleNamespace(reset=Mock()), is_moving=False)
    return SimpleNamespace(auto_battle_context=battle, controller=controller,
                           init_for_application=Mock())


def install_inline_enemy_scan(monkeypatch):
    from concurrent.futures import Future
    from src.tasks import auto_combat_task

    class InlineExecutor:
        def submit(self, function, *args):
            future = Future()
            future.set_result(function(*args))
            return future

    monkeypatch.setattr(auto_combat_task, '_enemy_scan_executor', InlineExecutor())


@pytest.fixture
def initialized_assistant(task_factory, monkeypatch):
    install_inline_enemy_scan(monkeypatch)
    from zzz_od.application.battle_assistant import battle_assistant_input_mode as input_mode
    from zzz_od.auto_battle import battle_presence
    monkeypatch.setattr(input_mode, 'apply_battle_assistant_input_mode', Mock(return_value=(True, 'ok')))
    presence = Mock(return_value=None)
    monkeypatch.setattr(battle_presence, 'detect_battle_presence', presence)
    frames = [np.zeros((1080, 1920, 3), np.uint8)]
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: frames[0]))
    created = []

    def create(cls=AutoCombatTask):
        ctx = battle_context()
        task = task_factory(cls, ctx)
        task.enable()
        task.run()
        task._next_enemy_scan = 0.0
        created.append(task)
        return task, ctx, frames, presence

    yield create
    for task in created:
        task.disable()


def test_idle_hud_prepares_detection_without_starting_actions(initialized_assistant):
    task, ctx, _, _ = initialized_assistant()
    for _ in range(4):
        task._last_frame_check = None
        task.run()
    assert task._engine_started and not task._actions_running
    assert not ctx.controller.battle_input_guard()
    ctx.auto_battle_context.start_actions.assert_not_called()
    assert ctx.auto_battle_context.check_battle_state.call_args.kwargs['passive']
    assert task.info['助手状态'] == '等待敌人'


def test_enemy_disappearance_releases_at_deadline(initialized_assistant, monkeypatch):
    import time
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    presence.return_value = '锁定敌人'
    task._last_frame_check = None
    task.run()
    old_guard = task._make_input_guard()
    assert old_guard() and task._actions_running
    assert task._input_until - time.monotonic() == pytest.approx(10, abs=0.1)
    checked = presence.call_count
    presence.return_value = None
    task._last_frame_check = None
    task.run()
    assert old_guard() and task._actions_running
    assert presence.call_count == checked
    ctx.auto_battle_context.stop_actions.assert_not_called()
    clock[0] = 1009.05
    task.run()
    assert old_guard() and presence.call_count == checked + 1
    clock[0] = 1010.
    task.run()
    assert not old_guard() and not task._actions_running
    ctx.auto_battle_context.stop_actions.assert_called_once()
    ctx.controller.btn_controller.reset.assert_called_once()
    # Models remain loaded; the next enemy starts a new, independently gated sequence.
    presence.return_value = '敌人血条'
    clock[0] += .201
    task._last_frame_check = None
    task.run()
    assert task._input_allowed() and not old_guard()
    assert ctx.auto_battle_context.start_actions.call_count == 2
    ctx.auto_battle_context.init_auto_op.assert_called_once()


def test_frozen_capture_stops_assistant_and_changed_frame_can_restart_it(initialized_assistant, monkeypatch):
    from ok.task.TaskExecutor import TaskExecutor
    from src.controls.capture_compat import install_executor_frozen_capture_guard
    from src.runtime import frozen_capture

    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.return_value = '敌人血条'
    task.run()
    old_guard = task._make_input_guard()
    assert old_guard() and task._actions_running

    executor = task.executor
    executor.trigger_tasks = [task]
    executor.method = SimpleNamespace(name='Windows Graphics Capture', close=Mock())
    ctx._auto_battle_context = ctx.auto_battle_context
    ctx.controller.cancel_inputs = Mock()
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(context=ctx, context_if_ready=lambda: ctx))
    clock = [100.0]
    monkeypatch.setattr(frozen_capture, 'time', SimpleNamespace(time=lambda: clock[0]))

    def base_next(executor, *args, **kwargs):
        executor._frame = frames[0]
        return frames[0]

    monkeypatch.setattr(TaskExecutor, 'next_frame', base_next)
    install_executor_frozen_capture_guard()
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: self.executor._frame))
    assert TaskExecutor.next_frame(executor) is frames[0]
    clock[0] = 116
    assert TaskExecutor.next_frame(executor) is None
    assert not old_guard() and not task._actions_running and not task._engine_started
    assert task.enabled
    ctx.controller.cancel_inputs.assert_called_once()

    clock[0] = 117
    assert TaskExecutor.next_frame(executor) is None
    frames[0] = np.full_like(frames[0], 81)
    clock[0] = 118
    assert TaskExecutor.next_frame(executor) is frames[0]
    task.run()
    assert task._input_allowed() and task._actions_running and not old_guard()
    assert ctx.auto_battle_context.start_actions.call_count == 2


def test_burst_rechecks_before_deadline_and_renews_current_executor(initialized_assistant, monkeypatch):
    import time
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()  # Control time deterministically in this test.
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    old_guard = task._make_input_guard()
    checked = presence.call_count
    assert task._input_until == 1010
    for timestamp in (1000.02, 1001, 1005, 1008.99):
        clock[0] = timestamp
        task.run()
        assert task._input_allowed()
    assert presence.call_count == checked
    assert task._input_until == 1010
    clock[0] = 1009.25
    task.run()
    assert presence.call_count == checked + 1
    assert task._input_until == 1019.25
    clock[0] = 1010
    task.run()
    assert task._input_allowed() and old_guard()
    ctx.auto_battle_context.start_actions.assert_called_once()
    ctx.auto_battle_context.stop_actions.assert_not_called()
    ctx.controller.btn_controller.reset.assert_not_called()


def test_combat_warning_does_not_shorten_or_extend_existing_burst(initialized_assistant, monkeypatch):
    import time
    task, _, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    presence.return_value = None
    clock[0] = 1009.0
    task._last_frame_check = None
    task.run()
    assert task._on_dodge_event('闪避识别-黄光', time.time())
    assert task._input_until == 1010.0
    assert task._input_allowed()


def test_combat_burst_watchdog_stops_without_waiting_for_next_enemy_scan(initialized_assistant):
    import time
    task, ctx, _, presence = initialized_assistant()
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    checked = presence.call_count
    task._input_until = time.monotonic() - 0.01
    deadline = time.monotonic() + 0.5
    while task._actions_running and time.monotonic() < deadline:
        threading.Event().wait(0.01)
    assert not task._actions_running and not task._input_allowed()
    assert presence.call_count == checked
    ctx.controller.btn_controller.reset.assert_called_once()


def test_capture_loss_releases_input_immediately(initialized_assistant):
    task, ctx, frames, presence = initialized_assistant()
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    frames[0] = None
    task.run()
    assert not task._input_allowed() and not task._actions_running
    ctx.controller.btn_controller.reset.assert_called_once()


def test_dodge_idle_and_stale_events_do_not_allow_input(initialized_assistant):
    import time
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    assert ctx.auto_battle_context.auto_op.event_only
    assert not task._input_allowed()
    now = time.time()
    assert not task._on_dodge_event(None, now)
    assert not task._on_dodge_event('闪避识别-红光', now - 1)
    assert not task._on_dodge_event('闪避识别-黄光', task._session_started - 0.01)
    ctx.auto_battle_context.state_record_service.update_state.assert_not_called()
    task.disable()
    assert not task._on_dodge_event('闪避识别-声音', time.time())
    assert ctx.controller.battle_input_guard is None


@pytest.mark.parametrize('event', ['闪避识别-红光', '闪避识别-黄光', '闪避识别-声音'])
def test_fresh_dodge_event_opens_bounded_response(initialized_assistant, event):
    import time
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    assert task._on_dodge_event(event, time.time())
    assert task._input_allowed()
    record = ctx.auto_battle_context.state_record_service.update_state.call_args.args[0]
    assert record.state_name == event
    # Expiration denies further presses, including already queued worker operations.
    guard = task._make_input_guard()
    task._input_until = time.monotonic() - 1
    assert not guard()
    task._suspend_actions()
    ctx.controller.btn_controller.reset.assert_called_once()


def test_yellow_assist_allows_only_normal_followup_after_parry(initialized_assistant, monkeypatch):
    import time
    task, _, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    assert task._on_dodge_event('闪避识别-黄光', time.time())
    now = task._counter_only_at + .08
    assert task._input_until - task._counter_only_at == pytest.approx(.45)
    monkeypatch.setattr(time, 'monotonic', lambda: now)
    task._last_frame_seen = now
    assert task._action_allowed('normal_attack')
    for action in ('switch_next', 'switch_prev', 'dodge', 'special_attack', 'ultimate'):
        assert not task._action_allowed(action)
    task._last_frame_seen = now - 1
    assert not task._action_allowed('normal_attack')
    task._suspend_actions()
    assert not task._counter_only_at


@pytest.mark.parametrize('event', ['闪避识别-红光', '闪避识别-声音'])
def test_dodge_followup_extension_is_not_applied_to_other_events(initialized_assistant, event):
    import time
    task, _, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    now = time.monotonic()
    assert task._on_dodge_event(event, time.time())
    assert task._input_until - now == pytest.approx(.8, abs=.05)
    assert not task._counter_only_at


def test_persistent_flash_is_one_event(initialized_assistant, monkeypatch):
    import time
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    assert task._on_dodge_event('闪避识别-红光', clock[0])
    for _ in range(40):
        clock[0] += 0.02
        assert not task._on_dodge_event('闪避识别-红光', clock[0])
    ctx.auto_battle_context.state_record_service.update_state.assert_called_once()
    assert not task._on_dodge_event(None, clock[0])
    clock[0] += 0.12
    assert task._on_dodge_event('闪避识别-红光', clock[0])


def test_warning_can_start_combat_without_visible_health_bar(initialized_assistant):
    import time
    task, ctx, _, _ = initialized_assistant()
    assert task._on_dodge_event('闪避识别-黄光', time.time())
    assert task._actions_running and task._input_allowed()
    ctx.auto_battle_context.start_actions.assert_called_once()


def test_watchdog_releases_held_input_when_frames_stop(initialized_assistant):
    import time
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    assert task._on_dodge_event('闪避识别-红光', time.time())
    task._last_frame_seen = time.monotonic() - 2
    deadline = time.monotonic() + 0.5
    while task._actions_running and time.monotonic() < deadline:
        threading.Event().wait(0.01)
    assert not task._actions_running
    ctx.controller.btn_controller.reset.assert_called_once()


def test_controller_guard_blocks_buttons_turn_and_stale_workers(monkeypatch):
    from zzz_od.controller.zzz_controller import ZzzController
    from zzz_od.controller.zzz_pc_controller import ZPcController
    from onedragon.base.controller.input_guard import execution_input_guard
    controller = ZzzController.__new__(ZzzController)
    allowed = [False]
    controller.battle_input_guard = lambda: allowed[0]
    controller.btn_controller = SimpleNamespace(release=Mock())
    taps, presses, turns = Mock(), Mock(), Mock()
    monkeypatch.setattr(ZPcController, 'btn_tap', taps)
    monkeypatch.setattr(ZPcController, 'btn_press', presses)
    monkeypatch.setattr(ZPcController, 'move_mouse_relative', turns)
    controller.btn_tap('attack')
    controller.btn_press('dodge', 0.2)
    controller.move_mouse_relative(100, 0)
    controller.btn_release('attack')
    taps.assert_not_called()
    presses.assert_not_called()
    turns.assert_not_called()
    controller.btn_controller.release.assert_called_once_with('attack')
    allowed[0] = True
    controller.btn_tap('attack')
    taps.assert_called_once_with('attack')
    token = execution_input_guard.set(lambda: False)
    try:
        # Even after a new session enables input, an old worker remains blocked.
        controller.btn_press('dodge')
        controller.move_mouse_relative(50, 0)
    finally:
        execution_input_guard.reset(token)
    presses.assert_not_called()
    turns.assert_not_called()


def test_real_dodge_template_is_idle_then_reacts_once(ctx, stubbed_controller, task_factory, monkeypatch):
    import time
    from zzz_od.application.battle_assistant import battle_assistant_input_mode as input_mode
    context, recorder = stubbed_controller
    battle = context.auto_battle_context
    monkeypatch.setattr(input_mode, 'apply_battle_assistant_input_mode', Mock(return_value=(True, 'ok')))
    monkeypatch.setattr(context, 'init_for_application', Mock())
    monkeypatch.setattr(context.controller, 'init_game_win', Mock(return_value=True))
    monkeypatch.setattr(context.controller, 'background_mode', False)
    monkeypatch.setattr(type(context.controller.game_win), 'get_hwnd', lambda self: 101)
    monkeypatch.setattr(type(context.controller.game_win), 'is_win_valid', property(lambda self: True))
    monkeypatch.setattr(type(context.controller.game_win), 'is_win_active', property(lambda self: True))
    monkeypatch.setattr(battle, 'start_context_async', Mock())
    monkeypatch.setattr(battle, 'is_normal_attack_btn_available', Mock(return_value=True))
    monkeypatch.setattr(battle, 'check_battle_state', Mock(return_value=True))
    classified = SimpleNamespace(class_idx=0)
    battle.init_auto_op('闪避', sub_dir='dodge')
    monkeypatch.setattr(battle.dodge_context._flash_model, 'run', Mock(return_value=classified))
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: np.zeros((1080, 1920, 3), np.uint8)))
    task = task_factory(DodgeAssistantTriggerTask, context)
    task.enable()
    try:
        task.run()
        # A real parsed DSL with real asynchronous dispatch, using a recording device.
        time.sleep(0.08)
        assert not battle.dodge_context.check_dodge_flash(task.frame, time.time())
        assert recorder.events == []
        time.sleep(0.03)
        classified.class_idx = 2
        assert battle.dodge_context.check_dodge_flash(task.frame, time.time())
        deadline = time.monotonic() + 0.15
        while not recorder.events and time.monotonic() < deadline:
            time.sleep(0.005)
        dodge = context.game_config.get_action_keys('keyboard')['dodge']
        assert ('tap', dodge) in recorder.events
        time.sleep(0.03)
        assert not battle.dodge_context.check_dodge_flash(task.frame, time.time())
        task._suspend_actions()
        task._last_frame_seen = time.monotonic()
        time.sleep(0.25)
        assert recorder.events == []
    finally:
        task.disable()


def test_old_executor_completion_cannot_change_new_session_count():
    from concurrent.futures import Future
    from onedragon.base.conditional_operation.operator import ConditionalOperator
    from onedragon.thread.atomic_int import AtomicInt
    op = ConditionalOperator.__new__(ConditionalOperator)
    op._task_lock = threading.Lock()
    op._run_generation = 5
    op.running_executor_cnt = AtomicInt()
    op.running_executor_cnt.set(1)
    finished = Future()
    finished.set_result(True)
    op._on_task_done(finished, generation=3)
    assert op.running_executor_cnt.get() == 1
    op._on_task_done(finished, generation=5)
    assert op.running_executor_cnt.get() == 0


@pytest.mark.parametrize('triggered', [False, True])
def test_fast_chain_release_completes_without_reentering_task_lock(monkeypatch, triggered):
    from concurrent.futures import Future
    from onedragon.base.conditional_operation import operator
    from onedragon.thread.atomic_int import AtomicInt
    from zzz_od.auto_battle.atomic_op.btn_chain_right import AtomicBtnChainRight

    op = operator.ConditionalOperator.__new__(operator.ConditionalOperator)
    op._task_lock = threading.Lock()
    op._run_generation = 1
    op.is_running = True
    op.last_trigger_time = {}
    op.running_executor_cnt = AtomicInt()
    op.running_executor = None
    op._emit_debug_decision = Mock()
    ctx = SimpleNamespace(chain_right=Mock())
    release = AtomicBtnChainRight(ctx, release=True)
    info = SimpleNamespace(op_list=[release], expr_display='连携技', priority=None)
    scene = SimpleNamespace(interval_seconds=0, priority=1, match_execution=Mock(return_value=info))
    op.normal_scene = scene
    op.trigger_2_scene = {'连携技': scene}

    class CompletedFuture(Future):
        def add_done_callback(self, callback):
            assert not op._task_lock.locked()
            super().add_done_callback(callback)

    def run_immediately(executor):
        future = CompletedFuture()
        executor.running = True
        future.set_result(executor._run())
        return future

    monkeypatch.setattr(operator.OperationExecutor, 'run_async', run_immediately)
    monkeypatch.setattr(operator, 'time', SimpleNamespace(
        time=lambda: 10.0, sleep=lambda _: setattr(op, 'is_running', False),
    ))
    if triggered:
        op._trigger_scene('连携技')
    else:
        op._normal_scene_loop(op._run_generation)
    ctx.chain_right.assert_called_once_with(False, None, True)
    assert op.running_executor_cnt.get() == 0


@pytest.fixture
def dialogue_task(task_factory, monkeypatch):
    from src.tasks.dialogue_task import AutoDialogueTriggerTask
    from zzz_od.application.commission_assistant.story_dialogue import StoryAction
    from onedragon.base.geometry.point import Point
    ctx = SimpleNamespace(init=Mock(), controller=SimpleNamespace(
        init_game_win=Mock(return_value=True), normalize_frame=lambda f: f, background_mode=False,
        game_win=SimpleNamespace(is_win_active=True, is_win_valid=True,
                                 get_hwnd=Mock(return_value=101)),
        click_dialogue_event=Mock(return_value=True)))
    task = task_factory(AutoDialogueTriggerTask, ctx)
    frame = [np.zeros((1080, 1920, 3), np.uint8)]
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: frame[0]))
    task.enable()
    task._story_ctx = ctx
    task._story = SimpleNamespace(detect=Mock(return_value=None), reset=Mock(),
                                   feedback=Mock(), status='等待对话')
    yield task, ctx, frame, StoryAction('skip', Point(1750, 70), '跳过剧情')
    task.disable()


@pytest.fixture
def combined_assistants(initialized_assistant, task_factory, monkeypatch):
    from src.tasks.dialogue_task import AutoDialogueTriggerTask
    from zzz_od.application.commission_assistant.story_dialogue import StoryAction
    from onedragon.base.geometry.point import Point

    battle, ctx, frames, presence = initialized_assistant()
    battle._watchdog_stop.set()
    ctx.init = Mock()
    ctx.controller.click_dialogue_event = Mock(return_value=True)
    ctx.controller.normalize_frame = Mock(side_effect=lambda frame: frame)
    action = StoryAction('advance', Point(959, 905), '继续对话')
    policies = Mock(side_effect=lambda _: SimpleNamespace(
        detect=Mock(return_value=action), reset=Mock(), feedback=Mock(), status='等待对话'))
    monkeypatch.setattr('src.tasks.dialogue_task.StoryDialogue', policies)
    dialogue = task_factory(AutoDialogueTriggerTask, ctx)
    dialogue.enable()
    yield battle, dialogue, ctx, frames, presence, policies, action
    dialogue.disable()


@pytest.mark.parametrize('phase', ['normal', 'animation', 'chain', 'recheck'])
def test_confirmed_combat_skips_story_capture_and_recognition(combined_assistants, monkeypatch, phase):
    battle, dialogue, ctx, frames, presence, policies, _ = combined_assistants
    # Merely enabling auto-combat without enemy evidence must leave dialogue working.
    dialogue.run()
    story = dialogue._story
    presence.return_value = '敌人血条'
    battle.run()
    if phase in ('animation', 'chain'):
        ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
        if phase == 'chain':
            from zzz_od.auto_battle import battle_presence
            monkeypatch.setattr(battle_presence, 'has_chain_timer', lambda _: True)
            monkeypatch.setattr(battle_presence, 'detect_chain_presence', lambda *a, **kw: '连携技')
        battle.run()
    elif phase == 'recheck':
        battle._suspend_actions(preserve_states=True)

    capture = Mock(return_value=frames[0])
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: capture()))
    ctx.controller.normalize_frame.reset_mock()
    assert not dialogue.should_trigger()
    dialogue.run()  # Also gate a task that was selected before combat started.
    capture.assert_not_called()
    ctx.controller.normalize_frame.assert_not_called()
    policies.assert_called_once()
    story.detect.assert_called_once()
    ctx.controller.click_dialogue_event.assert_called_once()
    assert dialogue._story is None


@pytest.mark.parametrize('exit_reason', ['no_enemy', 'disabled'])
def test_story_resumes_with_new_policy_after_combat_releases(combined_assistants, exit_reason):
    battle, dialogue, ctx, _, presence, policies, _ = combined_assistants
    dialogue.run()
    old_story = dialogue._story
    presence.return_value = '敌人血条'
    battle.run()
    dialogue.run()
    if exit_reason == 'disabled':
        battle.disable()
    else:
        battle._input_until = 0.
        presence.return_value = None
        battle.run()
    dialogue.run()
    assert dialogue._story is not old_story
    assert policies.call_count == 2
    old_story.detect.assert_called_once()
    assert ctx.controller.click_dialogue_event.call_count == 2


@pytest.mark.parametrize('stage', ['ocr', 'delivery'])
def test_combat_start_discards_in_flight_story_action(combined_assistants, monkeypatch, stage):
    import time
    import src.navigation.dialogue as adapter

    battle, dialogue, ctx, _, _, _, action = combined_assistants
    dialogue.run()
    story = dialogue._story
    ctx.controller.click_dialogue_event.reset_mock()

    def start_combat():
        assert battle._on_dodge_event('闪避识别-黄光', time.time())

    if stage == 'ocr':
        def detect(*args, **kwargs):
            start_combat()
            return action
        story.detect.side_effect = detect
    else:
        original = adapter.send_story_action
        def deliver(*args, **kwargs):
            start_combat()
            return original(*args, **kwargs)
        monkeypatch.setattr('src.tasks.dialogue_task.send_story_action', deliver)
    dialogue.run()
    ctx.controller.click_dialogue_event.assert_not_called()
    assert dialogue._story is None


def test_dialogue_trigger_only_acknowledges_delivered_input(dialogue_task):
    task, ctx, _, action = dialogue_task
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()
    task._story.detect.return_value = action
    task.run()
    call = ctx.controller.click_dialogue_event.call_args
    assert call.args == (action.point,) and call.kwargs['expected_hwnd'] == 101
    assert call.kwargs['input_allowed']()
    task._story.feedback.assert_called_once_with(action, True)
    ctx.controller.click_dialogue_event.return_value = False
    task.run()
    task._story.feedback.assert_called_with(action, False)
    task._story.detect.return_value = None
    task.run()
    assert ctx.controller.click_dialogue_event.call_count == 2
    assert task.info['助手状态'] == '等待对话'


def test_dialogue_trigger_discards_disabled_or_old_ocr_result(dialogue_task):
    task, ctx, _, action = dialogue_task
    def detect(*args, **kwargs):
        task.disable()
        task.enable()
        return action
    task._story.detect.side_effect = detect
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()


def test_dialogue_trigger_discards_slow_result(dialogue_task, monkeypatch):
    import time
    task, ctx, _, action = dialogue_task
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    def detect(*args, **kwargs):
        clock[0] += 0.6
        return action
    task._story.detect.side_effect = detect
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()
    assert '过期' in task.info['助手状态']


@pytest.mark.parametrize('change', ['selected_window', 'closed_window', 'controller'])
def test_dialogue_discards_result_when_input_target_changes(dialogue_task, change):
    task, ctx, _, action = dialogue_task
    original = ctx.controller

    def detect(*args, **kwargs):
        if change == 'selected_window':
            original.game_win.get_hwnd.return_value = 202
        elif change == 'closed_window':
            original.game_win.is_win_valid = False
        else:
            ctx.controller = copy.copy(original)
        return action

    task._story.detect.side_effect = detect
    task.run()
    original.click_dialogue_event.assert_not_called()


def test_dialogue_only_pad_connects_without_activating_game(dialogue_task, monkeypatch):
    task, ctx, _, action = dialogue_task
    monkeypatch.setattr('src.controls.interaction.background_mode_selected', lambda: True)
    task.config['对话仅用手柄'] = True
    ctx.init_controller = Mock(side_effect=lambda **_: setattr(ctx.controller, 'background_mode', True))
    task._story.detect.return_value = action
    monkeypatch.setattr('src.navigation.dialogue._story_button', lambda *_: 'start')
    send = Mock(return_value=True)
    monkeypatch.setattr('src.navigation.dialogue.pad', send)
    task.run()
    task.run()
    ctx.init_controller.assert_called_once_with(activate=False, sync_input=True)
    assert send.call_count == 2
    send.assert_called_with(ctx, 'start')
    ctx.controller.click_dialogue_event.assert_not_called()


def test_dialogue_only_pad_waits_for_background_and_throttles_connection_failure(dialogue_task, monkeypatch):
    task, ctx, _, action = dialogue_task
    task.config['对话仅用手柄'] = True
    task._story.detect.return_value = action
    ctx.init_controller = Mock(side_effect=RuntimeError('虚拟手柄不可用'))
    monkeypatch.setattr('src.controls.interaction.background_mode_selected', lambda: False)
    task.run()
    ctx.init_controller.assert_not_called()
    assert '后台模式' in task.info['助手状态']
    monkeypatch.setattr('src.controls.interaction.background_mode_selected', lambda: True)
    task.run()
    task.run()
    ctx.init_controller.assert_called_once_with(activate=False, sync_input=True)
    assert task.info['助手状态'] == '虚拟手柄不可用'
    task._story.detect.assert_not_called()
    ctx.controller.click_dialogue_event.assert_not_called()


def test_dialogue_only_pad_cancels_input_when_foreground_mode_selected_mid_ocr(dialogue_task, monkeypatch):
    task, ctx, _, action = dialogue_task
    task.config['对话仅用手柄'] = True
    ctx.controller.background_mode = True
    selected = [True]
    monkeypatch.setattr('src.controls.interaction.background_mode_selected', lambda: selected[0])

    def switch_mode(*_, **kwargs):
        selected[0] = False
        return action

    task._story.detect.side_effect = switch_mode
    send = Mock(return_value=True)
    monkeypatch.setattr('src.tasks.dialogue_task.send_story_action', send)
    task.run()
    send.assert_not_called()
    ctx.controller.click_dialogue_event.assert_not_called()


def test_dialogue_uses_mouse_even_with_background_selected_and_no_pad(dialogue_task, monkeypatch):
    import src.controls.interaction as interaction
    task, ctx, _, action = dialogue_task
    monkeypatch.setattr(interaction, 'background_mode_selected', lambda: True)
    ctx.init_controller = Mock(side_effect=RuntimeError('虚拟手柄不可用'))
    ctx.controller.game_win.is_win_active = False
    task._story.detect.return_value = action
    task.run()
    ctx.controller.click_dialogue_event.assert_called_once()
    ctx.init_controller.assert_not_called()


def test_dialogue_result_age_includes_frame_capture(dialogue_task, monkeypatch):
    import time
    task, ctx, frames, action = dialogue_task
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    def capture(self):
        clock[0] += 0.6
        return frames[0]
    monkeypatch.setattr(BaseTask, 'frame', property(capture))
    task._story.detect.return_value = action
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()


@pytest.mark.parametrize('reason', ['capture', 'other_task'])
def test_dialogue_trigger_never_clicks_without_usable_frame_or_task_ownership(dialogue_task, task_factory, reason):
    task, ctx, frames, action = dialogue_task
    task._story.detect.return_value = action
    if reason == 'capture':
        frames[0] = None
    else:
        other = task_factory(OneDragonDailyTask)
        other.running = True
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()
    task._story.detect.assert_not_called()


def test_dialogue_trigger_discards_result_after_settings_change_or_pause(dialogue_task):
    task, ctx, _, action = dialogue_task
    def settings_change(*args, **kwargs):
        task.config['对话选项'] = '第一个'
        return action
    task._story.detect.side_effect = settings_change
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()
    def pause(*args, **kwargs):
        task._on_executor_paused(True)
        return action
    task._story.detect.side_effect = pause
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()


@pytest.mark.parametrize('key, value', [('识别间隔秒', 0), ('识别间隔秒', 'bad'),
                                     ('对话点击间隔秒', float('nan')), ('对话点击间隔秒', 4)])
def test_dialogue_trigger_rejects_invalid_intervals(dialogue_task, key, value):
    task, _, _, _ = dialogue_task
    assert task.validate_config(key, value)


def test_combined_story_setting_migrates_without_losing_other_options(dialogue_task):
    task, _, _, _ = dialogue_task
    task.config.update({'剧情模式': '跳过剧情 + 自动点击', '对话选项': '第一个', '对话点击间隔秒': .8})
    task.enable()
    assert task.config['剧情模式'] == '跳过剧情'
    assert task.config['对话选项'] == '第一个'
    assert task.config['对话点击间隔秒'] == .8


@pytest.mark.parametrize('blocked', ['paused', 'debug_control'])
def test_dialogue_stops_before_input_on_pause_or_manual_control(dialogue_task, blocked):
    from onedragon.base.controller.input_guard import debug_control_owned
    task, ctx, _, action = dialogue_task
    task._story.detect.return_value = action
    if blocked == 'paused':
        task.executor.paused = True
    else:
        debug_control_owned.set()
    try:
        task.run()
        ctx.controller.click_dialogue_event.assert_not_called()
    finally:
        debug_control_owned.clear()


def test_dialogue_rechecks_window_immediately_before_delivery(dialogue_task, monkeypatch):
    import src.navigation.dialogue as module
    task, ctx, _, action = dialogue_task
    task._story.detect.return_value = action
    original = module.send_story_action

    def change_window(*args, **kwargs):
        ctx.controller.game_win.get_hwnd.return_value = 202
        return original(*args, **kwargs)

    monkeypatch.setattr('src.tasks.dialogue_task.send_story_action', change_window)
    task.run()
    ctx.controller.click_dialogue_event.assert_not_called()


@pytest.mark.parametrize('entry', ['trigger', 'commission'])
@pytest.mark.parametrize('background', [True, False])
def test_story_entries_keep_advancing_visible_dialogue_without_signature_lock(dialogue_task, monkeypatch, entry, background):
    import time
    from onedragon.base.geometry.point import Point
    from onedragon.base.geometry.rectangle import Rect
    from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum
    from zzz_od.application.commission_assistant.commission_assistant_app import CommissionAssistantApp
    from zzz_od.application.commission_assistant.story_dialogue import StoryDialogue
    from pathlib import Path
    import yaml

    task, context, frames, _ = dialogue_task
    data = yaml.safe_load((Path(__file__).resolve().parents[1] /
                           'assets/game_data/screen_info/commission_assistant.yml').read_text(encoding='utf-8'))
    areas = {item['area_name']: SimpleNamespace(rect=Rect(*item['pc_rect'])) for item in data['area_list']}
    rows = [SimpleNamespace(data='妮可', center=Point(960, 800)),
            SimpleNamespace(data='你好，绳匠。', center=Point(960, 900))]
    context.screen_loader = SimpleNamespace(get_area=lambda screen, name: areas[name])
    context.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect, **_: [
        row for row in rows if rect.x1 <= row.center.x < rect.x2 and rect.y1 <= row.center.y < rect.y2])
    context.controller.is_background_input = background
    context.controller.background_mode = background
    context.controller.game_win.is_win_active = False
    monkeypatch.setattr(StoryDialogue, '_found', lambda *args: False)
    clock = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    policy = StoryDialogue(context)
    if entry == 'trigger':
        task._story = policy
        run = task.run
    else:
        app = CommissionAssistantApp.__new__(CommissionAssistantApp)
        app.ctx = context
        app.run_mode = 0
        app.config = SimpleNamespace(story_mode='跳过剧情', dialog_option='最后一个',
                                     dialog_click_interval=.5, sleep_after_empty_screen=.5)
        app._story = policy
        app._story_settings = None
        app.last_screenshot = frames[0]
        app.last_screenshot_time = time.time()
        context.run_context = SimpleNamespace(is_context_running=True)
        app.check_knock_knock = lambda: OperationRoundResult(OperationRoundResultEnum.RETRY)
        app.check_fishing = lambda: None
        app._after_round_wait = lambda **_: None
        run = app.story_mode
    for _ in range(4):
        run()
        clock[0] += .6
    assert context.controller.click_dialogue_event.call_count == 4
    rows.clear()
    frames[0][:] = (30, 120, 210)  # No dialogue and no black transition: stop, never blind-click world art.
    run()
    assert context.controller.click_dialogue_event.call_count == 4


def test_daily_selection_names_and_single_save(task_factory, tmp_path, monkeypatch):
    from onedragon.base.operation.application.application_group_config import ApplicationGroupConfig
    from onedragon.utils import os_utils
    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', lambda *parts: str(tmp_path))
    group = ApplicationGroupConfig(0, 'one_dragon')
    group.update_full_app_list(['email', 'coffee', 'charge_plan'])
    real_save = group.save
    group.save = Mock(wraps=real_save)
    ctx = SimpleNamespace(current_instance_idx=0, run_context=SimpleNamespace(
        get_group_config=lambda **_: group,
        get_group_app_ids=lambda **_: [(item.app_id, item.enabled) for item in group.app_list]))
    task = task_factory(OneDragonDailyTask, ctx)
    task.config['启用应用'] = ['邮件', '体力刷本']
    task._sync_group_config()
    assert {item.app_id for item in group.app_list if item.enabled} == {'email', 'charge_plan'}
    assert group.save.call_count == 1
    reloaded = ApplicationGroupConfig(0, 'one_dragon')
    assert {item.app_id for item in reloaded._all_apps if item.enabled} == {'email', 'charge_plan'}


def test_trigger_enable_defers_loading_and_is_exclusive(task_factory):
    ctx = battle_context()
    combat = task_factory(AutoCombatTask, ctx)
    dodge = task_factory(DodgeAssistantTriggerTask)
    combat.enable()
    ctx.init_for_application.assert_not_called()
    dodge.enable()
    assert dodge.enabled and not combat.enabled
    assert combat.config['_enabled'] is False
    combat.executor.interaction.on_run.assert_not_called()


def test_focus_loss_blocks_queued_input_and_releases_held_keys(initialized_assistant):
    import time
    task, ctx, _, presence = initialized_assistant()
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    assert task._input_allowed()
    old_guard = task._make_input_guard()
    ctx.controller.game_win.is_win_active = False
    assert not old_guard()
    assert not task._on_dodge_event('闪避识别-红光', time.time())
    task.run()
    assert not task._actions_running
    ctx.controller.btn_controller.reset.assert_called_once()
    assert '前台' in task.info['助手状态']
    ctx.controller.game_win.is_win_active = True
    task._last_frame_check = None
    task.run()
    assert task._input_allowed() and not old_guard()


def test_background_gamepad_keeps_detection_without_foreground(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    ctx.controller.background_mode = True
    ctx.controller.game_win.is_win_active = False
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    assert task._actions_running and task._input_allowed()
    ctx.controller.game_win.get_hwnd = lambda: 202
    assert not task._input_allowed()  # A queued old frame cannot control a new window.


def test_dialogue_enable_never_activates_game(dialogue_task):
    task, _, _, _ = dialogue_task
    task.executor.interaction.on_run.assert_not_called()


def test_combat_options_restart_and_stop_on_end(task_factory, monkeypatch):
    install_inline_enemy_scan(monkeypatch)
    from zzz_od.auto_battle import battle_presence
    monkeypatch.setattr(battle_presence, 'detect_battle_presence', Mock(return_value='敌人血条'))
    from zzz_od.application.battle_assistant import battle_assistant_input_mode as input_mode
    monkeypatch.setattr(input_mode, 'apply_battle_assistant_input_mode',
                        Mock(return_value=(True, 'ok')))
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: np.zeros((4, 4, 3), np.uint8)))
    ctx = battle_context()
    task = task_factory(AutoCombatTask, ctx)
    task.enable()
    task.config['自动终结技'] = False
    task.run()
    assert ctx.auto_battle_context.auto_ultimate_enabled is False
    task.config['战斗配置'] = '专属配队-艾莲'
    task.run()
    assert ctx.auto_battle_context.start_actions.call_count == 2
    ctx.auto_battle_context.stop_auto_battle.assert_called_once()
    task.config['战斗结束停止'] = True
    task._last_frame_check = None
    ctx.auto_battle_context.last_check_end_result = '普通战斗-完成'
    battle_presence.detect_battle_presence.return_value = None
    task.run()
    assert not task.enabled
    assert ctx.auto_battle_context.check_battle_state.call_args.kwargs['check_battle_end_normal_result']
    task.run()
    assert ctx.auto_battle_context.start_actions.call_count == 2


def test_trigger_does_not_stop_another_apps_operator(task_factory):
    ctx = battle_context()
    task = task_factory(AutoCombatTask, ctx)
    old_op = SimpleNamespace(stop_running=Mock())
    task._engine_op = old_op
    ctx.auto_battle_context.auto_op = object()
    task._stop_engine()
    ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    old_op.stop_running.assert_called_once()
    assert old_op.execution_allowed is None


def test_cancel_during_engine_loading_never_starts_input(task_factory, monkeypatch):
    from zzz_od.application.battle_assistant import battle_assistant_input_mode as input_mode
    monkeypatch.setattr(input_mode, 'apply_battle_assistant_input_mode',
                        Mock(return_value=(True, 'ok')))
    ctx = battle_context()
    task = task_factory(AutoCombatTask, ctx)
    task.enable()
    ctx.auto_battle_context.init_auto_op.side_effect = lambda *args, **kwargs: task.disable()
    assert not task._start_engine('全配队通用')
    ctx.auto_battle_context.start_auto_battle.assert_not_called()


def test_global_pause_stops_battle_and_leaves_enabled(task_factory):
    ctx = battle_context()
    task = task_factory(AutoCombatTask, ctx)
    task._engine_op = ctx.auto_battle_context.auto_op = SimpleNamespace()
    task.enable()
    task._on_executor_paused(True)
    ctx.auto_battle_context.stop_auto_battle.assert_called_once()
    assert task.enabled and not task._engine_started


@pytest.mark.parametrize('interval', [0, -0.1, 2, float('nan'), float('inf'), 'bad'])
def test_invalid_interval_returns_ui_error(task_factory, interval):
    task = task_factory(DodgeAssistantTriggerTask)
    valid, message = task.validate('截图间隔秒', interval)
    assert not valid and message


@pytest.mark.parametrize('task_cls', [AutoCombatTask, DodgeAssistantTriggerTask])
def test_assistants_use_separate_combat_frame_rate_with_a_user_interval_floor(task_factory, monkeypatch, task_cls):
    manager = SimpleNamespace(get_config=lambda _: {'识别帧率上限': 30, '战斗识别帧率上限': 50})
    monkeypatch.setattr(og, 'global_config', manager, raising=False)
    task = task_factory(task_cls)
    task._enabled = True
    task.should_trigger()
    assert task.trigger_interval == pytest.approx(1 / 30)

    task._input_phase = 'normal'
    task.should_trigger()
    assert task.trigger_interval == pytest.approx(1 / 50)

    task.config['截图间隔秒'] = .04
    task.should_trigger()
    assert task.trigger_interval == pytest.approx(.04)


def test_dodge_interval_throttles(task_factory, monkeypatch):
    import ok.task.task as framework
    task = task_factory(DodgeAssistantTriggerTask)
    task._enabled = True
    task.config['截图间隔秒'] = 0.2
    monkeypatch.setattr(framework.time, 'time', lambda: 10)
    assert task.should_trigger()
    assert not task.should_trigger()
    assert task.trigger_interval == 0.2


def test_app_json_invalid_input_leaves_config_intact(task_factory):
    from src.tasks.app_tasks import App_SuibianTemple
    from onedragon.base.config.yaml_operator import YamlOperator
    cfg = YamlOperator()
    cfg.data = {'old': True}
    cfg.save = Mock()
    ctx = SimpleNamespace(current_instance_idx=0,
                          run_context=SimpleNamespace(get_config=lambda *args, **kwargs: cfg))
    task = task_factory(App_SuibianTemple, ctx)
    task.config['pawnshop_crest_priority'] = 'invalid'
    with pytest.raises(ValueError, match='JSON'):
        task.apply_options()
    assert cfg.data == {'old': True}
    cfg.save.assert_not_called()
    # 编辑器允许临时不完整的草稿，运行前再拒绝错误，避免每次按键弹窗。
    assert task.validate('pawnshop_crest_priority', 'invalid')[0] is True
    with pytest.raises(ValueError, match='数组'):
        task._parse_option('pawnshop_crest_priority', '{}')


def test_unparsable_config_is_never_overwritten(tmp_path):
    from onedragon.base.config.yaml_operator import YamlOperator
    path = tmp_path / 'cfg.yml'
    path.write_text('key: [1, 2\n', encoding='utf-8')  # 手工编辑损坏的 YAML
    cfg = YamlOperator(str(path))
    cfg.update('key', 'value')
    assert path.read_text(encoding='utf-8') == 'key: [1, 2\n'


def test_config_atomic_write_falls_back_when_replace_is_blocked(tmp_path, monkeypatch):
    import onedragon.base.config.yaml_operator as module
    path = tmp_path / 'cfg.yml'
    cfg = module.YamlOperator(str(path))
    monkeypatch.setattr(module.os, 'replace', Mock(side_effect=OSError('文件被占用')))
    cfg.update('key', 'value')
    assert cfg.get('key') == 'value'
    assert 'key: value' in path.read_text(encoding='utf-8')
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.parametrize('failure', ['fsync', 'replace'])
def test_failed_config_save_preserves_existing_data_and_allows_retry(tmp_path, monkeypatch, failure):
    import onedragon.base.config.yaml_operator as module
    path = tmp_path / 'plan.yml'
    path.write_bytes(b'count: 2\n')
    config = module.YamlOperator(str(path))
    with monkeypatch.context() as patch:
        patch.setattr(module.os, failure, Mock(side_effect=OSError('写入失败')))
        with pytest.raises(OSError, match='写入失败'):
            config.update('count', 3)
    assert path.read_bytes() == b'count: 2\n'
    assert not list(tmp_path.glob('*.tmp'))
    config.update('count', 3)
    assert module.YamlOperator(str(path)).get('count') == 3


def test_config_cache_detects_replaced_file_with_identical_timestamp_and_size(tmp_path):
    import os
    from onedragon.base.config.yaml_operator import YamlOperator
    path = tmp_path / 'cfg.yml'
    path.write_bytes(b'count: 2\n')
    assert YamlOperator(str(path)).get('count') == 2
    previous = path.stat()
    replacement = tmp_path / 'new.yml'
    replacement.write_bytes(b'count: 3\n')
    os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    replacement.replace(path)
    assert YamlOperator(str(path)).get('count') == 3


def test_in_place_dict_update_survives_reloading_configuration(tmp_path):
    from onedragon.base.config.yaml_operator import YamlOperator
    path = str(tmp_path / 'cfg.yml')
    config = YamlOperator(path)
    config.update('settings', {'enabled': False})
    settings = config.get('settings')
    settings['enabled'] = True
    config.update('settings', settings)
    assert YamlOperator(path).get('settings') == {'enabled': True}


def test_app_options_commit_once(task_factory):
    from src.tasks.app_tasks import App_CommissionAssistant
    from onedragon.base.config.yaml_operator import YamlOperator
    cfg = YamlOperator()
    cfg.save = Mock()
    ctx = SimpleNamespace(current_instance_idx=0,
                          run_context=SimpleNamespace(get_config=lambda *args, **kwargs: cfg))
    task = task_factory(App_CommissionAssistant, ctx)
    task.apply_options()
    cfg.save.assert_called_once()
    assert cfg.get('dialog_click_interval') == task.config['dialog_click_interval']


def test_generated_json_defaults_are_valid(task_factory):
    import src.tasks.app_tasks as app_tasks
    from zzz_od.application.app_options_data import APP_OPTIONS
    for metadata in APP_OPTIONS:
        if not any(option['type'] == 'json' for option in metadata.get('options', [])):
            continue
        cls = next(cls for cls in vars(app_tasks).values()
                   if isinstance(cls, type) and getattr(cls, 'app_id', None) == metadata['app_id'])
        task = task_factory(cls)
        for option in metadata['options']:
            parsed = task._parse_option(option['key'], task.config[option['key']])
            if option['type'] == 'json':
                assert isinstance(parsed, (dict, list))


def test_audio_template_initialization_does_not_queue_duplicates(monkeypatch):
    from concurrent.futures import Future
    from zzz_od.auto_battle import auto_battle_dodge_context as module
    context = module.AutoBattleDodgeContext.__new__(module.AutoBattleDodgeContext)
    context._audio_template = None
    context._audio_template_lock = threading.Lock()
    context._audio_template_future = None
    submit = Mock(return_value=Future())
    monkeypatch.setattr(module._dodge_check_executor, 'submit', submit)
    context.init_battle_dodge_context()
    context.init_battle_dodge_context()
    assert submit.call_count == 1


def test_only_one_shot_apps_offer_after_done_actions(task_factory):
    from src.desktop.forms import fields
    from src.tasks.app_tasks import App_IntelBoard
    from src.tasks.diagnostic_task import DiagnosticRecordingTask
    from src.tasks.dialogue_task import AutoDialogueTriggerTask

    for cls in (AutoCombatTask, DodgeAssistantTriggerTask, AutoDialogueTriggerTask, DiagnosticRecordingTask):
        task = task_factory(cls)
        task.config.update({'结束后': '关机', '关机延迟秒': 45})
        keys = {field['key'] for field in fields(task, task.config)}
        assert keys and keys.isdisjoint({'结束后', '关机延迟秒'}), cls
        assert task.config['结束后'] == '关机' and task.config['关机延迟秒'] == 45

    task = task_factory(App_IntelBoard)
    options = {field['key']: field for field in fields(task, task.config)}
    assert '关机延迟秒' in options
    assert options['结束后']['conditions'] == [{'value': '关机', 'keys': ['关机延迟秒']}]


def test_option_labels_and_dynamic_dropdown(task_factory):
    from src.tasks.app_tasks import App_IntelBoard
    from src.tasks.app_option_ui import OPTION_LABELS
    from zzz_od.application.app_options_data import APP_OPTIONS
    keys = {o['key'] for app in APP_OPTIONS for o in app.get('options', [])}
    assert keys <= OPTION_LABELS.keys()
    translations = gettext.translation('ok', 'i18n', languages=['zh_CN'])
    assert all(translations.gettext(key) == OPTION_LABELS[key] for key in keys)
    task = task_factory(App_IntelBoard)
    task.post_init()
    assert '专属配队-艾莲' in task.config_type['auto_battle_config']['options']
    assert task.config_type['结束后']['sub_configs'] == {'关机': ['关机延迟秒']}


@pytest.mark.parametrize('shape', [(720, 1280), (1080, 1920), (1440, 2560)])
def test_injected_frame_uses_standard_coordinates(shape):
    from zzz_od.controller.zzz_controller import ZzzController
    controller = ZzzController.__new__(ZzzController)
    controller.standard_width, controller.standard_height = 1920, 1080
    frame = np.zeros((*shape, 3), np.uint8)
    frame[:] = (10, 40, 230)  # BGR red from ok-script.
    controller.frame_provider = lambda: (123, frame)
    timestamp, normalized = controller.screenshot()
    assert timestamp == 123 and normalized.shape == (1080, 1920, 3)
    assert tuple(normalized[200, 200]) == (230, 40, 10)
    assert tuple(frame[0, 0]) == (10, 40, 230)  # Source remains BGR.


def test_injected_frame_is_uid_masked_like_the_captured_path():
    from zzz_od.controller.zzz_controller import ZzzController
    controller = ZzzController.__new__(ZzzController)
    controller.standard_width, controller.standard_height = 1920, 1080
    frame = np.full((1080, 1920, 3), 255, np.uint8)
    controller.frame_provider = lambda: (123, frame)
    _, masked = controller.screenshot()
    assert tuple(masked[1070, 1850]) == (114, 114, 114)  # UID 区域涂黑
    assert tuple(masked[200, 200]) == (255, 255, 255)  # 其余画面不受影响
    assert tuple(frame[1070, 1850]) == (255, 255, 255)  # 原始帧不被修改


def test_empty_selected_frame_stops_input_and_independent_skips_provider(monkeypatch):
    from zzz_od.controller.zzz_controller import ZzzController, ZPcController
    controller = ZzzController.__new__(ZzzController)
    controller.standard_width, controller.standard_height = 1920, 1080
    controller.frame_provider = Mock(return_value=(0, None))
    controller.cancel_inputs = Mock()
    fallback = Mock(return_value=(1, 'fallback'))
    monkeypatch.setattr(ZPcController, 'screenshot', fallback)
    with pytest.raises(RuntimeError, match='截图不可用'):
        controller.screenshot()
    controller.cancel_inputs.assert_called_once()
    fallback.assert_not_called()
    controller.screenshot(independent=True)
    assert controller.frame_provider.call_count == 1
    assert fallback.call_args.kwargs['independent']


def test_selected_capture_error_never_falls_back_to_desktop(monkeypatch):
    from zzz_od.controller.zzz_controller import ZzzController, ZPcController
    controller = ZzzController.__new__(ZzzController)
    controller.frame_provider = Mock(side_effect=RuntimeError('连续12秒无法取得游戏画面'))
    fallback = Mock()
    monkeypatch.setattr(ZPcController, 'screenshot', fallback)
    with pytest.raises(RuntimeError, match='连续12秒'):
        controller.screenshot()
    fallback.assert_not_called()


@pytest.mark.parametrize('key', ['w', 'mouse_left'])
def test_reset_interrupts_timed_hold(monkeypatch, key):
    from onedragon.base.controller.pc_button import keyboard_mouse_controller as module
    keyboard, mouse = Mock(), Mock()
    monkeypatch.setattr(module.keyboard, 'Controller', lambda: keyboard)
    monkeypatch.setattr(module.mouse, 'Controller', lambda: mouse)
    controller = module.KeyboardMouseController()
    pressed = threading.Event()
    device = mouse if key.startswith('mouse_') else keyboard
    device.press.side_effect = lambda real_key: pressed.set()
    thread = threading.Thread(target=controller.press, args=(key, 5))
    thread.start()
    try:
        assert pressed.wait(1)
        controller.reset()
        thread.join(1)
        assert not thread.is_alive()
        device.release.assert_called_once()
        assert not controller._pressed_keys
    finally:
        controller.reset()
        thread.join(6)


def test_device_switch_releases_previous_controller():
    from onedragon.base.controller.pc_controller_base import PcControllerBase
    controller = PcControllerBase.__new__(PcControllerBase)
    old = controller.btn_controller = Mock()
    controller.keyboard_controller = Mock()
    controller.enable_keyboard()
    old.reset.assert_called_once()
    controller.enable_keyboard()
    assert old.reset.call_count == 1


def test_onetime_pause_resume_stop_bridges_to_game(task_factory):
    from onedragon.base.operation.application.application_run_context import ApplicationRunContext
    ctx = SimpleNamespace(controller=None)
    ctx.run_context = ApplicationRunContext(ctx)
    task = task_factory(OneDragonDailyTask, ctx)
    task.running = True
    ctx.run_context.start_running()
    task.pause()
    assert ctx.run_context.is_context_pause
    task.unpause()
    assert ctx.run_context.is_context_running
    task.disable()
    assert ctx.run_context.is_context_stop


def test_stop_terminates_periodic_battle_input_while_screenshot_is_blocked(task_factory, monkeypatch):
    import time
    from zzz_od.auto_battle import auto_battle_operator as battle_module
    from onedragon.base.operation.application.application_run_context import ApplicationRunContext

    screenshot_started, release_screenshot = threading.Event(), threading.Event()
    turned = threading.Event()
    turns = []
    def turn():
        turns.append(time.monotonic())
        turned.set()
    monkeypatch.setattr(battle_module, 'AtomicBtnLock', lambda ctx: SimpleNamespace(execute=lambda: None))
    monkeypatch.setattr(battle_module, 'AtomicTurn', lambda *args: SimpleNamespace(execute=turn))
    engine = object.__new__(battle_module.AutoBattleOperator)
    engine.ctx = SimpleNamespace(last_check_in_battle=True)
    engine.is_running = True
    engine._periodic_generation = engine._run_generation = 1
    engine._stop_event = threading.Event()
    engine._task_lock = threading.Lock()
    engine.running_executor = None
    engine.auto_lock_interval, engine.auto_turn_interval = 0, .01
    engine.last_turn_time = 0
    controller = SimpleNamespace(cancel_inputs=Mock())
    ctx = SimpleNamespace(controller=controller,
                          _auto_battle_context=SimpleNamespace(stop_auto_battle=engine.stop_running))
    ctx.run_context = ApplicationRunContext(ctx)
    ctx.run_context.start_running()
    task = task_factory(OneDragonDailyTask, ctx)
    task._enabled, task.running = True, True
    def blocked_frame():
        screenshot_started.set()
        release_screenshot.wait(5)
    capture_worker = threading.Thread(target=blocked_frame)
    periodic_worker = threading.Thread(target=engine.operate_periodically, args=(1,), daemon=True)
    capture_worker.start()
    periodic_worker.start()
    try:
        assert screenshot_started.wait(1) and turned.wait(1)
        task.disable()
        periodic_worker.join(1)
        assert not periodic_worker.is_alive()
        assert capture_worker.is_alive()  # Stopping input did not wait for capture to return.
        assert not engine.is_running and ctx.run_context.is_context_stop
        assert not task.enabled
        controller.cancel_inputs.assert_called_once()
        assert turns
    finally:
        release_screenshot.set()
        engine.stop_running()
        capture_worker.join(1)
        periodic_worker.join(1)


def test_stop_releases_inputs_and_disables_task_even_if_battle_cleanup_raises(task_factory):
    from onedragon.base.operation.application.application_run_context import ApplicationRunContext
    controller = SimpleNamespace(cancel_inputs=Mock())
    ctx = SimpleNamespace(controller=controller,
                          _auto_battle_context=SimpleNamespace(
                              stop_auto_battle=Mock(side_effect=RuntimeError('battle cleanup failed'))))
    ctx.run_context = ApplicationRunContext(ctx)
    ctx.run_context.start_running()
    task = task_factory(OneDragonDailyTask, ctx)
    task._enabled, task.running = True, True

    with pytest.raises(RuntimeError, match='battle cleanup failed'):
        task.disable()

    assert not task.enabled and ctx.run_context.is_context_stop
    controller.cancel_inputs.assert_called_once()


@pytest.mark.parametrize('raise_after_stop', [False, True])
def test_user_stop_result_is_preserved(monkeypatch, raise_after_stop):
    from onedragon.base.operation.application.application_run_context import (
        ApplicationRunContext, RunFinishReason,
    )
    ctx = SimpleNamespace(controller=None, current_instance_idx=0)
    run = ApplicationRunContext(ctx)
    def execute():
        run.stop_running()
        if raise_after_stop:
            raise RuntimeError('operation interrupted')
        return SimpleNamespace(success=True)
    app = SimpleNamespace(op_name='test', execute=execute)
    monkeypatch.setattr(run, 'get_application', lambda *args: app)
    assert run.run_application('test').finish_reason == RunFinishReason.STOPPED


def test_missing_config_name_falls_back_to_the_task_default(task_factory, monkeypatch):
    """闪避配置缺失时回退到本任务的默认值（曾经错误地回退成「全配队通用」）。"""
    from src.tasks.auto_combat_task import DodgeAssistantTriggerTask
    task = task_factory(DodgeAssistantTriggerTask)
    task.config.pop('闪避配置', None)
    started = []
    monkeypatch.setattr(task, '_start_engine', lambda name: started.append(name) or True)
    monkeypatch.setattr(task, '_window_input_allowed', lambda: False)
    task._enabled = True
    task.run()
    assert started == ['闪避']


def _timed_demo(task_factory, monkeypatch):
    from src.tasks.battle_demo_task import BattleDemoTask
    from zzz_od.application.battle_assistant import battle_assistant_input_mode as input_mode
    from zzz_od.auto_battle import battle_presence
    install_inline_enemy_scan(monkeypatch)
    monkeypatch.setattr(input_mode, 'apply_battle_assistant_input_mode', Mock(return_value=(True, 'ok')))
    monkeypatch.setattr(battle_presence, 'detect_battle_presence', Mock(return_value=None))
    monkeypatch.setattr('src.controls.interaction.background_mode_selected', lambda: True)
    ctx = battle_context()
    controller = ctx.controller
    ctx.controller = None

    def prepare(activate=True):
        ctx.controller = controller

    ctx.init_for_application = Mock(side_effect=prepare)
    frame = np.zeros((32, 32, 3), np.uint8)
    monkeypatch.setattr(BaseTask, 'frame', property(lambda self: frame))
    task = task_factory(BattleDemoTask, ctx)
    task.executor.next_frame = Mock(return_value=frame)
    task.config['最长运行秒数'] = 3
    task.enable()
    return task, ctx


def test_battle_demo_uses_fresh_frames_and_stops_engine_on_result(task_factory, monkeypatch):
    task, ctx = _timed_demo(task_factory, monkeypatch)
    battle = ctx.auto_battle_context

    def detect(*args, **kwargs):
        assert kwargs['check_battle_end_normal_result'] and kwargs['check_battle_end_hollow_result']
        assert kwargs['check_battle_end_defense_result']
        if battle.check_battle_state.call_count == 2:
            battle.last_check_end_result = '普通战斗-完成'
            return False
        return True

    battle.check_battle_state.side_effect = detect
    task.run()
    assert task.info['演示结果'] == '普通战斗-完成'
    assert task.completion_notice == '任务已完成 · 战斗演示（单场）'
    ctx.init_for_application.assert_called_once_with(activate=False)
    battle.init_auto_op.assert_called_once_with('全配队通用', sub_dir='auto_battle')
    assert task.executor.next_frame.call_count == battle.check_battle_state.call_count == 2
    battle.stop_auto_battle.assert_called_once()
    battle.start_actions.assert_not_called()
    task.executor.interaction.on_run.assert_not_called()
    assert not task._engine_started and ctx.controller.battle_input_guard is None


def test_battle_demo_reports_direct_trial_result_with_own_launch(task_factory, monkeypatch):
    from onedragon.base.operation import dry_run
    task, ctx = _timed_demo(task_factory, monkeypatch)
    ctx.auto_battle_context.last_check_end_result = '普通战斗-撤退'
    dry_run.set_stop_before([], owner='BattleDemoTask', launch_id='demo12')
    try:
        task.run()
        assert task.last_debug_result['reason'] == 'FAILED'
        assert task.completion_notice is None
        assert task.last_debug_result['launch_id'] == 'demo12'
        assert task.last_debug_result['application'] == 'battle_demo'
        assert dry_run.active_launch_id() is None
    finally:
        dry_run.set_stop_before([])


def test_battle_demo_capture_loss_and_timeout_restore_guard(task_factory, monkeypatch):
    task, ctx = _timed_demo(task_factory, monkeypatch)
    task.config['最长运行秒数'] = .12
    task.executor.next_frame.side_effect = lambda **_: None
    task.run()
    assert task.info['演示结果'] == '已超时'
    assert task.completion_notice is None
    ctx.auto_battle_context.start_actions.assert_not_called()
    assert not task._engine_started


def test_battle_demo_capture_error_after_start_releases_input(task_factory, monkeypatch):
    task, ctx = _timed_demo(task_factory, monkeypatch)
    task.executor.next_frame.side_effect = [np.zeros((32, 32, 3), np.uint8), RuntimeError('lost frame')]
    with pytest.raises(RuntimeError, match='lost frame'):
        task.run()
    ctx.auto_battle_context.stop_auto_battle.assert_called_once()
    assert not task._engine_started
    assert ctx.controller.battle_input_guard is None


@pytest.mark.parametrize('seconds', [0, -1, float('nan'), float('inf'), 'x', False])
def test_battle_demo_rejects_unbounded_duration(task_factory, monkeypatch, seconds):
    task, ctx = _timed_demo(task_factory, monkeypatch)
    task.config['最长运行秒数'] = seconds
    with pytest.raises(ValueError, match='正数'):
        task.run()
    ctx.init_for_application.assert_not_called()
