"""贝果入场确认的离线回放，金额取自录像 A 的 5.0 和 5.5 秒。"""
from time import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from test_bagel_entry_navigation import FIXTURES, _operation, _show, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation import enter
from zzz_od.application.bagel.vision.screen import read_coin_value


_CONTROLS = {
    '投资标题': (Rect(885, 650, 1035, 697), '投资金额'),
    '投资最小值': (Rect(420, 775, 550, 905), 'MIN'),
    '零投资前往空洞': (Rect(990, 950, 1230, 1018), '前往空洞'),
}


def _dialog(difficulty='高危'):
    op = _operation(difficulty)
    op.operation_start_time = time() - 5
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    op.last_screenshot_time = 10
    op.in_run_hud = Mock(return_value=False)
    op.is_bagel_result = Mock(return_value=False)
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    return op


@pytest.fixture
def investment(monkeypatch):
    op = _dialog()
    op.round_by_find_area = lambda _, page, name: op.round_success() if name == '投资标题' else op.round_retry()
    op.ctx.screen_loader.get_area.side_effect = lambda _, name: SimpleNamespace(pc_rect=_CONTROLS[name][0])
    op.ctx.ocr_service.get_ocr_result_list.side_effect = lambda image, rect, **kw: [
        SimpleNamespace(data=text, center=region.center) for region, text in _CONTROLS.values() if rect == region
    ]
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: '')
    return op


def _frame(name):
    screen = np.zeros((1080, 1920, 3), np.uint8)
    crop = cv2.imread(str(FIXTURES / f'investment-{name}.png'))
    screen[650:1018, 420:1230] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    return screen


@pytest.mark.parametrize('background', [True, False])
def test_investment_replay_reads_title_and_clicks_only_the_verified_control(real_ocr, background):
    ctx = _operation('高危').ctx
    ctx.controller.background_mode = background
    ctx.controller.click.return_value = True
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = enter.BagelEnter(ctx, difficulty='高危')
    op._after_round_wait = Mock()
    op.operation_start_time = time() - 5
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    op.in_run_hud = Mock(return_value=False)
    # 录像前两帧由 0 变为 3M。后两帧复用零金额图，模拟 MIN 生效后的复核。
    for stamp, name, clicks in [(5, 'zero', 0), (5.5, '3m', 1), (6, 'zero', 1), (6.6, 'zero', 2)]:
        op.last_screenshot_time = stamp
        op.last_screenshot = _frame(name)
        assert op.confirm_entry().result == R.WAIT
        assert ctx.controller.click.call_count == (min(clicks, 1) if background else clicks)
    minimum = ctx.controller.click.call_args_list[0].args[0]
    assert 420 <= minimum.x < 550 and 775 <= minimum.y < 905
    if background:
        ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    else:
        start = ctx.controller.click.call_args_list[1].args[0]
        assert 990 <= start.x < 1230 and 950 <= start.y < 1018
        ctx.controller.btn_press.assert_not_called()
    assert op.investment_confirmed


