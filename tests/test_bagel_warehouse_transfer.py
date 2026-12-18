"""回放结算仓库画面，核对撤离带出的普通背包和安全箱。"""
from unittest.mock import Mock

import cv2
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R

from test_bagel_entry_navigation import FIXTURES, _operation, _rows, _show, real_ocr  # noqa: F401
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.operation import deposit, settle, store_carried
from zzz_od.application.bagel.operation.deposit import BagelDeposit
from zzz_od.application.bagel.operation.store_carried import BagelStoreCarried, read_carried_backpack
from zzz_od.application.bagel.vision.screen import parse_capacity_pair
from zzz_od.application.bagel.vision.slots import SafeSlotIndices


@pytest.mark.parametrize('text', ['全部(1/1)全部(155/210)', '1/2/3', '-1/15', '0/0', '2.5/15', '7/15.5'])
def test_warehouse_capacity_rejects_ambiguous_or_invalid_numbers(text):
    assert parse_capacity_pair(text) is None


@pytest.mark.parametrize('frame', ['p9-run-warehouse', 'p9-run-warehouse-169'])
def test_warehouse_backpack_recorded_rows(frame):
    op = _operation('常规')
    _show(op, frame)
    assert read_carried_backpack(op.ctx, op.last_screenshot) == (0, 15)


@pytest.mark.parametrize('frame', ['p9-run-warehouse', 'p9-run-warehouse-169',
                                   'p13-warehouse-live', 'p21-settlement-warehouse-deposit'])
def test_warehouse_backpack_real_ocr(real_ocr, frame):
    op = _operation('常规')
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / f'{frame}.png')), cv2.COLOR_BGR2RGB)
    assert read_carried_backpack(op.ctx, screen) == (0, 15)


@pytest.mark.parametrize('text, expected', [
    ('背包（50/50）', (50, 50)), ('活动背包（0/5）', None), ('背包（51/50）', None),
    ('背包（0/15） 2/5', None), ('0/15', None), ('背包', None),
])
def test_backpack_capacity_only_from_unambiguous_normal_backpack(text, expected):
    op = _operation('常规')
    _rows(op, [{'text': text, 'rect': [200, 293, 182, 47]}])
    assert read_carried_backpack(op.ctx, None) == expected


@pytest.fixture
def warehouse(monkeypatch):
    op = BagelDeposit(_operation('常规').ctx, return_on_remaining=True)
    op._after_round_wait = Mock()
    op._close_settlement_notice = Mock(return_value=None)
    op._warehouse_ready = Mock(return_value=True)
    op._safe_count = Mock(return_value=0)
    op._warehouse_pair = Mock(return_value=(27, 70))
    monkeypatch.setattr(deposit, 'read_carried_backpack', Mock(return_value=(3, 15)))
    op.last_screenshot_time = 1
    return op


@pytest.mark.parametrize('safe', [0, 1])
def test_backpack_included_in_deposit_and_pending_until_both_empty(warehouse, safe):
    op = warehouse
    op._safe_count.return_value = safe
    assert op.prepare_and_click().status == '放入仓库'
    op.last_screenshot_time += 1
    op._safe_count.return_value = 0
    deposit.read_carried_backpack.return_value = (2, 15)
    assert op.confirm_cleared().result == R.WAIT
    op.last_screenshot_time += 1
    deposit.read_carried_backpack.return_value = (0, 15)
    result = op.confirm_cleared()
    assert result.status == op.STATUS_DONE and result.data['moved'] == safe + 3
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=deposit.DEPOSIT_PAD_HOLD_SECONDS)


def test_unreadable_backpack_never_enters_warehouse(warehouse):
    deposit.read_carried_backpack.return_value = None
    assert warehouse.prepare_and_click().result == R.RETRY
    warehouse.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('stamp', [None, 0, -1, True, '3', float('nan'), float('inf')])
