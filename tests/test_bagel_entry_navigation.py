"""Replay the captured gamepad entry sequence without entering a game."""
import json
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import pytest
from onedragon.base.operation import dry_run
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.bagel.operation.enter import BagelEnter
from zzz_od.application.bagel.operation import enter


FIXTURES = Path(__file__).parent / 'fixtures/bagel'


def _show(op, name):
    path = FIXTURES / f'entry-{name}.png'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    ocr = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))['result']['ocr']
    rows = [(row['text'], Rect(x, y, x + w, y + h))
            for row in ocr for x, y, w, h in [row['rect']]]

    def read_rows(image, rect):
        return [SimpleNamespace(data=text, center=box.center) for text, box in rows
                if rect.x1 <= box.x1 and box.x2 <= rect.x2 and rect.y1 <= box.y1 and box.y2 <= rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read_rows


def _operation(difficulty):
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.game_config.background_gamepad_type = 'xbox'
    op = BagelEnter(ctx, difficulty=difficulty)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    return op


def test_hub_focus_and_map_selection_required_before_preparation():
    op = _operation('常规')
    _show(op, 'hub')
    assert op.open_map().result == R.WAIT
    _show(op, 'map-outskirts')
    assert op.open_map().is_success
    assert op.choose_map().result == R.WAIT
    _show(op, 'map-normal')
    assert op.choose_map().is_success
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT
    _show(op, 'prepare')
    assert op.open_prepare().is_success
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_a', press_time=.12), call('xbox_dpad_down', press_time=.12), call('xbox_a', press_time=.12),
    ]


def test_high_risk_lock_reports_game_message_without_confirming():
    op = _operation('高危')
    _show(op, 'map-normal')
    assert op.choose_difficulty().result == R.WAIT
    _show(op, 'map-locked')
    result = op.choose_difficulty()
    assert result.is_fail and result.status == '雅努斯幻境·高危未解锁：推进后续[首要委托]解锁'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)


def test_preparation_capacity_zero_does_not_override_occupied_equipment():
    op = _operation('常规')
    _show(op, 'prepare')
    result = op.verify_zero_loadout()
    assert result.is_fail and '无法确认零携带' in result.status
    assert '0/15' in result.status and '0/1' in result.status
    assert not op.zero_checked
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('stop_before_entry', [True, False])
def test_only_entry_confirmation_node_can_send_first_input(monkeypatch, stop_before_entry):
    op = _operation('常规')
    _show(op, 'prepare')
    monkeypatch.setattr(enter, 'carried_slot_state', lambda *_: False)
    op.ctx.run_context.is_context_stop = False
    op.ctx.run_context.is_context_pause = False
    op.ctx.dismiss_info_popup = None
    op.screenshot = lambda: None
    op.after_operation_done = Mock()
    init = op._init_network

    def start_on_preparation():
        init()
        op._current_node = op._node_map['核对零携带']

    op._init_network = start_on_preparation
    actions = []

    def click(_, screen_name, area_name):
        actions.append((op._current_node.cn, screen_name, area_name))
        return op.round_success()

    op.round_by_find_and_click_area = click
    op.last_screenshot_time = time()
    op.is_bagel_result = lambda: bool(actions)
    node = '确认入场并等待加载'
    dry_run.set_stop_before([node] if stop_before_entry else [])
    try:
        result = op.execute()
        hits = dry_run.hits()
    finally:
        dry_run.set_stop_before(())
    assert result.success is not stop_before_entry
    assert actions == ([] if stop_before_entry else [(node, '贝果-备战', '前往空洞')])
    assert [hit['node'] for hit in hits] == ([node] if stop_before_entry else [])
