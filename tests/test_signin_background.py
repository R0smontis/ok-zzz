"""每日签到 alternatives in the background on real frames (报刊亭 / 刮刮卡)."""
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation.common import xbox_interact_ready
from src.navigation.signin import ALREADY_DONE, newsstand_step, scratch_step
from zzz_od.application.scratch_card.scratch_card_app import ScratchCardApp
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/signin'
LOADER = ScreenContext()
LOADER.reload()


def frame(name, op=None):
    op = op or operation(ScratchCardApp)
    screen = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], center=Rect(r['rect'][0], r['rect'][1], r['rect'][0] + r['rect'][2],
                                                        r['rect'][1] + r['rect'][3]).center)
            for r in payload['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect=None, **_: [
        r for r in rows if rect is None or (rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2)])
    op.ctx.screen_loader = LOADER
    op.last_screenshot = screen
    return op, screen


def pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def test_bakery_transport_waits_without_gamepad_back_and_requires_both_markers():
    from test_world_recovery import recovery
    from zzz_od.operation.back_to_normal_world import _transport_loading

    screen = cv2.imread(str(BASE / 'bakery-loading.jpg'))
    op = recovery()
    op.last_screenshot = screen
    result = op.check_screen_and_run()
    assert result.result == R.RETRY and result.status == '等待街区传送加载'
    assert not pressed(op)
    loading = cv2.imread(str(BASE / 'login-loading.jpg'))
    assert _transport_loading(loading)
    loading[:] = 0
    assert not _transport_loading(loading)
    for region in ((slice(0, 380), slice(0, 620)), (slice(840, None), slice(1650, None))):
        other = screen.copy()
        other[region] = 0
        assert not _transport_loading(other)
    screen[300:840, 800:1240, 2] = 255
    assert not _transport_loading(screen)
    op.check_and_update_current_screen.return_value = '大世界-普通'
    assert op.check_screen_and_run().is_success
    assert not pressed(op)


def test_blocked_signin_does_not_consume_attempts_or_report_the_reward():
    from src.navigation.signin import trigrams_step
    from zzz_od.application.trigrams_collection.trigrams_collection_app import TrigramsCollectionApp
    op, screen = frame('trigram-2', operation(TrigramsCollectionApp))
    op.claim_reward = False
    op.ctx.controller.btn_press.return_value = False
    assert trigrams_step(op, screen).result == R.RETRY
    assert not op.claim_reward and not getattr(op, '_trigram_confirms', 0)
    op, screen = frame('scratch-open')
    op.ctx.controller.btn_press.return_value = False
    assert newsstand_step(op, screen).result == R.RETRY
    assert not getattr(op, '_signin_taken', False)
    assert not getattr(op, '_signin_confirms', 0)


def test_blocked_stroke_stops_until_a_fresh_card_is_verified():
    op, screen = frame('scratch-page')
    op.ctx.controller.btn_press.side_effect = [True, False] + [True] * 11
    assert op.scratch().result == R.RETRY
    assert len(pressed(op)) == 2 and op._scratch_strokes == 1
    assert not getattr(op, '_scratch_rounds', 0)
    op, _ = frame('scratch-stuck', op)
    assert op.scratch().result == R.RETRY and len(pressed(op)) == 2
    op, _ = frame('scratch-page', op)
    assert op.scratch().result == R.WAIT
    assert pressed(op)[1:3] == ['xbox_rs_right'] * 2
    assert op._scratch_rounds == 1 and op._scratch_strokes == 0


def test_interrupted_walk_rechecks_the_newsstand_action_before_moving_again():
    op = operation(ScratchCardApp)
    op.round_by_find_area = lambda *_: op.round_retry()
    op.ctx.controller.move_w.return_value = False
    op.ctx.controller.interact.return_value = True
    for distance in ('far', 'near'):
        image = cv2.imread(str(BASE / f'newsstand-{distance}-buttons.png'))
        op.last_screenshot[920:1060, 1400:1630] = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        if distance == 'far':
            assert not xbox_interact_ready(op.last_screenshot)
            assert op.move_and_interact().result == R.RETRY
        else:
            assert xbox_interact_ready(op.last_screenshot)
            assert op.move_and_interact().result == R.WAIT
    op.ctx.controller.interact.assert_not_called()
    assert op.move_and_interact().is_success
    op.ctx.controller.move_w.assert_called_once()
    op.ctx.controller.interact.assert_called_once()


