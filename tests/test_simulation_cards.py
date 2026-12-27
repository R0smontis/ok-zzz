"""实机菜单、同类卡片和编辑后电量的交叉核验。"""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.simulation_cards import CardEditor, _in_editor, _menu_focus, _outer
from zzz_od.operation.compendium.combat_simulation import CombatSimulation


def load(name):
    path = Path(__file__).parent / 'fixtures/simulation_cards' / f'{name}.webp'
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def frame(op, name, cost=100):
    op.last_screenshot = screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    op.last_screenshot_time += 1
    labels = []

    def put(key, x, y):
        img = load(key)
        screen[y:y+img.shape[0], x:x+img.shape[1]] = img

    if name in ('base', 'editor', 'edit-focus'):
        put('base', 95, 690)
        labels.extend([('锋御耦合试验', 200, 755), (f'240/{cost}', 1550, 1020)])
        if name != 'base':
            screen[730:781, 322:369] = 0
            put(name, 439, 670)
            labels.extend([('开始战斗', 570, 748), ('编辑', 570, 828), ('重命名', 570, 910)])
    else:
        put(name, 240, 105)
        labels.extend([(f'240/{cost}', 1301, 1025), ('保存方案', 1515, 1023),
                       ('取消选中', 1660, 1023), ('选中', 1780, 1023)])

    def read(image, rect):
        return [NS(data=text, center=NS(x=x, y=y)) for text, x, y in labels
                if rect.x1 <= x < rect.x2 and rect.y1 <= y < rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read
    return labels


@pytest.fixture
def op():
    obj = object.__new__(CombatSimulation)
    obj._after_round_wait = Mock()
    obj.last_screenshot_time = 0
    obj._card_editor = None
    obj.op_name = '实战模拟室'
    obj.plan = NS(tab_name='训练', category_name='实战模拟室', mission_type_name='音擎改装',
                  mission_name='锋御耦合试验', is_agent_plan=False, card_num='1')
    obj.ctx = NS(ocr_service=NS(), compendium_service=NS(get_mission_list_data=lambda *args: [obj.plan]),
                 game_config=NS(background_gamepad_type='xbox'), run_context=Mock(),
                 controller=NS(background_mode=True, btn_press=Mock(return_value=True)))
    return obj


def buttons(op):
    return [c.args[0] for c in op.ctx.controller.btn_press.call_args_list]


def test_menu_requires_two_fresh_edit_confirmations_and_no_repeated_actions(op):
    frame(op, 'base')
    assert _outer(op) == (240, 100)
    for _ in range(2):
        assert op.click_card().result == R.WAIT
    assert not buttons(op)
    frame(op, 'base')
    op.click_card()
    assert op.click_card().result == R.RETRY
    assert buttons(op) == ['xbox_a']
    frame(op, 'editor')
    assert _outer(op) is None and _menu_focus(op) == '开始战斗'
    op.click_card()
    for _ in range(3):
        op.click_card()
    assert buttons(op) == ['xbox_a', 'xbox_dpad_down']
    frame(op, 'edit-focus')
    for _ in range(2):
        op.click_card()
    assert len(buttons(op)) == 2
    frame(op, 'edit-focus')
    op.click_card()
    assert op.click_card().is_success
    assert buttons(op) == ['xbox_a', 'xbox_dpad_down', 'xbox_a']
    frame(op, 'five')
    assert _in_editor(op) == 5
    op.choose_card_num()
    assert buttons(op)[-1] == 'xbox_y'
    assert op.choose_card_num().result == R.RETRY
    assert len(buttons(op)) == 4
    frame(op, 'one', 20)
    assert op.choose_card_num().result == R.RETRY
    assert len(buttons(op)) == 4


def test_mixed_enemy_and_disputed_charge_have_no_input(op):
    frame(op, 'five', 80)
    assert _in_editor(op) is None
    frame(op, 'five')
    op.last_screenshot[282:393, 264:426] = 170
    assert _in_editor(op) is None
    frame(op, 'one', 20)
    assert _in_editor(op) == 1
    op.last_screenshot[118:169, 732:786] = 0
    assert _in_editor(op) is None
    assert not buttons(op)


def test_save_once_and_verify_saved_page_and_cost(op):
    op._card_editor = editor = CardEditor('1')
    editor.expected = 1
    frame(op, 'one', 20)
    op.choose_card_num()
    op.choose_card_num()
    assert not buttons(op)
    frame(op, 'one', 20)
    op.choose_card_num()
    assert op.choose_card_num().result == R.RETRY
    frame(op, 'base', 100)
    assert op.choose_card_num().result == R.RETRY
    frame(op, 'base', 20)
    assert op.choose_card_num().is_success and editor.verify_cost(op)
    assert buttons(op) == ['xbox_x']


def test_increment_waits_for_exact_count(op):
    op._card_editor = editor = CardEditor('5')
    editor.expected = 1
    frame(op, 'one', 20)
    op.choose_card_num()
    assert editor.expected == 2
    op.choose_card_num()
    frame(op, 'five')
    op.choose_card_num()
    assert buttons(op) == ['xbox_a']


def test_skip_matching_card_plan_and_stop_before_edit(op):
    frame(op, 'base', 20)
    op.click_card()
    frame(op, 'base', 20)
    assert op.click_card().is_success
    try:
        dry_run.set_stop_before(['实战模拟室-编辑方案'])
        frame(op, 'base')
        op.click_card()
        frame(op, 'base')
        assert op.click_card().is_fail
        assert not buttons(op)
    finally:
        dry_run.set_stop_before([])


def test_refused_input_ends_edit(op):
    op.ctx.controller.btn_press.return_value = False
    frame(op, 'base')
    op.click_card()
    frame(op, 'base')
    assert op.click_card().is_fail
    assert buttons(op) == ['xbox_a']
