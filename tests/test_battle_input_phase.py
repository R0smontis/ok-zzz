import time
from unittest.mock import Mock
from test_runtime_interactions import initialized_assistant, task_factory  # noqa: F401 (pytest fixture)

from src.tasks.auto_combat_task import DodgeAssistantTriggerTask


def test_gamepad_interrupt_expires_queued_warning_and_assistant_frame(initialized_assistant):
    from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    focus = GamepadFocus(lambda: None)
    ctx.controller.btn_controller.focus_guard = focus
    presence.return_value = '敌人血条'
    task.run()
    assert task._input_allowed()
    old = task._gamepad_frame_time
    focus.interruptions += 1
    focus._resumed_at = old + .01
    assert not task._input_allowed()
    assert task._warning_rejection(old, old + .02) == '等待手柄恢复后的新画面'
    task._gamepad_frame_time = old + .02
    assert task._input_allowed()
    focus.interrupt()
    task.run()
    assert not task._actions_running and not task._input_allowed()


def test_first_enemy_scan_publishes_the_current_attack_hud_before_starting(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    battle = ctx.auto_battle_context
    calls = Mock()
    calls.attach_mock(battle.clear_all_states, 'clear')
    calls.attach_mock(battle.state_record_service.update_state, 'state')
    calls.attach_mock(battle.start_actions, 'start')
    presence.return_value = '敌人血条'

    task.run()

    assert [call[0] for call in calls.mock_calls] == ['clear', 'state', 'start']
    record = battle.state_record_service.update_state.call_args.args[0]
    assert record.state_name == '按键可用-普通攻击'
    assert record.trigger_time == battle.check_battle_state.call_args.args[1]


def test_hud_entry_followup_catches_brief_opening_health_bar(initialized_assistant, monkeypatch):
    task, _, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    clock = [1000.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    presence.side_effect = [None, '敌人血条', None]
    task.run()
    assert not task._actions_running

    clock[0] += .10
    task.run()
    assert task._actions_running


def test_no_attack_hud_skips_enemy_scan_and_combat_recognition(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    battle = ctx.auto_battle_context
    presence.reset_mock()
    battle.is_normal_attack_btn_available.return_value = False
    task._last_frame_check = None
    task.run()
    presence.assert_not_called()
    args = battle.check_battle_state.call_args.kwargs
    assert not args['attack_hud_visible'] and not args['chain_ui_visible']
    assert args['passive'] and not task._input_allowed()
    assert not task._on_dodge_event('闪避识别-黄光', time.time())


def test_animation_pauses_input_then_resumes_original_deadline(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    deadline, old_guard = task._input_until, task._make_input_guard()
    checked, cleared = presence.call_count, ctx.auto_battle_context.clear_all_states.call_count
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    task._last_frame_check = None
    task.run()
    assert task._actions_running and task._ui_paused and not old_guard()
    assert not task._input_allowed() and task._input_until == deadline
    ctx.controller.btn_controller.reset.assert_called_once()
    assert presence.call_count == checked
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = True
    task._last_frame_check = None
    task.run()
    assert task._input_allowed() and not task._ui_paused and not old_guard()
    assert task._input_until == deadline and presence.call_count == checked
    assert ctx.auto_battle_context.clear_all_states.call_count == cleared


def test_chain_screen_only_permits_chain_actions(initialized_assistant, monkeypatch):
    from zzz_od.auto_battle import battle_presence
    task, ctx, _, presence = initialized_assistant()
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    monkeypatch.setattr(battle_presence, 'has_chain_timer', lambda frame: True)
    monkeypatch.setattr(battle_presence, 'detect_chain_presence', lambda *a, **kw: '连携技')
    checked = presence.call_count
    task._last_frame_check = None
    task.run()
    assert task._input_phase == 'chain' and task._input_allowed()
    assert all(task._action_allowed(a) for a in ('chain_left', 'chain_right', 'chain_cancel'))
    assert all(not task._action_allowed(a) for a in ('normal_attack','ultimate','dodge','turn','switch_next'))
    assert presence.call_count == checked


def test_immediate_burst_continuation_retains_role_states(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.return_value = '敌人血条'
    task._last_frame_check = None
    task.run()
    cleared = ctx.auto_battle_context.clear_all_states.call_count
    task._input_until = time.monotonic()-.001
    task._last_frame_check = None
    task.run()
    assert task._actions_running
    assert ctx.auto_battle_context.clear_all_states.call_count == cleared


def test_dodge_rejects_late_flash_after_attack_button_disappears(initialized_assistant):
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    task._last_frame_check = None
    task.run()
    assert not task._on_dodge_event('闪避识别-红光', time.time())
    assert not task._input_allowed()


def test_arrow_requires_continuous_evidence_not_one_particle_frame(initialized_assistant, monkeypatch):
    task, _, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    clock=[time.monotonic()]
    monkeypatch.setattr(time,'monotonic',lambda:clock[0])
    presence.return_value='敌人方向箭头'
    # Stay below 120ms; cumulative .04+.08 lands exactly on a floating boundary.
    for delta in (0,.04,.04):
        clock[0]+=delta
        task._last_frame_check=None
        task.run()
        assert not task._actions_running
    clock[0]+=.05
    task._last_frame_check=None
    task.run()
    assert task._actions_running


def test_enemy_scan_does_not_block_new_frames_or_yellow_warning(initialized_assistant, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from src.tasks import auto_combat_task

    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    entered, release = threading.Event(), threading.Event()

    def detect(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return None

    presence.side_effect = detect
    presence.reset_mock()
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(auto_combat_task, '_enemy_scan_executor', executor)
        try:
            task.run()
            assert entered.wait(1)
            before = ctx.auto_battle_context.check_battle_state.call_count
            task.run()
            assert ctx.auto_battle_context.check_battle_state.call_count == before + 1
            assert task._on_dodge_event('闪避识别-黄光', time.time())
            assert task._actions_running
            presence.assert_called_once()
        finally:
            release.set()


def test_enemy_scan_from_previous_phase_cannot_start_combat(initialized_assistant, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from src.tasks import auto_combat_task

    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    entered, release = threading.Event(), threading.Event()

    def detect(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return '敌人血条'

    presence.side_effect = detect
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(auto_combat_task, '_enemy_scan_executor', executor)
        try:
            task.run()
            assert entered.wait(1)
            ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
            task.run()
        finally:
            release.set()
    assert not task._actions_running and not task._input_allowed()


def test_enemy_recheck_completed_after_deadline_does_not_renew(initialized_assistant, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from src.tasks import auto_combat_task

    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    clock = [1000.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    presence.return_value = '敌人血条'
    task.run()
    old_guard = task._make_input_guard()
    assert old_guard() and task._input_until == 1010.
    entered, release = threading.Event(), threading.Event()

    def detect(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return '敌人血条'

    presence.side_effect = detect
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(auto_combat_task, '_enemy_scan_executor', executor)
        try:
            clock[0] = 1009.9
            task.run()
            assert entered.wait(1)
            clock[0] = 1010.05
        finally:
            release.set()
    assert task._input_until == 1010. and not old_guard()
    ctx.controller.btn_controller.reset.assert_not_called()


def test_no_hud_skips_all_combat_models_and_clears_ready_skills(ctx, monkeypatch):
    import numpy as np
    from onedragon.base.conditional_operation.state_recorder import StateRecord
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
    battle=AutoBattleContext(ctx)
    methods=[(battle.dodge_context,'check_dodge_audio'),(battle.dodge_context,'check_dodge_flash'),
             (battle.agent_context,'check_agent_related'),(battle.target_context,'run_all_checks'),
             (battle,'check_quick_assist'),(battle,'check_switch_backup'),(battle,'check_chain_attack')]
    checks=[]
    for obj,name in methods:
        mock=Mock();monkeypatch.setattr(obj,name,mock);checks.append(mock)
    battle.state_record_service.batch_update_states([StateRecord('按键可用-'+s,time.time())
                                                    for s in ('普通攻击','特殊攻击','终结技')])
    battle.check_battle_state(np.zeros((1080,1920,3),np.uint8),time.time(),sync=True,
                             attack_hud_visible=False,chain_ui_visible=False)
    for check in checks:check.assert_not_called()
    for state in ('普通攻击','特殊攻击','终结技'):
        assert battle.state_record_service.get_state_recorder('按键可用-'+state).last_record_time==0


def test_fast_combat_frames_keep_role_and_target_checks_on_the_general_budget(initialized_assistant, monkeypatch):
    task, ctx, _, _ = initialized_assistant()
    task._watchdog_stop.set()
    check_state = ctx.auto_battle_context.check_battle_state
    check_state.reset_mock()
    monkeypatch.setattr(task, '_next_detail_check', 0.)
    clock = [1000.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    for offset in (0., .02, .04, .06, .08):
        clock[0] = 1000. + offset
        task.run()
    flags = [call.kwargs for call in check_state.call_args_list]
    assert all(flag['frame_paced_warnings'] for flag in flags)
    assert [flag['check_detail'] for flag in flags] == [True, False, True, False, True]


def test_reused_capture_is_not_processed_twice_or_used_to_extend_input(initialized_assistant, monkeypatch):
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    monotonic, wall = [1000.], [2000.]
    monkeypatch.setattr(time, 'monotonic', lambda: monotonic[0])
    monkeypatch.setattr(time, 'time', lambda: wall[0])
    task.executor._last_frame_time = wall[0]
    presence.return_value = '敌人血条'
    task.run()
    check_state = ctx.auto_battle_context.check_battle_state
    assert task._input_allowed()
    assert check_state.call_args.args[1] == 2000.
    calls = check_state.call_count
    monotonic[0] += .251
    wall[0] += .251

    task.run()

    assert check_state.call_count == calls
    assert not task._input_allowed()


def test_expired_capture_releases_input_before_or_during_resize(initialized_assistant, monkeypatch):
    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    wall = [2000.]
    monkeypatch.setattr(time, 'time', lambda: wall[0])
    presence.return_value = '敌人血条'
    battle = ctx.auto_battle_context
    normalize = Mock(return_value=frames[0])
    ctx.controller.normalize_frame = normalize
    for delay in (0., .2):
        wall[0] += 1
        task.executor._last_frame_time = wall[0]
        task.run()
        assert task._input_allowed()
        normalize.reset_mock()
        battle.check_battle_state.reset_mock()
        ctx.controller.btn_controller.reset.reset_mock()

        def resize(frame):
            wall[0] += delay
            return frame

        task.executor._last_frame_time = wall[0] + .01
        wall[0] += .28 - delay
        normalize.side_effect = resize
        task.run()
        assert normalize.call_count == int(delay > 0)
        assert not task._input_allowed() and not task._actions_running
        battle.check_battle_state.assert_not_called()
        ctx.controller.btn_controller.reset.assert_called_once()
        normalize.side_effect = None


def test_idle_watchdog_exits_on_restart_and_new_session_releases_keys(initialized_assistant, monkeypatch):
    import threading
    from src.tasks.auto_combat_task import BattleTriggerTask

    threads = []
    started = threading.Event()
    watch = BattleTriggerTask._watch_input

    def track(self, *args):
        threads.append(threading.current_thread())
        started.set()
        watch(self, *args)

    monkeypatch.setattr(BattleTriggerTask, '_watch_input', track)
    task, ctx, _, presence = initialized_assistant()
    assert started.wait(1)
    task._stop_engine()
    presence.return_value = '敌人血条'
    released = threading.Event()
    ctx.controller.btn_controller.reset.side_effect = released.set
    task.run()
    assert task._actions_running
    task._input_until = time.monotonic() - 1
    assert released.wait(1)
    assert not task._input_allowed()
    task._stop_engine()
    assert len(threads) == 2
    for thread in threads:
        thread.join(timeout=1)
        assert not thread.is_alive()


def test_only_idle_enemy_detection_is_throttled(initialized_assistant, monkeypatch):
    task, ctx, _, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.reset_mock()
    check_state = ctx.auto_battle_context.check_battle_state
    check_state.reset_mock()
    clock = [1000.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    task.run()
    clock[0] = 1000.079
    task.run()
    assert presence.call_count == 1 and check_state.call_count == 2
    clock[0] = 1000.08
    task.run()
    assert presence.call_count == 2 and check_state.call_count == 3
    clock[0] += .149
    task.run()
    assert presence.call_count == 2 and check_state.call_count == 4
    clock[0] = 1000.231
    task.run()
    assert presence.call_count == 3 and check_state.call_count == 5
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    clock[0] += .01
    task.run()
    ctx.auto_battle_context.is_normal_attack_btn_available.return_value = True
    clock[0] += .01
    task.run()
    assert presence.call_count == 4 and check_state.call_count == 7


def test_boss_interaction_keeps_existing_lease_and_only_its_keys(initialized_assistant):
    task, ctx, _, presence = initialized_assistant()
    presence.return_value = '锁定敌人'
    task.run()
    assert task._actions_running
    deadline = task._input_until

    battle = ctx.auto_battle_context
    battle.is_normal_attack_btn_available.return_value = False
    battle.match_boss_blocked_buttons.return_value = (True, True)
    task.run()
    assert task._action_allowed('switch_next')
    assert task._action_allowed('normal_attack')
    assert not task._action_allowed('ultimate')
    assert not task._action_allowed('move_w')
    assert task._input_until == deadline

    battle.match_boss_blocked_buttons.return_value = (False, False)
    task.run()
    assert not task._input_allowed()
