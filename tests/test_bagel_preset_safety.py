"""手柄预设选择离线回放。P12 有卡面及备战页，无整套换装后的实录。"""
import json

import cv2
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R

import src.navigation.bagel as nav
from test_bagel_entry_navigation import FIXTURES, _operation, _rows, _show, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.clear_loadout import LOADOUT_CENTERS
from zzz_od.application.bagel.operation.loadout import _same_icon
from zzz_od.application.bagel.operation.transfer import carried_slot_state
from zzz_od.application.bagel.vision.slots import slot_crop


def _recording(name):
    data = json.loads((FIXTURES / f'p12-{name}.json').read_text(encoding='utf-8'))
    return data.get('result', data)['ocr']


def _panel_rows():
    # 整帧录制缺失的单数字由下方真实 OCR 用例独立核实。
    return _recording('preset-panel') + [{'text': '1', 'rect': [880, 224, 26, 34]}]


def _panel(target='0'):
    op = _operation('常规')
    op.loadout_preset = target
    _show(op, 'p12-preset-panel')
    _rows(op, _panel_rows())
    op.ctx.ocr_service.ocr_matcher.run_ocr_single_line.return_value = '3'
    op.last_screenshot_time = 10
    return op


def _prompt(text):
    return {'text': text, 'rect': [750, 470, 250, 40]}


def test_preset0_live_backpack_icon_matches_after_scaling():
    card = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p23-preset0-backpack-icon.png')), cv2.COLOR_BGR2RGB,
    )
    applied = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p23-preset0-applied-backpack.png')), cv2.COLOR_BGR2RGB,
    )
    assert _same_icon(card, applied)


def test_preset_real_ocr_applies_only_once_and_rejects_unchanged_old_equipment(real_ocr):
    op = _panel()
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    assert op.choose_loadout().result == R.WAIT
    assert op._loadout.applied_value == '6600'
    op.last_screenshot_time = 11
    assert op.choose_loadout().result == R.WAIT
    panel = op.last_screenshot
    _show(op, 'p12-prepare-item-focus')
    # 两张实录里都能看到隐匿道具，但在格子中的位置和缩放不同。
    area = op.last_screenshot[468:568, 1660:1760]
    assert _same_icon(panel[581:629, 1285:1333], area)
    assert not _same_icon(panel[581:629, 1440:1488], area)
    op.last_screenshot_time = 12
    assert op.choose_loadout().is_success
    op.last_screenshot_time = 13
    assert op.verify_preset_loadout().is_fail
    assert not op.zero_checked
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_preset_dropped_stale_or_invalid_frames_do_not_advance():
    op = _panel()
    panel = op.last_screenshot
    for screen, stamp in ((None, 10), (panel[:900], 11), (panel, float('inf')),
                          (panel, float('nan')), (panel, None), (panel, 0)):
        op.last_screenshot, op.last_screenshot_time = screen, stamp
        assert op.choose_loadout().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot_time = 12
    assert op.choose_loadout().result == R.WAIT
    _show(op, 'p12-prepare-item-focus')
    for stamp in (12, 11):
        op.last_screenshot_time = stamp
        assert op.choose_loadout().result == R.WAIT
    op.last_screenshot_time = 13
    assert op.choose_loadout().is_success
    assert op.verify_preset_loadout().result == R.WAIT
    op.last_screenshot, op.last_screenshot_time = None, 14
    assert op.verify_preset_loadout().result == R.WAIT
    assert not op.zero_checked
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('change', ['none', 'color', 'item', 'missing', 'backpack', 'safe', 'prompt', 'pause'])
def test_preset_checks_ten_slots_and_empty_containers_after_application(change):
    op = _panel()
    panel = op.last_screenshot
    assert op.choose_loadout().result == R.WAIT
    _show(op, 'p12-tactical-unloaded')
    # 仅在内存合成换装结果，卡 1 的同款不同色装备与不同道具用作反例。
    cards = [nav.preset_slot_centers(op, index) for index in (0, 1)]
    for index, target in enumerate(LOADOUT_CENTERS):
        if change == 'missing' and index == 4:
            continue
        other = (change == 'color' and index == 4) or (change == 'item' and index == 6)
        source = cards[int(other)][index]
        slot_crop(op.last_screenshot, target, half=30)[:] = slot_crop(panel, source, half=30)
    if change != 'missing':
        assert [carried_slot_state(op.last_screenshot, point) for point in LOADOUT_CENTERS] == [
            False, False, False, True, True, True, True, True, False, False,
        ]
    op.last_screenshot_time = 11
    assert op.choose_loadout().is_success
    assert not op.zero_checked
    rows = [row for row in _recording('tactical-unloaded') if row['text'] != '战术道具']
    rows.extend([
        {'text': '0', 'rect': [1320, 218, 25, 30]},
        {'text': '3600', 'rect': [1720, 218, 70, 30]},
        {'text': '3000', 'rect': [1720, 417, 70, 30]},
        {'text': '生命×3', 'rect': [1505, 546, 80, 20]},
        {'text': '修复×3', 'rect': [1672, 546, 80, 20]},
    ])
    if change in ('backpack', 'safe'):
        capacity = '0/15' if change == 'backpack' else '0/1'
        next(row for row in rows if row['text'] == capacity)['text'] = '1' + capacity[1:]
    if change == 'prompt':
        rows.append(_prompt('消耗物资'))
    if change == 'pause':
        op.handle_pause()
    _rows(op, rows)
    op.last_screenshot_time = 12
    result = op.verify_preset_loadout()
    assert result.result == (R.SUCCESS if change == 'none' else R.FAIL)
    assert op.zero_checked == (change == 'none')
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('text', ['确认消耗', '购买', '修复', '耐久不足', '覆盖预设', '请输入方案名称', '扣款500', '收费'])
def test_preset_modal_over_visible_card_is_terminal(text):
    op = _panel()
    _rows(op, _panel_rows() + [_prompt(text)])
    assert op.choose_loadout().is_fail
    _rows(op, _panel_rows())
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['keycap', 'dual', 'overwrite', 'both', 'unreadable'])
def test_preset_missing_or_conflicting_focus_cannot_apply(change):
    op = _panel()
    if change == 'keycap':
        op.last_screenshot[840:882, 532:585] = 0
    elif change == 'dual':
        op.last_screenshot[190:202, 850:1550] = op.last_screenshot[190:202, 80:780]
    elif change == 'overwrite':
        _rows(op, [row for row in _panel_rows() if row['text'] != '应用预设'])
    elif change == 'both':
        _rows(op, _panel_rows() + [{'text': '覆盖预设', 'rect': [610, 844, 112, 34]}])
    else:
        op.last_screenshot[385:445, 475:535] = 0
    assert not op.choose_loadout().is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('target, first, second, price', [
    ('跑刀一组', '跑刀一组甲', '1', '6600'), ('0', '0', '0', '6600'),
    ('0', '0', '1', ''), ('未命名方案', '0', '1', '6600'),
])
def test_preset_name_or_price_ambiguity_prevents_any_input(target, first, second, price):
    op = _panel(target)
    rows = _panel_rows()
    next(row for row in rows if row['text'] == '0')['text'] = first
    rows[-1]['text'] = second
    next(row for row in rows if row['text'] == '6600')['text'] = price
    _rows(op, rows)
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['late', 'prompt', 'refused'])
def test_preset_rejected_or_late_input_and_followup_prompt_never_repeat_a(change):
    op = _panel()
    op.ctx.controller.btn_press.return_value = change != 'refused'
    assert op.choose_loadout().is_fail == (change == 'refused')
    if change == 'late':
        op._loadout._applied_at -= 11
    _show(op, 'p12-prepare-item-focus')
    if change == 'prompt':
        _rows(op, _recording('prepare-item-focus') + [_prompt('是否覆盖')])
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_fail
    assert not op.zero_checked
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('target, reader', [('0', 'preset_focused_card'), ('1', 'preset_focused_card'),
                                            ('0', 'preset_item_quantity')])
