"""在角色脚本发起动作后，由虚拟手柄层拒绝输入。"""
import time
from unittest.mock import Mock

import pytest

from onedragon.base.conditional_operation.state_recorder import StateRecord
from test_skill_release import skills  # noqa: F401


@pytest.mark.parametrize('action', [
    'switch_next', 'switch_prev', 'switch_backup', 'switch_by_name', 'quick_assist',
    'chain_left', 'chain_right', 'chain_cancel', 'dodge', 'normal_attack', 'special_attack',
    'ultimate', 'move_w', 'move_s', 'move_a', 'move_d', 'lock',
])
def test_device_veto_never_predicts_an_action(skills, monkeypatch, action):
    battle, context, device = skills
    battle.state_record_service.batch_update_states([
        StateRecord('连携技-1-妮可', time.time()), StateRecord('连携技-2-比利', time.time()),
        StateRecord('快速支援-妮可', time.time())])
    reject = Mock(return_value=False)
    monkeypatch.setattr(device, 'tap', reject)
    publish = Mock()
    monkeypatch.setattr(battle.state_record_service, 'batch_update_states', publish)
    monkeypatch.setattr(battle.state_record_service, 'update_state', publish)
    args = ['比利'] if action == 'switch_by_name' else []
    assert getattr(battle, action)(*args) is False
    reject.assert_called_once()
    assert [i.agent.agent_name for i in battle.agent_context.team_info.agent_list] == ['安比', '妮可', '比利']
    # 切人前已按下的按键仍需松开。
    for published in publish.call_args_list:
        records = published.args[0]
        assert all(r.state_name.endswith('-松开') for r in (records if isinstance(records, list) else [records]))


def test_recheck_after_action_guard_denies_tap_and_hold(skills, monkeypatch):
    battle, ctx, device = skills
    for press in (False, True):
        checks = iter([True, False])
        monkeypatch.setattr(ctx.controller, 'battle_input_guard', lambda: next(checks))
        assert battle.special_attack(press=press) is False
    assert not device.events


def test_accepted_taps_still_rotate_and_release_after_block(skills, monkeypatch):
    battle, ctx, device = skills
    assert battle.switch_by_name('妮可') is not False
    assert battle.agent_context.team_info.agent_list[0].agent.agent_name == '妮可'
    monkeypatch.setattr(ctx.controller, 'battle_input_guard', lambda: False)
    battle.switch_next(release=True)
    assert device.events[-1][0] == 'release'


def test_round_counts_accepted_and_skipped_but_not_releases(skills, monkeypatch):
    battle, ctx, device = skills
    battle.normal_attack()
    battle.normal_attack(release=True)
    high = battle.action_counts.snapshot()
    battle.special_attack(press=True, press_time=.01)
    monkeypatch.setattr(device, 'tap', lambda key: False)
    assert battle.switch_next() is False
    monkeypatch.setattr(ctx.controller, 'battle_input_guard', lambda: False)
    assert battle.ultimate() is False
    assert high['sent'] == {'normal_attack': 1}
    assert battle.action_counts.snapshot() == {
        'index': high['index'], 'sent': {'normal_attack': 1, 'special_attack': 1},
        'skipped': {'switch_next': 1, 'ultimate': 1}}
    old = battle.action_counts
    battle.init_battle_context()
    old.add('dodge', True)
    assert battle.action_counts.snapshot() == {'index': high['index'] + 1, 'sent': {}, 'skipped': {}}
