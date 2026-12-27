"""随便观 controller flows on real frames: every press follows a verified page and focus."""
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.suibian import (SuibianPadFlow, adventure_locations, adventure_step, arrival_step,
                                    auto_manage_step, duration_tiles, entry_tile_focused, is_entry,
                                    card_focused, craft_step, manage_page, neighbourhood_focused, sales_step, slot_focused,
                                    yum_cha_step)
from src.navigation.suibian_shops import shop_step
from zzz_od.application.suibian_temple.suibian_temple_config import CraftBudget
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/suibian'


def shop_fixture(shop, rows):
    op = operation(SuibianPadFlow)
    op.shop, op.shop_opened, op.bought, op.skipped = shop, True, 0, set()
    op.config = SimpleNamespace(boo_box_adventure_price='S4', boo_box_craft_price='S4', boo_box_sell_price='S4')
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        SimpleNamespace(data=t, center=SimpleNamespace(x=x, y=y)) for t, x, y in rows
        if rect.x1 <= x < rect.x2 and rect.y1 <= y < rect.y2])
    return op


@pytest.mark.parametrize('item,quantity,cost,ok', [
    ('邦布能源插件', 157, 78500, True), ('货架', 157, 78500, False),
    ('邦布能源插件', 157, 78000, False), ('邦布能源插件', 158, 79000, False),
    ('邦布能源插件', 1, 500, False),
])
def test_good_goods_checks_item_quantity_and_total_before_confirm(item, quantity, cost, ok):
    labels = ['兌換确认', f'{item}×1', f'兌换数量×{quantity}', '日剩余×299', f'78721/{cost}', '确认']
    op = shop_fixture('好物铺', [(label, 960, 520) for label in labels[:-1]] + [('确认', 1134, 762)])
    op.last_screenshot[751:772, 1015:1023] = (12, 178, 45)
    op.config.good_goods_quantity_limit = 300
    op.quote = op.adjusted = True
    shop_step(op, op.last_screenshot)
    assert pressed(op) == []
    shop_step(op, op.last_screenshot)
    assert pressed(op) == (['xbox_a'] if ok else [])
    if ok:
        shop_step(op, op.last_screenshot)
        assert pressed(op) == ['xbox_a']


