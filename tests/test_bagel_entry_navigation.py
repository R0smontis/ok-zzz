"""Replay the captured gamepad entry sequence without entering a game."""
import json
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from onedragon.base.operation import dry_run
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.bagel.operation.deposit import BagelDeposit
from zzz_od.application.bagel.operation.exit import BagelExit
from zzz_od.application.bagel.operation.go_back import BagelReturn
from zzz_od.application.bagel.vision.template import has_template, input_template_id
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, crop_minimap, load_map_locators
from zzz_od.application.bagel.operation.enter import BagelEnter
from zzz_od.application.bagel.operation import enter


FIXTURES = Path(__file__).parent / 'fixtures/bagel'


def _rows(op, ocr):
    """Feed recorded OCR rows through the area filter the game code applies."""
    rows = [(row['text'], Rect(x, y, x + w, y + h))
            for row in ocr for x, y, w, h in [row['rect']]]

    def read_rows(image, rect, **_):
        return [SimpleNamespace(data=text, center=box.center, x=box.center.x, y=box.center.y) for text, box in rows
                if rect.x1 <= box.x1 and box.x2 <= rect.x2 and rect.y1 <= box.y1 and box.y2 <= rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read_rows

    def convert_rows(items):
        result = {}
        for item in items:
            result.setdefault(item.data, []).append(item)
        return result

    op.ctx.ocr_service.convert_list_to_map = convert_rows
    areas = {'计时': Rect(1590, 46, 1775, 110), '提示': Rect(420, 455, 1500, 590)}
    op.ctx.screen_loader.get_area.side_effect = lambda _, name: (
        SimpleNamespace(pc_rect=areas[name], color_range=None) if name in areas else None
    )


def _show(op, name):
    prefix = '' if name.startswith(('p1-', 'p3-', 'p8-', 'p9-', 'p12-')) else 'entry-'
    path = FIXTURES / f'{prefix}{name}.png'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    result = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    _rows(op, result.get('result', result)['ocr'])


def _operation(difficulty):
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = {'source': [3024, 1898]}  # the client the fixtures were captured from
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
    op.last_screenshot_time += 1
    assert op.open_map().is_success
    assert op.choose_map().result == R.WAIT
    _show(op, 'map-normal')
    op.last_screenshot_time += 1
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


def test_preset_entry_requires_new_frames_and_verified_equipment():
    op = _operation('常规')
    op.loadout_preset = '跑刀套'
    _show(op, 'prepare')
    assert op.verify_zero_loadout().status == '选择预设'
    assert op.confirm_entry().is_fail
    op._loadout = Mock()
    op._loadout.step.side_effect = [None, 'done']
    for stamp in (10, 10, 9):
        op.last_screenshot_time = stamp
        assert op.choose_loadout().result == R.WAIT
    assert op._loadout.step.call_count == 1
    op.last_screenshot_time = 11
    assert op.choose_loadout().is_success
    assert op.verify_preset_loadout().result == R.WAIT
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot_time = 12
    assert op.verify_preset_loadout().is_success
    assert op.zero_checked
    op._bagel_preset_steps = 3
    op._bagel_preset_focus_steps = 6
    op.handle_init()
    assert op._bagel_preset_steps == op._bagel_preset_focus_steps == 0
    assert op._preset_frame_time is None and not op.zero_checked


def test_pause_invalidates_pending_preparation_actions(monkeypatch):
    op = _operation('常规')
    _show(op, 'map-normal')
    op.loadout_preset = '跑刀套'
    op.allow_clear_loadout = True
    op._loadout = Mock()
    monkeypatch.setattr(enter, 'BagelPickKeycard', Mock())
    monkeypatch.setattr(enter, 'BagelClearLoadout', Mock())
    op.handle_pause()
    assert op.open_prepare().status == '重新核对选图'
    assert op.choose_loadout().is_fail
    assert op.pick_card().is_fail
    assert op.clear_starting_loadout().is_fail
    op._loadout.step.assert_not_called()
    enter.BagelPickKeycard.assert_not_called()
    enter.BagelClearLoadout.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT


@pytest.mark.parametrize('breakpoint', ['确认入场并等待加载', '贝果-确认入场', None])
def test_only_entry_confirmation_node_can_send_first_input(monkeypatch, breakpoint):
    op = _operation('常规')
    _show(op, 'prepare')
    monkeypatch.setattr(enter, 'carried_slot_state', lambda *_: False)
    op.ctx.run_context.is_context_stop = False
    op.ctx.run_context.is_context_pause = False
    op.ctx.dismiss_info_popup = None

    def screenshot():
        op.last_screenshot_time += 0.2
        return op.last_screenshot

    op.screenshot = screenshot
    op.after_operation_done = Mock()
    init = op._init_network

    def start_on_preparation():
        init()
        op._current_node = op._node_map['核对零携带']

    op._init_network = start_on_preparation
    actions = []

    def press(key, **_):
        actions.append((op._current_node.cn, key))
        return True

    op.ctx.controller.btn_press.side_effect = press
    op.last_screenshot_time = time()
    op.is_bagel_result = lambda: bool(actions)
    node = '确认入场并等待加载'
    gates = [breakpoint] if breakpoint else []
    dry_run.set_stop_before(gates)
    try:
        result = op.execute()
        hits = dry_run.hits()
    finally:
        dry_run.set_stop_before(())
    assert result.success is (breakpoint is None)
    assert actions == ([] if breakpoint else [(node, 'xbox_start')])
    assert [hit['node'] for hit in hits] == gates


@pytest.mark.parametrize('case', ['blocked', 'partial', 'changed', 'unknown', 'other', 'paused', 'carry'])
def test_start_reconsiders_only_a_verified_empty_report_on_a_fresh_frame(case):
    op = _operation('常规')
    _show(op, 'prepare')
    op.zero_checked = True
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.last_screenshot_time = time()
    controller = op.ctx.controller
    pad = controller.btn_controller
    pad.pressed_reports = None if case == 'unknown' else 7
    guard = pad.focus_guard
    guard.closed = guard.blocked = False
    guard.blocked_time = 0
    op._gamepad_clock = (guard, 0., None)
    op._read_carry = Mock(return_value=({'背包数量': '0/15', '安全箱数量': '0/1'}, [False] * 10))

    def refuse(*args, **kwargs):
        guard.blocked = case != 'other'
        if case == 'partial':
            pad.pressed_reports += 1
        if case == 'changed':
            controller.btn_controller = Mock(pressed_reports=7)
        if case == 'paused':
            op.handle_pause()
        return False

    controller.btn_press.side_effect = refuse
    result = op.confirm_entry()
    controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    assert not op.entry_requested
    if case not in ('blocked', 'carry'):
        assert result.is_fail
        return
    assert result.result == R.RETRY and '拦截' in result.status
    guard.blocked = False
    controller.btn_press.side_effect = None
    controller.btn_press.return_value = True
    assert op.confirm_entry().result == R.WAIT
    controller.btn_press.assert_called_once()
    op.last_screenshot_time += 1
    if case == 'carry':
        op._read_carry.return_value[1][0] = True
        assert op.confirm_entry().is_fail and not op.entry_requested
        controller.btn_press.assert_called_once()
    else:
        assert op.confirm_entry().result == R.WAIT and op.entry_requested
        assert controller.btn_press.call_count == 2
    assert op._read_carry.call_count == 2


def test_nonzero_preparation_warning_is_not_auto_confirmed():
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    _show(op, 'p9-entry-start')
    result = op.confirm_entry()
    assert result.is_fail and '未核对常规零战备价值' in result.status
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('value,done,allowed', [
    ('1500', True, True), ('1500', False, False), ('', True, False), ('6600', True, False),
])
def test_regular_preset_warning_checks_applied_card(value, done, allowed):
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    op.loadout_preset = '低价套'
    op._loadout_done = done
    op._loadout = SimpleNamespace(applied_value=value)
    _show(op, 'p9-entry-start')
    result = op.confirm_entry()
    if allowed:
        assert result.result == R.WAIT and result.status == '预设低于推荐价值'
        assert op.confirm_entry().result == R.WAIT
        op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    else:
        assert result.is_fail
        op.ctx.controller.btn_press.assert_not_called()


def test_preset_warning_through_real_ocr(real_ocr):
    from onedragon.base.matcher.ocr.ocr_service import OcrService

    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    op.loadout_preset = '低价套'
    op._loadout_done = True
    op._loadout = SimpleNamespace(applied_value='1500')
    _show(op, 'p9-entry-start')
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    assert op.confirm_entry().status == '预设低于推荐价值'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('case', ['blocked', 'delivered', 'dialog_changed', 'paused'])
def test_entry_warning_rechecks_text_and_focus_only_after_a_pre_send_block(case):
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    _show(op, 'p9-entry-after-weapon')
    op.last_screenshot_time = time()
    controller = op.ctx.controller
    pad = controller.btn_controller
    pad.pressed_reports = 11
    guard = pad.focus_guard
    guard.closed, guard.blocked, guard.blocked_time = False, False, 0
    op._gamepad_clock = (guard, 0., None)

    def refuse(*args, **kwargs):
        guard.blocked = True
        if case == 'delivered':
            pad.pressed_reports += 1
        return False

    controller.btn_press.side_effect = refuse
    result = op.confirm_entry()
    assert not op.confirmed_warnings and op._pending_warning is None
    controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    if case == 'delivered':
        assert result.is_fail
        return
    assert result.result == R.RETRY and '重新核对入场提示' in result.status
    controller.btn_press.side_effect = None
    controller.btn_press.return_value = True
    guard.blocked = False
    assert op.confirm_entry().status == '等待入场提示新画面'
    controller.btn_press.assert_called_once()
    op.last_screenshot_time += 1
    if case == 'dialog_changed':
        op._has_entry_dialog = Mock(return_value=True)
    if case == 'paused':
        op.handle_pause()
    result = op.confirm_entry()
    if case == 'blocked':
        assert result.result == R.WAIT and op._pending_warning in op.confirmed_warnings
        assert controller.btn_press.call_count == 2
    else:
        assert result.is_fail
        controller.btn_press.assert_called_once()


def test_regular_entry_confirms_sampled_warning_once():
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    _show(op, 'p9-entry-after-weapon')
    assert op.confirm_entry().result == R.WAIT
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    _show(op, 'p1-run-hud')
    assert op.confirm_entry().status == '等待局内新画面'
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '已进入雅努斯幻境常规'
    op.ctx.controller.click.assert_not_called()


def test_exit_opens_the_menu_when_ocr_cannot_read_the_countdown():
    """Live 16:9 run: OCR returned no countdown row, the run was left to time out."""
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [2560, 1440]}
    exit_op = BagelExit(ctx)
    exit_op._after_round_wait = Mock()
    exit_op.round_by_find_area = Mock(return_value=exit_op.round_retry())
    _show(exit_op, 'p1-run-hud-169')
    assert exit_op.in_run_hud()
    assert exit_op.open_menu().result == R.WAIT
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == ['xbox_start']


