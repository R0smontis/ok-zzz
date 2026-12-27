"""真实 Qt 页面回归。用临时配置和虚拟设备，不启动游戏、热键或系统托盘。"""
import logging
import os
import threading
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qfluentwidgets import ComboBox
from ok import App, OK, og
from ok.core.events import EventSignal, communicate
from ok.ui.qt.start.StartTab import StartTab
from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab
from ok.util.config import Config
from src.config import config
from src.controls.interaction import INTERACTIONS, install_interaction_labels
from src.runtime import logging_bridge
from src.runtime.status_hub import StatusHub
from src.tasks.app_tasks import App_Bagel, App_ShiyuDefense
from src.tasks.daily_task import OneDragonDailyTask
from src.tasks.desktop_ui import _style_page
from src.tasks.task_presentation import install_task_name_compat
from src.tasks.option_widgets import install_option_widgets
from src.tasks.runtime_log import RuntimeLogView
from src.tasks.start_page import prepare_start_page


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    for event in ('task', 'task_list_updated', 'window', 'executor_paused', 'adb_devices', 'tab'):
        monkeypatch.setattr(communicate, event, EventSignal(event))
    executor = SimpleNamespace(scene=None, current_task=None, onetime_tasks=[], trigger_tasks=[],
                               waiting_for_task=lambda _: None, paused=True, basic_options={'Start/Stop': 'F9'})
    monkeypatch.setattr(og, 'app', SimpleNamespace(tr=lambda text: text, title='ok-zzz',
                        version='v1', overlay_state=lambda: {'boxes': False}))
    monkeypatch.setattr(og, 'executor', executor)
    monkeypatch.setattr(og, 'config', config)
    monkeypatch.setattr(og, 'my_app', None)
    monkeypatch.setattr(og, 'task_manager', SimpleNamespace(imported_scripts={}))
    monkeypatch.setattr(logging_bridge, '_pending_logs', deque(maxlen=logging_bridge.LOG_CAPACITY))
    monkeypatch.setattr(logging_bridge, 'status_hub', StatusHub())
    install_option_widgets()
    pages = []

    def show(*types, group=None, start=None):
        for cls in types:
            task = cls(executor=executor, app=og.app)
            task.config = Config(cls.__name__, task.default_config, folder=str(tmp_path), validator=task.validate)
            task.post_init()
            executor.onetime_tasks.append(task)
        if start is None:
            page = OneTimeTaskTab(is_standalone=not group, group_name=group)
        else:
            page = start
            prepare_start_page(page)
        _style_page(page)
        pages.append(page)
        page.resize(551, 401)
        page.show()
        app.processEvents()
        return page

    yield show
    for page in pages:
        page.close()
        page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_start_controls_wrap_without_changing_device_selection(desktop, monkeypatch):
    install_interaction_labels()
    monkeypatch.setattr('ok.ui.qt.start.StartCard.Handler', Mock())
    device = dict(device='windows', imei='zzz', connected=True, nick='绝区零', address='ZenlessZoneZero.exe')
    manager = SimpleNamespace(get_devices=lambda: [device], get_preferred_device=lambda: device,
                              config={'preferred': 'zzz'}, windows_capture_config=config['windows'],
                              get_preferred_capture=lambda: 'BitBlt_RenderFull', set_preferred_device=Mock(),
                              set_capture=Mock(), set_interaction=Mock())
    monkeypatch.setattr(og, 'device_manager', manager)
    page = desktop(start=StartTab(config, None))
    assert page.view.width() == page.viewport().width()
    assert page.capture_container.isHidden() and not page.capture_list.isVisible()
    assert page.capture_list.currentRow() == 1
    assert page.selector_widget.layout().count() == 2
    assert page.device_container.y() == page.interaction_container.y()
    assert page.device_container.x() < page.interaction_container.x()
    assert page.log_card.y() > page.selector_widget.geometry().bottom()
    assert page.log_view.isVisible()
    assert page.start_card.contentLabel.isHidden()
    assert 'F9' not in page.start_card.start_button.text()
    assert page.start_card.rect().contains(page.start_card.start_button.geometry())
    assert page.overlay_switch.y() > page.export_log_button.y()
    assert page.debug_widget.rect().contains(page.overlay_switch.geometry())
    page.interaction_list.setCurrentRow(1)
    manager.set_interaction.assert_called_with(INTERACTIONS[1])
    page.capture_list.setCurrentRow(2)
    manager.set_capture.assert_called_with(config['windows']['capture_method'][2])
    og.executor.paused = False
    og.executor.connected = lambda: False
    page.start_card.update_status()
    QApplication.processEvents()
    status = page.start_card.status_bar
    assert status.isHidden()
    assert page.view.width() == page.viewport().width()
    og.executor.connected = og.executor.can_capture = lambda: True
    og.executor.active_trigger_task_count = lambda: 0
    og.executor.current_task = SimpleNamespace(enabled=True, name='序列任务' * 20)
    log_y = page.log_view.y()
    for _ in range(2):
        page.start_card.update_status()
        QApplication.processEvents()
        assert status.isHidden() and not status.rotateTimer.isActive()
        assert page.log_view.y() == log_y and page.view.width() == page.viewport().width()
    og.executor.paused = True
    og.executor.current_task = None
    page.start_card.update_status()
    # 无系统字体的离屏环境下英文标签可能占用双倍宽度。
    flow = page.debug_layout.itemAt(0).layout()
    width = sum(flow.itemAt(i).sizeHint().width() + flow.horizontalSpacing() for i in range(flow.count()))
    page.resize(width + 100, 750)
    QApplication.processEvents()
    assert page.overlay_switch.y() == page.export_log_button.y()
    assert page.interaction_list.currentRow() == 1
    manager.get_devices = lambda: []
    page.update_capture(True)
    empty = page.device_list.viewport().layout().itemAt(0).widget()
    assert empty.isVisible() and page.device_list.count() == 0
    manager.get_devices = lambda: [device]
    page.update_capture(True)
    assert empty.isHidden() and page.device_list.currentRow() == 0
    assert page.capture_list.currentRow() == 1
    assert not page.capture_container.isVisible()