def test_invalid_deposit_stamp_neither_clicks_nor_confirms(warehouse, stamp):
    warehouse.last_screenshot_time = stamp
    assert warehouse.prepare_and_click().result == R.WAIT
    warehouse.ctx.controller.btn_press.assert_not_called()
    warehouse.last_screenshot_time = 1
    assert warehouse.prepare_and_click().is_success
    warehouse.last_screenshot_time = stamp
    deposit.read_carried_backpack.return_value = (0, 15)
    assert warehouse.confirm_cleared().result == R.WAIT
    assert warehouse._deposit_frame == 1
    warehouse.last_screenshot_time = 2
    assert warehouse.confirm_cleared().status == BagelDeposit.STATUS_DONE
    warehouse.ctx.controller.btn_press.assert_called_once()


@pytest.mark.parametrize('pad', [True, False])
@pytest.mark.parametrize('interruption', ['pause', 'stop', 'switch'])
def test_interrupted_warehouse_read_cannot_deposit_or_repeat(warehouse, pad, interruption):
    warehouse.ctx.controller.background_mode = pad
    warehouse.return_on_remaining = False
    warehouse.round_by_find_and_click_area = Mock()

    def interrupt():
        if interruption == 'pause':
            warehouse.handle_pause()
            warehouse.handle_resume()
        elif interruption == 'stop':
            warehouse.ctx.run_context.is_context_running = False
        else:
            warehouse.ctx.controller.background_mode = not warehouse.ctx.controller.background_mode
        return 27, 70

    warehouse._warehouse_pair.side_effect = interrupt
    assert warehouse.prepare_and_click().result == R.WAIT
    warehouse.last_screenshot_time += 1
    warehouse.warehouse_before, warehouse._capacity_before = 27, 70
    assert warehouse.confirm_cleared().result == R.WAIT
    warehouse.ctx.controller.btn_press.assert_not_called()
    warehouse.round_by_find_and_click_area.assert_not_called()
    warehouse.ctx.controller.click.assert_not_called()


def test_keyboard_deposit_rechecks_pause_after_reading_button(monkeypatch, warehouse):
    warehouse.ctx.controller.background_mode = False

    def interrupted_read(op, name):
        op.handle_pause()
        op.handle_resume()
        return (300, 1025)

    monkeypatch.setattr(deposit, 'warehouse_button_center', interrupted_read)
    assert warehouse.prepare_and_click().result == R.WAIT
    warehouse.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('interruption', [None, 0, -1, True, '2', float('nan'), float('inf'), 1, 'pause'])
def test_startup_deposit_requires_two_fresh_reads_after_interruption(monkeypatch, warehouse, interruption):
    op = BagelStoreCarried(warehouse.ctx)
    op._after_round_wait = Mock()
    op.ctx.controller.background_mode = False
    monkeypatch.setattr(store_carried, 'warehouse_sale_state', Mock(return_value=None))
    monkeypatch.setattr(store_carried, 'read_area', Mock(return_value='全部(30/70)'))
    monkeypatch.setattr(store_carried, 'read_carried_backpack', Mock(return_value=(2, 15)))
    monkeypatch.setattr(store_carried, 'inspect_safe_slots', Mock(return_value=SafeSlotIndices((), (0, 1), (2, 3, 4))))

    def button(operation, name):
        if interruption == 'pause' and operation.last_screenshot_time == 2:
            operation.handle_pause()
            operation.handle_resume()
        return (300, 1025)

    monkeypatch.setattr(store_carried, 'warehouse_button_center', button)
    for stamp in (1, 2 if interruption == 'pause' else interruption, 3):
        op.last_screenshot_time = stamp
        assert op.store_next().result == R.WAIT
        op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time = 4
    assert op.store_next().result == R.WAIT
    op.ctx.controller.click.assert_called_once_with((300, 1025))


@pytest.mark.parametrize('counts, expected', [(None, R.RETRY), ((0, 20), R.RETRY), ((4, 15), R.FAIL)])
def test_backpack_uncertain_or_increased_never_means_stored(warehouse, counts, expected):
    assert warehouse.prepare_and_click().is_success
    warehouse.last_screenshot_time += 1
    deposit.read_carried_backpack.return_value = counts
    assert warehouse.confirm_cleared().result == expected
    warehouse.ctx.controller.btn_press.assert_called_once()


def test_unchanged_inventory_with_room_never_triggers_early_sale(warehouse):
    warehouse._safe_count.return_value = 1
    assert warehouse.prepare_and_click().is_success
    for _ in range(warehouse.REMAINING_CONFIRM_FRAMES_NOT_FULL):
        warehouse.last_screenshot_time += 1
        result = warehouse.confirm_cleared()
    assert result.result == R.FAIL and '仓库未满' in result.status
    warehouse.ctx.controller.btn_press.assert_called_once()


