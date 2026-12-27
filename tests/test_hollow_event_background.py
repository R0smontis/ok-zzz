"""开场实机画面：A继续、黄色事件焦点、免费鸣徽优先级，不发送真实输入。"""
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.hollow_events import advance_dialogue, dialogue_transition, event_option, free_resonium, pending_option
from zzz_od.hollow_zero.event.choose_resonium import ChooseResonium
from zzz_od.hollow_zero.event.resonium_utils import choose_resonium_by_priority
from zzz_od.hollow_zero.game_data.hollow_zero_resonium import Resonium
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService
from test_bagel_entry_navigation import real_ocr  # noqa: F401
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/withered'
SERVICE = HallowZeroDataService()
SERVICE.reload()


def frame(name, op=None):
    op = op or operation(ChooseResonium)
    image = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [MatchResult(1, *r['rect'], data=r['text']) for r in payload['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        row for row in rows if rect.x1 <= row.center.x < rect.x2 and rect.y1 <= row.center.y < rect.y2])
    op.ctx.withered_domain = SimpleNamespace(data_service=SERVICE,
        challenge_config=SimpleNamespace(resonium_priority=['冻结', '闪避', '能量']))
    op.last_screenshot = image
    return op, image, rows


def pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def test_missing_hollow_data_never_creates_directories_named_like_files(monkeypatch, tmp_path):
    from onedragon.utils import os_utils
    monkeypatch.setattr(os_utils, '_work_dir', tmp_path)
    service = HallowZeroDataService()
    service.reload()
    assert not (tmp_path / 'assets/game_data/hollow_zero').exists()
    folder = tmp_path / 'assets/game_data/hollow_zero'
    folder.mkdir(parents=True)
    (folder / 'resonium.yml').write_text('- category: 契合\n  name: 充盈电鸣\n  level: N\n', encoding='utf-8')
    service.reload()
    assert service.match_resonium_by_ocr_full('[契合]充盈电鸣').category == '契合'


@pytest.mark.parametrize('title', ['[契合]充盈电鸣', '【契合】充盈电鸣', '契合 充盈电鸣'])
def test_resonium_delimiter_prevents_category_text_from_changing_the_match(title):
    service = HallowZeroDataService()
    service.resonium_cate_list = ['契合']
    exact = Resonium('契合', '充盈电鸣', 'N')
    service.cate_2_resonium = {'契合': [Resonium('契合', '合充盈电鸣', 'N'), exact]}
    assert service.match_resonium_by_ocr_full(title) is exact


@pytest.mark.parametrize('title', ['紧急撤离点', '事件应急撒离点'])
def test_emergency_exit_can_keep_the_team_with_either_event_title(title):
    event = SERVICE.get_normal_event_by_name(title)
    assert event.options[0].ocr_word == '不需要按下按钮'


def test_dialogue_advances_only_with_verified_right_paragraph_a():
    op, image, _ = frame('hollow-board-map-ready')
    assert advance_dialogue(op, image).result == R.RETRY and pressed(op) == []
    _, paragraph, _ = frame('hollow-opening-paragraph', op)
    assert advance_dialogue(op, paragraph).result == R.WAIT
    assert pressed(op) == ['xbox_a']


def test_unknown_highlighted_option_is_not_paragraph_continuation():
    op, image, _ = frame('hollow-researcher-menu')
    assert advance_dialogue(op, image).result == R.RETRY
    assert pressed(op) == []


def test_dialogue_return_to_board_or_supply_requires_previous_paragraph():
    op, screen, rows = frame('hollow-board-map-ready')
    assert dialogue_transition(op, screen) is None
    op._pad_dialogue_steps = 1
    assert dialogue_transition(op, screen).status == '已返回空洞棋盘'
    rows[:] = [r for r in rows if r.data == '背包']
    assert dialogue_transition(op, screen) is None
    rows.extend(MatchResult(1, x, 780, 130, 30, data=word) for x, word in
                zip((460, 880, 1270), ('回复生命值', '获得齿轮硬币', '降低压力值')))
    assert dialogue_transition(op, screen).status == '已进入补给选择'
    _, options, _ = frame('hollow-researcher-menu', op)
    assert dialogue_transition(op, options) is None
    assert pressed(op) == []


def test_door_dialogue_yields_clear_panel_to_corruption_handler_without_input():
    op, screen, _ = frame('hollow-single-blocked')
    assert dialogue_transition(op, screen) is None
    op._pad_dialogue_steps = 4
    assert dialogue_transition(op, screen).status == '已进入侵蚀清除'
    assert dialogue_transition(op, screen * 0) is None
    assert pressed(op) == []


@pytest.mark.parametrize('name', ['hollow-corruption-popup', 'hollow-corruption-popup-2'])
def test_door_dialogue_exits_on_corruption_notice_only_with_focused_confirm(name):
    op, screen, rows = frame(name)
    op._pad_dialogue_steps = 1
    assert dialogue_transition(op, screen).status == '已进入侵蚀提示'
    assert dialogue_transition(op, screen * 0) is None
    rows[:] = [r for r in rows if '受到侵蚀' not in r.data]
    assert dialogue_transition(op, screen) is None
    assert pressed(op) == []


def test_researcher_yields_resonium_confirmation_without_pressing_dialogue_button():
    op, screen, rows = frame('hollow-loot-confirm')
    op._pad_dialogue_steps = 7
    assert dialogue_transition(op, screen).status == '已进入鸣徽确认'
    assert dialogue_transition(op, screen * 0) is None
    rows[:] = [r for r in rows if not r.data.startswith('[')]
    assert dialogue_transition(op, screen) is None
    assert pressed(op) == []


def test_safe_carriage_dialogue_hands_catalyst_cards_back_without_extra_press():
    op, screen, rows = frame('hollow-board-initial')
    header = next(r for r in rows if r.data.startswith('请选'))
    header.data = '请选择要催化的鸣徽'
    assert dialogue_transition(op, screen) is None
    op._pad_dialogue_steps = 1
    assert dialogue_transition(op, screen).status == '已进入鸣徽选择'
    header.data = '请选择助战邦布'
    assert dialogue_transition(op, screen) is None
    header.data = '请选择要催化的鸣徽'
    rows[:] = [r for r in rows if r.data != '选择']
    assert dialogue_transition(op, screen) is None
    assert pressed(op) == []


def test_configured_event_option_uses_unique_focus_and_waits_for_real_result():
    op, image, rows = frame('hollow-researcher-menu')
    wanted = next(row for row in rows if row.data == '接受他的好意')
    assert event_option(op, image, wanted.data, wanted.rect).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert pending_option(op, image).result == R.WAIT
    _, next_image, _ = frame('hollow-opening-reward', op)
    assert pending_option(op, next_image).result == R.WAIT
    assert pending_option(op, next_image).is_success
    assert pressed(op) == ['xbox_a']


@pytest.mark.parametrize('option', ['进入守门人决斗', '进入危险目标决斗'])
def test_duel_loading_requires_two_new_text_frames_after_black_screen(option):
    op, image, rows = frame('hollow-researcher-menu')
    wanted = next(row for row in rows if row.data == '接受他的好意')
    assert event_option(op, image, option, wanted.rect).result == R.WAIT
    rows.clear()
    for _ in range(14):
        assert pending_option(op, image).result == R.WAIT
    _, next_image, _ = frame('hollow-opening-reward', op)
    assert pending_option(op, next_image).result == R.WAIT
    assert pending_option(op, next_image).status == option
    assert pressed(op) == ['xbox_a']


def test_visible_duel_option_still_fails_without_another_press():
    op, image, rows = frame('hollow-researcher-menu')
    wanted = next(row for row in rows if row.data == '接受他的好意')
    assert event_option(op, image, '进入守门人决斗', wanted.rect).result == R.WAIT
    for _ in range(7):
        assert pending_option(op, image).result == R.WAIT
    assert pending_option(op, image).is_fail
    assert pressed(op) == ['xbox_a']


def test_nonfocused_event_option_moves_without_confirming():
    op, image, rows = frame('hollow-researcher-menu')
    wanted = next(row for row in rows if row.data == '拒绝他的好意')
    assert event_option(op, image, wanted.data, wanted.rect).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_down']


def test_free_card_selection_follows_category_priority_then_verifies_change():
    op, image, _ = frame('hollow-board-initial')
    assert free_resonium(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']  # 顽强 → 冻结
    _, image, _ = frame('hollow-freeze-focus', op)
    assert free_resonium(op, image).result == R.WAIT
    assert pressed(op)[-1] == 'xbox_a'
    _, image, _ = frame('hollow-researcher-menu', op)
    assert free_resonium(op, image).result == R.WAIT
    assert free_resonium(op, image).is_success
    assert op._pad_resonium_pending is None


def test_corruption_locked_cards_are_not_candidates():
    op, image, _ = frame('hollow-gift-choice')
    assert free_resonium(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_a']  # Only 冻结 冰屑枪 is available and focused.


def test_named_priority_matches_name_after_category_and_includes_ss():
    items = [Resonium('诡术', '其它', 'SS'), Resonium('诡术', '华丽手杖', 'SS'),
             Resonium('冻结', '冰屑枪', 'A')]
    assert choose_resonium_by_priority(items, ['诡术 华丽手杖']) == [1, 0, 2]
    assert choose_resonium_by_priority(items, ['诡术 华丽手杖'], only_priority=True) == [1]


def test_clear_corruption_sends_a_once_and_requires_actual_panel_close():
    from src.navigation.hollow_events import remove_corruption
    op, image, _ = frame('hollow-single-blocked')
    op.round_by_find_area = lambda *args: op.round_success('背包')
    assert remove_corruption(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert remove_corruption(op, image).result == R.WAIT
    _, image, _ = frame('hollow-clear-accepted', op)
    assert remove_corruption(op, image).result == R.WAIT
    assert remove_corruption(op, image).is_success
    assert pressed(op) == ['xbox_a']


def test_ignored_clear_never_reports_success_or_repeats_the_click():
    from src.navigation.hollow_events import remove_corruption
    op, image, _ = frame('hollow-single-blocked')
    assert remove_corruption(op, image).result == R.WAIT
    for _ in range(5):
        assert remove_corruption(op, image).result == R.WAIT
    assert remove_corruption(op, image).is_fail
    assert pressed(op) == ['xbox_a']
    op.ctx.controller.click.assert_not_called()


def test_non_resonium_cards_fall_back_to_the_focused_card_and_verify_change():
    from src.navigation.hollow_events import default_card
    op, image, _ = frame('hollow-assist-bangboo')
    assert free_resonium(op, image).result == R.RETRY and pressed(op) == []
    assert default_card(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert default_card(op, image).result == R.WAIT
    _, image, _ = frame('hollow-resumed-board', op)
    assert default_card(op, image).result == R.WAIT
    assert default_card(op, image).is_success
    assert pressed(op) == ['xbox_a']


def test_assist_bangboo_is_recognized_before_resonium_retries():
    op, image, rows = frame('hollow-assist-bangboo')
    op.ctx.controller.background_mode = True
    header = next(r for r in rows if r.data == '请选择助战邦布')
    header.data = '选择'
    assert op.choose_one().result == R.RETRY and pressed(op) == []
    header.data = '请选择助战邦布'
    assert op.choose_one().result == R.WAIT
    assert op.choose_one().result == R.WAIT
    _, op.last_screenshot, _ = frame('hollow-resumed-board', op)
    assert op.choose_one().result == R.WAIT
    assert op.choose_one().is_success
    assert pressed(op) == ['xbox_a']


def test_fallback_needs_cards_and_a_prompt():
    from src.navigation.hollow_events import default_card
    op, image, _ = frame('hollow-resumed-board')
    assert default_card(op, image).result == R.RETRY and pressed(op) == []


def test_swift_supply_moves_to_stress_button_then_confirms_once():
    from src.navigation.hollow_events import bottom_button
    op, image, _ = frame('hollow-swift-supply')
    assert bottom_button(op, image, ['降低压力值']).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']  # 回复生命值 is focused
    op2, image, _ = frame('hollow-swift-supply')
    assert bottom_button(op2, image, ['回复生命值']).result == R.WAIT
    assert pressed(op2) == ['xbox_a']
    assert bottom_button(op2, image, ['回复生命值']).result == R.WAIT
    _, image, _ = frame('hollow-resumed-board', op2)
    assert bottom_button(op2, image, ['回复生命值']).result == R.WAIT
    assert bottom_button(op2, image, ['回复生命值']).status == '回复生命值'
    assert pressed(op2) == ['xbox_a']


def test_bottom_button_ignored_confirm_fails_without_repeating():
    from src.navigation.hollow_events import bottom_button
    op, image, _ = frame('hollow-swift-supply')
    bottom_button(op, image, ['回复生命值'])
    results = [bottom_button(op, image, ['回复生命值']) for _ in range(8)]
    assert results[-1].is_fail and pressed(op) == ['xbox_a', 'xbox_a']


def test_swift_supply_handler_uses_pad_in_background():
    from zzz_od.hollow_zero.event.swift_supply import SwiftSupply
    op, image, _ = frame('hollow-swift-supply', operation(SwiftSupply))
    op.ctx.controller.background_mode = True
    assert op.choose_one().result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']
    op.ctx.controller.click.assert_not_called()


def test_drop_picks_least_wanted_card():
    from src.navigation.hollow_events import resonium_card
    op, image, _ = frame('hollow-board-initial')  # 顽强 focused; priority 冻结 > 闪避 > 能量
    assert resonium_card(op, image, '选择', lowest=True).result == R.WAIT
    # lowest of the visible cards is 顽强 (not in priority) — already focused, so A
    assert pressed(op) == ['xbox_a']


def test_option_reports_the_matched_word():
    from src.navigation.hollow_events import pad_option
    op, image, _ = frame('hollow-researcher-menu')
    assert pad_option(op, image, ['接受他的好意', '拒绝他的好意']).result == R.WAIT
    assert pressed(op) == ['xbox_a']  # 接受他的好意 is the focused option
    assert op._pad_event_pending['status'] == '接受他的好意'
    op2, image, _ = frame('hollow-researcher-menu')
    assert pad_option(op2, image, ['拒绝他的好意', '接受他的好意']).result == R.WAIT
    assert pressed(op2) == ['xbox_dpad_down']


def test_challenge_result_is_confirmed_with_a_and_verified_closed():
    from src.navigation.hollow_events import result_confirm
    op, image, _ = frame('hollow-challenge-result')
    assert result_confirm(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert result_confirm(op, image).result == R.WAIT
    _, image, _ = frame('hollow-resumed-board', op)
    assert result_confirm(op, image).result == R.WAIT
    assert result_confirm(op, image).is_success
    assert pressed(op) == ['xbox_a']


def test_challenge_result_ignored_press_gets_one_spaced_retry_then_fails():
    from src.navigation.hollow_events import result_confirm
    op, image, _ = frame('hollow-challenge-result')
    result_confirm(op, image)
    results = [result_confirm(op, image) for _ in range(8)]
    assert results[-1].is_fail
    assert pressed(op) == ['xbox_a'] * 2


def test_result_confirm_needs_the_result_screen():
    from src.navigation.hollow_events import result_confirm
    op, image, _ = frame('hollow-swift-supply')
    assert result_confirm(op, image).result == R.RETRY and pressed(op) == []


def test_period_limit_followed_by_result_advances_floor_without_third_confirm(real_ocr, monkeypatch):
    from unittest.mock import Mock
    from zzz_od.hollow_zero.hollow_battle import HollowBattle
    monkeypatch.setattr('zzz_od.hollow_zero.hollow_battle.time.sleep', lambda *_: None)
    op = operation(HollowBattle)
    op.run_record = Mock()
    op.screenshot = lambda: op.last_screenshot
    op.last_screenshot[469:686, 375:1545] = cv2.cvtColor(
        cv2.imread(str(BASE / 'period-limit.png')), cv2.COLOR_BGR2RGB)
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    assert op.period_reward_full().result == R.WAIT
    assert pressed(op) == ['xbox_a'] and op.run_record.period_reward_complete is True
    frame('hollow-challenge-result', op)
    assert op.period_reward_full().result == R.WAIT
    assert pressed(op) == ['xbox_a', 'xbox_a']
    frame('hollow-resumed-board', op)
    assert op.period_reward_full().result == R.WAIT
    closed = op.period_reward_full()
    assert closed.is_success
    _, nodes, edges = op._analyse_node_annotations()
    op._node_map = {node.cn: node for node in nodes}
    op._current_node = op._node_map['结算周期上限']
    op._node_edges_map = {'结算周期上限': [e for e in edges if e.node_from.cn == '结算周期上限']}
    assert op._get_next_node(closed).cn == '更新楼层信息'
    assert op._get_next_node(op.round_success('确定')).cn == '战斗结果-确定'
    assert pressed(op) == ['xbox_a', 'xbox_a']


def test_unrelated_centered_dialog_is_not_the_period_limit():
    from src.navigation.hollow_events import result_confirm
    op = operation(ChooseResonium)
    rows = [MatchResult(1, 920, 600, 70, 40, data='确认')]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda **kw: rows)
    assert result_confirm(op, op.last_screenshot).result == R.RETRY
    assert not pressed(op)


def test_blocked_result_input_does_not_count_as_confirmation():
    from src.navigation.hollow_events import result_confirm
    op, image, _ = frame('hollow-challenge-result')
    op.ctx.controller.btn_press.return_value = False
    assert result_confirm(op, image).result == R.RETRY
    assert getattr(op, '_pad_result_pending', None) is None


def test_prompt_label_alone_locates_the_focused_card_when_ocr_drops_the_glyph():
    op, image, rows = frame('hollow-gate-resonium')
    kept = [r for r in rows if r.data not in ('A', 'Ａ')]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        row for row in kept if rect.x1 <= row.center.x < rect.x2 and rect.y1 <= row.center.y < rect.y2])
    assert free_resonium(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_a']  # 冻结 is first in priority and focused on the left


@pytest.mark.parametrize('method', ['choose_one', 'choose_default'])
def test_obtain_popup_matched_as_choice_confirms_its_focused_button(method):
    op, image, _ = frame('hollow-obtain-popup')
    op.ctx.controller.background_mode = True
    choose = getattr(op, method)
    assert choose().result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert choose().result == R.WAIT
    _, op.last_screenshot, _ = frame('hollow-resumed-board', op)
    assert choose().result == R.WAIT
    assert choose().is_success
    assert pressed(op) == ['xbox_a']


@pytest.mark.parametrize('focused', [True, False])
def test_plugin_reward_with_selection_footer_does_not_retry_as_resonium(focused):
    op, image, rows = frame('hollow-obtain-popup')
    op.ctx.controller.background_mode = True
    for row in rows:
        if row.data == '获得':
            row.data = '获得邦布插件'
        elif row.data == '确认':
            row.data = '确定'
    if not focused:
        image[640:840] = 0
    op._pad_dialogue_steps = 1
    transition = dialogue_transition(op, image)
    if focused:
        assert transition.status == '已进入奖励确认'
    else:
        assert transition is None
    assert not pressed(op)
    result = op.choose_one()
    if not focused:
        assert result.result == R.RETRY and not pressed(op)
        return
    assert result.result == R.WAIT and '确定' in result.status
    assert op.choose_one().result == R.WAIT
    _, op.last_screenshot, _ = frame('hollow-resumed-board', op)
    assert op.choose_one().result == R.WAIT and op.choose_one().is_success
    assert pressed(op) == ['xbox_a']


def test_runner_confirms_a_focused_popup_instead_of_blind_blank_click():
    from zzz_od.hollow_zero.hollow_runner import HollowRunner
    op, image, _ = frame('hollow-corruption-popup', operation(HollowRunner))
    op.ctx.controller.background_mode = True
    assert op._tap_blank().result == R.WAIT
    assert pressed(op) == ['xbox_a']
    op.ctx.controller.click.assert_not_called()
    op2, image, _ = frame('hollow-resumed-board', operation(HollowRunner))
    op2.ctx.controller.background_mode = True
    assert op2._tap_blank() is None and pressed(op2) == []


@pytest.mark.parametrize('following', ['hollow-opening-reward', 'hollow-board-initial'])
def test_runner_settles_confirm_before_dispatching_cards_and_allows_next_same_label_popup(following):
    from zzz_od.hollow_zero.hollow_runner import HollowRunner
    op, _, _ = frame('hollow-corruption-popup', operation(HollowRunner))
    assert op._tap_blank().result == R.WAIT
    for _ in range(4):
        assert op.check_screen().result == R.WAIT
    assert pressed(op) == ['xbox_a', 'xbox_a']
    frame(following, op)
    for _ in range(2):
        assert op.check_screen().result == R.WAIT
    assert op._pad_button_pending is None
    frame('hollow-corruption-popup-2', op)
    assert op._tap_blank().result == R.WAIT
    assert pressed(op) == ['xbox_a', 'xbox_a', 'xbox_a']
    assert op._pad_button_pending['waits'] == 0


def test_runner_does_not_retry_confirm_if_focus_disappeared():
    from zzz_od.hollow_zero.hollow_runner import HollowRunner
    op, image, _ = frame('hollow-corruption-popup', operation(HollowRunner))
    op._tap_blank()
    op.last_screenshot = image * 0
    for _ in range(4):
        assert op.check_screen().result == R.WAIT
    assert pressed(op) == ['xbox_a']


def test_exit_menu_opens_with_start_then_abandons_with_y():
    from src.navigation.hollow_events import exit_abandon, exit_open_menu
    op, image, _ = frame('hollow-resumed-board')
    assert exit_open_menu(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_start']
    _, image, _ = frame('hollow-exit-menu', op)
    assert exit_open_menu(op, image).is_success
    assert exit_abandon(op, image).result == R.WAIT
    assert pressed(op) == ['xbox_start', 'xbox_y']


def test_exit_confirm_needs_a_dialog():
    from src.navigation.hollow_events import exit_confirm
    op, image, _ = frame('hollow-exit-menu')
    assert exit_confirm(op, image).result == R.RETRY and pressed(op) == []


def test_loot_confirm_button_below_the_card_is_confirmed():
    from zzz_od.hollow_zero.event.confirm_resonium import ConfirmResonium
    op, image, _ = frame('hollow-loot-confirm', operation(ConfirmResonium))
    op.ctx.controller.background_mode = True
    assert op.choose_one().result == R.WAIT
    assert pressed(op) == ['xbox_a']


def test_grey_disabled_option_is_not_a_candidate():
    from src.navigation.hollow_events import option_enabled
    _, image, rows = frame('hollow-door-disabled-option')
    by = {r.data: r.rect for r in rows}
    assert not option_enabled(image, by['接受检疫扫描'])
    assert option_enabled(image, by['强行闯入通道'])
    assert option_enabled(image, by['暂时离开'])  # focused
    assert option_enabled(image, by['异化检疫门'])


def test_top_focused_option_of_four_is_found_and_greyed_ones_skipped():
    from src.navigation.hollow_events import _event_focus, option_enabled
    _, image, rows = frame('hollow-four-options')
    focus = _event_focus(image)
    assert focus is not None and focus.y1 < 440 < focus.y2
    by = {r.data: r.rect for r in rows}
    first = next(rect for text, rect in by.items() if '1号' in text)
    second = next(rect for text, rect in by.items() if '2号' in text)
    assert option_enabled(image, first) and not option_enabled(image, second)


def test_shop_menu_trade_option_is_focused_and_confirmed_with_a():
    from src.navigation.hollow_events import pad_option
    op, image, _ = frame('hollow-shop-menu')
    assert pad_option(op, image, ['鸣徽交易', '特价折扣']).result == R.WAIT
    assert pressed(op) == ['xbox_a']


def test_shop_list_reads_items_prices_coins_and_focus():
    from src.navigation.hollow_events import shop_coins, shop_focus_y, shop_items
    op, image, _ = frame('hollow-shop-list')
    items = shop_items(op, image)
    names = [(item.category, item.name) if item else None for _, item, _ in items]
    assert ('能量', '白仔益生菌') in names and all(n is not None for n in names)  # 急救箱 is 求救箱 in the game data
    assert [price for _, _, price in items] == [600, 1000, 2000]
    assert shop_coins(op, image) == 2403
    assert abs(shop_focus_y(op, image) - 277) < 20


def test_shop_moves_to_the_priority_item_without_buying():
    from src.navigation.hollow_events import shop_choose
    op, image, _ = frame('hollow-shop-list')
    assert shop_choose(op, image, ['顽强'], True).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_down']
    op2, image, _ = frame('hollow-shop-list')
    assert shop_choose(op2, image, ['能量'], True).is_success and pressed(op2) == []


def test_shop_skips_unwanted_items():
    from src.navigation.hollow_events import shop_choose
    op, image, _ = frame('hollow-shop-list')
    assert shop_choose(op, image, ['冻结'], True).status == '不购买' and pressed(op) == []


def test_shop_ignores_bracketed_skill_description_and_sold_price():
    from src.navigation.hollow_events import shop_choose, shop_focus_y, shop_items
    op, image, rows = frame('hollow-shop-list')
    rows.append(MatchResult(1, 1354, 320, 379, 28, data='[强化特殊技]造成的失衡值提升10%'))
    assert len(shop_items(op, image)) == 3
    assert abs(shop_focus_y(op, image) - 277) < 20
    image[369:399, 1236:1282] = 204
    assert shop_items(op, image)[0][2] is None
    assert shop_choose(op, image, ['能量'], True).status == '不购买'
    assert pressed(op) == []


def test_shop_free_offer_uses_gold_zero_and_rechecks_price_before_buying():
    from src.navigation.hollow_events import shop_buy, shop_choose
    op, image, rows = frame('hollow-shop-list')
    price = next(r for r in rows if r.data == '600')
    rows.append(MatchResult(1, 1290, 370, 46, 24, data='600'))
    image[370:394, 1290:1336] = 170
    price.data = '0'
    assert shop_choose(op, image, ['能量'], True).is_success
    assert op._pad_shop_target[1] == 0
    price.data = '600'
    assert shop_buy(op, image).is_fail
    assert pressed(op) == []


def test_shop_buy_presses_a_once_and_needs_a_visible_change():
    from src.navigation.hollow_events import shop_buy
    op, image, _ = frame('hollow-shop-list')
    assert shop_buy(op, image).result == R.WAIT
    results = [shop_buy(op, image) for _ in range(6)]
    assert results[-1].is_fail and pressed(op) == ['xbox_a']


def test_shop_leave_backs_out_until_the_board():
    from src.navigation.hollow_events import shop_leave
    op, image, _ = frame('hollow-shop-list')
    assert shop_leave(op, image).result == R.WAIT and pressed(op) == ['xbox_b']
    _, image, _ = frame('hollow-shop-menu', op)
    assert shop_leave(op, image).result == R.WAIT and pressed(op) == ['xbox_b', 'xbox_b']
    _, image, _ = frame('hollow-resumed-board', op)
    assert shop_leave(op, image).is_success


def test_shop_focus_comes_from_the_card_outline_without_the_a_glyph():
    from src.navigation.hollow_events import shop_focus_y
    op, image, rows = frame('hollow-shop-list-2')
    kept = [r for r in rows if r.data not in ('A', 'Ａ')]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in kept if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    assert abs(shop_focus_y(op, image) - 277) < 20


@pytest.mark.parametrize('missing', ['coins', 'price'])
def test_shop_never_buys_with_an_unverified_budget(missing):
    from src.navigation.hollow_events import shop_buy, shop_choose
    op, image, rows = frame('hollow-shop-list')
    kept = [r for r in rows if not (r.data == '2403' if missing == 'coins' else r.data == '600')]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in kept if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    assert shop_buy(op, image).result == R.RETRY
    assert pressed(op) == []
    if missing == 'coins':
        assert shop_choose(op, image, ['能量'], True).result == R.RETRY
