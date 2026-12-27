"""只有确认结算后才能结束预设局，启动不能接管用户未结束的对局。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum as R
from test_bagel_entry_navigation import _operation, _show
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.operation import enter, extract
from zzz_od.application.bagel.operation.exit import BagelExit
from zzz_od.application.bagel.operation.extract import BagelExtract
from zzz_od.application.bagel.operation.operation import BagelOperation
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker


@pytest.fixture
def app(monkeypatch):
    cfg = SimpleNamespace(is_record=False, blueprint_priority=True, uses_loadout=True, is_keycard=False,
                          is_red_collection=False, loadout_preset='0')
    app = bagel_app.BagelApp(_operation('困难').ctx, cfg, None)
    app._after_round_wait = Mock()
    app._record_round_income = Mock()
    app._settle_warehouse = Mock()
    app._round_needs_organize = False
    app._init_network()
    app._current_node = app._node_map['正常局退出']
    app._previous_round_result = OperationRoundResult(R.SUCCESS, status=BagelRouteWalker.STATUS_DONE)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', Mock())
    monkeypatch.setattr(bagel_app, 'BagelExit', Mock())
    monkeypatch.setattr(extract, 'BagelExtract', Mock())
    return app


@pytest.mark.parametrize('preset', ['', '0'])
def test_unmatched_spawn_only_exits_with_no_equipment(app, preset):
    app.config.loadout_preset = preset
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '退出')
    result = app.exit_unsupported()
    if preset:
        assert result.is_fail and '接管' in result.status
        bagel_app.BagelExit.assert_not_called()
    else:
        assert result.is_success
        bagel_app.BagelExit.return_value.execute.assert_called_once()


def test_unsupported_preset_controls_stop_before_any_equipment_change(app):
    app.ctx.controller.background_mode = False
    app.config.validate = Mock()
    result = app.check_ready()
    assert result.is_fail and '后台手柄' in result.status
    app.ctx.controller.click.assert_not_called()
    app.ctx.controller.btn_press.assert_not_called()


def test_preset_without_routes_reports_missing_extraction_before_entry(app, monkeypatch):
    app.config.validate = Mock()
    app.config.route_override = ''
    app.config.map = '城郊幻境'
    catalog = Mock()
    catalog.selection_problems.return_value = []
    catalog.active_count.return_value = 0
    store = Mock()
    store.load_catalog.return_value = catalog
    monkeypatch.setattr(bagel_app, 'BagelRouteStore', lambda ctx: store)
    result = app.check_ready()
    assert result.is_fail and '城郊幻境' in result.status and '撤离点' in result.status
    app.ctx.controller.btn_press.assert_not_called()
    app.ctx.controller.click.assert_not_called()


def _assert_stopped(app, result):
    assert result.is_fail and '接管' in result.status
    assert app._get_next_node(result) is None
    bagel_app.release_flow_inputs.assert_called_once_with(app.ctx)
    bagel_app.BagelExit.assert_not_called()
    app._settle_warehouse.assert_not_called()
    app._record_round_income.assert_not_called()
    assert app.success_rounds == app.defeat_rounds == app.consecutive_failures == 0


@pytest.mark.parametrize('reason', [
    BagelExtract.STATUS_FRAME_LOST, BagelExtract.STATUS_PROMPT_MISS, BagelExtract.STATUS_UNSAFE_ANCHOR,
    BagelExtract.STATUS_HOLD_TIMEOUT, BagelExtract.STATUS_COUNTDOWN_TIMEOUT, '人工结束', '异常',
])
def test_unconfirmed_extraction_cannot_fall_back_to_pause_exit(app, reason):
    extract.BagelExtract.return_value.execute.return_value = OperationResult(False, reason, data='现场')
    result = app.exit_after_success()
    _assert_stopped(app, result)
    assert reason in result.status and result.data == '现场'


def test_verified_extraction_only_continues_the_result_page(app):
    app.config.is_combat = False
    app._round_combat = Mock()
    app._round_budget = Mock()
    extract.BagelExtract.return_value.execute.return_value = OperationResult(True, '撤离成功')
    bagel_app.BagelExit.return_value.execute.return_value = OperationResult(True, '已继续结算')
    result = app.exit_after_success()
    assert result.is_success and app._get_next_node(result).cn == '结算仓库'
    extract.BagelExtract.assert_called_once_with(
        app.ctx, combat=app._round_combat, budget=app._round_budget, recovery=None,
    )
    bagel_app.BagelExit.assert_called_once_with(app.ctx, settlement_only=True)
    app._record_round_income.assert_called_once_with(read_hud=False)
    assert app.success_rounds == 0


@pytest.mark.parametrize('reason', ['人工结束', '异常', '整理目标持续不稳定'])
@pytest.mark.parametrize('preset', [True, False])
def test_failed_organizer_sends_no_further_inputs(app, reason, preset):
    app.config.uses_loadout = preset
    app._round_needs_organize = True
    bagel_app.BagelOrganizeBackpack.return_value.execute.return_value = OperationResult(False, reason)
    result = app.exit_after_success()
    _assert_stopped(app, result)
    assert reason in result.status
    extract.BagelExtract.assert_not_called()


@pytest.mark.parametrize('reason', [BagelOperation.STATUS_INTERRUPTED, BagelOperation.STATUS_ROUND_FAILED,
                                    BagelOperation.STATUS_CONTAINER_FAILED, BagelOperation.STATUS_TIMEOUT,
                                    BagelRouteWalker.STATUS_TIME_LOW, bagel_app.BagelApp.STATUS_ANCHOR_SKIP])
def test_preset_cannot_be_lost_to_recovery_exit(app, reason):
    app._current_node = app._node_map['执行局内流程']
    state = R.SUCCESS if reason == app.STATUS_ANCHOR_SKIP else R.FAIL
    app._previous_round_result = OperationRoundResult(state, status=reason)
    app._current_node = app._get_next_node(app._previous_round_result)
    node = {'失败局退出': app.exit_after_defeat, '正常局退出': app.exit_after_success, '退出非支持局': app.exit_unsupported}
    _assert_stopped(app, node[app._current_node.cn]())
    extract.BagelExtract.assert_not_called()
    bagel_app.BagelOrganizeBackpack.assert_not_called()


@pytest.mark.parametrize('frame', ['p1-run-hud', 'p8-run-pause', 'p8-run-exit-confirm'])
def test_startup_and_settlement_cannot_discard_existing_round(monkeypatch, frame):
    op = _operation('常规')
    op.allow_clear_loadout = True
    _show(op, frame)
    monkeypatch.setattr(enter, 'BagelExit', Mock())
    assert op.recover_start().is_fail
    enter.BagelExit.assert_not_called()
    exit_op = BagelExit(op.ctx, settlement_only=True)
    exit_op._after_round_wait = Mock()
    exit_op.round_by_find_area = op.round_by_find_area
    exit_op.last_screenshot = op.last_screenshot
    assert exit_op.open_menu().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('frame', ['p9-run-result', 'p9-run-warehouse'])
def test_settlement_can_be_resumed_without_pause_menu(frame):
    op = BagelExit(_operation('常规').ctx, settlement_only=True)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    _show(op, frame)
    result = op.open_menu()
    assert result.is_success and result.status in ('已到贝果结算', '已到结算仓库')
    op.ctx.controller.btn_press.assert_not_called()
