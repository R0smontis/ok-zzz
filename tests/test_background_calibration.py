from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.screen.template_loader import TemplateLoader
from src.navigation.team_scan import TeamScan, _members, _window
from zzz_od.application.game_config_checker.mouse_sensitivity_checker.mouse_sensitivity_checker import MouseSensitivityChecker
from zzz_od.application.game_config_checker.predefined_team_checker.predefined_team_checker import PredefinedTeamChecker


def _operation(kind):
    op = object.__new__(kind)
    op.ctx = Mock()
    op.ctx.controller.background_mode = True
    op.ctx.game_config.background_gamepad_type = 'xbox'
    op._after_round_wait = Mock()
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    return op


def _crop(name):
    data = Path(__file__).parent / 'fixtures/team_scan' / f'{name}.webp'
    return cv2.imdecode(np.frombuffer(data.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]


def _label(text, x, y):
    return NS(data=text, center=NS(x=x, y=y))


def test_real_more_grid_moves_to_team_list():
    op = _operation(PredefinedTeamChecker)
    op.last_screenshot[295:533, 515:888] = _crop('more')
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        _label('更多功能', 530, 235), _label('训练场', 613, 474), _label('预备编队', 785, 474)]
    op.click_predefined_team()
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)


def _page(op, first, focus, *, names=('编队1RS', '编队2')):
    screen = op.last_screenshot
    screen.fill(0)
    if first == 0:
        screen[110:391, 147:1768] = _crop('team-pair')
    top = 145 + round(first * 78.5)
    screen[top:top+241, 1874:1881] = 155
    screen[110:126, 145:958] = 0
    screen[110:395, 140:156] = 0
    screen[378:396, 146:958] = 0
    screen[110:394, 947:959] = 0
    y = 116 + focus * 283
    cv2.rectangle(screen, (147, y), (956, y+277), (208, 230, 11), thickness=4)
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        _label('编辑', 1510, 1026), _label('选择', 1672, 1026), _label('返回', 1780, 1027),
        _label(names[0], 236, 152), _label(names[1], 1040, 152)]
    return screen


def _team_op():
    op = _operation(PredefinedTeamChecker)
    op.ctx.template_loader = TemplateLoader()
    op.ctx.team_config.team_list = [NS(name=f'编队{i+1}') for i in range(20)]
    return op


def test_twenty_team_positions_use_actual_avatars_and_stable_scroll():
    op = _team_op()
    scan = TeamScan()
    buttons = op.ctx.controller.btn_press
    for i in range(10):
        first, focus = max(0, i-2), min(i, 2)
        _page(op, first, focus)
        assert _window(op.last_screenshot) == (first, focus)
        result = scan.advance(op)
        if i < 9:
            scan.advance(op)
            assert buttons.call_count == i + 1
            op.ctx.team_config.update_team_members.assert_not_called()
    assert result.is_success and '2 队共 6 名' in result.status
    assert all(call.args == ('xbox_dpad_down',) for call in buttons.call_args_list)
    saved = [(c.args[0], [a.agent_id for a in c.args[1]]) for c in op.ctx.team_config.update_team_members.call_args_list]
    assert saved == [('编队1', ['claret', 'roxy', 'rina']), ('编队2', ['pyrois_wise', 'norma', 'nicole'])]


def test_wrong_team_name_or_partial_scan_preserves_configuration():
    op = _team_op()
    scan = TeamScan()
    _page(op, 0, 0, names=('编队10', '编队2'))
    assert not scan.advance(op).is_success
    op.ctx.controller.btn_press.assert_not_called()
    _page(op, 0, 0)
    scan.advance(op)
    _page(op, 7, 2)
    assert scan.advance(op).is_fail
    op.ctx.team_config.update_team_members.assert_not_called()


def test_gap_in_agent_slots_cannot_shift_remaining_agent_indices():
    op = _team_op()
    _page(op, 0, 0)
    op.last_screenshot[220:350, 375:528] = 0
    assert _members(op, 160, 116) is None


@pytest.mark.parametrize(('start', 'end', 'delta'), [(350, 10, 20), (12, 352, -20), (304, 245, -59)])
def test_controller_calibration_uses_shorter_arc(start, end, delta):
    op = _operation(MouseSensitivityChecker)
    op.ctx.game_config.turn_dx = -5.5
    op.ctx.world_patrol_service.cut_mini_map.return_value = NS(view_angle=end)
    op.angle_check_times, op.last_angle, op.angle_diff_list = 9, start, []
    assert op.check().is_success and op.angle_diff_list == [delta]


@pytest.mark.parametrize('samples', [[], [float('nan')] * 9, [0] * 9, [51, -53] * 4 + [49]])
def test_bad_samples_never_change_sensitivity(samples):
    op = _operation(MouseSensitivityChecker)
    op.angle_diff_list = samples
    op.ctx.game_config.gamepad_turn_speed = 1000
    assert op.calculate().is_fail
    assert op.ctx.game_config.gamepad_turn_speed == 1000


def test_real_turn_samples_reject_isolated_outlier():
    op = _operation(MouseSensitivityChecker)
    op.ctx.game_config.turn_dx, op.gamepad_test_duration = -5.5, .3
    op.angle_diff_list = [-58.73, -54.96, -54.77, -58.70, -52.96, -58.54, -58.31, -57.12, 153]
    assert op.calculate().is_success
    assert op.ctx.game_config.gamepad_turn_speed == pytest.approx(-5.5 * np.mean(op.angle_diff_list[:-1]) / .3)