def test_green_button_without_a_unique_interact_prompt_is_not_a_counter():
    screen = operation(ScratchCardApp).last_screenshot
    image = cv2.imread(str(BASE / 'newsstand-near-buttons.png'))
    screen[920:1060, 1400:1630] = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    assert not xbox_interact_ready(screen[::2, ::2])
    screen[1023:1046, 1553:1576] = screen[1023:1046, 1443:1466]
    assert not xbox_interact_ready(screen)
    screen[1023:1046, 1553:1576] = 0
    screen[1023:1046, 1443:1466] = [0, 180, 30]
    assert not xbox_interact_ready(screen)


def test_rejected_interaction_retries_without_walking_twice():
    op = operation(ScratchCardApp)
    op.round_by_find_area = lambda *_: op.round_retry()
    op.ctx.controller.interact.side_effect = [False, None]
    assert op.move_and_interact().result == R.WAIT
    assert op.move_and_interact().result == R.RETRY
    assert op.move_and_interact().is_success
    assert op.ctx.controller.move_w.call_count == 1
    assert op.ctx.controller.interact.call_count == 2


def test_newsstand_opens_the_scratch_card_with_x():
    op, screen = frame('scratch-stuck')
    assert newsstand_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_x']


def test_reward_taken_elsewhere_is_confirmed_then_reported():
    op, screen = frame('scratch-open')
    assert newsstand_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    op, screen = frame('scratch-stuck', op)
    result = newsstand_step(op, screen)
    assert result.is_success and result.status == ALREADY_DONE
    assert pressed(op) == ['xbox_a']  # No second X: the page is left for 返回大世界.


def test_ignored_open_is_bounded():
    op, screen = frame('scratch-stuck')
    for _ in range(3):
        assert newsstand_step(op, screen).result == R.WAIT
    assert newsstand_step(op, screen).is_fail


def test_trigrams_divines_with_a_and_accepts_the_taken_reward():
    from src.navigation.signin import trigrams_step
    from zzz_od.application.trigrams_collection.trigrams_collection_app import TrigramsCollectionApp
    op, screen = frame('trigram-1', operation(TrigramsCollectionApp))
    op.claim_reward = False
    assert trigrams_step(op, screen).result == R.WAIT and pressed(op) == ['xbox_a']  # A 占卜
    op, screen = frame('trigram-2', op)
    assert trigrams_step(op, screen).result == R.WAIT and op.claim_reward  # A 确认
    op, screen = frame('trigram-1', op)
    assert trigrams_step(op, screen).is_success and pressed(op) == ['xbox_a', 'xbox_a']


def test_scratch_card_is_scratched_with_right_stick_strokes():
    op, screen = frame('scratch-page')
    assert scratch_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_rs_up', 'xbox_rs_right', 'xbox_rs_down', 'xbox_rs_left'] * 3
    # Scraped: the prizes show and only 「B 返回」 is left.
    op, screen = frame('scratch-what', op)
    assert scratch_step(op, screen).is_success


def test_partially_scraped_card_requires_another_pass_and_verified_completion():
    op, screen = frame('scratch-page')
    op._scratch_rounds = 1
    # 12/20 报刊亭：中央约 17% 仍是黑色涂层，底部同时有「刮一刮」和「返回」。
    screen[530:615, 810:1110] = 200
    screen[530:615, 935:985] = 0
    assert scratch_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_rs_left', 'xbox_rs_right', 'xbox_rs_up', 'xbox_rs_down'] * 3
    op._scratch_rounds = 4
    assert scratch_step(op, screen).is_fail
    op, screen = frame('scratch-stuck', op)
    assert scratch_step(op, screen).result == R.RETRY
    op, screen = frame('scratch-what', op)
    assert scratch_step(op, screen).is_success
    assert len(pressed(op)) == 12


