"""离线检查贝果仓库恢复、复入与失败留卡。所有游戏输入都由 Mock 记录。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R

from test_bagel_entry_navigation import _operation, _rows
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.operation import enter
from zzz_od.application.bagel.operation.deposit import BagelDeposit


def _warehouse_rows(op, used):
    rows = [
        {'text': '长按入库', 'rect': [268, 1003, 116, 41]},
        {'text': '返回研究站', 'rect': [1692, 1011, 132, 33]},
        {'text': '全部(27/70)', 'rect': [1068, 218, 174, 40]},
        {'text': '活动背包(0/5)', 'rect': [204, 546, 160, 34]},
    ]
    if used is not None:
        rows.append({'text': f'背包 ({used}/15)', 'rect': [204, 121, 160, 40]})
    _rows(op, rows)


@pytest.mark.parametrize('starting, kept_card, used, expected', [
    (True, False, 3, R.WAIT), (True, False, None, R.RETRY), (True, False, 0, R.SUCCESS),
    (False, False, 3, R.FAIL), (False, False, None, R.RETRY), (False, False, 0, R.SUCCESS),
    (False, True, 1, R.FAIL), (False, True, None, R.RETRY), (False, True, 0, R.SUCCESS),
])
def test_pad_warehouse_resume_checks_backpack_before_leaving(monkeypatch, starting, kept_card, used, expected):
    ctx = _operation('常规').ctx
    op = enter.BagelEnter(ctx, allow_clear_loadout=starting, recovery_auto_clean=True,
                          carry_card=kept_card, card_in_safe=kept_card)
    op._after_round_wait = Mock()
    _warehouse_rows(op, used)
    monkeypatch.setattr(enter, 'warehouse_sale_state', lambda *_: None)
    monkeypatch.setattr(enter, 'safe_occupied_indices', lambda _: (0,) if kept_card else ())
    store, back = Mock(), Mock()
    store.return_value.execute.return_value = OperationResult(True, BagelDeposit.STATUS_DONE)
    back.return_value.execute.return_value = OperationResult(True, '已返回入口')
    monkeypatch.setattr(enter, 'BagelSettleWarehouse', store)
    monkeypatch.setattr(enter, 'BagelReturn', back)
    assert op.handle_starting_warehouse().is_success
    store.assert_not_called()
    assert op.open_hub().result == expected
    if starting and used:
        store.assert_called_once_with(ctx, auto_clean=False, sell_due=False)
        store.return_value.execute.assert_called_once_with()
        back.return_value.execute.assert_called_once_with()
    else:
        store.assert_not_called()
        back.assert_not_called()
    if expected == R.SUCCESS:
        ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    else:
        ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('kept_card, used, safe, sale, expected', [
    (False, 0, (), None, R.SUCCESS), (True, 0, (), None, R.SUCCESS),
    (True, 0, (0,), None, R.SUCCESS), (False, 0, (0,), None, R.FAIL),
    (True, 0, (0, 1), None, R.FAIL), (True, 2, (0,), None, R.FAIL),
    (False, 1, (), None, R.FAIL), (True, None, (0,), None, R.RETRY),
    (True, 0, None, None, R.RETRY), (True, 0, (0,), '出售确认标题', R.FAIL),
    (True, 0, None, '取消出售', R.FAIL),
])
def test_keyboard_reentry_rechecks_settlement_before_return(monkeypatch, kept_card, used, safe, sale, expected):
    ctx = _operation('常规').ctx
    ctx.controller.background_mode = False
    op = enter.BagelEnter(ctx, allow_clear_loadout=False, carry_card=True, card_in_safe=kept_card)
    op._after_round_wait = Mock()
    op.round_by_find_area = lambda _, page, area: (
        op.round_success() if page == '贝果-仓库' and area in ('放入仓库', '返回研究站') else op.round_retry()
    )
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    monkeypatch.setattr(enter, 'warehouse_sale_state', Mock(side_effect=[None, sale]))
    monkeypatch.setattr(enter, 'safe_occupied_indices', lambda _: safe)
    monkeypatch.setattr(enter, 'BagelSettleWarehouse', Mock())
    _warehouse_rows(op, 0)
    assert op.handle_starting_warehouse().is_success
    op.round_by_find_and_click_area.assert_not_called()
    _warehouse_rows(op, used)
    assert op.open_hub().result == expected
    if expected == R.SUCCESS:
        op.round_by_find_and_click_area.assert_called_once_with(
            op.last_screenshot, '贝果-仓库', '返回研究站', success_wait=1)
    else:
        op.round_by_find_and_click_area.assert_not_called()
    enter.BagelSettleWarehouse.assert_not_called()
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('missing_on_next_frame', [None, '返回研究站', '放入仓库'])
def test_keyboard_reentry_cannot_clear_unconfirmed_warehouse(monkeypatch, missing_on_next_frame):
    op = enter.BagelEnter(_operation('常规').ctx, allow_clear_loadout=False, allow_world_recovery=True,
                          carry_card=True, card_in_safe=True)
    op.ctx.controller.background_mode = False
    op._after_round_wait = Mock()
    visible = {'放入仓库', '返回研究站'} if missing_on_next_frame else {'放入仓库'}
    op.round_by_find_area = lambda _, page, area: op.round_success() if area in visible else op.round_retry()
    monkeypatch.setattr(enter, 'warehouse_sale_state', lambda *_: None)
    monkeypatch.setattr(enter, 'BagelSettleWarehouse', Mock())
    monkeypatch.setattr(enter, 'BackToNormalWorld', Mock())
    _warehouse_rows(op, 0)
    if missing_on_next_frame:
        assert op.handle_starting_warehouse().is_success
        visible.remove(missing_on_next_frame)
        assert op.open_hub().result == R.RETRY
    else:
        assert op.handle_starting_warehouse().is_fail
    enter.BagelSettleWarehouse.assert_not_called()
    enter.BackToNormalWorld.assert_not_called()
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('used, capacity, expected', [
    (None, '全部(27/70)', R.RETRY), (3, '', R.RETRY), (3, '全部(27/70)', R.SUCCESS),
])
def test_startup_storage_requires_both_readings(monkeypatch, used, capacity, expected):
    op = enter.BagelEnter(_operation('常规').ctx, allow_clear_loadout=True, recovery_auto_clean=False)
    op.ctx.controller.background_mode = False
    op._after_round_wait = Mock()
    op.screenshot = Mock()
    op.round_by_find_area = lambda _, page, area: op.round_success() if area == '放入仓库' else op.round_retry()
    _warehouse_rows(op, used)
    monkeypatch.setattr(enter, 'warehouse_sale_state', lambda *_: None)
    monkeypatch.setattr(enter, 'read_area', lambda *_: capacity)
    store = Mock()
    store.return_value.execute.return_value = OperationResult(True, BagelDeposit.STATUS_DONE)
    monkeypatch.setattr(enter, 'BagelSettleWarehouse', store)
    result = op.handle_starting_warehouse()
    assert result.result == expected
    if expected == R.SUCCESS:
        assert result.status == '启动仓库返回'
        store.assert_called_once_with(op.ctx, False, filter_groups=op.recovery_filter_groups,
                                      sell_due=False, starting=True)
    else:
        store.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.fixture
def app(monkeypatch):
    config = SimpleNamespace(
        is_keycard=True, is_record=False, is_red_collection=False, uses_loadout=False,
        run_difficulty='高危', map='城郊幻境',
        auto_clean_warehouse=False, clean_filter_groups=lambda: (), sell_interval=5,
        max_consecutive_failures=3, keycard_template=None, keycard_reserve=1, auto_buy_keycard=False,
    )
    app = bagel_app.BagelApp(_operation('常规').ctx, config, None)
    app.screenshot = Mock()
    app._after_round_wait = Mock()
    app.round_by_find_area = Mock(return_value=app.round_success())
    app._stats = Mock()
    app._pick_card_in_warehouse = Mock()
    app.initial_clear_pending = False
    app._card_in_safe = True
    op = Mock()
    op.return_value.execute.return_value = OperationResult(True, '已入场')
    monkeypatch.setattr(bagel_app, 'BagelEnter', op)
    return app


@pytest.mark.parametrize('kept_card, used, safe', [
    (False, 2, ()), (False, None, ()), (False, 0, (0,)), (True, 1, (0,)),
    (True, None, (0,)), (True, 0, None), (True, 0, (0, 1)),
])
def test_app_reentry_rejects_unknown_or_leftover_items(monkeypatch, app, kept_card, used, safe):
    app._card_in_safe = kept_card
    app.failure_retry_pending = True
    _warehouse_rows(app, used)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: safe)
    assert app.enter().result == R.FAIL
    assert app.failure_retry_pending and not app.initial_clear_pending
    app._stats.start_round.assert_not_called()
    bagel_app.BagelEnter.assert_not_called()


def test_startup_clearance_is_spent_even_when_entry_fails(monkeypatch, app):
    app.initial_clear_pending = True
    app._card_in_safe = False
    app.config.is_keycard = False
    _warehouse_rows(app, 2)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: ())
    bagel_app.BagelEnter.return_value.execute.return_value = OperationResult(False, '仓库已满')
    assert app.enter().status == '仓库已满'
    assert bagel_app.BagelEnter.call_args.kwargs['allow_clear_loadout'] is True
    assert not app.initial_clear_pending
    assert app.enter().is_fail
    bagel_app.BagelEnter.assert_called_once()
    app._stats.start_round.assert_called_once()


@pytest.mark.parametrize('node, sent, retained', [
    ('选择预设组合', False, False),
    ('贝果-确认入场', False, False),
    ('贝果-确认入场提示', True, False),
    ('贝果-零投资入场', True, False),
    ('确认入场并等待加载', True, True),
])
def test_entry_breakpoint_counts_only_committed_rounds(monkeypatch, app, node, sent, retained):
    stats = bagel_app.stats
    app._stats = stats.BagelRunStats()
    app._stats.start_round(1)
    app._stats.set_income(126)
    app._stats.set_outcome(stats.OUTCOME_SUCCESS)
    app._stats.finish_round()
    app.attempts = 1
    _warehouse_rows(app, 0)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: (0,))
    monkeypatch.setattr(bagel_app.dry_run, 'previewing', lambda: True)
    monkeypatch.setattr(bagel_app.dry_run, 'hits', lambda: [dict(node=node)])
    op = bagel_app.BagelEnter.return_value
    op.entry_requested = sent
    op.execute.return_value = OperationResult(False, '调试演练停止于：' + node)
    result = app.enter()
    assert result.is_fail and result.status == op.execute.return_value.status
    app._push_summary = Mock()
    app._finish_stats(op.execute.return_value)
    app._push_summary.assert_not_called()
    assert app._stats.finished_rounds == 1 + int(retained)
    assert app._stats.total_income == 126
    assert app._stats.outcome_counts.get(stats.OUTCOME_UNFINISHED, 0) == int(retained)


@pytest.mark.parametrize('status', ['人工结束', '入场失败', '入场加载超时'])
def test_entry_without_breakpoint_preserves_failure_stats(monkeypatch, app, status):
    _warehouse_rows(app, 0)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: (0,))
    monkeypatch.setattr(bagel_app.dry_run, 'previewing', lambda: True)
    monkeypatch.setattr(bagel_app.dry_run, 'hits', lambda: [])
    op = bagel_app.BagelEnter.return_value
    op.entry_requested = False
    op.execute.return_value = OperationResult(False, status)
    assert app.enter().is_fail
    app._stats.start_round.assert_called_once()
    app._stats.cancel_round.assert_not_called()


def test_defeat_keeps_only_unused_card_and_checks_again_on_reentry(monkeypatch, app):
    _warehouse_rows(app, 0)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: (0,))
    app._settle_warehouse = Mock()
    assert app.settle_after_defeat().status == app.STATUS_CARD_KEPT
    app._settle_warehouse.assert_not_called()
    app._pick_card_in_warehouse.assert_not_called()
    assert app._card_in_safe and app.defeat_rounds == 1 and app.success_rounds == 0
    assert app.decide_defeat_rounds().status == '继续入场'
    _warehouse_rows(app, 1)
    assert app.enter().is_fail
    bagel_app.BagelEnter.assert_not_called()
    _warehouse_rows(app, 0)
    assert app.enter().is_success
    assert bagel_app.BagelEnter.call_args.kwargs['card_in_safe'] is True
    assert bagel_app.BagelEnter.call_args.kwargs['allow_clear_loadout'] is False


@pytest.mark.parametrize('used, safe, swiped, at_limit', [
    (3, (0,), False, False), (None, (0,), False, False), (1, (), False, False),
    (0, (), False, False), (0, (0, 1), False, False), (0, None, False, False),
    (0, (0,), True, False), (0, (0,), False, True),
])
def test_defeat_cannot_skip_deposit_when_card_is_uncertain(monkeypatch, app, used, safe, swiped, at_limit):
    _warehouse_rows(app, used)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: safe)
    app._round_card_swiped = swiped
    app.consecutive_failures = app.config.max_consecutive_failures if at_limit else 1
    app._settle_warehouse = Mock(return_value=OperationResult(True, BagelDeposit.STATUS_DONE))
    assert app.settle_after_defeat().status == BagelDeposit.STATUS_DONE
    app._settle_warehouse.assert_called_once_with()
    assert app.defeat_rounds == 1 and app.success_rounds == 0 and not app._card_in_safe
    if at_limit:
        app._pick_card_in_warehouse.assert_not_called()
        assert app.decide_defeat_rounds().is_fail
    else:
        app._pick_card_in_warehouse.assert_called_once_with()


def test_failed_deposit_does_not_retry_or_pick_another_card(monkeypatch, app):
    _warehouse_rows(app, 2)
    monkeypatch.setattr(bagel_app, 'safe_occupied_indices', lambda _: (0,))
    app.failure_reason = '路线中断'
    app._settle_warehouse = Mock(return_value=OperationResult(False, '入仓失败'))
    result = app.settle_after_defeat()
    assert result.is_fail and '路线中断' in result.status and '入仓失败' in result.status
    assert app.defeat_rounds == app.success_rounds == 0
    assert not app.failure_retry_pending
    app._pick_card_in_warehouse.assert_not_called()
    bagel_app.BagelEnter.assert_not_called()
