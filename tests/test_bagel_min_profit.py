"""最低收益设置、物品价值 OCR 与安全箱价值核算。"""
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum as R
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.bagel_config import BagelConfig
from zzz_od.application.bagel.operation import extract
from zzz_od.application.bagel.operation.operation import BagelOperation
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.stats import BagelSafeLedger
from zzz_od.application.bagel.vision.item_value import (
    ItemWorth,
    parse_container_value,
    parse_item_header,
    read_container_value,
    read_item_worth,
)
from zzz_od.application.bagel.vision.item_vision import (
    ACTION_FILL,
    ACTION_SWAP,
    BagelSlotMark,
    choose_store_action,
)
from zzz_od.application.bagel.vision.slots import locate_result_centers


def _screen(name):
    return cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.png')), cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize('text,quantity,expected', [
    ('34201/1', 1, (3420, 1)),
    ('111601/1', 1, (11160, 1)),
    ('60002/9999', 2, (6000, 2)),
    ('180001/1', None, (18000, 1)),
    ('19241/999999999', 9241, (1, 9241)),
    ('600012/9999', 12, (6000, 12)),
])
def test_parse_glued_item_header_value_and_quantity(text, quantity, expected):
    assert parse_item_header(text, quantity) == expected


@pytest.mark.parametrize('text,quantity', [
    ('', 1), ('3420', 1), ('34201/1', 2), ('6000x2', 2), ('1/0', 1), ('not-a-number', 1),
    ('600012/9999', None), ('34202/1', None), ('34202/1', 2), ('34201/1', 0),
])
def test_parse_item_header_rejects_ambiguous_or_invalid_text(text, quantity):
    if text == '3420':
        assert parse_item_header(text, quantity) == (3420, 1)
    else:
        assert parse_item_header(text, quantity) is None


@pytest.mark.parametrize('text,expected', [('8420', 8420), ('12660', 12660), ('174945', 174945), ('0', 0)])
def test_parse_container_value(text, expected):
    assert parse_container_value(text) == expected


@pytest.mark.parametrize('text', ['', 'abc', '8420K', '-1'])
def test_parse_container_value_rejects_invalid(text):
    assert parse_container_value(text) is None


@pytest.mark.parametrize('name,unit,container', [
    ('p14-store-detail-live', 3420, 8420),
    ('p13-search-panel-live', 11160, 12660),
])
def test_real_ocr_reads_fixture_item_value_and_container_total(real_ocr, name, unit, container):
    screen = _screen(name)
    centers = locate_result_centers(screen, 2)
    assert centers is not None and len(centers) >= 1
    worth = read_item_worth(SimpleNamespace(ocr=real_ocr), screen, centers[0])
    assert worth == ItemWorth(unit_value=unit, count=1, total=unit)
    assert read_container_value(SimpleNamespace(ocr=real_ocr), screen) == container


@pytest.mark.parametrize('second,expected', [('3150011', None), ('315001/1', ItemWorth(31500, 1, 31500))])
def test_missing_quantity_separator_cannot_inflate_value(monkeypatch, second, expected):
    from zzz_od.application.bagel.vision import item_value, quantity
    monkeypatch.setattr(item_value, '_ocr_line', Mock(side_effect=['3150011', second]))
    monkeypatch.setattr(quantity, 'read_quantity', lambda *_: 1)
    assert read_item_worth(None, None, Point(1353, 245)) == expected


@pytest.mark.parametrize('name,price', [('perfume', 150000), ('card', 30000)])
def test_live_single_unit_header_recovers_missing_slash(monkeypatch, real_ocr, name, price):
    from zzz_od.application.bagel.vision import quantity
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[175:225, 760:1120] = _screen(f'price-{name}-header')
    monkeypatch.setattr(quantity, 'read_quantity', lambda *_: 1)
    assert read_item_worth(SimpleNamespace(ocr=real_ocr), screen, Point(1353, 245)) == ItemWorth(price, 1, price)