@pytest.mark.parametrize('device,confirm,start', [
    ('xbox', 'xbox_a', 'xbox_start'), ('ds4', 'ds4_cross', 'ds4_options'),
])
def test_investment_tutorial_advances_one_page_per_fresh_frame(investment, monkeypatch, device, confirm, start):
    op = investment
    op.ctx.game_config.background_gamepad_type = device
    op.ctx.controller.background_mode = True
    op._entry_use_pad = True
    tutorial = [True]
    monkeypatch.setattr(op, '_investment_tutorial_visible', lambda: tutorial[0])
    op.ctx.controller.btn_press.return_value = True
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')

    assert op.confirm_entry().status == '推进高危投资引导'
    assert op.ctx.controller.btn_press.call_args_list == [call(confirm, press_time=.12)]
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once()

    op.last_screenshot_time += 1
    tutorial[0] = False
    assert op.confirm_entry().status == '等待复核零投资'
    op.ctx.controller.btn_press.assert_called_once()
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '等待零投资入场'
    op.ctx.controller.btn_press.assert_called_with(start, press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_real_amount_changes_before_confirmation(investment, real_ocr):
    op = investment
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    for name, expected in [('zero', '0'), ('3m', '3M'), ('zero', '0'), ('zero', '0')]:
        op.last_screenshot = _frame(name)
        op.last_screenshot_time += 0.6
        assert read_coin_value(op.ctx, op.last_screenshot, '贝果-入场确认', '投资金额') == expected
        assert op.confirm_entry().result == R.WAIT
    minimum = op.ctx.controller.click.call_args.args[0]
    assert 420 <= minimum.x < 550 and 775 <= minimum.y < 905
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    assert op.investment_confirmed
    assert op.confirm_entry().status == '等待零投资入场'
    op.operation_start_time -= 16
    assert op.confirm_entry().is_fail
    assert op.ctx.controller.click.call_count == 1


@pytest.mark.parametrize('case', ['blank', 'missing_coin', 'extra_digits', 'broken_zero', 'unit'])
def test_ocr_zero_without_single_complete_glyph_is_rejected(investment, case):
    op = investment
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()
    op.ctx.ocr_service.get_ocr_result_list.side_effect = None
    op.ctx.ocr_service.get_ocr_result_list.return_value = [SimpleNamespace(data='0', x=1, y=1)]
    screen = _frame('3m' if case == 'unit' else 'zero')
    if case == 'blank':
        screen[:, 966:] = 0
    elif case == 'missing_coin':
        screen[:, :966] = 0
    elif case == 'extra_digits':
        screen[:, 998:1021] = screen[:, 970:993]
    elif case == 'broken_zero':
        screen[721:726, 970:993] = 0
    assert read_coin_value(op.ctx, screen, '贝果-入场确认', '投资金额') == ''


@pytest.mark.parametrize('gap', ['old', 'repeat', 'blank', 'unknown', 'title', 'long', 'fast'])
def test_zero_needs_fresh_consecutive_readings(investment, monkeypatch, gap):
    op = investment
    amount = Mock(return_value='0')
    monkeypatch.setattr(enter, 'read_coin_value', amount)
    assert op.confirm_entry().result == R.WAIT
    screen, find = op.last_screenshot, op.round_by_find_area
    op.last_screenshot_time = {'old': 9, 'repeat': 10, 'long': 14, 'fast': 10.1}.get(gap, 11)
    if gap == 'blank':
        op.last_screenshot = None
    elif gap == 'title':
        op.round_by_find_area = Mock(return_value=op.round_retry())
    elif gap == 'unknown':
        amount.return_value = ''
    assert not op.confirm_entry().is_success
    op.last_screenshot, op.round_by_find_area = screen, find
    amount.return_value = '0'
    if gap not in ('fast', 'long'):
        op.last_screenshot_time = 12
        assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time += 1
    assert op.confirm_entry().result == R.WAIT
    assert op.investment_confirmed
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.in_run_hud.return_value = True
    op.last_screenshot_time += 1
    assert op.confirm_entry().is_success


@pytest.mark.parametrize('value', ['', 'O', '0M', '0.0K', '00', '-1', '1,000', '3M', '1.5K', '50'])
def test_unknown_or_positive_amount_never_enters(investment, monkeypatch, value):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: value)
    for _ in range(4):
        op.last_screenshot_time += 1
        result = op.confirm_entry()
    assert result.is_fail and not op.investment_confirmed
    clicks = [c.args[0].x for c in op.ctx.controller.click.call_args_list]
    assert clicks == ([_CONTROLS['投资最小值'][0].center.x] * 3 if value in ('3M', '1.5K', '50') else [])