def test_log_batch_follow_scroll_history_and_redaction(desktop):
    handler = logging_bridge.RuntimeStatusHandler()
    view = RuntimeLogView(None)
    _style_page(view)
    view.resize(510, 195)
    view.show()
    model = view.model()
    bar = view.verticalScrollBar()
    animation = view.scrollDelagate.vScrollBar.ani

    def finish_follow():
        assert animation.state() == QAbstractAnimation.Running
        assert animation.duration() == 110
        animation.setCurrentTime(animation.duration())
        assert bar.value() == bar.maximum()

    def emit(i, level=logging.INFO):
        record = logging.LogRecord('ok', level, __file__, 1, f'进度 {i}', (), None)
        record.created = 1700000000
        handler.handle(record)

    def publish():
        emit('debug', logging.DEBUG)
        for i in range(50):
            emit(i)
        emit('token=PRIVATE_TOKEN UID=123456789', logging.WARNING)
        emit('失败', logging.ERROR)

    try:
        worker = threading.Thread(target=publish)
        worker.start()
        worker.join()
        assert model.rowCount() == 0
        view.refresh()
        assert model.rowCount() == 52
        assert [model.headerData(i, Qt.Horizontal) for i in range(3)] == ['时间', '等级', '内容']
        assert model.index(0, 0).data() == time.strftime('%H:%M:%S', time.localtime(1700000000))
        assert model.index(50, 1).data() == '警告' and model.index(51, 1).data() == '错误'
        assert 'PRIVATE_TOKEN' not in model.index(50, 2).data()
        assert '123456789' not in model.index(50, 2).data()
        assert model.index(50, 2).data(Qt.ToolTipRole) is None
        assert bar.value() == bar.maximum() > 0
        emit('末尾')
        view.refresh()
        assert bar.value() < bar.maximum()
        finish_follow()

        view.setCurrentIndex(model.index(model.rowCount() - 1, 2))
        emit('翻页时有新消息')
        view.refresh()
        QTest.keyClick(view, Qt.Key_PageUp)
        previous = bar.value()
        assert animation.state() == QAbstractAnimation.Stopped
        QApplication.processEvents()
        assert bar.value() == previous < bar.maximum()
        view.scrollToBottom()

        # 用真实的滚轮事件验证分帧滚动和回看时不抢焦点。
        values = []
        bar.valueChanged.connect(values.append)
        event = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(view.viewport(), event)
        engine = view.scrollDelagate.verticalSmoothScroll.fixedStepScrollEngine
        assert engine.smoothMoveTimer.isActive()
        # Drive the real timer signal once per step, even when Windows stalls its event loop.
        for _ in range(20):
            if not engine.smoothMoveTimer.isActive():
                break
            engine.smoothMoveTimer.timeout.emit()
        assert not engine.smoothMoveTimer.isActive()
        assert len(set(values)) > 1 and bar.value() < bar.maximum()
        previous = bar.value()
        emit('继续')
        view.refresh()
        assert bar.value() == previous
        view.hide()
        assert not view.timer.isActive()
        for i in range(logging_bridge.LOG_CAPACITY + 2):
            emit(i)
        view.show()
        assert model.rowCount() == logging_bridge.LOG_CAPACITY
        assert model.index(0, 2).data() == '进度 2'
        view.scrollToBottom()
        emit('最后一条')
        view.refresh()
        finish_follow()
        assert model.index(model.rowCount() - 1, 2).data() == '进度 最后一条'
        assert bar.value() == bar.maximum()
    finally:
        view.close()
        view.deleteLater()