def test_selected_document_uses_shifted_full_width_quantity(real_ocr):
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[175:225, 760:1120] = _screen('price-document-header')
    screen[514:550, 214:304] = _screen('price-document-count')
    assert read_item_worth(SimpleNamespace(ocr=real_ocr), screen, Point(259, 490)) == ItemWorth(100000, 1, 100000)


def test_conflicting_shifted_quantities_reject_glued_header(monkeypatch):
    from zzz_od.application.bagel.vision import item_value, quantity
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[175:225, 760:1120] = _screen('price-document-header')
    monkeypatch.setattr(quantity, 'read_quantity', Mock(side_effect=[None, 1, 11]))
    monkeypatch.setattr(item_value, '_ocr_line', Mock(side_effect=['10000011', '10000011', '100000']))
    assert read_item_worth(None, screen, Point(259, 490)) is None


@pytest.mark.parametrize('variant', ['missing_slash', 'wrong_price', 'wrong_quantity', 'no_quantity'])
def test_glued_unit_header_requires_visual_agreement(monkeypatch, variant):
    from zzz_od.application.bagel.vision import item_value, quantity
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[175:225, 760:1120] = _screen('price-perfume-header')
    if variant == 'missing_slash':
        screen[190:214, 968:976] = 0
    value = {'wrong_quantity': 2, 'no_quantity': None}.get(variant, 1)
    monkeypatch.setattr(quantity, 'read_quantity', lambda *_: value)
    monkeypatch.setattr(item_value, '_ocr_line', Mock(side_effect=['15000011', '15000011',
                        '15000' if variant == 'wrong_price' else '150000']))
    assert read_item_worth(None, screen, Point(1353, 245)) is None


def test_narrow_quantity_rechecks_full_width_before_value_comparison():
    from zzz_od.application.bagel.vision.quantity import read_quantity
    ocr = Mock()
    ocr.run_ocr_single_line.side_effect = ['', '1', '12']
    ctx = SimpleNamespace(ocr=ocr)
    screen = _screen('p14-store-detail-live')
    assert read_quantity(ctx, screen, Point(360, 898)) == 1
    assert read_quantity(ctx, screen, Point(360, 898)) == 12
    assert [call.args[0].shape[:2] for call in ocr.run_ocr_single_line.call_args_list] == [
        (30, 90), (90, 270), (30, 90),
    ]


def test_result_scan_excludes_price_above_container_total(monkeypatch):
    from zzz_od.application.bagel.operation import store

    op = store.BagelStoreSafe(Mock())
    op._result_centers = (Point(1353, 245), Point(1453, 245))
    op._result_rows = lambda: 1
    marks = [BagelSlotMark(i, p, 'S', '战术道具') for i, p in enumerate(op._result_centers)]
    monkeypatch.setattr(store, 'pad_driven', lambda _: True)
    monkeypatch.setattr(store, 'read_container_value', lambda *_: 36500)
    monkeypatch.setattr(store, 'read_item_name', lambda *_: None)
    monkeypatch.setattr(store, 'read_item_worth', Mock(side_effect=[
        ItemWorth(3150011, 1, 3150011), ItemWorth(5000, 1, 5000),
    ]))
    monkeypatch.setattr(store, 'scan_grid_item_values',
                        lambda *_, value_reader, **kwargs: {i: value_reader(None, i) for i in range(2)})
    op._ensure_result_values(marks)
    assert [op._cached_result_value(mark) for mark in marks] == [None, 5000]


def test_value_ranking_prefers_verified_total_over_blueprint_priority():
    blueprint = BagelSlotMark(0, Point(10, 10), 'S', '蓝图')
    material = BagelSlotMark(1, Point(20, 20), 'A', '材料')
    unknown = BagelSlotMark(2, Point(30, 30), 'Z', '贵重物品')
    values = {0: 1000, 1: 5000, 2: None}
    choice = choose_store_action(
        [blueprint, material, unknown], [], [0], True,
        value_of=lambda mark: values.get(mark.index),
    )
    assert choice is not None and choice.kind == 'fill'
    assert choice.source_index == 1 and choice.dest_index == 0


