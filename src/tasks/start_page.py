"""连接页布局与列表绘制。选择、刷新、启动继续使用框架原有的控件。"""
from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, Slot
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QSizePolicy, QStyle, QVBoxLayout
from qfluentwidgets import (BodyLabel, FlowLayout, FluentIcon as Icon, ListItemDelegate, isDarkTheme,
                            themeColor)
from qfluentwidgets.common.icon import writeSvg
from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.widget.Card import Card

from src.controls.interaction import BackgroundGamepad, Pynput
from src.tasks.runtime_log import RuntimeLogView


class _HeaderLayout(QObject):
    """按钮随运行状态和翻译改变宽度，放不下时整体移到第二行。"""

    def __init__(self, header):
        super().__init__(header)
        self.layout = header.hBoxLayout
        while self.layout.count():
            self.layout.takeAt(0)
        self.layout.setContentsMargins(16, 10, 16, 10)
        self.layout.setSpacing(10)
        self.heading = QHBoxLayout()
        self.heading.setSpacing(12)
        self.heading.addWidget(header.iconLabel)
        self.heading.addLayout(header.vBoxLayout)
        self.heading.addStretch()
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        for button in (header.capture_button, header.refresh_button, header.start_button):
            self.actions.addWidget(button)
        self.layout.addLayout(self.heading)
        self.layout.addLayout(self.actions)
        header.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        header.installEventFilter(self)

    def eventFilter(self, header, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            required = self.heading.minimumSize().width() + self.actions.minimumSize().width()
            wrap = required + self.layout.spacing() > self.layout.contentsRect().width()
            direction = QBoxLayout.TopToBottom if wrap else QBoxLayout.LeftToRight
            if self.layout.direction() != direction:
                self.layout.setDirection(direction)
            height = max(68, self.layout.minimumSize().height())
            if header.height() != height:
                header.setFixedHeight(height)
        return False


class _EmptyDeviceLabel(BodyLabel):
    """独立于设备索引，视口销毁时由 Qt 自动断开模型信号。"""

    def __init__(self, items):
        super().__init__(items.viewport())
        self.setText('未发现游戏窗口')
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.model = items.model()
        self.model.rowsInserted.connect(self.refresh)
        self.model.rowsRemoved.connect(self.refresh)
        self.model.modelReset.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self):
        self.setVisible(self.model.rowCount() == 0)


class _StatusIcon:
    """颜色固定，避免旋转动画每一帧都重新读取、着色和解析 SVG。"""

    def __init__(self, icon, color):
        self.svg = QSvgRenderer(writeSvg(icon.path(), fill=color).encode())

    def render(self, painter, rect, theme):
        self.svg.render(painter, rect)


class _StatusLayout(QObject):
    """固定标题行高度，长状态只缩短显示，完整文本仍可悬停查看。"""

    def __init__(self, status):
        super().__init__(status)
        self.status = status
        status.setCursor(Qt.PointingHandCursor)
        status.running_icon = _StatusIcon(Icon.SYNC, '#16a085')
        status.done_icon = _StatusIcon(Icon.PAUSE, '#c88429')
        status.deltaAngle = 6
        status.titleLabel.setTextFormat(Qt.PlainText)
        status.titleLabel.setStyleSheet('font-size: 13px; font-weight: 400;')
        status.rotateTimer.stop()
        status.rotateTimer.setInterval(16)
        status.installEventFilter(self)

    def eventFilter(self, status, event):
        if event.type() == QEvent.Hide:
            status.rotateTimer.stop()
        elif event.type() in (QEvent.Show, QEvent.Resize):
            self.refresh()
        return False

    def refresh(self):
        status = self.status
        label = status.titleLabel
        label.setText(label.fontMetrics().elidedText(status.title, Qt.ElideRight, max(0, status.width() - 46)))
        label.adjustSize()
        if status.isVisible() and not status.isDone:
            if not status.rotateTimer.isActive():
                status.rotateTimer.start()
        else:
            status.rotateTimer.stop()


