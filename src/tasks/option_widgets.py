"""项目内的中文配置控件适配，不修改 ok-script 依赖或配置键。"""
import json
from importlib import import_module

from PySide6.QtWidgets import QListWidget, QStyleFactory, QVBoxLayout
from qfluentwidgets import ComboBox, isDarkTheme, themeColor
from qfluentwidgets.components.widgets.combo_box import ComboBoxMenu
from ok.ui.qt.tasks.ConfigLabelAndWidget import ConfigLabelAndWidget


class _ChoiceMenu(ComboBoxMenu):
    """任务、设置及动态表单共用 Fluent 的选单和选择信号。"""

    def __init__(self, box):
        self._has_icons = any(not item.icon.isNull() for item in box.items)
        super().__init__(box)
        from src.tasks.desktop_ui import tune_scroll
        tune_scroll(self.view.scrollDelegate)
        # 样式随组合框销毁，避免 PySide 在菜单 DeferredDelete 期间同时释放样式。
        if not hasattr(box, '_menu_style'):
            box._menu_style = QStyleFactory.create('fusion')
            box._menu_style.setParent(box)
        self.setStyle(box._menu_style)
        self.setItemHeight(34)
        color = themeColor()
        alpha = 38 if isDarkTheme() else 22
        self.view.setStyleSheet(
            f'#comboListWidget::item:selected {{ background: rgba('
            f'{color.red()}, {color.green()}, {color.blue()}, {alpha}); border-radius: 6px; }}')

    def _hasItemIcon(self):
        return self._has_icons

    def addAction(self, action):
        # 选项在打开时一次填完。沿用框架构建的动作和禁用状态，最后统一量尺寸。
        QListWidget.addItem(self.view, self._createActionItem(action))

    def setMaxVisibleItems(self, count):
        self.view.setMinimumWidth(self.parent().width())
        super().setMaxVisibleItems(min(count, 10) if count > 0 else 10)

    def exec(self, *args, **kwargs):
        result = super().exec(*args, **kwargs)
        self.aniManager.ani.setDuration(130)
        return result


def _choice_menu(box):
    return _ChoiceMenu(box)


class _RefreshingComboBox(ComboBox):
    def __init__(self, refresh):
        super().__init__()
        self.refresh = refresh

    def _showComboMenu(self):
        self.refresh()
        super()._showComboMenu()


class AppChoiceWidget(ConfigLabelAndWidget):
    def __init__(self, description, config, key, schema, refresh_schema=None):
        super().__init__(description, config, key)
        self.refresh_schema = refresh_schema
        self.combo_box = _RefreshingComboBox(self._refresh) if refresh_schema else ComboBox()
        if not refresh_schema:
            self._set_choices(schema)
        self.combo_box.setMinimumWidth(180)
        self.add_widget(self.combo_box, stretch=0)
        self.update_value()
        # 先写配置，ConfigCard 随后订阅同一个信号才能读到最新值。
        self.combo_box.currentTextChanged.connect(self._text_changed)

    def _set_choices(self, schema):
        current = self.config.get(self.key)
        self.options = list(schema['options'])
        labels = dict(schema.get('option_labels', {}))
        if current is not None and current not in self.options and not self.refresh_schema:
            self.options.append(current)
            labels[current] = f'已有配置：{current}'
        self.combo_box.blockSignals(True)
        try:
            self.combo_box.clear()
            if self.refresh_schema:
                self.combo_box.setPlaceholderText('请重新选择' if current not in self.options else '')
            self.combo_box.addItems([str(labels.get(value, value)) for value in self.options])
        finally:
            self.combo_box.blockSignals(False)

    def _refresh(self):
        self.update_value()

    def _text_changed(self, _text):
        self._changed(self.combo_box.currentIndex())

    def _changed(self, index):
        if 0 <= index < len(self.options):
            self.update_config(self.options[index])

    def update_value(self):
        if self.refresh_schema:
            self._set_choices(self.refresh_schema())
        value = self.config.get(self.key)
        self.combo_box.blockSignals(True)
        self.combo_box.setCurrentIndex(self.options.index(value) if value in self.options else -1)
        self.combo_box.blockSignals(False)