def test_value_ranking_swap_requires_strict_value_gain():
    safe = BagelSlotMark(0, Point(10, 10), 'A', '材料')
    candidate = BagelSlotMark(1, Point(20, 20), 'A', '材料')
    safe_values = {0: 5000}
    assert choose_store_action(
        [candidate], [safe], [], True,
        value_of=lambda mark: {1: 6000}.get(mark.index),
        safe_value_of=lambda mark: safe_values.get(mark.index),
    ).kind == 'swap'
    assert choose_store_action(
        [candidate], [safe], [], True,
        value_of=lambda mark: {1: 5000}.get(mark.index),
        safe_value_of=lambda mark: safe_values.get(mark.index),
    ) is None


def test_ledger_accumulates_stack_value_and_marks_unknown():
    ledger = BagelSafeLedger()
    ledger.start_transfer(0, ('材料', 'A'), action=ACTION_FILL)
    ledger.confirm_transfer(value=3000)
    ledger.start_transfer(1, ('贵重物品', 'S'), action=ACTION_FILL)
    ledger.confirm_transfer(value=1000)
    assert ledger.loot_value() == (4000, True)

    ledger.start_transfer(0, ('材料', 'A'), action='stack')
    ledger.confirm_transfer(value=2000)
    assert ledger.slot_values[0] == 5000
    assert ledger.loot_value() == (6000, True)

    ledger.start_transfer(1, ('装备', 'A'), action=ACTION_SWAP)
    ledger.confirm_transfer(value=None)
    assert ledger.loot_value() == (5000, False)
    assert ledger.report()[0].value == 5000 and ledger.report()[1].value is None


def test_record_visible_items_preserves_verified_values_and_clears_empty_slot():
    ledger = BagelSafeLedger()
    ledger.start_transfer(0, ('材料', 'A'), action=ACTION_FILL)
    ledger.confirm_transfer(value=3000)
    ledger.start_transfer(1, ('贵重物品', 'S'), action=ACTION_FILL)
    ledger.confirm_transfer(value=None)
    ledger.record_visible_items({0: ('材料', 'A', None), 1: ('贵重物品', 'S', None)})
    assert ledger.loot_value() == (3000, False)
    ledger.record_visible_items({0: ('材料', 'A', None)})
    assert ledger.loot_value() == (3000, True)
    ledger.record_visible_items({0: ('装备', 'B', None)})
    assert ledger.loot_value() == (0, False)


@pytest.mark.parametrize('kind,quality,name', [
    ('装备', 'A', '旧物'), ('材料', 'S', '旧物'), ('材料', 'A', '新物'),
])
def test_changed_safe_item_cannot_inherit_the_previous_value(kind, quality, name):
    ledger = BagelSafeLedger()
    ledger.remember_slot(0, '材料', 'A', 9000, name='旧物')
    ledger.remember_slot(0, kind, quality, None, name=name)
    assert ledger.loot_value() == (0, False)
    assert ledger.slot_value(0, kind, quality) is None


def test_changed_stack_quantity_or_name_invalidates_prior_total():
    ledger = BagelSafeLedger()
    ledger.remember_slot(0, '材料', 'A', 9000, name='旧物')
    ledger.start_transfer(0, ('材料', 'A'), action=ACTION_FILL, name='另一件')
    ledger.confirm_transfer(value=2000)
    assert ledger.loot_value() == (2000, True)
    ledger.record_visible_items({0: ('材料', 'A', 2)})
    ledger.record_visible_items({0: ('材料', 'A', 1)})
    assert ledger.loot_value() == (0, False)


@pytest.fixture
def app(monkeypatch):
    cfg = SimpleNamespace(
        is_record=False, is_red_collection=False, blueprint_priority=True, uses_loadout=False, is_keycard=False,
        min_profit=0, max_consecutive_failures=5, max_success_rounds=0, sell_interval=5,
    )
    app = bagel_app.BagelApp(_operation('困难').ctx, cfg, None)
    app._after_round_wait = Mock()
    app._record_round_income = Mock()
    app._settle_warehouse = Mock()
    app._round_needs_organize = False
    app._round_pickup_presses = 0
    app._init_network()
    app._current_node = app._node_map['正常局退出']
    app._previous_round_result = OperationRoundResult(R.SUCCESS, status=BagelRouteWalker.STATUS_DONE)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', Mock())
    monkeypatch.setattr(bagel_app, 'BagelExit', Mock())
    monkeypatch.setattr(extract, 'BagelExtract', Mock())
    return app