def test_exit_checkpoint_keeps_confirmation_dialog_intact():
    ctx = _operation('常规').ctx
    op = BagelExit(ctx)
    _show(op, 'p8-run-exit-confirm')
    dry_run.set_stop_before(['贝果-确认退出'])
    try:
        assert op.confirm_exit().status == '调试演练停止'
        ctx.run_context.stop_running.assert_called_once()
    finally:
        dry_run.set_stop_before(())
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()


def test_exit_requires_observed_transition_before_next_button():
    ctx = _operation('常规').ctx
    exit_op = BagelExit(ctx)
    exit_op._after_round_wait = Mock()
    exit_op.node_clicked = False
    exit_op.round_by_find_area = Mock(return_value=exit_op.round_retry())
    _show(exit_op, 'p1-run-hud')
    assert exit_op.open_menu().result == R.WAIT
    _show(exit_op, 'p8-run-pause')
    assert not exit_op.in_run_hud()
    assert exit_op.open_menu().status == '已到暂停菜单'
    assert exit_op.click_exit().result == R.WAIT
    assert exit_op.click_exit().result == R.WAIT
    _show(exit_op, 'p8-run-exit-confirm')
    assert exit_op.click_exit().status == '已到退出确认'
    assert exit_op.confirm_exit().result == R.WAIT
    assert exit_op.confirm_exit().result == R.WAIT
    _show(exit_op, 'p9-run-result')
    assert exit_op.confirm_exit().status == '已到贝果结算'
    assert exit_op.wait_result().result == R.WAIT
    assert exit_op.wait_result().result == R.WAIT
    _show(exit_op, 'p9-run-warehouse')
    assert exit_op.wait_result().is_success
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == [
        'xbox_start', 'xbox_y', 'xbox_a', 'xbox_a',
    ]
    ctx.controller.click.assert_not_called()


def test_minimap_restores_live_geometry_without_changing_foreground_crop():
    op = _operation('常规')
    _show(op, 'p1-run-hud')
    op.ctx.controller.frame_geometry = {'source': [3024, 1898]}
    rect = Rect(1533, 206, 1734, 407)
    locator = MultiMapLocator(load_map_locators())
    locator.lock_map('雅努斯幻境')
    op.ctx.controller.background_mode = False
    assert locator.locate(crop_minimap(op.ctx, op.last_screenshot, rect)) is None
    op.ctx.controller.background_mode = True
    result = locator.locate(crop_minimap(op.ctx, op.last_screenshot, rect))
    assert result is not None and result[0].name == '雅努斯幻境/Custom'
    assert abs(result[2][0] - 602) <= 3 and abs(result[2][1] - 18) <= 3


def test_sampled_controller_interact_glyph_is_distinct_from_plain_hud():
    op = _operation('常规')
    rect = Rect(1267, 430, 1323, 750)
    template = input_template_id(op.ctx, 'interact_key_f')
    _show(op, 'p3-run-prompt')
    assert has_template(op.last_screenshot, rect, template, .85)
    _show(op, 'p1-run-hud')
    assert not has_template(op.last_screenshot, rect, template, .85)


def test_empty_warehouse_returns_without_deposit_or_sale():
    ctx = _operation('常规').ctx
    deposit = BagelDeposit(ctx)
    deposit._after_round_wait = Mock()
    deposit.round_by_find_area = Mock(return_value=deposit.round_retry())
    _show(deposit, 'p9-run-warehouse')
    deposit.last_screenshot_time = 1
    result = deposit.prepare_and_click()
    assert result.is_success and result.status == deposit.STATUS_EMPTY
    assert deposit.warehouse_before == 26
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()
    back = BagelReturn(ctx)
    back._after_round_wait = Mock()
    back.round_by_find_area = Mock(return_value=back.round_retry())
    _show(back, 'p9-run-warehouse')
    assert back.return_station().is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    _show(back, 'p9-warehouse-return')
    assert back.wait_entry().status == '已返回贝果入口'


