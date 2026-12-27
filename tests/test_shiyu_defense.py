"""式舆防卫战的实帧菜单、进度、选队和结算回归。"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from test_lost_void_background_menus import operation
from zzz_od.application.shiyu_defense import shiyu_defense_app as app
from zzz_od.application.shiyu_defense import shiyu_defense_team_utils as team_utils
from zzz_od.application.shiyu_defense.shiyu_defense_app import ShiyuDefenseApp
from zzz_od.application.shiyu_defense.shiyu_defense_config import ShiyuDefenseTeamConfig
from zzz_od.application.shiyu_defense.shiyu_defense_team_utils import DefensePhaseTeamInfo, DefenseTeamSearcher
from zzz_od.config.team_config import PredefinedTeamInfo
from zzz_od.game_data.agent import DmgTypeEnum as Dmg


def fixture(op, name):
    path = Path(__file__).parent / 'fixtures' / name
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path.with_suffix('.png'))), cv2.COLOR_BGR2RGB)
    data = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    rows = []
    for item in data['result']['ocr']:
        x, y, w, h = item['rect']
        rows.append(SimpleNamespace(data=item['text'], center=Rect(x, y, x+w, y+h).center))
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    return rows


def pressed(op):
    return [c.args[0] for c in op.ctx.controller.btn_press.call_args_list]


def test_locked_critical_returns_to_world_without_playing_another_mode(monkeypatch):
    op = operation(ShiyuDefenseApp)
    back = Mock()
    back.return_value.execute.return_value = op.op_success('大世界-普通')
    monkeypatch.setattr(app, 'BackToNormalWorld', back)
    fixture(op, 'daily_map/compendium-shiyu-cards-top')
    assert op.open_critical().result == R.WAIT
    fixture(op, 'shiyu/sy-1')
    assert op.open_critical().result == R.WAIT
    result = op.open_critical()
    assert result.is_fail and '剧变节点' in result.status
    assert pressed(op) == ['xbox_dpad_down']
    back.return_value.execute.assert_called_once_with()


def test_critical_card_requires_its_own_focus_before_confirming():
    op = operation(ShiyuDefenseApp)
    rows = fixture(op, 'daily_map/compendium-shiyu-cards-top')
    next(row for row in rows if row.data == '纷争节点').data = '剧变节点'
    assert op.open_critical().result == R.WAIT
    assert pressed(op) == ['xbox_dpad_down']
    rows = fixture(op, 'shiyu/sy-1')
    next(row for row in rows if row.data == '纷争节点').data = '剧变节点'
    assert op.open_critical().is_success
    assert pressed(op) == ['xbox_dpad_down', 'xbox_a']


def test_unverified_category_never_sends_confirm():
    op = operation(ShiyuDefenseApp)
    fixture(op, 'daily_map/compendium-combat-tab-shiyu')
    assert op.open_critical().result == R.RETRY
    assert pressed(op) == []


def team_context(attributes, members=None, scores=('0', '0', '0')):
    teams = [PredefinedTeamInfo(idx, f'编队{idx+1}', '全配队通用', (members or {}).get(idx, []))
             for idx in attributes]
    configs = {idx: ShiyuDefenseTeamConfig(idx, attrs, True) for idx, attrs in attributes.items()}
    config = SimpleNamespace(get_config_by_team_idx=configs.get)
    results = {name: {score: []} if score is not None else {}
               for name, score in zip(app.ROOM_NAMES, scores)}
    return SimpleNamespace(
        current_instance_idx=0,
        run_context=SimpleNamespace(get_config=Mock(return_value=config)),
        team_config=SimpleNamespace(team_list=teams, get_team_by_idx=lambda idx:
                                    next((team for team in teams if team.idx == idx), None)),
        screen_loader=SimpleNamespace(get_area=lambda _template, name: SimpleNamespace(rect=name)),
        ocr=SimpleNamespace(crop_and_run_ocr=lambda _screen, rect: results.get(rect, {})),
    )


def test_each_candidate_is_scored_independently():
    phase = DefensePhaseTeamInfo([Dmg.ELECTRIC, Dmg.UNKNOWN], [Dmg.ICE])
    for attribute, expected in [(Dmg.ELECTRIC, 1), (Dmg.ICE, -1), (Dmg.UNKNOWN, 0), (Dmg.FIRE, 0)]:
        phase.cal_score(ShiyuDefenseTeamConfig(0, [attribute]))
        assert phase.score == expected


def test_resisted_teams_still_produce_a_valid_assignment():
    ctx = team_context({0: [Dmg.FIRE], 1: [Dmg.FIRE]})
    teams = DefenseTeamSearcher(ctx, [DefensePhaseTeamInfo([], [Dmg.FIRE]) for _ in range(2)]).search()
    assert len(teams) == 2 and sum(t.score for t in teams) == -2


def test_choose_best_compatible_preset_ids_with_shared_agent():
    ctx = team_context({1: [Dmg.FIRE], 3: [Dmg.ICE], 4: [Dmg.ETHER], 6: [Dmg.ICE]},
                       {1: ['shared'], 3: ['shared'], 4: ['ether'], 6: ['ice']})
    phases = [DefensePhaseTeamInfo([attr], []) for attr in (Dmg.ICE, Dmg.FIRE, Dmg.ETHER)]
    result = DefenseTeamSearcher(ctx, phases).search()
    assert [t.team_idx for t in result] == [6, 1, 4]
    assert sum(t.score for t in result) == 3


def test_no_solution_with_duplicate_agents():
    ctx = team_context({0: [], 1: []}, {0: ['same'], 1: ['same']})
    assert DefenseTeamSearcher(ctx, [DefensePhaseTeamInfo([], []) for _ in range(2)]).search() == []


def test_multi_room_preserves_scores_and_allocates_all_unfinished_rooms():
    ctx = team_context({0: [], 1: []}, scores=('0', '12,300', '0'))
    result = team_utils.calc_teams_for_multi_room(ctx, None, '式舆防卫战-三间选择', 3)
    assert [t.team_idx for t in result] == [0, -1, 1]


@pytest.mark.parametrize('score', [None, '', '未知', '6/7', '987?', '8,00'])
def test_unreadable_room_score_is_not_a_win(score):
    ctx = team_context({0: [], 1: [], 2: []}, scores=('100', '200', score))
    assert team_utils.calc_teams_for_multi_room(ctx, None, '式舆防卫战-三间选择', 3) == []


def test_multi_room_missing_teams_cannot_reuse_team_zero():
    ctx = team_context({0: [], 1: []})
    assert team_utils.calc_teams_for_multi_room(ctx, None, '式舆防卫战-三间选择', 3) == []

def shiyu_operation(numbers=(1, 2), limit=3):
    op = operation(ShiyuDefenseApp)
    op.ctx.team_config = team_context({0: [], 1: []}).team_config
    op.config = SimpleNamespace(critical_max_node_idx=limit, team_list=[],
                                critical_team_1=numbers[0], critical_team_2=numbers[1])
    op.current_node_idx = 1
    op.run_record = Mock()
    return op


def at_frame(op, name, method):
    fixture(op, 'shiyu/' + name)
    return getattr(op, method)()


def test_live_critical_card_to_first_two_teams():
    op = shiyu_operation()
    assert at_frame(op, 'overview', 'open_critical').result == R.WAIT
    assert at_frame(op, 'overview-action', 'open_critical').is_success
    assert at_frame(op, 'transport', 'wait_loading').result == R.WAIT
    assert op.wait_loading().result == R.RETRY
    assert at_frame(op, 'nodes', 'wait_loading').is_success
    assert op.choose_node_idx().result == R.WAIT
    assert op.choose_node_idx().result == R.WAIT
    assert at_frame(op, 'nodes-right', 'choose_node_idx').result == R.WAIT
    assert at_frame(op, 'nodes-left', 'choose_node_idx').is_success
    assert op.config.critical_max_node_idx == 3
    assert pressed(op) == ['xbox_a'] * 3 + ['xbox_dpad_right', 'xbox_dpad_left', 'xbox_a']
    assert at_frame(op, 'first-right', 'check_weakness').result == R.WAIT
    assert at_frame(op, 'first', 'check_weakness').status == '角色头像'
    assert [t.team_idx for t in op.phase_team_list] == [0, 1]
    for name in ('team', 'presets', 'preset1-confirm', 'preset2-focus', 'preset2-confirm'):
        assert at_frame(op, name, 'choose_team').result == R.WAIT, name
    assert op.choose_team().result == R.RETRY
    assert at_frame(op, 'ready', 'choose_team').is_success
    assert pressed(op)[6:] == ['xbox_dpad_left', 'xbox_a', 'xbox_x', 'xbox_a',
                               'xbox_dpad_right', 'xbox_a', 'xbox_start']
    op.ctx.controller.click.assert_not_called()


def squad_checkpoint(monkeypatch):
    op = shiyu_operation()
    op.ctx.current_instance_idx = 1
    op.current_node_idx = 2
    op.phase_team_list = team_utils.fixed_teams(op.ctx, [1, 2])
    op._selector = app.shiyu.DoublePresetSelector([], [0, 1])
    op._selector.submitted = True
    monkeypatch.setattr(app.dry_run, 'stop_before', lambda: {'出战'})
    assert at_frame(op, 'ready', 'choose_team').is_success
    op._resumed_squad = op._verified_squad
    op._verified_squad = op._resume_check = None
    op.phase_team_list = []
    assert op._resumed_squad.leaders == ('克拉蕾', '佩洛伊斯')
    assert op.tp().status == '接手双队防线'
    return op


def defense_dialog(rows, title):
    # 12 月 27 日实机的关卡详情标题、节点和返回按钮。
    rows[:] = [SimpleNamespace(data=text, center=Rect(*box).center) for text, box in (
        ('关卡详情', (418, 216, 542, 258)), (title, (438, 312, 610, 339)), ('返回', (964, 945, 1006, 967)))]


def test_resume_shiyu_revalidates_leaders_node_and_live_roster(monkeypatch):
    op = squad_checkpoint(monkeypatch)
    rows = fixture(op, 'shiyu/ready')
    next(r for r in rows if r.data == '妮可').data = '挽昼'
    next(r for r in rows if r.data == '等级1').data = '等级60'
    assert op.resume_formation().result == R.WAIT
    assert op.resume_formation().result == R.RETRY
    defense_dialog(rows, '剧变节点第二防线')
    assert op.resume_formation().result == R.WAIT
    assert op.resume_formation().result == R.RETRY
    rows = fixture(op, 'shiyu/ready')
    assert op.resume_formation().is_success
    assert op._verified_squad is op._resumed_squad
    assert [t.team_idx for t in op.phase_team_list] == [0, 1]
    next(r for r in rows if r.data == '佩洛伊斯').data = '丽娜'
    assert op.deploy().result == R.RETRY
    assert pressed(op) == ['xbox_y', 'xbox_b']


def test_shiyu_owns_only_the_requested_info_popup(monkeypatch):
    from src.navigation import popups
    op = squad_checkpoint(monkeypatch)
    assert op.resume_formation().result == R.WAIT
    monkeypatch.setattr(popups, 'dismiss_startup_popup', lambda op: None)
    monkeypatch.setattr(popups, 'confirm_game_data_updated', lambda op: None)
    monkeypatch.setattr(popups, 'info_popup', lambda *args: (None, '关卡详情'))
    assert popups.dismiss_info_popup(op) is None
    op._resume_check = '返回'
    assert popups.dismiss_info_popup(op) is None
    assert pressed(op) == ['xbox_y']
    monkeypatch.setattr(popups, 'info_popup', lambda *args: (None, '活动公告'))
    assert popups.dismiss_info_popup(op).result == R.WAIT
    assert pressed(op) == ['xbox_y', 'xbox_b']


def test_resume_shiyu_rejects_wrong_node_before_back(monkeypatch):
    op = squad_checkpoint(monkeypatch)
    rows = fixture(op, 'shiyu/ready')
    assert op.resume_formation().result == R.WAIT
    defense_dialog(rows, '剧变节点第一防线')
    assert op.resume_formation().is_fail
    assert op.deploy().is_fail
    assert pressed(op) == ['xbox_y']


@pytest.mark.parametrize('change', ['instance', 'max_node', 'preset', 'expiry', 'auto', 'pad', 'leader', 'roster'])
def test_resume_shiyu_refuses_stale_or_unrelated_squad(monkeypatch, change):
    op = squad_checkpoint(monkeypatch)
    rows = fixture(op, 'shiyu/ready')
    if change == 'instance':
        op.ctx.current_instance_idx = 2
    elif change == 'max_node':
        op.config.critical_max_node_idx = 1
    elif change == 'preset':
        op.config.critical_team_2 = 3
    elif change == 'expiry':
        from dataclasses import replace
        op._resumed_squad = replace(op._resumed_squad, created=op._resumed_squad.created - 601)
    elif change == 'auto':
        op.config.team_list = [SimpleNamespace(for_critical=True)]
    elif change == 'pad':
        op.ctx.controller.background_mode = False
    elif change == 'leader':
        next(r for r in rows if r.data == '克拉蕾').data = '丽娜'
    elif change == 'roster':
        next(r for r in rows if r.data == '6/6').data = '5/6'
    assert op.resume_formation().result in (R.FAIL, R.RETRY)
    assert pressed(op) == []


def test_occupied_slots_are_rechecked_and_unchanged_frames_do_not_toggle_the_selection():
    op = shiyu_operation()
    assert at_frame(op, 'first', 'check_weakness').is_success
    assert at_frame(op, 'ready', 'choose_team').result == R.WAIT
    assert op.choose_team().result == R.RETRY
    assert at_frame(op, 'presets', 'choose_team').result == R.WAIT
    assert op.choose_team().result == R.RETRY
    assert at_frame(op, 'ready', 'choose_team').result == R.RETRY
    assert pressed(op) == ['xbox_a', 'xbox_x', 'xbox_a']


def test_wrong_team_order_rejected_and_no_social_or_edit_action():
    op = shiyu_operation(numbers=(2, 1))
    assert at_frame(op, 'first', 'check_weakness').is_success
    assert at_frame(op, 'team', 'choose_team').result == R.WAIT
    assert at_frame(op, 'presets', 'choose_team').result == R.WAIT
    assert at_frame(op, 'preset2-focus', 'choose_team').is_fail
    assert pressed(op) == ['xbox_a', 'xbox_x', 'xbox_dpad_right']


@pytest.mark.parametrize('numbers', [(1, 1), (0, 2), (-3, 1), (1, 21), (1, None), ('1', 2), (1, 3)])
def test_invalid_or_missing_preset_cannot_enter_deployment(numbers):
    op = shiyu_operation(numbers=numbers)
    assert at_frame(op, 'first', 'check_weakness').is_fail
    assert pressed(op) == []


def test_second_team_must_be_selected_and_have_three_agents_before_start():
    op = shiyu_operation()
    for name, method in [('first', 'check_weakness'), ('team', 'choose_team'),
                         ('presets', 'choose_team'), ('preset1-confirm', 'choose_team')]:
        at_frame(op, name, method)
    rows = fixture(op, 'shiyu/preset2-focus')
    next(row for row in rows if row.data == '50').data = ''
    assert op.choose_team().result == R.RETRY
    assert pressed(op) == ['xbox_a', 'xbox_x', 'xbox_a', 'xbox_dpad_right']


@pytest.mark.parametrize('values, expected', [
    (['5'], None), (['215'], None), (['剧变节点', '2 / 5'], (2, 5)),
    (['剧变节点1／5'], (1, 5)), (['2/5', '3/5'], None), (['6/5'], None),
    (['0/0'], None), (['0/5 其他'], None), (['5/5'], (5, 5)), ([], None)])
def test_critical_progress_requires_an_unambiguous_fraction(values, expected):
    assert app.shiyu.parse_progress(values) == expected


def test_live_fraction_misread_as_215_requires_slash_and_five_nodes_twice():
    op = shiyu_operation(limit=2)
    op._awaiting_node = 2
    fixture(op, 'shiyu/second-earned')
    assert op.choose_node_idx().result == R.WAIT
    op.run_record.add_node_finished.assert_not_called()
    assert op.choose_node_idx().status == op.STATUS_ALL_FINISHED
    op.run_record.add_node_finished.assert_called_once_with(2)
    assert op.claim_reward().result == R.WAIT
    assert pressed(op) == ['xbox_x']


def test_progress_does_not_guess_missing_slash_conflicting_digits_or_layout():
    op = shiyu_operation(limit=2)
    for y, x in ((891, 586), (490, 1320)):
        fixture(op, 'shiyu/second-earned')
        op.last_screenshot[y:y+160, x:x+160] = 0
        assert op.choose_node_idx().result == R.RETRY
    rows = fixture(op, 'shiyu/second-earned')
    rows.append(SimpleNamespace(data='3/5', center=Rect(548, 883, 638, 935).center))
    assert op.choose_node_idx().result == R.RETRY
    assert pressed(op) == []


def test_invalid_or_unstable_progress_never_assumes_completion_or_replays():
    op = shiyu_operation(limit=1)
    rows = fixture(op, 'shiyu/nodes-left')
    count = next(r for r in rows if r.data == '0/5')
    count.data = '5'
    assert op.choose_node_idx().result == R.RETRY
    count.data = '1/5'
    assert op.choose_node_idx().result == R.WAIT
    count.data = '0/5'
    assert op.choose_node_idx().result == R.WAIT
    count.data = '1/5'
    assert op.choose_node_idx().result == R.WAIT
    assert op.choose_node_idx().status == op.STATUS_ALL_FINISHED
    assert op.config.critical_max_node_idx == 1
    assert pressed(op) == []


def test_wrong_stage_does_not_open_team_editor():
    op = shiyu_operation()
    op.current_node_idx = 2
    assert at_frame(op, 'first', 'check_weakness').result == R.RETRY
    assert pressed(op) == []


@pytest.mark.parametrize('target, frame_name', [(7, 'preset7'), (19, 'preset-scroll')])
def test_scrolled_empty_presets_fail_without_edit_or_confirmation(target, frame_name):
    op = shiyu_operation(numbers=(target, 2))
    op.ctx.team_config = team_context({i: [] for i in range(20)}).team_config
    assert at_frame(op, 'first', 'check_weakness').is_success
    assert at_frame(op, 'team', 'choose_team').result == R.WAIT
    result = at_frame(op, frame_name, 'choose_team')
    assert result.is_fail and f'{target} 为空' in result.status
    assert pressed(op) == ['xbox_a', 'xbox_x']


def test_cleared_first_phase_and_visible_prizes_checked_before_next_node():
    op = shiyu_operation(limit=2)
    assert at_frame(op, 'result', 'to_next_node').status == '重新核验进度'
    assert at_frame(op, 'nodes', 'choose_node_idx').result == R.WAIT
    assert op.choose_node_idx().result == R.RETRY
    op.run_record.add_node_finished.assert_not_called()
    assert at_frame(op, 'after-return', 'choose_node_idx').result == R.WAIT
    assert op.choose_node_idx().status == '有待领取奖励'
    op.run_record.add_node_finished.assert_called_once_with(1)
    assert op.claim_reward().result == R.WAIT
    assert op.claim_reward().result == R.RETRY
    assert at_frame(op, 'prize', 'claim_reward').result == R.WAIT
    assert op.claim_reward().result == R.RETRY
    assert at_frame(op, 'prize-received', 'claim_reward').result == R.WAIT
    assert op.claim_reward().result == R.RETRY
    assert at_frame(op, 'prize-done', 'claim_reward').is_success
    assert at_frame(op, 'after-return', 'close_reward').result == R.RETRY
    assert at_frame(op, 'nodes-claimed', 'close_reward').status == '继续挑战'
    assert op.choose_node_idx().result == R.WAIT
    assert op.choose_node_idx().is_success
    assert op.current_node_idx == 2
    assert at_frame(op, 'second', 'check_weakness').is_success
    assert pressed(op) == ['xbox_b', 'xbox_x', 'xbox_x', 'xbox_a', 'xbox_b', 'xbox_a', 'xbox_a']


def test_node_limit_ignores_next_stage_shortcut_and_does_not_press_prize_when_claimed():
    op = shiyu_operation(limit=1)
    assert at_frame(op, 'nodes-claimed', 'choose_node_idx').result == R.WAIT
    assert op.choose_node_idx().status == op.STATUS_ALL_FINISHED
    assert op.claim_reward().is_success
    assert op.close_reward().status == '已确认奖励状态'
    assert pressed(op) == []


def test_defeat_or_missing_objective_never_marks_completion():
    op = shiyu_operation()
    rows = fixture(op, 'shiyu/result')
    next(row for row in rows if row.data == '1/1' and row.center.y > 790).data = '0/1'
    assert op.to_next_node().result == R.RETRY
    op.run_record.add_node_finished.assert_not_called()
    assert pressed(op) == []


def battle_operation():
    op = operation(app.ShiyuDefenseBattle)
    op.ctx.battle_assistant_config = SimpleNamespace(screenshot_interval=.02)
    op.ctx.auto_battle_context = Mock(last_check_end_result=None)
    op.ctx.auto_battle_context.check_battle_state.return_value = True
    op.ctx.auto_battle_context.is_normal_attack_btn_available.return_value = True
    op.no_countdown_start_time = None
    op.expect_portal = True
    op._portal_sent = False
    op._portal_steps = op._portal_turns = op.move_times = 0
    op.last_screenshot_time = 1
    return op


@pytest.mark.parametrize('name', ['phase1-marker', 'phase2-marker'])
def test_live_start_uses_decimal_distance_and_waits_for_countdown(name):
    op = battle_operation()
    assert at_frame(op, name, 'wait_battle_screen').is_success
    assert op.start_move().result == R.WAIT
    assert op.ctx.controller.move_w.call_args.kwargs['press_time'] == pytest.approx(3.5, abs=.05)
    op.ctx.auto_battle_context.start_auto_battle.assert_not_called()
    assert at_frame(op, name.replace('marker', 'battle'), 'start_move').is_success
    op.ctx.auto_battle_context.start_auto_battle.assert_called_once()


def test_live_timer_drives_progress_only_for_valid_battle_digits(monkeypatch):
    from src.runtime import stage_watchdog
    from src.navigation import shiyu
    monitor = Mock()
    monkeypatch.setattr(stage_watchdog, 'active', monitor)
    op = battle_operation()
    assert at_frame(op, 'phase1-battle', 'auto_battle').result == R.WAIT
    monitor.countdown.assert_called_once_with(op, 590)
    op.last_screenshot_time = 3
    assert at_frame(op, 'phase2-battle', 'auto_battle').result == R.WAIT
    monitor.countdown.assert_called_with(op, 509)
    op.last_screenshot[79:108, 1626:1650] = 0
    assert shiyu.countdown_seconds(op.last_screenshot) is None
    op.last_screenshot_time = 5
    at_frame(op, 'phase1-clear', 'auto_battle')
    assert monitor.countdown.call_count == 2


def test_boss_health_bar_shifts_live_countdown_without_ending_wave():
    op = battle_operation()
    path = Path(__file__).parent / 'fixtures' / 'shiyu' / 'boss-countdown.png'
    op.last_screenshot[25:192, 1050:1888] = cv2.imread(str(path))[:, :, ::-1]
    op.no_countdown_start_time = 1
    op.last_screenshot_time = 8
    assert app.shiyu.countdown_seconds(op.last_screenshot) == 534
    assert op.auto_battle().result == R.WAIT
    assert op.no_countdown_start_time is None
    op.ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    assert op.move_after_battle().status == '返回战斗'
    assert pressed(op) == []
    op.last_screenshot[159:188, 1672:1676] = 0
    assert not app.shiyu.countdown_visible(op.last_screenshot)
    assert app.shiyu.countdown_seconds(op.last_screenshot) is None


def test_obscured_timer_and_live_boss_do_not_trigger_portal_or_fake_progress(monkeypatch):
    from src.runtime import stage_watchdog
    monitor = Mock()
    monkeypatch.setattr(stage_watchdog, 'active', monitor)
    op = battle_operation()
    path = Path(__file__).parent / 'fixtures' / 'shiyu' / 'boss-countdown.png'
    op.last_screenshot[25:100, 1050:1888] = cv2.imread(str(path))[:75, :, ::-1]
    op.no_countdown_start_time = 1
    op.last_screenshot_time = 8
    assert op.auto_battle().result == R.WAIT
    assert op.no_countdown_start_time is None
    monitor.countdown.assert_not_called()
    op.ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    assert op.move_after_battle().status == '返回战斗'
    assert pressed(op) == []


def test_live_portal_interaction_happens_once_and_requires_phase_two_arrival():
    op = battle_operation()
    assert at_frame(op, 'phase1-battle', 'auto_battle').result == R.WAIT
    op.last_screenshot_time = 3
    assert at_frame(op, 'phase1-clear', 'auto_battle').result == R.WAIT
    op.last_screenshot_time = 9
    assert op.auto_battle().status == op.STATUS_NEED_SPECIAL_MOVE
    assert op.move_after_battle().result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.kwargs['press_time'] == pytest.approx(.18, abs=.02)
    assert at_frame(op, 'phase1-turn1', 'move_after_battle').result == R.WAIT
    assert op.ctx.controller.move_w.call_args.kwargs['press_time'] == pytest.approx(1.15)
    assert at_frame(op, 'phase1-exit', 'move_after_battle').result == R.WAIT
    assert at_frame(op, 'phase1-portal', 'move_after_battle').result == R.WAIT
    assert op.move_after_battle().result == R.WAIT
    assert at_frame(op, 'phase2-marker', 'move_after_battle').status == op.STATUS_TO_NEXT_PHASE
    assert pressed(op) == ['xbox_rs_left', 'xbox_rs_left', 'xbox_a']


def test_real_portal_with_missing_decimal_approaches_briefly_without_interacting():
    op = battle_operation()
    op.ctx.ocr_service = Mock()
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        SimpleNamespace(data='143m', center=Rect(1021, 343, 1097, 371).center)]
    crop = cv2.imread(str(Path(__file__).parent / 'fixtures' / 'shiyu' / 'portal-crop.png'))[:, :, ::-1]
    op.last_screenshot[85:425:2, 860:1460:2] = crop
    assert app.shiyu.marker(op, op.last_screenshot) is None
    assert app.shiyu.distant_portal_x(op.last_screenshot) == pytest.approx(1115, abs=5)
    assert op.move_after_battle().result == R.WAIT
    assert pressed(op) == ['xbox_rs_right']
    assert .05 < op.ctx.controller.btn_press.call_args.kwargs['press_time'] < .1
    op.last_screenshot[85:425:2, 200:800:2] = crop
    assert app.shiyu.distant_portal_x(op.last_screenshot) is None
    op.last_screenshot[:] = 0
    op.last_screenshot[85:425:2, 710:1310:2] = crop
    assert op.move_after_battle().result == R.WAIT
    assert op.ctx.controller.move_w.call_args.kwargs['press_time'] == pytest.approx(.5)
    assert pressed(op) == ['xbox_rs_right']


def test_distant_portal_cannot_replace_hud_or_countdown():
    op = battle_operation()
    for name in ('phase1-battle', 'phase2-marker', 'phase1-exit', 'phase1-clear'):
        fixture(op, 'shiyu/' + name)
        assert app.shiyu.distant_portal_x(op.last_screenshot) is None
    assert app.shiyu.distant_portal_x(None) is None
    assert app.shiyu.distant_portal_x(op.last_screenshot[:, :, 0]) is None


def test_missing_distance_and_hud_never_count_as_phase_end():
    op = battle_operation()
    op.ctx.ocr_service = Mock()
    op.ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    assert op.move_after_battle().result == R.WAIT
    op._portal_steps = 32
    assert op.move_after_battle().is_fail
    assert pressed(op) == []


def test_no_timer_on_second_team_does_not_start_portal_search():
    op = battle_operation()
    op.expect_portal = False
    op.last_screenshot_time = 20
    op.no_countdown_start_time = 10
    assert at_frame(op, 'phase1-clear', 'auto_battle').result == R.WAIT
    op.ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    op.ctx.auto_battle_context.check_battle_state.return_value = False
    assert at_frame(op, 'result', 'auto_battle').status == '战斗结束-退出'


def test_retreat_and_unrelated_battle_outputs_are_not_wins():
    op = battle_operation()
    for label in ('普通战斗-撤退', '其他结算'):
        op.ctx.auto_battle_context.last_check_end_result = label
        assert op.auto_battle().is_fail
    assert op.ctx.auto_battle_context.stop_auto_battle.call_count == 2


def init_network(op):
    op._node_map = {}
    op._node_edges_map = {}
    op.need_check_game_win = False
    op._init_network()
    return op


def test_shiyu_network_routes_failures_and_progress_without_fallthrough():
    op = init_network(shiyu_operation())
    assert op._start_node.cn == '传送'
    for source, status, dest in (
        ('传送', None, '核验剧变节点'),
        ('核验剧变节点', None, '等待画面加载'),
        ('等待画面加载', None, '选择节点'),
        ('选择节点', op.STATUS_ALL_FINISHED, '领取奖励'),
        ('选择节点', '有待领取奖励', '领取奖励'),
        ('选择节点', '已选择剧变节点 02', '识别弱点并计算配队'),
        ('识别弱点并计算配队', '角色头像', '选择配队'),
        ('识别弱点并计算配队', '多间模式', '多间-选择房间'),
        ('多间-选择房间', op.STATUS_ALL_ROOMS_COMPLETE, '多间-返回主界面'),
        ('下一节点', '重新核验进度', '选择节点'),
        ('关闭奖励', '继续挑战', '选择节点'),
        ('关闭奖励', '已确认奖励状态', '结束后返回'),
    ):
        op._current_node = op._node_map[source]
        assert op._get_next_node(op.round_success(status)).cn == dest
    for source in ('选择节点', '多间-战斗', '自动战斗', '下一节点'):
        op._current_node = op._node_map[source]
        assert op._get_next_node(op.round_fail('战斗失败')) is None
    battle = init_network(battle_operation())
    battle._current_node = battle._node_map['战斗后移动']
    assert battle._get_next_node(battle.round_success(battle.STATUS_TO_NEXT_PHASE)) is None


def test_two_phases_use_matching_presets_and_record_only_updated_progress(monkeypatch):
    op = shiyu_operation()
    assert at_frame(op, 'first', 'check_weakness').is_success
    op.phase_idx = 0
    battle = Mock(STATUS_TO_NEXT_PHASE='下一阶段')
    battle.return_value.execute.side_effect = [
        op.op_success('下一阶段'), op.op_success('战斗结束-退出')]
    monkeypatch.setattr(app, 'ShiyuDefenseBattle', battle)
    assert op.shiyu_battle().result == R.WAIT
    assert op.shiyu_battle().status == op.STATUS_NEXT_NODE
    assert [c.args[1] for c in battle.call_args_list] == [0, 1]
    assert [c.kwargs['expect_portal'] for c in battle.call_args_list] == [True, False]
    op.run_record.add_node_finished.assert_not_called()


@pytest.mark.parametrize('phase', [0, 1])
def test_failed_battle_is_reported_to_caller_without_updating_progress(monkeypatch, phase):
    op = shiyu_operation()
    assert at_frame(op, 'first', 'check_weakness').is_success
    op.phase_idx = phase
    battle = Mock()
    battle.return_value.execute.return_value = op.op_fail('挑战撤退')
    monkeypatch.setattr(app, 'ShiyuDefenseBattle', battle)
    result = op.shiyu_battle()
    assert result.is_fail and result.status == '挑战撤退'
    op.run_record.add_node_finished.assert_not_called()


def test_deploy_requires_another_six_agent_frame(monkeypatch):
    op = shiyu_operation()
    deploy = Mock()
    deploy.return_value.execute.return_value = op.op_success()
    monkeypatch.setattr(app, 'Deploy', deploy)
    assert at_frame(op, 'team', 'deploy').result == R.RETRY
    rows = fixture(op, 'shiyu/ready')
    last_level = next(row for row in rows if row.data == '等级1')
    last_level.data = ''
    assert op.deploy().result == R.RETRY
    deploy.assert_not_called()
    last_level.data = '等级1'
    assert op.deploy().is_success
    deploy.assert_called_once_with(op.ctx)


def test_multi_room_keeps_prior_scores_and_never_confirms_reset():
    op = shiyu_operation()
    op.current_node_idx = 5
    op.ctx = team_context({0: [], 1: []}, scores=('0', '8423', '0'))
    op.config.team_list = [ShiyuDefenseTeamConfig(0, [], True)]
    op.ctx.controller = Mock(background_mode=False)
    op.round_by_find_area = Mock(return_value=op.round_success('本期最佳总分'))
    op.round_by_click_area = Mock()
    assert op.check_weakness().status == '多间模式'
    assert [team.team_idx for team in op.room_teams] == [0, -1, 1]
    op.round_by_click_area.assert_not_called()
    op.ctx.controller.click.assert_not_called()


def test_multi_room_keeps_preset_until_score_is_visible(monkeypatch):
    op = shiyu_operation()
    op.current_node_idx = 5
    op.current_room_idx = 0
    op.ctx = team_context({1: []}, scores=('0', '8423', '12'))
    op.config.team_list = [ShiyuDefenseTeamConfig(1, [], True)]
    op.ctx.controller = Mock(background_mode=False)
    op.round_by_find_area = Mock(return_value=op.round_success('本期最佳总分'))
    assert op.check_weakness().status == '多间模式'
    choose = Mock()
    choose.return_value.execute.return_value = op.op_fail('选择失败')
    monkeypatch.setattr(app, 'ChoosePredefinedTeam', choose)
    result = op.multi_room_wait_prepare()
    assert result.is_fail and result.status == '选择失败'
    deploy = Mock()
    deploy.return_value.execute.return_value = op.op_success()
    monkeypatch.setattr(app, 'Deploy', deploy)
    assert op.multi_room_deploy().is_success
    assert op.room_teams[0].team_idx == 1
    battle = Mock()
    battle.return_value.execute.return_value = op.op_fail('战斗失败')
    monkeypatch.setattr(app, 'ShiyuDefenseBattle', battle)
    assert op.multi_room_battle().is_fail
    battle.assert_called_once_with(op.ctx, 1)
    battle.return_value.execute.return_value = op.op_success('战斗结束-退出')
    assert op.multi_room_battle().is_success
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    assert op.multi_room_exit().result == R.WAIT
    assert op.multi_room_exit().result == R.RETRY
    op.run_record.add_node_finished.assert_not_called()
    assert op.room_teams[0].team_idx == 1
    op.ctx.ocr.crop_and_run_ocr = lambda screen, rect: {'10,000': []}
    assert op.multi_room_exit().status == op.STATUS_ROOM_COMPLETE
    assert op.room_teams[0].team_idx == -1
    assert op.multi_room_select().status == op.STATUS_ALL_ROOMS_COMPLETE
    op.run_record.add_node_finished.assert_called_once_with(5)
    op.round_by_find_and_click_area.assert_called_once()


def test_multi_room_incomplete_data_never_reports_all_rooms_finished():
    op = shiyu_operation()
    op.room_teams = []
    assert op.multi_room_select().is_fail
    op.run_record.add_node_finished.assert_not_called()


def test_run_history_cannot_hide_failed_or_stale_status():
    record = object.__new__(app.ShiyuDefenseRunRecord)
    record.config = SimpleNamespace(critical_max_node_idx=1)
    record.data = {'critical_history': [1]}
    record.run_status = record.STATUS_FAIL
    record._should_reset_by_dt = lambda: False
    assert record.run_status_under_now == record.STATUS_FAIL
    record._should_reset_by_dt = lambda: True
    assert record.run_status_under_now == record.STATUS_WAIT


def test_failed_portal_navigation_does_not_click_unverified_exit():
    op = battle_operation()
    op.battle_fail = None
    op._previous_round_result = op.round_fail('传送门不可用')
    result = op.voluntary_exit()
    assert result.is_fail and result.status == '传送门不可用'
    op.ctx.controller.click.assert_not_called()
    assert pressed(op) == []


def three_room_operation(scores=('0', '0', '0')):
    op = shiyu_operation()
    op.current_node_idx = 5
    op.config.critical_team_3 = 3
    ctx = team_context({0: [], 1: [], 2: []}, scores=scores)
    op.ctx.ocr, op.ctx.team_config, op.ctx.screen_loader = ctx.ocr, ctx.team_config, ctx.screen_loader
    op.round_by_find_area = Mock(return_value=op.round_success('本期最佳总分'))
    op.round_by_click_area = Mock()
    rows = [SimpleNamespace(data=text, center=SimpleNamespace(x=x, y=y)) for x, y, text in (
        (200, 235, '本期最佳总分'), (1333, 244, '推荐属性'), (1333, 462, '推荐属性'),
        (1333, 688, '推荐属性'), (1585, 1027, '选择'), (1330, 1027, '重置全部'))]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: rows)
    return op, rows


def test_last_node_waits_for_all_three_room_labels_before_acting():
    op, rows = three_room_operation()
    third = rows.pop(3)
    assert op.check_weakness().result == R.RETRY
    assert pressed(op) == []
    rows.append(third)
    assert op.check_weakness().status == '多间模式'
    assert [t.team_idx for t in op.room_teams] == [0, 1, 2]
    assert op.multi_room_select().result == R.RETRY
    op.round_by_click_area.assert_not_called()
    assert pressed(op) == []


def test_room_confirmation_requires_target_highlight_and_zero_score():
    op, rows = three_room_operation(scores=('1000', '0', '231'))
    assert op.check_weakness().status == '多间模式'
    assert [t.team_idx for t in op.room_teams] == [-1, 1, -1]
    cv2.rectangle(op.last_screenshot, (790, 218), (1770, 414), (220, 187, 0), 3)
    assert op.multi_room_select().result == R.WAIT
    op.last_screenshot.fill(0)
    cv2.rectangle(op.last_screenshot, (790, 445), (1770, 635), (220, 187, 0), 3)
    assert op.multi_room_select().is_success
    assert pressed(op) == ['xbox_dpad_down', 'xbox_a']
    op.ctx.ocr.crop_and_run_ocr = lambda screen, rect: {'623': []}
    assert op.multi_room_select().result == R.RETRY
    assert pressed(op) == ['xbox_dpad_down', 'xbox_a']


def test_known_empty_third_preset_only_blocks_an_unfinished_third_room():
    op, _ = three_room_operation()
    op._selector = SimpleNamespace(empty_presets={2})
    result = op.check_weakness()
    assert result.is_fail and '第三间' in result.status and '为空' in result.status
    op.ctx.ocr.crop_and_run_ocr = lambda screen, rect: {'623' if rect == '第三间' else '0': []}
    assert op.check_weakness().status == '多间模式'
    assert [t.team_idx for t in op.room_teams] == [0, 1, -1]
    assert pressed(op) == []


def test_fifth_node_can_still_use_dual_layout_only_after_title_verification():
    op = shiyu_operation()
    op.current_node_idx = 5
    rows = fixture(op, 'shiyu/first')
    assert op.check_weakness().result == R.RETRY
    next(row for row in rows if row.data.startswith('剧变节点')).data = '剧变节点第五防线'
    assert op.check_weakness().status == '角色头像'
    assert pressed(op) == ['xbox_a']


def test_single_room_selector_checks_selected_marker_and_three_agent_roster():
    op, _ = three_room_operation()
    op._room_selector = app.shiyu.RoomPresetSelector(op.ctx.team_config.team_list, 0)
    fixture(op, 'hdd/deployment')
    assert op.multi_room_wait_prepare().result == R.WAIT
    fixture(op, 'daily_map/predefined-team-list')
    assert op.multi_room_wait_prepare().result == R.WAIT
    assert op.multi_room_wait_prepare().result == R.RETRY
    rows = fixture(op, 'hdd/deployment')
    assert op.multi_room_wait_prepare().result == R.RETRY
    next(row for row in rows if row.data == '2/2').data = '3/3'
    assert op.multi_room_wait_prepare().status == '预备编队完成'
    assert pressed(op) == ['xbox_x', 'xbox_start']


def test_fixed_teams_reject_conflicting_agents_even_with_distinct_preset_numbers():
    ctx = team_context({0: [], 1: [], 2: []}, {0: ['same'], 2: ['same']})
    assert team_utils.fixed_teams(ctx, [1, 2, 3]) == []
    assert team_utils.fixed_teams(ctx, [1, 2, 2]) == []
    assert [t.team_idx for t in team_utils.fixed_teams(ctx, [2, 1])] == [1, 0]


def test_auto_search_accepts_unknown_tags_only_as_neutral():
    ctx = team_context({0: [Dmg.UNKNOWN], 1: [Dmg.ELECTRIC]})
    phases = [DefensePhaseTeamInfo([Dmg.UNKNOWN], []), DefensePhaseTeamInfo([Dmg.ELECTRIC], [])]
    result = DefenseTeamSearcher(ctx, phases).search()
    assert [t.score for t in result] == [0, 1]


def test_live_loaded_presets_remember_empty_slots_for_third_room():
    op, _ = three_room_operation()
    op.current_node_idx = 1
    assert at_frame(op, 'first', 'check_weakness').is_success
    assert at_frame(op, 'team', 'choose_team').result == R.WAIT
    assert at_frame(op, 'presets', 'choose_team').result == R.WAIT
    assert 2 in op._selector.empty_presets
    assert {0, 1}.isdisjoint(op._selector.empty_presets)


def test_repeated_unfocused_category_waits_instead_of_confirming_twice():
    op = shiyu_operation()
    assert at_frame(op, 'overview', 'open_critical').result == R.WAIT
    assert op.open_critical().result == R.RETRY
    assert pressed(op) == ['xbox_a']


def test_cancel_rejected_presets_exits_without_saving_or_losing_failure(monkeypatch):
    op = shiyu_operation()
    op._previous_round_result = op.round_fail('预备编队 3 为空')
    back = Mock()
    back.return_value.execute.return_value = op.op_success('大世界-普通')
    monkeypatch.setattr(app, 'BackToNormalWorld', back)
    for frame_name in ('presets', 'ready', 'first-return'):
        assert at_frame(op, frame_name, 'cancel_preparation').result == R.WAIT
    assert op.cancel_preparation().result == R.RETRY
    assert at_frame(op, 'exit-nosave', 'cancel_preparation').result == R.WAIT
    assert op.cancel_preparation().result == R.RETRY
    assert at_frame(op, 'first', 'cancel_preparation').result == R.WAIT
    result = at_frame(op, 'nodes-left', 'cancel_preparation')
    assert result.is_fail and result.status == '预备编队 3 为空'
    assert pressed(op) == ['xbox_b', 'xbox_b', 'xbox_dpad_left', 'xbox_a', 'xbox_b']
    back.return_value.execute.assert_called_once()


def test_cancel_preset_without_visible_exit_focus_sends_no_confirm():
    op = shiyu_operation()
    op._previous_round_result = op.round_fail('预备编队缺失')
    fixture(op, 'shiyu/exit-nosave')
    op.last_screenshot.fill(0)
    result = op.cancel_preparation()
    assert result.result == R.RETRY and '预备编队缺失' in result.status
    assert pressed(op) == []


def test_real_chain_menu_and_green_animation_cannot_trigger_second_team():
    op = battle_operation()
    op.ctx.auto_battle_context.check_battle_state.return_value = False
    op.no_countdown_start_time = 0
    op.last_screenshot_time = 10
    path = Path(__file__).parent / 'fixtures' / 'shiyu'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path / 'chain.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot[1020:1048, 1441:1469] = (0, 195, 122)
    assert not app.shiyu.portal_available(op.last_screenshot)
    assert op.auto_battle().result == R.WAIT
    assert op.no_countdown_start_time is None
    op.ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    assert op.move_after_battle().status == '返回战斗'
    assert pressed(op) == []
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path / 'second-portal.png')), cv2.COLOR_BGR2RGB)
    assert app.shiyu.portal_available(op.last_screenshot)
    assert op.auto_battle().status == op.STATUS_NEED_SPECIAL_MOVE
    assert op.move_after_battle().result == R.WAIT
    assert pressed(op) == ['xbox_a']



@pytest.mark.parametrize('classifier', [None, '普通战斗-撤退', '战斗结束-撤退'])
def test_replay_retreat_checks_nodes_and_world_without_retry_or_progress(classifier):
    op = init_network(battle_operation())
    op.ctx.auto_battle_context.last_check_end_result = classifier
    op.ctx.auto_battle_context.check_battle_state.return_value = False
    op._current_node = op._node_map['自动战斗']
    routing = op._get_next_node(at_frame(op, 'replay', 'auto_battle'))
    assert routing.cn == '战斗失败撤退'
    op._current_node = routing
    retreat = at_frame(op, 'replay', 'battle_fail_exit')
    assert op._get_next_node(retreat).cn == '等待退出'
    assert op.wait_exit().result == R.RETRY
    assert pressed(op) == ['xbox_b']
    assert at_frame(op, 'after-back', 'wait_exit').result == R.WAIT
    op.check_and_update_current_screen = Mock(side_effect=['式舆防卫战', None, '大世界-普通'])
    assert op.wait_exit().result == R.RETRY
    assert op.wait_exit().result == R.RETRY
    result = op.wait_exit()
    assert result.is_fail and result.status == '战斗结束-撤退'
    assert pressed(op) == ['xbox_b', 'xbox_b']


def test_retreat_from_fourth_node_reads_315_only_with_five_rings_slash_and_back():
    op = battle_operation()
    op.battle_fail = '战斗结束-撤退'
    for y, x in ((889, 586), (489, 1320), (1008, 1760)):
        fixture(op, 'shiyu/retreat-third')
        op.last_screenshot[y:y+160, x:x+160] = 0
        assert op.wait_exit().result == R.RETRY
    assert pressed(op) == []
    assert at_frame(op, 'retreat-third', 'wait_exit').result == R.WAIT
    assert pressed(op) == ['xbox_b']


def test_replay_and_exit_require_visible_b_prompt_and_valid_progress():
    op = battle_operation()
    fixture(op, 'shiyu/replay')
    op.last_screenshot.fill(0)
    assert op.battle_fail_exit().result == R.RETRY
    assert at_frame(op, 'result', 'battle_fail_exit').result == R.RETRY
    rows = fixture(op, 'shiyu/after-back')
    op.last_screenshot[1008:1045, 1760:1815] = 0
    assert op.wait_exit().result == R.RETRY
    rows = fixture(op, 'shiyu/after-back')
    rows[:] = [row for row in rows if row.data != '1/5']
    assert op.wait_exit().result == R.RETRY
    assert pressed(op) == []
