"""贝果仓库出售确认流程，不向游戏发送输入。"""
from unittest.mock import Mock

import pytest
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.bagel.defs import DEFAULT_CLEAN_FILTER_GROUPS
from zzz_od.application.bagel.operation import clean


@pytest.fixture
def sale(monkeypatch):
    op = clean.BagelCleanWarehouse(Mock(), DEFAULT_CLEAN_FILTER_GROUPS[0])
    op._after_round_wait = Mock()
    op._safe_was_clear = True
    op._warehouse_before = 45
    op._in_filter = Mock(return_value=True)
    op._in_sell_mode = Mock(return_value=True)
    op._filter_states = Mock(return_value={name: name in op.filter_areas for name in clean.FILTER_AREAS})
    monkeypatch.setattr(clean, 'read_area', Mock(return_value='符合以上条件的道具数量：3'))
    op.last_screenshot_time = 1
    assert op.read_count().is_success
    op.last_screenshot_time = 2

    monkeypatch.setattr(clean, 'warehouse_button_center', lambda operation, name: name)
    op.ctx.controller.click.return_value = True
    return op


@pytest.mark.parametrize('change', ['extra', 'missing', 'count', 'pause', 'unreadable'])
def test_changed_filter_cannot_proceed(sale, change):
    if change == 'extra':
        sale._filter_states.return_value['筛选-Z'] = True
    elif change == 'missing':
        del sale._filter_states.return_value['筛选-全部']
    elif change == 'pause':
        sale.handle_pause()
    else:
        clean.read_area.return_value = '数量：7' if change == 'count' else ''
    assert sale.confirm_filter().result == R.FAIL
    sale.ctx.controller.click.assert_not_called()


def test_disappearing_filter_without_click_never_proceeds(sale):
    sale._in_filter.return_value = False
    for _ in range(3):
        assert sale.confirm_filter().result == R.WAIT
    assert sale.confirm_filter().result == R.FAIL
    sale.ctx.controller.click.assert_not_called()


def test_sale_waits_for_each_transition_without_reclicking(sale):
    sale.last_screenshot_time = 1
    assert sale.confirm_filter().result == R.RETRY
    sale.ctx.controller.click.assert_not_called()
    sale.last_screenshot_time = 2
    assert sale.confirm_filter().result == R.WAIT
    sale.last_screenshot_time = 3
    assert sale.confirm_filter().result == R.RETRY
    sale._in_filter.return_value = False
    sale._in_sell_mode.return_value = False
    assert sale.confirm_filter().result == R.RETRY
    sale._in_sell_mode.return_value = True
    assert sale.confirm_filter().status == '筛选确认'
    assert sale.decide_sell().status == '去确认出售'
    sale._reset_status_for_new_node()
    sale._has_area = Mock(return_value=False)
    assert sale.click_sell().result == R.WAIT
    assert sale.click_sell().result == R.RETRY
    sale._has_area.return_value = True
    assert sale.click_sell().result == R.RETRY
    sale.last_screenshot_time = 4
    assert sale.click_sell().status == '确认出售'
    sale._reset_status_for_new_node()
    assert sale.confirm_sale_dialog().status == '出售弹窗确认'
    sale.last_screenshot_time += 1
    assert sale.confirm_sale_dialog().is_fail
    assert [c.args[0] for c in sale.ctx.controller.click.call_args_list] == [
        '筛选确认', '确认出售', '出售弹窗确认',
    ]


def test_sale_checkpoint_keeps_verified_dialog_open(sale, monkeypatch):
    sale._preview_requested_at = 1
    sale._has_area = Mock(return_value=True)
    gate = Mock(return_value=True)
    monkeypatch.setattr(clean.dry_run, 'checkpoint', gate)
    assert sale.confirm_sale_dialog().status == '调试演练停止'
    gate.assert_called_once_with(sale, '贝果-出售')
    sale.ctx.controller.click.assert_not_called()


def test_pause_during_preview_check_invalidates_confirmation(sale):
    def pause(name):
        sale.handle_pause()
        return True
    sale._has_area = pause
    sale._preview_requested_at = 1
    assert sale.confirm_sale_dialog().result == R.FAIL
    sale.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('overlay', ['快速选择标题', '出售确认标题', '取消出售'])