def test_presets_open_by_held_x_only_outside_agent_focus():
    from src.navigation.bagel import open_presets
    op = _operation('常规')
    _show(op, 'prepare')
    assert open_presets(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    op.ctx.controller.btn_press.reset_mock()
    _show(op, 'p12-prepare-item-focus')
    assert open_presets(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=1.0)
    op.ctx.controller.btn_press.reset_mock()
    _show(op, 'p12-preset-panel')
    assert open_presets(op, op.last_screenshot).is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_preset_panel_page_and_card_headers_from_the_fixture_rows():
    """p12 回放：面板页数解析 (2/5)；卡头读出 0/6600、价值 29500、未命名方案 三条。

    录制行里卡 1 的序号 `1` 本来就没被整帧 OCR 读出（真后端在裁带里也不稳定读单数字），
    名称字段允许为空——预设按名选择以用户改名后的中文名为前提，序号行不参与。
    """
    from src.navigation.bagel import preset_cards, preset_page, preset_panel_visible
    op = _operation('常规')
    _show(op, 'p12-preset-panel')
    assert preset_panel_visible(op, op.last_screenshot)
    assert preset_page(op, op.last_screenshot) == (2, 5)
    assert preset_cards(op, op.last_screenshot) == [('0', '6600'), ('', '29500'), ('未命名方案', '')]


def test_preset_cards_through_the_real_ocr(real_ocr):
    """真后端读取三张卡，单数字名称不能被键帽或价值取代。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import preset_cards
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p12-preset-panel.png')), cv2.COLOR_BGR2RGB)
    cards = preset_cards(op, screen)
    assert cards == [('0', '6600'), ('1', '29500'), ('未命名方案', '')]


def test_match_preset_card_threshold_uniqueness_and_normalization():
    """LCS ≥ 0.8 才收，双命中与零命中都拒；OCR 空格误读归一后仍能命中。"""
    from src.navigation.bagel import match_preset_card, preset_name_ratio
    cards = [('未命名方案', '6600'), ('跑刀一队', '29500')]
    # 阈值边界：lcs 4/max 5 = 0.8 收；lcs 3/5 = 0.6 拒
    assert preset_name_ratio('未命名方案', '未命名方') == 0.8
    assert match_preset_card(cards, '未命名方') == 0
    assert preset_name_ratio('未命名方案', '未命名') == 0.6
    assert match_preset_card(cards, '未命名') is None
    # 精确命中唯一一张
    assert match_preset_card(cards, '跑刀一队') == 1
    # 零命中拒绝
    assert match_preset_card(cards, '不存在的队') is None
    # 双命中拒绝：目标同时与两张卡都过阈值（两张卡只差中间一个数字）
    twins = [('雅努斯跑刀一号', ''), ('雅努斯跑刀二号', '')]
    assert preset_name_ratio('雅努斯跑刀一号', '雅努斯跑刀号') == pytest.approx(6 / 7)
    assert match_preset_card(twins, '雅努斯跑刀号') is None
    # OCR 带空格归一：去掉空格后命中
    assert match_preset_card([('跑刀 一队', '')], '跑刀一队') == 0
    # 空名卡不参与匹配
    assert match_preset_card([('', '6600')], '跑刀一队') is None


def test_pad_unloads_only_the_focused_occupied_slot_with_x():
    from zzz_od.application.bagel.operation.clear_loadout import BagelClearLoadout
    ctx = _operation('常规').ctx
    op = BagelClearLoadout(ctx)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    op.handle_init()
    press = ctx.controller.btn_press

    def rounds(name, node, count):
        _show(op, name)
        for _ in range(count):
            op.last_screenshot_time += 1
            result = node()
        return result

    assert rounds('p12-prepare-item-focus', op.inspect_loadout, 2).status == '背包安全箱已空'
    assert rounds('p12-prepare-item-focus', op.unload_next, 2).result == R.WAIT
    press.assert_called_once_with('xbox_dpad_up', press_time=.12)
    assert not op.pending
    press.reset_mock()
    assert op.unload_next().result == R.WAIT
    press.assert_not_called()
    assert rounds('p12-tactical-focus', op.unload_next, 2).result == R.WAIT
    press.assert_called_once_with('xbox_x', press_time=.12)
    assert op.pending
    press.reset_mock()
    result = rounds('p12-tactical-unloaded', op.unload_next, 2)
    assert result.is_success and result.data == {'moved': 1}
    press.assert_not_called()
    ctx.controller.click.assert_not_called()


def test_transfer_requires_two_distinct_frames_after_pause():
    from zzz_od.application.bagel.operation.store_carried import BagelStoreCarried
    op = BagelStoreCarried(_operation('常规').ctx)
    op.handle_init()
    for stamp, expected in [(10, False), (10, False), (9, False), (11, True)]:
        op.last_screenshot_time = stamp
        assert op.stable_slots((1, 2)) is expected
    op.handle_pause()
    op.handle_resume()
    for stamp, expected in [(11, False), (12, False), (13, True)]:
        op.last_screenshot_time = stamp
        assert op.stable_slots((1, 2)) is expected
    op.last_screenshot_time = 14
    assert not op.stable_slots((0, 2))


def _exit(ctx):
    op = BagelExit(ctx)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    return op


def test_169_exit_continues_the_result_page_once_then_reaches_the_warehouse():
    """Live 2560x1440 exit: the result page and its 继续 button sit lower than on 16:10."""
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [2560, 1440]}
    op = _exit(ctx)
    _show(op, 'p9-run-result-169')
    assert op.open_menu().status == '已到贝果结算'
    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]
    _show(op, 'p9-run-warehouse-169')
    assert op.wait_result().is_success


def test_continue_result_needs_the_result_title_and_the_continue_button():
    from src.navigation.bagel import continue_result, result_title
    op = _exit(_operation('常规').ctx)
    _show(op, 'p9-run-result')
    assert result_title(op, op.last_screenshot) == 'DEFEAT'
    assert continue_result(op, op.last_screenshot).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]
    _show(op, 'hub')  # 继续 alone is not enough; the result title must be there too
    assert result_title(op, op.last_screenshot) is None
    assert continue_result(op, op.last_screenshot).result == R.RETRY
    assert len(op.ctx.controller.btn_press.call_args_list) == 1


def test_169_preparation_page_reads_its_containers_and_buttons():
    from src.navigation.bagel import prepare_containers, prepare_visible, preset_panel_visible
    op = _operation('常规')
    op.ctx.controller.frame_geometry = {'source': [2560, 1440]}
    _show(op, 'prepare-169')
    assert prepare_visible(op, op.last_screenshot)
    assert prepare_containers(op, op.last_screenshot) == {'背包数量': '0/15', '安全箱数量': '0/1'}
    assert not preset_panel_visible(op, op.last_screenshot)


def _victory_rows():
    data = json.loads((FIXTURES / 'result-victory-pad.json').read_text(encoding='utf-8'))
    return data['ocr']


@pytest.mark.parametrize('frame', ['p9-run-result', 'p9-run-result-169'])
def test_result_title_reads_both_live_defeat_frames(frame):
    from src.navigation.bagel import result_title
    op = _operation('常规')
    _show(op, frame)
    assert result_title(op, op.last_screenshot) == 'DEFEAT'


def test_result_title_reads_the_victory_rows_and_rejects_ambiguous_pages():
    from src.navigation.bagel import result_title
    op = _operation('常规')
    victory = _victory_rows()
    _rows(op, victory)
    assert result_title(op, op.last_screenshot) == 'VICTORY'
    # 撤离点 is misread on some captures (微离点); the page anchor must not depend on it.
    _rows(op, [{'text': '微离点', 'rect': row['rect']} if row['text'] == '撤离点' else row for row in victory])
    assert result_title(op, op.last_screenshot) == 'VICTORY'
    _rows(op, victory + [{'text': 'DEFEAT', 'rect': [860, 150, 234, 46]}])
    assert result_title(op, op.last_screenshot) is None  # both titles visible
    _rows(op, [row for row in victory if 'VICTORY' not in row['text']])
    assert result_title(op, op.last_screenshot) is None  # neither title visible
    _rows(op, [row for row in victory if row['text'] != '地图'])
    assert result_title(op, op.last_screenshot) is None  # title alone is not a result page


@pytest.mark.parametrize('frame', ['hub', 'prepare', 'p8-run-pause', 'p1-run-hud', 'p9-run-warehouse'])
def test_result_title_is_none_off_the_result_pages(frame):
    from src.navigation.bagel import result_title
    op = _operation('常规')
    _show(op, frame)
    assert result_title(op, op.last_screenshot) is None


def test_exit_continues_a_victory_page_with_one_a_press():
    ctx = _operation('常规').ctx
    op = _exit(ctx)
    _rows(op, _victory_rows())
    assert op.open_menu().status == '已到贝果结算'
    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]


def test_in_run_operation_reports_extraction_and_defeat_differently():
    from zzz_od.application.bagel.operation.close_search import BagelCloseSearch
    from zzz_od.application.bagel.operation.operation import BagelOperation
    ctx = _operation('常规').ctx
    op = BagelCloseSearch(ctx)
    _rows(op, _victory_rows())
    result = op.close_panel()
    assert result.is_fail and result.status == BagelOperation.STATUS_EXTRACTED
    _show(op, 'p9-run-result')
    result = op.close_panel()
    assert result.is_fail and result.status == BagelOperation.STATUS_DEFEATED


def test_extraction_routes_to_the_success_exit_and_keeps_the_failure_counters(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation.operation import BagelOperation
    ctx = _operation('常规').ctx
    app = bagel_app.BagelApp(ctx, SimpleNamespace(is_record=False, blueprint_priority=True, is_extract=False, uses_loadout=False), None)
    app._after_round_wait = Mock()
    app.consecutive_failures = 2
    app.route_failures = {'custom:a': 1}
    app._round_needs_organize = True  # a live run with unsorted pickups would open the backpack here
    app._round_pickup_presses = 4
    app._previous_round_result = OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_EXTRACTED)
    organised = Mock()
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organised)
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    result = app.exit_after_success()
    assert result.is_success
    exit_game.assert_called_once_with(ctx, settlement_only=True)
    exit_game.return_value.execute.assert_called_once()
    organised.assert_not_called()
    assert app.consecutive_failures == 2 and app.route_failures == {'custom:a': 1}
    app._init_network()
    app._current_node = app._node_map['执行局内流程']
    next_node = app._get_next_node(OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_EXTRACTED))
    assert next_node.cn == '正常局退出'
    next_node = app._get_next_node(OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_DEFEATED))
    assert next_node.cn == '失败局退出'


def test_extraction_defeat_enters_failed_settlement_without_counting_success(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation import extract as extract_operation
    from zzz_od.application.bagel.operation.operation import BagelOperation
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker

    ctx = _operation('常规').ctx
    config = SimpleNamespace(
        is_record=False, blueprint_priority=True, is_extract=False,
        uses_loadout=True, auto_clean_warehouse=False,
        max_consecutive_failures=5, sell_interval=3, is_keycard=False,
    )
    app = bagel_app.BagelApp(ctx, config, None)
    app._after_round_wait = Mock()
    app._previous_round_result = OperationRoundResult(R.SUCCESS, status=BagelRouteWalker.STATUS_DONE)
    app._round_needs_organize = False
    app.success_rounds = 0
    app.consecutive_failures = 0
    app.screenshot = Mock()
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())

    extractor = Mock()
    extractor.execute.return_value = OperationResult(
        False, BagelOperation.STATUS_DEFEATED, data='撤离后出现 DEFEAT 结算')
    monkeypatch.setattr(extract_operation, 'BagelExtract', Mock(return_value=extractor))
    result = app.exit_after_success()

    assert result.is_fail and result.status == BagelOperation.STATUS_DEFEATED
    assert app.consecutive_failures == 0
    assert app.success_rounds == 0
    app._init_network()
    app._current_node = app._node_map['正常局退出']
    assert app._get_next_node(result).cn == '失败局退出'

    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app.screenshot, 'save_screenshot', Mock(return_value=None))
    monkeypatch.setattr(bagel_app.usage, 'log_screenshot', Mock())
    app._previous_round_result = result
    assert app.exit_after_defeat().is_success
    assert app.consecutive_failures == 1

    app._settle_warehouse = Mock(return_value=OperationResult(True, BagelDeposit.STATUS_DONE))
    app._pick_card_in_warehouse = Mock()
    assert app.settle_after_defeat().is_success
    assert app.defeat_rounds == 1
    assert app.success_rounds == 0


def test_unsupported_spawn_retries_stop_after_four_safe_returns(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker

    config = SimpleNamespace(
        is_record=False, is_combat=False, is_keycard=False,
        blueprint_priority=True, uses_loadout=False, map='雅努斯幻境',
    )
    app = bagel_app.BagelApp(_operation('常规').ctx, config, None)
    app._map_layers = []
    misses = [OperationResult(False, BagelRouteWalker.STATUS_ANCHOR_MISS) for _ in range(7)]
    misses.insert(3, OperationResult(True, BagelRouteWalker.STATUS_DONE))
    walker = SimpleNamespace(
        execute=Mock(side_effect=misses), remember_turn_ratio=Mock(),
        ledger=None, survey_value=0, spawn=None, routes=[], last_map_id=None,
        card_swiped=False, pickup_presses=0, needs_backpack_organize=False,
        last_screenshot=None, last_screenshot_time=0,
    )
    walker_factory = Mock(return_value=walker)
    walker_factory.STATUS_ANCHOR_MISS = BagelRouteWalker.STATUS_ANCHOR_MISS
    walker_factory.STATUS_DONE = BagelRouteWalker.STATUS_DONE
    monkeypatch.setattr(bagel_app, 'BagelRouteWalker', walker_factory)

    for _ in range(3):
        assert app.run_flow().status == app.STATUS_ANCHOR_SKIP
    assert app._unsupported_spawn_rounds == 3
    assert app.run_flow().status == BagelRouteWalker.STATUS_DONE
    assert app._unsupported_spawn_rounds == 0

    for _ in range(app.MAX_UNSUPPORTED_SPAWN_ROUNDS):
        assert app.run_flow().status == app.STATUS_ANCHOR_SKIP
    assert app._unsupported_spawn_rounds == app.MAX_UNSUPPORTED_SPAWN_ROUNDS

    returned = Mock()
    returned.execute.return_value = OperationResult(True, '已返回贝果入口')
    monkeypatch.setattr(bagel_app, 'BagelReturn', Mock(return_value=returned))
    app._stats.finish_round = Mock(return_value=None)
    app._record_route = Mock()
    result = app.return_entry()

    assert result.is_fail
    assert '已退出并返回贝果入口，停止重开' in result.status
    returned.execute.assert_called_once()


@pytest.fixture(scope='module')
def real_ocr():
    """The OCR backend main.py builds, for tests that must not stub the crop path."""
    from ok.task.TaskExecutor import TaskExecutor
    from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
    from src.runtime.gpu_ocr import install_gpu_ocr
    try:
        install_gpu_ocr()
        executor = TaskExecutor.__new__(TaskExecutor)
        executor.config = {'ocr': {'default': {'lib': 'onnxocr', 'params': {}}}}
        lib = executor._create_ocr_lib('default')
        matcher = OkOcrMatcher(lambda: lib)
        matcher.ocr(np.zeros((64, 64, 3), np.uint8))  # models load here, not mid-assertion
    except Exception as error:  # noqa: BLE001 - any backend failure means "cannot run here"
        pytest.skip(f'仓库 OCR 后端不可用：{error!r}')
    return matcher


def test_compendium_target_tab_moves_one_step_with_real_ocr(real_ocr):
    """只保留快捷手册五个页签；切换请求不能被当成已经打开作战页。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from onedragon.base.screen.screen_loader import ScreenContext
    from zzz_od.application.bagel.operation.open_compendium import BagelOpenCompendium, count_compendium_tabs

    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = BagelOpenCompendium(ctx)
    op._after_round_wait = Mock()
    crop = cv2.imread(str(FIXTURES / 'compendium-target-tabs.png'))
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    op.last_screenshot[105:235, 690:1660] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    assert count_compendium_tabs(op._ocr_area('TAB列表')) == 5
    result = op.open_combat()
    assert result.result == R.WAIT and '目标 → 作战' in result.status
    ctx.controller.btn_press.assert_called_once()
    assert ctx.controller.btn_press.call_args.args[0] == 'xbox_rb'
    ctx.controller.click.assert_not_called()


def test_pad_pause_exit_reads_the_exit_row_through_the_real_ocr(real_ocr):
    """Real backend, real crop path: the Y keycap is unreadable there, the 退出 label is not.

    The stored-rows replay cannot cover this: it feeds the rows a whole-frame read produced,
    while the live gate crops the band first (0 of 52 edge-swept crops of this frame read Y).
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import _PAUSE_EXIT, _menu, _words, exit_from_pause
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p8-run-pause.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    band = _menu(op, _PAUSE_EXIT)
    words = _words(op, screen, band)
    assert '退出' in words and '脱离卡死' not in words
    assert exit_from_pause(op, screen).result == R.WAIT
    ctx.controller.btn_press.assert_called_once_with('xbox_y', press_time=.12)
    run_hud = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p1-run-hud.png')), cv2.COLOR_BGR2RGB)
    assert exit_from_pause(op, run_hud).result == R.RETRY
    ctx.controller.btn_press.assert_called_once_with('xbox_y', press_time=.12)


def test_pad_exit_confirm_presses_a_on_a_native_16_9_client_through_the_real_ocr(real_ocr):
    """The `A 选择` footer sits lower on a 16:9 client; the 16:10 band clipped it.

    2026-11-25 19:03 live exit at 1920x1080: Start -> pause -> Y -> dialog shown, confirm
    already highlighted (focus 0.66, cancel 0.00), yet three retries of
    「未核验安全箱退出提示」 because the footer crop read nothing and A was never sent.
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import _ENTRY_FOOTER, _words, confirm_focused_dialog
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p8-run-exit-confirm-169.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    assert '选择' in _words(op, screen, _ENTRY_FOOTER)
    result = confirm_focused_dialog(op, screen, '已确认贝果退出')
    assert result.is_success and result.status == '已确认贝果退出'
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    # The 16:10 sample and the entry dialog keep reading through the same band.
    for name in ('p8-run-exit-confirm', 'p9-entry-after-weapon'):
        older = cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.png')), cv2.COLOR_BGR2RGB)
        assert '选择' in _words(op, older, _ENTRY_FOOTER), name


def test_live_incident_frames_pass_their_gates_through_the_real_ocr(real_ocr):
    """2026-11-27 probe 真帧：DEFEAT 页能读出标题与「继续」、仓库页能过 warehouse_visible。

    这两张是退出超时现场的实机帧（1920×1080 原生）。退出失败的根因是点按被入场动画
    吃掉后不重按，不是识别门本身——这里用真 OCR 后端核对识别门在真帧上确实能过，
    防止「修错地方」。
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import result_continue_visible, result_title, warehouse_visible
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op = _exit(ctx)

    defeat = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p13-run-result-defeat-live.png')), cv2.COLOR_BGR2RGB)
    assert result_title(op, defeat) == 'DEFEAT'
    assert result_continue_visible(op, defeat)

    warehouse = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p13-warehouse-live.png')), cv2.COLOR_BGR2RGB)
    assert warehouse_visible(op, warehouse)
    assert result_title(op, warehouse) is None  # 仓库页不再补按 A


def test_record_keyboard_hud_reaches_pad_exit_through_real_ocr(real_ocr):
    """2026-12-17 live record: foreground keys switch the HUD to keyboard (Space).

    Recording saves the route, then BagelExit still runs in pad-driven mode; it must
    recognize the keyboard HUD and press Start instead of timing out.
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import field_visible
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.screen_loader.get_area.return_value = None
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op = _exit(ctx)
    shot = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p18-record-keyboard-hud.png')), cv2.COLOR_BGR2RGB)
    assert field_visible(op, shot)
    op.last_screenshot = shot
    assert op.in_run_hud()
    assert op.open_menu().result == R.WAIT
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == ['xbox_start']


def test_open_hub_leaves_the_settlement_warehouse_the_startup_recovery_stopped_at():
    """2026-11-25 19:14 live: after the leftover run was exited, the hub step pressed B 60 times.

    The startup recovery ends on the Bagel warehouse page. An empty safe box skips the
    deposit, so 打开贝果主页面 must recognise that page itself and press Start
    (返回研究站): the page has no B action, so the generic world recovery only timed out.
    """
    op = _operation('常规')
    _show(op, 'p9-run-warehouse-169')
    result = op.open_hub()
    assert result.is_success and result.status == '已请求返回研究站'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)


