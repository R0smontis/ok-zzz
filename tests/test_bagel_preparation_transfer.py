"""备战仓库纯手柄转存的离线模拟。长按时长取自结算仓库，未在备战仓库实测。"""
from unittest.mock import Mock

import cv2
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation import bagel as nav
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation import store_carried as storage
from zzz_od.application.bagel.vision.slots import SafeSlotIndices, WAREHOUSE_SAFE_CENTERS


ONE = SafeSlotIndices((0,), (1,), (2, 3, 4))
EMPTY = SafeSlotIndices((), (0, 1), (2, 3, 4))


@pytest.fixture
def transfer(monkeypatch):
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.game_config.background_gamepad_type = 'xbox'
    ctx.run_context.is_context_running = True
    op = storage.BagelStoreCarried(ctx, prepare_counts=((3, 35), (1, 2)))
    op._after_round_wait = Mock()
    monkeypatch.setattr(nav, 'prepare_warehouse_visible', Mock(return_value=True))
    monkeypatch.setattr(nav, 'warehouse_capacity', Mock(return_value='45/70'))
    monkeypatch.setattr(storage, 'warehouse_sale_state', Mock(return_value=None))
    monkeypatch.setattr(storage, 'read_carried_backpack', Mock(return_value=(3, 35)))
    monkeypatch.setattr(storage, 'inspect_safe_slots', Mock(return_value=ONE))
    monkeypatch.setattr(storage, 'warehouse_button_center', Mock(side_effect=AssertionError('不可切到键鼠')))
    yield op
    ctx.controller.click.assert_not_called()
    storage.warehouse_button_center.assert_not_called()


def _step(op, stamp):
    op.last_screenshot = object()
    op.last_screenshot_time = stamp
    return op.store_next()


def _begin(op):
    assert _step(op, 1).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    assert _step(op, 2).result == R.WAIT and op.pending
    op.ctx.controller.btn_press.assert_called_once()


def test_settlement_warehouse_cannot_authorize_preparation_transfer(real_ocr):
    ctx = _operation('常规').ctx
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p21-settlement-warehouse-deposit.png')), cv2.COLOR_BGR2RGB)
    slots = storage.inspect_safe_slots(screen, WAREHOUSE_SAFE_CENTERS)
    assert slots is not None and len(slots.occupied) == 1
    op = storage.BagelStoreCarried(ctx, prepare_counts=((0, 15), (1, slots.capacity)))
    op._after_round_wait = Mock()
    assert nav.warehouse_visible(op, screen)
    assert not nav.prepare_warehouse_visible(op, screen)
    for stamp in (1, 2, 3):
        op.last_screenshot = screen
        op.last_screenshot_time = stamp
        assert op.store_next().result == R.WAIT
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('pad, key', [('xbox', 'xbox_a'), ('ds4', 'ds4_cross')])
@pytest.mark.parametrize('capacity', ['45/70', '49/70'])
def test_preparation_deposit_confirms_both_containers_and_allows_stacking(transfer, pad, key, capacity):
    transfer.ctx.game_config.background_gamepad_type = pad
    _begin(transfer)
    storage.inspect_safe_slots.assert_called_with(transfer.last_screenshot, WAREHOUSE_SAFE_CENTERS)
    assert transfer.before_counts == (3, 1, 45, 35, 70)
    storage.read_carried_backpack.return_value = (0, 35)
    storage.inspect_safe_slots.return_value = EMPTY
    nav.warehouse_capacity.return_value = capacity
    assert _step(transfer, 3).result == R.WAIT
    assert _step(transfer, 3).result == R.WAIT
    assert _step(transfer, 4).result == R.WAIT
    result = _step(transfer, 5)
    assert result.is_success and result.data == {'moved': 4, 'warehouse': (int(capacity[:2]), 70)}
    transfer.ctx.controller.btn_press.assert_called_once_with(key, press_time=.9)


@pytest.mark.parametrize('backpack, slots', [((2, 35), ONE), ((3, 15), ONE), ((3, 35), EMPTY),
                                             ((3, 35), SafeSlotIndices((0,), (), (1, 2, 3, 4)))])
def test_preparation_counts_or_open_slots_must_match(transfer, backpack, slots):
    assert _step(transfer, 1).result == R.WAIT
    storage.read_carried_backpack.return_value = backpack
    storage.inspect_safe_slots.return_value = slots
    assert _step(transfer, 2).is_fail
    transfer.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['before', 'between', 'during', 'stop', 'pause', 'sale', 'full', 'refused'])
