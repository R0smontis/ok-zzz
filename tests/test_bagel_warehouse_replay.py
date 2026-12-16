"""回放录像 B 的键鼠结算仓库。文件名数字为录像秒数。

原生 1152×720 画面只保留背包标题、安全箱、仓库容量、按钮和上下边缘局部。
1276 秒保留原始上下黑边。2322 秒有撤离奖励，入仓后背包标题向上移动。
"""
from unittest.mock import Mock

import cv2
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.deposit import BagelDeposit
from zzz_od.application.bagel.operation.exit import BagelExit
from zzz_od.application.bagel.operation.go_back import BagelReturn
from zzz_od.application.bagel.operation.settle import BagelSettleWarehouse
from zzz_od.application.bagel.operation.store_carried import BagelStoreCarried, read_carried_backpack
from zzz_od.application.bagel.vision.slots import WAREHOUSE_SAFE_CENTERS, inspect_safe_slots


def _frame(second):
    native = cv2.imread(str(FIXTURES / f'warehouse-b-{second}.png'))
    assert native is not None and native.shape == (720, 1152, 3)
    return normalize_bgr(native)


@pytest.fixture(scope='module')
def warehouse_screens():
    screens = ScreenContext()
    screens.reload()
    return screens


@pytest.fixture
def warehouse(real_ocr, warehouse_screens):
    ctx = _operation('困难').ctx
    ctx.controller.background_mode = False
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.controller.click.return_value = True
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.screen_loader = warehouse_screens
    op = BagelDeposit(ctx, return_on_remaining=True)
    op._after_round_wait = Mock()
    return op


@pytest.mark.parametrize('second, used', [(1276, 35), (2322, 30), (2323, 0)])
def test_backpack_follows_its_title_with_or_without_reward(warehouse, second, used):
    assert read_carried_backpack(warehouse.ctx, _frame(second)) == (used, 35)


@pytest.mark.parametrize('second, occupied, count', [
    (1276, (0, 1, 2), 157), (2322, (0, 1, 2), 155), (2323, (), 180),
])
def test_warehouse_capacity_and_buttons_with_locked_slots(warehouse, second, occupied, count):
    warehouse.last_screenshot = screen = _frame(second)
    slots = inspect_safe_slots(screen, WAREHOUSE_SAFE_CENTERS)
    assert slots is not None and slots.locked == (3, 4)
    assert slots.occupied == occupied
    assert warehouse._warehouse_ready()
    assert warehouse._warehouse_pair() == (count, 210)
    if second != 1276:
        assert warehouse.round_by_find_area(screen, '贝果-仓库', '批量出售').is_success
    warehouse.ctx.controller.click.assert_not_called()


def test_letterboxed_warehouse_clicks_deposit_text_after_two_fresh_frames(warehouse):
    op = BagelStoreCarried(warehouse.ctx)
    op._after_round_wait = Mock()
    op.last_screenshot = _frame(1276)
    op.last_screenshot_time = 1276
    op.store_next()
    op.ctx.controller.click.assert_not_called()
    op.last_screenshot_time += 0.5
    op.store_next()
    assert op.before_counts == (35, 3, 157, 35, 210)
    op.ctx.controller.click.assert_called_once()
    point = op.ctx.controller.click.call_args.args[0]
    assert 265 <= point.x <= 370 and 965 <= point.y <= 986


def test_letterboxed_warehouse_requires_independent_slot_outlines(warehouse):
    warehouse.last_screenshot_time = 1276
    warehouse.last_screenshot = screen = _frame(1276)
    # 遮住前三格的外框，保留两个挂锁。不能把每把锁的多个轮廓算成多列。
    screen[795:920, 190:517] = 0
    assert inspect_safe_slots(screen, WAREHOUSE_SAFE_CENTERS) is None
    assert warehouse.prepare_and_click().is_fail
    warehouse.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('result, after', [(1271, 1276), (2319, 2322)])
def test_settled_victory_continues_only_until_warehouse(warehouse, result, after):
    op = BagelExit(warehouse.ctx, settlement_only=True)
    op._after_round_wait = Mock()
    op.last_screenshot = normalize_bgr(cv2.imread(str(FIXTURES / f'anchor-b-{result}.png')))
    assert op.open_menu().status == '已到贝果结算'
    op.wait_result()
    op.ctx.controller.click.assert_called_once()
    point = op.ctx.controller.click.call_args.args[0]
    assert 900 <= point.x <= 1020 and 890 < point.y < 1000
    op.last_screenshot = _frame(after)
    assert op.wait_result().is_success
    op.ctx.controller.click.assert_called_once()
    op.ctx.controller.btn_press.assert_not_called()


def test_deposit_replay_transfers_backpack_and_safe_once(warehouse):
    warehouse.last_screenshot_time = 2322
    warehouse.last_screenshot = _frame(2322)
    assert warehouse.prepare_and_click().status == '放入仓库'
    assert warehouse.backpack_before == (30, 35)
    assert warehouse.safe_before == 3
    assert warehouse.warehouse_before == 155
    click = warehouse.ctx.controller.click
    click.assert_called_once()
    point = click.call_args.args[0]
    assert 265 <= point.x <= 370 and 1005 <= point.y <= 1032

    warehouse.last_screenshot_time = 2323
    warehouse.last_screenshot = _frame(2323)
    result = warehouse.confirm_cleared()
    assert result.is_success and result.status == BagelDeposit.STATUS_DONE
    # 33 格携带物全部转出，仓库占用只增加了 25 格。
    assert result.data == {'moved': 33, 'warehouse_before': 155, 'warehouse_after': 180}
    click.assert_called_once()
    settle = BagelSettleWarehouse(warehouse.ctx, auto_clean=False)
    settle._after_round_wait = Mock()
    settle.deposit_status = result.status
    settle.last_screenshot = _frame(2323)
    verified = settle.verify_warehouse_capacity()
    assert verified.is_success and not verified.data['sale_completed']
    back = BagelReturn(warehouse.ctx)
    back._after_round_wait = Mock()
    back.last_screenshot = _frame(2323)
    assert back.return_station().is_success
    assert click.call_count == 2
    point = click.call_args.args[0]
    assert 1700 < point.x < 1820 and 1005 < point.y < 1045
    warehouse.ctx.controller.btn_press.assert_not_called()
