"""第二防线后场角色生命条实帧，脚本照常执行，控制器只记录输入。"""
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.conditional_operation.operation_def import OperationDef
from onedragon.base.conditional_operation.state_recorder import StateRecord
from src.tasks.auto_combat_task import BattleTriggerTask, DodgeAssistantTriggerTask
from test_realtime_response import response
from test_runtime_interactions import initialized_assistant, task_factory  # noqa: F401
from test_skill_release import skills  # noqa: F401
from zzz_od.auto_battle.battle_presence import both_teammates_defeated
from zzz_od.auto_battle.atomic_op.btn_common import AtomicBtnCommon
from zzz_od.auto_battle.atomic_op.btn_quick_assist import AtomicBtnQuickAssist
from zzz_od.auto_battle.atomic_op.btn_switch_agent import AtomicBtnSwitchAgent


@pytest.mark.parametrize('cls,op_name,method', [
    (AtomicBtnSwitchAgent, '按键-切换角色', 'switch_by_name'),
    (AtomicBtnQuickAssist, '按键-快速支援', 'quick_assist'),
    (AtomicBtnCommon, '按键-切换角色-上一个', 'switch_prev'),
    (AtomicBtnCommon, '按键-切换角色-下一个', 'switch_next'),
])
def test_unavailable_teammates_skip_delays_and_allow_reuse(cls, op_name, method):
    ctx = Mock(reserves_defeated=True)
    action = cls(ctx, OperationDef(dict(op_name=op_name, agent_name='蕾米埃尔', pre_delay=.3, post_delay=.3)))
    target = getattr(ctx, method)
    action._stop_event.wait = Mock()
    action.execute()
    action._stop_event.wait.assert_not_called()
    target.assert_not_called()
    ctx.reserves_defeated = False
    target.return_value = False
    action.pre_delay = 0
    action.repeat_times = 3
    action.execute()
    action._stop_event.wait.assert_not_called()
    target.assert_called_once()


@pytest.mark.parametrize('cls', [AtomicBtnSwitchAgent, AtomicBtnQuickAssist])
def test_stop_during_team_action_wait_is_immediate_and_reusable(cls):
    ctx = Mock(reserves_defeated=False)
    action = cls(ctx, OperationDef(dict(op_name=cls.OP_NAME, agent_name='洛克茜', pre_delay=.6)))
    waiting = threading.Event()
    original_wait = action._stop_event.wait

    def wait(seconds):
        waiting.set()
        return original_wait(seconds)

    action._stop_event.wait = wait
    worker = threading.Thread(target=action.execute)
    worker.start()
    assert waiting.wait(.5)
    action.stop()
    worker.join(.15)
    assert not worker.is_alive()
    assert not ctx.method_calls
    action.pre_delay = 0
    action.execute()
    assert len(ctx.method_calls) == 1


def test_release_still_runs_after_last_teammate_falls():
    ctx = Mock(reserves_defeated=True)
    action = AtomicBtnCommon(ctx, OperationDef(dict(op_name='按键-切换角色-下一个', way='松开')))
    action.execute()
    ctx.switch_next.assert_called_once_with(press=False, press_time=None, release=True)


def frame(name):
    screen = np.zeros((1080, 1920, 3), np.uint8)
    path = Path(__file__).parent / 'fixtures' / 'battle_reserves' / f'{name}.png'
    screen[40:87, 648:930] = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    return screen


def observe(battle, name, stamp, hud=True):
    battle.recognition_checks.submit = Mock(return_value=None)
    battle.check_battle_state(frame(name), stamp, attack_hud_visible=hud, chain_ui_visible=False)
    return battle.reserves_defeated


@pytest.mark.parametrize('name', ['healthy', 'one_down', 'low_hp'])
def test_only_two_defeat_labels_block_rotations(skills, name):
    battle, ctx, recorder = skills
    assert not both_teammates_defeated(frame(name))
    assert not observe(battle, name, 1.)
    assert not observe(battle, name, 1.05)
    battle.switch_next()
    assert ('tap', ctx.game_config.get_action_keys('keyboard')['switch_next']) in recorder.events


def test_distinct_fresh_frames_required_and_revived_team_can_switch(skills):
    battle, ctx, recorder = skills
    assert not observe(battle, 'both_down', 1.)
    assert not observe(battle, 'both_down', 1.)
    assert not observe(battle, 'both_down', 2.)
    assert not observe(battle, 'one_down', 2.03)
    assert not observe(battle, 'both_down', 2.06)
    assert observe(battle, 'both_down_next', 2.09)
    assert not observe(battle, 'one_down', 2.11)
    battle.switch_prev()
    assert ('tap', ctx.game_config.get_action_keys('keyboard')['switch_prev']) in recorder.events