def test_open_map_waits_for_the_hub_instead_of_burning_the_three_retries():
    """2026-11-25 19:21 live: the warehouse Start fades through a black screen for ~8 s.

    The node keeps three retries, so returning RETRY for the unknown screen ended the entry
    before the hub ever appeared. Waiting keeps the node's own timeout in charge.
    """
    op = _operation('常规')
    _show(op, 'p1-run-hud-169')
    for _ in range(4):
        assert op.open_map().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()


def test_time_low_routes_to_the_success_exit_without_organising_or_counting_a_failure(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation.operation import BagelOperation
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
    ctx = _operation('常规').ctx
    app = bagel_app.BagelApp(ctx, SimpleNamespace(is_record=False, blueprint_priority=True, is_extract=False, uses_loadout=False), None)
    app._after_round_wait = Mock()
    app.consecutive_failures = 2
    app.route_failures = {'custom:a': 1}
    app._round_needs_organize = True  # a hurried exit would otherwise open the backpack first
    app._round_pickup_presses = 4
    app._previous_round_result = OperationRoundResult(R.FAIL, status=BagelRouteWalker.STATUS_TIME_LOW)
    organised = Mock()
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organised)
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    result = app.exit_after_success()
    assert result.is_success
    exit_game.assert_called_once_with(ctx, settlement_only=False)
    exit_game.return_value.execute.assert_called_once()
    organised.assert_not_called()
    assert app.consecutive_failures == 2 and app.route_failures == {'custom:a': 1}
    app._init_network()
    app._current_node = app._node_map['执行局内流程']
    assert app._get_next_node(
        OperationRoundResult(R.FAIL, status=BagelRouteWalker.STATUS_TIME_LOW)).cn == '正常局退出'
    assert app._get_next_node(
        OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_DEFEATED)).cn == '失败局退出'


def test_continue_result_represses_while_the_result_page_stays(monkeypatch):
    """2026-11-27 实机：结算页入场动画吃掉第一次点按，单次点按空等 40 秒超时。
    页面仍在就按 2 秒间隔补按，上限 5 次；进入仓库后不再点按。"""
    import src.navigation.bagel as nav
    ctx = _operation('常规').ctx
    op = _exit(ctx)
    clock = Mock()
    clock.monotonic.return_value = 1000.0
    monkeypatch.setattr(nav, 'time', clock)
    _show(op, 'p9-run-result')

    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]

    # 同一页 1 秒后：间隔未到，不补按
    clock.monotonic.return_value = 1001.0
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 1

    # 同一页 2 秒后：补按第二次
    clock.monotonic.return_value = 1002.1
    # 观察时间流逝但截图仍是旧帧，下一次新截图才可补按。
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 1
    op.last_screenshot_time = 1002.1
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 2

    # 按满上限后不再点按，空等节点超时
    for stamp in (1004.2, 1006.3, 1008.4):
        clock.monotonic.return_value = stamp
        op.last_screenshot_time = stamp
        op.wait_result()
    assert len(ctx.controller.btn_press.call_args_list) == 5
    clock.monotonic.return_value = 1010.5
    op.last_screenshot_time = 1010.5
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 5

    # 仓库页出现后：立刻成功，不再点按
    _show(op, 'p9-run-warehouse')
    assert op.wait_result().is_success
    assert len(ctx.controller.btn_press.call_args_list) == 5


def _pad_frame(grid_focus_index=None, button_focus=None, layout=True):
    """合成一帧 1080p 画面：按参数画上焦点黄框；按钮区画灰底（OCR 走 mock，不用真读）。

    焦点黄色取实测色 (198,202,0)，环带宽度与 pad_transfer 的采样窗对齐。
    """
    frame = np.zeros((1080, 1920, 3), np.uint8)
    yellow = (198, 202, 0)
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = [(x, y) for y in ys for x in xs]
    if grid_focus_index is not None:
        cx, cy = centers[grid_focus_index]
        # 真实焦点环贴合格子卡片（约 92 宽），不是采样窗的满幅；横向取 ±46 防止邻格出血
        cv2.rectangle(frame, (cx - 46, cy - 56), (cx + 46, cy + 56), yellow, 8)
    if button_focus is not None:
        cx, cy = button_focus
        cv2.rectangle(frame, (cx - 90, cy - 22), (cx + 90, cy + 22), yellow, 5)
    return frame


def _ocr_rows(*specs):
    """按（文字, 中心x, 中心y）造 OCR 行。"""
    rows = []
    for text, cx, cy in specs:
        row = Mock()
        row.data = text
        row.rect = Rect(cx - 40, cy - 14, cx + 40, cy + 14)
        row.center = Point(cx, cy)
        rows.append(row)
    return rows


class _PadScript:
    """手柄转存流程的剧本驱动截图：每次 screenshot() 弹出下一帧，记录按键。"""

    def __init__(self, frames, rows):
        self.frames = list(frames)
        self.rows = rows
        self.pressed = []

    def screenshot(self):
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[-1]

    def press(self, button):
        self.pressed.append(button)
        return True

    def ctx(self):
        ctx = Mock()
        ctx.ocr_service.get_ocr_result_list.return_value = self.rows
        return ctx


