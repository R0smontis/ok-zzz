"""Unknown chain portraits remain selectable, without guessing party identities."""
import time
from pathlib import Path
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.conditional_operation.state_recorder import StateRecord
from test_runtime_interactions import initialized_assistant, task_factory  # noqa: F401
from test_skill_release import skills  # noqa: F401
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.auto_battle.battle_presence import detect_chain_presence, has_chain_timer
from zzz_od.game_data.agent import AgentEnum


@pytest.fixture
def chain_frame():
    path = Path(__file__).parent / 'fixtures/combat_recording/chain_rina_claret.jpg'
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def slot_crop(frame, battle, slot):
    rect = (battle.area_chain_1 if slot == 1 else battle.area_chain_2).rect
    return frame[rect.y1:rect.y2, rect.x1:rect.x2]


def matcher(monkeypatch, battle, agents):
    monkeypatch.setattr(battle, '_match_chain_agent_in', Mock(side_effect=list(agents)))


@pytest.mark.parametrize('size', [(1280, 720), (1920, 1080), (3840, 2160)])
def test_unrecognized_portraits_still_confirm_chain_interface(skills, chain_frame, monkeypatch, size):
    battle, _, _ = skills
    monkeypatch.setattr(battle, '_match_chain_agent_in', lambda *args: None)
    frame = cv2.resize(cv2.resize(chain_frame, size), (1920, 1080))
    assert detect_chain_presence(frame, battle) == '连携技'


@pytest.mark.parametrize('missing', ['timer', 'portraits', 'whole_ui'])
def test_unknown_chain_needs_timer_and_selectable_portrait(skills, chain_frame, monkeypatch, missing):
    battle, ctx, recorder = skills
    monkeypatch.setattr(battle, '_match_chain_agent_in', lambda *args: None)
    monkeypatch.setattr(ctx.cv_service, 'run_pipeline', Mock(return_value=None))
    if missing in ('timer', 'whole_ui'):
        chain_frame[873:903, 607:1314] = 0
    if missing in ('portraits', 'whole_ui'):
        slot_crop(chain_frame, battle, 1)[:] = 0
        slot_crop(chain_frame, battle, 2)[:] = 0
    assert detect_chain_presence(chain_frame, battle) is None
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord('连携技-1-未识别', now), StateRecord('连携技-2-未识别', now),
        StateRecord('按键可用-连携技', now)])
    battle._check_chain_attack_in_parallel(chain_frame, now+.01)
    assert battle.state_record_service.get_state_recorder('按键可用-连携技').last_record_time <= 0
    assert battle.agent_context.get_chain_name() == ['不可用', '不可用']
    assert not recorder.events


@pytest.mark.parametrize('agents,side', [
    ((None, AgentEnum.NICOLE.value), 'left'),
    ((AgentEnum.NICOLE.value, None), 'right'),
    ((None, None), 'left'),
])
@pytest.mark.parametrize('backend', ['keyboard', 'xbox', 'ds4'])
def test_real_template_selects_unknown_slot_instead_of_cancelling(
        skills, chain_frame, monkeypatch, agents, side, backend):
    battle, ctx, recorder = skills
    monkeypatch.setattr(ctx.controller, 'battle_action_guard', None)
    monkeypatch.setattr(ctx.controller, 'action_keys', ctx.game_config.get_action_keys(backend))
    op = AutoBattleOperator(battle, 'auto_battle', '全配队通用')
    battle.auto_op = op
    op.init()
    matcher(monkeypatch, battle, agents)
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord('前台-安比', now), StateRecord('前台-击破', now),
        StateRecord('后台-1-妮可', now), StateRecord('后台-1-支援', now),
        StateRecord('自定义-连携跳过', now), StateRecord('按键可用-终结技', now)])
    battle._check_chain_attack_in_parallel(chain_frame, now)
    assert battle.agent_context.get_chain_name() == [a.agent_name if a else '未识别' for a in agents]
    assert not recorder.events
    selected = op.trigger_2_scene['按键可用-连携技'].match_execution(now)
    assert selected is not None
    for action in selected.op_list:
        action.execute()
    key = ctx.game_config.get_action_keys(backend)['chain_' + side]
    assert recorder.events == [('tap', key)]
    assert all(info.agent is None for info in battle.agent_context.team_info.agent_list)
    assert len(battle.agent_context.team_info.agent_list) == 3
    assert battle.agent_context.team_info.should_check_all_agents
    service = battle.state_record_service
    assert service.get_state_recorder('前台-未识别').last_record_time > 0
    for name in ('前台-安比', '前台-击破', '后台-1-妮可', '后台-1-支援', '按键可用-终结技'):
        assert service.get_state_recorder(name).last_record_time <= 0