class AppPriorityWidget(ConfigLabelAndWidget):
    """按先后顺序选择兑换物品，仍保存为原有的 JSON 数组文本。"""
    def __init__(self, description, config, key, schema):
        super().__init__(description, config, key)
        self.options = [None, *schema['options']]
        labels = schema['option_labels']
        layout = QVBoxLayout()
        self.boxes = []
        for index in range(len(schema['options'])):
            box = ComboBox()
            box.addItems(['不兑换', *[labels.get(value, value) for value in schema['options']]])
            box.setToolTip(f'兑换优先级 {index + 1}')
            box.setMinimumWidth(180)
            layout.addWidget(box)
            self.boxes.append(box)
        self.add_layout(layout, stretch=0)
        self.update_value()
        for box in self.boxes:
            box.currentIndexChanged.connect(self._changed)

    def _changed(self, _index):
        values = []
        for box in self.boxes:
            index = box.currentIndex()
            value = self.options[index] if index >= 0 else None
            if value is not None and value not in values:
                values.append(value)
        self.update_config(json.dumps(values, ensure_ascii=False))
        self.update_value()

    def update_value(self):
        try:
            values = self.config.get(self.key, '[]')
            values = json.loads(values) if isinstance(values, str) else values
        except (ValueError, TypeError):
            values = []
        for index, box in enumerate(self.boxes):
            value = values[index] if index < len(values) else None
            box.blockSignals(True)
            box.setCurrentIndex(self.options.index(value) if value in self.options else -1)
            box.blockSignals(False)

