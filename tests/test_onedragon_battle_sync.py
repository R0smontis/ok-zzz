"""The shipped presets must select the new character/boss actions, not generic attacks."""
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.conditional_operation.state_recorder import StateRecord
from test_skill_release import skills  # noqa: F401 (pytest fixture)
from zzz_od.auto_battle import auto_battle_context, auto_battle_target_context
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.game_data.agent import AgentEnum
from zzz_od.game_data.target_state import DETECTION_TASKS


@pytest.mark.parametrize('merged', [False, True])
@pytest.mark.parametrize('name,signal,value,action', [
    ('菲欧妮', '菲欧妮-燔焰', 100, '燔焰90以上-长按普攻焚罪'),
    ('赛维里安', '赛维里安-流息', 120, '赛维里安-流息满-苍风影猎'),
    ('挽昼', '挽昼-怨火', 90, '怨火满长按普攻'),
    ('知更鸟', '前台-终结技可用', None, '有终结技就放'),
    ('卡芙卡', '按键可用-特殊攻击', None, '强化特殊技攒即兴宣奏'),
])
def test_shipped_presets_dispatch_new_agent_skills(skills, merged, name, signal, value, action):
    battle, _, _ = skills
    battle.auto_op = AutoBattleOperator(battle, 'auto_battle', '全配队通用', read_from_merged=merged)
    battle.auto_op.init()
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord(f'前台-{name}', now), StateRecord('前台-能量', now, 100),
        StateRecord('按键可用-普通攻击', now), StateRecord(signal, now, value),
    ])
    selected = battle.auto_op.normal_scene.match_execution(now)
    assert selected is not None and action in selected.expr_display


@pytest.mark.parametrize('merged', [False, True])
@pytest.mark.parametrize('front,expected', [('安比', '按键-连携技-左'), ('挽昼', '按键-连携技-取消')])
def test_sunbringer_chain_skip_only_applies_to_sunbringer_front(skills, merged, front, expected):
    battle, _, _ = skills
    battle.auto_op = AutoBattleOperator(battle, 'auto_battle', '全配队通用', read_from_merged=merged)
    battle.auto_op.init()
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord(f'前台-{front}', now), StateRecord('连携技-1-妮可', now),
        StateRecord('连携技-2-比利', now), StateRecord('按键可用-连携技', now),
    ])
    info = battle.auto_op.trigger_2_scene['按键可用-连携技'].match_execution(now)
    assert info is not None and any(op.op_name.startswith(expected) for op in info.op_list)


@pytest.mark.parametrize('agent_id,prefix,skin', [
    ('PHOENIX', 'avatar_1_', 'phoenix_the_illness_called_life'),
    ('SEVERIAN', 'avatar_chain_', 'severianskin'),
    ('SUNBRINGER', 'avatar_chain_', 'sunbringer_lindverne_moonlit_promenade'),
    ('ROBIN', 'avatar_quick_', 'robin_cosmic_beat'),
    ('KAFKA', 'avatar_1_', 'kafka'),
])
def test_new_portraits_are_recognized_without_cached_skin(skills, agent_id, prefix, skin):
    battle, ctx, _ = skills
    agent = AgentEnum[agent_id].value
    image = ctx.template_loader.get_template('battle', prefix + skin).raw
    candidates = [(agent, 'skin_not_in_this_view')]
    if prefix == 'avatar_1_':
        assert battle.agent_context._match_agent_in(image, True, candidates) == (agent, skin)
    elif prefix == 'avatar_chain_':
        assert battle._match_chain_agent_in(image, candidates) is agent
    else:
        assert battle._match_quick_assist_agent_in(image, candidates) is agent


@pytest.fixture
def battle_checks(monkeypatch):
    # The package smoke test shuts down the application-wide worker pools.
    with ThreadPoolExecutor(max_workers=2) as recognition, ThreadPoolExecutor(max_workers=1) as targets:
        monkeypatch.setattr(auto_battle_context, '_battle_state_check_executor', recognition)
        monkeypatch.setattr(auto_battle_target_context, '_target_context_executor', targets)
        yield


def test_boss_crop_and_disabled_button_select_new_dungeon_interaction(skills, monkeypatch, battle_checks):
    battle, ctx, _ = skills
    battle.init_auto_op('全配队通用')
    for obj, name in ((battle.agent_context, 'check_agent_related'), (battle.dodge_context, 'check_dodge_audio'),
                      (battle.dodge_context, 'check_dodge_flash'), (battle, 'check_quick_assist'),
                      (battle, 'check_switch_backup')):
        monkeypatch.setattr(obj, name, Mock())
    # Use the distributed templates and their actual screen areas, without sending inputs.
    screen = np.zeros((1080, 1920, 3), np.uint8)
    rect = ctx.screen_loader.get_area('战斗画面', '首领头像').rect
    portrait = ctx.template_loader.get_template('target_state', 'boss_xinsheng').raw
    screen[rect.y1:rect.y1+portrait.shape[0], rect.x1:rect.x1+portrait.shape[1]] = portrait
    rect = battle.area_btn_normal.rect
    marker = ctx.template_loader.get_template('battle', 'btn_ban_normal_attack').raw
    screen[rect.y1:rect.y1+marker.shape[0], rect.x1:rect.x1+marker.shape[1]] = marker
    now = time.time()
    assert battle.match_boss_blocked_buttons(screen, now) == (False, False)
    task = next(task for task in DETECTION_TASKS if task.task_id == 'boss_avatar')
    _, matches = battle.target_context.checker.run_task(screen, task)
    records = []
    battle.target_context._handle_results(records, matches, now, task)
    battle.state_record_service.batch_update_states(records)
    assert battle.match_boss_blocked_buttons(screen, now + .1) == (True, False)
    assert battle.check_battle_state(screen, now + .1, sync=True, attack_hud_visible=False, chain_ui_visible=False)
    assert battle.check_battle_state(screen, now + .2, sync=True, attack_hud_visible=False, chain_ui_visible=False)
    states = battle.state_record_service
    assert states.get_state_recorder('按键禁用-普通攻击').last_record_time == now + .1
    assert states.get_state_recorder('按键可用-普通攻击').last_record_time <= 0
    scene = battle.auto_op.trigger_2_scene['按键禁用-普通攻击']
    assert '新生之结-首领交互-切人' in scene.match_execution(now + .2).expr_display
    screen[rect.y1:rect.y1+marker.shape[0], rect.x1:rect.x1+marker.shape[1]] = 0
    assert not battle.check_battle_state(screen, now + .3, sync=True, attack_hud_visible=False, chain_ui_visible=False)
    assert states.get_state_recorder('按键禁用-普通攻击').last_record_time <= 0
    assert scene.match_execution(now + .3) is None
