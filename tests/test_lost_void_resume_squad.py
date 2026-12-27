"""出战断点只接手已核验的同一队伍，不通过快捷手册补建。"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.hollow_zero.lost_void.deployment_squad import capture_squad, read_squad, verify_squad
from zzz_od.application.hollow_zero.lost_void.lost_void_app import LostVoidApp
from zzz_od.operation.deploy import Deploy
from test_bagel_entry_navigation import real_ocr
from test_lost_void_background_menus import operation


@pytest.fixture
def team(real_ocr):
    app = operation(LostVoidApp)
    app._squad_mission = '特遣调查'
    app.use_priority_agent = True
    app.ctx.current_instance_idx = 1
    app.ctx.lost_void.predefined_team_idx = 2
    app.ctx.lost_void.challenge_config = NS(choose_team_by_priority=True, predefined_team_idx=-1, auto_battle='通用')
    app.config = NS(mission_name='特遣调查', challenge_config='默认-成就模式')
    app.run_record = NS(should_skip_start=False, is_finished_by_day=False)
    app.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    app.round_by_find_area = Mock(return_value=app.round_success())
    screen = app.last_screenshot
    with np.load(Path(__file__).parent / 'fixtures/lost_void/deployment.npz') as data:
        screen[13:93, 1640:1810] = data['count']
        screen[90:214, 100:1600] = data['badges']
        screen[862:972, 100:1432] = data['labels']
        screen[1004:1050, 1678:1813] = data['deploy']
    return app


def test_three_trial_agents_are_read_in_slot_order_and_cannot_be_substituted(team):
    app = team
    squad = capture_squad(app, app.last_screenshot)
    assert squad.members == (('叶瞬光', '等级60', True), ('琉音', '等级60', True), ('千夏', '等级60', True))
    assert not verify_squad(app, squad, app.last_screenshot)
    app.last_screenshot[90:214, 1300:1550] = 0
    assert verify_squad(app, squad, app.last_screenshot)
    app.last_screenshot[862:972, 1100:1380] = 0
    assert read_squad(app.ctx, app.last_screenshot) is None


@pytest.mark.parametrize('invalid', ['identity', 'mission', 'configuration', 'team', 'priority', 'expired',
                                    'foreground', 'quota', 'button', 'count', 'other'])
def test_resume_requires_explicit_matching_configuration_and_valid_frame(team, invalid):
    app = team
    squad = capture_squad(app, app.last_screenshot)
    assert squad
    if invalid == 'identity':
        app.ctx.current_instance_idx = 2
    if invalid == 'mission':
        app.config.mission_name = '战线肃清'
    if invalid == 'configuration':
        app.config.challenge_config = '新配置'
    if invalid == 'team':
        app.ctx.lost_void.challenge_config.predefined_team_idx = 1
    if invalid == 'priority':
        app.ctx.lost_void.challenge_config.choose_team_by_priority = False
    if invalid == 'expired':
        squad = replace(squad, created=squad.created - 301)
    if invalid == 'foreground':
        app.ctx.controller.background_mode = False
    if invalid == 'quota':
        app.run_record.is_finished_by_day = True
    if invalid == 'button':
        app.round_by_find_area.return_value = app.round_retry()
    if invalid == 'count':
        app.last_screenshot[13:93, 1640:1810] = 0
    if invalid == 'other':
        squad = ('旧都列车-内部', 'roxy')
    assert verify_squad(app, squad, app.last_screenshot)
    app.ctx.controller.btn_press.assert_not_called()


def test_no_capture_for_unverified_entry_or_matrix(team):
    team._squad_mission = None
    assert capture_squad(team, team.last_screenshot) is None
    team.config.mission_name = team._squad_mission = '矩阵行动'
    assert capture_squad(team, team.last_screenshot) is None


def test_verified_resume_needs_two_new_frames_and_limits_to_one_run(team, monkeypatch):
    app = team
    squad = capture_squad(app, app.last_screenshot)
    monkeypatch.setattr(dry_run, 'resuming_squad', lambda owner: squad if owner == 'App_LostVoid' else None)
    app._squad_frame_time = None
    app.last_screenshot_time = 100
    app.use_priority_agent = False
    app.ctx.lost_void.predefined_team_idx = -1
    assert app.check_initial_screen().result == R.WAIT
    assert app.check_initial_screen().result == R.RETRY
    app.last_screenshot_time = 101
    assert app.check_initial_screen().status == '已核验出战断点编队'
    assert app.use_priority_agent and app.ctx.lost_void.predefined_team_idx == 2
    assert app._verified_squad is squad
    assert app.check_bounty_commission_before().status == app.STATUS_ENOUGH_TIMES
    app.ctx.controller.btn_press.assert_not_called()


def test_resume_rechecks_before_start_and_never_repeats_successful_start():
    op = operation(Deploy)
    op._deploy_requests = 0
    op.round_by_find_area = Mock(return_value=op.round_success())
    op.squad_check = Mock(return_value='队伍已变更')
    assert op.deploy().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.squad_check.return_value = None
    op.ctx.controller.btn_press.side_effect = [False, True]
    assert op.deploy().result == R.RETRY
    assert op._deploy_requests == 0
    assert op.deploy().result == R.WAIT
    assert op.deploy().result == R.RETRY
    assert op.ctx.controller.btn_press.call_count == 2


def test_an_intervening_regular_run_expires_lost_void_checkpoint():
    class App_LostVoid:
        @dry_run.task_scope
        def run(self):
            assert dry_run.checkpoint(NS(ctx=NS(run_context=Mock()), op_name='迷失之地',
                                         _verified_squad=object()), '出战')

    class App_Other:
        @dry_run.task_scope
        def run(self):
            pass

    try:
        dry_run.set_stop_before(['出战'], owner='App_LostVoid', launch_id='a')
        App_LostVoid().run()
        App_Other().run()
        with pytest.raises(ValueError, match='同一任务'):
            dry_run.set_stop_before([], owner='App_LostVoid', launch_id='b', squad_from='a')
    finally:
        dry_run.end_run()
        dry_run.set_stop_before([])
