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
    op = shop_fixture('好物铺', [(label, 960, 520) for label in labels])
    op.quote = op.adjusted = True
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
    assert pressed(op) == (['xbox_a'] if allowed else [])


def test_boo_box_no_repeat_refresh_until_counter_decreases():
    op = boo_fixture('1500')
    for _ in range(2):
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
    op, screen, _ = frame('adventure-map-locked-focus', **adventure_op())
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


def test_craft_collects_then_starts_the_first_craftable_good():
    op, screen, _ = frame('craft-finished')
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
    craft_step(op, screen)
    assert pressed(op) == ['xbox_y', 'xbox_a', 'xbox_a', 'xbox_dpad_down', 'xbox_a']
    op, screen, _ = frame('craft-running', op)
    craft_step(op, screen)  # nothing idle any more
    craft_step(op, screen)
    assert pressed(op)[-1] == 'xbox_b'
    op, screen, _ = frame('entry', op)
    result = craft_step(op, screen)
    assert result.is_success and result.status == '制造收获；开始制造适性符'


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
    assert result.is_success and result.status == '货架售卖中'
    assert pressed(op) == ['xbox_rb', 'xbox_r_thumb', 'xbox_b']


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
