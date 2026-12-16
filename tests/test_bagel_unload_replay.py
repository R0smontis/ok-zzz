"""仅回放手柄备战页，操作发给模拟手柄。16:9 仅有焦点实帧，16:10 有道具卸下结果。"""
from unittest.mock import Mock, call

import cv2
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import bagel as nav
from test_bagel_entry_navigation import FIXTURES, _operation, _show, real_ocr  # noqa: F401
from test_bagel_preset_replay import _frame
from zzz_od.application.bagel.operation.clear_loadout import BagelClearLoadout, LOADOUT_CENTERS
from zzz_od.application.bagel.operation.transfer import carried_slot_state


def _clear():
    ctx = _operation('常规').ctx
    ctx.run_context.is_context_running = True
    op = BagelClearLoadout(ctx)
    op._after_round_wait = Mock()
    op.handle_init()
    return op


def _part(name):
    return cv2.cvtColor(cv2.imread(str(FIXTURES / f'unload-169-{name}.png')), cv2.COLOR_BGR2RGB)


def _wide(name):
    # 在已脱敏的备战页补回同版式的页脚和右侧焦点。详情覆盖合成为反例。
    screen = _frame('prepare2')
    screen[1003:1065, 1280:1640] = _part('prepare2')
    if name == 'restack':
        screen[255:870, 840:1290] = _part(name)
    elif name != 'prepare2':
        screen[194:842, 1280:1830] = _part(name)
    return screen


def _next(op):
    op.last_screenshot_time += 1
    return op.unload_next()


@pytest.mark.parametrize('name,index', [('prepare2', 0), ('equipr', 3), ('item1', 6), ('item2', 7)])
def test_wide_occupied_slot_footer_and_focus(real_ocr, name, index):
    op = _clear()
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.ocr_service = OcrService(real_ocr)
    screen = op.last_screenshot = _wide(name)
    assert nav.prepare_visible(op, screen) and not nav.unload_dialog_visible(op, screen)
    assert all(carried_slot_state(screen, center) for center in LOADOUT_CENTERS)
    assert nav.unload_slot(op, screen, LOADOUT_CENTERS[index]).is_success
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_wide_agent_focus_must_move_before_short_x(real_ocr):
    op = _clear()
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.ocr_service = OcrService(real_ocr)
    op.last_screenshot = _frame('prepare1')
    assert _next(op).result == R.WAIT and _next(op).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    op.last_screenshot = _wide('prepare2')
    assert _next(op).result == R.WAIT and _next(op).result == R.WAIT
    assert op.pending and op.pending_center is LOADOUT_CENTERS[0]
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_right', press_time=.12), call('xbox_x', press_time=.12)]
    op.ctx.controller.click.assert_not_called()


def test_wide_detail_blocks_unloading_with_background_focus_still_visible(real_ocr):
    op = _clear()
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.ocr_service = OcrService(real_ocr)
    screen = op.last_screenshot = _wide('restack')
    assert nav.prepare_visible(op, screen) and nav.prepare_unload_focus(op, screen)
    assert _next(op).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_tall_controller_focus_and_unload_result_with_real_ocr(real_ocr):
    op = _clear()
    op.ctx.ocr_service = OcrService(real_ocr)
    for name in ('prepare-item-focus', 'tactical-focus', 'tactical-unloaded'):
        path = FIXTURES / f'p12-{name}.png'
        op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        assert _next(op).result == R.WAIT
        result = _next(op)
    assert result.is_success and result.data == {'moved': 1}
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_up', press_time=.12), call('xbox_x', press_time=.12)]
    op.ctx.controller.click.assert_not_called()


def test_changing_focus_does_not_authorize_x_from_single_frame():
    op = _clear()
    for name in ('prepare-item-focus', 'tactical-focus', 'prepare-item-focus', 'tactical-focus'):
        _show(op, 'p12-' + name)
        assert _next(op).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    assert _next(op).result == R.WAIT and op.pending
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