def _ledger(*values):
    ledger = BagelSafeLedger()
    for slot, value in enumerate(values):
        ledger.start_transfer(slot, ('材料', 'A'), action=ACTION_FILL)
        ledger.confirm_transfer(value=value)
    return ledger


@pytest.mark.parametrize('values,contains', [
    ((4000, 5000), '低于最低收益'),
    ((None, 5000), '未核实价值'),
])
def test_min_profit_blocks_exit_and_preserves_scene(app, values, contains):
    app.config.min_profit = 10_000
    app._round_ledger = _ledger(*values)
    result = app.exit_after_success()
    assert result.is_fail and result.status == app.STATUS_MIN_PROFIT
    assert contains in (result.data or '')
    bagel_app.BagelExit.assert_not_called()
    extract.BagelExtract.assert_not_called()
    app._record_round_income.assert_not_called()
    app._settle_warehouse.assert_not_called()


@pytest.mark.parametrize('target', ['min_profit', 'target_profit'])
def test_unverified_profit_only_rechecks_tracked_safe_items_before_exit(app, target):
    app.ctx.controller.background_mode = True
    setattr(app.config, target, 5000)
    app._round_ledger = _ledger(2000, None)
    def verify():
        app._round_ledger.remember_slot_value(1, 5500)
        return OperationResult(True, '背包整理完成')

    bagel_app.BagelOrganizeBackpack.return_value.execute.side_effect = verify
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已退出')
    assert app.exit_after_success().is_success
    assert bagel_app.BagelOrganizeBackpack.call_args.kwargs['verify_safe_only'] is True
    assert app._round_ledger.loot_value() == (7500, True)


def test_min_profit_allows_exit_when_safe_value_meets_target(app):
    app.config.min_profit = 9000
    app._round_ledger = _ledger(4000, 5000)
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已退出')
    result = app.exit_after_success()
    assert result.is_success
    bagel_app.BagelExit.assert_called_once_with(app.ctx, settlement_only=False)


def test_min_profit_gate_also_runs_before_extract(app):
    app.config.uses_loadout = True
    app.config.min_profit = 9000
    app._round_ledger = _ledger(1000)
    result = app.exit_after_success()
    assert result.is_fail and result.status == app.STATUS_MIN_PROFIT and '未撤离' in (result.data or '')
    extract.BagelExtract.assert_not_called()

    app._round_ledger = _ledger(9000)
    extract.BagelExtract.return_value.execute.return_value = OperationResult(True, '撤离成功')
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已继续结算')
    result = app.exit_after_success()
    assert result.is_success
    extract.BagelExtract.assert_called_once_with(app.ctx, combat=None, budget=None, recovery=None)


def test_min_profit_missing_ledger_blocks_when_target_enabled(app):
    app.config.min_profit = 1
    app._round_ledger = None
    result = app.exit_after_success()
    assert result.is_fail and result.status == app.STATUS_MIN_PROFIT
    assert '无法核实' in (result.data or '')


def test_min_profit_does_not_block_time_low_emergency_exit(app):
    app.config.min_profit = 10_000
    app._round_ledger = _ledger(1000)
    app._previous_round_result = OperationRoundResult(
        R.FAIL, status=BagelRouteWalker.STATUS_TIME_LOW,
    )
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已退出')
    result = app.exit_after_success()
    assert result.is_success
    bagel_app.BagelExit.assert_called_once()


def test_min_profit_config_defaults_roundtrip_and_validation():
    cfg = BagelConfig(0, 'one_dragon')
    old = cfg.min_profit
    try:
        assert old >= 0
        cfg.min_profit = 12345
        assert BagelConfig(0, 'one_dragon').min_profit == 12345
        with pytest.raises(ValueError):
            cfg.min_profit = -1
        with pytest.raises(ValueError):
            cfg.min_profit = 100_000_000
        cfg.min_profit = 0
        assert BagelConfig(0, 'one_dragon').min_profit == 0
    finally:
        cfg.min_profit = old


