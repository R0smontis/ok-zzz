"""In-game data update prompts confirm once, stop retries, and allow one re-login retry."""
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation.popups import GameDataUpdatedInterrupt, dismiss_info_popup
from test_one_dragon_daily import daily_context  # noqa: F401
from zzz_od.application.one_dragon_app.zzz_one_dragon_app import STATUS_NEXT, ZOneDragonApp

FIXTURES = Path(__file__).parent / 'fixtures' / 'daily_map'


@pytest.fixture
def update_op():
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'game-data-updated.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((FIXTURES / 'game-data-updated.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=row['text'],
                            center=Rect(row['rect'][0], row['rect'][1],
                                        row['rect'][0] + row['rect'][2],
                                        row['rect'][1] + row['rect'][3]).center)
            for row in payload['result']['ocr']]
    loader = ScreenContext()
    loader.reload()
    op = Operation.__new__(Operation)
    op.last_screenshot = screen
    op.ctx = SimpleNamespace(
        tm=Mock(), screen_loader=loader,
        controller=Mock(background_mode=True, game_win=SimpleNamespace(is_win_valid=True)),
        game_config=SimpleNamespace(background_gamepad_type='xbox'),
        ocr_service=SimpleNamespace(get_ocr_result_list=lambda image, rect, **_: [
            row for row in rows if rect.x1 <= row.center.x < rect.x2
            and rect.y1 <= row.center.y < rect.y2]))
    return op, rows


@pytest.mark.parametrize('pad_type,key', [('xbox', 'xbox_a'), ('ds4', 'ds4_cross')])
def test_update_prompt_confirms_once_and_interrupts(update_op, pad_type, key):
    op, rows = update_op
    op.ctx.game_config.background_gamepad_type = pad_type
    with pytest.raises(GameDataUpdatedInterrupt):
        dismiss_info_popup(op)
    op.ctx.controller.btn_press.assert_called_once_with(key, press_time=.12)
    assert op.ctx.game_data_updated is True
    rows.clear()  # The confirmed frame must not press again on the next round.
    assert dismiss_info_popup(op) is None
    assert op.ctx.controller.btn_press.call_count == 1


def test_update_prompt_clicks_verified_confirm_in_foreground(update_op):
    op, _ = update_op
    op.ctx.controller.background_mode = False
    with pytest.raises(GameDataUpdatedInterrupt):
        dismiss_info_popup(op)
    op.ctx.controller.btn_press.assert_not_called()
    point = op.ctx.controller.click.call_args.args[0]
    assert 947 <= point.x <= 1011 and 634 <= point.y <= 672


@pytest.mark.parametrize('text', ['提示', '游戏数据已损坏，请重新登录。', '账号已在其他设备登录。'])
def test_other_dialogs_do_not_interrupt(update_op, text):
    op, rows = update_op
    rows[0].data = text
    assert dismiss_info_popup(op) is None
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()
    assert not getattr(op.ctx, 'game_data_updated', False)


def test_operation_aborts_once_instead_of_retrying_every_node(monkeypatch):
    op = Operation.__new__(Operation)
    op.op_name = '测试'
    op.display_name = '指令[ 测试 ]'
    op.timeout_seconds = -1
    op.operation_start_time = time.time()
    op.pause_total_time = 0
    op.ctx = SimpleNamespace(run_context=SimpleNamespace(
        is_context_stop=False, is_context_pause=False, event_bus=Mock()), unlisten_all_event=Mock())
    op._init_before_execute = lambda: None
    op._execute_one_round = Mock(side_effect=GameDataUpdatedInterrupt('游戏数据已更新，请重新登录'))
    op._emit_debug_timeline = Mock()
    op.after_operation_done = Mock()
    result = Operation.execute(op)
    assert not result.success and result.status == '游戏数据已更新，请重新登录'
    assert op._execute_one_round.call_count == 1
    op.after_operation_done.assert_called_once()


def _queue_with_app(ctx, factories):
    ctx.run_context.get_group_config(ctx.current_instance_idx).set_app_enable('email', True)
    app = ZOneDragonApp(ctx)
    app._init_network()
    app._after_round_wait = lambda **_: None
    app._current_node = app._node_map['执行应用']
    app.current_app_idx = 0  # The previous queue entry is disabled in this fixture.
    return app, factories['email'].create_application.return_value


def test_daily_relogs_and_retries_the_interrupted_application(daily_context, monkeypatch):
    ctx, factories = daily_context
    app, child = _queue_with_app(ctx, factories)
    calls = []

    def execute():
        calls.append(1)
        if len(calls) == 1:
            ctx.game_data_updated = True
            return OperationResult(False, '游戏数据已更新，请重新登录')
        return OperationResult(True, '已核验')

    child.execute = Mock(side_effect=execute)
    enter = Mock()
    enter.return_value.execute.return_value = OperationResult(True, '已进入游戏')
    monkeypatch.setattr('zzz_od.application.one_dragon_app.zzz_one_dragon_app.OpenAndEnterGame', enter)
    first = app.run_app()
    assert first.status == STATUS_NEXT and app.current_app_idx == 0
    second = app.run_app()
    assert second.status == STATUS_NEXT and app.current_app_idx == 1
    assert len(calls) == 2
    enter.assert_called_once_with(ctx)
    assert not app._fail_app_list
    assert ctx.game_data_updated is False


def test_daily_stops_after_one_failed_update_retry(daily_context, monkeypatch):
    ctx, factories = daily_context
    app, child = _queue_with_app(ctx, factories)

    def execute():
        ctx.game_data_updated = True
        return OperationResult(False, '游戏数据已更新，请重新登录')

    child.execute = Mock(side_effect=execute)
    enter = Mock()
    enter.return_value.execute.return_value = OperationResult(True, '已进入游戏')
    monkeypatch.setattr('zzz_od.application.one_dragon_app.zzz_one_dragon_app.OpenAndEnterGame', enter)
    app.run_app()
    result = app.run_app()
    assert result.status == STATUS_NEXT
    assert app.current_app_idx == 1
    assert child.execute.call_count == 2
    enter.assert_called_once()
    assert len(app._fail_app_list) == 1
    assert '仍未恢复' in app._fail_details[0]


def test_daily_reports_failed_relogin_and_moves_on(daily_context, monkeypatch):
    ctx, factories = daily_context
    app, child = _queue_with_app(ctx, factories)
    ctx.game_data_updated = True
    child.execute = Mock(return_value=OperationResult(False, '游戏数据已更新，请重新登录'))
    enter = Mock()
    enter.return_value.execute.return_value = OperationResult(False, '未找到游戏窗口')
    monkeypatch.setattr('zzz_od.application.one_dragon_app.zzz_one_dragon_app.OpenAndEnterGame', enter)
    result = app.run_app()
    assert result.status == STATUS_NEXT and app.current_app_idx == 1
    assert child.execute.call_count == 1
    assert '重新登录失败' in app._fail_details[0]
