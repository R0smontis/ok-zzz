"""真实 Qt 页面回归。用临时配置和虚拟设备，不启动游戏、热键或系统托盘。"""
import os
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ok import og
from ok.core.events import EventSignal, communicate
from ok.ui.qt.start.StartTab import StartTab
from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab
from ok.util.config import Config
from src.config import config
from src.controls.interaction import INTERACTIONS, install_interaction_labels
from src.tasks.app_tasks import App_Bagel, App_ShiyuDefense
from src.tasks.daily_task import OneDragonDailyTask
from src.tasks.desktop_ui import TaskFilter, _style_page
from src.tasks.option_widgets import install_option_widgets
from src.tasks.start_page import prepare_start_page


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    for event in ('task', 'task_list_updated', 'window', 'executor_paused', 'adb_devices'):
        monkeypatch.setattr(communicate, event, EventSignal(event))
    executor = SimpleNamespace(scene=None, current_task=None, onetime_tasks=[], trigger_tasks=[],
                               waiting_for_task=lambda _: None, paused=True, basic_options={'Start/Stop': 'F9'})
    monkeypatch.setattr(og, 'app', SimpleNamespace(tr=lambda text: text, title='ok-zzz',
                        version='v1', overlay_state=lambda: {'boxes': False}))
    monkeypatch.setattr(og, 'executor', executor)
    monkeypatch.setattr(og, 'config', config)
    monkeypatch.setattr(og, 'my_app', None)
    monkeypatch.setattr(og, 'task_manager', SimpleNamespace(imported_scripts={}))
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
            if not group:
                page.task_filter = TaskFilter(page)
        else:
            page = start
            _style_page(page)
            prepare_start_page(page)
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
                              get_preferred_capture=lambda: 'WGC', set_preferred_device=Mock(),
                              set_capture=Mock(), set_interaction=Mock())
    monkeypatch.setattr(og, 'device_manager', manager)
    page = desktop(start=StartTab(config, None))
    assert page.view.width() == page.viewport().width()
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
    assert page.start_card.status_bar.isVisible()
    assert page.view.width() == page.viewport().width()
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


def test_task_filter_preserves_edits_and_stop_button(desktop):
    page = desktop(App_Bagel, App_ShiyuDefense)
    bar = page.task_filter
    bagel, defense = page.card_widgets
    defense.setExpand(True)
    QTest.qWait(250)
    control = defense.config_widget_by_key['critical_max_node_idx'].spin_box
    initial = control.value()
    control.setValue(3)
    assert defense.card.contentLabel.text().endswith('3')
    bar.group.setCurrentText('探索')
    assert bagel.isVisible() and defense.isHidden()
    bar.search.setText('无匹配')
    assert bar.empty.isVisible()
    defense.task._enabled = True
    communicate.task.emit(defense.task)
    QApplication.processEvents()
    assert not bar.empty.isVisible() and defense.stop_button.isVisible()
    defense.task._enabled = False
    communicate.task.emit(defense.task)
    bar.group.setCurrentIndex(0)
    bar.search.setText('式舆')
    assert defense.isVisible() and defense.isExpand and control.value() == 3
    defense.reset_config.click()
    assert defense.card.contentLabel.text().endswith(str(initial))
    communicate.task_list_updated.emit()
    QApplication.processEvents()
    assert [c.task.app_id for c in page.card_widgets if c.isVisible()] == ['shiyu_defense']


def test_daily_table_fits_expanded_card_and_counts_selection(desktop):
    page = desktop(OneDragonDailyTask, group='一条龙日常')
    QTest.qWait(250)
    card, = page.card_widgets
    daily = card.config_widget_by_key['启用应用']
    assert daily.rect().contains(daily.table.geometry())
    assert card.view.rect().contains(daily.geometry())
    assert daily.geometry().bottom() < card.config_widget_by_key['结束后'].y()
    daily.checks[0].toggle()
    daily.move(0, 1)
    count = len(card.task.config['启用应用'])
    assert daily.title.text() == f'已启用 {count} / {len(daily.order)}'
