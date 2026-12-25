"""Warehouse navigation from real game frames, with no destructive confirmation."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import disc_dismantle as discs
from src.navigation.warehouse import warehouse_tab
from zzz_od.application.drive_disc_dismantle.drive_disc_dismantle_app import DriveDiscDismantleApp
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.transport import Transport
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/warehouse'


def filter_op(chosen=(), focus='B', count=0):
    op = operation(DriveDiscDismantleApp)
    op.config = SimpleNamespace(dismantle_level='B', dismantle_abandon=False)
    rows = []
    for name, (x, y) in discs.POSITIONS.items():
        rows.append(SimpleNamespace(data=name.replace('弃', '棄'), center=SimpleNamespace(x=x, y=y)))
        if name == focus:
            op.last_screenshot[y-25:y+25, x-160:x+160] = (108, 131, 0)
        op.last_screenshot[y-20:y+20, x-155:x+155] = (0, 139, 255) if name in chosen else (28, 28, 28)
    for label in ('快速选择', '重置', '确认'):
        rows.append(SimpleNamespace(data=label, center=SimpleNamespace(x=800, y=780)))
    rows.append(SimpleNamespace(data=f'符合以上条件的驱动盘数量：{count}', center=SimpleNamespace(x=960, y=710)))
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=Mock(return_value=rows))
    return op


def test_dismantle_navigation_and_empty_filter_cancel_without_confirmation():
    op = filter_op(focus=discs.ABANDON)
    assert op.choose_level().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)
    op = filter_op()
    assert op.choose_level().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op = filter_op({'B'})
    assert op.choose_level().is_success and op.choose_abandon().is_success
    assert op.click_filter_confirm().status == op.EMPTY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    assert op.click_salvage().is_fail


@pytest.mark.parametrize('chosen,count,focus', [
    ({'B'}, 1, None), ({'A及以下'}, 1, 'B'), ({'S及以下'}, 1, 'B'),
    ({'B', discs.ABANDON}, 1, 'B'), ({'B'}, 301, 'B'), (set(), 0, 'B'),
])
def test_filter_confirmation_rejects_wrong_grade_abandon_count_or_focus(chosen, count, focus):
    op = filter_op(chosen, focus, count)
    assert op.click_filter_confirm().is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_quick_select_does_not_dismantle_when_selected_count_changes(monkeypatch):
    op = filter_op({'B'}, count=1)
    assert op.click_filter_confirm().is_success
    monkeypatch.setattr(discs, 'selected_count', lambda _: 2)
    assert op.click_salvage().is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


@pytest.mark.parametrize('grade,level,abandon,focus,pressed', [
    ('S', 'B', False, True, False),
    ('S', 'B', True, False, False),
    ('S', 'B', True, True, True),
    ('S', 'A及以下', False, True, False),
    ('S', 'S及以下', False, True, True),
    ('A', 'B', False, True, False),
    ('A', 'B', True, True, True),
    ('A', 'A及以下', False, False, False),
    ('A', 'A及以下', False, True, True),
    ('A', 'S及以下', False, True, True),
    ('', 'A及以下', False, True, False),
    ('AS', 'S及以下', True, True, False),
])
def test_dismantle_warning_checks_grade_config_and_confirmation_focus(grade, level, abandon, focus, pressed):
    op = filter_op({level, discs.ABANDON} if abandon else {level}, count=5)
    op._count = 5
    op.config.dismantle_level = level
    op.config.dismantle_abandon = abandon
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        SimpleNamespace(data=t, center=SimpleNamespace(x=x, y=y))
        for t, x, y in [(f'选中的驱动盘稀有度包含{grade}级，', 948, 505), ('确认要分解吗？', 954, 544),
                        ('取消', 827, 648), ('确认', 1129, 646)]]
    if focus:
        op.last_screenshot[615:675, 980:1250] = (220, 210, 0)
    assert op.click_salvage_confirm().is_success == pressed
    assert op.ctx.controller.btn_press.called == pressed


def test_warehouse_count_must_decrease_by_verified_amount():
    op = filter_op()
    op._count, op._before, op._leaving = 1, 169, True
    for actual in (169, 167, 168):
        op.ctx.ocr_service.get_ocr_result_list.return_value = [SimpleNamespace(data=f'驱动仓库[{actual}/3000]')]
        assert op.back_to_storage().is_success == (actual == 168)
    op.ctx.controller.btn_press.assert_not_called()


def fixture(name):
    op = operation(Transport)
    screen = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    data = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], center=Rect(r['rect'][0], r['rect'][1],
             r['rect'][0]+r['rect'][2], r['rect'][1]+r['rect'][3]).center) for r in data['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    return op, screen


def test_wengine_switches_to_drive_discs_with_rb_then_requires_new_title():
    op, screen = fixture('wengine')
    assert warehouse_tab(op, screen, '仓库-驱动仓库').result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)
    _, screen = fixture('drive-discs')
    op.ctx.ocr_service = fixture('drive-discs')[0].ctx.ocr_service
    assert warehouse_tab(op, screen, '仓库-驱动仓库').is_success
    assert op.ctx.controller.btn_press.call_count == 1


@pytest.mark.parametrize('name', ['drive-discs', 'drive-discs-keyboard', 'drive-discs-controller'])
def test_drive_discs_title_is_sufficient_with_either_prompt_mode(name):
    op, screen = fixture(name)
    assert warehouse_tab(op, screen, '仓库-驱动仓库').is_success
    op.ctx.controller.btn_press.assert_not_called()
    assert warehouse_tab(op, screen, '仓库-音擎仓库').result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_lb', press_time=.12)


def test_ignored_switch_is_bounded_and_ds4_uses_r1():
    op, screen = fixture('wengine')
    op.ctx.game_config.background_gamepad_type = 'ds4'
    for _ in range(3):
        assert warehouse_tab(op, screen, '仓库-驱动仓库').result == R.WAIT
    assert warehouse_tab(op, screen, '仓库-驱动仓库').is_fail
    assert op.ctx.controller.btn_press.call_count == 3
    assert all(c.args == ('ds4_r1',) for c in op.ctx.controller.btn_press.call_args_list)


def test_missing_or_ambiguous_title_sends_no_input():
    op, screen = fixture('wengine')
    for rows in ([], [SimpleNamespace(data='音擎仓库'), SimpleNamespace(data='驱动仓库')]):
        op.ctx.ocr_service.get_ocr_result_list = Mock(return_value=rows)
        assert warehouse_tab(op, screen, '仓库-驱动仓库').result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_dismantle_is_not_mistaken_for_a_plain_tab():
    op, screen = fixture('drive-discs')
    assert warehouse_tab(op, screen, '仓库-驱动仓库-驱动盘拆解') is None
    op.ctx.controller.btn_press.assert_not_called()


def test_context_routes_via_tab_without_legacy_clicks():
    op, screen = fixture('wengine')
    context = ZContext.__new__(ZContext)
    context.screen_loader = SimpleNamespace(get_screen_route=Mock(return_value=SimpleNamespace(
        can_go=True, node_list=[SimpleNamespace(to_screen='仓库-驱动仓库')])))
    result = context.navigate_background_screen(op, screen, '仓库-驱动仓库-驱动盘拆解', current='仓库-音擎仓库')
    assert result.result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)
    op.ctx.controller.btn_press.reset_mock()
    context.screen_loader.get_screen_route.return_value.node_list[0].to_screen = '仓库-驱动仓库-驱动盘拆解'
    result = context.navigate_background_screen(op, screen, '仓库-驱动仓库-驱动盘拆解', current='仓库-驱动仓库')
    assert result.is_fail and '尚未核验' in result.status
    op.ctx.controller.btn_press.assert_not_called()