def test_task_names_legacy_lookup_and_normal_translation(desktop, monkeypatch):
    page = desktop(App_Bagel, App_ShiyuDefense)
    bagel, defense = page.card_widgets
    assert bagel.task.name == bagel.card.titleLabel.text() == '贝果计划（实验性）'
    assert defense.task.name == '式舆防卫战'
    monkeypatch.setattr(OK, 'find_task_by_name', OK.find_task_by_name)
    monkeypatch.setattr(App, 'tr', lambda self, key: key)
    install_task_name_compat()
    assert OK.find_task_by_name(None, page.tasks, '▶️ 式舆防卫战') is defense.task
    assert OK.find_task_by_name(None, page.tasks, 'App_Bagel') is bagel.task
    assert App.tr(None, '🥯 贝果计划（实验性）') == bagel.task.name
    assert App.tr(None, '⚠️ 窗口已断开') == '⚠️ 窗口已断开'


def test_task_card_can_reverse_mid_animation_and_preserves_menu_choices(desktop):
    page = desktop(App_Bagel)
    card, = page.card_widgets
    assert card.height() == 50
    card.setExpand(True)
    assert card.height() == 50
    card.expandAni.setCurrentTime(45)
    partial = card.height()
    assert 50 < partial < 50 + card.viewLayout.sizeHint().height()
    card.setExpand(False)
    assert card.height() == partial
    card.expandAni.setCurrentTime(card.expandAni.duration())
    assert card.height() == 50
    card.setExpand(True)
    card.expandAni.setCurrentTime(card.expandAni.duration())
    assert card.height() == 50 + card.viewLayout.sizeHint().height()
    for box in (card.config_widget_by_key['mode'].combo_box,
                card.config_widget_by_key['route_override'].combo_box):
        before = box.currentText()
        box._showComboMenu()
        menu = box.dropMenu
        assert menu.view.count() == box.count()
        assert menu.itemHeight == 34 and menu.view.maxVisibleItems() == 10
        assert menu.aniManager.ani.duration() <= 150
        menu.close()
        QApplication.processEvents()
        assert box.currentText() == before


def test_long_menu_preserves_disabled_items_and_selection_data(desktop):
    box = ComboBox()
    for index in range(150):
        box.addItem(f'选项 {index}', userData=index)
    box.setItemEnabled(1, False)
    box.show()
    try:
        box._showComboMenu()
        view = box.dropMenu.view
        QTest.qWait(160)
        assert view.count() == 150 and view.verticalScrollBar().maximum() > 0
        assert not view.item(1).flags() & Qt.ItemIsEnabled
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualItemRect(view.item(2)).center())
        assert box.currentData() == 2 and box.currentText() == '选项 2'
    finally:
        box.close()
        box.deleteLater()


def test_task_list_keeps_all_cards_and_stop_button_visible(desktop):
    page = desktop(App_Bagel, App_ShiyuDefense)
    bagel, defense = page.card_widgets
    defense.setExpand(True)
    QTest.qWait(250)
    control = defense.config_widget_by_key['critical_max_node_idx'].spin_box
    initial = control.value()
    control.setValue(3)
    assert defense.card.contentLabel.text().endswith('3')
    assert bagel.isVisible() and defense.isVisible()
    defense.task._enabled = True
    communicate.task.emit(defense.task)
    QApplication.processEvents()
    assert bagel.isVisible() and defense.stop_button.isVisible()
    defense.task._enabled = False
    communicate.task.emit(defense.task)
    assert defense.isVisible() and defense.isExpand and control.value() == 3
    defense.reset_config.click()
    assert defense.card.contentLabel.text().endswith(str(initial))
    communicate.task_list_updated.emit()
    QApplication.processEvents()
    QTest.qWait(100)
    assert [c.task.app_id for c in page.card_widgets if c.isVisible()] == ['bagel', 'shiyu_defense']


def test_daily_table_fits_expanded_card_and_counts_selection(desktop):
    page = desktop(OneDragonDailyTask, group='序列任务')
    QTest.qWait(250)
    card, = page.card_widgets
    daily = card.config_widget_by_key['启用应用']
    assert daily.rect().contains(daily.table.geometry())
    assert card.view.rect().contains(daily.geometry())
    assert '结束后' not in card.config_widget_by_key
    assert daily.geometry().bottom() < card.config_widget_by_key['启动游戏'].y()
    daily.checks[0].toggle()
    daily.move(0, 1)
    count = len(card.task.config['启用应用'])
    assert daily.title.text() == f'已启用 {count} / {len(daily.order)}'