@pytest.mark.parametrize('name, mismatch', [
    ('投资标题', '投资金'), ('投资最小值', 'M1N'), ('零投资前往空洞', '前往空'),
    ('零投资前往空洞', '前往空洞并支付'), ('零投资前往空洞', 'duplicate'),
    ('零投资前往空洞', 'outside'), ('投资最小值', 'missing'),
])
@pytest.mark.parametrize('value', ['0', '3M'])
def test_ambiguous_controls_clear_zero_readings_and_block_all_inputs(investment, monkeypatch, name, mismatch, value):
    op = investment
    amount = Mock(return_value='0')
    monkeypatch.setattr(enter, 'read_coin_value', amount)
    assert op.confirm_entry().status == '等待复核零投资'
    amount.return_value = value
    read_rows = op.ctx.ocr_service.get_ocr_result_list.side_effect

    def changed(image, rect, **kwargs):
        rows = read_rows(image, rect, **kwargs)
        if rect == _CONTROLS[name][0]:
            if mismatch == 'duplicate':
                return rows * 2
            if mismatch == 'missing':
                return []
            if mismatch == 'outside':
                rows[0].center = rect.right_bottom
            else:
                rows[0].data = mismatch
        return rows

    op.ctx.ocr_service.get_ocr_result_list.side_effect = changed
    op.last_screenshot_time += 1
    assert op.confirm_entry().result == R.RETRY
    assert op._zero_investment_at is None and not op.investment_confirmed
    amount.assert_called_once()
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('word', ['确认', '取消', '是否继续', '确 定', '确认购买', '取消操作', '扣款500'])
def test_investment_rejects_modal_even_with_readable_controls(investment, monkeypatch, word):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '3M')
    if word.startswith('是否'):
        monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: word)
    else:
        read_rows = op.ctx.ocr_service.get_ocr_result_list.side_effect
        op.ctx.ocr_service.get_ocr_result_list.side_effect = lambda image, rect, **kw: (
            [SimpleNamespace(data=word)] if rect == enter._ENTRY_DIALOG_BUTTONS else read_rows(image, rect, **kw))
    assert op.confirm_entry().is_fail
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


def test_zero_investment_checkpoint_precedes_both_inputs(investment, monkeypatch):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    gate = Mock(return_value=True)
    monkeypatch.setattr(enter.dry_run, 'checkpoint', gate)
    assert op.confirm_entry().status == '等待复核零投资'
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '调试演练停止'
    gate.assert_called_once_with(op, '贝果-零投资入场')
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('method', ['in_run_hud', 'is_bagel_result'])
def test_hazard_requires_verified_entry_before_hud_or_result(investment, monkeypatch, method):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    assert op.confirm_entry().status == '等待复核零投资'
    op.last_screenshot_time += 1
    getattr(op, method).return_value = True
    assert op.confirm_entry().is_fail
    assert not op.investment_confirmed
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('method', ['in_run_hud', 'is_bagel_result'])
@pytest.mark.parametrize('change', ['same', 'old', 'pause', 'stop', 'valid'])
def test_hazard_completion_needs_fresh_uninterrupted_frame(investment, monkeypatch, method, change):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    assert op.confirm_entry().status == '等待复核零投资'
    op.last_screenshot_time += 1
    assert op.confirm_entry().status == '等待零投资入场'
    assert op.investment_confirmed
    op.last_screenshot_time += {'same': 0, 'old': -1}.get(change, 1)

    def detect():
        if change == 'pause':
            op.handle_pause()
        elif change == 'stop':
            op.ctx.run_context.is_context_running = False
        return True

    getattr(op, method).side_effect = detect
    expected = R.SUCCESS if change == 'valid' else R.WAIT if change in ('same', 'old') else R.FAIL
    assert op.confirm_entry().result == expected
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('amount', ['0', '3M'])
@pytest.mark.parametrize('change', ['stop', 'controller'])
def test_investment_does_not_click_if_state_changes_during_ocr(investment, monkeypatch, amount, change):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    assert op.confirm_entry().status == '等待复核零投资'
    op.last_screenshot_time += 1

    def interrupt(*_):
        if change == 'stop':
            op.ctx.run_context.is_context_running = False
        else:
            op.ctx.controller.background_mode = False
        return amount

    monkeypatch.setattr(enter, 'read_coin_value', interrupt)
    assert op.confirm_entry().is_fail
    op.ctx.controller.click.assert_not_called()