def test_warehouse_never_adopts_preexisting_selection(monkeypatch, overlay):
    op = clean.BagelCleanWarehouse(Mock(), DEFAULT_CLEAN_FILTER_GROUPS[0])
    op._has_area = lambda name: name in {'放入仓库', '批量出售', '批量选择', overlay}
    op._warehouse_count = Mock(return_value=45)
    op.round_by_find_and_click_area = Mock()
    monkeypatch.setattr(clean, 'safe_occupied_indices', Mock(return_value=()))
    assert op.open_sell().result == R.FAIL
    op.round_by_find_and_click_area.assert_not_called()


def test_existing_preview_cannot_trigger_sale(sale):
    sale._in_filter.return_value = False
    sale._has_area = Mock(return_value=True)
    assert sale.click_sell().result == R.FAIL
    assert sale.confirm_sale_dialog().result == R.FAIL
    sale.ctx.controller.click.assert_not_called()


def test_preview_requires_new_frame_after_request(sale):
    sale._in_filter.return_value = False
    sale._has_area = Mock(return_value=False)
    assert sale.click_sell().result == R.WAIT
    sale._has_area.return_value = True
    assert sale.confirm_sale_dialog().result == R.FAIL
    sale.last_screenshot_time += 1
    assert sale.click_sell().status == '确认出售'
    sale.handle_pause()
    assert sale.confirm_sale_dialog().result == R.FAIL
    sale.ctx.controller.click.assert_called_once_with('确认出售')


@pytest.mark.parametrize('stamp', [None, 0, -1, True, '3', float('nan'), float('inf')])
def test_invalid_frame_cannot_authorize_filters_or_sale(sale, stamp):
    sale.last_screenshot_time = stamp
    assert sale.read_count().is_fail
    assert sale.confirm_filter().result == R.RETRY
    sale._in_filter.return_value = False
    sale._has_area = Mock(return_value=False)
    assert sale.click_sell().result == R.RETRY
    sale.node_clicked = True
    sale._preview_requested_at = 2
    sale._has_area.return_value = True
    assert sale.click_sell().result == R.RETRY
    sale._reset_status_for_new_node()
    assert sale.confirm_sale_dialog().is_fail
    sale.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('step', ['confirm_filter', 'click_sell', 'confirm_sale_dialog'])
@pytest.mark.parametrize('interruption', ['pause', 'stop', 'switch'])
def test_interruption_while_reading_action_button_prevents_click(monkeypatch, sale, step, interruption):
    sale._in_filter.return_value = step == 'confirm_filter'
    sale._has_area = Mock(return_value=step == 'confirm_sale_dialog')
    if step == 'confirm_sale_dialog':
        sale._preview_requested_at = 1

    def interrupted_read(op, name):
        if interruption == 'pause':
            op.handle_pause()
            op.handle_resume()
        elif interruption == 'stop':
            op.ctx.run_context.is_context_running = False
        else:
            op.ctx.controller.background_mode = True
        return name

    monkeypatch.setattr(clean, 'warehouse_button_center', interrupted_read)
    assert getattr(sale, step)().is_fail
    sale.ctx.controller.click.assert_not_called()


def test_pause_while_reading_count_cannot_restore_stale_filter(sale):
    def interrupt(*args):
        sale.handle_pause()
        sale.handle_resume()
        return '符合以上条件的道具数量：3'

    clean.read_area.side_effect = interrupt
    assert sale.read_count().is_fail
    assert sale._filter_count is None
    assert sale.confirm_filter().is_fail
    sale.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('labels', [[], ['确认', '确认'], ['取消'], ['确认全部出售']])
def test_confirmation_button_must_be_unique_and_exact(labels):
    from onedragon.base.geometry.point import Point
    from onedragon.base.geometry.rectangle import Rect

    op = clean.BagelCleanWarehouse(Mock(), DEFAULT_CLEAN_FILTER_GROUPS[0])
    op.ctx.screen_loader.get_area.return_value = Mock(text='确认', rect=Rect(975, 790, 1250, 855))
    op.ctx.ocr_service.get_ocr_result_list.return_value = [Mock(data=label, center=Point(1090, 830)) for label in labels]
    assert clean.warehouse_button_center(op, '出售弹窗确认') is None
