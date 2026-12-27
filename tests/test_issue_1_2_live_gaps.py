"""issue #1/#2: the two screens that ended in an endless 「未核验/未识别」 retry.

#1 卦象集录 filled 「未识别卦象集录画面」 every round although the title was readable: the
background step also required the word 占卜 in the same frame, while the foreground path only
needs the title.
#2 录像店营业 filled 「未核验宣传员选择页」 while the business page showed 经营状况/无人咨询 and
video tabs but the bottom-right button read only numbers.
"""
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation import signin
from zzz_od.application.random_play import random_play_app


def _op(rows):
    """A node目标 with the OCR/输入 plumbing the two steps use."""
    presses, drags = [], []

    def get_rows(image=None, rect=None, **kwargs):
        return [SimpleNamespace(data=text) if isinstance(text, str) else text for text in rows
                if rect is None or isinstance(text, str) or (
                    rect.x1 <= text.center.x < rect.x2 and rect.y1 <= text.center.y < rect.y2)]

    app = SimpleNamespace(
        claim_reward=False, last_screenshot=None,
        ctx=SimpleNamespace(
            ocr_service=SimpleNamespace(get_ocr_result_list=get_rows),
            controller=SimpleNamespace(standard_width=1920, standard_height=1080,
                                       drag_to=lambda **kw: drags.append(kw)),
        ),
        round_wait=lambda status=None, **kw: SimpleNamespace(result=R.WAIT, status=status),
        round_retry=lambda status=None, **kw: SimpleNamespace(result=R.RETRY, status=status),
        round_success=lambda status=None, **kw: SimpleNamespace(result=R.SUCCESS, status=status),
        round_fail=lambda status=None, **kw: SimpleNamespace(result=R.FAIL, status=status),
    )
    app.__dict__['_press'] = presses
    app.presses, app.drags = presses, drags
    return app


def test_trigrams_accepts_the_title_alone_after_one_press(monkeypatch):
    """#1: 只读到「卦象集录」也要按 A，不再等「占卜」同帧出现。"""
    pressed = []
    monkeypatch.setattr(signin, 'pad', lambda op, button, *a, **kw: pressed.append(button))
    op = _op(['卦象集录'])
    result = signin.trigrams_step(op, None)
    assert result.result == R.WAIT and '占卜' in result.status
    assert pressed == ['a']


def test_trigrams_swipe_is_bounded_and_uses_the_real_gesture(monkeypatch):
    monkeypatch.setattr(signin, 'pad', lambda *a, **kw: None)
    op = _op(['滑动屏幕以获取卦象'])
    for _ in range(6):
        assert signin.trigrams_step(op, None).result == R.WAIT
    assert len(op.drags) == 12  # 每个提示来回各一次
    assert signin.trigrams_step(op, None).result == R.FAIL
    assert op.drags[0]['start'].x == 1820 and op.drags[0]['end'].y == 980


def _trigrams_result(page, rows):
    path = Path(__file__).parent / 'fixtures/signin' / f'trigram-{page}.jpg'
    screen = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    labels = {
        'reward': [('获得', 960, 421), ('12888', 960, 595), ('丁尼', 962, 625), ('确认', 976, 727)],
        'fortune': [('解卦', 804, 964), ('确认', 1144, 964), ('分享', 1849, 959)],
    }
    rows[:] = [SimpleNamespace(data=t, center=Rect(x, y, x, y).center) for t, x, y in labels[page]]
    return screen


def test_trigrams_first_reward_waits_through_progress_and_both_confirmations(monkeypatch):
    rows = ['卦象集录', '占卜']
    op = _op(rows)
    monkeypatch.setattr(signin, 'pad', lambda ctx, button: op.presses.append(button))
    assert signin.trigrams_step(op, None).result == R.WAIT
    for progress in ['0%'] * 10 + ['34%', '90%', '100%']:
        rows[:] = ['拨动右摇桿以获取卦象', progress]
        assert signin.trigrams_step(op, None).result == R.WAIT
    assert op.presses == ['a'] and not op.drags and not op.claim_reward
    rows[:] = []
    assert signin.trigrams_step(op, None).result == R.RETRY
    for page in ('reward', 'fortune'):
        screen = _trigrams_result(page, rows)
        assert signin.trigrams_step(op, screen).result == R.WAIT
    rows[:] = ['卦象集录', '占卜']
    assert signin.trigrams_step(op, None).result == R.SUCCESS
    assert op.presses == ['a', 'a', 'a']


def test_trigrams_stalled_gamepad_progress_does_not_claim_reward():
    op = _op(['拨动右摇杆以获取卦象', '0%'])
    for _ in range(20):
        assert signin.trigrams_step(op, None).result == R.WAIT
    assert signin.trigrams_step(op, None).result == R.FAIL
    assert not op.claim_reward and not op.drags


