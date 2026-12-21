"""ok-zzz 的桌面布局。保留 ok-script 的任务实例、信号和配置控件。"""
from functools import wraps
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QSizePolicy, QWidget
from qfluentwidgets import (BodyLabel, ComboBox, FluentIcon as Icon, SearchLineEdit,
                            SubtitleLabel, setCustomStyleSheet)
from ok.ui.qt.Communicate import communicate
from ok.ui.qt.widget.Card import Card
from ok.ui.qt.widget.Tab import Tab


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

# 每项只在标题下显示一个当前设置。使用控件已翻译的选项，避免暴露内部枚举或自由输入。
_SUMMARY_KEYS = {
    'charge_plan': 'restore_charge', 'notorious_hunt': 'weekly_challenge_start_weekday',
    'shiyu_defense': 'critical_max_node_idx', 'withered_domain': 'mission_name',
    'lost_void': 'challenge_config', 'world_patrol': 'daily_loop_count', 'bagel': 'mode',
    'suibian_temple': 'adventure_duration', 'intel_board': 'auto_battle_config',
    'commission_assistant': 'dialog_option', 'random_play': 'transport_point',
    'life_on_line': 'daily_plan_times', 'drive_disc_dismantle': 'dismantle_level',
    'AutoCombatTask': '战斗配置', 'DodgeAssistantTriggerTask': '闪避配置',
    'AutoDialogueTriggerTask': '剧情模式',
}


def _show_current_setting(card, key):
    field = card.config_widget_by_key.get(_SUMMARY_KEYS.get(key))
    combo = getattr(field, 'combo_box', None)
    spin = getattr(field, 'spin_box', None)
    if combo is None and spin is None:
        return
    label = card.card.contentLabel
    card.header_text_layout.setDirection(QBoxLayout.TopToBottom)
    card.header_text_layout.setStretch(1, 0)
    card.header_text_layout.setAlignment(Qt.AlignVCenter)
    card.header_text_layout.setSpacing(1)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    card.card.hBoxLayout.setStretchFactor(card.card.vBoxLayout, 100)
    label.setStyleSheet('font-size: 13px;')

    def refresh():
        value = combo.currentText() if combo is not None else spin.text()
        label.setText(f'{field.title.text()}  ·  {value}')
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


def prepare_task_card(card):
    task, header = card.task, card.card
    if not type(task).__module__.startswith('src.tasks.'):
        return
    key = getattr(task, 'app_id', None) or type(task).__name__
    header.iconLabel.setIcon(_ICONS.get(key, Icon.DEVELOPER_TOOLS))
    header.iconLabel.setFixedSize(19, 19)
    header.iconLabel.show()
    header.hBoxLayout.insertSpacing(1, 14)
    # 名称还用于调度和历史记录，仅在标题里用可随主题切换的矢量图标替代 emoji。
    name = re.sub(r'^[^\w\s]+\s+', '', header.titleLabel.text())
    header.titleLabel.setText(name)
    header.titleLabel.setStyleSheet('font-size: 15px; font-weight: 600;')
    header.expandButton.setAccessibleName(f'{name}设置')
    height = 60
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
    header.setFixedHeight(height)
    card.setViewportMargins(0, height, 0, 0)
    card.setFixedHeight(height)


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


def _style_page(page):
    page.vBoxLayout.setContentsMargins(20, 18, 20, 20)
    page.vBoxLayout.setSpacing(16)
    if hasattr(page, 'taskCardLayout'):
        page.taskCardLayout.setSpacing(8)
    for section in page.findChildren(Card):
        section.topLayout.setContentsMargins(14, 12, 14, 12)
        if section.title_layout:
            section.titleLabel.setStyleSheet('font-size: 16px; font-weight: 600;')
            section.titleLabel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            section.titleLabel.setWordWrap(True)
        setCustomStyleSheet(section,
            'QFrame#card { background: #ffffff; border: 1px solid #dce2e8; border-radius: 8px; }',
            'QFrame#card { background: #272d35; border: 1px solid #3b424b; border-radius: 8px; }')


def prepare_window(window):
    from src.tasks.start_page import prepare_start_page
    window.setWindowTitle(window.windowTitle().replace(f' {window.version}', '', 1).strip())
    for page in window.stackedWidget.findChildren(Tab):
        _style_page(page)
    for page, label in ((window.start_tab, '游戏连接'), (window.trigger_tab, '常驻助手'),
                        (getattr(window, 'notification_tab', None), '通知')):
        if page is not None:
            entry = window.navigationInterface.widget(page.objectName())
            entry.setText(label)
            entry.setToolTip(label)
    prepare_start_page(window.start_tab)
    if window.onetime_tab is not None:
        window.onetime_tab.task_filter = TaskFilter(window.onetime_tab)
    if window.trigger_tab is not None:
        window.trigger_tab.vBoxLayout.insertWidget(0, SubtitleLabel('常驻助手', window.trigger_tab.view))
    settings = window.setting_tab
    for page in window.global_config_tabs:
        if page.descriptionLabel is not None:
            page.titleLabel.setToolTip(page.descriptionLabel.text())
            page.descriptionLabel.hide()
    window.about_tab.version_card.contentLabel.hide()
    for item in [settings.themeCard.card, settings.languageCard, *(c.card for c in settings.config_groups)]:
        compact_description(item, item.titleLabel)
        item.titleLabel.setStyleSheet('font-size: 15px; font-weight: 600;')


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