def test_two_defeated_prevent_rotation_side_effects_but_allow_releases_and_counter(skills, monkeypatch):
    battle, ctx, recorder = skills
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now)
    assert not observe(battle, 'both_down', now-.05)
    assert observe(battle, 'both_down_next', now)
    team = list(battle.agent_context.team_info.agent_list)
    assert battle.switch_prev() is False
    assert battle.switch_next(True, .1, True) is False
    assert battle.switch_by_name('妮可') is False
    assert battle.quick_assist() is False
    assert not recorder.events
    assert team == battle.agent_context.team_info.agent_list
    keys = ctx.game_config.get_action_keys('keyboard')
    battle.switch_next(release=True)
    battle.switch_prev(False, None, True)
    assert recorder.events == [('release', keys['switch_next']), ('release', keys['switch_prev'])]
    response(battle, '闪避识别-黄光').execute()
    assert [event for event in recorder.events if event[0] == 'tap'] == [
        ('tap', keys['dodge']), ('tap', keys['normal_attack'])]
    assert team == battle.agent_context.team_info.agent_list


@pytest.mark.parametrize('reset', ['clear_all_states', 'init_battle_context', 'stop_context', 'no_hud'])
def test_reserves_reset_for_new_encounter_and_hidden_hud(skills, reset):
    battle, _, _ = skills
    battle.dodge_context = Mock()
    assert not observe(battle, 'both_down', 1.)
    assert observe(battle, 'both_down_next', 1.05)
    if reset == 'no_hud':
        observe(battle, 'both_down', 1.08, hud=False)
    else:
        getattr(battle, reset)()
    assert not battle.reserves_defeated
    assert not observe(battle, 'both_down', 1.1)


def test_event_only_dodge_fallback_preserves_yellow_duplicate_detection(initialized_assistant):
    task, ctx, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    battle = ctx.auto_battle_context
    battle.reserves_defeated = True
    now = time.time()
    assert task._on_dodge_event('闪避识别-黄光', now)
    battle.clear_all_states.assert_called_with(preserve_team=True)
    sent = battle.state_record_service.update_state
    assert sent.call_args.args[0].state_name == '闪避识别-红光'
    assert task._last_flash == '闪避识别-黄光'
    assert not task._on_dodge_event('闪避识别-黄光', now)
    assert sent.call_count == 1


def test_assistant_auto_battle_keeps_actual_cue_for_realtime_response(initialized_assistant):
    task, ctx, _, _ = initialized_assistant()
    battle = ctx.auto_battle_context
    battle.reserves_defeated = True
    assert task._on_dodge_event('闪避识别-黄光', time.time())
    battle.clear_all_states.assert_called_with(preserve_team=True)
    records = battle.state_record_service.batch_update_states.call_args.args[0]
    assert records[1].state_name == '闪避识别-黄光'


def test_resident_smart_assist_rechecks_party_after_a_revive(skills, initialized_assistant, monkeypatch):
    battle, ctx, recorder = skills
    task, session, _, _ = initialized_assistant(DodgeAssistantTriggerTask)
    battle.init_auto_op('智能格挡', sub_dir='dodge')
    session.auto_battle_context = battle
    task._engine_op = battle.auto_op
    battle.auto_op.event_only = True
    battle.auto_op.execution_allowed = task._input_guard
    battle.auto_op.execution_guard_factory = task._make_input_guard
    monkeypatch.setattr(ctx.controller, 'battle_input_guard', task._input_guard)
    monkeypatch.setattr(ctx.controller, 'battle_action_guard', task._action_guard)
    battle.auto_op.start_running_async()
    keys = ctx.game_config.get_action_keys('keyboard')

    def dispatch(panel, expected):
        now = time.time()
        observe(battle, panel, now-.04)
        observe(battle, panel, now-.02)
        task._last_frame_seen = time.monotonic()
        assert task._on_dodge_event('闪避识别-黄光', now)
        deadline = time.monotonic() + 1
        while ('tap', keys[expected]) not in recorder.events and time.monotonic() < deadline:
            time.sleep(.005)
        taps = [key for action, key in recorder.events if action == 'tap']
        assert taps and taps[0] == keys[expected]
        # 格挡后可按角色脚本继续普攻，首次响应只允许一次防御动作。
        assert all(key == keys['normal_attack'] for key in taps[1:])

    dispatch('both_down', 'dodge')
    assert not task._on_dodge_event(None, time.time())
    time.sleep(.12)
    recorder.reset()
    dispatch('healthy', 'switch_next')
    task.disable()