def test_full_warehouse_preserves_backpack_until_explicit_cleanup(warehouse):
    warehouse._warehouse_pair.return_value = (70, 70)
    assert warehouse.prepare_and_click().is_success
    for _ in range(warehouse.REMAINING_CONFIRM_FRAMES):
        warehouse.last_screenshot_time += 1
        result = warehouse.confirm_cleared()
    assert result.status == BagelDeposit.STATUS_FULL
    assert result.data == {'safe_count': 0, 'backpack_count': 3, 'moved': 0}
    op = settle.BagelSettleWarehouse(warehouse.ctx, auto_clean=False)
    op._deposit = Mock(return_value=Mock(success=True, status=result.status, data=result.data))
    assert op.deposit_first().result == R.FAIL
    assert not op.retry_deposit


@pytest.mark.parametrize('backpack, safe', [((1, 15), ()), (None, ()), ((0, 15), (1,))])
def test_inconsistent_deposit_never_enables_sale_or_exit(monkeypatch, backpack, safe):
    op = settle.BagelSettleWarehouse(_operation('常规').ctx, auto_clean=True)
    op._after_round_wait = Mock()
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(return_value=(70, 70))
    op.deposit_status = BagelDeposit.STATUS_DONE
    monkeypatch.setattr(settle, 'read_carried_backpack', Mock(return_value=backpack))
    monkeypatch.setattr(settle, 'safe_occupied_indices', Mock(return_value=safe))
    monkeypatch.setattr(settle, 'BagelCleanWarehouse', Mock())
    assert op.clean_after_deposit().result == R.FAIL
    assert op.verify_warehouse_capacity().result == R.FAIL
    assert not op.retry_deposit
    settle.BagelCleanWarehouse.assert_not_called()


@pytest.mark.parametrize('data', [None, {}, {'safe_count': 1}, {'safe_count': 0, 'backpack_count': 0},
                                  {'safe_count': -1, 'backpack_count': 2, 'moved': 0},
                                  {'safe_count': 1, 'backpack_count': 0},
                                  {'safe_count': 1, 'backpack_count': 0, 'moved': True},
                                  {'safe_count': 1, 'backpack_count': 0, 'moved': -1}])
def test_unverified_remaining_counts_never_enable_early_sale(data):
    op = settle.BagelSettleWarehouse(_operation('常规').ctx, auto_clean=True)
    op._deposit = Mock(return_value=Mock(success=True, status=BagelDeposit.STATUS_FULL, data=data))
    assert op.deposit_first().result == R.FAIL
    assert not op.retry_deposit


@pytest.mark.parametrize('backpack, safe', [(2, ()), (0, (1,)), (2, (1,))])
def test_verified_remaining_triggers_one_configured_sale_and_one_retry(monkeypatch, backpack, safe):
    group = ('筛选-其他', '筛选-C')
    op = settle.BagelSettleWarehouse(_operation('常规').ctx, auto_clean=True, sell_due=False, filter_groups=(group,))
    op._after_round_wait = Mock()
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(return_value=(70, 70))
    op._deposit = Mock(side_effect=[
        Mock(success=True, status=BagelDeposit.STATUS_FULL,
             data={'safe_count': len(safe), 'backpack_count': backpack, 'moved': 0}),
        Mock(success=True, status=BagelDeposit.STATUS_DONE),
    ])
    monkeypatch.setattr(settle, 'read_carried_backpack', Mock(side_effect=[(backpack, 15), (0, 15)]))
    monkeypatch.setattr(settle, 'safe_occupied_indices', Mock(side_effect=[safe, ()]))
    clean = Mock(STATUS_DONE='完成', STATUS_SKIPPED='跳过')
    clean.return_value.execute.return_value = Mock(success=True, status=clean.STATUS_DONE, data={'sale_coins': 5})
    monkeypatch.setattr(settle, 'BagelCleanWarehouse', clean)
    assert op.deposit_first().is_success
    assert op.clean_after_deposit().is_success
    assert op.deposit_after_sale().is_success
    assert op.verify_warehouse_capacity().data == {'sale_completed': True, 'sale_coins': 5}
    clean.assert_called_once_with(op.ctx, group, allow_safe_items=bool(safe))
    assert op._deposit.call_count == 2
    op._deposit.assert_called_with()
    assert op.deposit_after_sale().status == BagelDeposit.STATUS_DONE
    assert op._deposit.call_count == 2