def test_pad_store_to_safe_happy_path(monkeypatch):
    """直放全流程：焦点格已是目标格 → RS → 装备焦点核实 → down（容器布局）→ 放入安全箱焦点核实 → A。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779), ('放入背包', 1070, 718), ('丢弃', 1070, 778))
    # 帧序列：初始扫描（焦点在格0）→ RS 后（装备焦点）→ down 后（放入安全箱焦点）
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'dpad_down', 'a']


def test_pad_store_to_safe_retries_unchanged_button_focus(monkeypatch):
    """RS 后焦点切到按钮区的动画期间，第一次十字键可能被吃掉；确认焦点未动后补按一次。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    monkeypatch.setattr(pad_transfer, '_NAV_RETRY_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'dpad_down', 'dpad_down', 'a']


def test_pad_store_to_safe_retries_unchanged_grid_focus(monkeypatch):
    """结果格揭示动画期间第一次十字键可能被吃掉；补帧仍停在原格才补按，不盲连发。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    monkeypatch.setattr(pad_transfer, '_NAV_RETRY_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('放入安全箱', 868, 779))
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(grid_focus_index=0),
        _pad_frame(grid_focus_index=0),
        _pad_frame(grid_focus_index=1),
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[1], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['dpad_right', 'dpad_right', 'r_thumb', 'a']


def test_pad_store_to_safe_navigates_the_grid_first(monkeypatch):
    """焦点不在目标格：先在网格内逐格导航（每步核焦点移动），到位后才 RS。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    frames = [
        _pad_frame(grid_focus_index=0),   # 初始扫描：焦点在格0
        _pad_frame(grid_focus_index=1),   # dpad_right 后到格1
        _pad_frame(grid_focus_index=2),   # dpad_right 后到格2（目标）
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[2], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['dpad_right', 'dpad_right', 'r_thumb', 'dpad_down', 'a']


def test_pad_partial_last_row_uses_actual_columns(monkeypatch):
    from onedragon.base.geometry.point import Point
    from zzz_od.application.bagel.vision import pad_transfer

    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    centers = tuple(Point(x, 256) for x in (1353, 1453, 1554, 1655, 1756)) + (Point(1353, 377),)
    script = _PadScript([
        _pad_frame(grid_focus_index=0), _pad_frame(grid_focus_index=5),
        _pad_frame(button_focus=(868, 779)),
    ], _ocr_rows(('放入安全箱', 868, 779)))
    sent, _ = pad_transfer.pad_store_to_safe(
        script.ctx(), centers[5], centers, 2, screenshot=script.screenshot, press=script.press,
    )
    assert sent and script.pressed == ['dpad_down', 'r_thumb', 'a']


def test_pad_store_to_safe_never_presses_a_when_focus_unverified(monkeypatch):
    """护栏：RS 后焦点不在装备/导航后焦点不在放入安全箱——都绝不按 A。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    # RS 后焦点不在装备（帧上没有按钮焦点环）→ 中止，不按方向更不按 A
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(),  # 无焦点
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is False
    assert script.pressed == ['r_thumb']
    assert 'a' not in script.pressed

    # 方向按完焦点不在放入安全箱（worst case：落在丢弃）→ 绝不按 A
    frames2 = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(1070, 778)),  # 焦点在丢弃！
    ]
    script2 = _PadScript(frames2, rows)
    sent2, _ = pad_store_to_safe(
        script2.ctx(), centers[0], centers, 2,
        screenshot=script2.screenshot, press=script2.press,
    )
    assert sent2 is False
    assert script2.pressed == ['r_thumb', 'dpad_down']
    assert 'a' not in script2.pressed


def test_pad_store_to_safe_recovers_grid_focus_with_rs(monkeypatch):
    """初始扫不到网格焦点（上次中止留在按钮区）：按一次 RS 尝试切回，切回后继续。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    frames = [
        _pad_frame(button_focus=(867, 718)),  # 焦点在按钮区，网格扫不出
        _pad_frame(grid_focus_index=0),       # 恢复 RS 后切回网格
        _pad_frame(button_focus=(867, 718)),  # 正式 RS 落到装备
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'r_thumb', 'dpad_down', 'a']


def test_pad_store_to_safe_direction_comes_from_layout(monkeypatch):
    """背包面板布局（放入安全箱在装备右边）：方向由当场 OCR 相对位置决定，按 dpad_right。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 1060, 718), ('丢弃', 878, 779))
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(867, 718)),
        _pad_frame(button_focus=(1060, 718)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'dpad_right', 'a']


def test_store_pad_transfer_dispatch(monkeypatch):
    """后台 FILL 走手柄导航；焦点未核实时停止，后台禁止强制拖拽。

    SWAP 不再走手柄导航（2026-11-29 probe 实锤安全箱满时按 A 是空操作），
    对换候选在挑选节点就被诚实跳过，见 test_store_swap_skipped_in_pad_mode。"""
    from zzz_od.application.bagel.operation import store as store_mod
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    from zzz_od.application.bagel.vision.item_vision import ACTION_FILL, ACTION_STACK, ACTION_SWAP
    from onedragon.base.geometry.point import Point
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.controller.screenshot.return_value = (100.0, np.zeros((1080, 1920, 3), np.uint8))
    op = BagelStoreSafe(ctx)
    op._after_round_wait = Mock()
    op._result_centers = tuple(Point(x, y) for y in (256, 377) for x in (1353, 1453, 1554, 1655, 1756))
    monkeypatch.setattr(store_mod.time, 'sleep', lambda *_: None)
    pad_calls = []

    def fake_pad(ctx_arg, target, centers, rows, *, screenshot, press, **kwargs):
        pad_calls.append((target, rows))
        return True, None

    monkeypatch.setattr(store_mod, 'pad_store_to_safe', fake_pad)
    monkeypatch.setattr(op, '_result_rows', lambda: 2)

    source, destination = Point(1353, 256), Point(259, 898)
    op._drag_item(source, destination, kind=ACTION_FILL)
    assert pad_calls == [(source, 2)]
    ctx.controller.drag_to.assert_not_called()

    assert op._drag_item(source, destination, kind=ACTION_STACK) is True
    assert pad_calls == [(source, 2)] * 2
    # 导航中止后绝不猜测鼠标目标。
    monkeypatch.setattr(store_mod, 'pad_store_to_safe', lambda *a, **k: (False, None))
    assert op._drag_item(source, destination, kind=ACTION_FILL) is False
    assert ctx.controller.drag_to.call_count == 0

    # SWAP 不走手柄导航（安全箱满时「放入安全箱」按 A 是空操作，2026-11-29 probe 实锤），
    # 意外到达分发层也不回退拖拽
    ctx.controller.drag_to.reset_mock()
    pad_calls.clear()
    monkeypatch.setattr(store_mod, 'pad_store_to_safe', fake_pad)
    op._drag_item(source, destination, kind=ACTION_SWAP)
    assert pad_calls == []
    assert ctx.controller.drag_to.call_count == 0
    ctx.controller.drag_to.reset_mock()
    pad_calls.clear()
    # force_drag 不走手柄导航
    op._drag_item(destination, source, kind=ACTION_FILL, force_drag=True)
    assert pad_calls == []
    assert ctx.controller.drag_to.call_count == 0

    # 前台键鼠：直接拖拽
    ctx2 = Mock()
    ctx2.controller.background_mode = False
    op2 = BagelStoreSafe(ctx2)
    pad_calls.clear()
    op2._drag_item(source, destination, kind=ACTION_FILL)
    assert pad_calls == []
    assert ctx2.controller.drag_to.call_count == 1

def test_pad_store_to_safe_nonequippable_layout(monkeypatch):
    """不可装备物品布局（无装备，放入背包/放入安全箱同排）：RS 后焦点在放入背包，
    自适应锚点判定方向 dpad_right 到放入安全箱。2026-11-29 probe 事故帧布局。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    # 事故帧实测坐标：放入背包 (878,630)、放入安全箱 (1060,631)、丢弃 (878,691)
    rows = _ocr_rows(('放入背包', 878, 630), ('放入安全箱', 1060, 631), ('丢弃', 878, 691))
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(878, 630)),   # RS 后焦点在放入背包（不是装备——没有装备）
        _pad_frame(button_focus=(1060, 631)),  # dpad_right 后到放入安全箱
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'dpad_right', 'a']


def test_pad_store_to_safe_presses_a_directly_when_rs_lands_on_target(monkeypatch):
    """RS 后焦点已经在放入安全箱上：不按任何方向键，直接按 A。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    frames = [
        _pad_frame(grid_focus_index=0),
        _pad_frame(button_focus=(868, 779)),  # RS 直接落在放入安全箱
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'a']


def test_pad_store_to_safe_recovers_grid_focus_with_dpad_up(monkeypatch):
    """RS 切不回网格时（2026-11-29 probe 实测 RS 在按钮区不循环），补一步 dpad_up 再扫。"""
    from zzz_od.application.bagel.vision import pad_transfer
    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    from zzz_od.application.bagel.vision.pad_transfer import pad_store_to_safe
    from onedragon.base.geometry.point import Point
    xs = (1353, 1453, 1554, 1655, 1756)
    ys = (256, 377)
    centers = tuple(Point(x, y) for y in ys for x in xs)
    rows = _ocr_rows(('装备', 867, 718), ('放入安全箱', 868, 779))
    frames = [
        _pad_frame(button_focus=(867, 718)),  # 焦点在按钮区，网格扫不出
        _pad_frame(button_focus=(867, 718)),  # RS 切不回（probe 实测行为）
        _pad_frame(grid_focus_index=0),       # dpad_up 后回到网格
        _pad_frame(button_focus=(867, 718)),  # 正式 RS 落到装备
        _pad_frame(button_focus=(868, 779)),
    ]
    script = _PadScript(frames, rows)
    sent, _ = pad_store_to_safe(
        script.ctx(), centers[0], centers, 2,
        screenshot=script.screenshot, press=script.press,
    )
    assert sent is True
    assert script.pressed == ['r_thumb', 'dpad_up', 'r_thumb', 'dpad_down', 'a']


def test_store_swap_skipped_in_pad_mode(monkeypatch):
    """2026-11-29 probe 实锤：手柄模式安全箱满时「放入安全箱」按 A 是空操作。
    对换候选必须在挑选节点被诚实跳过——不发拖拽、不计连续失败（否则零携带
    模式每件物品都是对换候选，连续失败上限必爆、整局判死）；前台键鼠不受影响。"""
    from zzz_od.application.bagel.operation import store as store_mod
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    from zzz_od.application.bagel.vision.item_vision import (
        ACTION_SWAP, BagelSlotMark, StoreChoice,
    )
    from zzz_od.application.bagel.vision.slots import SLOT_ITEM
    from onedragon.base.geometry.point import Point

    def make_op(background):
        ctx = Mock()
        ctx.controller.background_mode = background
        ctx.controller.screenshot.return_value = (100.0, np.zeros((1080, 1920, 3), np.uint8))
        op = BagelStoreSafe(ctx)
        op._after_round_wait = Mock()
        op._result_centers = tuple(
            Point(x, y) for y in (256, 377) for x in (1353, 1453, 1554, 1655, 1756)
        )
        op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
        return op

    mark = BagelSlotMark(index=1, center=Point(1453, 256), quality='A', item_type='贵重物品')
    safe_mark = BagelSlotMark(index=0, center=Point(259, 898), quality='B', item_type='战术棱镜')
    choice = StoreChoice(ACTION_SWAP, 1, 0, mark)
    safe = SimpleNamespace(occupied=[0], empty=[], locked=[1, 2, 3, 4])

    monkeypatch.setattr(store_mod, 'inspect_occupied', lambda *a, **k: [mark])
    monkeypatch.setattr(store_mod, 'inspect_safe_slots', lambda *a, **k: safe)
    monkeypatch.setattr(store_mod, 'choose_store_action', lambda *a, **k: choice)
    monkeypatch.setattr(store_mod, 'identify_type', lambda *a, **k: '贵重物品')
    monkeypatch.setattr(store_mod, 'identify_quality', lambda *a, **k: 'A')
    monkeypatch.setattr(store_mod.time, 'sleep', lambda *_: None)

    # 后台手柄：跳过不计失败、不拖拽、不回退 drag_to
    op = make_op(background=True)
    op._check_search_panel = Mock(return_value=None)
    op._search_progress.states = [SLOT_ITEM] * 10
    op._ready_results = lambda marks: marks
    op._drag_item = Mock()
    result = op.store_next()
    assert result.result == R.WAIT
    assert '对换不可用' in result.status
    assert 1 in op._unstorable
    assert op._consecutive_failures == 0
    op._drag_item.assert_not_called()
    op.ctx.controller.drag_to.assert_not_called()

    # 前台键鼠：对换照常走（拖拽在键鼠模式有效），不被跳过
    op2 = make_op(background=False)
    op2._check_search_panel = Mock(return_value=None)
    op2._search_progress.states = [SLOT_ITEM] * 10
    op2._ready_results = lambda marks: marks
    op2._recheck_source = Mock(return_value=None)
    op2._check_collection_deadline = Mock(return_value=None)
    op2._drag_item = Mock()
    result2 = op2.store_next()
    assert 1 not in op2._unstorable
    op2._drag_item.assert_called_once()


def test_late_panel_incident_frame_passes_occlusion_gates_through_the_real_ocr(real_ocr):
    """2026-11-29 probe 9 事故帧（`p23-late-panel-occludes-nav.png`，转向第10点途中
    武备箱面板迟到打开）：确凿证据三件套必须全部命中——容器标题、安全箱标记、
    全部拾取（关闭门）。HUD/未知画面必须全部不命中，保证 B 永远不会误按。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from onedragon.base.screen.screen_loader import ScreenContext
    from zzz_od.application.bagel.operation.operation import BagelOperation
    ctx = Mock()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    op = BagelOperation(ctx, op_name='test')

    incident = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p23-late-panel-occludes-nav.png')),
        cv2.COLOR_BGR2RGB,
    )
    op.last_screenshot = incident
    assert op._has('搜查容器标题')
    assert op._has('搜查安全箱')
    assert op._has('全部拾取_单行') or op._has('全部拾取_双行')

    # 负例：局内 HUD 没有任何一项证据，未知画面绝不触发关闭
    hud = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p1-run-hud.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = hud
    assert not op._has('搜查容器标题')
    assert not op._has('电子保险箱标题')
    assert not op._has('搜查安全箱')
    assert not op._has('全部拾取_单行') and not op._has('全部拾取_双行')


