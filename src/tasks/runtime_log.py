"""连接页的实时日志。完整记录仍由框架的日志窗口和文件管理。"""
import logging
import time
from dataclasses import dataclass
from functools import cached_property

from PySide6.QtCore import QAbstractAnimation, QAbstractTableModel, QEvent, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView
from qfluentwidgets import TableView, isDarkTheme

from src.diagnostics.error_report import sanitize_text
from src.runtime.logging_bridge import LOG_CAPACITY, take_runtime_logs


_LEVELS = {
    logging.INFO: ('信息', '#15639a', '#83caff'),
    logging.WARNING: ('警告', '#995500', '#ffca78'),
    logging.ERROR: ('错误', '#bd3039', '#ff949c'),
    logging.CRITICAL: ('严重', '#aa1743', '#ff87ac'),
}


@dataclass
class _Entry:
    created: float
    level: int
    text: str

    @cached_property
    def message(self):
        # 页面重新显示时可能积累了数百条，只对实际查看的记录做脱敏。
        return ' '.join(sanitize_text(self.text).splitlines())


class _LogModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ('时间', '等级', '内容')[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        column = index.column()
        if role == Qt.DisplayRole:
            if column == 0:
                return time.strftime('%H:%M:%S', time.localtime(row.created))
            if column == 1:
                return _LEVELS.get(row.level, _LEVELS[logging.INFO])[0]
            return row.message
        if role == Qt.ToolTipRole and column == 2:
            return row.message
        if role == Qt.ForegroundRole and column != 2:
            dark = isDarkTheme()
            if column == 0:
                return QColor('#bdc9d6' if dark else '#526577')
            return QColor(_LEVELS.get(row.level, _LEVELS[logging.INFO])[2 if dark else 1])

    def append(self, batch):
        removed = max(0, len(self.rows) + len(batch) - LOG_CAPACITY)
        if removed:
            self.beginRemoveRows(QModelIndex(), 0, removed - 1)
            del self.rows[:removed]
            self.endRemoveRows()
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(batch) - 1)
        self.rows.extend(_Entry(*record) for record in batch)
        self.endInsertRows()
        return removed


class RuntimeLogView(TableView):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAccessibleName('运行日志')
        self.setModel(_LogModel(self))
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setWordWrap(False)
        self.setAlternatingRowColors(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(28)
        header = self.horizontalHeader()
        header.setStyleSheet('QHeaderView::section { padding-left: 18px; }')
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setFixedHeight(32)
        header.setSectionResizeMode(QHeaderView.Fixed)
        self.setColumnWidth(0, 94)
        self.setColumnWidth(1, 66)
        header.setStretchLastSection(True)
        self.setMinimumHeight(header.height() + 2 * self.verticalHeader().defaultSectionSize())
        self.scrollDelagate.vScrollBar.setScrollAnimation(130)
        self.viewport().installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event):
        bar = self.verticalScrollBar()
        follow = bar.value() == bar.maximum()
        super().resizeEvent(event)
        if follow:
            self.scrollToBottom()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Wheel, QEvent.MouseButtonPress):
            self.scrollDelagate.vScrollBar.ani.stop()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End):
            self.scrollDelagate.vScrollBar.ani.stop()
        super().keyPressEvent(event)

    def refresh(self):
        batch = take_runtime_logs()
        if not batch:
            return
        bar = self.scrollDelagate.vScrollBar
        position = bar.value()
        follow = position == bar.maximum() or (
            bar.ani.state() == QAbstractAnimation.Running and bar.ani.endValue() == bar.maximum())
        bar.ani.stop()
        removed = self.model().append(batch)
        self.updateGeometries()
        # 从头部淘汰记录时，让用户仍看到同一行。
        if removed:
            bar.scrollTo(position - removed * self.verticalHeader().defaultSectionSize(), False)
        if follow:
            bar.scrollTo(bar.maximum(), len(batch) <= 3)
            if bar.ani.state() == QAbstractAnimation.Running:
                bar.ani.setDuration(110)
