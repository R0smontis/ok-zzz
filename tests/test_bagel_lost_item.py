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
    walker.input_worker = Mock()
    walker.round_wait = Mock(return_value='wait')
    walker.round_success = Mock(return_value='done')
    walker._release_forward = Mock()
    walker._record_input = Mock()
    walker._ready = Mock(return_value=True)
    walker._prompts = Mock(return_value=SimpleNamespace(selected=PromptRow(589, 'lost_item', '小拾遗')))
    walker._lost_panel_visible = Mock(return_value=False)
    walker.ctx = SimpleNamespace()
    walker.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    return walker


def test_lost_item_recovery_opens_picks_and_closes(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(route_walker.time, 'monotonic', lambda: now[0])
    back = Mock()
    monkeypatch.setattr(route_walker, 'press_back', back)
    walker = _walker()

    walker._recover_lost_items()
    walker.input_worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    assert walker._lost_recover_phase == 'opening'

    now[0] = 103.0
    walker._lost_panel_visible.return_value = True
    walker._recover_lost_items()
    walker.input_worker.tap_interact.assert_called_with(INTERACT_HOLD_SECONDS)
    assert walker._lost_recover_phase == 'picking'

    # 全部拾取后按钮仍在，第四次尝试后按 B 关闭面板并继续路线。
    walker._lost_recover_attempts = 4
    now[0] = 106.0
    walker._recover_lost_items()
    back.assert_called_once_with(walker.ctx)
    assert walker._lost_recover_phase == 'closing'

    walker._lost_panel_visible.return_value = False
    now[0] = 108.0
    assert walker._recover_lost_items() == 'done'
    assert walker._lost_recover_done
    walker.input_worker.tap_interact.assert_has_calls([
        call(INTERACT_TAP_SECONDS), call(INTERACT_HOLD_SECONDS),
    ])
