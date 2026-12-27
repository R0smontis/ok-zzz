"""使用真实 Qt 控件验证中文显示、存储类型和条件控件。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon
from ok import og
from ok.ui.qt.tasks.ConfigCard import ConfigCard
from ok.util.config import Config
from src.tasks.app_option_ui import OPTION_LABELS, configure_app_options, option_schema
from zzz_od.application.app_options_data import APP_OPTIONS

_QT_APP = None


def test_global_recognition_settings_accept_strict_qt_translation(monkeypatch, tmp_path):
    global _QT_APP
    from src.runtime.inference import recognition_config
    from src.tasks.option_widgets import install_option_widgets
    from ok.ui.qt.settings.GlobalConfigCard import GlobalConfigCard
    _QT_APP = QApplication.instance() or QApplication([])
    app = SimpleNamespace(tr=lambda text: _QT_APP.translate('ok', text))
    monkeypatch.setattr(og, 'app', app)
    monkeypatch.setattr(og, 'config', {'gui_title': 'ok-zzz'})
    install_option_widgets()
    settings = Config(recognition_config.name, recognition_config.default_config, folder=str(tmp_path))
    card = GlobalConfigCard(settings, recognition_config)
    try:
        box = card.config_widget_by_key['识别帧率上限'].combo_box
        assert box.currentText() == '30 帧/秒'
        box.setCurrentText('20 帧/秒')
        assert settings['识别帧率上限'] == 20
        box.setCurrentText('60 帧/秒')
        assert settings['识别帧率上限'] == 60
        combat_box = card.config_widget_by_key['战斗识别帧率上限'].combo_box
        assert combat_box.currentText() == '50 帧/秒'
        combat_box.setCurrentText('40 帧/秒')
        assert settings['战斗识别帧率上限'] == 40
        assert settings['识别帧率上限'] == 60
    finally:
        card.close()
        card.deleteLater()
        _QT_APP.processEvents()


@pytest.fixture
def ui_task(monkeypatch, tmp_path):
    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    app = SimpleNamespace(tr=lambda text: text)  # 翻译未加载也必须显示中文
    monkeypatch.setattr(og, 'app', app)
    monkeypatch.setattr(og, 'config', {'gui_title': 'ok-zzz'})
    cards = []

    def create(cls):
        task = cls(executor=SimpleNamespace(scene=None), app=app)
        task.config = Config(cls.__name__, task.default_config, folder=str(tmp_path), validator=task.validate)
        configure_app_options(task)
        card = ConfigCard(task, task.name, task.config, task.description, task.default_config,
                          task.config_description, task.config_type, FluentIcon.INFO)
        cards.append(card)
        return task, card

    yield create
    for card in cards:
        card.close()
        card.deleteLater()
    _QT_APP.processEvents()


def test_story_mode_migration_is_persisted_before_rendering(monkeypatch, tmp_path):
    from src.tasks.dialogue_task import AutoDialogueTriggerTask
    from ok.core.events import communicate
    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    app = SimpleNamespace(tr=lambda text: text)
    monkeypatch.setattr(og, 'app', app)
    monkeypatch.setattr(og, 'config', {'gui_title': 'ok-zzz'})
    task = AutoDialogueTriggerTask(executor=SimpleNamespace(scene=None), app=app)
    old = dict(task.default_config, **{'剧情模式': '跳过剧情 + 自动点击', '对话选项': '第一个',
                                     '对话点击间隔秒': .8})
    (tmp_path / 'AutoDialogueTriggerTask.json').write_text(json.dumps(old, ensure_ascii=False), encoding='utf-8')
    task.config = Config(type(task).__name__, task.default_config, folder=str(tmp_path), validator=task.validate)
    task.on_create()
    card = ConfigCard(task, task.name, task.config, task.description, task.default_config,
                      task.config_description, task.config_type, FluentIcon.INFO)
    try:
        card.show()
        _QT_APP.processEvents()
        box = card.config_widget_by_key['剧情模式'].combo_box
        assert box.isVisible() and box.currentText() == '跳过剧情'
        assert [box.itemText(i) for i in range(box.count())] == ['自动点击', '等待剧情自动播放', '跳过剧情']
        box.setCurrentText('自动点击')
        box.setCurrentText('跳过剧情')
        saved = Config(type(task).__name__, task.default_config, folder=str(tmp_path))
        assert saved['剧情模式'] == '跳过剧情'
        assert saved['对话选项'] == '第一个' and saved['对话点击间隔秒'] == .8
    finally:
        communicate.executor_paused.disconnect(task._on_executor_paused)
        card.close()
        card.deleteLater()
        _QT_APP.processEvents()


def test_all_application_parameters_have_chinese_titles(ui_task):
    from src.tasks import app_tasks
    for metadata in APP_OPTIONS:
        if metadata['app_id'] == 'one_dragon' or 'error' in metadata:
            continue
        cls = next(cls for cls in vars(app_tasks).values()
                   if isinstance(cls, type) and getattr(cls, 'app_id', None) == metadata['app_id'])
        task, card = ui_task(cls)
        assert card.reset_config.text() == '恢复默认设置'
        for option in metadata.get('options', []):
            key = option['key']
            assert key in OPTION_LABELS, (task.app_id, key)
            assert card.config_widget_by_key[key].title.text() == OPTION_LABELS[key]
            if option['type'] == 'enum' or option_schema(task.app_id, key) is not None:
                widget = card.config_widget_by_key[key]
                assert hasattr(widget, 'combo_box') or hasattr(widget, 'boxes'), (task.app_id, key)


def test_chinese_enum_choice_saves_original_internal_value(ui_task):
    from src.tasks.app_tasks import App_SuibianTemple
    task, card = ui_task(App_SuibianTemple)
    box = card.config_widget_by_key['adventure_duration'].combo_box
    assert box.currentText() == '20小时'
    box.setCurrentText('6小时')
    assert task.config['adventure_duration'] == 'HOUR_6'
    mission = card.config_widget_by_key['adventure_mission_1'].combo_box
    mission.setCurrentText('制造区1-1')
    assert task.config['adventure_mission_1'] == 'CRAFT_1_1'
    priority = card.config_widget_by_key['pawnshop_omnicoin_priority']
    priority.boxes[0].setCurrentText('不兑换')
    assert json.loads(task.config['pawnshop_omnicoin_priority'])[0] == 'SENIOR_INVESTIGATOR_LOG'
    card.reset_clicked()
    assert box.currentText() == '20小时'
    assert priority.boxes[0].currentText() == '高保真母盘'


def test_shiyu_presets_are_one_based_and_independent(ui_task):
    from src.tasks.app_tasks import App_ShiyuDefense
    task, card = ui_task(App_ShiyuDefense)
    first, second = [card.config_widget_by_key[f'critical_team_{i}'].combo_box for i in (1, 2)]
    assert (first.currentText(), second.currentText()) == ('预备编队 1', '预备编队 2')
    third = card.config_widget_by_key['critical_team_3'].combo_box
    assert first.count() == second.count() == third.count() == 20
    assert third.currentText() == '预备编队 3'
    first.setCurrentText('预备编队 20')
    assert (task.config['critical_team_1'], task.config['critical_team_2']) == (20, 2)


def test_suibian_resource_controls(ui_task):
    from src.tasks.app_tasks import App_SuibianTemple
    task, card = ui_task(App_SuibianTemple)
    quantity = card.config_widget_by_key['craft_quantity_limit'].spin_box
    assert quantity.value() == 1
    quantity.setValue(0)
    assert task.config['craft_quantity_limit'] == 0
    for key in ('sales_restock_enabled', 'yum_cha_submit_enabled', 'pawnshop_purchase_enabled'):
        assert key in card.config_widget_by_key
        assert task.config[key] is False
    assert task.config['boo_box_refresh_limit'] == 0
    assert task.config['good_goods_quantity_limit'] == 1
    assert task.config['adventure_dispatch_enabled'] is True
    from src.desktop.forms import fields
    schema = {f['key']: f for f in fields(task, task.config)}
    assert schema['good_goods_purchase_enabled']['conditions'][0]['keys'] == ['good_goods_quantity_limit']
    assert schema['craft_quantity_limit']['min'] == 0
    assert len(schema['adventure_dispatch_enabled']['conditions'][0]['keys']) == 5
    for key, limit in [('boo_box_refresh_limit', 20), ('good_goods_quantity_limit', 300)]:
        spin = card.config_widget_by_key[key].spin_box
        assert spin.minimum() == schema[key]['min'] == 0
        assert spin.maximum() == schema[key]['max'] == limit
        for invalid in (-1, limit + 1, True, str(limit)):
            with pytest.raises(ValueError):
                task._parse_option(key, invalid)


@pytest.mark.parametrize('node, teams', [(2, (2, 2, 3)), (5, (1, 1, 2))])
def test_shiyu_rejects_duplicate_presets_before_changing_app_config(ui_task, monkeypatch, node, teams):
    from unittest.mock import Mock
    from src.tasks.app_tasks import App_ShiyuDefense
    task, _card = ui_task(App_ShiyuDefense)
    task.config.update(critical_max_node_idx=node, critical_team_1=teams[0],
                       critical_team_2=teams[1], critical_team_3=teams[2])
    saved = SimpleNamespace(data={}, team_list=[], update=Mock(), save=Mock())
    ctx = SimpleNamespace(current_instance_idx=0,
                          run_context=SimpleNamespace(get_config=Mock(return_value=saved)))
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(context=ctx))
    with pytest.raises(ValueError, match='预备编队'):
        task.apply_options()
    saved.update.assert_not_called()
    saved.save.assert_not_called()


def test_numeric_choice_preserves_integer_and_legacy_custom_values(ui_task):
    from src.tasks.app_tasks import App_NotoriousHunt, App_WorldPatrol, App_IntelBoard
    task, card = ui_task(App_NotoriousHunt)
    box = card.config_widget_by_key['weekly_challenge_start_weekday'].combo_box
    box.setCurrentText('周三')
    assert task.config['weekly_challenge_start_weekday'] == 3
    assert isinstance(task.config['weekly_challenge_start_weekday'], int)
    team, team_card = ui_task(App_IntelBoard)
    team_box = team_card.config_widget_by_key['predefined_team_idx'].combo_box
    team_box.setCurrentText('预备编队 2')
    assert team.config['predefined_team_idx'] == 1
    team_card.reset_clicked()
    assert team_box.currentText() == '不指定预备编队'
    task, _card = ui_task(App_WorldPatrol)
    task.config['auto_battle'] = '自定义战斗模板'
    configure_app_options(task)
    assert '自定义战斗模板' in task.config_type['auto_battle']['options']
    assert '中央制造区' in task.config_type['route_list']['options']


def test_matrix_custom_team_controls_and_ids(ui_task):
    from src.tasks.app_tasks import App_LostVoid
    task, card = ui_task(App_LostVoid)
    card.setExpand(True)
    mode = card.config_widget_by_key['matrix_team_mode'].combo_box
    role = card.config_widget_by_key['matrix_agent_1']
    assert role.isHidden()
    mode.setCurrentText('自定义编队')
    assert not role.isHidden()
    role.combo_box.setCurrentText('安比')
    assert task.config['matrix_agent_1'] == 'anby'
    mode.setCurrentText('沿用挑战配置')
    assert role.isHidden()


def test_generator_recognizes_stored_enum_names():
    from tools.gen_app_tasks import find_enum_choices
    from zzz_od.application.suibian_temple import suibian_temple_config as temple
    assert 'HOUR_6' in find_enum_choices(temple, 'HOUR_20')
    assert 'S1' in find_enum_choices(temple, 'S4')


def test_invalid_matrix_options_do_not_save_or_activate_game(ui_task, monkeypatch):
    from unittest.mock import Mock
    from src.tasks.app_tasks import App_LostVoid
    task, _card = ui_task(App_LostVoid)
    task.config.update(mission_name='矩阵行动', matrix_team_mode='自定义编队',
                       matrix_agent_1='anby', matrix_agent_2='anby')
    saved = SimpleNamespace(data={}, update=Mock(), save=Mock())
    ctx = SimpleNamespace(current_instance_idx=0, init_for_application=Mock(),
                          run_context=SimpleNamespace(get_config=Mock(return_value=saved)))
    monkeypatch.setattr(og, 'my_app', SimpleNamespace(context=ctx))
    task.log_error = Mock()
    with pytest.raises(ValueError, match='不能重复'):
        task.run()
    saved.update.assert_not_called()
    saved.save.assert_not_called()
    ctx.init_for_application.assert_not_called()


def test_bagel_panel_selects_recording_and_saved_route(ui_task, monkeypatch, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QSignalSpy, QTest
    from shiboken6 import isValid
    from src.tasks.app_tasks import App_Bagel
    from zzz_od.application.bagel.route import route_store
    from zzz_od.application.bagel.route.route_model import BEACON, BagelRoutePoint

    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    store = route_store.BagelRouteStore(None)
    spawn = store.load_spawns()[0]
    task, card = ui_task(App_Bagel)
    card.show()
    card.setExpand(True)
    selected = card.config_widget_by_key['route_override'].combo_box
    assert selected.findText('新录制路线') == -1
    mode = card.config_widget_by_key['mode'].combo_box
    assert mode.currentText() == '跑刀'
    mode.setCurrentText('录制路线')
    assert task.config['mode'] == 'record'
    fields = card.config_widget_by_key
    assert fields['route_override'].isHidden()
    assert not fields['record_keys_text'].isHidden()
    mode.setCurrentText('开房卡')
    assert fields['record_keys_text'].isHidden() and fields['difficulty'].isHidden()
    assert not fields['keycard_room'].isHidden() and fields['buy_keycard_count'].isHidden()
    fields['auto_buy_keycard'].switch_button.setChecked(True)
    assert not fields['buy_keycard_count'].isHidden()
    for name in ('撤离', '战斗'):
        mode.setCurrentText(name)
        assert fields['buy_keycard_count'].isHidden() and fields['keycard_room'].isHidden()
        assert not fields['loadout_preset'].isHidden() and not fields['difficulty'].isHidden()
        assert not fields['max_loadout_value'].isHidden()
        assert fields['extract_combat'].isHidden() == (name != '撤离')
        assert fields['run_combat'].isHidden()
    mode.setCurrentText('跑刀')
    assert fields['extract_combat'].isHidden() and not fields['run_combat'].isHidden()
    assert fields['loadout_preset'].isHidden() and not fields['route_override'].isHidden()
    assert fields['max_loadout_value'].isHidden()
    assert task.config['auto_buy_keycard'] is True
    # 同一个组合框重复刷新，确保前一个弹窗已销毁且新路线仍能选中。
    for name in ('新录制路线', '再次录制路线'):
        assert selected.findText(name) == -1
        route = store.create_custom_route(
            name, spawn.spawn_id, points=[BagelRoutePoint(spawn.x, spawn.y, spawn.layer, BEACON)],
        )
        QTest.mouseClick(selected, Qt.MouseButton.LeftButton)
        menu = selected.dropMenu
        assert menu is not None and menu.isVisible()
        animation = menu.aniManager.ani
        if animation.state() == animation.State.Running:
            assert QSignalSpy(animation.finished).wait(2000)
        index = selected.findText(route.name)
        assert index >= 0 and menu.actions()[index].text() == route.name
        item = menu.view.item(index)
        menu.view.scrollToItem(item)
        rect = menu.view.visualItemRect(item)
        assert menu.view.viewport().rect().contains(rect.center())
        QTest.mouseClick(menu.view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        assert selected.currentText() == route.name
        assert task.config['route_override'] == str(route.ref)
        assert not menu.isVisible()
        QCoreApplication.sendPostedEvents(menu, QEvent.Type.DeferredDelete)
        assert not isValid(menu)


def test_bagel_choices_follow_map_and_mode_without_overwriting_selection(ui_task, monkeypatch, tmp_path):
    from src.tasks.app_tasks import App_Bagel
    from zzz_od.application.bagel.route import route_store
    from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT, BagelRoutePoint

    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    store = route_store.BagelRouteStore(None)
    spawn = store.load_spawns()[0]
    start = BagelRoutePoint(spawn.x, spawn.y, spawn.layer, BEACON)
    end = BagelRoutePoint(spawn.x + 10, spawn.y, spawn.layer, EXTRACT)
    run = store.create_custom_route('仅跑刀', spawn.spawn_id, points=[start])
    store.create_custom_route('可撤离', spawn.spawn_id, points=[start, end])
    task, card = ui_task(App_Bagel)
    fields = card.config_widget_by_key
    routes = fields['route_override'].combo_box
    difficulty = fields['difficulty'].combo_box
    rooms = fields['keycard_room'].combo_box
    assert rooms.count() == 1
    routes.setCurrentText(run.name)
    for name in ('撤离', '战斗'):
        fields['mode'].combo_box.setCurrentText(name)
        assert routes.findText(run.name) == -1 and routes.findText('可撤离') >= 0
        assert task.config['route_override'] == str(run.ref)
        assert routes.currentIndex() == -1 and routes.text() == '请重新选择'
        assert difficulty.currentIndex() == -1 and difficulty.findText('高危') == -1
        assert task.config['difficulty'] == '高危'
    fields['map'].combo_box.setCurrentText('城郊幻境')
    assert routes.findText('可撤离') == -1
    assert rooms.findText(store.load_rooms()[0].name) >= 0
    fields['mode'].combo_box.setCurrentText('跑刀')
    fields['map'].combo_box.setCurrentText(spawn.map_id)
    assert routes.currentText() == run.name and rooms.count() == 1
    assert difficulty.currentText() == '高危'
    fields['mode'].combo_box.setCurrentText('撤离')
    difficulty.setCurrentText('常规')
    assert task.config['difficulty'] == '常规'


def test_bagel_spawn_routes_dialog(ui_task, monkeypatch, tmp_path):
    from src.tasks.app_tasks import App_Bagel
    from src.tasks.plan_widgets import BagelRoutesDialog
    from zzz_od.application.bagel.route import route_store
    from zzz_od.application.bagel.route.route_model import BEACON, BagelRoutePoint
    monkeypatch.setattr(route_store, 'get_plugin_data_dir', lambda _: tmp_path)
    store = route_store.BagelRouteStore(None)
    before = store.load_catalog()
    spawn = before.spawns[0]
    custom = store.create_custom_route('备用线路', spawn.spawn_id, points=[
        BagelRoutePoint(spawn.x, spawn.y, spawn.layer, BEACON)])
    task, card = ui_task(App_Bagel)
    field = card.config_widget_by_key['route_override']
    field.combo_box.setCurrentText(custom.name)
    assert not field.routes_button.isEnabled()
    field.combo_box.setCurrentIndex(0)
    assert field.routes_button.isEnabled()
    dialog = BagelRoutesDialog(task, task.config, card)
    assert set(dialog.boxes) == {s.spawn_id for s in before.spawns if s.map_id == spawn.map_id and not s.rally_only}
    dialog.boxes[spawn.spawn_id].setCurrentText(custom.name)
    dialog.reject()
    assert store.load_catalog().active == before.active
    dialog = BagelRoutesDialog(task, task.config, card)
    dialog.boxes[spawn.spawn_id].setCurrentText(custom.name)
    dialog.save()
    assert dialog.result() == dialog.DialogCode.Accepted, dialog.error.text()
    after = store.load_catalog()
    assert after.active == {**before.active, spawn.spawn_id: custom.ref}
    assert after.keycard == before.keycard
    dialog = BagelRoutesDialog(task, dict(task.config, mode='extract'), card)
    assert dialog.boxes[spawn.spawn_id].currentIndex() == -1
    dialog.save()
    assert '不可用' in dialog.error.text()
    assert store.load_catalog().active == after.active
