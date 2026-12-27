"""随便观商店的消费边界、订单复核及实机演练断点。"""
from unittest.mock import Mock

import pytest

from onedragon.base.operation import dry_run
from src.navigation.suibian import adventure_step, craft_step, sales_step, yum_cha_step
from src.navigation.suibian_shops import shop_step
from test_lost_void_background_menus import operation
from test_suibian_background import adventure_op, boo_fixture, frame, pressed, shop_fixture
from test_suibian_resources import (config, mouse_op, period_fixture, replace, sale_list, sales_overview,
                                    with_quantity)
from zzz_od.application.suibian_temple.operations.suibian_temple_adventure_dispatch import (
    SuibianTempleAdventureDispatch)
from zzz_od.application.suibian_temple.operations.suibian_temple_craft_dispatch import SuibianTempleCraftDispatch
from zzz_od.application.suibian_temple.operations.suibian_temple_sales_stall import SuibianTempleSalesStall
from zzz_od.application.suibian_temple.operations.suibian_temple_yum_cha_sin import SuibianTempleYumChaSin
from zzz_od.application.suibian_temple.suibian_temple_app import SuibianTempleApp


def test_existing_configuration_never_enables_pawnshop_or_paid_refresh():
    cfg = config(pawnshop_omnicoin_enabled=True, pawnshop_crest_enabled=True)
    assert cfg.pawnshop_purchase_enabled is False
    assert cfg.boo_box_refresh_limit == 0
    assert cfg.good_goods_quantity_limit == 1
    op = operation(SuibianTempleApp)
    op.config = cfg
    assert op.handle_pawnshop().status == '未开启'


@pytest.mark.parametrize('invalid', [True, None, -1, 0.5, '4', 301])
def test_invalid_shop_limits_are_not_spendable(invalid):
    cfg = config(boo_box_refresh_limit=invalid, good_goods_quantity_limit=invalid)
    assert cfg.boo_box_refresh_limit == cfg.good_goods_quantity_limit == 0
    assert config(boo_box_refresh_limit=21).boo_box_refresh_limit == 0


def goods_fixture(limit=1, gamepad=True):
    rows = [('兑换确认', 960, 335), ('邦布能源插件×1', 960, 461), ('兑换数量×1', 960, 625),
            ('日剩余×299', 966, 547), ('78721/500', 841, 756), ('确认', 1114, 753)]
    op = shop_fixture('好物铺', rows)
    op.last_screenshot[751:772, 1015:1023] = (12, 178, 45)
    op.config = config(good_goods_quantity_limit=limit)
    op.quote = True
    op.ctx.controller.background_mode = gamepad
    return op, rows


def step(op, count=1):
    for _ in range(count):
        result = shop_step(op, op.last_screenshot)
    return result


@pytest.mark.parametrize('gamepad', [True, False])
def test_good_goods_one_item_is_confirmed_only_once_in_both_modes(gamepad):
    op, _ = goods_fixture(gamepad=gamepad)
    step(op)
    assert pressed(op) == [] and not op.ctx.controller.click.called
    step(op, 4)
    assert op.pending == '邦布能源插件'
    assert pressed(op) == (['xbox_a'] if gamepad else [])
    assert op.ctx.controller.click.call_count == (0 if gamepad else 1)


def test_good_goods_small_limit_does_not_use_maximum_or_confirm_stale_amount():
    op, rows = goods_fixture(limit=2)
    step(op, 5)
    assert pressed(op) == ['xbox_dpad_right']
    rows[2] = ('兑换数量×2', 960, 625)
    rows[4] = ('78721/1000', 841, 756)
    step(op, 3)
    assert pressed(op) == ['xbox_dpad_right', 'xbox_a']


def test_good_goods_available_maximum_is_still_accessible_when_explicitly_configured():
    op, rows = goods_fixture(limit=300)
    step(op, 2)
    assert pressed(op) == ['xbox_dpad_left']
    rows[2] = ('兑换数量×157', 960, 625)
    rows[4] = ('78721/78500', 841, 756)
    step(op, 2)
    assert pressed(op) == ['xbox_dpad_left', 'xbox_a']