def boo_fixture(price='30000'):
    rows = [('聘用', 1622, 916), ('刷新18/20', 1347, 915), ('200', 1346, 859), (price, 1624, 858),
            ('[售卖]元宝', 809, 163), ('OFF', 1780, 160), ('00108625', 1639, 51)]
    for i, value in enumerate(('1500', '1500', price, '1500', '2000', '1500')):
        rows.append((value, 1264+(i%3)*218, 459+(i//3)*265))
    op = shop_fixture('邦巢', rows)
    for x in (1688-101, 1688+101):
        op.last_screenshot[285:425, x-2:x+3] = (220, 210, 0)
    return op


@pytest.mark.parametrize('limit,allowed', [('S4', True), ('S2', False), ('NONE', False)])
def test_boo_box_checks_focused_type_and_hiring_threshold(limit, allowed):
    op = boo_fixture()
    op.config.boo_box_sell_price = limit
    shop_step(op, op.last_screenshot)
    if allowed:
        assert pressed(op) == []
        shop_step(op, op.last_screenshot)
    assert pressed(op) == (['xbox_a'] if allowed else [])


def test_boo_box_no_repeat_refresh_until_counter_decreases():
    op = boo_fixture('1500')
    op.config.boo_box_refresh_limit = 1
    for _ in range(4):
        shop_step(op, op.last_screenshot)
    assert pressed(op) == ['xbox_rb']


def test_boo_box_does_not_refresh_when_all_types_disabled():
    op = boo_fixture('1500')
    op.config.boo_box_adventure_price = op.config.boo_box_sell_price = op.config.boo_box_craft_price = 'NONE'
    shop_step(op, op.last_screenshot)
    assert pressed(op) == ['xbox_b']


def frame(name, op=None, **state):
    op = op or operation(SuibianPadFlow)
    op.__dict__.update(state)
    screen = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], center=Rect(r['rect'][0], r['rect'][1], r['rect'][0] + r['rect'][2],
                                                        r['rect'][1] + r['rect'][3]).center)
            for r in payload['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    return op, screen, rows


def pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def settled(op, screen):
    """A detail panel is acted on once two frames agree."""
    assert adventure_step(op, screen).result == R.WAIT
    return adventure_step(op, screen)


def adventure_op(**state):
    return dict(claim=True, dispatch=True, duration='20小时', **state)


def test_real_entry_page_and_focused_tile():
    op, screen, rows = frame('entry')
    assert is_entry(rows)
    focused = [r.data for r in rows if r.data in ('经营', '游历') and entry_tile_focused(screen, r)]
    assert len(focused) == 1
    op, screen, rows = frame('adventure-map')
    assert not is_entry(rows)


def test_entry_opens_adventure_through_verified_focus():
    op, screen, rows = frame('entry', **adventure_op())
    focused = next(r.data for r in rows if r.data in ('经营', '游历') and entry_tile_focused(screen, r))
    assert adventure_step(op, screen).result == R.WAIT
    assert pressed(op) == (['xbox_a'] if focused == '游历' else ['xbox_dpad_right'])


def test_interrupted_entry_rechecks_focus_before_last_attempt():
    op, screen, _ = frame('entry', **adventure_op(_entry_presses=3))
    op.ctx.controller.btn_press.return_value = False
    assert adventure_step(op, screen).result == R.RETRY
    assert op._entry_presses == 3
    op.ctx.controller.btn_press.return_value = True
    assert adventure_step(op, screen).result == R.WAIT
    assert op._entry_presses == 4
    assert adventure_step(op, screen).result == R.FAIL


def test_real_map_reads_unlocked_and_focused_locations():
    op, screen, rows = frame('adventure-map')
    locations = adventure_locations(screen, rows)
    assert [name for name, _, unlocked, _ in locations if unlocked] == ['制造区1']
    assert [name for name, _, _, focused in locations if focused] == ['制造区1']
    op, screen, rows = frame('adventure-map-locked-focus')
    assert [name for name, _, _, focused in adventure_locations(screen, rows) if focused] == ['制造区2']
    op, screen, rows = frame('adventure-map-traditional-label')  # OCR: 製造区1
    assert [(name, focused) for name, _, unlocked, focused in adventure_locations(screen, rows) if unlocked] == [
        ('制造区1', True)]


def test_focused_unlocked_location_is_opened_and_others_steer_back():
    op, screen, _ = frame('adventure-map', **adventure_op())
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_a'] and op._current == '制造区1'
    op, screen, rows = frame('adventure-map-locked-focus', **adventure_op())
    next(r for r in rows if '游历小队' in r.data).data = '游历小队：0/1'
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_dpad_left'] and getattr(op, '_current', None) is None


def test_claim_then_confirm_then_dispatch_with_longest_unlocked_time():
    op, screen, _ = frame('adventure-claimable', **adventure_op(_current='制造区1'))
    settled(op, screen)
    assert pressed(op) == ['xbox_start']
    op, screen, _ = frame('adventure-claim-result', op)
    adventure_step(op, screen)
    op, screen, _ = frame('adventure-dispatchable', op)
    settled(op, screen)  # opens 游历时间选择
    op, screen, _ = frame('duration-3min-focused', op)
    adventure_step(op, screen)  # 20小时 is locked: move to 15分钟
    op, screen, _ = frame('duration-15min-focused', op)
    adventure_step(op, screen)
    assert op._duration_chosen == '15分钟'
    op, screen, _ = frame('adventure-duration-chosen', op)
    settled(op, screen)  # 自动选择邦布
    settled(op, screen)  # 派遣
    op, screen, _ = frame('adventure-dispatched', op)
    settled(op, screen)  # 提前收获 is never pressed; close the panel
    assert pressed(op) == ['xbox_start', 'xbox_a', 'xbox_a', 'xbox_dpad_right', 'xbox_a', 'xbox_y',
                           'xbox_start', 'xbox_b']
    assert op._done == {'制造区1'} and op._results == ['制造区1收获', '制造区1派遣']


def test_running_trip_is_left_alone_and_finished_map_returns_to_entry():
    op, screen, _ = frame('adventure-dispatched', **adventure_op(_current='制造区1'))
    settled(op, screen)
    assert pressed(op) == ['xbox_b'] and op._done == {'制造区1'}
    op, screen, _ = frame('adventure-map', op)
    assert adventure_step(op, screen).result == R.WAIT  # decided on a second frame only
    assert pressed(op) == ['xbox_b'] and not getattr(op, '_left_map', False)
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_b', 'xbox_b'] and op._left_map
    op, screen, _ = frame('entry', op)
    assert adventure_step(op, screen).is_success


@pytest.mark.parametrize('claim,dispatch,expected', [(False, True, ['xbox_b']), (True, False, ['xbox_start'])])
def test_claim_and_dispatch_switches_are_respected(claim, dispatch, expected):
    op, screen, _ = frame('adventure-claimable', claim=claim, dispatch=dispatch, duration='20小时', _current='制造区1')
    settled(op, screen)
    assert pressed(op) == expected
    op, screen, _ = frame('adventure-dispatchable', claim=claim, dispatch=False, duration='20小时', _current='制造区1')
    settled(op, screen)
    assert pressed(op)[-1] == 'xbox_b'


def test_panel_is_not_acted_on_while_its_reading_changes():
    op, screen, _ = frame('adventure-dispatchable', **adventure_op(_current='制造区1'))
    assert adventure_step(op, screen).result == R.WAIT
    op, screen, _ = frame('adventure-claimable', op)  # the button changed: wait again
    assert adventure_step(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_start']


def test_interrupted_map_inputs_do_not_commit_unseen_focus_or_location():
    op, screen, _ = frame('adventure-map', **adventure_op())
    hidden = screen.copy()
    hidden[300:520, 100:600] //= 4
    op.ctx.controller.btn_press.return_value = False
    assert adventure_step(op, hidden).result == R.RETRY
    assert not op._focus_directions
    assert adventure_step(op, screen).result == R.RETRY
    assert getattr(op, '_current', None) is None
    op.ctx.controller.btn_press.return_value = True
    assert adventure_step(op, hidden).result == R.WAIT
    assert op._focus_directions == {'dpad_up'}
    assert adventure_step(op, screen).result == R.WAIT
    assert op._current == '制造区1'


def test_blocked_direction_does_not_use_last_map_move():
    op, screen, rows = frame('adventure-map-locked-focus', **adventure_op(_map_moves=7))
    next(r for r in rows if '游历小队' in r.data).data = '游历小队：0/1'
    op.ctx.controller.btn_press.return_value = False
    assert adventure_step(op, screen).result == R.RETRY
    assert op._map_moves == 7 and not op._done
    op.ctx.controller.btn_press.return_value = True
    assert adventure_step(op, screen).result == R.WAIT
    assert op._map_moves == 8
    assert adventure_step(op, screen).result == R.FAIL
    assert pressed(op) == ['xbox_dpad_left', 'xbox_dpad_left']


@pytest.mark.parametrize('closed', [True, False])
def test_interrupted_detail_close_rechecks_the_map_or_only_retries_back(closed):
    op, screen, _ = frame('adventure-dispatched', claim=False, dispatch=True, duration='3分钟',
                          _current='制造区1', _dispatched={'制造区1'}, _map_moves=6)
    op.ctx.controller.btn_press.return_value = False
    assert settled(op, screen).result == R.RETRY
    assert not op._done and not op._results and op._map_moves == 6
    op.ctx.controller.btn_press.return_value = True
    if closed:
        op, screen, rows = frame('adventure-map', op)
        next(r for r in rows if '游历小队' in r.data).data = '游历小队：4/4'
        assert adventure_step(op, screen).result == R.WAIT
        assert not op._done and not op._results
        assert adventure_step(op, screen).result == R.WAIT
        assert pressed(op) == ['xbox_b']
    else:
        assert settled(op, screen).result == R.WAIT
        assert pressed(op) == ['xbox_b', 'xbox_b']
    assert op._done == {'制造区1'} and op._map_moves == 0
    assert op._results == ['制造区1派遣']


def test_interrupted_claim_does_not_use_start_on_early_return_button():
    op, screen, _ = frame('adventure-claimable', **adventure_op(_current='制造区1'))
    op.ctx.controller.btn_press.return_value = False
    assert settled(op, screen).result == R.RETRY
    assert getattr(op, '_claims', 0) == 0
    op.ctx.controller.btn_press.return_value = True
    op, screen, _ = frame('adventure-dispatched', op)
    assert settled(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_start', 'xbox_b']


def test_interrupted_exit_rechecks_both_map_frames_before_back():
    op, screen, _ = squad_map('0/4', claim=True, dispatch=False)
    op.ctx.controller.btn_press.return_value = False
    assert adventure_step(op, screen).result == R.WAIT
    assert adventure_step(op, screen).result == R.RETRY
    assert not getattr(op, '_left_map', False)
    op.ctx.controller.btn_press.return_value = True
    assert adventure_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_b']
    assert adventure_step(op, screen).result == R.WAIT
    assert op._left_map and pressed(op) == ['xbox_b', 'xbox_b']


def test_interrupted_shop_and_coin_pickup_keep_state_until_delivered():
    op, screen, _ = frame('neighbourhood')
    op.ctx.controller.btn_press.return_value = False
    assert yum_cha_step(op, screen).result == R.RETRY
    assert not getattr(op, 'shop_opened', False)
    op.ctx.controller.btn_press.return_value = True
    assert yum_cha_step(op, screen).result == R.WAIT
    assert op.shop_opened
    op, screen, _ = frame('sales-selling')
    op.ctx.controller.btn_press.return_value = False
    assert sales_step(op, screen).result == R.RETRY
    assert not getattr(op, '_pickup_before', None)
    op.ctx.controller.btn_press.return_value = True
    assert sales_step(op, screen).result == R.WAIT
    assert op._pickup_before == (0, 15) and not getattr(op, '_picked', False)


def test_hidden_map_focus_is_revealed_once_then_required():
    op, screen, _ = frame('adventure-map', **adventure_op())
    screen[300:520, 100:600] = screen[300:520, 100:600] // 4  # no chevrons: focus hidden
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_dpad_up']
    assert adventure_step(op, screen).result == R.RETRY
    assert pressed(op) == ['xbox_dpad_up']


def test_top_location_close_recovers_towards_pending_locations_before_confirming():
    op, screen, _ = frame('adventure-dispatchable', claim=True, dispatch=False, _current='制造区3')
    settled(op, screen)
    assert pressed(op) == ['xbox_b']
    op, screen, rows = frame('adventure-map-locked-focus', op)
    # 关闭制造区3后，地图横移，左侧制造区2和下方社区旧址2仍可见。
    rows[:] = [r for r in rows if '游历小队' in r.data or r.data in ('制造区3', '制造区2', '社区旧址2')]
    rows.sort(key=lambda r: r.center.y)
    hidden = screen // 4
    assert adventure_step(op, hidden).result == R.WAIT
    assert pressed(op) == ['xbox_b', 'xbox_dpad_left']
    assert adventure_step(op, hidden).result == R.WAIT
    assert pressed(op)[-1] == 'xbox_dpad_down'
    assert adventure_step(op, hidden).result == R.RETRY
    assert len(pressed(op)) == 3
    adventure_step(op, screen)
    assert pressed(op)[-1] == 'xbox_a' and op._current == '制造区2'


def test_unreadable_panel_button_never_triggers_map_navigation():
    op, screen, rows = frame('adventure-dispatchable', **adventure_op(_current='制造区1'))
    button = next(r for r in rows if r.data == '派遣')
    assert adventure_step(op, screen).result == R.WAIT
    button.data = '派道'
    assert adventure_step(op, screen).result == R.RETRY
    button.data = '派遣'
    assert adventure_step(op, screen).result == R.WAIT
    assert pressed(op) == []


def test_panel_not_opened_by_the_flow_is_closed_without_action():
    op, screen, _ = frame('adventure-claimable', **adventure_op())
    settled(op, screen)
    assert pressed(op) == ['xbox_b']


def test_duration_tiles_read_lock_and_focus():
    op, screen, rows = frame('duration-3min-focused')
    tiles = duration_tiles(screen, rows)
    assert [t[0] for t in tiles if t[2]] == ['3分钟', '15分钟']
    assert [t[0] for t in tiles if t[3]] == ['3分钟']


def test_configured_unlocked_time_is_taken_as_is():
    op, screen, _ = frame('duration-3min-focused', **adventure_op())
    op.duration = '3分钟'
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_a'] and op._duration_chosen == '3分钟'


def test_locked_auto_manage_falls_back_to_manual_flow():
    op, screen, _ = frame('entry')
    assert auto_manage_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_x']
    op, screen, _ = frame('manage-log-locked', op)
    auto_manage_step(op, screen)
    assert pressed(op)[-1] == 'xbox_b' and op._manage_locked
    op, screen, _ = frame('entry', op)
    result = auto_manage_step(op, screen)
    assert result.is_success and result.status == '未开启自动托管'
    assert pressed(op) == ['xbox_x', 'xbox_b']
    op, screen, _ = frame('manage-locked-dialog')
    auto_manage_step(op, screen)
    assert pressed(op) == ['xbox_a']


def test_arrival_closes_the_daily_log_until_the_entry_is_verified():
    op, screen, _ = frame('manage-log-locked')
    assert arrival_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_b']
    op, screen, _ = frame('entry', op)
    assert arrival_step(op, screen).is_success
    op, screen, _ = frame('adventure-map')
    assert arrival_step(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()


def test_yum_cha_opens_neighbourhood_then_the_verified_tile():
    op, screen, _ = frame('entry')
    assert yum_cha_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_start']
    op, screen, rows = frame('neighbourhood', op)
    assert [r.data for r in rows if 640 < r.center.y < 720 and neighbourhood_focused(screen, r)] == ['饮茶仙']
    yum_cha_step(op, screen)
    assert pressed(op) == ['xbox_start', 'xbox_a']


def test_wishes_are_never_submitted_and_missing_procurement_is_reported():
    op, screen, _ = frame('yum-cha-wishes')
    yum_cha_step(op, screen)
    assert pressed(op) == ['xbox_b'] and op._yum_result == '定期采办入口未核验'
    op, screen, _ = frame('neighbourhood', op)
    yum_cha_step(op, screen)
    op, screen, _ = frame('entry', op)
    result = yum_cha_step(op, screen)
    assert result.is_success and result.status == '定期采办入口未核验'
    assert pressed(op) == ['xbox_b', 'xbox_b'] and 'xbox_x' not in pressed(op)


def test_manage_pages_are_read_from_scene_labels():
    assert manage_page(frame('craft-running')[2]) == ('制造坊', '开物', '售卖')
    assert manage_page(frame('sales-selling')[2])[0] == '售卖铺'
    assert manage_page(frame('manage')[2]) is None
    assert manage_page(frame('research-page')[2]) == ('开物坊', '售卖', '制造')


def test_manage_page_checks_title_and_one_consistent_neighbour():
    _, _, rows = frame('sales-selling')
    keep = [r for r in rows if r.data != '制造']
    assert manage_page(keep) == ('售卖铺', '制造', '开物')
    assert manage_page([r for r in keep if r.data != '开物']) is None
    assert manage_page([r for r in rows if r.data != '售卖铺']) is None
    left = next(r for r in rows if r.data == '制造')
    left.data = '售卖'
    assert manage_page(rows) is None


def test_dim_card_focus_and_rejected_switch_only_charge_delivered_keys():
    from src.navigation.suibian import goto_manage_page
    op, screen, rows = frame('manage')
    screen[300:800, 256:265] = screen[300:800, 685:694] = (144, 186, 1)
    op.ctx.controller.btn_press.return_value = False
    assert goto_manage_page(op, screen, rows, '制造坊').result == R.RETRY
    assert not getattr(op, '_card_moves', 0)
    op.ctx.controller.btn_press.return_value = True
    assert goto_manage_page(op, screen, rows, '制造坊').result == R.WAIT
    assert op._card_moves == 1 and pressed(op)[-1] == 'xbox_dpad_right'
    op, screen, rows = frame('sales-selling', op)
    op.ctx.controller.btn_press.return_value = False
    assert goto_manage_page(op, screen, rows, '制造坊').result == R.RETRY
    assert not getattr(op, '_page_switches', 0)


@pytest.mark.parametrize('focused', [(), (475, 960), (960,)])
def test_manage_cards_require_unique_highlight_before_confirming(focused):
    from src.navigation.suibian import goto_manage_page
    op, screen, rows = frame('manage')
    screen[300:800] = 0
    for x in focused:
        screen[310:780, x-218:x-211] = screen[310:780, x+211:x+218] = (146, 187, 1)
    result = goto_manage_page(op, screen, rows, '制造坊')
    if len(focused) == 1:
        assert result.result == R.WAIT and pressed(op) == ['xbox_a']
    else:
        assert result.result == R.RETRY
        goto_manage_page(op, screen, rows, '制造坊')
        assert not pressed(op)


def test_craft_selects_the_verified_card_and_corrects_pages_with_shoulders():
    op, screen, rows = frame('manage')
    cards = [r for r in rows if r.data in ('开物清单', '制造台', '货架')]
    assert [r.data for r in cards if card_focused(screen, r)] == ['开物清单']
    craft_step(op, screen)
    assert pressed(op) == ['xbox_dpad_right']  # never enter 开物 by accident
    op, screen, _ = frame('sales-selling', op)
    craft_step(op, screen)
    op, screen, _ = frame('research-page', op)
    craft_step(op, screen)
    assert pressed(op) == ['xbox_dpad_right', 'xbox_lb', 'xbox_rb']


def test_first_visit_guide_is_advanced_and_bounded():
    op, screen, _ = frame('guide-research')
    result = craft_step(op, screen)
    assert result.result == R.WAIT and '开物坊' in result.status
    assert pressed(op) == ['xbox_a']
    for _ in range(19):
        craft_step(op, screen)
    assert craft_step(op, screen).is_fail


@pytest.mark.parametrize('label,x,y', [('请先选择邦布', 1270, 205), ('未选择邦布', 1490, 904)])
def test_craft_leaves_unstaffed_station_without_starting(label, x, y):
    op, screen, rows = frame('craft-list-craftable-focus')
    rows.append(SimpleNamespace(data=label, center=SimpleNamespace(x=x, y=y)))
    craft_step(op, screen)
    assert pressed(op) == []
    craft_step(op, screen)
    assert pressed(op) == ['xbox_b']
    assert op._craft_done and op._craft_results == ['制造台未选择邦布']


def test_craft_collects_then_starts_the_first_craftable_good():
    op, screen, _ = frame('craft-finished', craft_budget=CraftBudget(22))
    craft_step(op, screen)
    assert pressed(op) == ['xbox_y']
    op, screen, _ = frame('craft-collected', op)
    craft_step(op, screen)
    op, screen, rows = frame('craft-idle-slot', op)
    assert slot_focused(screen, next(r for r in rows if r.data == '开工'))
    craft_step(op, screen)
    op, screen, _ = frame('craft-list-locked-focus', op)
    craft_step(op, screen)  # 清神益气囊 is locked: move down to 适性符（可制造）
    op, screen, _ = frame('craft-list-craftable-focus', op)
    craft_step(op, screen)  # 等待货品名称和制造数量稳定
    assert pressed(op) == ['xbox_y', 'xbox_a', 'xbox_a', 'xbox_dpad_down']
    craft_step(op, screen)
    assert pressed(op) == ['xbox_y', 'xbox_a', 'xbox_a', 'xbox_dpad_down', 'xbox_a']
    op, screen, _ = frame('craft-running', op)
    craft_step(op, screen)  # nothing idle any more
    craft_step(op, screen)
    assert pressed(op)[-1] == 'xbox_b'
    op, screen, _ = frame('entry', op)
    result = craft_step(op, screen)
    assert result.is_success and result.status == '制造收获；开始制造适性符'


def split_craft_rows(*names):
    op, screen, rows = frame('craft-list-craftable-focus', craft_budget=CraftBudget(22))
    marker = next(r for r in rows if '可制造' in r.data)
    marker.data = '40（可制造）'
    marker.center = SimpleNamespace(x=570, y=542)
    for i, name in enumerate(names):
        rows.insert(rows.index(marker), SimpleNamespace(data=name, center=SimpleNamespace(x=380 + i * 80, y=540)))
    return op, screen, rows


def test_craft_split_name_waits_for_two_frames_and_never_repeats_start():
    op, screen, _ = split_craft_rows('适性符')
    craft_step(op, screen)
    assert pressed(op) == []
    craft_step(op, screen)
    assert pressed(op) == ['xbox_a']
    for _ in range(3):
        craft_step(op, screen)
    assert pressed(op) == ['xbox_a']


@pytest.mark.parametrize('names', [(), ('适性符', '雪芽钵'), ('雪芽钵',)])
def test_craft_unverified_split_name_does_not_confirm_or_scroll(names):
    op, screen, _ = split_craft_rows(*names)
    for _ in range(3):
        craft_step(op, screen)
    assert pressed(op) == []
    craft_step(op, screen)
    assert pressed(op) == ['xbox_b'] and op._craft_done


@pytest.mark.parametrize('text,replacement', [
    ('适性符', '雪芽钵'), ('库存211+22', '库存211+21'), ('待制造 22', '待制造 0'),
])
def test_craft_inconsistent_details_do_not_confirm_or_scroll(text, replacement):
    op, screen, rows = frame('craft-list-craftable-focus')
    next(r for r in rows if r.data == text).data = replacement
    for _ in range(3):
        craft_step(op, screen)
    assert pressed(op) == []


@pytest.mark.parametrize('updates', [
    {'适性符2（可制造）': '雪芽钵16（可制造）', '适性符': '雪芽钵'},
    {'待制造 22': '待制造 21', '库存211+22': '库存211+21'},
])
def test_craft_changed_name_or_quantity_needs_two_new_frames(updates):
    op, screen, rows = frame('craft-list-craftable-focus', craft_budget=CraftBudget(22))
    craft_step(op, screen)
    for row in rows:
        row.data = updates.get(row.data, row.data)
    craft_step(op, screen)
    assert pressed(op) == []
    craft_step(op, screen)
    assert pressed(op) == ['xbox_a']


def test_running_craft_is_left_alone():
    op, screen, _ = frame('craft-running')
    craft_step(op, screen)
    craft_step(op, screen)
    assert pressed(op) == ['xbox_b'] and op._craft_done


def test_sales_picks_up_coins_once_and_reports_shelves():
    op, screen, _ = frame('craft-running')
    sales_step(op, screen)
    assert pressed(op) == ['xbox_rb']
    op, screen, _ = frame('sales-selling', op)
    sales_step(op, screen)
    assert pressed(op) == ['xbox_rb', 'xbox_r_thumb']
    op, screen, _ = frame('sales-picked', op)
    sales_step(op, screen)
    sales_step(op, screen)
    op, screen, _ = frame('entry', op)
    result = sales_step(op, screen)
    assert result.is_success and result.status == '今日拾遗从 0 增至 5/15，货架售卖中'
    assert op._picked
    assert pressed(op) == ['xbox_rb', 'xbox_r_thumb', 'xbox_b']


@pytest.mark.parametrize('after', ['0/30', '0/15', '14/10', '', '1/30'])
def test_pickup_only_counts_a_visible_increase_with_the_same_limit(after):
    op, screen, rows = frame('sales-selling')
    row = next(r for r in rows if '拾遗次数' in r.data)
    row.data = '今日拾遗次数：0/30'
    assert sales_step(op, screen).result == R.WAIT
    assert not getattr(op, '_picked', False)
    assert sales_step(op, screen).status == '核对拾遗次数'
    row.data = '今日拾遗次数：' + after
    if after != '1/30':
        assert sales_step(op, screen).status == '核对拾遗次数'
    sales_step(op, screen)
    assert pressed(op) == ['xbox_r_thumb']
    assert bool(getattr(op, '_picked', False)) == (after == '1/30')
    if after == '0/30':
        assert '拾遗次数未变' in op._sales_done
    elif after != '1/30':
        assert '拾遗结果未核验' in op._sales_done


@pytest.mark.parametrize('change', ['conflict', 'no_action', 'full', 'unknown'])
def test_unclear_or_full_pickup_never_sends_right_stick(change):
    op, screen, rows = frame('sales-selling')
    row = next(r for r in rows if '拾遗次数' in r.data)
    if change == 'conflict':
        rows.append(SimpleNamespace(data='今日拾遗次数：3/15', center=row.center))
    elif change == 'no_action':
        rows[:] = [r for r in rows if not r.data.endswith('拾遗')]
        screen[1019:1059, 1764:1871] = 0
    else:
        row.data = '今日拾遗次数：15/15' if change == 'full' else '今日拾遗次数：/15'
    for _ in range(3):
        sales_step(op, screen)
        if getattr(op, '_sales_done', None):
            break
    assert not pressed(op)
    assert ('已达上限' if change == 'full' else '未核验，跳过拾遗') in op._sales_done


def test_sales_recovers_header_from_crop_and_button_from_pixels_on_the_current_frame():
    op, screen, rows = frame('sales-selling')
    get_rows = op.ctx.ocr_service.get_ocr_result_list

    def read(image, rect):
        visible = get_rows(image, rect)
        return [r for r in visible if '拾遗' not in r.data or rect.x1 == 1440]

    op.ctx.ocr_service.get_ocr_result_list = read
    sales_step(op, screen)
    assert op._pickup_before == (0, 15) and pressed(op) == ['xbox_r_thumb']


@pytest.mark.parametrize('damaged', [None, 'icon', 'text'])
def test_live_pickup_misread_requires_the_full_button_and_text(damaged):
    op, screen, rows = frame('sales-selling')
    crop = cv2.cvtColor(cv2.imread(str(BASE / 'pickup-raw.png')), cv2.COLOR_BGR2RGB)
    screen[1004:1060, 1696:1908] = crop
    next(r for r in rows if r.data == '拾遗').data = 'RS 拾选'
    if damaged == 'icon':
        screen[1019:1059, 1764:1815] = 0
    if damaged == 'text':
        screen[1019:1059, 1816:1871] = 0
    sales_step(op, screen)
    assert pressed(op) == ([] if damaged else ['xbox_r_thumb'])


def test_zero_craft_budget_reports_idle_station_without_starting():
    op, screen, _ = frame('craft-idle-slot', craft_budget=CraftBudget(0))
    craft_step(op, screen)
    assert op._craft_done and not pressed(op)
    assert '剩余开工份数为 0' in op._craft_results[-1]


def test_slice_helper_clamps_negative_bounds():
    from src.navigation.suibian import _slice
    assert _slice(1920, -170, -100) == (0, 0)
    assert _slice(1080, 1850, 2000) == (1080, 1080)  # 越界的窗口收缩为空，不反向回卷


def test_location_focus_does_not_wrap_from_the_left_edge(monkeypatch):
    """贴近左缘的地点标签不能因负索引切片回卷到右缘而被误判为选中。"""
    import numpy as np
    from src.navigation import suibian
    mask = np.zeros((1080, 1920), np.uint8)
    mask[280:360, 1750:1820] = 255  # 回卷会读到的右缘高亮
    mask[280:360, 180:250] = 255
    monkeypatch.setattr(suibian, 'focus_mask', lambda screen: mask)
    label = SimpleNamespace(data='制造区1', center=Rect(40, 400, 40, 400).center)
    assert suibian.adventure_locations(None, [label])[0][3] is False


def test_duplicate_card_labels_end_the_step_instead_of_crashing():
    """三张经营卡片 OCR 重复读出一个名称时返回 RETRY，而不是 StopIteration。"""
    from src.navigation import suibian
    op = operation(SuibianPadFlow)
    rows = [SimpleNamespace(data='开物清单', center=Rect(600, 700, 600, 700).center),
            SimpleNamespace(data='开物清单', center=Rect(900, 700, 900, 700).center),
            SimpleNamespace(data='货架', center=Rect(1200, 700, 1200, 700).center)]
    result = suibian.goto_manage_page(op, None, rows, '制造坊')
    assert result is not None and result.result == R.RETRY


def squad_map(count, *, claim, dispatch):
    op, screen, rows = frame('adventure-map', claim=claim, dispatch=dispatch, duration='20小时')
    counter = next(r for r in rows if '游历小队' in r.data)
    counter.data = f'游历小队：{count}▼'
    return op, screen, counter


@pytest.mark.parametrize('claim,dispatch,count', [(True, False, '0/4'), (False, True, '4/4')])
def test_squad_count_returns_after_two_matching_map_frames(claim, dispatch, count):
    op, screen, _ = squad_map(count, claim=claim, dispatch=dispatch)
    assert adventure_step(op, screen).result == R.WAIT
    assert pressed(op) == []
    assert adventure_step(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_b']
    op, screen, _ = frame('entry', op)
    assert adventure_step(op, screen).is_success


def test_completed_marker_takes_priority_but_cannot_trigger_claim_without_panel():
    op, screen, rows = frame('adventure-map', claim=True, dispatch=False)
    for row in rows:
        if 655 < row.center.x < 820 and 370 < row.center.y < 445:
            row.data = '已解锁'
    for x, y in [(324, 454), (743, 502)]:
        screen[y - 158:y - 120, x - 126:x - 86] = 0
        screen[y - 156:y - 122, x - 88:x + 88] = 0
    screen[352:372, 627:647] = (238, 12, 16)
    screen[353:373, 664:684] = (69, 135, 5)
    assert '制造区2' in adventure_step(op, screen).status
    assert pressed(op) == ['xbox_dpad_right']
    screen[353:373, 664:684] = 0
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_dpad_right', 'xbox_a']


@pytest.mark.parametrize('count,badge,exit_map', [('1/4', False, True), ('2/4', False, False), ('1/4', True, False)])
def test_all_squads_in_progress_requires_matching_orange_count_and_clear_header(count, badge, exit_map):
    op, screen, _ = squad_map(count, claim=True, dispatch=False)
    screen[:40, 1475:1560] = (240, 18, 0) if badge else 0
    screen[296:334, 198:238] = 0
    screen[298:332, 236:412] = 0
    screen[306:326, 245:265] = (245, 123, 15)
    adventure_step(op, screen)
    if exit_map:
        assert pressed(op) == []
        adventure_step(op, screen)
        assert pressed(op) == ['xbox_b'] and op._results == ['1 支游历小队仍在途中']
    else:
        assert pressed(op) == ['xbox_a']


def test_real_locked_focus_map_with_one_active_squad_skips_visiting_occupied_location():
    op, screen, _ = frame('adventure-map-locked-focus', **adventure_op())
    settled(op, screen)
    assert pressed(op) == ['xbox_b'] and op._results == ['1 支游历小队仍在途中']


@pytest.mark.parametrize('interruption', ['游历小队', '游历小队：0/3'])
def test_squad_count_requires_consecutive_readings(interruption):
    op, screen, counter = squad_map('0/4', claim=True, dispatch=False)
    adventure_step(op, screen)
    counter.data = interruption
    adventure_step(op, screen)
    counter.data = '游历小队：0/4'
    adventure_step(op, screen)
    assert pressed(op) == []
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_b']


@pytest.mark.parametrize('claim,dispatch,count', [
    (True, True, '0/4'), (True, True, '4/4'), (True, False, '4/4'), (False, True, '1/4'),
])
def test_squad_count_continues_when_work_is_possible(claim, dispatch, count):
    op, screen, _ = squad_map(count, claim=claim, dispatch=dispatch)
    adventure_step(op, screen)
    assert op._debug_counter == ('队伍', *map(int, count.split('/')))
    assert pressed(op) == ['xbox_a']


def test_squad_count_processes_dispatch_result_before_leaving_map():
    op, screen, _ = frame('adventure-dispatched', claim=False, dispatch=True,
                          _current='制造区1', _dispatched={'制造区1'})
    settled(op, screen)
    assert pressed(op) == ['xbox_b'] and not getattr(op, '_left_map', False)
    assert op._results == ['制造区1派遣']


def test_missing_and_locked_configured_locations_exit_without_sending_an_alternate_team():
    op, screen, _ = squad_map('0/4', claim=False, dispatch=True)
    op.missions = {'制造区2': 4, '科研院旧址3': 4}
    settled(op, screen)
    assert pressed(op) == ['xbox_b']
    assert op._results == ['制造区2未解锁，跳过派遣', '科研院旧址3未识别，跳过派遣']


def test_dispatch_prefers_the_configured_location_over_current_focus():
    op, screen, rows = frame('adventure-map', claim=False, dispatch=True, missions={'制造区2': 4, '制造区1': 4})
    for row in rows:
        if '游历小队' in row.data:
            row.data = '游历小队：0/4'
        if 655 < row.center.x < 820 and 370 < row.center.y < 445:
            row.data = '已解锁'
    result = adventure_step(op, screen)
    assert '制造区2' in result.status and pressed(op) == ['xbox_dpad_right']


def test_configured_level_downgrades_explicitly_to_highest_unlocked_subarea():
    op, screen, _ = frame('adventure-duration-chosen', claim=False, dispatch=True, missions={'制造区1': 4},
                          _current='制造区1', _duration_chosen='15分钟', _auto_chosen=True)
    settled(op, screen)
    assert op._results == ['制造区1第4区未解锁，使用第1区']
    assert pressed(op) == ['xbox_start']


def test_level_selection_happens_before_time_and_auto_choose():
    op, screen, _ = frame('adventure-dispatchable', claim=False, dispatch=True, missions={'制造区1': 2},
                          _current='制造区1')
    screen[112:134, 1492:1559] = (170, 142, 96)
    settled(op, screen)
    assert pressed(op) == ['xbox_rb']
    screen[112:134, 1391:1458] = (170, 142, 96)
    screen[112:134, 1492:1559] = (247, 203, 0)
    settled(op, screen)
    assert pressed(op) == ['xbox_rb', 'xbox_a']


@pytest.mark.parametrize('old,new', [
    ('剩余15分00秒', '剩余20时00分'), ('41000-10', '3-10'), ('41000-10', '1000'),
])
def test_dispatch_refuses_unverified_time_or_energy(old, new):
    op, screen, rows = frame('adventure-duration-chosen', claim=False, dispatch=True, missions={'制造区1': 1},
                             _current='制造区1', _duration_chosen='15分钟', _auto_chosen=True)
    next(r for r in rows if r.data == old).data = new
    settled(op, screen)
    assert pressed(op) == ['xbox_b'] and '跳过派遣' in op._results[-1]


def test_three_minute_limit_never_falls_back_to_a_longer_trip():
    op, screen, rows = frame('duration-15min-focused', claim=False, dispatch=True, duration='3分钟',
                             _current='制造区1')
    rows[:] = [r for r in rows if r.data != '3分钟']
    settled(op, screen)
    assert pressed(op) == ['xbox_b'] and op._duration_blocked
    op, screen, _ = frame('adventure-dispatchable', op)
    settled(op, screen)
    assert op._results == ['制造区1没有符合配置的时长，跳过派遣']
    assert pressed(op) == ['xbox_b', 'xbox_b']


def warning_frame():
    op, screen, rows = frame('duration-15min-focused', claim=False, dispatch=True,
                             _current='社区旧址3', _duration_chosen='20小时')
    rows.clear()
    for text, x, y in [('邦布电量不足', 959, 501),
                       ('部分邦布的电量无法进行当前时间的游历，是否继续选择该游历时间？', 955, 550),
                       ('取消', 826, 647), ('确认', 1129, 647)]:
        rows.append(SimpleNamespace(data=text, center=SimpleNamespace(x=x, y=y)))
    screen[608:691, 671:945] = 0
    screen[608:691, 962:1260] = (248, 218, 0)
    return op, screen, rows


def test_low_battery_during_duration_selection_keeps_time_then_rebuilds_team():
    op, screen, _ = warning_frame()
    adventure_step(op, screen)
    assert pressed(op) == []
    adventure_step(op, screen)
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_a']
    op, screen, _ = frame('adventure-duration-chosen', op)
    settled(op, screen)
    assert pressed(op) == ['xbox_a', 'xbox_y']
    settled(op, screen)
    assert pressed(op) == ['xbox_a', 'xbox_y', 'xbox_b']  # 实际仍显示 15 分钟，跳过派遣


@pytest.mark.parametrize('reason', ['wrong_message', 'already_selected', 'no_time', 'wrong_focus', 'collect_only'])
def test_low_battery_does_not_approve_dispatch_or_unrelated_confirmation(reason):
    op, screen, rows = warning_frame()
    if reason == 'wrong_message':
        rows[1].data = '是否继续派遣？'
    elif reason == 'already_selected':
        op._auto_chosen = True
    elif reason == 'no_time':
        op._duration_chosen = None
    elif reason == 'wrong_focus':
        screen[608:691, 962:1260] = 0
    else:
        op.dispatch = False
    for _ in range(3):
        adventure_step(op, screen)
    assert pressed(op) == []


def test_dispatch_reads_separate_lightning_icon_and_preserves_real_energy_digits():
    from src.navigation.suibian import _dispatch_quote
    op, screen, rows = frame('adventure-duration-chosen', _duration_chosen='3分钟')
    next(r for r in rows if r.data == '剩余15分00秒').data = '剩余03分00秒'
    rows[:] = [r for r in rows if r.data != '41000-10']
    # 社区旧址 3 实机帧。第三只邦布左侧的闪电图标时而被读作独立的数字 4。
    for x in (1514, 1688):
        screen[565:587, x + 15:x + 69] = screen[565:587, 1355:1409]
    for value, x in [('+1000', 1325), ('-2', 1379), ('4', 1466), ('1000', 1509), ('-2', 1554),
                     ('750-2', 1693), ('4', 1650)]:
        rows.append(SimpleNamespace(data=value, center=SimpleNamespace(x=x, y=576)))
    expected = (180, ((1000, 2), (1000, 2), (750, 2)))
    assert _dispatch_quote(op, screen, rows) == expected
    rows.pop()
    assert _dispatch_quote(op, screen, rows) == expected
    rows[-1].data = '4750-2'
    assert _dispatch_quote(op, screen, rows)[1][-1] == (4750, 2)
    screen[565:587, 1703:1757] = 0
    assert _dispatch_quote(op, screen, rows) is None


def test_dispatch_requires_two_consecutive_panels_after_missing_frame():
    op, screen, rows = frame('adventure-duration-chosen', claim=False, dispatch=True,
                             _current='制造区1', _duration_chosen='15分钟', _auto_chosen=True)
    adventure_step(op, screen)
    counter = next(r for r in rows if '游历小队' in r.data)
    old, counter.data = counter.data, '游历小队'
    adventure_step(op, screen)
    counter.data = old
    adventure_step(op, screen)
    assert pressed(op) == []
    adventure_step(op, screen)
    assert pressed(op) == ['xbox_start']


@pytest.mark.parametrize('counts', [('0/0',), ('2/1',), ('1/10',), ('0/4', '1/4')])
def test_squad_count_rejects_invalid_or_conflicting_ocr(counts):
    from src.navigation.suibian import _squads
    rows = [SimpleNamespace(data=f'游历小队：{n}', center=Rect(1540, 30, 1730, 75).center) for n in counts]
    assert _squads(rows) is None


def test_clipped_map_label_does_not_reopen_an_already_checked_location():
    op, screen, rows = frame('adventure-map', **adventure_op(_done={'制造区1'}))
    next(r for r in rows if r.data == '制造区1').data = '造区1'
    settled(op, screen)
    assert pressed(op) == ['xbox_b']


def test_adventure_resets_attempts_only_after_finishing_a_new_location():
    op, screen, _ = frame('adventure-dispatched', **adventure_op(_current='制造区2', _map_moves=7,
                                                                 _adventure_rounds=26))
    settled(op, screen)
    assert op._map_moves == op._adventure_rounds == 0
    op._current = '制造区2'
    settled(op, screen)
    assert op._adventure_rounds == 2


def test_unresponsive_map_stops_without_repeated_confirmations():
    op, screen, rows = frame('adventure-map-locked-focus', **adventure_op())
    next(r for r in rows if '游历小队' in r.data).data = '游历小队：0/1'
    for _ in range(8):
        assert adventure_step(op, screen).result == R.WAIT
    assert adventure_step(op, screen).is_fail
    assert pressed(op) == ['xbox_dpad_left'] * 8


def test_adventure_does_not_wait_forever_on_an_unknown_page():
    op, screen, rows = frame('adventure-map', **adventure_op())
    rows.clear()
    for _ in range(30):
        assert adventure_step(op, screen).result == R.WAIT
    assert adventure_step(op, screen).is_fail
    assert pressed(op) == []