def test_backpack_excludes_event_inventory(real_ocr):
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack

    ctx = Mock()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.screen_loader.get_area.return_value.rect = Rect(200, 35, 720, 800)
    op = BagelOrganizeBackpack(ctx)
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p16-btn-focus-backpack.png')), cv2.COLOR_BGR2RGB)
    op._backpack_open = lambda: True
    assert op.locate_grid().is_success
    assert len(op._centers) == 15
    assert abs(op._centers[-1].y - 543) < 10
    assert all(mark.index < 15 for mark in op._backpack_marks())


def test_pad_transfer_vision_on_probe_frames(real_ocr):
    """真后端真夹具：probe 突破帧 OCR 出容器/背包/不可装备三版布局，方向判定与实测一致。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from zzz_od.application.bagel.vision.pad_transfer import (
        button_focused, direction_between, focused_button, grid_focus_index, read_button_layout,
    )
    from onedragon.base.geometry.point import Point
    ctx = Mock()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)

    def center_of(layout, text):
        return next((center for label, center in layout.buttons if label == text), None)

    # 容器面板（p15，可装备物品）：放入安全箱在装备下方 → dpad_down；像素级测量焦点在装备
    # （RS 后的落点，与 probe「RS 切到按钮区落装备」一致；宽带采样会把装备焦点
    # 纵向出血误判给放入安全箱，所以采样窗必须小于行距——见 pad_transfer 注释）
    screen = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p15-btn-focus-container.png')),
        cv2.COLOR_BGR2RGB,
    )
    layout = read_button_layout(ctx, screen)
    equip = center_of(layout, '装备')
    assert equip is not None and layout.to_safe is not None
    assert direction_between(equip, layout.to_safe) == 'dpad_down'
    assert button_focused(screen, equip)
    assert not button_focused(screen, layout.to_safe)
    assert focused_button(screen, layout.buttons) is not None
    assert focused_button(screen, layout.buttons)[0] == '装备'

    # 背包面板（p16）：放入安全箱在装备右方 → dpad_right；焦点同样在装备
    screen2 = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p16-btn-focus-backpack.png')),
        cv2.COLOR_BGR2RGB,
    )
    layout2 = read_button_layout(ctx, screen2)
    equip2 = center_of(layout2, '装备')
    assert equip2 is not None and layout2.to_safe is not None
    assert direction_between(equip2, layout2.to_safe) == 'dpad_right'
    assert button_focused(screen2, equip2)
    assert not button_focused(screen2, layout2.to_safe)

    # 确认帧（p19，按 A 前一刻）：焦点在放入安全箱、不在装备——正例核验
    screen4 = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p19-confirm-frame.png')),
        cv2.COLOR_BGR2RGB,
    )
    layout4 = read_button_layout(ctx, screen4)
    assert layout4.to_safe is not None and button_focused(screen4, layout4.to_safe)
    equip4 = center_of(layout4, '装备')
    assert equip4 is not None and not button_focused(screen4, equip4)

    # 转存成功帧（p17）：网格焦点在第 1 格
    screen3 = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p17-safebox-toast.png')),
        cv2.COLOR_BGR2RGB,
    )
    centers = tuple(Point(x, y) for y in (256, 377) for x in (1353, 1453, 1554, 1655, 1756))
    assert grid_focus_index(screen3, centers, 2) == 0


def test_pad_transfer_vision_nonequippable_layout_on_incident_frame(real_ocr):
    """2026-11-29 事故帧（电子保险箱，不可装备的储存单元）：没有「装备」按钮，
    「放入背包/放入安全箱」同排并排，焦点环在放入背包——自适应锚点必须读出
    放入背包并判定方向 dpad_right；旧版写死装备锚点在此帧 OCR 读不全直接中止。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from zzz_od.application.bagel.vision.pad_transfer import (
        direction_between, focused_button, read_button_layout,
    )
    ctx = Mock()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)

    screen = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p22-esafe-nonequippable-btnfocus.png')),
        cv2.COLOR_BGR2RGB,
    )
    layout = read_button_layout(ctx, screen)
    assert layout.to_safe is not None
    labels = [text for text, _center in layout.buttons]
    assert '放入背包' in labels and '装备' not in labels
    anchor = focused_button(screen, layout.buttons)
    assert anchor is not None and anchor[0] == '放入背包'
    assert direction_between(anchor[1], layout.to_safe) == 'dpad_right'