def test_preset_warning_after_controller_change_never_switches_to_mouse():
    op = _dialog('常规')
    _show(op, 'p9-entry-start')
    op.loadout_preset = '2'
    op._loadout_done = True
    op._loadout = SimpleNamespace(applied_value='1500')
    op.ctx.controller.background_mode = False
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('device,right,back', [
    ('xbox', 'xbox_dpad_right', 'xbox_b'), ('ds4', 'ds4_dpad_right', 'ds4_circle'),
])
def test_gameplay_guide_turns_pages_then_closes(monkeypatch, device, right, back):
    op = _dialog('高危')
    op.ctx.game_config.background_gamepad_type = device
    op.ctx.controller.background_mode = True
    state = [(1, 3)]
    monkeypatch.setattr(op, '_gameplay_guide_state', lambda: state[0])

    assert op.confirm_entry().status == '翻页玩法引导'
    assert op.ctx.controller.btn_press.call_args_list == [call(right, press_time=.12)]
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once()

    op.last_screenshot_time += 1
    state[0] = (2, 3)
    assert op.confirm_entry().status == '翻页玩法引导'
    op.last_screenshot_time += 1
    state[0] = (3, 3)
    assert op.confirm_entry().status == '关闭玩法引导'
    assert op.ctx.controller.btn_press.call_args_list == [
        call(right, press_time=.12), call(right, press_time=.12), call(back, press_time=.12),
    ]
    op.ctx.controller.click.assert_not_called()


def test_zero_rechecks_after_delivery_failure(investment, monkeypatch):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    op.ctx.controller.btn_press.side_effect = [False, True]
    for index, expected in enumerate((R.WAIT, R.RETRY, R.WAIT, R.WAIT)):
        op.last_screenshot_time += 1
        assert op.confirm_entry().result == expected
        assert op.investment_confirmed is (index == 3)
        assert op.ctx.controller.btn_press.call_count == (index + 1) // 2
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('method', ['in_run_hud', 'is_bagel_result'])
def test_hazard_cannot_accept_hud_or_result_after_refused_zero_click(investment, monkeypatch, method):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    op.ctx.controller.btn_press.return_value = False
    assert op.confirm_entry().status == '等待复核零投资'
    op.last_screenshot_time += 1
    assert op.confirm_entry().result == R.RETRY
    op.last_screenshot_time += 1
    getattr(op, method).return_value = True
    assert op.confirm_entry().is_fail
    assert not op.investment_confirmed
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.ctx.controller.click.assert_not_called()


def test_pause_during_amount_ocr_does_not_enter(investment, monkeypatch):
    op = investment
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: '0')
    op.confirm_entry()
    op.last_screenshot_time += 1
    monkeypatch.setattr(enter, 'read_coin_value', lambda *_: op.handle_pause() or '0')
    assert op.confirm_entry().is_fail
    op.ctx.controller.click.assert_not_called()
    op.handle_init()
    assert op._zero_investment_at is None and op._investment_frame_time is None


@pytest.mark.parametrize('stamp', [9, 10, None, float('nan'), float('inf')])
def test_investment_must_follow_last_entry_input(investment, monkeypatch, stamp):
    op = investment
    op._entry_frame_time = 10
    read = Mock(return_value='0')
    monkeypatch.setattr(enter, 'read_coin_value', read)
    op.last_screenshot_time = stamp
    assert op.confirm_entry().result == R.WAIT
    read.assert_not_called()
    op.last_screenshot_time = 11
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time = 12
    assert op.confirm_entry().result == R.WAIT
    assert op.investment_confirmed


def test_pause_during_confirm_focus_check_does_not_send_a(monkeypatch):
    from src.navigation import bagel
    op = _dialog('常规')
    _show(op, 'p9-entry-start')
    text = '当前装备价值为0，未达到推荐价值12000，将会面临极大挑战，是否继续前往？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    words = bagel._words

    def read_with_pause(operation, screen, rect):
        if rect is bagel._ENTRY_FOOTER:
            op.handle_pause()
        return words(operation, screen, rect)

    monkeypatch.setattr(bagel, '_words', read_with_pause)
    assert op.confirm_entry().is_fail
    assert not op.confirmed_warnings
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('pad', [False, True])
def test_valid_deploy_question_with_extra_payment_button_cannot_confirm(monkeypatch, pad):
    op = _dialog('常规')
    _show(op, 'p9-entry-after-weapon')
    op.ctx.controller.background_mode = pad
    read = op.ctx.ocr_service.get_ocr_result_list

    def overlay(image, rect, **kwargs):
        rows = read(image, rect, **kwargs)
        if rect == enter._ENTRY_DIALOG_BUTTONS:
            rows.append(SimpleNamespace(data='确认购买'))
        return rows

    monkeypatch.setattr(op.ctx.ocr_service, 'get_ocr_result_list', overlay)
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


