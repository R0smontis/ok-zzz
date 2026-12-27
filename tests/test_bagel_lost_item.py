# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest

from zzz_od.application.bagel.defs import INTERACT_HOLD_SECONDS, INTERACT_TAP_SECONDS
from zzz_od.application.bagel.route import route_walker
from zzz_od.application.bagel.route.route_model import BagelRoutePoint
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.vision.prompt_list import PromptFrame, PromptRow


class _TextFrame(PromptFrame):
    def __init__(self, text: str) -> None:
        self._text = text

    def text_at(self, y: int, right: int = 1575) -> str:
        return self._text

    def icon_near(self, name: str, y: int) -> bool:
        return False


@pytest.mark.parametrize('text', ['小拾遗', 'LT/A小拾遗'])
def test_lost_item_prompt_is_classified(text):
    row = _TextFrame(text)._read(589)
    assert row is not None and row.kind == 'lost_item' and row.text == text


def test_lost_item_route_point_kind_is_valid():
    point = BagelRoutePoint.from_dict({
        'x': 908, 'y': 295, 'layer': '城郊幻境/Custom4', 'kind': 'lost_item',
    })
    assert point.kind == 'lost_item'


def test_lost_item_route_point_selects_lost_prompt():
    walker = object.__new__(BagelRouteWalker)
    walker.skip_containers = False
    walker._current_point = Mock(return_value=SimpleNamespace(kind='lost_item'))
    walker._prompts = Mock(return_value=SimpleNamespace(rows=[PromptRow(589, 'lost_item', '小拾遗')]))
    assert walker._nearby_kind() == 'lost_item'


def _walker() -> BagelRouteWalker:
    walker = object.__new__(BagelRouteWalker)
    walker._lost_recover_done = False
    walker._lost_recover_phase = None
    walker._lost_recover_since = 0.0
    walker._lost_recover_attempts = 0
    walker._lost_frame = None
    walker._lost_previous = None
    walker.lost_items_requested = False
    walker.budget = Mock()
    walker.skip_containers = False
    walker.last_input_frame = None
    walker.last_screenshot_time = 1
    walker.input_worker = Mock()
    walker.round_wait = Mock(return_value='wait')
    walker.round_retry = Mock(return_value='retry')
    walker.round_fail = Mock(return_value='fail')
    walker.round_success = Mock(return_value='done')
    walker._release_forward = Mock()
    walker._record_input = Mock()
    walker._ready = Mock(return_value=True)
    walker._prompts = Mock(return_value=SimpleNamespace(selected=PromptRow(589, 'lost_item', '小拾遗')))
    walker._prepare_interaction = Mock(return_value=None)
    walker._game_in_foreground = Mock(return_value=True)
    walker.in_run_hud = Mock(return_value=False)
    walker.ctx = Mock()
    walker.ctx.run_context.is_context_running = True
    walker.ctx.ocr_service.get_ocr_result_list.return_value = []
    walker.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    return walker


def _new_frame(walker, *labels):
    walker.last_screenshot_time += 1
    walker.ctx.ocr_service.get_ocr_result_list.return_value = [SimpleNamespace(data=s) for s in labels]
    return walker._recover_lost_items()