def test_zero_carry_dialog_passes_confirm_gates_through_the_real_ocr(real_ocr):
    """2026-11-27 probe 6 事故现场帧：「未穿戴队伍装备」弹窗的所有确认门都能过。

    实机帧（BagelEnter_1795783798131.png）：焦点始终在「确认」（0.71），「取消」干净，
    OCR 三行（取消/确认/选择）齐全——confirm_focused_dialog 每一帧都愿意按 A。
    失败不是识别门的问题，是按 A 被吃后手柄分支不再补按（见下一条状态机回归）。
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import _ENTRY_CONFIRM, _ENTRY_CANCEL, confirm_focused_dialog
    from src.navigation.menus import focus_mask
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op = BagelEnter(ctx, difficulty='常规')
    op._after_round_wait = Mock()
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p20-entry-zero-carry-dialog.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    # 焦点核验：确认 0.35 门、取消 0.1 门在真帧上的实际值
    confirm_crop = screen[585:677, 974:1252]
    cancel_crop = screen[585:677, 685:961]
    assert focus_mask(confirm_crop).mean() >= .35
    assert focus_mask(cancel_crop).mean() < .1
    result = confirm_focused_dialog(op, screen, '未穿戴队伍装备')
    assert result.is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


def test_pad_entry_reconfirms_after_the_first_press_is_eaten(monkeypatch):
    """手柄模式入场确认被吃键后必须补按，不能永远等待到 15 秒超时失败。

    2026-11-27 probe 6：唯一一次按 A 落在弹窗动画的输入死窗里，之后
    「pad_regular or」短路成永远「等待入场确认切换」，15 秒超时整局失败。
    修复后与键盘一致：3 秒后补确认一次。confirm_focused_dialog 核验焦点才按 A，补按安全。
    """
    import zzz_od.application.bagel.operation.enter as enter_mod
    op = _operation('常规')
    op.zero_checked = True
    op._entry_clicked_at = 0.0
    screen = np.zeros((1080, 1920, 3), np.uint8)
    op.last_screenshot = screen

    warning = '未穿戴队伍装备'
    monkeypatch.setattr(enter_mod, 'read_entry_warning_text', lambda ctx, scr: '未穿戴队伍装备，是否直接出战')
    monkeypatch.setattr(enter_mod, 'entry_warning', lambda text, target=None: warning)
    # 备战页与投资页识别都不命中
    op.round_by_find_area = Mock(return_value=op.round_retry())

    confirms = []

    def fake_confirm(o, scr, status, retry_status='未核验贝果入场提示，未操作'):
        confirms.append(o.operation_usage_time)
        return o.round_success(status)

    monkeypatch.setattr('src.navigation.bagel.confirm_focused_dialog', fake_confirm)
    # 防止 pad 分支以外的方法误触发
    op.is_bagel_result = Mock(return_value=False)
    op.in_run_hud = Mock(return_value=False)

    import time as time_mod

    def at(usage: float) -> None:
        op.operation_start_time = time_mod.time() - usage
        op.pause_total_time = 0.0

    # 第一次确认：记录 pending，等待
    at(10.0)
    result = op.confirm_entry()
    assert result.result == R.WAIT
    assert op._pending_warning == warning
    assert len(confirms) == 1

    # 3 秒内：只等待，不补按
    at(12.0)
    result = op.confirm_entry()
    assert result.status == '等待入场确认切换'
    assert len(confirms) == 1

    # 超过 3 秒但画面未刷新，不能对旧提示补按。
    at(13.5)
    assert op.confirm_entry().status == '等待入场提示新画面'
    assert len(confirms) == 1
    assert not op._warning_reclicked
    op.last_screenshot_time += 1
    result = op.confirm_entry()
    assert len(confirms) == 2, '手柄模式按 A 被吃后没有补确认'
    assert op._warning_reclicked

    # 已补按过：之后只等待，不再重复按
    at(16.0)
    result = op.confirm_entry()
    assert result.status == '等待入场确认切换'
    assert len(confirms) == 2

    # 15 秒上限：仍然失败保留现场（防止无限重试）
    at(26.0)
    result = op.confirm_entry()
    assert result.is_fail and '入场确认持续未消失' in result.status


def test_close_search_presses_pad_b_in_pad_mode_and_clicks_in_keyboard_mode(monkeypatch):
    """probe 7 暴露：手柄模式鼠标点击「搜查返回」全程无效，30 秒超时阻断后续节点。

    手动 probe 实证 pad B 能关面板；前台键鼠仍点击「搜查返回」。
    """
    from zzz_od.application.bagel.operation.close_search import BagelCloseSearch

    # 手柄模式：按 xbox_b，不发鼠标点击
    ctx = _operation('常规').ctx
    op = BagelCloseSearch(ctx)
    op._after_round_wait = Mock()
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(op, '_has', lambda *a: True)
    monkeypatch.setattr(op, 'in_run_hud', lambda: False)
    monkeypatch.setattr(op, 'result_fail_status', lambda: None)
    result = op.close_panel()
    assert result.result == R.WAIT
    ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    assert not ctx.controller.click.called

    # 前台键鼠：点击「搜查返回」，不碰手柄
    ctx2 = Mock()
    ctx2.controller.background_mode = False
    op2 = BagelCloseSearch(ctx2)
    op2._after_round_wait = Mock()
    op2.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(op2, '_has', lambda *a: True)
    monkeypatch.setattr(op2, 'in_run_hud', lambda: False)
    monkeypatch.setattr(op2, 'result_fail_status', lambda: None)
    clicks = []
    op2.round_by_click_area = lambda *a, **k: clicks.append(a) or op2.round_success()
    result2 = op2.close_panel()
    assert result2.result == R.WAIT
    assert clicks and clicks[0][0] == '贝果-局内' and clicks[0][1] == '搜查返回'
    ctx2.controller.btn_press.assert_not_called()


@pytest.fixture
def empty_warehouse_backpack(monkeypatch):
    from zzz_od.application.bagel.operation import deposit
    monkeypatch.setattr(deposit, 'read_carried_backpack', lambda *_: (0, 15))


def test_pad_deposit_long_presses_a_when_safe_box_has_items(monkeypatch, empty_warehouse_backpack):
    """2026-11-27 结算仓库帧实证：「长按入库」带 A 键帽和 ▲ 长按标记——手柄入库=长按 A 0.9s。

    probe 7 时该路径是硬失败「尚未核验」；probe 8 因此卡死零携带入场（安全箱残留 1 件）。
    """
    from zzz_od.application.bagel.operation.deposit import DEPOSIT_PAD_HOLD_SECONDS, BagelDeposit
    ctx = _operation('常规').ctx
    deposit = BagelDeposit(ctx)
    deposit._after_round_wait = Mock()
    deposit.last_screenshot_time = 1
    deposit.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    # 仓库就绪、安全箱 1 件、仓库基线 27/70
    monkeypatch.setattr(deposit, '_warehouse_ready', lambda: True)
    monkeypatch.setattr(deposit, '_safe_count', lambda: 1)
    monkeypatch.setattr(deposit, '_warehouse_pair', lambda: (27, 70))
    monkeypatch.setattr(deposit, '_close_settlement_notice', lambda: None)
    result = deposit.prepare_and_click()
    assert result.is_success and result.status == '放入仓库'
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=DEPOSIT_PAD_HOLD_SECONDS)
    assert not ctx.controller.click.called
    assert deposit.safe_before == 1 and deposit.warehouse_before == 27

    # 安全箱已空：不发任何按键
    ctx.controller.btn_press.reset_mock()
    monkeypatch.setattr(deposit, '_safe_count', lambda: 0)
    deposit2 = BagelDeposit(ctx)
    deposit2._after_round_wait = Mock()
    deposit2.last_screenshot_time = 1
    deposit2.last_screenshot = deposit.last_screenshot
    monkeypatch.setattr(deposit2, '_warehouse_ready', lambda: True)
    monkeypatch.setattr(deposit2, '_safe_count', lambda: 0)
    monkeypatch.setattr(deposit2, '_warehouse_pair', lambda: (27, 70))
    monkeypatch.setattr(deposit2, '_close_settlement_notice', lambda: None)
    result2 = deposit2.prepare_and_click()
    assert result2.status == BagelDeposit.STATUS_EMPTY
    ctx.controller.btn_press.assert_not_called()


def test_pad_deposit_represses_when_items_remain(monkeypatch, empty_warehouse_backpack):
    """入库后安全箱仍有占用：手柄模式重按长按 A，不用鼠标点击。"""
    from zzz_od.application.bagel.operation.deposit import DEPOSIT_PAD_HOLD_SECONDS, BagelDeposit
    ctx = _operation('常规').ctx
    deposit = BagelDeposit(ctx)
    deposit._after_round_wait = Mock()
    deposit.last_screenshot_time = 1
    deposit.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    deposit.safe_before = 1
    deposit.backpack_before = (0, 15)
    deposit.warehouse_before, deposit._capacity_before = 27, 70
    monkeypatch.setattr(deposit, '_warehouse_ready', lambda: True)
    monkeypatch.setattr(deposit, '_safe_count', lambda: 1)
    monkeypatch.setattr(deposit, '_warehouse_pair', lambda: (27, 70))
    monkeypatch.setattr(deposit, '_close_settlement_notice', lambda: None)
    result = deposit.confirm_cleared()
    assert result.result == R.RETRY
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=DEPOSIT_PAD_HOLD_SECONDS)
    assert not ctx.controller.click.called


def test_deposit_rejects_capacity_change_and_resets_remaining_confirmation(empty_warehouse_backpack):
    op = BagelDeposit(_operation('常规').ctx, return_on_remaining=True)
    op._after_round_wait = Mock()
    op._close_settlement_notice = Mock(return_value=None)
    op._warehouse_ready = Mock(return_value=True)
    op._safe_count = Mock(side_effect=[1, 1, 1])
    op._warehouse_pair = Mock(side_effect=[(27, 70), (70, 80), (70, 70)])
    op.last_screenshot_time = 1
    assert op.prepare_and_click().is_success
    op.last_screenshot_time = 2
    assert op.confirm_cleared().result == R.RETRY
    assert op._full_waits == 0
    op.last_screenshot_time = 3
    assert op.confirm_cleared().result == R.WAIT
    assert op._full_waits == 1


def test_deposit_confirmation_restarts_after_pause(empty_warehouse_backpack):
    op = BagelDeposit(_operation('常规').ctx, return_on_remaining=True)
    op.backpack_before = (0, 15)
    op.safe_before, op.warehouse_before, op._capacity_before = 1, 70, 70
    op._after_round_wait = Mock()
    op._close_settlement_notice = Mock(return_value=None)
    op._warehouse_ready = Mock(return_value=True)
    op._safe_count = Mock(return_value=1)
    op._warehouse_pair = Mock(return_value=(70, 70))
    op.last_screenshot_time = 1
    assert op.confirm_cleared().result == R.WAIT
    op.handle_pause()
    op.handle_resume()
    op.last_screenshot_time = 2
    assert op.confirm_cleared().result == R.WAIT
    assert op._full_waits == 1


@pytest.mark.parametrize('pair, remaining, expected', [
    (None, 1, R.RETRY), ((26, 70), 1, R.FAIL), ((27, 70), 2, R.FAIL),
    ((27, 70), 0, R.SUCCESS), ((28, 70), 0, R.SUCCESS),
])
def test_deposit_requires_new_frame_and_consistent_counts(pair, remaining, expected, empty_warehouse_backpack):
    op = BagelDeposit(_operation('常规').ctx)
    op._after_round_wait = Mock()
    op._close_settlement_notice = Mock(return_value=None)
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(side_effect=[(27, 70), pair])
    op._safe_count = Mock(side_effect=[1, remaining])
    op.last_screenshot_time = 10
    assert op.prepare_and_click().is_success
    assert op.confirm_cleared().result == R.WAIT
    op.last_screenshot_time = 9
    assert op.confirm_cleared().result == R.WAIT
    op.last_screenshot_time = 11
    result = op.confirm_cleared()
    assert result.result == expected
    if expected == R.SUCCESS:
        assert result.status == op.STATUS_DONE and result.data['moved'] == 1
    op.ctx.controller.btn_press.assert_called_once()
    assert op._warehouse_pair.call_count == 2


def test_deposit_repeated_frame_does_not_confirm_remaining(empty_warehouse_backpack):
    op = BagelDeposit(_operation('常规').ctx, return_on_remaining=True)
    op.backpack_before = (0, 15)
    op._after_round_wait = Mock()
    op._close_settlement_notice = Mock(return_value=None)
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(return_value=(70, 70))
    op._safe_count = Mock(return_value=1)
    op.safe_before, op.warehouse_before, op._capacity_before = 1, 70, 70
    op.last_screenshot_time = 1
    for _ in range(op.REMAINING_CONFIRM_FRAMES + 1):
        assert op.confirm_cleared().result == R.WAIT
    assert op._full_waits == 1
    for frame in range(2, op.REMAINING_CONFIRM_FRAMES + 1):
        op.last_screenshot_time = frame
        result = op.confirm_cleared()
    assert result.status == op.STATUS_FULL
    op.ctx.controller.btn_press.assert_not_called()


def test_pad_settle_uses_same_capacity_before_skipping_sale_and_returning():
    from zzz_od.application.bagel.operation.settle import BagelSettleWarehouse
    op = BagelSettleWarehouse(_operation('常规').ctx, auto_clean=True, sell_due=False)
    op._after_round_wait = Mock()
    op.deposit_status = BagelDeposit.STATUS_DONE
    _show(op, 'p9-run-warehouse')
    assert op.clean_after_deposit().status == BagelDeposit.STATUS_DONE
    assert op.verify_warehouse_capacity().status == BagelDeposit.STATUS_DONE
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


def test_organize_pad_transfer_uses_focus_navigation(monkeypatch):
    """背包面板内的整理搬运：手柄模式走 RS+十字键+A 焦点路径，不发鼠标拖拽。

    与容器面板同一套 pad_store_to_safe；方向由当场 OCR 决定（背包面板放入安全箱在装备右边）。
    """
    from zzz_od.application.bagel.operation import organize_backpack as organize_mod
    from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
    ctx = _operation('常规').ctx
    op = BagelOrganizeBackpack(ctx)
    op._after_round_wait = Mock()
    op._centers = tuple(Point(x, 300) for x in (259, 360, 461, 562, 662))
    ctx.controller.screenshot.return_value = (100.0, np.zeros((1080, 1920, 3), np.uint8))
    pad_calls = []

    def fake_pad(ctx_arg, target, centers, rows, *, screenshot, press, **kwargs):
        pad_calls.append((target, centers, rows))
        return True, None

    monkeypatch.setattr('zzz_od.application.bagel.vision.pad_transfer.pad_store_to_safe', fake_pad)
    op._drag(1, 0)
    assert len(pad_calls) == 1
    target, centers, rows = pad_calls[0]
    assert target.tuple() == (360, 300)
    assert rows == 1
    ctx.controller.drag_to.assert_not_called()

    # 焦点路径中止后不发未经确认的鼠标拖拽。
    monkeypatch.setattr('zzz_od.application.bagel.vision.pad_transfer.pad_store_to_safe', lambda *a, **k: (False, None))
    op._drag(1, 0)
    assert ctx.controller.drag_to.call_count == 0

    # 前台键鼠：直接拖拽，不走焦点路径
    ctx2 = Mock()
    ctx2.controller.background_mode = False
    op2 = BagelOrganizeBackpack(ctx2)
    op2._centers = op._centers
    op2._drag(1, 0)
    assert ctx2.controller.drag_to.call_count == 1


def test_settlement_warehouse_deposit_frame_passes_gates_through_the_real_ocr(real_ocr):
    """probe 7 结算仓库真帧（安全箱 1 件Lv30）：warehouse_visible 能读出「长按入库/返回研究站」。

    这是手柄长按 A 入库的前置核验门——门过不去按 A 永远不会发出。
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import warehouse_visible, warehouse_capacity
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op = BagelEnter(ctx, difficulty='常规')
    op._after_round_wait = Mock()
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p21-settlement-warehouse-deposit.png')), cv2.COLOR_BGR2RGB)
    assert warehouse_visible(op, screen)
    capacity = warehouse_capacity(op, screen)
    assert capacity is not None and '27' in capacity and '70' in capacity