def test_good_goods_never_confirms_changed_currency_or_stock():
    op, rows = goods_fixture(limit=2)
    step(op, 2)
    rows[2] = ('兑换数量×2', 960, 625)
    rows[4] = ('79721/1000', 841, 756)
    assert step(op).is_fail and pressed(op) == ['xbox_dpad_right']


@pytest.mark.parametrize('conflict', ['菲林100', '永久限购×1', '货架×1', '邦布能源插件×1', '余额不足', '999'])
def test_good_goods_conflicting_item_or_maximum_never_confirms(conflict):
    op, rows = goods_fixture()
    rows.append((conflict, 1173, 672))
    step(op, 4)
    assert pressed(op) == [] and not getattr(op, 'pending', None)


def test_good_goods_missing_confirm_indicator_stays_in_preview():
    op, _ = goods_fixture()
    op.last_screenshot[:] = 0
    step(op, 4)
    assert pressed(op) == [] and not getattr(op, 'pending', None)


def test_stuck_quantity_cancels_and_leaves_shop_and_neighbourhood():
    op, rows = goods_fixture(limit=2)
    step(op, 7)
    assert pressed(op) == ['xbox_dpad_right', 'xbox_b']
    rows[:] = [('经营购置', 262, 639), ('邦布能源插件', 182, 739)]
    step(op)
    rows[:] = [('饮茶仙', 262, 657), ('好物铺', 662, 657)]
    step(op)
    rows[:] = [('邻里街坊', 1492, 916), ('派驻邦布', 171, 763)]
    assert step(op).is_success
    assert pressed(op) == ['xbox_dpad_right', 'xbox_b', 'xbox_b', 'xbox_b']


def test_boo_box_default_does_not_refresh_or_hire_when_only_grade_a_available():
    op = boo_fixture('1500')
    step(op)
    assert pressed(op) == ['xbox_b']


@pytest.mark.parametrize('remaining,balance,next_key', [
    ('17', '108425', 'xbox_rb'), ('17', '108625', 'xbox_b'), ('18', '108425', 'xbox_b'),
])
def test_boo_box_checks_both_currency_and_remaining_after_refresh(remaining, balance, next_key):
    op = boo_fixture('1500')
    op.config.boo_box_refresh_limit = 2
    step(op, 2)
    assert pressed(op) == ['xbox_rb']
    initial = op.ctx.ocr_service.get_ocr_result_list

    def reread(image, rect):
        rows = initial(image, rect)
        replace(rows, {'刷新18/20': f'刷新{remaining}/20', '00108625': balance})
        return rows

    op.ctx.ocr_service.get_ocr_result_list = reread
    for _ in range(5):
        step(op)
        if len(pressed(op)) == 2:
            break
    assert pressed(op) == ['xbox_rb', next_key]


def test_boo_box_leaves_immediately_after_one_hire():
    op = boo_fixture()
    op.bought = 1
    step(op)
    assert pressed(op) == ['xbox_b']


def test_boo_box_unrecognized_price_never_triggers_a_paid_refresh():
    op = boo_fixture('2500')
    op.config.boo_box_refresh_limit = 10
    step(op)
    assert pressed(op) == ['xbox_b'] and '未核验' in op.shop_result


@pytest.mark.parametrize('shop,currency,charge,x', [
    ('好物铺', '云纹徽', 500, 1645), ('邦巢', '云纹徽', 30000, 1645), ('德丰大押', '百通宝', 500, 1420),
])
def test_verified_purchase_waits_for_two_frames_with_the_expected_balance(shop, currency, charge, x):
    rows = [('00147436', x, 50)]
    op = shop_fixture(shop, rows)
    op.bought = 1
    op._expected_charge = currency, 147777, charge
    step(op)
    rows[0] = (f'{147777-charge:08}', x, 50)
    step(op)
    assert not pressed(op)
    rows[0] = ('00147000', x, 50)
    step(op)
    rows[0] = (f'{147777-charge:08}', x, 50)
    step(op)
    assert not pressed(op)
    step(op)
    assert pressed(op) == ['xbox_b'] and f'实际消耗 {charge}' in op.shop_result