@pytest.mark.parametrize('side', [1, 2])
def test_only_visible_unknown_slot_is_selected(skills, chain_frame, monkeypatch, side):
    battle, _, _ = skills
    op = AutoBattleOperator(battle, 'auto_battle', '全配队通用')
    battle.auto_op = op
    op.init()
    slot_crop(chain_frame, battle, 3-side)[:] = 0
    matcher(monkeypatch, battle, (None, None))
    now = time.time()
    battle._check_chain_attack_in_parallel(chain_frame, now)
    names = battle.agent_context.get_chain_name()
    assert names[side-1] == '未识别' and names[2-side] == '不可用'
    selected = op.trigger_2_scene['按键可用-连携技'].match_execution(now)
    assert selected.op_list[0].op_name == ('按键-连携技-左' if side == 1 else '按键-连携技-右')


def test_chain_identity_changes_clear_prior_name_type_and_unknown_states(skills, chain_frame, monkeypatch):
    battle, _, _ = skills
    now = time.time()
    matcher(monkeypatch, battle, (AgentEnum.NICOLE.value, AgentEnum.BILLY.value))
    battle._check_chain_attack_in_parallel(chain_frame, now)
    matcher(monkeypatch, battle, (None, AgentEnum.BILLY.value))
    battle._check_chain_attack_in_parallel(chain_frame, now+.01)
    service = battle.state_record_service
    assert service.get_state_recorder('连携技-1-未识别').last_record_time > 0
    assert service.get_state_recorder('连携技-1-妮可').last_record_time <= 0
    assert service.get_state_recorder('连携技-1-支援').last_record_time <= 0
    assert service.get_state_recorder('连携技-1-邦布').last_record_time <= 0
    matcher(monkeypatch, battle, (AgentEnum.NICOLE.value, AgentEnum.BILLY.value))
    battle._check_chain_attack_in_parallel(chain_frame, now+.02)
    assert service.get_state_recorder('连携技-1-未识别').last_record_time <= 0
    assert battle.agent_context.get_chain_name() == ['妮可', '比利']


def test_unknown_party_identity_recovers_from_next_hud(skills):
    battle, _, _ = skills
    agent = battle.agent_context
    now = time.time()
    battle.state_record_service.batch_update_states([StateRecord('连携技-1-未识别', now)])
    agent.chain_left(now)
    assert agent.team_info.update_agent_list(
        [(AgentEnum.BILLY.value, None), (AgentEnum.ANBY.value, None), (AgentEnum.NICOLE.value, None)],
        [40, 50, 60], [0, 1, 0], [0, 0, 1], now+.2)
    battle.state_record_service.batch_update_states(agent._get_agent_state_records(now+.2))
    assert battle.state_record_service.get_state_recorder('前台-未识别').last_record_time <= 0
    assert battle.state_record_service.get_state_recorder('前台-比利').last_record_time > 0
    assert [info.agent.agent_name for info in agent.team_info.agent_list] == ['比利', '安比', '妮可']


def test_blocked_unknown_selection_cannot_invalidate_party(skills, monkeypatch):
    battle, ctx, recorder = skills
    now = time.time()
    battle.state_record_service.update_state(StateRecord('连携技-2-未识别', now))
    monkeypatch.setattr(ctx.controller, 'battle_input_guard', lambda: False)
    battle.chain_right()
    assert recorder.events == []
    assert [info.agent.agent_name for info in battle.agent_context.team_info.agent_list] == ['安比', '妮可', '比利']


def test_resident_enters_chain_phase_without_recognizing_any_character(
        initialized_assistant, chain_frame, monkeypatch):
    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    battle = ctx.auto_battle_context
    frames[0] = chain_frame
    battle.is_normal_attack_btn_available.return_value = False
    battle.agent_context = Mock(get_possible_agent_list=Mock(return_value=[]))
    from onedragon.base.geometry.rectangle import Rect
    from types import SimpleNamespace
    battle.area_chain_1 = SimpleNamespace(rect=Rect(479, 828, 597, 946))
    battle.area_chain_2 = SimpleNamespace(rect=Rect(1322, 828, 1440, 946))
    battle._match_chain_agent_in = Mock(return_value=None)
    presence.reset_mock()
    assert has_chain_timer(chain_frame)
    task.run()
    assert task._input_phase == 'chain' and task._actions_running
    assert task._action_allowed('chain_left') and task._action_allowed('chain_right')
    assert not task._action_allowed('normal_attack') and not task._action_allowed('ultimate')
    presence.assert_not_called()
    assert battle.check_battle_state.call_args.kwargs['chain_ui_visible']


def test_expired_unknown_slot_does_not_override_current_known_choice(skills):
    battle, _, _ = skills
    op = AutoBattleOperator(battle, 'auto_battle', '全配队通用')
    battle.auto_op = op
    op.init()
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord('连携技-1-未识别', now-2),
        StateRecord('连携技-2-妮可', now), StateRecord('连携技-2-支援', now),
        StateRecord('按键可用-连携技', now)])
    selected = op.trigger_2_scene['按键可用-连携技'].match_execution(now)
    assert selected is not None
    assert any(action.op_name == '按键-连携技-右' for action in selected.op_list)
    assert not any(action.op_name == '按键-连携技-左' for action in selected.op_list)