def test_refused_deploy_confirmation_stops_without_retry():
    op = _dialog('常规')
    _show(op, 'p9-entry-after-weapon')
    op.ctx.controller.btn_press.return_value = False
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    assert not op.confirmed_warnings


@pytest.mark.parametrize('difficulty', ['常规', '困难'])
def test_unexpected_investment_page_is_blocked(investment, difficulty):
    op = _dialog(difficulty)
    op.round_by_find_area = investment.round_by_find_area
    assert op.confirm_entry().is_fail
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('difficulty,value', [('常规', '12000'), ('困难', '72100'), ('高危', '258000')])
@pytest.mark.parametrize('pad', [True, False])
def test_known_value_warning_only_accepts_exact_difficulty(monkeypatch, difficulty, value, pad):
    op = _dialog(difficulty)
    _show(op, 'p9-entry-start')
    op.ctx.controller.background_mode = pad
    text = f'当前装备价值为0，未达到推荐价值{value}，将会面临极大挑战，是否继续前往？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().status == '零装备价值'
    assert op.ctx.controller.btn_press.call_count == int(pad)
    assert op.round_by_find_and_click_area.call_count == int(not pad)


@pytest.mark.parametrize('text', [
    '当前装备价值为0，未达到推荐价值72100.将会面临极大挑战。是否继续前往？',
    '当前装备价值为0，天未达到推荐价值72100,将会面临极大挑战，是否继续前往？',
])
def test_known_value_warning_accepts_minor_ocr_noise(monkeypatch, text):
    op = _dialog('困难')
    _show(op, 'p9-entry-start')
    op.ctx.controller.background_mode = True
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().status == '零装备价值'
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_a',)


@pytest.mark.parametrize('value,recommended,extra', [
    ('0', '721000', ''), ('0', '72101', ''), ('0.5K', '72100', ''), ('0', '72100M', ''),
    ('0', '12000', ''), ('1500', '72100', ''), ('0', '72100', '其他内容'),
    ('0', '72100', '消 耗货币'), ('0', '72100', '支\n付'), ('0', '72100', '购 买一次'),
])
def test_wrong_or_mixed_warning_never_confirms(monkeypatch, value, recommended, extra):
    op = _dialog('困难')
    _show(op, 'p9-entry-start')
    text = f'当前装备价值为{value}，未达到推荐价值{recommended}，将会面临极大挑战，是否继续前往？{extra}'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('value,allowed', [('1500', True), ('0', False), ('72100', False)])
def test_hard_preset_warning_checks_actual_value(monkeypatch, value, allowed):
    op = _dialog('困难')
    _show(op, 'p9-entry-start')
    op.loadout_preset = '预设'
    op._loadout_done = True
    op._loadout = SimpleNamespace(applied_value=value)
    text = f'当前装备价值为{value}，未达到推荐价值72100，将会面临极大挑战，是否继续前往？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().is_fail is not allowed
    assert op.ctx.controller.btn_press.call_count == int(allowed)


@pytest.mark.parametrize('wording', ['将会面临极大挑战', '将会面临挑战'])
def test_hard_preset_value_warning_accepts_live_short_wording(monkeypatch, wording):
    """实机困难弹窗为「将会面临挑战」，不能因少了「极大」二字挡住正确的预设价值。"""
    op = _dialog('困难')
    _show(op, 'p9-entry-start')
    op.loadout_preset = '预设'
    op._loadout_done = True
    op._loadout = SimpleNamespace(applied_value='50350')
    text = f'当前装备价值为50350，未达到推荐价值72100，{wording}，是否继续前往？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert not op.confirm_entry().is_fail
    assert op.ctx.controller.btn_press.call_count == 1


