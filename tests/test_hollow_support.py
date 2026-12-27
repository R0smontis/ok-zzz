"""枯萎之都支援代理人，实机加入弹窗与队伍位置回放。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from test_bagel_entry_navigation import real_ocr  # noqa: F401
from test_lost_void_background_menus import operation
from zzz_od.game_data.agent import AgentEnum
from zzz_od.hollow_zero.event.call_for_support import CallForSupport

CLARET = AgentEnum.CLARET.value
RINA = AgentEnum.RINA.value
ROXY = AgentEnum.ROXY.value


def support(agent=CLARET):
    op = operation(CallForSupport)
    op.handle_init()
    op.new_agent = agent
    op.should_call_pos = 1
    op.ctx.withered_domain = Mock()
    op.ctx.withered_domain.challenge_config.target_agents = ['roxy', 'rina', 'claret']
    with np.load(Path(__file__).parent / 'fixtures/withered/support-joined.npz') as crops:
        op.last_screenshot[479:708, 800:1120] = crops[agent.agent_id]
    return op


@pytest.mark.parametrize('agent, position', [(CLARET, 1), (RINA, 3)])
def test_join_confirmation_updates_once_after_two_frames(real_ocr, agent, position):
    op = support(agent)
    op.should_call_pos = position
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    update = op.ctx.withered_domain.update_agent_list_after_support
    assert op.confirm().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    assert op.confirm().result == R.WAIT
    op.last_screenshot = np.zeros_like(op.last_screenshot)
    assert op.confirm().result == R.WAIT
    update.assert_not_called()
    op.last_screenshot = op.last_screenshot.copy()
    assert op.confirm().is_success
    assert op.confirm().is_success
    update.assert_called_once_with(agent, position)
    assert op.ctx.controller.btn_press.call_count == 1


@pytest.mark.parametrize('title,visible', [
    ('受到侵蚀', True), ('加入队伍', True), ('克拉蕾邀请入队', True),
    ('克拉蕾加入队伍', False), ('丽娜加入队伍', True),
])
def test_unconfirmed_support_does_not_change_roster(title, visible):
    op = support()
    rows = [MatchResult(1, 840, 502, 232, 37, data=title)]
    if visible:
        rows.append(MatchResult(1, 951, 611, 56, 32, data='确认'))
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda **kw: [
        r for r in rows if kw['rect'].y1 <= r.center.y < kw['rect'].y2])
    assert op.confirm().result in (R.RETRY, R.FAIL)
    op.ctx.withered_domain.update_agent_list_after_support.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


def test_roxy_formation_two_reserve_arrival_orders():
    op = support()
    assert op._should_call_backup([ROXY, None, None], CLARET) == 1
    assert op._should_call_backup([CLARET, ROXY, None], RINA) == 3
    assert op._should_call_backup([ROXY, None, None], RINA) == 2
    assert op._should_call_backup([ROXY, RINA, None], CLARET) == 3


@pytest.mark.parametrize('text, expected', [
    ('「克拉蕾」响应了求援信息', CLARET), ('丽娜响应了求援信息', RINA),
    ('「洛克茜」响应了求援信息', ROXY), ('未知代理人响应了求援信息', None),
    ('蕾响应了求援信息', None), (None, None),
])
def test_support_name_does_not_guess_from_a_single_shared_character(text, expected):
    assert support()._best_match_agent(text) is expected


def test_short_target_list_and_unrecognized_agent():
    op = support()
    op.ctx.withered_domain.challenge_config.target_agents = ['roxy']
    assert op._should_call_backup([ROXY, None, None], RINA) == 2
    assert op._should_call_backup([ROXY, RINA, CLARET], None) is None