@pytest.mark.parametrize('stamp', [0, 1, None, float('nan'), float('inf')])
def test_invalid_frame_does_not_confirm_or_trigger_unload(stamp):
    op = _clear()
    _show(op, 'p12-tactical-focus')
    assert _next(op).result == R.WAIT
    op.last_screenshot_time = stamp
    assert op.unload_next().result == R.WAIT
    op.last_screenshot_time = 2
    assert op.unload_next().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    assert _next(op).result == R.WAIT and op.pending
    _show(op, 'p12-tactical-unloaded')
    assert _next(op).result == R.WAIT
    op.last_screenshot_time = stamp
    assert op.unload_next().result == R.WAIT
    assert not op.moved
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


@pytest.mark.parametrize('case', ['missing', 'conflicting', 'agent', 'pause', 'stopped', 'delivery'])
def test_unload_requires_verified_action_and_running_controller(monkeypatch, case):
    op = _clear()
    _show(op, 'p12-tactical-focus')
    words = nav._words

    def read(operation, screen, rect):
        if rect.x1 == nav._PREPARE_UNLOAD.x1:
            if case == 'missing':
                return []
            if case == 'conflicting':
                return ['出售', '放入仓储枢纽']
            if case == 'pause':
                op.handle_pause()
                op.handle_resume()
            if case == 'stopped':
                op.ctx.run_context.is_context_running = False
        if rect.x1 == nav._PREPARE_AGENT_ACTION.x1 and case == 'agent':
            return ['取消出战']
        return words(operation, screen, rect)

    monkeypatch.setattr(nav, '_words', read)
    op.ctx.controller.btn_press.return_value = case != 'delivery'
    assert _next(op).result == R.WAIT
    assert _next(op).is_fail and not op.pending
    assert op.ctx.controller.btn_press.call_count == int(case == 'delivery')
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('case', ['filled', 'oversized', 'broken'])
def test_unload_rejects_false_focus(case):
    op = _clear()
    _show(op, 'p12-tactical-focus')
    screen = op.last_screenshot
    if case == 'filled':
        screen[454:581, 1632:1803] = (255, 215, 0)
    elif case == 'oversized':
        cv2.rectangle(screen, (1460, 454), (1800, 580), (255, 215, 0), 5)
    else:
        screen[454:465, 1632:1803] = 0
    assert nav.prepare_unload_focus(op, screen) is None
    assert not _next(op).is_success and not _next(op).is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_pending_x_never_retries_when_target_stays_occupied():
    op = _clear()
    _show(op, 'p12-tactical-focus')
    assert _next(op).result == R.WAIT
    assert _next(op).result == R.WAIT and op.pending
    for _ in range(10):
        result = _next(op)
        if result.is_fail:
            break
    assert result.is_fail and not op.moved
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


def test_controller_does_not_repeat_direction_when_focus_stalls():
    op = _clear()
    _show(op, 'p12-prepare-item-focus')
    for _ in range(7):
        result = _next(op)
    assert result.is_fail and not op.pending
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_up', press_time=.12)


@pytest.mark.parametrize('change', ['slot', 'capacity'])
def test_direction_must_not_change_inventory(change):
    op = _clear()
    _show(op, 'p12-prepare-item-focus')
    assert _next(op).result == R.WAIT and _next(op).result == R.WAIT
    _show(op, 'p12-tactical-unloaded' if change == 'slot' else 'p12-tactical-focus')
    if change == 'capacity':
        op._containers = Mock(return_value={'背包数量': '0/14', '安全箱数量': '0/1'})
    assert _next(op).result == R.WAIT
    assert _next(op).is_fail and not op.pending and not op.moved
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_up', press_time=.12)