class BagelCleanStepsWidget(ConfigLabelAndWidget):
    """每一行对应一次出售，编辑只更新当前表单。"""

    def __init__(self, description, config, key):
        super().__init__(description, config, key)
        from qfluentwidgets import PushButton
        self.rows = QVBoxLayout()
        self.add_layout(self.rows, stretch=0)
        self.add_button = PushButton('添加步骤')
        self.add_button.clicked.connect(self._add)
        self.rows.addWidget(self.add_button)
        self.update_value()

    def update_value(self):
        from zzz_od.application.bagel.defs import CLEAN_TYPES, CLEAN_QUALITIES
        try:
            steps = json.loads(self.config[self.key])
            if not isinstance(steps, list):
                raise ValueError
            for step in steps:
                if not isinstance(step, dict):
                    raise ValueError
                for field, allowed in (('types', CLEAN_TYPES), ('qualities', CLEAN_QUALITIES)):
                    names = step.get(field)
                    if (not isinstance(names, list) or any(n not in allowed for n in names)
                            or len(names) != len(set(names))):
                        raise ValueError
        except (ValueError, TypeError):
            # 保留原值，直到用户明确重建步骤。
            self.steps = []
            self.add_button.setText('出售步骤无效，重新创建')
        else:
            self.steps = steps
            self.add_button.setText('添加步骤')
        self._render()

    def _render(self):
        from PySide6.QtWidgets import QGridLayout, QLabel, QWidget
        from qfluentwidgets import PushButton
        from zzz_od.application.bagel.defs import CLEAN_TYPES, CLEAN_QUALITIES
        while self.rows.count() > 1:
            row = self.rows.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        for i, step in enumerate(self.steps):
            row = QWidget(self)
            grid = QGridLayout(row)
            grid.setContentsMargins(0, 4, 0, 4)
            grid.addWidget(QLabel(f'第 {i + 1} 步'), 0, 0, 1, 3)
            for col, (text, delta) in enumerate((('上移', -1), ('下移', 1), ('删除', 0)), 3):
                button = PushButton(text)
                button.setEnabled(0 <= i + delta < len(self.steps))
                button.clicked.connect(lambda _, index=i, d=delta: self._change(index, d))
                grid.addWidget(button, 0, col)
            for j, name in enumerate(CLEAN_TYPES):
                self._checkbox(grid, step['types'], name, 1 + j // 3, j % 3 * 2, 2)
            grid.addWidget(QLabel('品质'), 3, 0)
            for j, name in enumerate(CLEAN_QUALITIES, 1):
                self._checkbox(grid, step['qualities'], name, 3, j, 1)
            self.rows.insertWidget(i, row)

    def _checkbox(self, grid, names, name, row, col, span):
        from qfluentwidgets import CheckBox
        box = CheckBox(name)
        box.setChecked(name in names)
        def toggle(checked):
            if checked:
                names.append(name)
            else:
                names.remove(name)
            self._write()
        box.toggled.connect(toggle)
        grid.addWidget(box, row, col, 1, span)

    def _write(self):
        self.update_config(json.dumps(self.steps, ensure_ascii=False))

    def _add(self):
        self.add_button.setText('添加步骤')
        self.steps.append({'types': [], 'qualities': []})
        self._write()
        self._render()

    def _change(self, index, delta):
        step = self.steps.pop(index)
        if delta:
            self.steps.insert(index + delta, step)
        self._write()
        self._render()


class BagelRecordKeysWidget(ConfigLabelAndWidget):
    """仅编辑当前表单，避免取消设置后仍改写账号配置。"""

    def __init__(self, description, config, key):
        super().__init__(description, config, key)
        from PySide6.QtWidgets import QGridLayout, QLabel, QWidget
        from qfluentwidgets import LineEdit
        from zzz_od.application.bagel.route.route_model import POINT_KIND_LIST

        holder = QWidget(self)
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self.edits = {}
        fields = [(kind, label) for kind, label in POINT_KIND_LIST]
        fields.append(('undo', '撤销'))
        fields.append(('save', '保存'))
        for index, (field, label) in enumerate(fields):
            row, column = divmod(index, 2)
            grid.addWidget(QLabel(label, holder), row, column * 2)
            edit = LineEdit(holder)
            edit.setFixedWidth(90)
            edit.editingFinished.connect(lambda field=field: self._commit(field))
            grid.addWidget(edit, row, column * 2 + 1)
            self.edits[field] = edit
        self.add_widget(holder, stretch=0)
        self.update_value()

    def _bindings_from_edits(self):
        from zzz_od.application.bagel.route.recorder_bindings import RecorderBindings
        keys = {kind: self.edits[kind].text().strip().lower() for kind, _label in self._kind_fields()}
        return RecorderBindings(
            kind_keys=keys,
            undo_key=self.edits['undo'].text().strip().lower(),
            save_key=self.edits['save'].text().strip().lower(),
        )

    @staticmethod
    def _kind_fields():
        from zzz_od.application.bagel.route.route_model import POINT_KIND_LIST
        return POINT_KIND_LIST

    def _commit(self, field):
        edit = self.edits[field]
        bindings = self._bindings_from_edits()
        problem = bindings.validate()
        if problem is not None:
            self._show_error(edit, problem)
            self.update_value()
            return
        self.update_config(json.dumps(bindings.to_config(), ensure_ascii=False, sort_keys=True))

    @staticmethod
    def _show_error(edit, problem):
        from qfluentwidgets import InfoBar, InfoBarPosition
        edit.setFocus()
        InfoBar.error(title='按键无效', content=problem, parent=edit.window(),
                      position=InfoBarPosition.TOP, duration=3000)

    def update_value(self):
        from zzz_od.application.bagel.route.recorder_bindings import RecorderBindings
        try:
            raw = json.loads(self.config.get(self.key) or '{}')
        except (ValueError, TypeError):
            raw = {}
        bindings = RecorderBindings.from_config(raw)
        for kind, _label in self._kind_fields():
            self.edits[kind].setText(bindings.kind_keys[kind])
        self.edits['undo'].setText(bindings.undo_key)
        self.edits['save'].setText(bindings.save_key)


def _install_start_card_status():
    """首页状态栏只显示运行、断开等真实状态；空闲时的「点击选择任务开始」提示不显示。"""
    start_card = import_module('ok.ui.qt.start.StartCard').StartCard
    if getattr(start_card, '_zzz_status', False):
        return
    original_update = start_card.update_status

    def update_status(self):
        from src.runtime.status_hub import _on_gui_thread, _queue_update
        if not _on_gui_thread(self):
            _queue_update(self)
            return
        original_update(self)
        hotkey = self.basic_options.get('Start/Stop')
        if hotkey:
            self.start_button.setText(self.start_button.text().removesuffix(f'({hotkey})'))
        status = self.status_bar
        if status.title == self.tr('Waiting for task to be enabled'):
            status.hide()
        status.setToolTip(status.title)
        if not status.isHidden():
            status.setMinimumWidth(0)
            if hasattr(status, 'compact_layout'):
                status.compact_layout.refresh()

    start_card.update_status = update_status
    start_card._zzz_status = True


def install_option_widgets():
    """只适配明确声明的应用选项；其它依赖控件仍走原来的工厂。"""
    from src.tasks.diagnostic_controls import install_diagnostic_controls
    install_diagnostic_controls()
    _install_start_card_status()
    ComboBox._createComboMenu = _choice_menu
    task_card = import_module('ok.ui.qt.tasks.TaskCard').TaskCard
    if not getattr(task_card, '_zzz_default_expanded', False):
        original_init = task_card.__init__

        def initialize(self, task, onetime):
            from src.tasks.desktop_ui import prepare_task_card
            original_init(self, task, onetime)
            prepare_task_card(self)
            if getattr(task, 'default_expanded', False):
                self.setExpand(True)

        task_card.__init__ = initialize
        task_card._zzz_default_expanded = True
    card = import_module('ok.ui.qt.tasks.ConfigCard')
    if getattr(card.config_widget, '_zzz_options', False):
        return
    original = card.config_widget

    def factory(config_type, description, config, key, value, task):
        from src.tasks.app_option_ui import OPTION_LABELS
        schema = (config_type or {}).get(key, {})
        if isinstance(schema, dict) and schema.get('type') == 'daily_plan':
            from src.tasks.plan_widgets import DailyPlanWidget
            widget = DailyPlanWidget(description, config, key, schema, task)
        elif isinstance(schema, dict) and schema.get('type') == 'charge_plans':
            from src.tasks.plan_widgets import ChargePlanWidget
            widget = ChargePlanWidget(description, config, key, schema)
        elif isinstance(schema, dict) and schema.get('type') == 'bagel_clean_steps':
            widget = BagelCleanStepsWidget(description, config, key)
        elif isinstance(schema, dict) and schema.get('type') == 'bagel_record_keys':
            widget = BagelRecordKeysWidget(description, config, key)
        elif isinstance(schema, dict) and schema.get('type') == 'ordered_choices':
            widget = AppPriorityWidget(description, config, key, schema)
        elif isinstance(schema, dict) and schema.get('localized_choices'):
            refresh = None
            if key in ('route_override', 'keycard_room', 'difficulty') and getattr(task, 'app_id', None) == 'bagel':
                from src.tasks.app_option_ui import option_schema
                refresh = lambda: option_schema('bagel', key, config=config)
            widget = AppChoiceWidget(description, config, key, schema, refresh_schema=refresh)
            if key == 'mode' and getattr(task, 'app_id', None) == 'bagel':
                from ok import og
                from qfluentwidgets import PushButton
                from zzz_od.application.bagel.gui.route_web_editor import open_route_editor
                editor = PushButton('可视化路线编辑器')
                editor.clicked.connect(lambda: open_route_editor(og.my_app.context, lambda: task.running))
                widget.add_widget(editor, stretch=0)
            if refresh and key == 'route_override':
                from qfluentwidgets import PushButton
                from src.tasks.plan_widgets import BagelRoutesDialog
                button = PushButton('出生点路线')
                button.clicked.connect(lambda: BagelRoutesDialog(task, config, widget).exec())
                widget.add_widget(button, stretch=0)
                widget.routes_button = button
                button.setEnabled(config.get(key) == '')
                widget.combo_box.currentTextChanged.connect(lambda: button.setEnabled(config.get(key) == ''))
        else:
            widget = original(config_type, description, config, key, value, task)
        if isinstance(schema, dict) and schema.get('label'):
            widget.title.setText(schema['label'])
        elif key in OPTION_LABELS:
            widget.title.setText(OPTION_LABELS[key])
        project_task = task is not None and type(task).__module__.startswith('src.tasks.')
        if key in OPTION_LABELS or project_task or task is None:
            from src.tasks.desktop_ui import compact_description
            compact_description(widget, widget.title)
            if isinstance(widget, (BagelCleanStepsWidget, BagelRecordKeysWidget)):
                from PySide6.QtWidgets import QBoxLayout
                widget.layout.setDirection(QBoxLayout.TopToBottom)
                widget.layout.takeAt(1)
                widget.layout.setSpacing(8)
        if key in OPTION_LABELS or project_task:
            from qfluentwidgets import SwitchButton
            switch = getattr(widget, 'switch_button', None)
            if isinstance(switch, SwitchButton):
                switch.setOnText('是')
                switch.setOffText('否')
        return widget

    factory._zzz_options = True
    card.config_widget = factory
    original_buttons = card.ConfigContentMixin.add_buttons

    def localized_buttons(self):
        from src.tasks.app_option_ui import OPTION_LABELS
        original_buttons(self)
        if hasattr(self, 'scrollWidget'):
            # 展开动画用与表单等高的留白占位。多行编辑器不能被压缩成单行的最小高度。
            from PySide6.QtWidgets import QSizePolicy
            self.view.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        if getattr(self.task, 'app_id', None) == 'bagel':
            fields = self.config_widget_by_key
            for parent, child in (('map', 'route_override'), ('map', 'keycard_room'),
                                  ('mode', 'route_override'), ('mode', 'difficulty')):
                if parent in fields and child in fields:
                    fields[parent].combo_box.currentTextChanged.connect(fields[child].update_value)
        project_task = self.task is not None and type(self.task).__module__.startswith('src.tasks.')
        if not project_task and not any(key in OPTION_LABELS for key in self.default_config or {}):
            return
        if self.reset_config is not None:
            self.reset_config.setText('恢复默认设置')
        if self.viewLayout.count():
            row = self.viewLayout.itemAt(self.viewLayout.count() - 1).widget()
            if hasattr(row, 'title'):
                row.title.setText('操作')
                from qfluentwidgets import PushButton
                for button in row.findChildren(PushButton):
                    if button is not self.reset_config:
                        button.setText('添加开始菜单快捷方式')

    card.ConfigContentMixin.add_buttons = localized_buttons
