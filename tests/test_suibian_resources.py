"""随便观消费前的画面核验，以及同一轮不同入口共用的制造额度。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.navigation.suibian import arrival_step, auto_manage_step, craft_step, sales_step, yum_cha_step
from src.navigation.suibian_craft import read_craft_order
from src.navigation.suibian_orders import free_refresh_button, read_period_order
from test_lost_void_background_menus import operation
from test_suibian_background import frame, pressed
from zzz_od.application.suibian_temple.operations.suibian_temple_adventure_dispatch import (
    SuibianTempleAdventureDispatch, SuibianTempleAdventureDispatchDuration)
from zzz_od.application.suibian_temple.operations.suibian_temple_adventure_squad import SuibianTempleAdventureSquad
from zzz_od.application.suibian_temple.operations.suibian_temple_auto_manage import SuibianTempleAutoManage
from zzz_od.application.suibian_temple.operations.suibian_temple_craft import SuibianTempleCraft
from zzz_od.application.suibian_temple.operations.suibian_temple_craft_dispatch import SuibianTempleCraftDispatch
from zzz_od.application.suibian_temple.operations.suibian_temple_sales_stall import SuibianTempleSalesStall
from zzz_od.application.suibian_temple.operations.suibian_temple_yum_cha_sin import SuibianTempleYumChaSin
from zzz_od.application.suibian_temple.suibian_temple_app import SuibianTempleApp
from zzz_od.application.suibian_temple.suibian_temple_config import CraftBudget, SuibianTempleConfig


def config(**values):
    cfg = object.__new__(SuibianTempleConfig)
    cfg.get = values.get
    return cfg


def test_existing_configuration_limits_manufacture_and_leaves_stock_untouched():
    cfg = config(yum_cha_sin=True, yum_cha_sin_period_refresh=True)
    assert cfg.craft_quantity_limit == 1
    assert cfg.sales_restock_enabled is cfg.yum_cha_submit_enabled is False
    assert config(sales_restock_enabled=True, yum_cha_submit_enabled=True).sales_restock_enabled
    assert config(yum_cha_submit_enabled=True).yum_cha_submit_enabled


@pytest.mark.parametrize('tea', [True, False])
@pytest.mark.parametrize('dispatch', [True, False])
def test_adventure_collect_only_leaves_tea_and_workshop_in_the_plan(monkeypatch, tea, dispatch):
    assert config().adventure_dispatch_enabled is True
    assert config(adventure_dispatch_enabled='False').adventure_dispatch_enabled is False
    app = operation(SuibianTempleApp)
    app.config = config(yum_cha_sin=tea, adventure_dispatch_enabled=dispatch)
    app.craft_budget = CraftBudget(0)
    module = 'zzz_od.application.suibian_temple.suibian_temple_app'
    squad, tea_shop, craft = Mock(), Mock(), Mock()
    for name, action in [('AdventureSquad', squad), ('YumChaSin', tea_shop), ('Craft', craft)]:
        action.return_value.execute.return_value = app.op_success()
        monkeypatch.setattr(module + '.SuibianTemple' + name, action)
    assert app.handle_adventure_squad().is_success
    squad.assert_called_once_with(app.ctx, claim=True, dispatch=dispatch and not tea)
    assert app.handle_yum_cha_sin_submit().is_success
    if tea:
        assert app.handle_adventure_squad_2().is_success
    assert tea_shop.call_count == int(tea)
    assert squad.call_count == (2 if (tea and dispatch) else 1)
    assert app.handle_craft().is_success
    craft.assert_called_once_with(app.ctx, craft_budget=app.craft_budget)


def test_collect_only_ignores_obsolete_missions_and_invalid_duration(monkeypatch):
    from zzz_od.operation.zzz_operation import ZOperation
    monkeypatch.setattr(ZOperation, '__init__', lambda self, ctx, **kwargs: setattr(self, 'ctx', ctx))
    ctx = Mock()
    ctx.run_context.get_config.return_value = config(adventure_dispatch_enabled=False, adventure_duration='invalid')
    op = SuibianTempleAdventureSquad(ctx)
    assert not op.dispatch and not op.missions and op.duration is None
    assert op.prepare_to_choose_mission().status == '跳过派遣'
    ctx.run_context.get_config.return_value = config(adventure_duration='invalid')
    op = SuibianTempleAdventureSquad(ctx)
    assert op.missions == {'科研院旧址3': 4, '科研院旧址2': 4, '科研院旧址1': 4, '社区旧址3': 4}
    assert not op.execute().success


def test_foreground_claim_never_clicks_early_return_and_checks_the_finished_panel():
    op = operation(SuibianTempleAdventureSquad)
    for name in ('adventure-dispatched', 'adventure-dispatchable', 'adventure-claimable'):
        op, op.last_screenshot, _ = frame(name, op)
        op.click_claim()
    assert op.ctx.controller.click.call_count == 1
    op, op.last_screenshot, _ = frame('adventure-claim-result', op)
    assert op.click_confirm().is_success
    assert op.ctx.controller.click.call_count == 2


def test_foreground_dispatch_only_uses_the_configured_open_location():
    op = operation(SuibianTempleAdventureSquad)
    op.dispatch = True
    op.current_mission_idx = -1
    op.missions = {'制造区2': 4, '制造区1': 4}
    op, op.last_screenshot, rows = frame('adventure-map', op)
    next(r for r in rows if '游历小队' in r.data).data = '游历小队：0/1'
    op.prepare_to_choose_mission()
    assert op.choose_mission().status == '地点未开放'
    assert op.ctx.controller.click.call_count == 0
    op.prepare_to_choose_mission()
    assert op.choose_mission().status == '制造区1'
    assert op.ctx.controller.click.call_count == 1
    op, op.last_screenshot, _ = frame('adventure-dispatchable', op)
    assert op.choose_sub_mission().is_success and op.level == 1


def test_foreground_dispatch_requires_matching_time_cost_and_an_increased_squad_count():
    op = operation(SuibianTempleAdventureDispatch)
    op.duration = SuibianTempleAdventureDispatchDuration.MIN_15
    op.level = 1
    op, op.last_screenshot, rows = frame('adventure-duration-chosen', op)
    assert op.choose_period_confirm_dialog().is_success
    replace(rows, {'41000-10': '41000-100'})
    assert op.click_dispatch().status == '邦布电量不足'
    replace(rows, {'41000-100': '41000-10'})
    op.click_dispatch()
    assert op.ctx.controller.click.call_count == 0
    assert op.click_dispatch().status == '派遣'
    assert op.ctx.controller.click.call_count == 1
    assert not op.verify_dispatch().is_success
    op, op.last_screenshot, _ = frame('adventure-dispatched', op)
    assert op.verify_dispatch().status == '派遣成功'
    assert op.ctx.controller.click.call_count == 1


def test_foreground_trip_uses_the_longest_unlocked_duration_and_rechecks_before_dispatch():
    op = operation(SuibianTempleAdventureDispatch)
    op.duration = SuibianTempleAdventureDispatchDuration.HOUR_20
    op.chosen_duration = False
    op, op.last_screenshot, _ = frame('duration-3min-focused', op)
    assert '15分钟' in op.choose_period().status
    op, op.last_screenshot, _ = frame('duration-15min-focused', op)
    assert op.choose_period().status == '确认'
    assert op.ctx.controller.click.call_count == 2
    op, op.last_screenshot, _ = frame('adventure-duration-chosen', op)
    assert op.choose_period_confirm_dialog().is_success
    assert op._duration_chosen == '15分钟'
    op.click_dispatch()
    assert op.click_dispatch().status == '派遣'
    assert op.ctx.controller.click.call_count == 3


def test_foreground_trip_never_accepts_a_generic_confirmation_as_duration_selection():
    op = operation(SuibianTempleAdventureDispatch)
    op.duration = SuibianTempleAdventureDispatchDuration.HOUR_20
    op.chosen_duration = False
    op, op.last_screenshot, _ = frame('manage-locked-dialog', op)
    assert not op.choose_period().is_success
    assert not op.choose_period_confirm_dialog().is_success
    assert not op.ctx.controller.click.called


def test_locked_hosting_on_keyboard_falls_back_to_manual_without_toggling_any_hosting_button():
    op = operation(SuibianTempleAutoManage)
    op.ctx.controller.background_mode = False
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    op, op.last_screenshot, _ = frame('entry', op)
    op.check_hosting()
    assert op.ctx.controller.click.call_count == 1
    op, op.last_screenshot, _ = frame('manage-log-locked', op)
    op.check_hosting()
    op.round_by_find_and_click_area.assert_called_once()
    op, op.last_screenshot, _ = frame('entry', op)
    assert op.check_hosting().status == '未开启自动托管'
    assert op.ctx.controller.click.call_count == 1


def test_hosting_keeps_existing_state_on_both_input_modes():
    op = operation(SuibianTempleAutoManage)
    op, op.last_screenshot, rows = frame('entry', op)
    rows.append(ocr_row('自动托管中', 380, 410))
    assert op.check_hosting().status == auto_manage_step(op, op.last_screenshot).status == '自动托管中'
    assert not pressed(op) and not op.ctx.controller.click.called


def test_only_confirm_a_hosting_receipt_after_collecting_the_reward():
    op, screen, rows = frame('manage-log-locked')
    rows[:] = [ocr_row('获得奖励', 960, 481), ocr_row('确认', 960, 714)]
    screen[686:742, 810:1110] = (241, 202, 22)
    arrival_step(op, screen)
    assert pressed(op) == []
    rows[:] = [ocr_row('自动托管', 960, 481), ocr_row('领取收益', 960, 714)]
    arrival_step(op, screen)
    arrival_step(op, screen)
    assert pressed(op) == ['xbox_a']
    rows[:] = [ocr_row('获得奖励', 960, 481), ocr_row('确认', 960, 714)]
    arrival_step(op, screen)
    arrival_step(op, screen)
    assert pressed(op) == ['xbox_a', 'xbox_a']


@pytest.mark.parametrize('invalid', [0, -1, 1.5, '10', 'False', True, None])
def test_invalid_resource_settings_cannot_enable_spending(invalid):
    cfg = config(craft_quantity_limit=invalid, sales_restock_enabled=invalid, yum_cha_submit_enabled=invalid)
    assert cfg.craft_quantity_limit == 0
    assert cfg.sales_restock_enabled is cfg.yum_cha_submit_enabled is (invalid is True)


def test_app_shares_budget_between_workshop_and_yum_cha_then_resets(monkeypatch):
    app = operation(SuibianTempleApp)
    app.config = config(craft_quantity_limit=5)
    app.run_record, app.app_id = None, 'suibian_temple'
    app.ctx.run_context = SimpleNamespace(is_app_need_notify=lambda _: False)
    app.ctx.dispatch_event = Mock()
    app.handle_init()
    budget = app.craft_budget
    ctor = Mock()
    ctor.return_value.execute.return_value = app.op_success()
    module = 'zzz_od.application.suibian_temple.suibian_temple_app'
    monkeypatch.setattr(module + '.SuibianTempleYumChaSin', ctor)
    monkeypatch.setattr(module + '.SuibianTempleCraft', ctor)
    app.handle_yum_cha_sin_submit()
    budget.remaining -= 3
    app.handle_craft()
    assert ctor.call_count == 2
    assert all(call.kwargs['craft_budget'] is budget for call in ctor.call_args_list)
    assert app.craft_budget.remaining == 2
    app.handle_init()
    assert app.craft_budget is not budget and app.craft_budget.remaining == 5


def replace(rows, updates):
    for row in rows:
        row.data = updates.get(row.data, row.data)


def with_quantity(rows, quantity):
    for row in rows:
        if row.data.startswith('待制造'):
            row.data = f'待制造{quantity}'
        elif row.data.startswith('库存') and row.center.x > 1200:
            row.data = '库存211' + (f'+{quantity}' if quantity else '')
        elif row.center.y in (334, 335):
            if abs(row.center.x - 1539) < 15:
                row.data = f'444/{quantity * 20}'
            if abs(row.center.x - 1659) < 15:
                row.data = f'222/{quantity * 10}'
    replace(rows, {'355-2': '355-1'})


def twice(op, screen):
    craft_step(op, screen)
    return craft_step(op, screen)


def test_default_one_rechecks_stock_and_cost_after_wrapping_via_zero():
    op, screen, rows = frame('craft-list-craftable-focus')
    twice(op, screen)
    assert pressed(op) == ['xbox_dpad_right']
    with_quantity(rows, 0)
    twice(op, screen)
    assert pressed(op) == ['xbox_dpad_right', 'xbox_dpad_right']
    with_quantity(rows, 1)
    craft_step(op, screen)
    assert 'xbox_a' not in pressed(op)
    result = craft_step(op, screen)
    assert '适性符 × 1' in result.status
    assert op.craft_budget.remaining == 0 and pressed(op).count('xbox_a') == 1
    assert not op._craft_results
    twice(op, screen)
    assert pressed(op).count('xbox_a') == 1


def test_quantity_change_must_keep_the_same_item():
    op, screen, rows = frame('craft-list-craftable-focus')
    twice(op, screen)
    with_quantity(rows, 1)
    replace(rows, {'适性符2（可制造）': '雪芽钵16（可制造）', '适性符': '雪芽钵'})
    craft_step(op, screen)
    assert op._craft_done and pressed(op) == ['xbox_dpad_right', 'xbox_b']


def test_no_wrap_or_adjustment_exits_without_confirming_a_large_order():
    op, screen, _ = frame('craft-list-craftable-focus')
    for _ in range(28):
        if getattr(op, '_craft_done', False):
            break
        craft_step(op, screen)
    assert op._craft_done and pressed(op)[-1] == 'xbox_b'
    assert 'xbox_a' not in pressed(op)


@pytest.mark.parametrize('limit,buttons', [(0, ['xbox_b']), (1, ['xbox_dpad_down', 'xbox_b']),
                                         (10, ['xbox_dpad_down', 'xbox_b'])])
def test_craft_scroll_respects_limit_and_stops_on_a_repeated_item(limit, buttons):
    op, screen, rows = frame('craft-list-locked-focus', craft_drag_times=limit)
    for row in rows:
        row.data = row.data.replace('可制造', '不可制造')
    twice(op, screen)
    if limit:
        twice(op, screen)
    assert pressed(op) == buttons
    assert op.craft_budget.remaining == 1


@pytest.mark.parametrize('updates', [
    {'355-2': '1-2'}, {'355-2': '355'}, {'355-2': '355-0'},
    {'444/440': '439/440'}, {'222/220': '222/0'}, {'222/220': '222'},
    {'库存211+22': '库存211'}, {'库存211+22': '库存211+220'},
    {'开始制造': '调整计划'}, {'开始制造': '无法开始制造'},
])
def test_missing_or_conflicting_costs_and_other_actions_never_start(updates):
    op, screen, rows = frame('craft-list-craftable-focus', craft_budget=CraftBudget(22))
    replace(rows, updates)
    twice(op, screen)
    twice(op, screen)
    assert op._craft_done and pressed(op) == ['xbox_b']
    assert op.craft_budget.remaining == 22


def test_an_unread_material_slot_or_ambiguous_quantity_cannot_be_confirmed():
    _, _, rows = frame('craft-list-craftable-focus')
    assert read_craft_order(rows).materials == ((444, 440), (222, 220))
    rows.append(SimpleNamespace(data='待制造200', center=SimpleNamespace(x=1499, y=670)))
    assert read_craft_order(rows) is None
    rows.pop()
    for r in rows:
        if r.data in ('444/440', '222/220'):
            r.center = SimpleNamespace(x=1478 if r.data == '444/440' else 1718, y=335)
    assert read_craft_order(rows) is None
    rows.append(SimpleNamespace(data='88/20', center=SimpleNamespace(x=1598, y=335)))
    assert read_craft_order(rows).materials == ((444, 440), (88, 20), (222, 220))


def test_zero_budget_collects_finished_goods_and_never_opens_the_idle_slot():
    op, screen, _ = frame('craft-finished', craft_budget=CraftBudget(0))
    craft_step(op, screen)
    op, screen, _ = frame('craft-collected', op)
    craft_step(op, screen)
    op, screen, _ = frame('craft-idle-slot', op)
    twice(op, screen)
    assert pressed(op) == ['xbox_y', 'xbox_a', 'xbox_b']
    assert op._craft_results == ['制造收获']


def test_failed_delivery_never_retries_an_order():
    op, screen, _ = frame('craft-list-craftable-focus', craft_budget=CraftBudget(22))
    op.ctx.controller.btn_press.return_value = False
    assert twice(op, screen).is_fail
    twice(op, screen)
    assert not op._craft_results and pressed(op) == ['xbox_a']


def test_missing_idle_label_does_not_count_as_completed_start():
    op, screen, _ = frame('craft-list-craftable-focus', craft_budget=CraftBudget(22), _craft_last_idle=1)
    twice(op, screen)
    op, screen, rows = frame('craft-idle-slot', op)
    replace(rows, {'开工': '???'})
    for _ in range(5):
        craft_step(op, screen)
    assert op._craft_done and op._craft_results == ['开工结果未核验，跳过其余制造']


def mouse_op(cls, limit, name='craft-list-craftable-focus'):
    op = operation(cls)
    op.ctx.controller.background_mode = False
    op, op.last_screenshot, rows = frame(name, op, craft_budget=CraftBudget(limit), done_craft=False)
    return op, rows


def test_foreground_rechecks_after_adjustment_and_clicks_once():
    op, rows = mouse_op(SuibianTempleCraftDispatch, 1)
    op.click_start_crafting()
    op.click_start_crafting()
    assert op.ctx.controller.click.call_args.args[0].y == 725
    with_quantity(rows, 1)
    op.click_start_crafting()
    assert op.ctx.controller.click.call_count == 1
    assert op.click_start_crafting().is_success and op.done_craft
    op.click_start_crafting()
    assert op.ctx.controller.click.call_count == 2
    assert op.ctx.controller.click.call_args.args[0].y == 968
    assert op.craft_budget.remaining == 0


def test_foreground_skips_adjust_plan_and_does_not_change_existing_stock():
    op, rows = mouse_op(SuibianTempleCraftDispatch, 100)
    replace(rows, {'开始制造': '调整计划'})
    op.click_start_crafting()
    op.click_start_crafting()
    op.ctx.controller.click.assert_not_called()
    for cls in [SuibianTempleSalesStall, SuibianTempleYumChaSin]:
        op, _ = mouse_op(cls, 0)
        op.config, op.restock = config(), False
        assert op.execute().success
        op.ctx.controller.click.assert_not_called()


def test_foreground_zero_limit_still_collects_then_exits():
    op, _ = mouse_op(SuibianTempleCraft, 0, 'craft-finished')
    op.click_lets_go()
    frame('craft-collected', op)
    op.click_lets_go()
    frame('craft-idle-slot', op)
    assert op.click_lets_go().status == '已达制造上限'
    assert op.ctx.controller.click.call_count == 2


def ocr_row(label, x, y):
    return SimpleNamespace(data=label, center=SimpleNamespace(x=x, y=y))


def test_materials_merged_and_missing_minus_are_reread_in_independent_crops():
    op, screen, rows = frame('craft-list-craftable-focus')
    rows[:] = [r for r in rows if r.data not in ('355-2', '444/440', '222/220')]
    rows += [ocr_row('79019', 1275, 337), ocr_row('6352/63406352/6340', 1597, 334)]
    crops = {1243: [ocr_row('790', 1269, 336), ocr_row('19', 1305, 336)],
             1478: [ocr_row('6352/6340', 1536, 334)], 1598: [ocr_row('6352/6340', 1658, 334)]}
    op.ctx.ocr_service.get_ocr_result_list = lambda image, rect: crops.get(rect.x1, [])
    assert read_craft_order(rows, op, screen).materials == ((6352, 6340), (6352, 6340))
    crops[1478][0].data = '6352/634'
    assert read_craft_order(rows, op, screen) is None
    crops[1478][0].data = '6352/6340'
    crops[1243][1].data = '9'
    assert read_craft_order(rows, op, screen) is None


def test_short_manufacture_without_visible_deduction_still_counts_one_energy():
    op, screen, rows = frame('craft-list-craftable-focus')
    with_quantity(rows, 1)
    replace(rows, {'355-1': '790', '预计耗时 06分 36秒': '预计耗时00分12秒'})
    screen[328:349, 1243:1329] = 0
    screen[333:343, 1260:1280] = 245
    assert read_craft_order(rows, op, screen).energy == (790, 1)
    screen[333:343, 1302:1312] = (210, 0, 0)
    assert read_craft_order(rows, op, screen) is None


def period_fixture(*, enabled=True, enough=False, cls=None):
    # 取自 12 月 26 日的定期采办，A 在追踪上，Y 刷新每次消耗 200。
    op, screen, rows = frame('yum-cha-wishes', op=operation(cls) if cls else None)
    op.config = config(yum_cha_submit_enabled=enabled, yum_cha_sin_period_refresh=True)
    op.last_screenshot = screen
    rows[:] = [ocr_row(*line) for line in [
        ('定期采办', 1699, 132), ('邻里心愿', 1417, 137), ('周期内百通宝获取上限', 971, 221),
        ('0/5000', 1551, 222), ('竞品调研', 1401, 295), ('×180', 1722, 294),
        ('竞品调研', 844, 303), ('Q[订单-随便观货品]', 909, 341), ('订单材料', 891, 540),
        ('[随便观货品]相位桩、松烟釜、守一玄佩', 1487, 337),
        ('3/60', 1092, 589), ('3/60', 1092, 642), ('3/60', 1091, 697),
        ('1447371200', 973, 914), ('刷新30/30', 993, 968),
        ('追踪', 1294, 968), ('提交', 1574, 967), ('X' if enough else 'A', 1466 if enough else 1164, 969),
    ]]
    screen[290:390, 1188:1200] = screen[290:390, 1788:1801] = (248, 219, 0)
    screen[945:992, 1480:1680] = (240, 147, 19) if enough else (80, 80, 80)
    if enough:
        replace(rows, {'3/60': '70/60'})
    return op, screen, rows


def test_period_shortage_reads_three_costs_and_never_pays_to_refresh_or_tracks():
    op, screen, rows = period_fixture()
    order = read_period_order(rows, screen, gamepad=True)
    assert order.name == '竞品调研' and order.materials == ((3, 60),) * 3 and not order.sufficient
    for _ in range(4):
        yum_cha_step(op, screen)
    assert pressed(op) == ['xbox_dpad_down', 'xbox_b']
    replace(rows, {'刷新30/30': '免费刷新'})
    assert free_refresh_button(rows) is None
    replace(rows, {'1447371200': '免费'})
    assert free_refresh_button(rows).x == 993


@pytest.mark.parametrize('mode', ['off', 'unread', 'wrong-key', 'no-focus', 'wrong-title',
                                   'wish', 'busy', 'limit', 'one-short', 'would-empty'])
def test_period_never_submits_wrong_or_unverified_order(mode):
    op, screen, rows = period_fixture(enabled=mode != 'off', enough=True)
    if mode == 'unread':
        rows.pop(next(i for i, r in enumerate(rows) if r.data == '70/60'))
    elif mode == 'wrong-key':
        next(r for r in rows if r.data == 'X').center.x = 1164
    elif mode == 'no-focus':
        screen[290:390, 1188:1200] = 0
    elif mode == 'wrong-title':
        next(r for r in rows if r.data == '竞品调研').data = '老年社群'
    elif mode == 'wish':
        replace(rows, {'Q[订单-随便观货品]': '[订单-澄辉坪收集]'})
    elif mode == 'busy':
        screen[945:992, 1480:1680] = 0
    elif mode == 'limit':
        replace(rows, {'0/5000': '5000/5000'})
    elif mode == 'one-short':
        next(r for r in rows if r.data == '70/60').data = '59/60'
    elif mode == 'would-empty':
        next(r for r in rows if r.data == '70/60').data = '60/60'
    for _ in range(4):
        yum_cha_step(op, screen)
        if getattr(op, '_yum_result', None):
            break
    assert set(pressed(op)) <= {'xbox_b', 'xbox_dpad_down'} and pressed(op)[-1] == 'xbox_b'


def test_period_submits_only_once_then_waits_for_actual_progress():
    op, screen, rows = period_fixture(enough=True)
    yum_cha_step(op, screen)
    assert not pressed(op)
    for _ in range(3):
        yum_cha_step(op, screen)
    assert pressed(op) == ['xbox_x'] and not hasattr(op, '_yum_completed')
    replace(rows, {'0/5000': '180/5000'})
    yum_cha_step(op, screen)
    yum_cha_step(op, screen)
    assert pressed(op) == ['xbox_x', 'xbox_b']
    assert '已提交1单' in op._yum_result


def test_foreground_period_never_accepts_a_purchase_pop_up_or_unknown_confirmation():
    op, _, rows = period_fixture(enough=True, cls=SuibianTempleYumChaSin)
    op.done_procurement_list = []
    op.regular_procurement_submit()
    op.regular_procurement_submit()
    assert op.ctx.controller.click.call_count == 1
    assert op.ctx.controller.click.call_args.args[0].x == 1574
    rows[:] = [ocr_row('确认', 966, 735), ocr_row('刷新', 960, 381)]
    for _ in range(5):
        result = op.regular_procurement_submit()
    assert result.status == '提交结果未核验' and op.ctx.controller.click.call_count == 1


def sales_overview(op=None, *, enabled=True, started=False):
    op, screen, rows = frame('sales-picked', op, restock=enabled, _picked=True)
    rows[:] = [r for r in rows if r.center.y < 900]
    rows += [ocr_row(*line) for line in [
        ('库存不足', 446, 938), ('请前往制造', 446, 985), ('库存不足', 788, 938),
        ('请前往制造', 788, 985), ('EMPTY', 1472, 985), ('邦掌柜', 1792, 866),
    ]]
    if started:
        rows += [ocr_row('02分40秒', 1131, 934), ocr_row('03600/h', 1132, 986)]
    else:
        rows.append(ocr_row('开始售卖', 1130, 987))
    screen[700:1020] = 0
    screen[700:1020, 964:976] = screen[700:1020, 1284:1296] = (240, 239, 12)
    op.last_screenshot = screen
    return op, screen, rows


def sale_list(op):
    op, screen, rows = frame('craft-list-craftable-focus', op)
    rows[:] = [ocr_row(*line) for line in [
        ('3号货架', 238, 50), ('静笃护腕', 1499, 266), ('静笃护腕', 397, 351), ('5142/h', 643, 430),
        ('库存4', 209, 464), ('守一玄佩', 397, 542), ('4757/h', 644, 620), ('库存3', 210, 655),
        ('3600/h', 1481, 624), ('5142/h', 1690, 689), ('库存4', 1500, 794),
        ('预计售卖01分52秒', 1498, 901), ('开始售卖', 1507, 968),
    ]]
    screen[355:475, 92:104] = screen[355:475, 1140:1152] = (248, 219, 0)
    op.last_screenshot = screen
    return op, screen, rows


def test_sales_fills_an_empty_shelf_once_and_verifies_base_rate_with_unpowered_staff():
    op, screen, _ = sales_overview()
    sales_step(op, screen)
    assert pressed(op) == ['xbox_a']
    op, screen, _ = sale_list(op)
    sales_step(op, screen)
    assert pressed(op) == ['xbox_a']
    for _ in range(3):
        sales_step(op, screen)
    assert pressed(op) == ['xbox_a', 'xbox_a'] and not hasattr(op, '_sales_done')
    op, screen, _ = sales_overview(op, started=True)
    sales_step(op, screen)
    assert op._sales_done == '3号货架已上架静笃护腕 × 4'
    assert pressed(op) == ['xbox_a', 'xbox_a']


@pytest.mark.parametrize('label,changed', [
    ('3号货架', '1号货架'), ('开始售卖', '取消售卖'), ('库存4', '库存0'),
    ('库存4', '库存5'), ('静笃护腕', '雪芽钵'), ('5142/h', '0/h'), ('预计售卖01分52秒', '库存不足'),
])
def test_sales_preserves_existing_or_unverified_shelves(label, changed):
    op, screen, _ = sales_overview()
    sales_step(op, screen)
    op, screen, rows = sale_list(op)
    next(r for r in rows if r.data == label).data = changed
    for _ in range(4):
        sales_step(op, screen)
    assert '跳过补货' in op._sales_done and pressed(op) == ['xbox_a']


def test_sales_off_never_opens_an_empty_shelf_or_changes_staff():
    op, screen, _ = sales_overview(enabled=False)
    sales_step(op, screen)
    sales_step(op, screen)
    assert pressed(op) == ['xbox_b']


def test_foreground_sale_uses_the_same_shelf_and_offer_verification():
    op, _, _ = sales_overview(operation(SuibianTempleSalesStall))
    op.ctx.controller.background_mode = False
    op._on_sales_page = lambda: True
    assert op.click_choose_shelf_sell().status == '已选择空货架'
    sale_list(op)
    op.click_start_selling()
    assert op.ctx.controller.click.call_count == 1
    assert op.click_start_selling().is_success
    assert op.ctx.controller.click.call_count == 2
    sales_overview(op, started=True)
    assert op.verify_selling().is_success
    assert op._sales_pending is None
