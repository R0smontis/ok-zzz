"""Regression cases from the 2026-12-12 boss recording. No real inputs."""
import time
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.conditional_operation.state_recorder import StateRecord
from test_chain_unknown import chain_frame, slot_crop  # noqa: F401
from test_runtime_interactions import initialized_assistant, task_factory  # noqa: F401
from test_skill_release import skills  # noqa: F401
from zzz_od.auto_battle.auto_battle_agent_context import TeamInfo
from zzz_od.auto_battle.battle_presence import has_boss_clash
from zzz_od.game_data.agent import AgentEnum


@pytest.fixture
def clash():
    path = Path(__file__).parent / 'fixtures/combat_recording/clash_gauge_fist.png'
    crop = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    screen = np.zeros((1080, 1920, 3), np.uint8)
    screen[90:130, 605:705] = crop[:40, :100]
    screen[90:130, 1215:1315] = crop[:40, 100:]
    screen[764:884, 900:1020] = crop[40:, 40:160]
    return screen


def test_clash_requires_both_halves_of_gauge_and_fist(clash, chain_frame):
    assert has_boss_clash(clash)
    for area in (np.s_[90:130, :960], np.s_[90:130, 960:], np.s_[764:884, :]):
        screen = clash.copy()
        screen[area] = 0
        assert not has_boss_clash(screen)
    assert not has_boss_clash(chain_frame)


@pytest.mark.parametrize('active', [False, True])
def test_clash_owns_only_tap_even_across_burst_expiry(initialized_assistant, clash, monkeypatch, active):
    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    battle = ctx.auto_battle_context
    if active:
        presence.return_value = '敌人血条'
        task.run()
    deadline = task._input_until
    old_guard = task._make_input_guard()
    now = [time.monotonic()]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])
    taps = []

    def tap():
        assert task._action_allowed('normal_attack')
        assert not any(task._action_allowed(k) for k in ('chain_left', 'ultimate', 'switch_next', 'dodge'))
        taps.append(now[0])

    battle.normal_attack = tap
    battle.is_normal_attack_btn_available.return_value = False
    frames[0] = clash
    task.run()
    assert not taps and not old_guard()
    for step in (.04, .04, .10):
        now[0] += step
        task.run()
        assert not task._input_allowed()
    assert len(taps) == 2 and deadline == task._input_until
    assert battle.start_actions.call_count == int(active)
    task._suspend_actions()
    now[0] += .14
    task.run()
    assert len(taps) == 3 and not task._actions_running
    for _ in range(26):
        now[0] += .15
        task.run()
    assert len(taps) <= 21
    frames[0] = np.zeros_like(clash)
    task.run()
    assert task._input_phase == 'idle' and not task._input_allowed()
    battle.is_normal_attack_btn_available.return_value = True
    presence.return_value = '敌人血条'
    task.run()
    assert task._input_phase == 'normal' and task._input_allowed()


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('remaining', ['same', 'missing', 'closed', 'timer_gone'])
def test_chain_retries_only_same_visible_slot(skills, chain_frame, monkeypatch, side, remaining):
    battle, ctx, recorder = skills
    keys = ctx.game_config.get_action_keys('xbox')
    monkeypatch.setattr(ctx.controller, 'action_keys', keys)
    action = 'chain_' + side
    predict = Mock(return_value=[])
    monkeypatch.setattr(battle.agent_context, action, predict)
    check = Mock()
    monkeypatch.setattr(battle, 'check_chain_attack', check)
    start = time.time()
    monkeypatch.setattr(time, 'time', lambda: start + .33)

    def observe(dt):
        battle.check_battle_state(chain_frame, start + dt, sync=True, attack_hud_visible=False,
                                  chain_ui_visible=True)

    observe(0)
    check.assert_called_once()
    observe(.30)
    getattr(battle, action)()
    observe(.55)
    assert recorder.events == [('tap', keys[action])]
    if remaining == 'missing':
        slot_crop(chain_frame, battle, 1 if side == 'left' else 2)[:] = 0
    elif remaining == 'timer_gone':
        chain_frame[873:903, 607:1314] = 0
    elif remaining == 'closed':
        battle.check_battle_state(chain_frame, start + .60, sync=True, attack_hud_visible=False,
                                  chain_ui_visible=False)
    observe(.78)
    observe(.93)
    assert recorder.events == [('tap', keys[action])] * (2 if remaining == 'same' else 1)
    predict.assert_called_once()


def test_only_fallback_handlers_add_interruptible_opening_delay():
    from zzz_od.auto_battle.generic_handlers import event_handlers, unknown_chain_handlers
    triggers = ['按键可用-连携技']
    handlers = event_handlers(triggers) + unknown_chain_handlers(triggers)
    assert len(handlers) == 3
    for handler in handlers:
        op = handler.original_data['operations'][0]
        assert .35 <= op['pre_delay'] <= .5


def test_animation_does_not_replace_complete_team_with_stray_portrait():
    team = TeamInfo(['丽娜', '克拉蕾', '洛克茜'])
    team.request_check_all_agents()
    roxy = AgentEnum.ROXY.value
    foreign = AgentEnum.NICOLE.value
    original = list(team.agent_list)
    partial = [(roxy, 'roxy'), (None, None), (foreign, None)]
    assert not team.update_agent_list([partial[0], (None, None), (None, None)], [], [], [], 111.49)
    assert not team.update_agent_list(partial, [], [], [], 111.65)
    assert not team.update_agent_list(partial, [], [], [], 111.64)
    assert not team.update_agent_list(partial, [], [], [], 111.65)
    assert team.agent_list == original
    assert team.update_agent_list(partial, [], [], [], 111.82)
    assert team.agent_list[2].agent == foreign


def test_red_warning_preempts_priority_100_boss_sequence(skills):
    from onedragon.base.conditional_operation.scene import Scene
    battle, ctx, recorder = skills
    battle.init_auto_op('全配队通用')
    op = battle.auto_op
    op.auto_lock_interval = op.auto_turn_interval = -1
    # Reproduce the installed template's boss loop on older template sets too.
    boss = Scene({'priority': 100, 'handlers': [{'states': '', 'operations': [
        {'op_name': '按键-普通攻击', 'post_delay': .1, 'press': .1, 'repeat': 30, 'way': '按下'}]}]})
    boss.build(battle.state_record_service.get_state_recorder, op.get_atomic_op)
    op.trigger_2_scene['test_boss'] = boss
    op.start_running_async()
    op._trigger_scene('test_boss')
    assert op.running_executor is not None and op.current_execution_info.priority == 100
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord('按键可用-普通攻击', now), StateRecord('闪避识别-红光', now),
        StateRecord('自定义-实时闪避事件', now, value=1)])
    key = ctx.game_config.get_action_keys('keyboard')['dodge']
    deadline = time.monotonic() + .6
    while ('tap', key) not in recorder.events and time.monotonic() < deadline:
        time.sleep(.005)
    op.stop_running()
    assert ('tap', key) in recorder.events