def test_missing_scratch_text_does_not_turn_off_center_back_into_success():
    op, screen = frame('scratch-page')
    read = op.ctx.ocr_service.get_ocr_result_list
    op.ctx.ocr_service.get_ocr_result_list = lambda **kw: [r for r in read(**kw) if '刮一刮' not in r.data]
    assert scratch_step(op, screen).result == R.RETRY
    assert not pressed(op)


def test_scratch_waits_for_the_card_before_any_stroke():
    op, screen = frame('scratch-stuck')
    assert scratch_step(op, screen).result == R.RETRY and pressed(op) == []


def test_new_run_does_not_inherit_scratch_or_reward_state():
    op, screen = frame('scratch-stuck')
    op.run_record = None
    op.app_id = 'scratch_card'
    op.ctx.run_context = SimpleNamespace(is_app_need_notify=lambda _: False)
    op.ctx.dispatch_event = lambda *_: None
    op._scratch_rounds = 2
    op._scratch_opens = op._signin_confirms = 3
    op._scratch_dialogue = 6
    op._signin_taken = True
    op.handle_init()
    assert op._scratch_rounds == op._scratch_dialogue == op._signin_confirms == 0
    assert newsstand_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_x']


@pytest.mark.parametrize('missing', [None, 'wide_ocr', 'strokes', 'title', 'confirm', 'focus', 'ambiguous', 'off_center'])
def test_scratch_reward_hands_off_to_world_return_only_after_verified_strokes(missing):
    from test_world_recovery import recovery

    op, screen = frame('scratch-stuck')
    op._scratch_rounds = 0 if missing == 'strokes' else 2
    screen[:] = 0
    x = 1130 if missing == 'off_center' else 978
    if missing != 'focus':
        screen[699:760, x-150:x+125] = (145, 187, 0)
    labels = [('获得', 961, 423), ('8888', 960, 597), ('丁尼', 960, 626), ('确认', x, 728)]
    if missing == 'title':
        labels.pop(0)
    if missing == 'confirm':
        labels[-1] = ('前往', x, 728)
    if missing == 'ambiguous':
        labels.append(('确认', 825, 728))
    def read(image, rect, color_range=None, **_):
        results = []
        for text, cx, cy in labels:
            if not (rect.x1 <= cx < rect.x2 and rect.y1 <= cy < rect.y2):
                continue
            if missing == 'wide_ocr' and text == '确认' and color_range is None:
                text = '爱认'
            results.append(SimpleNamespace(data=text, center=Rect(cx, cy, cx, cy).center))
        return results

    op.ctx.ocr_service.get_ocr_result_list = read
    result = op.scratch()
    assert not pressed(op)
    if missing not in (None, 'wide_ocr'):
        assert result.result == R.RETRY
        return
    assert result.is_success
    back = recovery()
    back.ctx.ocr_service = op.ctx.ocr_service
    back.last_screenshot = screen
    assert back.check_screen_and_run().result == R.RETRY
    assert pressed(back) == ['xbox_a']
    back.check_and_update_current_screen.return_value = '大世界-普通'
    assert back.check_screen_and_run().is_success
    assert pressed(back) == ['xbox_a']


def test_back_button_prompt_ends_the_scrape_without_a_second_press(monkeypatch):
    """手柄提示为「B 返回」（无「刮一刮」）时按已刮开处理，不再无限等待。"""
    import numpy as np
    op = operation(ScratchCardApp)
    screen = np.full((1080, 1920, 3), 255, np.uint8)  # 涂层未刮开：不是黑屏
    op.round_by_find_area = lambda *args, **kwargs: SimpleNamespace(is_success=True)
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect=None, **_: [
        SimpleNamespace(data='B 返回', center=Rect(940, 745, 940, 745).center)])
    result = scratch_step(op, screen)
    assert result.is_success
