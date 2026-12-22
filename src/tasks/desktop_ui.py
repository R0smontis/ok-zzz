"""ok-zzz 的桌面布局。保留 ok-script 的任务实例、信号和配置控件。"""
from functools import wraps
from types import MethodType

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget
from qfluentwidgets import (BodyLabel, ComboBox, FluentIcon as Icon, SearchLineEdit,
                            SubtitleLabel)
from qfluentwidgets.components.widgets.scroll_bar import SmoothScrollDelegate
from ok.ui.qt.Communicate import communicate
from ok.ui.qt.widget.Card import Card
from ok.ui.qt.widget.Tab import Tab
from src.tasks.task_presentation import SUMMARY_KEYS as _SUMMARY_KEYS


_GROUPS = {
    '战斗': {'charge_plan', 'notorious_hunt', 'shiyu_defense', 'life_on_line'},
    '探索': {'withered_domain', 'lost_void', 'world_patrol', 'bagel'},
    '日常': {'suibian_temple', 'intel_board', 'commission_assistant', 'random_play'},
    '工具': {'drive_disc_dismantle', 'redemption_code'},
}
_ICONS = {
    'charge_plan': Icon.CALORIES, 'notorious_hunt': Icon.FLAG, 'shiyu_defense': Icon.CERTIFICATE,
    'withered_domain': Icon.GLOBE, 'lost_void': Icon.ASTERISK,
    'world_patrol': Icon.MOVE, 'bagel': Icon.MARKET, 'suibian_temple': Icon.HOME,
    'intel_board': Icon.QUICK_NOTE, 'commission_assistant': Icon.PEOPLE, 'random_play': Icon.MOVIE,
    'life_on_line': Icon.GAME, 'drive_disc_dismantle': Icon.BROOM, 'redemption_code': Icon.TAG,
    'AutoCombatTask': Icon.GAME, 'DodgeAssistantTriggerTask': Icon.SPEED_HIGH,
    'AutoDialogueTriggerTask': Icon.CHAT, 'OneDragonDailyTask': Icon.CALENDAR,
    'DiagnosticRecordingTask': Icon.VIDEO, 'screenshot_helper': Icon.CAMERA,
    'predefined_team_checker': Icon.PEOPLE, 'mouse_sensitivity_checker': Icon.SPEED_MEDIUM,
}

def _show_current_setting(card, key):
    field = card.config_widget_by_key.get(_SUMMARY_KEYS.get(key))
    combo = getattr(field, 'combo_box', None)
    spin = getattr(field, 'spin_box', None)
    if combo is None and spin is None:
        return
    label = card.card.contentLabel
    card.header_text_layout.setSpacing(12)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    card.card.hBoxLayout.setStretchFactor(card.card.vBoxLayout, 100)

    def refresh():
        value = combo.currentText() if combo is not None else spin.text()
        label.setText(f'{field.title.text()}  {value}')
        label.setToolTip(label.text())
        label.setVisible(bool(value))

    if combo is not None:
        combo.currentTextChanged.connect(refresh)
    else:
        spin.valueChanged.connect(refresh)
    if card.reset_config is not None:
        card.reset_config.clicked.connect(refresh)
    refresh()


def compact_description(row, title):
    """说明留给悬停与辅助功能，避免长文本撑开表单。"""
    label = getattr(row, 'contentLabel', None)
    if label is not None and label.text():
        title.setToolTip(label.text())
        title.setAccessibleDescription(label.text())
        label.hide()


def _set_expand(card, isExpand):
    """复用 Fluent 的高度动画，反向操作从当前可见高度继续。"""
    if card.isExpand == isExpand or (isExpand and not getattr(card, '_expand_enabled', True)):
        return
    animation = card.expandAni
    animation.stop()
    height = card.viewLayout.sizeHint().height()
    visible = card.height() - card.card.height()
    card.spaceWidget.setFixedHeight(height)
    card.isExpand = isExpand
    card.setProperty('isExpand', isExpand)
    # 页头在 paintEvent 中读取展开状态，不必对整个表单重新应用样式。
    card.card.update()
    duration = 150 if card.isVisible() else 0
    # 设置关键帧也会触发 valueChanged，此时滚动条仍是上次的位置。
    with QSignalBlocker(animation):
        animation.setDuration(duration)
        animation.setStartValue(max(0, height - visible))
        animation.setEndValue(0 if isExpand else height)
        animation.start()
    if not duration:
        card.setFixedHeight(card.card.height() + (height if isExpand else 0))
    arrow = card.card.expandButton
    arrow.setExpand(isExpand)
    arrow.rotateAni.setDuration(duration)