def test_trigrams_confirm_finishes_without_a_second_press(monkeypatch):
    rows = []
    op = _op(rows)
    monkeypatch.setattr(signin, 'pad', lambda ctx, button: op.presses.append(button))
    screen = _trigrams_result('fortune', rows)
    assert signin.trigrams_step(op, screen).status == '手柄确认卦象结果'
    rows.clear()
    rows.append('卦象集录')
    assert op.claim_reward and signin.trigrams_step(op, None).result == R.SUCCESS
    assert op.presses == ['a']


@pytest.mark.parametrize('page,change', [
    ('reward', 'other'), ('reward', 'focus'), ('reward', 'ambiguous'), ('fortune', 'button'),
    ('fortune', 'no_share'), ('fortune', 'off_center'), ('fortune', 'ambiguous'),
])
def test_trigrams_unverified_confirmation_keeps_hands_off(monkeypatch, page, change):
    rows = []
    op = _op(rows)
    monkeypatch.setattr(signin, 'pad', lambda ctx, button: op.presses.append(button))
    screen = _trigrams_result(page, rows)
    if change == 'other':
        rows[0].data = '卦象集录'
    elif change == 'focus':
        screen[680:770, 750:1180] = 0
    elif change == 'ambiguous':
        rows.append(SimpleNamespace(data='确认', center=Rect(830, 731, 830, 731).center))
    elif change == 'button':
        screen[930:990, 990:1040] = 0
    elif change == 'off_center':
        rows[1].center = Rect(1840, 964, 1840, 964).center
    else:
        rows.pop()
    assert signin.trigrams_step(op, screen).result == R.RETRY
    assert not op.claim_reward and not op.presses


@pytest.fixture
def business(monkeypatch):
    """真实帧上的 OCR 结果：经营状况 + 无人咨询 + 分类，右下角只有数字（issue #2 的那一帧）。"""
    words = {'tabs': ['LB', '经营状况', '无人咨询', 'RB'],
             'footer': ['0', '0', '0'],
             'cards': ['派派']}

    def menu_words(op, rect, screen=None):
        x1, y1 = rect.x1, rect.y1
        if y1 == 10:
            return words['tabs']
        if y1 == 840:
            return words['footer']
        if y1 == 510:
            return words['cards']
        return []

    monkeypatch.setattr(random_play_app, 'menu_words', menu_words)
    monkeypatch.setattr(random_play_app, 'pad_press', lambda op, button, *a: op.__dict__.setdefault('pressed', []).append(button))
    app = object.__new__(random_play_app.RandomPlayApp)
    app.__dict__.update(_pad_promoter_open=0, _pad_promoter_name=None, _pad_promoter_confirms=0,
                        _pad_promoter_seen=[], _pad_promoter_fallback=False, pressed=[])
    app.last_screenshot = None
    app.config = SimpleNamespace(agent_name_1='随机', agent_name_2='随机')
    app.ctx = SimpleNamespace(controller=SimpleNamespace(background_mode=True))
    app.round_retry = lambda status=None, **kw: SimpleNamespace(result=R.RETRY, status=status)
    app.round_success = lambda status=None, **kw: SimpleNamespace(result=R.SUCCESS, status=status)
    app.round_fail = lambda status=None, **kw: SimpleNamespace(result=R.FAIL, status=status)
    return app, words


def test_issue_2_frame_is_a_business_page_even_without_the_button_word(business):
    app, words = business
    assert app._business_page() is True
    words['footer'] = ['6000', '正在营业']
    assert app._business_page() is True


def test_plain_tabs_without_categories_are_not_a_business_page(business):
    app, words = business
    words['tabs'] = ['经营状况']
    assert app._business_page() is False


def test_applied_promoter_still_passes_when_its_name_is_unreadable(business):
    app, words = business
    assert app._promoter_applied() is False          # 列表还没开过
    app._pad_promoter_open = 1
    assert app._promoter_applied() is True           # 占位字已消失
    words['cards'] = ['选择宣传员']
    assert app._promoter_applied() is False


def test_choose_promoter_reopens_the_list_instead_of_waiting(business):
    app, words = business
    app._promoter_page = lambda: False
    result = app.choose_promoter()
    assert result.result == R.RETRY and '重新打开' in result.status
    assert app.pressed == ['a'] and app._pad_promoter_open == 1
    words['cards'] = ['选择宣传员']   # 占位字还在：确实没有选上
    app._pad_promoter_open = 3
    assert '未核验宣传员选择页' in app.choose_promoter().status
