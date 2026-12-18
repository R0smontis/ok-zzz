"""在模拟控制器上复核预设换装与入场之间的最后一帧。"""
from time import time
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext

from src.navigation import bagel as nav
from src.runtime.frame_geometry import normalize_bgr
from test_bagel_entry_navigation import FIXTURES, _operation, _rows, real_ocr  # noqa: F401
from test_bagel_preset_replay import _enter, _frame, _step
from zzz_od.application.bagel.operation import enter


def _verified(real_ocr):
    ctx = _enter(real_ocr).ctx
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    op = enter.BagelEnter(ctx, difficulty='困难', loadout_preset='2', allow_clear_loadout=True)
    op._after_round_wait = Mock()
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.last_screenshot_time = 10
    _step(op, 'presetagain3')
    op.last_screenshot = _frame('afterapply')
    op.last_screenshot_time += 1
    assert op.choose_loadout().is_success
    op.last_screenshot = _frame('applied3')
    op.last_screenshot_time += 1
    assert op.verify_preset_loadout().is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    ctx.controller.btn_press.reset_mock()
    return op


def test_preset_start_requires_new_frame_and_ignores_only_the_verified_shelf(real_ocr):
    op = _verified(real_ocr)
    verified_at = op.last_screenshot_time
    for stamp in (verified_at, verified_at - 1, float('nan')):
        op.last_screenshot_time = stamp
        assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    # verifyrestored 仅截取左栏货架。在已核实的预设 2 画面中加入此货架。
    frame = _frame('applied3')
    raw = cv2.imread(str(FIXTURES / 'preset-169-entry-shelf.png'))
    frame[455:740, 420:835] = normalize_bgr(raw, width=415, height=285)
    op.last_screenshot, op.last_screenshot_time = frame, verified_at + 1
    assert '修复' in enter.read_entry_warning_text(op.ctx, frame)
    assert '修复' not in op._entry_warning_text(True)
    assert not nav.preset_dialog_visible(op, frame)
    assert op.confirm_entry().status == '等待入场提示'
    op.last_screenshot_time += 1
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_preset_rejects_previous_loadout_on_last_frame_before_start(real_ocr):
    op = _verified(real_ocr)
    op.last_screenshot = _frame('prepare2')
    op.last_screenshot_time += 1
    assert nav.prepare_recommended_value(op, op.last_screenshot) == '72100'
    assert op._loadout.matches_equipment(op.last_screenshot, [True] * 10)
    result = op.confirm_entry()
    assert result.is_fail and '道具数量或装备总价' in result.status
    assert not op.zero_checked and op._entry_clicked_at is None
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('warning', ['未装备武备', '未穿戴队伍装备'])
def test_full_preset_rejects_contradictory_warning_after_start(real_ocr, monkeypatch, warning):
    # 第三张预设实录十格全满。模拟出发后出现另一局零携带的缺装弹窗。
    op = _verified(real_ocr)
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '等待入场提示'
    op.last_screenshot = normalize_bgr(cv2.imread(str(FIXTURES / 'p20-entry-zero-carry-dialog.png')))
    op.last_screenshot_time += 1
    if warning == '未装备武备':
        monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: '存在未装备武备的代理人，是否直接出战？')
    result = op.confirm_entry()
    assert result.is_fail and warning in result.status
    assert not op.zero_checked and not op.confirmed_warnings
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.ctx.controller.click.assert_not_called()
    op.handle_init()
    assert not op._preset_slot_states