def _compact_card(card, height=50):
    card.expandAni.stop()
    card.card.setFixedHeight(height)
    card.setViewportMargins(0, height, 0, 0)
    card.setFixedHeight(height)
    card.expandAni.setEasingCurve(QEasingCurve.OutCubic)
    card.setExpand = MethodType(_set_expand, card)
    if card.isExpand:
        card._adjustViewSize()
        card.verticalScrollBar().setValue(0)


def prepare_task_card(card):
    task, header = card.task, card.card
    if not type(task).__module__.startswith('src.tasks.'):
        return
    key = getattr(task, 'app_id', None) or type(task).__name__
    header.iconLabel.setIcon(_ICONS.get(key, Icon.DEVELOPER_TOOLS))
    header.iconLabel.setFixedSize(16, 16)
    header.iconLabel.show()
    header.hBoxLayout.insertSpacing(1, 12)
    name = header.titleLabel.text()
    header.expandButton.setAccessibleName(f'{name}设置')
    height = 50
    if getattr(task, 'recording_controls', False):
        # 这里的第二个标签是实时计时，录制按钮独占一行。
        header.hBoxLayout.removeWidget(card.button_container)
        header.vBoxLayout.addWidget(card.button_container, 0, Qt.AlignLeft)
        header.vBoxLayout.setSpacing(8)
        height = 92
    else:
        compact_description(header, header.titleLabel)
        if card.onetime:
            card.button_container.setAccessibleName(name)
            card.waiting_label.setMaximumWidth(140)
        else:
            card.enable_button.setAccessibleName(name)
        _show_current_setting(card, key)
    _compact_card(card, height)


class TaskFilter(QWidget):
    """筛选已有卡片，保留展开状态、未提交输入和调度顺序。"""

    def __init__(self, page):
        super().__init__(page.view)
        self.page = page
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(SubtitleLabel('任务', self))
        self.count = BodyLabel(self)
        row.addWidget(self.count)
        row.addStretch()
        self.group = ComboBox(self)
        self.group.setAccessibleName('任务分类')
        self.group.addItems(['全部分类', *_GROUPS])
        self.group.setFixedWidth(116)
        row.addWidget(self.group)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText('搜索任务')
        self.search.setAccessibleName('搜索任务')
        self.search.setMinimumWidth(142)
        self.search.setMaximumWidth(260)
        row.addWidget(self.search, 2)
        self.empty = BodyLabel('没有匹配的任务', page.view)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMinimumHeight(88)
        page.vBoxLayout.insertWidget(0, self)
        page.vBoxLayout.addWidget(self.empty)
        self.group.currentIndexChanged.connect(self.apply)
        self.search.textChanged.connect(self.apply)
        # 框架先重建任务列表，再重新应用当前筛选。
        for signal, slot in ((communicate.task_list_updated, self.apply),
                             (communicate.task, self._task_changed)):
            signal.connect(slot)
            self.destroyed.connect(lambda *_, event=signal, callback=slot: event.disconnect(callback))
        self.apply()

    def _task_changed(self, task):
        if self.group.currentIndex() or self.search.text():
            for card in self.page.card_widgets:
                if card.task is task:
                    if card.isHidden() == self._matches(card):
                        self.apply()
                    break

    def _matches(self, card):
        # 运行、暂停或排队时，停止按钮始终应当可达。
        if card.task.enabled:
            return True
        group = _GROUPS.get(self.group.currentText())
        query = self.search.text().strip().casefold()
        app_id = getattr(card.task, 'app_id', '') or ''
        return (group is None or app_id in group) and (
            query in card.card.titleLabel.text().casefold() or query in app_id.casefold())

    def apply(self):
        shown = 0
        for card in self.page.card_widgets:
            visible = self._matches(card)
            card.setVisible(visible)
            shown += int(visible)
        self.count.setText(f'{shown} 项')
        self.empty.setVisible(not shown)
        self.page.task_cards_view.setVisible(bool(shown))
        self.page.taskCardLayout.invalidate()
        self.page.task_cards_view.updateGeometry()