def run_preset(skills, template, cue, second_frame, taps_expected, agent_state=None, age=0.):
    battle, ctx, recorder = skills
    battle.init_auto_op(template, sub_dir='dodge')
    battle.auto_op.event_only = True
    battle.auto_op.start_running_async()
    observe(battle, 'both_down', 1.)
    observe(battle, second_frame, 1.02)
    if agent_state:
        states = [agent_state] if isinstance(agent_state, str) else agent_state
        battle.state_record_service.batch_update_states([StateRecord(s, time.time() - age) for s in states])
    battle.clear_all_states(preserve_team=True)
    now = time.time()
    task = SimpleNamespace(ctx=ctx, config_sub_dir='dodge', name='闪避助手')
    battle.auto_op.event_started_at = now
    BattleTriggerTask._publish_dodge_event(task, cue, now)
    # 极限支援需要先格挡 0.84 秒。为调度和按键释放另外预留时间，仍逐项核对发出的动作。
    deadline = time.monotonic() + 2
    while sum(event[0] == 'tap' for event in recorder.events) < len(taps_expected) and time.monotonic() < deadline:
        time.sleep(.005)
    battle.auto_op.stop_running()
    taps = [key for event, key in recorder.events if event == 'tap']
    keys = ctx.game_config.get_action_keys('keyboard')
    expected = [keys[name] for name in taps_expected]
    if template == '智能格挡' and taps_expected[0].startswith('switch_'):
        assert taps[:1] == expected and all(key == keys['normal_attack'] for key in taps[1:])
    else:
        assert taps == expected


@pytest.mark.parametrize('template', ['切换角色-下一个', '切换角色-强攻', '智能格挡', '闪A切下一个', '闪A切强攻'])
def test_real_assist_template_dodges_instead_of_switching_to_defeated_allies(skills, template):
    run_preset(skills, template, '闪避识别-黄光', 'both_down_next', ['dodge', 'normal_attack'])


@pytest.mark.parametrize('template', ['切换角色-强攻', '闪A切强攻'])
def test_assault_preset_keeps_recent_second_slot_identity(skills, template):
    expected = ['switch_prev', 'normal_attack']
    if template.startswith('闪A'):
        expected = ['dodge', 'normal_attack'] + expected
    run_preset(skills, template, '闪避识别-黄光', 'healthy', expected, '后台-2-强攻')


def test_assault_preset_forgets_stale_second_slot_identity(skills):
    run_preset(skills, '切换角色-强攻', '闪避识别-黄光', 'healthy',
               ['switch_next', 'normal_attack'], '后台-2-强攻', age=.6)


@pytest.mark.parametrize('agent_state, expected', [
    ('后台-2-击破', ['switch_prev']), ('前台-青衣', ['dodge', 'normal_attack']),
    ('前台-菲欧妮', ['special_attack']),
    ('前台-佩洛伊斯', ['switch_next']),
    (('前台-佩洛伊斯', '佩洛伊斯-特殊技可用'), ['special_attack']),
    (('前台-仪玄', '仪玄-术法值', '仪玄-特殊技可用'), ['special_attack']),
    (('前台-普罗米娅', '普罗米娅-特殊技可用'), ['special_attack']),
    (('前台-叶瞬光', '叶瞬光-明心境'), ['special_attack']),
])
def test_smart_assist_uses_recent_agent_state_in_event_only_mode(skills, agent_state, expected):
    run_preset(skills, '智能格挡', '闪避识别-黄光', 'healthy', expected, agent_state)


@pytest.mark.parametrize('template', ['切换角色-下一个', '切换角色-强攻', '智能格挡', '闪A切下一个', '闪A切强攻', '本-格挡', '闪避'])
@pytest.mark.parametrize('cue', ['红光', '声音', '黄光'])
def test_all_event_only_presets_issue_real_actions(skills, template, cue):
    if template == '本-格挡':
        actions = ['special_attack']
    elif cue != '黄光' or template == '闪避':
        actions = ['dodge', 'normal_attack']
    elif template == '智能格挡':
        actions = ['switch_next']
    elif template.startswith('闪A'):
        actions = ['dodge', 'normal_attack', 'switch_next', 'normal_attack']
    else:
        actions = ['switch_next', 'normal_attack']
    run_preset(skills, template, '闪避识别-' + cue, 'one_down', actions)