@pytest.mark.parametrize('moment,expected', [('before', '33/70'), ('after', '34/70')])
def test_warehouse_header_after_deposit(real_ocr, moment, expected):
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import warehouse_capacity
    op = _operation('常规')
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.ctx.controller.frame_geometry = {'source': [3840, 2160]}
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[175:282, 1024:1350] = cv2.imread(str(FIXTURES / f'warehouse-{moment}-document.png'))[:, :, ::-1]
    assert warehouse_capacity(op, screen) == expected


@pytest.mark.parametrize('words,recheck', [
    (['全部', '(34/70)'], ['全部(33/70)']),
    (['全部', '34/70'], ['全部(34/70)']),
    (['全部(34/70)', '(34/70)'], []),
    (['全部(71/70)'], []),
    (['全部(0/0)'], []),
])
def test_warehouse_header_rejects_ambiguous_counts(monkeypatch, words, recheck):
    from src.navigation import bagel
    monkeypatch.setattr(bagel, '_words', Mock(side_effect=[words, recheck]))
    assert not bagel.warehouse_capacity(None, None)


@pytest.mark.parametrize('case', ['stale', 'missing', 'double_focus', 'duplicate_label', 'valid'])
def test_pad_transfer_requires_fresh_unambiguous_target(monkeypatch, case):
    from zzz_od.application.bagel.vision import pad_transfer as pad
    monkeypatch.setattr(pad, 'STEP_WAIT_SECONDS', 0)
    target = Point(1353, 256)
    frame = _pad_frame(button_focus=(868, 779))
    rows = _ocr_rows(('丢弃', 1070, 779), ('放入安全箱', 868, 779))
    if case == 'double_focus':
        frame = np.maximum(frame, _pad_frame(button_focus=(1070, 779)))
    if case == 'duplicate_label':
        rows.extend(_ocr_rows(('放入安全箱', 868, 718)))
    script = _PadScript([], rows)
    ctx = script.ctx()
    ctx.controller.screenshot.side_effect = [
        (2., _pad_frame(grid_focus_index=0)),
        (2. if case == 'stale' else 3., None if case == 'missing' else frame),
    ]
    sent, _ = pad.pad_store_to_safe(ctx, target, (target,), 1,
                                   screenshot=pad.transfer_screenshot(ctx, 1.), press=script.press)
    assert sent == (case == 'valid')
    assert script.pressed == (['r_thumb', 'a'] if sent else ['r_thumb'])


@pytest.mark.parametrize('backpack', [True, False])
@pytest.mark.parametrize('interrupt', ['pause_resume', 'stop'])
def test_pad_transfer_discards_interrupted_navigation(monkeypatch, backpack, interrupt):
    from src.controls import gamepad
    from zzz_od.application.bagel.operation import store
    from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
    from zzz_od.application.bagel.vision import pad_transfer

    ctx = _operation('常规').ctx
    ctx.run_context.is_context_running = True
    op = BagelOrganizeBackpack(ctx) if backpack else store.BagelStoreSafe(ctx)
    target = Point(259, 300)
    op._centers = op._result_centers = (target,)
    op._result_rows = lambda: 1
    send = Mock(return_value=True)
    monkeypatch.setattr(gamepad, 'press', send)

    def navigate(*args, screenshot, press, **kwargs):
        assert press('r_thumb')
        if interrupt == 'stop':
            ctx.run_context.is_context_running = False
        else:
            op.handle_pause()
            op.handle_resume()
        return press('a'), None

    monkeypatch.setattr(pad_transfer if backpack else store, 'pad_store_to_safe', navigate)
    sent = op._pad_store(0) if backpack else op._pad_store_to_safe(target)
    assert not sent
    send.assert_called_once_with(ctx, 'r_thumb')


@pytest.mark.parametrize('confirmed', [True, False])
def test_store_cleanup_preserves_previous_ledger_entry(confirmed):
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    from zzz_od.application.bagel.stats import BagelSafeLedger

    ledger = BagelSafeLedger()
    ledger.start_transfer(0, ('贵重物品', 'A'))
    op = BagelStoreSafe(Mock(), ledger=ledger)
    ledger.start_transfer(1, ('蓝图', 'S'))
    op._ledger_pending = True
    if confirmed:
        op._confirm_ledger_transfer(2)
    op._clear_pending()
    op._clear_pending()
    ledger.confirm_transfer()
    assert ledger.slot_items[0] == ('贵重物品', 'A', None)
    assert (2 in ledger.slot_items) == confirmed
    assert 1 not in ledger.slot_items


@pytest.mark.parametrize('defeated', [True, False])
def test_settlement_during_final_organize_skips_anchor(monkeypatch, defeated):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation import extract
    from zzz_od.application.bagel.operation.operation import BagelOperation
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker

    ctx = _operation('常规').ctx
    config = SimpleNamespace(is_record=False, blueprint_priority=True, uses_loadout=True)
    app = bagel_app.BagelApp(ctx, config, None)
    app._after_round_wait = Mock()
    app._previous_round_result = OperationRoundResult(R.SUCCESS, status=BagelRouteWalker.STATUS_DONE)
    app._round_needs_organize = True
    app._record_round_income = Mock()
    status = BagelOperation.STATUS_DEFEATED if defeated else BagelOperation.STATUS_EXTRACTED
    organizer = Mock()
    organizer.return_value.execute.return_value = OperationResult(False, status, data='结算')
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organizer)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    monkeypatch.setattr(extract, 'BagelExtract', Mock())
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    result = app.exit_after_success()
    extract.BagelExtract.assert_not_called()
    if defeated:
        assert result.is_fail and result.status == status and result.data == '结算'
        exit_game.assert_not_called()
    else:
        assert result.is_success
        app._record_round_income.assert_called_once_with(read_hud=False)
        exit_game.return_value.execute.assert_called_once()


def test_extract_mode_organizer_failure_still_attempts_anchor(monkeypatch):
    """撤离局途中被战斗锁住背包打不开时，整理失败不应挡住锚点撤离。"""
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation import extract
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker

    ctx = _operation('常规').ctx
    config = SimpleNamespace(is_record=False, blueprint_priority=True, uses_loadout=True)
    app = bagel_app.BagelApp(ctx, config, None)
    app._after_round_wait = Mock()
    app._previous_round_result = OperationRoundResult(R.SUCCESS, status=BagelRouteWalker.STATUS_DONE)
    app._round_needs_organize = True
    app._record_round_income = Mock()
    organizer = Mock()
    organizer.return_value.execute.return_value = OperationResult(False, '背包页不在画面内')
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organizer)
    extractor = Mock()
    extractor.execute.return_value = OperationResult(True, '倒计时已出现')
    monkeypatch.setattr(extract, 'BagelExtract', Mock(return_value=extractor))
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)

    result = app.exit_after_success()

    assert result.is_success
    organizer.return_value.execute.assert_called_once()
    extractor.execute.assert_called_once()
    exit_game.assert_called_once_with(ctx, settlement_only=True)
    app._record_round_income.assert_called_once_with(read_hud=False)


def test_keyboard_settlement_recognizes_victory_and_preserves_legacy_defeat():
    op = _exit(_operation('常规').ctx)
    op.ctx.controller.background_mode = False
    _rows(op, _victory_rows())
    assert op.bagel_result() == 'VICTORY'
    _rows(op, [row for row in _victory_rows() if row['text'] != '地图'])
    assert op.bagel_result() is None
    op.round_by_find_area.return_value = op.round_success()
    assert op.bagel_result() == 'DEFEAT'

@pytest.mark.parametrize('case, expected', [
    ('deposit', R.WAIT), ('full', R.FAIL), ('return_failed', R.FAIL), ('sale', R.FAIL),
    ('unknown', R.RETRY), ('leftover', R.FAIL), ('kept_card', R.SUCCESS), ('extra', R.FAIL),
])
def test_pad_starting_warehouse_recovery(monkeypatch, case, expected):
    ctx = _operation('常规').ctx
    startup = case in ('deposit', 'full', 'return_failed', 'sale', 'unknown')
    op = BagelEnter(ctx, allow_clear_loadout=startup, recovery_auto_clean=True,
                    carry_card=not startup, card_in_safe=case in ('kept_card', 'extra'))
    op._after_round_wait = Mock()
    _show(op, 'p9-run-warehouse-169')
    occupied = {'unknown': None, 'extra': (0, 1), 'sale': ()}.get(case, (0,))
    monkeypatch.setattr(enter, 'safe_occupied_indices', lambda screen: occupied)
    monkeypatch.setattr(enter, 'warehouse_sale_state', lambda *_: '取消出售' if case == 'sale' else None)
    store, back = Mock(), Mock()
    store.return_value.execute.return_value = SimpleNamespace(success=case != 'full', status='满仓', data=None)
    back.return_value.execute.return_value = SimpleNamespace(success=case != 'return_failed', status='返回失败', data=None)
    monkeypatch.setattr(enter, 'BagelSettleWarehouse', store)
    monkeypatch.setattr(enter, 'BagelReturn', back)
    assert op.handle_starting_warehouse().is_success == (case != 'sale')
    store.assert_not_called()
    assert op.open_hub().result == expected
    if case in ('deposit', 'full', 'return_failed'):
        store.assert_called_once_with(ctx, auto_clean=False, sell_due=False)
        store.return_value.execute.assert_called_once_with()
    else:
        store.assert_not_called()
    assert back.return_value.execute.call_count == int(case in ('deposit', 'return_failed'))
    assert ctx.controller.btn_press.call_args_list == ([call('xbox_start', press_time=.12)] if case == 'kept_card' else [])