def tune_scroll(delegate):
    # 固定步长引擎按整帧出队，150 ms 在默认 60 Hz 下正好为 9 帧。
    for scroll in (delegate.verticalSmoothScroll, delegate.horizonSmoothScroll):
        for engine in (scroll.fixedStepScrollEngine, scroll.adaptiveScrollEngine):
            engine.duration = 150
            engine.acceleration = 0
    for bar in (delegate.vScrollBar, delegate.hScrollBar):
        bar.setScrollAnimation(130)


def _style_page(page):
    # 沿用框架原有的页边距、卡片和主题。任务列表和设置组使用同一间距。
    if hasattr(page, 'taskCardLayout'):
        page.taskCardLayout.setSpacing(8)
    for section in page.findChildren(Card):
        if section.title_layout:
            section.titleLabel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            section.titleLabel.setWordWrap(True)
    for delegate in page.findChildren(SmoothScrollDelegate):
        tune_scroll(delegate)


def _tune_navigation(panel):
    tune_scroll(panel.scrollArea.scrollDelagate)
    slide = panel.indicator.scaleSlideAni

    def shorten_slide(state):
        if state != QAbstractAnimation.Running:
            return
        # Fluent 在每次导航时重新指定两段动画的时长，默认共 600 ms。
        for animation in (slide.slidePosAni1, slide.slideLengthAni1):
            animation.setDuration(55)
        for animation in (slide.slidePosAni2, slide.slideLengthAni2):
            animation.setDuration(110)

    slide.slideAniGroup.stateChanged.connect(shorten_slide)


def prepare_window(window):
    from src.tasks.start_page import prepare_start_page
    window.setWindowTitle(window.windowTitle().replace(f' {window.version}', '', 1).strip())
    _tune_navigation(window.navigationInterface.panel)
    prepare_start_page(window.start_tab)
    for page in window.stackedWidget.findChildren(Tab):
        _style_page(page)
    for page, label in ((window.start_tab, '游戏连接'), (window.trigger_tab, '常驻助手'),
                        (getattr(window, 'notification_tab', None), '通知')):
        if page is not None:
            entry = window.navigationInterface.widget(page.objectName())
            entry.setText(label)
            entry.setToolTip(label)
    if window.onetime_tab is not None:
        window.onetime_tab.task_filter = TaskFilter(window.onetime_tab)
    if window.trigger_tab is not None:
        window.trigger_tab.vBoxLayout.insertWidget(0, SubtitleLabel('常驻助手', window.trigger_tab.view))
    settings = window.setting_tab
    settings.basic_group.cardLayout.setSpacing(8)
    settings.basic_group.titleLabel.setStyleSheet('font-size: 20px; font-weight: 600;')
    for page in window.global_config_tabs:
        if page.descriptionLabel is not None:
            page.titleLabel.setToolTip(page.descriptionLabel.text())
            page.descriptionLabel.hide()
    window.about_tab.version_card.contentLabel.hide()
    compact_description(settings.languageCard, settings.languageCard.titleLabel)
    settings.languageCard.setFixedHeight(50)
    for card in (settings.themeCard, *settings.config_groups):
        compact_description(card.card, card.card.titleLabel)
        _compact_card(card)


def install_desktop_ui():
    from ok.ui.qt.MainWindow import MainWindow
    original = MainWindow.__init__
    if getattr(original, '_zzz_desktop', False):
        return

    @wraps(original)
    def initialize(window, *args, **kwargs):
        original(window, *args, **kwargs)
        prepare_window(window)

    initialize._zzz_desktop = True
    MainWindow.__init__ = initialize