def test_min_profit_option_metadata_and_label():
    from src.tasks.app_option_ui import OPTION_LABELS
    from zzz_od.application.app_options_data import APP_OPTIONS

    metadata = next(item for item in APP_OPTIONS if item['app_id'] == 'bagel')
    option = next(item for item in metadata['options'] if item['key'] == 'min_profit')
    assert option == {'key': 'min_profit', 'type': 'int', 'default': 0}
    assert OPTION_LABELS['min_profit'] == '最低收益'


def test_verified_subtotal_meets_target_even_with_unknown_extra_item(app):
    app.config.min_profit = 3000
    app._round_ledger = _ledger(3420, None)
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已退出')
    result = app.exit_after_success()
    assert result.is_success
    bagel_app.BagelExit.assert_called_once_with(app.ctx, settlement_only=False)


def test_target_profit_accumulates_verified_safe_value_and_ignores_success_cap(app):
    app.config.target_profit = 12_000
    app.config.max_success_rounds = 1
    app.success_rounds = 1
    app._round_ledger = _ledger(4000, 5000)
    app._credit_round_profit()
    assert app.earned_profit == 9000
    app._credit_round_profit()
    assert app.earned_profit == 9000
    result = app.decide_success_rounds()
    assert result.is_success and result.status == '继续入场'

    app._round_profit_credited = False
    app._round_ledger = _ledger(None, 5000)
    app._credit_round_profit()
    assert app.earned_profit == 14_000
    result = app.decide_success_rounds()
    assert result.is_success and '目标收益' in result.status
    assert result.status != '继续入场'


def test_settle_credits_target_profit_only_for_nonempty_deposit(app):
    from zzz_od.application.bagel.operation.deposit import BagelDeposit

    app.config.target_profit = 2500
    app._round_ledger = _ledger(2500)
    app._settle_warehouse.return_value = OperationResult(True, BagelDeposit.STATUS_DONE)
    assert app.settle().is_success
    assert app.earned_profit == 2500

    app._round_profit_credited = False
    app._round_ledger = _ledger(1000)
    app._settle_warehouse.return_value = OperationResult(True, BagelDeposit.STATUS_EMPTY)
    assert app.settle().is_success
    assert app.earned_profit == 2500


@pytest.mark.parametrize('source', ['unknown', 'untracked', 'missing'])
def test_target_profit_stops_after_consecutive_deposits_with_no_progress(app, source):
    from zzz_od.application.bagel.operation.deposit import BagelDeposit

    app.config.target_profit = 50_000
    app.config.max_consecutive_failures = 2
    app._settle_warehouse.return_value = OperationResult(True, BagelDeposit.STATUS_DONE)
    app._pick_card_in_warehouse = Mock()
    app._round_ledger = {'unknown': _ledger(None), 'untracked': _ledger(), 'missing': None}[source]
    assert app.settle().is_success
    app._credit_round_profit()
    assert app.decide_success_rounds().status == '继续入场'
    app._round_profit_credited = False
    assert app.settle().is_success
    result = app.decide_success_rounds()
    assert result.is_fail and '连续 2 次入仓' in result.status
    assert app.earned_profit == 0 and app.success_rounds == 2
    app._pick_card_in_warehouse.assert_called_once_with()


def test_positive_income_resets_unverified_deposit_streak(app):
    app.config.target_profit = 50_000
    app.config.max_consecutive_failures = 2
    for value in (None, 2_000, None):
        app._round_profit_credited = False
        app._round_ledger = _ledger(value)
        app._credit_round_profit()
        assert app.decide_success_rounds().status == '继续入场'
    assert app.earned_profit == 2_000