def test_missing_balance_after_receipt_does_not_repeat_the_purchase():
    op = shop_fixture('好物铺', [])
    op.bought = 1
    op._expected_charge = '云纹徽', 147777, 500
    step(op, 6)
    assert pressed(op) == ['xbox_b'] and '余额变化未核验' in op.shop_result


@pytest.mark.parametrize('gamepad', [True, False])
def test_hire_confirmation_still_honors_the_breakpoint_after_selecting_the_bangboo(gamepad):
    op = shop_fixture('邦巢', [('是否确认聘用当前邦布？', 960, 495),
                             ('将消耗云纹徽聘用当前已选择的邦布', 960, 555),
                             ('取消', 830, 645), ('确认', 1115, 645)])
    op.ctx.controller.background_mode = gamepad
    op.last_screenshot[615:675, 970:1260] = (235, 200, 13)
    op.op_name, op.pending, op.hire_confirmed = '邦巢', '售卖', False
    op.ctx.run_context = Mock()
    dry_run.set_stop_before(['随便观-聘用邦布'])
    try:
        assert step(op).is_fail
        op.ctx.run_context.stop_running.assert_called_once()
        assert not pressed(op) and not op.ctx.controller.click.called and not op.hire_confirmed
    finally:
        dry_run.set_stop_before([])


def pawn_fixture(*, active=True, enabled=True, gamepad=True):
    # 周期页使用模拟商品。账号 Lv.27 实机只有“德丰珍宝”及永久限购。
    labels = [('00000550', 1420, 52), ('00147777', 1643, 51),
              ('百通宝-周期' if active else '德丰珍宝', 1435, 142),
              ('资深调查员记录', 1186, 258), ('×10', 1186, 429),
              ('本期限购×3' if active else '永久限购×1', 1186, 472), ('500', 1186, 536)]
    op = shop_fixture('德丰大押', labels)
    op.ctx.controller.background_mode = gamepad
    op.config = config(pawnshop_purchase_enabled=enabled, pawnshop_omnicoin_priority='["SENIOR_INVESTIGATOR_LOG"]')
    screen = op.last_screenshot
    screen[120:170, 1330:1540] = (244, 199, 58)
    screen[306:505, 1065:1077] = screen[306:505, 1295:1307] = (232, 210, 5)
    return op, labels


def open_pawn_quote(gamepad=True):
    op, rows = pawn_fixture(gamepad=gamepad)
    step(op, 2)
    assert getattr(op, '_pawn_offer', None) is not None
    rows[:] = [('兑换确认', 960, 318), ('资深调查员记录×10', 887, 466),
               ('兑换数量×1', 960, 623), ('周期剩余×3', 955, 515),
               ('百通宝550/500', 840, 755), ('确认', 1115, 751)]
    op.last_screenshot[723:779, 965:1265] = (220, 200, 8)
    return op, rows


@pytest.mark.parametrize('active,enabled', [(False, True), (True, False), (False, False)])
def test_pawnshop_requires_explicit_master_switch_and_a_periodic_page(active, enabled):
    op, _ = pawn_fixture(active=active, enabled=enabled)
    step(op)
    assert pressed(op) == ['xbox_b']


@pytest.mark.parametrize('idx,wrong', [(1, '菲林×10'), (2, '兑换数量×10'), (3, '永久限购×1'),
                                       (4, '云纹徽550/500'), (4, '百通宝550/501'), (4, '百通宝450/500')])
def test_pawnshop_refuses_changed_currency_item_or_quantity(idx, wrong):
    op, rows = open_pawn_quote()
    rows[idx] = (wrong, *rows[idx][1:])
    step(op, 4)
    assert pressed(op) == ['xbox_a', 'xbox_b'] and not getattr(op, 'pending', None)


@pytest.mark.parametrize('gamepad', [True, False])
def test_pawnshop_buys_at_most_one_when_every_field_is_verified(gamepad):
    op, _ = open_pawn_quote(gamepad)
    step(op, 5)
    assert op.pending == '资深调查员记录'
    assert pressed(op) == (['xbox_a', 'xbox_a'] if gamepad else [])
    assert op.ctx.controller.click.call_count == (0 if gamepad else 2)