@pytest.mark.parametrize('case', ['another-slot', 'capacity', 'safe', 'material', 'pause'])
def test_unexpected_change_after_unload_stops_before_next_x(case):
    op = _clear()
    _show(op, 'p12-tactical-focus')
    # 额外模拟第三格道具，用于核对非目标槽和暂停恢复后的行为。
    third = op.last_screenshot[620:680, 1516:1576]
    third[:30] = 255
    assert _next(op).result == R.WAIT
    assert _next(op).result == R.WAIT and op.pending
    if case == 'pause':
        op.handle_pause()
        op.handle_resume()
    _show(op, 'p12-tactical-unloaded')
    if case != 'another-slot':
        op.last_screenshot[620:680, 1516:1576] = third
    values = op._containers()
    if case == 'capacity':
        values['背包数量'] = '0/14'
    elif case == 'safe':
        values['安全箱数量'] = '0/2'
    elif case == 'material':
        values['背包数量'] = '1/15'
    op._containers = Mock(return_value=values)
    for _ in range(5):
        result = _next(op)
        if result.is_fail:
            break
    assert result.is_fail and op.moved == int(case == 'pause')
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


def test_middle_equipment_is_reached_vertically_from_right_item():
    op = _clear()
    _show(op, 'p12-tactical-focus')
    result = nav.unload_slot(op, op.last_screenshot, LOADOUT_CENTERS[4])
    assert result.result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_up', press_time=.12)


@pytest.mark.parametrize('source', [[1920, 1080], [3024, 1898]])
def test_simulated_all_ten_slots_must_clear_one_at_a_time(source, monkeypatch):
    # 模拟手柄方向映射和卸装后的空槽。此处没有对应的全流程实录。
    op = _clear()
    op.ctx.controller.frame_geometry = {'source': source}
    values = {'背包数量': '0/35', '安全箱数量': '0/2'}
    op._containers = Mock(return_value=values)
    monkeypatch.setattr(nav, 'prepare_visible', lambda *_: True)
    monkeypatch.setattr(nav, '_words', lambda op, _, rect: ['放入仓储枢纽'] if rect.x1 == 1280 else [])
    base = _wide('prepare2')
    base[194:842, 1000:1830] = 35
    for slot in LOADOUT_CENTERS:
        base[slot.y-30:slot.y, slot.x-30:slot.x+30] = 245

    def render(index):
        screen = base.copy()
        x, y = LOADOUT_CENTERS[index].tuple()
        w, h = (109, 169) if index < 3 else (113, 141) if index < 6 else (170, 141)
        box = nav._menu(op, nav.Rect(x-w//2+3, y-h//2+3, x+w//2-3, y+h//2-3))
        cv2.rectangle(screen, (box.x1, box.y1), (box.x2, box.y2), (255, 215, 0), 5)
        op.last_screenshot = screen

    def action(index, button):
        render(index)
        press = op.ctx.controller.btn_press
        press.reset_mock()
        assert _next(op).result == R.WAIT
        press.assert_not_called()
        result = _next(op)
        assert result.result == R.WAIT, result.status
        press.assert_called_once_with('xbox_' + button, press_time=.12)

    moves = (
        (), ((0, 'down'),), ((1, 'down'),), ((2, 'up'), (1, 'up'), (0, 'right')),
        ((3, 'right'),), ((4, 'right'),), ((5, 'down'), (7, 'left')),
        ((6, 'right'),), ((7, 'left'), (6, 'down')), ((8, 'right'),),
    )
    for target, steps in enumerate(moves):
        for index, direction in steps:
            action(index, 'dpad_' + direction)
        action(target, 'x')
        assert op.pending and op.moved == target
        x, y = LOADOUT_CENTERS[target].tuple()
        base[y-30:y+30, x-30:x+30] = 35
        if target == 5:
            values['背包数量'] = '0/15'
        render(target)
        assert _next(op).result == R.WAIT and op.moved == target
        result = _next(op)
        assert not op.pending and op.moved == target + 1, result.status
        op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)
    assert result.is_success and result.data == {'moved': 10}
    op.ctx.controller.click.assert_not_called()
