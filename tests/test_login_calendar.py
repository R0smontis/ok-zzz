"""星途赴约：实机界面和多日领取，中断后先复核选框。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.point import Point
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.login_calendar import login_calendar_step
from test_bagel_entry_navigation import real_ocr
from test_lost_void_background_menus import operation
from zzz_od.operation.enter_game.enter_game import EnterGame


def _op():
    op = operation(EnterGame)
    op.interact_ignore_word_list = []
    op.round_by_find_and_click_area = Mock(return_value=op.round_retry())
    return op


def _screen(name='calendar'):
    path = Path(__file__).parent / f'fixtures/signin/login-{name}.jpg'
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def _row(x, y):
    return SimpleNamespace(center=Point(x, y))


def _cards():
    return {'星途赴约': [_row(1658, 196)], '领取': [_row(1000, 838), _row(1250, 838)],
            '已领取': [_row(x, 570) for x in (1000, 1250, 1500)],
            '未解锁': [_row(x, 838) for x in (1500, 1737)]}


def _select(screen, x):
    screen[365:530, 860:1140] = 0
    screen[630:795, 865:1390] = 0
    for offset in (-120, 120):
        screen[630:795, x + offset - 4:x + offset + 4] = (145, 187, 0)


def _pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def test_login_calendar_real_ocr_collects_both_days_in_one_prompt(real_ocr):
    op = _op()
    op.ctx.ocr = real_ocr
    op.ctx.ocr_service = OcrService(real_ocr)
    for page, expected in (('calendar', 'xbox_dpad_down'), ('focus', 'xbox_a'),
                           ('reward', 'xbox_a'), ('claimed', 'xbox_b')):
        before = len(_pressed(op))
        result = op.check_screen_to_interact(_screen(page))
        assert result.result == R.WAIT, (page, result.status)
        assert _pressed(op)[before:] == [expected]
    assert op._login_calendar.pending is None
    op.ctx.controller.click.assert_not_called()
    assert not op.interact_ignore_word_list


def test_day_four_and_five_require_separate_claims_and_acknowledgements():
    op, screen, cards = _op(), _screen(), _cards()
    for x in (1000, 1250):
        _select(screen, x)
        assert login_calendar_step(op, screen, cards).result == R.WAIT
        assert _pressed(op)[-1] == 'xbox_a'
        assert login_calendar_step(op, screen, cards).result == R.RETRY
        popup = screen.copy()
        popup[700:760, 820:1120] = (145, 187, 0)
        rows = {'获得': [_row(958, 420)], '确认': [_row(977, 730)]}
        op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=Mock(return_value=[
            SimpleNamespace(data=w, center=r[0].center) for w, r in rows.items()]))
        assert login_calendar_step(op, popup, rows).result == R.WAIT
        cards['已领取'].append(cards['领取'].pop(0))
        assert login_calendar_step(op, screen, cards).result == R.WAIT
    assert _pressed(op) == ['xbox_a', 'xbox_a', 'xbox_dpad_right', 'xbox_a', 'xbox_a', 'xbox_b']
    assert login_calendar_step(op, screen, {}) is None
    assert op._login_calendar is None


@pytest.mark.parametrize('issue', ['missing', 'conflict', 'ambiguous', 'no_fill', 'no_focus'])
def test_unverified_days_never_send_buttons_and_eventually_stop(issue):
    op, screen, cards = _op(), _screen(), _cards()
    _select(screen, 1000)
    if issue == 'missing':
        cards['已领取'].pop()
    elif issue == 'conflict':
        cards['已领取'].append(_row(1000, 838))
    elif issue == 'ambiguous':
        for offset in (-120, 120):
            screen[630:795, 1250 + offset - 4:1250 + offset + 4] = (145, 187, 0)
    elif issue == 'no_fill':
        screen[810:865, 890:1110] = 0
    else:
        screen[:] = 0
    for _ in range(8):
        assert login_calendar_step(op, screen, cards).result == R.RETRY
    assert login_calendar_step(op, screen, cards).is_fail
    assert not _pressed(op)


def test_rejected_claim_rechecks_selection_before_retrying():
    op, screen, cards = _op(), _screen(), _cards()
    _select(screen, 1000)
    op.ctx.controller.btn_press.side_effect = [False, True]
    assert login_calendar_step(op, screen, cards).result == R.RETRY
    assert op._login_calendar.pending is None
    assert op._login_calendar.attempts == op._login_calendar.actions == 0
    assert login_calendar_step(op, _screen(), cards).result == R.WAIT
    assert _pressed(op) == ['xbox_a', 'xbox_dpad_down']


def test_generic_rewards_are_not_a_login_calendar():
    op, screen, cards = _op(), _screen(), _cards()
    del cards['星途赴约']
    assert login_calendar_step(op, screen, cards) is None
    assert not _pressed(op)


def test_final_day_uses_the_narrow_last_column_and_checks_the_label():
    op, screen, cards = _op(), _screen(), _cards()
    cards['已领取'].extend(cards.pop('领取'))
    cards['已领取'].append(cards['未解锁'].pop(0))
    cards['领取'] = cards.pop('未解锁')
    screen[:] = 0
    for offset in (-105, 105):
        screen[630:795, 1737 + offset - 4:1737 + offset + 4] = (145, 187, 0)
    assert login_calendar_step(op, screen, cards).result == R.RETRY
    screen[820:854, 1650:1820] = (145, 187, 0)
    assert login_calendar_step(op, screen, cards).result == R.WAIT
    assert _pressed(op) == ['xbox_a']
    assert op._login_calendar.pending == 6