@pytest.mark.parametrize('interruption', ['pause', 'stop', 'switch'])
def test_preset_interruption_during_card_read_prevents_input(monkeypatch, target, reader, interruption):
    op = _panel(target)
    read = getattr(nav, reader)

    def interrupt_after_read(operation, screen, *args):
        result = read(operation, screen, *args)
        if interruption == 'pause':
            operation.handle_pause()
        elif interruption == 'stop':
            operation.ctx.run_context.is_context_running = False
        else:
            operation.ctx.controller.background_mode = False
        return result

    monkeypatch.setattr(nav, reader, interrupt_after_read)
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()
    assert op._loadout._applied_at is None and op._loadout._pending_step is None


def test_preset_stopped_before_apply_never_sends_a():
    op = _panel()
    op.ctx.run_context.is_context_running = False
    assert op.choose_loadout().is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['focus', 'agent', 'backpack', 'safe'])
def test_preset_avoids_held_x_if_preparation_changes(change):
    op = _panel()
    _show(op, 'p12-prepare-item-focus')
    rows = _recording('prepare-item-focus')
    if change == 'focus':
        op.last_screenshot[570:710, 1620:1810] = 0
    elif change == 'agent':
        rows.append({'text': '取消出战', 'rect': [1518, 977, 76, 22]})
    elif change == 'backpack':
        rows = [row for row in rows if row['text'] != '0/15']
    else:
        next(row for row in rows if row['text'] == '0/1')['text'] = '1/1'
    _rows(op, rows)
    assert not op.choose_loadout().is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name,button,duration', [
    ('prepare', 'xbox_dpad_right', .12), ('p12-prepare-item-focus', 'xbox_x', 1.0),
])
@pytest.mark.parametrize('delivered', [True, False])
def test_preset_open_does_not_repeat_input_when_panel_is_late(name, button, duration, delivered):
    op = _panel()
    _show(op, name)
    op.ctx.controller.btn_press.return_value = delivered
    result = op.choose_loadout()
    assert result.is_fail != delivered
    for stamp in (11, 12, 13):
        op.last_screenshot_time = stamp
        result = op.choose_loadout()
    assert result.is_fail
    op.ctx.controller.btn_press.assert_called_once_with(button, press_time=duration)
