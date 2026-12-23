"""离屏检查门禁卡保护和仓库结算，不读取游戏画面或发送输入。"""
from unittest.mock import Mock

import pytest
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.bagel import bagel_app
from zzz_od.application.bagel.bagel_config import BagelConfig
from zzz_od.application.bagel.defs import CLEAN_MODE_CUSTOM, MODE_KEYCARD, MODE_RUN
from zzz_od.application.bagel.operation import settle
from zzz_od.application.bagel.operation.deposit import BagelDeposit


def config_for(steps, mode=MODE_KEYCARD):
    config = object.__new__(BagelConfig)
    config.get = dict(mode=mode, sell_mode="warehouse", auto_clean_warehouse=True, clean_mode=CLEAN_MODE_CUSTOM,
                      clean_steps=steps).get
    return config


@pytest.fixture
def protected(monkeypatch):
    monkeypatch.setattr(settle, 'BagelCleanWarehouse', Mock(side_effect=AssertionError('不应出售')))
    monkeypatch.setattr(settle, 'safe_occupied_indices', Mock(return_value=[]))
    monkeypatch.setattr(settle, 'read_carried_backpack', Mock(return_value=(0, 15)))
    config = config_for([dict(types=['门禁卡'], qualities=[q]) for q in ('A', 'S')])
    enabled, groups = bagel_app._warehouse_clean_plan(config)
    op = settle.BagelSettleWarehouse(Mock(), enabled, filter_groups=groups)
    assert op.filter_groups == ()
    op._after_round_wait = Mock()
    op._warehouse_ready = Mock(return_value=True)
    op._warehouse_pair = Mock(return_value=(100, 100))
    op._deposit = Mock(return_value=Mock(success=True, status=BagelDeposit.STATUS_DONE))
    return op


@pytest.mark.parametrize('status', [BagelDeposit.STATUS_EMPTY, BagelDeposit.STATUS_DONE])
def test_protected_full_warehouse_still_verified(protected, status):
    protected._deposit.return_value.status = status
    assert protected.deposit_first().is_success
    assert protected.clean_after_deposit().is_success
    assert protected.deposit_after_sale().is_success
    result = protected.verify_warehouse_capacity()
    assert result.is_success and result.status == status
    assert result.data == {'sale_completed': False, 'sale_coins': None}
    protected._deposit.assert_called_once_with()
    protected._warehouse_pair.assert_called_once_with()
    settle.BagelCleanWarehouse.assert_not_called()


def test_protected_remaining_deposit_stops(protected):
    protected._deposit.return_value.status = BagelDeposit.STATUS_FULL
    assert protected.deposit_first().result == R.FAIL
    assert not protected.retry_deposit


@pytest.mark.parametrize('occupied', [[1], None])
def test_protected_final_check_rejects_remaining_or_unknown(protected, occupied):
    assert protected.deposit_first().is_success
    assert protected.clean_after_deposit().is_success
    assert protected.deposit_after_sale().is_success
    settle.safe_occupied_indices.return_value = occupied
    assert protected.verify_warehouse_capacity().result == R.FAIL


@pytest.mark.parametrize('steps', [[], [dict(types=[], qualities=[])], [dict(types=['门禁卡'], qualities=[])]])
def test_invalid_plan_fails_even_before_due(protected, steps):
    protected.auto_clean, protected.filter_groups = bagel_app._warehouse_clean_plan(config_for(steps))
    protected.sell_due = False
    assert protected.deposit_first().is_success
    assert protected.clean_after_deposit().result == R.FAIL
    settle.BagelCleanWarehouse.assert_not_called()


def test_mixed_steps_keep_only_unprotected_filters():
    steps = [dict(types=['门禁卡'], qualities=['A']), dict(types=['门禁卡', '装备'], qualities=['B'])]
    assert bagel_app._warehouse_clean_plan(config_for(steps)) == (True, (('筛选-装备', '筛选-B'),))
    assert bagel_app._warehouse_clean_plan(config_for(steps[:1], MODE_RUN)) == (True, (('筛选-门禁卡', '筛选-A'),))

@pytest.mark.parametrize('rounds, finishing', [(4, False), (0, True)])
def test_due_or_finishing_does_not_record_protected_sale(monkeypatch, rounds, finishing):
    config = config_for([dict(types=['门禁卡'], qualities=['A'])])
    app = Mock(config=config, rounds_since_sell=rounds)
    factory = Mock()
    monkeypatch.setattr(bagel_app, 'BagelSettleWarehouse', factory)
    factory.return_value.execute.return_value = Mock(
        success=True, status=BagelDeposit.STATUS_DONE, data={'sale_completed': False, 'sale_coins': None},
    )
    assert bagel_app.BagelApp._settle_warehouse(app, finishing=finishing).success
    factory.assert_called_once_with(app.ctx, False, filter_groups=(), sell_due=True)
    app._stats.record_sale.assert_not_called()
    assert app.rounds_since_sell == rounds + 1