def gated_action(action):
    if action == '派遣':
        op, screen, _ = frame('adventure-duration-chosen', **adventure_op(
            _current='制造区1', _duration_chosen='15分钟', _auto_chosen=True))
        return op, lambda: adventure_step(op, screen)
    if action == '上架':
        op, screen, _ = sales_overview()
        sales_step(op, screen)
        op, screen, _ = sale_list(op)
        return op, lambda: sales_step(op, screen)
    if action == '开始制造':
        op, screen, rows = frame('craft-list-craftable-focus')
        with_quantity(rows, 1)
        return op, lambda: craft_step(op, screen)
    if action in ('提交采办', '刷新采办'):
        op, screen, rows = period_fixture(enough=action == '提交采办')
        if action == '刷新采办':
            op._yum_seen = {'竞品调研'}
            replace(rows, {'刷新30/30': '免费刷新', '1447371200': '免费'})
        return op, lambda: yum_cha_step(op, screen)
    if action == '德丰兑换':
        op, _ = open_pawn_quote()
    elif action == '兑换好物':
        op, _ = goods_fixture()
    elif action == '刷新邦巢':
        op = boo_fixture('1500')
        op.config.boo_box_refresh_limit = 1
    else:
        op = boo_fixture()
    return op, lambda: step(op)


def mouse_action(action):
    if action == '派遣':
        op, _ = mouse_op(SuibianTempleAdventureDispatch, 0, 'adventure-duration-chosen')
        op._duration_chosen = '15分钟'
        return op, op.click_dispatch
    if action == '开始制造':
        op, rows = mouse_op(SuibianTempleCraftDispatch, 1)
        with_quantity(rows, 1)
        return op, op.click_start_crafting
    if action == '上架':
        op, _, _ = sales_overview(operation(SuibianTempleSalesStall))
        op._sales_chosen = 3
        sale_list(op)
        return op, op.click_start_selling
    if action in ('提交采办', '刷新采办'):
        op, _, rows = period_fixture(enough=True, cls=SuibianTempleYumChaSin)
        op.done_procurement_list = []
        if action == '刷新采办':
            op.get_regular_procurement_pos = Mock(return_value=[])
            replace(rows, {'刷新30/30': '免费刷新', '1447371200': '免费'})
            return op, op.check_regular_procurement
        return op, op.regular_procurement_submit
    if action == '德丰兑换':
        op, _ = open_pawn_quote(gamepad=False)
    elif action == '兑换好物':
        op, _ = goods_fixture(gamepad=False)
    else:
        op = boo_fixture('1500' if action == '刷新邦巢' else '30000')
        op.ctx.controller.background_mode = False
        op.config.boo_box_refresh_limit = 1
        if action == '聘用邦布':
            step(op)  # 点中目标卡片
    return op, lambda: step(op)


@pytest.mark.parametrize('gamepad', [True, False])
@pytest.mark.parametrize('action', ['派遣', '开始制造', '上架', '提交采办', '刷新采办', '兑换好物', '刷新邦巢',
                                    '聘用邦布', '德丰兑换'])
def test_live_checkpoints_stop_after_preview_and_before_the_consuming_button(action, gamepad):
    op, run = gated_action(action) if gamepad else mouse_action(action)
    op.op_name = '随便观'
    op.ctx.run_context = Mock()
    op.ctx.controller.background_mode = gamepad
    before = pressed(op)
    clicks = op.ctx.controller.click.call_count
    key = '随便观-' + action
    dry_run.set_stop_before([key])
    try:
        if gamepad or action != '刷新采办':
            run()
        result = run()
        assert result.is_fail and result.status == '调试演练停止'
        assert pressed(op) == before
        assert op.ctx.controller.click.call_count == clicks
        assert dry_run.hits() == [{'operation': '随便观', 'node': key}]
        op.ctx.run_context.stop_running.assert_called_once()
    finally:
        dry_run.set_stop_before([])