class _ConnectionItem(ListItemDelegate):
    """只改变显示，不改变列表中的原始名称、设备数据或选择索引。"""

    def sizeHint(self, option, index):
        return QSize(120, 56)

    @staticmethod
    def _labels(index):
        device = index.data(Qt.UserRole)
        if device:
            name = device.get('nick') or device.get('exe') or '绝区零'
            info = '  ·  '.join(str(s) for s in (device.get('address'), device.get('resolution')) if s)
            return Icon.PROJECTOR, name, info, '已连接' if device.get('connected') else '未连接'
        text = index.data() or ''
        if text == BackgroundGamepad.label:
            return Icon.GAME, '后台模式', '虚拟手柄 · ViGEmBus', ''
        if text == Pynput.label:
            return Icon.COMMAND_PROMPT, '前台模式', '键鼠 · 切换至游戏窗口', ''
        return Icon.GAME, text, '', ''

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(0, 2, 0, -2)
        selected = option.state & QStyle.State_Selected
        dark = isDarkTheme()
        ink = QColor('#f4f6fa' if dark else '#172638')
        muted = QColor('#bdc9d6' if dark else '#526577')
        accent = themeColor()
        if selected or option.state & QStyle.State_MouseOver:
            fill = QColor(accent if selected else ink)
            fill.setAlpha(38 if dark and selected else 22 if selected else 12)
            painter.setBrush(fill)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 6, 6)
        if selected:
            painter.setBrush(accent)
            painter.drawRoundedRect(rect.left(), rect.top()+12, 3, rect.height()-24, 1.5, 1.5)
        icon, name, info, state = self._labels(index)
        middle = rect.center().y()
        icon.render(painter, QRectF(rect.left()+15, middle-9, 18, 18))
        left = rect.left()+46
        right = rect.right()-12
        font = QFont(option.font)
        font.setPixelSize(13)
        painter.setFont(font)
        if state:
            width = painter.fontMetrics().horizontalAdvance(state) + 14
            painter.setPen(ink)
            painter.drawText(QRect(right-width, middle-12, width, 24), Qt.AlignRight | Qt.AlignVCenter, state)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#14b58d') if state == '已连接' else muted)
            painter.drawEllipse(right-width, middle-4, 8, 8)
            right -= width+16
        elif selected:
            Icon.ACCEPT.render(painter, QRectF(right-14, middle-7, 14, 14))
            right -= 22
        width = max(0, right-left)
        if info:
            painter.setPen(muted)
            if state and painter.fontMetrics().horizontalAdvance(info) > width:
                info = str(index.data(Qt.UserRole).get('resolution') or info)
            painter.drawText(QRect(left, middle, width, 21), Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(info, Qt.ElideRight, width))
        font.setPixelSize(14)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(QRect(left, middle-21 if info else middle-11, width, 22), Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.ElideRight, width))
        painter.restore()


def prepare_start_page(page):
    header = page.start_card
    header.iconLabel.setIcon(Icon.CONNECT)
    header.iconLabel.setFixedSize(22, 22)
    header.titleLabel.setText('游戏连接')
    header.titleLabel.setStyleSheet('font-size: 20px; font-weight: 600;')
    header.contentLabel.hide()
    page.log_view = RuntimeLogView(page.view)
    page.log_card = Card('运行日志', page.log_view, stretch=1)
    page.log_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
    page.log_card.vBoxLayout.setSpacing(4)
    page.log_card.topLayout.setContentsMargins(8, 4, 8, 6)
    page.vBoxLayout.insertWidget(1, page.log_card, 3)
    page.vBoxLayout.setStretchFactor(page.selector_widget, 2)

    # 状态与日志共用标题行。保留原来的点击跳转，暂停、恢复时不移动日志。
    status = header.status_bar
    visible = not status.isHidden()
    header.hBoxLayout.removeWidget(status)
    page.log_card.title_layout.addStrut(34)
    page.log_card.add_top_widget(status)
    page.log_card.title_layout.setStretchFactor(status, 1)
    status.compact_layout = _StatusLayout(status)
    status.setVisible(visible)
    header.responsive_layout = _HeaderLayout(header)

    # 框架在刷新和切换窗口时仍通过 capture_list 同步已保存的截图方式。
    selector = page.selector_widget.layout()
    selector.removeWidget(page.capture_container)
    page.capture_container.hide()
    selector.setSpacing(DesignToken.SECTION_SPACING)
    selector.setStretch(0, 1)
    page.selector_widget.setMinimumHeight(0)
    page.selector_widget.setMaximumHeight(242)
    for section, items, title in (
            (page.device_container, page.device_list, '游戏窗口'),
            (page.interaction_container, page.interaction_list, '交互方式')):
        section.titleLabel.setText(title)
        section.topLayout.setContentsMargins(10, 8, 10, 8)
        items.setAccessibleName(title)
        items.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        items.setMinimumHeight(116)
        items.setItemDelegate(_ConnectionItem(items))
    QVBoxLayout(page.device_list.viewport()).addWidget(_EmptyDeviceLabel(page.device_list))

    # 重用按钮和原有信号。窄窗口下换行，所有操作仍可通过页面纵向滚动访问。
    flow = FlowLayout()
    flow.setHorizontalSpacing(8)
    flow.setVerticalSpacing(8)
    while page.debug_layout.count():
        widget = page.debug_layout.takeAt(0).widget()
        if widget is not None:
            flow.addWidget(widget)
    page.debug_layout.addLayout(flow)
