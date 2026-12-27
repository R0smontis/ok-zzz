"""枯萎之都 entrance, zone map and mission list on real controller frames."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import yaml

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.hollow import entrance_step, mission_step, next_step, zone_step
from test_bagel_entry_navigation import real_ocr  # noqa: F401
from zzz_od.application.hollow_zero.withered_domain.withered_domain_app import WitheredDomainApp
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/withered'


def frame(name, op=None):
    op = op or operation(WitheredDomainApp)
    screen = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], center=Rect(r['rect'][0], r['rect'][1], r['rect'][0] + r['rect'][2],
                                                        r['rect'][1] + r['rect'][3]).center)
            for r in payload['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect, **_: rows)
    return op, screen


def pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def test_capped_challenge_title_and_resume_from_saved_result(real_ocr):
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from onedragon.base.screen.screen_info import ScreenInfo
    from onedragon.base.screen.screen_utils import FindAreaResultEnum, find_area_in_screen
    op = operation(WitheredDomainApp)
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    with np.load(BASE / 'capped-result.npz') as crops:
        op.last_screenshot[236:409, 622:1293] = crops['header']
        op.last_screenshot[550:870, 815:1380] = crops['details']
    config = Path(__file__).parents[1] / 'assets/game_data/screen_info/hollow_zero_battle.yml'
    info = ScreenInfo(yaml.safe_load(config.read_text(encoding='utf-8')))
    title = next(a for a in info.area_list if a.area_name == '挑战结果')
    assert find_area_in_screen(op.ctx, op.last_screenshot, title) == FindAreaResultEnum.TRUE
    assert op.check_first_screen().status == '空洞挑战结果'
    assert (op.level, op.phase) == (-1, -1)
    assert not pressed(op)
    assert op.resume_result().result == R.WAIT
    assert pressed(op) == ['xbox_a']
    op.last_screenshot = np.zeros_like(op.last_screenshot)
    assert op.resume_result().result == R.WAIT
    assert op.resume_result().is_success
    assert pressed(op) == ['xbox_a']


@pytest.mark.parametrize('missing', ('挑战结果', '总计用时：', '完成关卡', '暂离', '确定'))
def test_resume_result_rechecks_title_score_and_both_buttons(missing):
    op, image = frame('hollow-challenge-result')
    op.last_screenshot = image
    rows = op.ctx.ocr_service.get_ocr_result_list(None, None)
    rows[:] = [r for r in rows if r.data != missing]
    assert op.resume_result().result == R.RETRY
    assert not pressed(op)


@pytest.mark.parametrize('via_entrance,interval', [(True, 2), (False, 5)])
def test_guardian_battle_checks_completion_even_when_combat_state_has_not_updated(via_entrance, interval):
    from zzz_od.hollow_zero.hollow_battle import HollowBattle
    op = operation(HollowBattle)
    op.is_critical_stage = via_entrance
    op._next_completion_check = 0
    op.last_screenshot_time = 10
    op.ctx.auto_battle_context = Mock(last_check_end_result=None)
    op.ctx.ocr_service = Mock()
    op.ctx.ocr_service.get_ocr_result_list.side_effect = [
        [SimpleNamespace(data='MISSION COMPLETE')], [SimpleNamespace(data='完成')]]
    assert op.auto_battle().status == '普通战斗-完成'
    assert op._next_completion_check == 10 + interval
    op.ctx.auto_battle_context.stop_auto_battle.assert_called_once()


def test_completion_needs_hollow_summary_and_actual_zone_return_to_count_once():
    from zzz_od.hollow_zero.event.critical_stage import CriticalStage
    from zzz_od.hollow_zero.hollow_runner import HollowRunner
    op = operation(HollowRunner)
    op.run_record = Mock()
    stage = operation(CriticalStage)
    stage.run_record = op.run_record
    stage.add_times()
    rows = [SimpleNamespace(data=w) for w in ('MISSION COMPLETE', '完成')]
    op.ctx.ocr_service = Mock()
    op.ctx.ocr_service.get_ocr_result_list.return_value = rows
    op.round_by_find_area = Mock(return_value=op.round_success())
    assert op.mission_complete().result == R.RETRY
    assert pressed(op) == []
    rows.append(SimpleNamespace(data='空洞层数'))
    assert op.mission_complete().result == R.WAIT
    assert pressed(op) == ['xbox_b']
    op.run_record.add_times.assert_not_called()
    op.run_record.add_daily_times.assert_not_called()
    _, op.last_screenshot = frame('hz-wd-entry', op)
    op.round_by_find_area.reset_mock()
    assert op.mission_complete().is_success
    op.round_by_find_area.assert_not_called()
    assert op.mission_complete().result == R.RETRY
    op.run_record.add_times.assert_called_once()
    op.run_record.add_daily_times.assert_called_once()
    app, app.last_screenshot = frame('hz-wd-entry')
    assert app.wait_back_loading().is_success


@pytest.mark.parametrize('name,button', [('hz-entry', 'xbox_dpad_right'), ('hz-wd-focus', 'xbox_a')])
def test_entrance_moves_to_withered_domain_then_enters(name, button):
    op, screen = frame(name)
    assert entrance_step(op, screen).result == R.WAIT
    assert pressed(op) == [button]


def test_zone_map_counts_as_arrived_and_steers_to_the_zone():
    op, screen = frame('hz-wd-entry')
    assert entrance_step(op, screen).is_success
    assert zone_step(op, screen, '旧都列车').result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']  # 资质考核 is focused; 旧都列车 lies right
    op, screen = frame('wd-2')
    assert zone_step(op, screen, '旧都列车').result == R.WAIT
    assert pressed(op) == ['xbox_a']


def test_new_hollow_resets_resume_and_menu_attempts_but_retries_stay_bounded(monkeypatch):
    from zzz_od.application.hollow_zero.withered_domain import withered_domain_app as app
    op, screen = frame('wd-2')
    op.ctx.withered_domain = Mock()
    op.mission_type_name, op.mission_name = '旧都列车', '旧都列车-内部'
    op.level = op.phase = -1
    runner = Mock()
    runner.return_value.execute.return_value = SimpleNamespace(success=True, status='成功', data=None)
    monkeypatch.setattr(app, 'HollowRunner', runner)
    for idx in range(4):
        assert zone_step(op, screen, op.mission_type_name).result == R.WAIT
        op._leader_pending, op._hollow_resume_pending = 'roxy', True
        assert op.auto_run().is_success
        expected = -1 if idx == 0 else 1
        op.ctx.withered_domain.init_before_hollow_start.assert_called_with(
            op.mission_type_name, op.mission_name, expected, expected)
        assert not getattr(op, '_hollow_resume_pending', False)
        assert not getattr(op, '_leader_pending', None)
    for _ in range(3):
        assert zone_step(op, screen, op.mission_type_name).result == R.WAIT
    assert zone_step(op, screen, op.mission_type_name).is_fail


def test_new_hollow_drops_previous_board_and_preserves_requested_level():
    from zzz_od.application.hollow_zero.withered_domain.withered_domain_context import WitheredDomainContext
    ctx = object.__new__(WitheredDomainContext)
    ctx.map_service, ctx.init_level_info = Mock(), Mock()
    ctx._visited_nodes = [object()]
    ctx.last_target_node = ctx._last_current_node = object()
    ctx.invalid_map_times = 4
    ctx.init_before_hollow_start('旧都列车', '旧都列车-内部', -1, -1)
    ctx.init_level_info.assert_called_once_with('旧都列车', '旧都列车-内部', -1, -1)
    ctx.map_service.clear_map_result.assert_called_once()
    assert ctx._visited_nodes == [] and ctx.invalid_map_times == 0
    assert ctx.last_target_node is ctx._last_current_node is None


def test_mission_list_selects_the_configured_mission():
    op, screen = frame('wd-3')
    assert mission_step(op, screen, '旧都列车-内部').result == R.WAIT
    assert pressed(op) == ['xbox_dpad_down']
    op, screen = frame('wd-4')
    assert mission_step(op, screen, '旧都列车-内部').is_success


def test_next_is_pressed_on_the_menu_button_until_deployment():
    op, screen = frame('wd-4')
    assert next_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_start']
    op, screen = frame('wd-5')
    result = next_step(op, screen)
    assert result.is_success and result.status == '出战'


def test_picker_recognizes_full_rina_name():
    from src.navigation.hollow import _leader_identity
    for name in ['亚历山德丽娜·莎芭丝缇安', '丽娜']:
        assert _leader_identity([SimpleNamespace(data=name, center=Rect(76,891,505,922).center)]).agent_id == 'rina'
    assert _leader_identity([SimpleNamespace(data='等待丽娜', center=Rect(76,891,505,922).center)]) is None


@pytest.mark.parametrize('case', ['ready', 'changed_leader', 'wrong_screen', 'different_mission',
                                   'weekly_limit', 'daily_limit', 'foreground', 'empty'])
def test_resume_squad_only_from_verified_deployment_page(monkeypatch, case):
    from onedragon.base.operation import dry_run
    fixture = {'empty': 'hollow-squad-empty', 'wrong_screen': 'hollow-picker-settled'}.get(case, 'hollow-leader-ready')
    op, op_screen = frame(fixture)
    op.last_screenshot = op_screen
    op.ctx.controller.background_mode = case != 'foreground'
    op.mission_name = '其他' if case == 'different_mission' else '旧都列车-内部'
    op.run_record = SimpleNamespace(is_finished_by_week=lambda: case == 'weekly_limit',
                                    is_finished_by_day=lambda: case == 'daily_limit')
    monkeypatch.setattr(dry_run, 'resuming_squad', lambda: ('旧都列车-内部', 'rina' if case == 'changed_leader' else 'roxy'))
    result = op.check_first_screen()
    if case == 'ready':
        assert result.is_success and result.status == '已复核出战编队'
        assert op._hollow_leader == 'roxy'
        assert op.check_squad().is_success
        _, op.last_screenshot = frame('hollow-squad-empty', op)
        assert op.check_squad().is_fail
        assert op.choose_mission_type().status == op.STATUS_TIMES_FINISHED
    else:
        assert result.is_fail
    assert not pressed(op)


def test_squad_keeps_existing_leader_without_replacing_user_team():
    from src.navigation.hollow import squad_step
    op, screen = frame('hollow-leader-ready')
    assert squad_step(op, screen, ['ellen', '击破', 'soukaku']).is_success
    assert pressed(op) == []


def test_empty_leader_opens_with_a_then_selects_and_confirms_with_ax():
    from src.navigation.hollow import squad_step
    op, screen = frame('hollow-squad-empty')
    assert squad_step(op, screen, ['roxy']).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    _, screen = frame('hollow-picker-settled', op)
    assert squad_step(op, screen, ['roxy']).result == R.WAIT
    assert pressed(op) == ['xbox_a', 'xbox_a']
    assert op._leader_pending == 'roxy'
    _, screen = frame('hollow-roxy-chosen', op)
    assert squad_step(op, screen, ['roxy']).result == R.WAIT
    assert pressed(op)[-1] == 'xbox_x'  # X 确认阵容, not A again (which would deselect).
    _, screen = frame('hollow-leader-ready', op)
    assert squad_step(op, screen, ['roxy']).is_success
    assert len(pressed(op)) == 3


@pytest.mark.parametrize('targets', [[], [None], 'roxy', ['不存在的角色']])
def test_empty_leader_needs_valid_configuration(targets):
    from src.navigation.hollow import squad_step
    op, screen = frame('hollow-squad-empty')
    assert squad_step(op, screen, targets).is_fail
    assert pressed(op) == []


def test_role_type_matches_current_agent_but_unowned_name_is_not_selected():
    from src.navigation.hollow import squad_step
    op, screen = frame('hollow-squad-empty')
    squad_step(op, screen, ['击破'])
    _, screen = frame('hollow-picker-settled', op)
    assert squad_step(op, screen, ['击破']).result == R.WAIT
    assert op._leader_pending == 'roxy'
    op, screen = frame('hollow-squad-empty')
    squad_step(op, screen, ['ellen'])
    _, screen = frame('hollow-picker-settled', op)
    assert squad_step(op, screen, ['ellen']).result == R.WAIT
    assert pressed(op)[-1] == 'xbox_dpad_right'
    assert getattr(op, '_leader_pending', None) is None


def test_unrelated_picker_and_mismatched_confirmation_do_not_succeed():
    from src.navigation.hollow import squad_step
    op, screen = frame('hollow-roxy-chosen')
    assert squad_step(op, screen, ['roxy']).is_fail
    assert pressed(op) == []
    op, screen = frame('hollow-leader-ready')
    op._leader_pending = 'ellen'
    assert squad_step(op, screen, ['ellen']).is_fail
    assert pressed(op) == []


def test_roster_selection_and_deploy_are_separate_nodes():
    entries = WitheredDomainApp.check_squad.operation_edge_annotation
    assert any(e.node_from_name == '下一步' and e.status == '出战' for e in entries)
    assert any(e.node_from_name == '初始画面识别' and e.status == '已复核出战编队' for e in entries)
    deploy = WitheredDomainApp.deploy.operation_edge_annotation
    assert all(e.node_from_name == '检测编队' for e in deploy)


def test_suspended_run_dialog_is_confirmed_once_and_resumes_without_deploying():
    op, screen = frame('hollow-resume-dialog')
    assert next_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert next_step(op, screen).result == R.WAIT  # still visible: no repeated confirm
    op, screen = frame('hollow-back-world', op)
    result = next_step(op, screen)
    assert result.is_success and result.status == '继续-确认'
    assert pressed(op) == ['xbox_a']


def test_resume_dialog_that_never_closes_fails_without_repeating():
    op, screen = frame('hollow-resume-dialog')
    next_step(op, screen)
    results = [next_step(op, screen) for _ in range(7)]
    assert results[-1].is_fail and pressed(op) == ['xbox_a']


def test_resume_dialog_without_verified_confirm_focus_is_not_operated():
    op, screen = frame('hollow-resume-dialog')
    screen = screen.copy()
    screen[560:660, 960:1240] = 0
    assert next_step(op, screen).result == R.RETRY and pressed(op) == []


def test_app_resets_level_after_resume_confirmation():
    op, screen = frame('hollow-resume-dialog')
    op.ctx.controller.background_mode = True
    op._background = lambda: True
    op.level = op.phase = 2
    op.last_screenshot = screen
    op.click_next()
    _, op.last_screenshot = frame('hollow-back-world', op)
    assert op.click_next().status == '继续-确认'
    assert op.level == -1 and op.phase == -1


@pytest.mark.parametrize('name', ['hollow-corruption-popup-2', 'hollow-loot-confirm', 'hollow-resumed-board'])
def test_hollow_popup_at_start_resumes_the_run_instead_of_leaving(name):
    op, screen = frame(name)
    op.ctx.controller.background_mode = True
    op._background = lambda: True
    op.last_screenshot = screen
    from unittest.mock import Mock
    import zzz_od.hollow_zero.event.hollow_event_utils as utils
    original = utils.check_screen
    utils.check_screen = Mock(return_value=None)
    try:
        result = op.check_first_screen()
    finally:
        utils.check_screen = original
    assert result.status == WitheredDomainApp.STATUS_IN_HOLLOW