def test_retry_requires_completed_cleanup_and_stops_after_one_attempt(warehouse):
    op = settle.BagelSettleWarehouse(warehouse.ctx, auto_clean=True)
    op._after_round_wait = Mock()
    op._deposit = Mock(return_value=op.op_success(BagelDeposit.STATUS_FULL, {
        'safe_count': 0, 'backpack_count': 3, 'moved': 0,
    }))
    assert op.deposit_first().is_success
    assert op.deposit_after_sale().is_fail
    op._deposit.assert_called_once()
    op.sale_completed = True
    assert op.deposit_after_sale().is_fail
    assert op.deposit_after_sale().is_fail
    assert op._deposit.call_count == 2


@pytest.mark.parametrize('moved', [0, 2])
@pytest.mark.parametrize('starting', [True, False])
def test_empty_retry_counts_only_the_items_actually_deposited(monkeypatch, warehouse, moved, starting):
    """首次批量入仓后剩一格，清理把这一格卖完，重试不应再点空包。"""
    if starting:
        transfer = BagelStoreCarried(warehouse.ctx, return_on_remaining=True)
        transfer.before_counts = (moved, 1, 70 - moved, 15, 70)
        first = transfer.confirm_transfer((0, 1, 70, 15, 70))
    else:
        warehouse._safe_count.return_value = 1
        warehouse._warehouse_pair.return_value = (70 - moved, 70)
        deposit.read_carried_backpack.return_value = (moved, 15)
        assert warehouse.prepare_and_click().is_success
        warehouse._warehouse_pair.return_value = (70, 70)
        deposit.read_carried_backpack.return_value = (0, 15)
        for _ in range(warehouse.REMAINING_CONFIRM_FRAMES):
            warehouse.last_screenshot_time += 1
            first = warehouse.confirm_cleared()
    assert first.is_success and first.status == BagelDeposit.STATUS_FULL
    assert first.data == {'moved': moved, 'backpack_count': 0, 'safe_count': 1}

    op = settle.BagelSettleWarehouse(warehouse.ctx, True, sell_due=False, starting=starting,
                                    filter_groups=(('筛选-其他', '筛选-C'),))
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(return_value=(70, 70))
    monkeypatch.setattr(settle, 'read_carried_backpack', Mock(return_value=(0, 15)))
    monkeypatch.setattr(settle, 'safe_occupied_indices', Mock(side_effect=[(0,), ()]))
    clean = Mock(STATUS_DONE='完成', STATUS_SKIPPED='跳过')
    clean.return_value.execute.return_value = op.op_success(clean.STATUS_DONE, data={'sale_coins': 5})
    monkeypatch.setattr(settle, 'BagelCleanWarehouse', clean)
    outcomes = iter([op.op_success(first.status, first.data), op.op_success(BagelDeposit.STATUS_EMPTY, {'moved': 0})])

    def deposit_round(current):
        assert current.return_on_remaining and not current.click_when_empty
        return next(outcomes)

    monkeypatch.setattr(BagelStoreCarried if starting else BagelDeposit, 'execute', deposit_round)
    assert op.deposit_first().is_success
    assert op.clean_after_deposit().is_success
    assert op.deposit_after_sale().is_success
    assert next(outcomes, None) is None
    result = op.verify_warehouse_capacity()
    assert result.status == (BagelDeposit.STATUS_DONE if moved else BagelDeposit.STATUS_EMPTY)
    if not starting:
        app = bagel_app.BagelApp(warehouse.ctx, Mock(max_success_rounds=1, is_keycard=False), None)
        app._settle_warehouse = Mock(return_value=app.op_success(result.status, result.data))
        app._stats = Mock()
        assert app.settle().is_success
        assert app.success_rounds == int(moved > 0)
        assert app.empty_rounds == int(moved == 0)
