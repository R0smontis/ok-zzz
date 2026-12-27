"""The log records each round's kind, the screen text on failure (never the UID) and navigation inputs."""
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum


def row(text, x, y):
    return SimpleNamespace(data=text, center=Point(x, y))


def bare_op(**fields):
    op = Operation.__new__(Operation)
    op.op_name = '邮件'
    op.__dict__.update(fields)
    return op


def test_round_kind_shows_retry_count_wait_and_failure():
    op = bare_op(node_retry_times=1, node_max_retry_times=3)
    result = lambda kind: OperationRoundResult(result=kind, status='x')
    assert op._round_kind_text(result(OperationRoundResultEnum.RETRY)) == '（重试 2/3）'
    op.node_retry_times = 3
    assert op._round_kind_text(result(OperationRoundResultEnum.RETRY)) == '（重试次数用尽）'
    assert op._round_kind_text(result(OperationRoundResultEnum.WAIT)) == '（等待）'
    assert op._round_kind_text(result(OperationRoundResultEnum.FAIL)) == '（失败）'
    assert op._round_kind_text(result(OperationRoundResultEnum.SUCCESS)) == ''
    assert op._round_kind_text(None) == ''


def test_repeating_round_keeps_first_heartbeat_transitions_and_last_retry(monkeypatch):
    from onedragon.base.operation import operation
    logger = Mock()
    monkeypatch.setattr(operation, 'log', logger)
    monkeypatch.setattr(operation, 'time', SimpleNamespace(monotonic=Mock(side_effect=[1, 2, 11, 12, 13, 14])))
    op = bare_op(node_retry_times=0, node_max_retry_times=10)
    wait = OperationRoundResult(result=OperationRoundResultEnum.WAIT)
    for status in ['加载', '加载', '加载', '已打开']:
        op._log_round('主页', status, wait)
    assert logger.info.call_count == 3 and logger.debug.call_count == 1
    retry = OperationRoundResult(result=OperationRoundResultEnum.RETRY)
    for op.node_retry_times in (8, 9, 10):
        op._log_round('主页', '重试', retry)
    assert logger.info.call_count == 5 and logger.warning.call_count == 1


def test_manual_stop_retains_result_without_error(monkeypatch):
    from onedragon.base.operation import operation
    logger = Mock()
    monkeypatch.setattr(operation, 'log', logger)
    op = bare_op(ctx=Mock(), op_callback=Mock(), _emit_debug_timeline=Mock())
    result = operation.OperationResult(False, '人工结束')
    op.after_operation_done(result)
    logger.error.assert_not_called()
    logger.info.assert_called_once()
    assert op._emit_debug_timeline.call_args.kwargs['level'] == 'INFO'
    op.op_callback.assert_called_once_with(result)
    op.after_operation_done(operation.OperationResult(False, '窗口丢失'))
    logger.error.assert_called_once()
    assert op._emit_debug_timeline.call_args.kwargs['level'] == 'ERROR'


def test_action_breakpoint_preserves_reason_without_failure_capture_or_recovery():
    from onedragon.base.operation import dry_run
    run = SimpleNamespace(is_context_stop=False, is_context_pause=False, stop_running=Mock())
    op = bare_op(ctx=SimpleNamespace(run_context=run), _init_before_execute=Mock(),
                 _wait_for_gamepad=Mock(return_value=False), timeout_seconds=-1,
                 _current_node=SimpleNamespace(cn='对话选咖啡'), _log_failure_screen=Mock(),
                 _get_next_node=Mock(), after_operation_done=Mock())
    op.op_name = '咖啡店'

    def checkpoint():
        assert dry_run.checkpoint(op, '咖啡店-确认对话点单')
        return OperationRoundResult(OperationRoundResultEnum.FAIL, '调试演练停止', data=17)

    op._execute_one_round = checkpoint
    dry_run.set_stop_before(['咖啡店-确认对话点单'])
    try:
        result = op.execute()
        assert not result.success and result.data == 17
        assert result.status == '调试演练停止于：咖啡店-确认对话点单'
        op._log_failure_screen.assert_not_called()
        op._get_next_node.assert_not_called()
        op.after_operation_done.assert_called_once_with(result)
        run.stop_running.assert_called_once()
        assert Operation.is_intentional_stop('调试演练停止')
        assert not Operation.is_intentional_stop('调试演练停止失败')
    finally:
        dry_run.set_stop_before([])