@pytest.mark.parametrize('mode,completed,confirmed,carried,expected', [
    ('safe', True, True, 2, 4),
    ('warehouse', True, True, 2, 0),
    ('warehouse', True, False, 2, 4),
    ('warehouse', False, False, 2, 4),
    ('safe', False, False, None, 2),
    ('safe', False, False, -1, 2),
    ('safe', False, False, True, 2),
])
def test_craft_budget_counts_only_retained_disks(app, monkeypatch, mode, completed, confirmed, carried, expected):
    app.config.auto_craft_disk = True
    app.config.sell_mode = mode
    app.config.active_sell_items = {}
    app._carried_disks = 2
    factory = Mock()
    monkeypatch.setattr(bagel_app, 'BagelSettleWarehouse', factory)
    monkeypatch.setattr(bagel_app, '_warehouse_clean_plan', lambda _: (True, ()))
    factory.return_value.execute.return_value = OperationResult(True, bagel_app.BagelDeposit.STATUS_DONE, data={
        'sale_completed': completed, 'sale_confirmed': confirmed, 'carried_s_disks': carried,
    })
    assert bagel_app.BagelApp._settle_warehouse(app).success
    assert factory.call_args.kwargs['count_carried_disks'] is True
    assert app._carried_disks == expected


@pytest.mark.parametrize('cause', ['ready', 'disabled', 'few', 'timeout', 'stalled', 'return_failure'])
def test_return_only_authorizes_crafting_current_deposits(app, monkeypatch, cause):
    app.config.auto_craft_disk = cause != 'disabled'
    app._carried_disks = 2 if cause == 'few' else 8
    app._record_route = Mock()
    app._time_limit_reason = Mock(return_value='超时' if cause == 'timeout' else None)
    app._profit_stalled = Mock(return_value=cause == 'stalled')
    factory = Mock()
    go_back = Mock()
    go_back.return_value.execute.return_value = OperationResult(cause != 'return_failure', '返回')
    factory.return_value.execute.return_value = OperationResult(True, '完成')
    monkeypatch.setattr(bagel_app, 'BagelCraftDisk', factory)
    monkeypatch.setattr(bagel_app, 'BagelReturn', go_back)
    assert app.return_after_success().is_success == (cause != 'return_failure')
    if cause == 'ready':
        factory.assert_called_once_with(app.ctx, max_crafts=2)
        assert app._carried_disks == 0
    else:
        factory.assert_not_called()


def test_target_profit_config_roundtrip_validation_and_metadata():
    from src.tasks.app_option_ui import OPTION_LABELS
    from zzz_od.application.app_options_data import APP_OPTIONS

    cfg = BagelConfig(0, 'one_dragon')
    old = cfg.target_profit
    try:
        assert old >= 0
        cfg.target_profit = 12345
        assert BagelConfig(0, 'one_dragon').target_profit == 12345
        with pytest.raises(ValueError):
            cfg.target_profit = -1
        with pytest.raises(ValueError):
            cfg.target_profit = 100_000_000
        cfg.target_profit = 0
        assert BagelConfig(0, 'one_dragon').target_profit == 0
    finally:
        cfg.target_profit = old
    metadata = next(item for item in APP_OPTIONS if item['app_id'] == 'bagel')
    option = next(item for item in metadata['options'] if item['key'] == 'target_profit')
    assert option == {'key': 'target_profit', 'type': 'int', 'default': 0}
    assert OPTION_LABELS['target_profit'] == '目标收益'


def test_safe_progress_shows_round_and_cumulative_target():
    from zzz_od.application.bagel.status import safe_progress

    ledger = _ledger(4000, 5000)
    text = safe_progress(ledger, 5000, earned=6000, target_total=15_000)
    assert '9.0K / 目标 5.0K' in text
    assert '累计 15.0K / 目标 15.0K 已达标' in text
    ledger.remember_slot(2, '贵重物品', 'Z', 7000, name='红品')
    assert ledger.slot_value(2, '贵重物品', 'Z') == 7000
    assert ledger.loot_value() == (16_000, True)
    ledger.clear_slot(2)
    assert ledger.slot_value(2, '贵重物品', 'Z') is None
    assert ledger.loot_value() == (9000, True)
