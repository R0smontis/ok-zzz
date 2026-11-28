"""项目内的中文配置控件适配，不修改 ok-script 依赖或配置键。"""
import json
from importlib import import_module

from PySide6.QtWidgets import QVBoxLayout
from qfluentwidgets import ComboBox
from ok.ui.qt.tasks.ConfigLabelAndWidget import ConfigLabelAndWidget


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
        if current is not None and current not in self.options:
            self.options.append(current)
            labels[current] = f'已有配置：{current}'
        self.combo_box.blockSignals(True)
        try:
            self.combo_box.clear()
            self.combo_box.addItems([str(labels.get(value, value)) for value in self.options])
        finally:
            self.combo_box.blockSignals(False)

    def _refresh(self):
        self._set_choices(self.refresh_schema())
        self.update_value()

    def _text_changed(self, _text):
        self._changed(self.combo_box.currentIndex())

    def _changed(self, index):
        if 0 <= index < len(self.options):
            self.update_config(self.options[index])

    def update_value(self):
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

class BagelRecordKeysWidget(ConfigLabelAndWidget):
    """录制按键绑定编辑：逐键一个文本框，填 pynput 按键名（1、q、f8、backspace、numpad_0…）。

    失焦或回车时校验并立即写回应用配置；重复或无效键名弹红色提示且不保存。
    """

    def __init__(self, description, config, key, schema, task):
        super().__init__(description, config, key)
        self.task = task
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

    def _app_config(self):
        """录制绑定直接写应用配置（账号隔离）；任务配置只存 JSON 镜像供界面复原。"""
        ctx = getattr(self.task, 'ctx', None)
        if ctx is None or getattr(ctx, 'run_context', None) is None:
            return None
        try:
            return ctx.run_context.get_config('bagel', instance_idx=ctx.current_instance_idx)
        except Exception:
            return None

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
        app_config = self._app_config()
        if app_config is None:
            return
        try:
            app_config.record_keys = bindings.to_config()
        except ValueError as error:
            self._show_error(edit, str(error))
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
        app_config = self._app_config()
        if app_config is not None:
            from zzz_od.application.bagel.route.recorder_bindings import RecorderBindings
            bindings = RecorderBindings.from_config(app_config.record_keys)
        else:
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
        original_update(self)
        if self.status_bar.titleLabel.text() == self.tr('Waiting for task to be enabled'):
            self.status_bar.hide()

    start_card.update_status = update_status
    start_card._zzz_status = True


def install_option_widgets():
    """只适配明确声明的应用选项；其它依赖控件仍走原来的工厂。"""
    from src.tasks.diagnostic_controls import install_diagnostic_controls
    install_diagnostic_controls()
    _install_start_card_status()
    task_card = import_module('ok.ui.qt.tasks.TaskCard').TaskCard
    if not getattr(task_card, '_zzz_default_expanded', False):
        original_init = task_card.__init__

        def initialize(self, task, onetime):
            original_init(self, task, onetime)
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
        elif isinstance(schema, dict) and schema.get('type') == 'bagel_record_keys':
            widget = BagelRecordKeysWidget(description, config, key, schema, task)
        elif isinstance(schema, dict) and schema.get('type') == 'ordered_choices':
            widget = AppPriorityWidget(description, config, key, schema)
        elif isinstance(schema, dict) and schema.get('localized_choices'):
            refresh = None
            if key == 'route_override' and getattr(task, 'app_id', None) == 'bagel':
                from src.tasks.app_option_ui import option_schema
                refresh = lambda: option_schema('bagel', key)
            widget = AppChoiceWidget(description, config, key, schema, refresh_schema=refresh)
        else:
            widget = original(config_type, description, config, key, value, task)
        if isinstance(schema, dict) and schema.get('label'):
            widget.title.setText(schema['label'])
        elif key in OPTION_LABELS:
            widget.title.setText(OPTION_LABELS[key])
        project_task = task is not None and type(task).__module__.startswith('src.tasks.')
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