def test_preparation_interruptions_never_fall_back_to_a_click(transfer, change):
    ctx = transfer.ctx
    if change == 'before':
        ctx.controller.background_mode = False
        assert _step(transfer, 1).is_fail
        ctx.controller.btn_press.assert_not_called()
        return
    if change == 'full':
        nav.warehouse_capacity.return_value = '70/70'
    assert _step(transfer, 1).result == R.WAIT

    def interrupt(*args):
        if change == 'during':
            ctx.controller.background_mode = False
        elif change == 'stop':
            ctx.run_context.is_context_running = False
        elif change == 'pause':
            transfer.handle_pause()
            transfer.handle_resume()
        return ONE

    storage.inspect_safe_slots.side_effect = interrupt
    if change == 'between':
        ctx.controller.background_mode = False
    elif change == 'refused':
        ctx.controller.btn_press.return_value = False
    elif change == 'sale':
        storage.warehouse_sale_state.return_value = '快速选择标题'
    assert _step(transfer, 2).is_fail
    assert not transfer.pending and not transfer.moved
    assert ctx.controller.btn_press.call_count == int(change == 'refused')


def test_switch_after_stable_reads_still_cancels_preparation_transfer(transfer):
    assert _step(transfer, 1).result == R.WAIT
    stable_slots = transfer.stable_slots

    def switch_input(signature):
        assert stable_slots(signature)
        transfer.ctx.controller.background_mode = False
        return True

    transfer.stable_slots = switch_input
    assert _step(transfer, 2).is_fail
    transfer.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('missing', ['screen', 'backpack', 'safe', 'warehouse', 'stale'])
def test_preparation_requires_two_new_reads_after_uncertain_frame(transfer, missing):
    assert _step(transfer, 1).result == R.WAIT
    nav.prepare_warehouse_visible.return_value = missing != 'screen'
    nav.warehouse_capacity.return_value = '' if missing == 'warehouse' else '45/70'
    storage.read_carried_backpack.return_value = None if missing == 'backpack' else (3, 35)
    storage.inspect_safe_slots.return_value = None if missing == 'safe' else ONE
    assert _step(transfer, 1 if missing == 'stale' else 2).result == R.WAIT
    nav.prepare_warehouse_visible.return_value = True
    nav.warehouse_capacity.return_value = '45/70'
    storage.read_carried_backpack.return_value = (3, 35)
    storage.inspect_safe_slots.return_value = ONE
    assert _step(transfer, 3).result == R.WAIT
    transfer.ctx.controller.btn_press.assert_not_called()
    assert _step(transfer, 4).result == R.WAIT
    transfer.ctx.controller.btn_press.assert_called_once()


@pytest.mark.parametrize('change', ['backpack', 'safe', 'capacity', 'locked', 'warehouse', 'mode', 'sale', 'unchanged'])
def test_preparation_failed_or_partial_transfer_never_resends(transfer, change):
    _begin(transfer)
    storage.read_carried_backpack.return_value = (0, 35)
    storage.inspect_safe_slots.return_value = EMPTY
    if change == 'backpack':
        storage.read_carried_backpack.return_value = (1, 35)
    elif change == 'safe':
        storage.inspect_safe_slots.return_value = ONE
    elif change == 'capacity':
        storage.read_carried_backpack.return_value = (0, 15)
    elif change == 'locked':
        storage.inspect_safe_slots.return_value = SafeSlotIndices((), (0,), (1, 2, 3, 4))
    elif change == 'warehouse':
        nav.warehouse_capacity.return_value = '44/70'
    elif change == 'mode':
        transfer.ctx.controller.background_mode = False
    elif change == 'sale':
        storage.warehouse_sale_state.return_value = '取消出售'
    elif change == 'unchanged':
        storage.read_carried_backpack.return_value = (3, 35)
        storage.inspect_safe_slots.return_value = ONE
    for stamp in range(3, 14):
        result = _step(transfer, stamp)
        if result.is_fail:
            break
        assert result.result == R.WAIT
    assert result.is_fail
    transfer.ctx.controller.btn_press.assert_called_once()


def test_empty_preparation_inventory_never_requests_transfer(transfer):
    op = storage.BagelStoreCarried(transfer.ctx, prepare_counts=((0, 35), (0, 2)), click_when_empty=True)
    op._after_round_wait = Mock()
    storage.read_carried_backpack.return_value = (0, 35)
    storage.inspect_safe_slots.return_value = EMPTY
    assert _step(op, 1).result == R.WAIT
    assert _step(op, 2).data == {'moved': 0, 'warehouse': (45, 70)}
    op.ctx.controller.btn_press.assert_not_called()