def test_stop_before_keeps_previous_run_record_and_cleans_up(monkeypatch):
    from onedragon.base.operation import application_base, dry_run
    from onedragon.base.operation.application_base import Application, ApplicationEventId
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.application_run_record import AppRunRecord
    monkeypatch.setattr(Operation, 'handle_init', Mock())
    monkeypatch.setattr(Operation, 'after_operation_done', Mock())
    notify = Mock()
    monkeypatch.setattr(application_base, 'send_application_notify', notify)
    app = Application.__new__(Application)
    app.ctx, app.app_id, app.run_record = Mock(), 'coffee', Mock()
    app.ctx.run_context.is_app_need_notify.return_value = True
    dry_run.set_stop_before(['点单'])
    try:
        app.handle_init()
        app.run_record.check_and_update_status.assert_called_once()
        app.after_operation_done(OperationResult(False, '调试演练停止于：点单'))
        app.run_record.update_status.assert_not_called()
        notify.assert_called_once_with(app, None)
        assert app.ctx.run_context.notify_pool.clear.call_count == 2
        app.ctx.dispatch_event.assert_called_with(ApplicationEventId.APPLICATION_STOP.value, 'coffee')
        for success, reason, status in [(False, '窗口丢失', AppRunRecord.STATUS_FAIL),
                                        (True, '今日已饮用', AppRunRecord.STATUS_SUCCESS)]:
            app.handle_init()
            app.after_operation_done(OperationResult(success, reason))
            app.run_record.update_status.assert_called_once_with(status)
            notify.assert_called_with(app, success)
            app.run_record.update_status.reset_mock()
    finally:
        dry_run.set_stop_before([])
    app.handle_init()
    app.run_record.update_status.assert_called_once_with(AppRunRecord.STATUS_RUNNING)


def test_pending_breakpoint_does_not_change_another_app_record():
    from onedragon.base.operation import dry_run
    dry_run.set_stop_before(['出战'], owner='App_ShiyuDefense', launch_id='queued')
    try:
        assert not dry_run.previewing()
        task = type('App_ShiyuDefense', (), {})()
        assert dry_run.task_scope(lambda _: dry_run.previewing())(task)
        assert not dry_run.previewing()
    finally:
        dry_run.end_run(owner='App_ShiyuDefense')


def test_runtime_queue_retains_error_through_input_burst(monkeypatch):
    from collections import deque
    from src.runtime import logging_bridge as bridge
    monkeypatch.setattr(bridge, '_pending_logs', deque(maxlen=3))
    monkeypatch.setattr(bridge, '_publish_status', Mock())
    handler = bridge.RuntimeStatusHandler()
    handler.emit(logging.LogRecord('ok', logging.ERROR, __file__, 1, '连接失败', (), None))
    times = {}
    for i in range(200):
        handler.emit(logging.LogRecord('ok', logging.INFO, __file__, 1, '输入:方向键', (), None))
        assert bridge._admit(times, i, 1, 16)
    assert len(times) == 16 and not bridge._admit(times, 199, 1.5, 16)
    assert bridge._admit(times, 199, 2, 16)
    assert [text for _, _, text in bridge.take_runtime_logs()] == ['连接失败']


def test_failure_logs_screen_text_in_reading_order_without_uid(monkeypatch):
    from onedragon.base.operation import operation as module
    lines = []
    monkeypatch.setattr(module.log, 'info', lambda fmt, *args: lines.append(fmt % args))
    rows = [row('确认', 900, 700), row('邮件', 300, 100), row('全部领取', 1500, 1000),
            row('UID：12345678', 1700, 1070), row('12345678', 1870, 1070), row('收件箱', 600, 105)]
    ocr = SimpleNamespace(get_ocr_result_list=Mock(return_value=rows))
    op = bare_op(ctx=SimpleNamespace(ocr_service=ocr), last_screenshot=np.zeros((1080, 1920, 3), np.uint8))
    op._log_failure_screen()
    assert lines == ['指令[ 邮件 ] 失败时画面文字：邮件 | 收件箱 | 确认 | 全部领取']
    assert '1234' not in lines[0]
    # No screenshot or a broken reader: nothing logged, nothing raised.
    op.last_screenshot = None
    op._log_failure_screen()
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    ocr.get_ocr_result_list.side_effect = RuntimeError('ocr')
    op._log_failure_screen()
    assert len(lines) == 1


def test_parent_cannot_overwrite_more_recent_failure_frame():
    ocr = Mock()
    ocr.get_ocr_result_list.return_value = [row('撤退', 900, 700)]
    run = SimpleNamespace(report_progress=Mock(), last_failure_screen_time=0.)
    op = bare_op(ctx=SimpleNamespace(ocr_service=ocr, run_context=run),
                 last_screenshot=np.zeros((1080, 1920, 3), np.uint8), last_screenshot_time=100)
    op._log_failure_screen()
    op.last_screenshot_time = 30
    op._log_failure_screen()
    assert run.last_failure_screen_time == 100
    run.report_progress.assert_called_once_with('失败画面', '邮件：撤退')
    ocr.get_ocr_result_list.assert_called_once()
    op.last_screenshot_time = 101
    op._log_failure_screen()
    assert run.last_failure_screen_time == 101


def test_navigation_inputs_are_logged_one_line_each(caplog):
    from src.controls import gamepad
    controller = SimpleNamespace(btn_press=Mock())
    ctx = SimpleNamespace(controller=controller, game_config=SimpleNamespace(background_gamepad_type='xbox'))
    with caplog.at_level(logging.INFO, logger='ok'):
        gamepad.press(ctx, 'dpad_right')
        gamepad.press(ctx, 'dpad_right')
        gamepad.press(ctx, 'b', 1)
    assert [r.getMessage() for r in caplog.records] == [
        '输入:手柄 DPAD_RIGHT', '输入:手柄 DPAD_RIGHT', '输入:手柄 B 按住 1 秒']
    assert controller.btn_press.call_count == 3