def test_lost_item_recovery_opens_picks_and_closes(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(route_walker.time, 'monotonic', lambda: now[0])
    back = Mock()
    monkeypatch.setattr(route_walker, 'press_back', back)
    walker = _walker()

    walker._recover_lost_items()
    walker.input_worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    assert walker._lost_recover_phase == 'opening'

    walker._prepare_interaction.assert_called_once_with('lost_item')
    now[0] = 101.0
    assert _new_frame(walker, '遗失物', 'A全部拾取') == 'wait'
    assert walker._recover_lost_items() == 'retry'
    walker.input_worker.tap_interact.assert_called_once()
    assert _new_frame(walker, '遗失物', 'A全部拾取') == 'wait'
    walker.input_worker.tap_interact.assert_called_with(INTERACT_HOLD_SECONDS)
    assert walker._lost_recover_phase == 'picking'
    assert walker.lost_items_requested

    now[0] = 102.0
    assert _new_frame(walker, '遗失物', 'A全部拾取') == 'wait'
    assert _new_frame(walker, '遗失物') == 'wait'
    back.assert_not_called()
    assert _new_frame(walker, '遗失物') == 'wait'
    back.assert_called_once_with(walker.ctx)
    assert walker._lost_recover_phase == 'closing'

    now[0] = 103.0
    assert _new_frame(walker) == 'wait'
    walker.in_run_hud.return_value = True
    assert _new_frame(walker) == 'done'
    assert walker._lost_recover_done
    walker.input_worker.tap_interact.assert_has_calls([
        call(INTERACT_TAP_SECONDS), call(INTERACT_HOLD_SECONDS),
    ])


@pytest.mark.parametrize('event', ['run', 'low_time', 'completed', 'row', 'interrupted'])
def test_lost_item_needs_extraction_budget_and_selected_row(event):
    walker = _walker()
    point = SimpleNamespace(kind='lost_item')
    if event == 'run':
        walker.budget = None
    elif event == 'low_time':
        walker.skip_containers = True
    elif event == 'completed':
        walker._lost_recover_done = True
    elif event == 'row':
        walker._prepare_interaction.return_value = 'wait'
    else:
        walker.ctx.run_context.is_context_running = False
    assert walker._is_waypoint(point) == (event in ('run', 'low_time', 'completed'))
    assert walker._recover_lost_items() == {'row': 'wait', 'interrupted': 'fail'}.get(event, 'done')
    walker.input_worker.tap_interact.assert_not_called()


@pytest.mark.parametrize('labels', [
    ['普通容器', '全部拾取'], ['遗失物'], ['遗失物', '全部拾取', '消耗500'],
    ['遗失物', '全部拾取', '全部拾取'], ['遗失物', 'A全部拾取', '空间不足'],
    ['遗失物', '一键出售'], ['可找回遗失物', '全部拾取'],
])
def test_lost_item_rejects_unconfirmed_or_blocked_panel(labels):
    walker = _walker()
    walker._recover_lost_items()
    for _ in range(2):
        _new_frame(walker, *labels)
    walker._lost_recover_since -= 5
    assert _new_frame(walker, *labels) == 'fail'
    walker.input_worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    assert not walker._lost_recover_done
    assert not walker.lost_items_requested


@pytest.mark.parametrize('event', ['checkpoint', 'paused', 'closed', 'stuck', 'switch'])
def test_lost_item_never_repeats_a_pending_hold_or_claims_unconfirmed_pickup(event, monkeypatch):
    walker = _walker()
    gate = Mock(return_value=event == 'checkpoint')
    monkeypatch.setattr(route_walker.dry_run, 'checkpoint', gate)
    walker._recover_lost_items()
    assert _new_frame(walker, '遗失物', '全部拾取') == 'wait'
    if event == 'paused':
        walker.ctx.run_context.is_context_pause = True
    result = _new_frame(walker, '遗失物', '全部拾取')
    if event in ('checkpoint', 'paused'):
        assert result == 'fail'
        if event == 'checkpoint':
            gate.assert_called_once_with(walker, '贝果-回收遗失物')
        walker.input_worker.tap_interact.assert_called_once()
        return
    assert result == 'wait'
    walker._lost_recover_since -= 6
    if event == 'closed':
        walker._lost_recover_phase = 'closing'
        assert _new_frame(walker, '遗失物') == 'fail'
    elif event == 'switch':
        walker._game_in_foreground.return_value = False
        assert _new_frame(walker) == 'fail'
    else:
        assert _new_frame(walker, '遗失物', '全部拾取') == 'fail'
    assert not walker._lost_recover_done
    assert walker.input_worker.tap_interact.call_count == 2