@pytest.mark.parametrize('warning,empty,allow', [
    ('未装备武备', 0, True), ('未装备武备', 2, True), ('未装备武备', 4, False),
    ('未穿戴队伍装备', 3, True), ('未穿戴队伍装备', 4, True), ('未穿戴队伍装备', 5, False),
    ('未穿戴队伍装备', None, False), ('未装备武备', None, False),
    ('未装备抗蚀器', 4, True), ('未装备抗蚀器', 3, False), ('未装备抗蚀器', None, False),
])
def test_preset_missing_equipment_warning_needs_matching_empty_slot(monkeypatch, warning, empty, allow):
    from test_bagel_entry_navigation import _show
    op = _operation('常规')
    _show(op, 'p9-entry-after-weapon')
    op.loadout_preset = '0'
    op.zero_checked = op._loadout_done = True
    op._entry_clicked_at = 1
    op._entry_frame_time, op.last_screenshot_time = 10, 11
    if empty is not None:
        op._preset_slot_states = tuple(i != empty for i in range(10))
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: f'{warning}，是否直接出战？')
    assert op.confirm_entry().is_fail != allow
    assert op.ctx.controller.btn_press.call_count == int(allow)
    if allow:
        op.ctx.controller.btn_press.assert_called_with('xbox_a', press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_entry_warning_accepts_corrosion_resist_explanation():
    text = '未装备[抗蚀器](抗蚀器可以提高代理人的生存能力)，是否直接出战？'
    assert enter.entry_warning(text) == '未装备抗蚀器'
    assert enter._DEPLOY_WARNING.fullmatch(text) is not None


@pytest.mark.parametrize('change', ['keyboard', 'missing_line', 'misaligned'])
def test_preset_rechecks_start_key_on_the_deployment_frame(real_ocr, change):
    op = _verified(real_ocr)
    frame = _frame('applied3')
    assert nav._prepare_start_key_visible(op, frame)
    if change == 'keyboard':
        # 录像 A 的键鼠按钮替换第四赛季手柄按钮，保留已核实的预设和推荐金额。
        part = cv2.imread(str(FIXTURES / 'entry-value-prepare-a-hazard.png'))
        frame[900:975, 1520:1850] = part[230:, :, ::-1]
    elif change == 'missing_line':
        frame[922:925, 1587:1610] = 0
    else:
        frame[916:919, 1583:1607] = frame[916:919, 1588:1612].copy()
    assert nav.prepare_visible(op, frame)
    assert nav.prepare_recommended_value(op, frame) == '72100'
    op.last_screenshot = frame
    op.last_screenshot_time += 1
    result = op.confirm_entry()
    assert result.result == R.RETRY and '手柄出发按键' in result.status
    assert op._entry_clicked_at is None
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('change', ['backpack', 'safe', 'unknown', 'keyboard', 'unverified'])
def test_preset_entry_rechecks_containers_and_controller(monkeypatch, change):
    op = _operation('困难')
    op.loadout_preset = '2'
    op._loadout = Mock()
    op._loadout_done = change != 'unverified'
    op.zero_checked = True
    op.ctx.controller.background_mode = change != 'keyboard'
    op._preset_frame_time, op.last_screenshot_time = 10, 11
    op.last_screenshot = _frame('applied3')
    op.round_by_find_and_click_area = Mock()
    values = {'背包数量': '0/35', '安全箱数量': '0/2'}
    if change == 'backpack':
        values['背包数量'] = '1/35'
    elif change == 'safe':
        values['安全箱数量'] = '1/2'
    elif change == 'unknown':
        values['安全箱数量'] = ''
    monkeypatch.setattr(nav, 'prepare_containers', lambda *_: values)
    monkeypatch.setattr(nav, 'prepare_visible', lambda *_: True)
    monkeypatch.setattr(nav, 'preset_dialog_visible', lambda *_: False)
    assert op.confirm_entry().result == (R.WAIT if change == 'unknown' else R.FAIL)
    assert op._entry_clicked_at is None
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


def test_preset_never_unloads_starting_equipment(real_ocr, monkeypatch):
    op = _enter(real_ocr)
    op.allow_clear_loadout = True
    op.last_screenshot = _frame('prepare2')
    monkeypatch.setattr(enter, 'BagelClearLoadout', Mock())
    assert op.verify_zero_loadout().status == '选择预设'
    assert op.clear_starting_loadout().is_fail
    assert not op.clear_attempted
    enter.BagelClearLoadout.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


def _support_entry(real_ocr):
    ctx = _enter(real_ocr).ctx
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    op = enter.BagelEnter(ctx, difficulty='常规', support_only=True, allow_clear_loadout=True)
    op.operation_start_time, op.pause_total_time = time() - 1, 0
    op._after_round_wait = Mock()
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[150:972, 988:1840] = cv2.imread(str(FIXTURES / 'support-prepare.png'))[:, :, ::-1]
    op.last_screenshot, op.last_screenshot_time = frame, 10
    return op


def test_combat_support_kit_accepts_exact_live_price_and_rechecks_before_start(real_ocr):
    op = _support_entry(real_ocr)
    result = op.verify_zero_loadout()
    assert result.is_success and op.zero_checked, result.status
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '等待入场提示'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.last_screenshot[:] = 0
    op.last_screenshot[425:773, 408:1520] = cv2.imread(str(FIXTURES / 'support-warning.png'))[:, :, ::-1]
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '助战物资低于推荐价值'
    op.ctx.controller.btn_press.assert_called_with('xbox_a', press_time=.12)
    # 第二个弹窗与前一个相隔不到半秒；实机裁框 OCR 把右方括号读成了「】」。
    op.last_screenshot[:] = 0
    op.last_screenshot[425:773, 408:1520] = cv2.imread(str(FIXTURES / 'support-corrosion.png'))[:, :, ::-1]
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '未装备抗蚀器'
    assert op.ctx.controller.btn_press.call_count == 3
    op.ctx.controller.btn_press.assert_called_with('xbox_a', press_time=.12)


def test_combat_support_rejects_unlocked_weapon_and_never_clears_personal_equipment(real_ocr):
    op = _support_entry(real_ocr)
    assert op.verify_zero_loadout().is_success
    op.last_screenshot[525:550, 1385:1409] = 0
    op.last_screenshot_time += 1
    assert op.confirm_entry().is_fail and not op.zero_checked
    assert op.verify_zero_loadout().is_fail
    op.last_screenshot = _frame('applied3')
    assert op.verify_zero_loadout().is_fail
    assert op.clear_starting_loadout().is_fail
    op.ctx.controller.btn_press.assert_not_called()


def _shelf():
    return [{'text': word, 'rect': [x - 35, 571, 70, 18]} for x, word in zip(
        (472, 574, 679, 782), ('修复×2', '生命×1', '生命×3', '生命×2'))]


@pytest.mark.parametrize('change', [None, 'missing', 'position', 'extra', 'count', 'name', 'modal', 'resource'])
def test_shelf_requires_complete_row_and_never_hides_a_dialog(change):
    op = _operation('困难')
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.zero_checked = True
    op.last_screenshot = _frame('applied3')
    rows = _shelf()
    if change == 'missing':
        rows.pop()
    elif change == 'position':
        rows[0]['rect'][0] += 50
    elif change == 'extra':
        rows.append({'text': '未知', 'rect': [875, 571, 70, 18]})
    elif change == 'count':
        rows[0]['text'] = '修复×4'
    elif change == 'name':
        rows[1]['text'] = '未知×1'
    elif change in ('modal', 'resource'):
        rows.append({'text': '修复×3' if change == 'modal' else '消耗物资', 'rect': [875, 482, 120, 28]})
    _rows(op, rows + [
        {'text': '预设组合', 'rect': [1086, 866, 114, 35]},
        {'text': '前往空洞', 'rect': [1636, 868, 118, 33]},
    ])
    assert nav.preset_dialog_visible(op, op.last_screenshot) == (change is not None)
    if change is None:
        assert op._entry_warning_text(True) == ''
        assert '修复' in op._entry_warning_text(False)
    else:
        assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_prepare_shelf_right_three_cells_ignored_but_center_prompt_kept():
    op = _operation('困难')
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.zero_checked = True
    op.last_screenshot = _frame('applied3')
    rows = [{'text': word, 'rect': [x - 35, 571, 70, 18]} for x, word in zip(
        (574, 679, 782), ('生命×3', '修复×3', '生命×3'))]
    _rows(op, rows + [
        {'text': '预设组合', 'rect': [1086, 866, 114, 35]},
        {'text': '前往空洞', 'rect': [1636, 868, 118, 33]},
    ])
    assert op._entry_warning_text(True) == ''
    assert '修复' in op._entry_warning_text(False)
    _rows(op, rows + [
        {'text': '预设组合', 'rect': [1086, 866, 114, 35]},
        {'text': '前往空洞', 'rect': [1636, 868, 118, 33]},
        {'text': '修复×3', 'rect': [875, 482, 120, 28]},
    ])
    assert '修复' in op._entry_warning_text(True)


def test_entry_warning_merges_overlapping_ocr_boxes_once():
    op = _operation('困难')
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()

    def row(x, y, width, text):
        height = 37
        return SimpleNamespace(
            x=x, y=y, w=width, h=height, data=text,
            center=SimpleNamespace(x=x + width // 2, y=y + height // 2),
        )

    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        row(432, 497, 264, '当前装备价值为0，未'),
        row(674, 497, 364, '未达到推荐价值258000，'),
        row(1017, 499, 250, '将会面临极大挑战，'),
        row(1281, 500, 195, '是否继续前往？'),
    ]
    text = enter.read_entry_warning_text(op.ctx, _frame('applied3'))
    assert text == '当前装备价值为0，未达到推荐价值258000，将会面临极大挑战，是否继续前往？'
    assert enter.entry_warning(text, '258000') == '零装备价值'


def test_pause_during_final_value_read_blocks_start(monkeypatch):
    op = _operation('困难')
    op.zero_checked = True
    monkeypatch.setattr(nav, 'prepare_visible', lambda *_: True)
    monkeypatch.setattr(nav, 'prepare_recommended_value', lambda *_: op.handle_pause() or '72100')
    assert nav.start_from_prepare(op, _frame('applied3')).is_fail
    op.ctx.controller.btn_press.assert_not_called()