@pytest.mark.parametrize('pad', [True, False])
def test_entry_warning_after_pause_or_stale_frame_cannot_confirm(monkeypatch, pad):
    op = _dialog('常规')
    _show(op, 'p9-entry-start')
    op.ctx.controller.background_mode = pad
    op._entry_frame_time = op.last_screenshot_time
    text = '当前装备价值为0，未达到推荐价值12000，将会面临极大挑战，是否继续前往？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().result == R.WAIT
    op.last_screenshot_time -= 1
    assert op.confirm_entry().result == R.WAIT
    op.last_screenshot_time += 2
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: op.handle_pause() or text)
    assert op.confirm_entry().is_fail
    assert not op.confirmed_warnings
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


def test_switching_deploy_warning_waits_for_new_complete_frame(monkeypatch):
    op = _dialog('常规')
    _show(op, 'p9-entry-after-weapon')
    op._pending_warning = '未装备武备'
    op._warning_started_at = op.operation_usage_time - .23
    op._entry_frame_time = op.last_screenshot_time - 1
    question = '未穿戴队伍装备（异体刃、抗蚀器），是否直接出战？'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: question[:-5])
    assert op.confirm_entry().status == '等待出战提示切换完成'
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: question)
    assert op.confirm_entry().status == '等待入场提示新画面'
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot_time += .25
    assert op.confirm_entry().status == '未穿戴队伍装备'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('elapsed, text', [
    (1.1, '未穿戴队伍装备'),
    (.15, '未穿戴队伍装备，是否直接出战，需消耗200'),
])
def test_switching_deploy_warning_preserves_timeout_and_cost_checks(monkeypatch, elapsed, text):
    op = _dialog('常规')
    _show(op, 'p9-entry-after-weapon')
    op._pending_warning = '未装备武备'
    op._warning_started_at = op.operation_usage_time - elapsed
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('name', ['p9-entry-after-weapon', 'p20-entry-zero-carry-dialog'])
def test_plain_equipment_warning_replay_requires_complete_question(real_ocr, name):
    op = _dialog('常规')
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.png')), cv2.COLOR_BGR2RGB)
    assert op.confirm_entry().status == '未穿戴队伍装备'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


@pytest.mark.parametrize('text,allowed', [
    ('存在未装备武备的代理人，是否直接出战？', True),
    ('存在未裝备武备的代理人，是否直接出战？', True),
    ('存在未裝備武備的代理人，是否直接出战？', True),
    ('存在未裝备武备的代理人，是否直接出战？需消耗200', False),
    ('存在未裝备武备的代理人', False),
    ('当前代理人队伍未满编，是否直接出战？', True),
    ('未穿戴队伍装备（昇体刀、抗蚀器），是否直接出战？', True),
    ('未装备[抗蚀器】（抗蚀器可以提高代理人的生存能力），是否直接出战？', True),
    ('未装备【抗蚀器】（将自动使用仓库物资），是否直接出战？', False),
    ('未装备[抗蚀器】（支付500），是否直接出战？', False),
    ('未穿戴队伍装备', False),
    ('未穿戴队伍装备，是否直接出战？另有操作', False),
    ('未装备武备，是否自动补充道具？', False),
    ('队伍未满编，是否启用助战物资？', False),
    ('未装备武备，需扣款500，是否直接出战？', False),
])
@pytest.mark.parametrize('pad', [True, False])
def test_deploy_warning_rejects_unknown_or_extra_instructions(monkeypatch, text, allowed, pad):
    op = _dialog('常规')
    _show(op, 'p9-entry-start')
    op.ctx.controller.background_mode = pad
    monkeypatch.setattr(enter, 'read_entry_warning_text', lambda *_: text)
    assert op.confirm_entry().is_fail is not allowed
    assert op.ctx.controller.btn_press.call_count == int(allowed and pad)
    assert op.round_by_find_and_click_area.call_count == int(allowed and not pad)
