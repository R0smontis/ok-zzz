"""录制按键绑定与悬浮窗配置的回归测试。"""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from onedragon.base.geometry.rectangle import Rect
from pynput.keyboard import Key, KeyCode

from zzz_od.application.bagel.bagel_config import BagelConfig
from zzz_od.application.bagel.route import route_recorder
from zzz_od.application.bagel.route.recorder_bindings import (
    RecorderBindings,
    validate_binding_keys,
)
from zzz_od.application.bagel.route.recorder_overlay import RecorderOverlayBridge, hint_lines
from zzz_od.application.bagel.route.route_model import EXTRACT, POINT_KIND_LIST
from zzz_od.application.bagel.route.route_store import BagelRouteStore


def _recording_context(controller):
    return SimpleNamespace(
        controller=controller,
        run_context=SimpleNamespace(is_context_stop=False, is_context_running=True),
        screen_loader=SimpleNamespace(get_area=lambda *_: SimpleNamespace(pc_rect=Rect(0, 0, 100, 100))),
    )


def test_default_bindings_match_legacy_keys():
    """默认绑定必须与原硬编码一致：1-8 打点、退格撤销、F8 保存。"""
    bindings = RecorderBindings.defaults()
    assert bindings.kind_keys == {
        kind: str(index + 1) for index, (kind, _label) in enumerate(POINT_KIND_LIST)
    }
    assert bindings.undo_key == 'backspace'
    assert bindings.save_key == 'f8'
    assert bindings.validate() is None


def test_binding_validation_rejects_duplicates_invalid_and_mouse():
    """重复、无效、鼠标键名都给出中文原因；合法组合放行。"""
    base = RecorderBindings.defaults().kind_keys
    assert validate_binding_keys(base, 'backspace', 'f8') is None

    duplicated = validate_binding_keys(dict(base, box='1'), 'backspace', 'f8')
    assert '重复' in duplicated and '1' in duplicated

    undo_conflict = validate_binding_keys(base, '5', 'f8')
    assert '重复' in undo_conflict

    invalid = validate_binding_keys(dict(base, door='not a key!!'), 'backspace', 'f8')
    assert '无效' in invalid

    mouse = validate_binding_keys(dict(base, door='mouse_left'), 'backspace', 'f8')
    assert '无效' in mouse

    empty = validate_binding_keys(dict(base, door=''), 'backspace', 'f8')
    assert '无效' in empty

    # numpad 与功能键是合法键名
    assert validate_binding_keys(dict(base, door='numpad_5'), 'backspace', 'f8') is None
    assert validate_binding_keys(dict(base, door='numpad_١'), 'backspace', 'f8')
    assert validate_binding_keys(dict(base, door='insert'), 'backspace', 'f9') is None


def test_bindings_config_round_trip_and_invalid_fallback():
    """配置往返不丢键；无效项逐项回落默认，不影响其余自定义。"""
    custom = RecorderBindings(
        kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'q', 'box': 'numpad_4'},
        undo_key='delete',
        save_key='f9',
    )
    restored = RecorderBindings.from_config(custom.to_config())
    assert restored.to_config() == custom.to_config()
    assert restored.validate() is None

    dirty = RecorderBindings.from_config({
        'keys': {'beacon': 'q', 'box': 'mouse_left', 'door': '  '},
        'undo': 'mouse_right',
        'save': 'f9',
    })
    assert dirty.kind_keys['beacon'] == 'q'
    assert dirty.kind_keys['box'] == '4'  # 鼠标键回落默认
    assert dirty.kind_keys['door'] == '5'
    assert dirty.undo_key == 'backspace'
    assert dirty.save_key == 'f9'

    # 非字典/垃圾值整体回落默认
    assert RecorderBindings.from_config('junk').to_config() == RecorderBindings.defaults().to_config()
    assert RecorderBindings.from_config(None).to_config() == RecorderBindings.defaults().to_config()


def test_config_properties_validate_and_persist(monkeypatch, tmp_path):
    """record_keys/record_overlay 写入校验 + yaml 持久化往返。"""
    from onedragon.utils import os_utils
    monkeypatch.setattr(os_utils, '_work_dir', tmp_path)
    config = BagelConfig(0, 'one_dragon')
    # 默认读取
    assert config.record_keys['undo'] == 'backspace'
    assert config.record_overlay['show'] is True
    assert config.record_overlay['x'] is None
    assert config.record_overlay_show is True

    custom = RecorderBindings(kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'q'},
                              undo_key='delete', save_key='f9')
    config.record_keys = custom.to_config()
    reloaded = BagelConfig(0, 'one_dragon')
    assert reloaded.record_keys['keys']['beacon'] == 'q'
    assert reloaded.record_keys['undo'] == 'delete'
    assert reloaded.record_keys['save'] == 'f9'

    # 重复绑定写入被拒
    bad = custom.to_config()
    bad['keys']['box'] = 'q'
    with pytest.raises(ValueError, match='重复'):
        config.record_keys = bad

    # 悬浮窗几何与显隐
    config.record_overlay_show = False
    config.update_record_overlay_geometry(120, 80, 320, 260)
    reloaded = BagelConfig(0, 'one_dragon')
    overlay = reloaded.record_overlay
    assert overlay['show'] is False
    assert (overlay['x'], overlay['y'], overlay['w'], overlay['h']) == (120, 80, 320, 260)
    # 几何回写不动 show
    reloaded.update_record_overlay_geometry(1, 2, 3, 4)
    assert BagelConfig(0, 'one_dragon').record_overlay['show'] is False

    with pytest.raises(ValueError):
        config.record_overlay = {'show': 'yes'}


def test_config_validate_rejects_conflicting_stored_keys():
    """启动校验拒绝手改坏的绑定；缺项与合法值放行。"""
    config = BagelConfig(0, 'one_dragon')
    config.validate()  # 缺项不拦

    stored = RecorderBindings.defaults().to_config()
    stored['keys']['extract'] = '1'
    config.update('record_keys', stored)
    with pytest.raises(ValueError, match='录制按键绑定'):
        config.validate()

    config.data.pop('record_keys', None)
    config.validate()


def test_record_keys_text_setter_syncs_structured_config():
    """镜像文本写入时同步校验并写进 record_keys。"""
    config = BagelConfig(0, 'one_dragon')
    payload = RecorderBindings(kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'z'},
                               undo_key='delete', save_key='f10').to_config()
    config.record_keys_text = json.dumps(payload, ensure_ascii=False)
    reloaded = BagelConfig(0, 'one_dragon')
    assert reloaded.record_keys['keys']['beacon'] == 'z'
    assert json.loads(reloaded.record_keys_text)['keys']['beacon'] == 'z'

    with pytest.raises(ValueError, match='JSON'):
        config.record_keys_text = '{oops'


def test_recorder_end_to_end_with_custom_bindings(monkeypatch, tmp_path):
    """自定义键位端到端：q 打途径点、numpad_4 打箱子、delete 撤销、f9 保存。"""
    store = BagelRouteStore(None, data_dir=tmp_path)
    spawn = store.load_spawns()[0]
    layer = SimpleNamespace(name=spawn.layer, image_path=tmp_path / 'map.png', origin=(0, 0))
    x, y = round(spawn.x), round(spawn.y)
    centers = iter([(x, y), (x + 10, y), (x + 20, y), (x + 30, y)])
    locate = lambda _: (layer, .95, next(centers))
    monkeypatch.setattr(route_recorder, 'MultiMapLocator', lambda _: SimpleNamespace(lock_map=Mock(), locate=locate))
    monkeypatch.setattr(route_recorder, 'BagelRouteStore', lambda _: store)
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda hwnd: hwnd == 42)
    keys = Mock()

    def listener(on_press, on_release):
        keys.bind(on_press, on_release)
        return keys

    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    controller = Mock()
    controller.game_win.get_hwnd.return_value = 42
    ctx = _recording_context(controller)

    presses = iter([
        ('q', None),          # 途径点
        ('numpad_4', None),   # 普通箱子
        ('delete', None),     # 撤销箱子
        ('numpad_4', 'f9'),   # 再打箱子并保存
    ])

    def press(frame_press):
        on_press = keys.bind.call_args.args[0]
        key, extra = frame_press
        if key.startswith('numpad_'):
            event = KeyCode(vk=96 + int(key[-1]), char=key[-1])
            on_press(event)
            keys.bind.call_args.args[1](event)
        elif len(key) == 1:
            on_press(KeyCode.from_char(key))
        else:
            on_press(Key[key])
        if extra:
            on_press(Key[extra])

    frames = iter(range(1, 10))
    events = iter(list(presses))

    def screenshot():
        stamp = next(frames)
        press(next(events))
        return stamp, np.zeros((100, 100, 3), np.uint8)

    controller.screenshot.side_effect = screenshot
    bindings = RecorderBindings(
        kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'q', 'box': 'numpad_4'},
        undo_key='delete',
        save_key='f9',
    )
    recorder = route_recorder.BagelPointRecorder(ctx, '自定义键位', spawn, bindings=bindings, map_layers=[layer])
    recorder.run()
    assert recorder.failure is None
    saved = recorder.saved_route
    # delete 撤销了第一个箱子；第四个定位帧的箱子留到最后：途径点+箱子
    assert [(p.x, p.kind) for p in saved.points] == [(x, 'beacon'), (x + 30, 'box')]


def test_recorder_custom_save_key_ignores_default_f8(monkeypatch, tmp_path):
    """改键后旧的 F8 不再触发保存；数字键也不再打点。"""
    store = BagelRouteStore(None, data_dir=tmp_path)
    spawn = store.load_spawns()[0]
    layer = SimpleNamespace(name=spawn.layer, image_path=tmp_path / 'map.png', origin=(0, 0))
    x, y = round(spawn.x), round(spawn.y)
    centers = iter([(x + i * 8, y) for i in range(20)])
    locate = lambda _: (layer, .95, next(centers))
    monkeypatch.setattr(route_recorder, 'MultiMapLocator', lambda _: SimpleNamespace(lock_map=Mock(), locate=locate))
    monkeypatch.setattr(route_recorder, 'BagelRouteStore', lambda _: store)
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda hwnd: hwnd == 42)
    keys = Mock()
    def listener(on_press, on_release):
        keys.set_bound = on_press
        return keys

    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    controller = Mock()
    controller.game_win.get_hwnd.return_value = 42
    ctx = _recording_context(controller)
    points = Mock()

    # 绑定改为 q 打点、f9 保存；然后按 1（不再打点）、f8（不再保存）、q、f9
    steps = iter(['1', 'f8', 'q', 'f9'])
    frames = iter(range(1, 10))

    def screenshot():
        stamp = next(frames)
        key = next(steps)
        keys.set_bound(KeyCode.from_char(key) if len(key) == 1 else Key[key])
        return stamp, np.zeros((100, 100, 3), np.uint8)

    controller.screenshot.side_effect = screenshot
    bindings = RecorderBindings(
        kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'q'},
        save_key='f9',
    )
    recorder = route_recorder.BagelPointRecorder(ctx, '改键测试', spawn, on_point=points,
                                                 bindings=bindings, map_layers=[layer])
    recorder.run()
    # '1' 没打点、'f8' 没保存；'q' 打了 1 个、'f9' 触发保存
    assert [call.args[0].kind for call in points.call_args_list] == ['beacon']
    assert recorder.failure is None
    assert recorder.saved_route is not None


def test_hint_lines_follow_bindings():
    """按键提示从配置的绑定生成，不写死 1/F8。"""
    bindings = RecorderBindings(
        kind_keys={**RecorderBindings.defaults().kind_keys, 'beacon': 'q'},
        undo_key='delete',
        save_key='f9',
    )
    lines = hint_lines(bindings)
    assert lines[0] == 'q 途径点'
    assert '2 电子保险箱' in lines
    assert lines[-2] == 'delete 删除上一个点'
    assert lines[-1] == 'f9 保存并结束'
    defaults = hint_lines(RecorderBindings.defaults())
    assert defaults[0] == '1 途径点'
    assert defaults[-1] == 'f8 保存并结束'
    assert defaults[-2] == '退格 删除上一个点'


def test_overlay_bridge_snapshot_updates():
    """快照桥无显示环境可收集状态：打点/撤销/统计/状态。"""
    pytest.importorskip('PySide6')
    bridge = RecorderOverlayBridge(RecorderBindings.defaults(), '测试路线')
    emissions = []
    bridge.updated.connect(emissions.append)

    bridge.on_status('录制中：测试')
    point = SimpleNamespace(kind='beacon')
    bridge.on_point(point)
    bridge.on_point(SimpleNamespace(kind='box'))
    bridge.on_undo()
    bridge.on_stats({'layer': '雅努斯幻境/Custom', 'center': (11, 22), 'fps': 9.2, 'score': 0.5})

    snap = bridge.snapshot()
    assert snap['status'] == '录制中：测试'
    assert snap['count'] == 1
    assert snap['points'] == ['1. 途径点']
    assert snap['layer'] == '雅努斯幻境/Custom'
    assert snap['center'] == (11, 22)
    assert snap['hints'][0] == '1 途径点'
    assert emissions, '每次更新都应发出快照'
    # 快照副本与内部隔离
    snap['points'].append('x')
    assert bridge.snapshot()['points'] == ['1. 途径点']


def test_overlay_hook_degrades_without_gui():
    """没有 QApplication 时宿主静默返回 None，录制链路不受影响。"""
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is not None:
        pytest.skip('已有 QApplication 的环境不测降级路径')
    import src.tasks.bagel_recorder_overlay as hook
    config = SimpleNamespace(record_overlay={'show': True})
    assert hook.open_recorder_overlay(SimpleNamespace(), config, RecorderBindings.defaults()) is None
    hook.close_recorder_overlay()  # 不炸

    hidden = SimpleNamespace(record_overlay={'show': False})
    assert hook.open_recorder_overlay(SimpleNamespace(), hidden, RecorderBindings.defaults()) is None


def test_recording_ignores_key_repeat_and_releases_outside_game(monkeypatch, tmp_path):
    spawn = BagelRouteStore(None, data_dir=tmp_path).load_spawns()[0]
    ctx = _recording_context(Mock())
    ctx.controller.game_win.get_hwnd.return_value = 42
    foreground = True
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda _: foreground)
    listener = Mock()
    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    recorder = route_recorder.BagelPointRecorder(ctx, '按键测试', spawn)
    recorder._start_key_listener(42)
    press = listener.call_args.kwargs['on_press']
    release = listener.call_args.kwargs['on_release']
    for digit in '147':
        key = KeyCode.from_char(digit)
        press(key)
        release(key)
    press(KeyCode(vk=100, char='4'))
    recorder._drain_presses(spawn.layer, (spawn.x, spawn.y))
    assert [point.kind for point in recorder.route.points] == ['beacon', 'box']
    press(Key.backspace)
    press(Key.backspace)
    recorder._drain_presses(spawn.layer, (spawn.x, spawn.y))
    assert len(recorder.route.points) == 1
    foreground = False
    release(Key.backspace)
    foreground = True
    press(Key.backspace)
    recorder._drain_presses(spawn.layer, (spawn.x, spawn.y))
    assert not recorder.route.points
    recorder._stop_key_listener()


def test_recording_can_retry_after_location_timeout(monkeypatch, tmp_path):
    spawn = BagelRouteStore(None, data_dir=tmp_path).load_spawns()[0]
    ctx = _recording_context(Mock())
    ctx.controller.game_win.get_hwnd.return_value = 42
    monkeypatch.setattr(route_recorder, 'is_foreground', lambda _: True)
    listener = Mock()
    monkeypatch.setattr(route_recorder.keyboard, 'Listener', listener)
    clock = Mock(return_value=10.0)
    monkeypatch.setattr(route_recorder, 'time', SimpleNamespace(monotonic=clock))
    status = Mock()
    recorder = route_recorder.BagelPointRecorder(ctx, '定位中断', spawn, on_status=status)
    recorder._start_key_listener(42)
    press = listener.call_args.kwargs['on_press']
    release = listener.call_args.kwargs['on_release']
    for key in (KeyCode.from_char('1'), Key.f8):
        press(key)
        release(key)
    clock.return_value += route_recorder.POINT_PENDING_SECONDS
    recorder._drain_presses(spawn.layer, (spawn.x, spawn.y))
    assert not recorder.route.points and not recorder._save_requested
    status.assert_called_once_with('未确认打点位置，请重新打点')
    press(KeyCode.from_char('1'))
    press(Key.f8)
    recorder._drain_presses(spawn.layer, (spawn.x, spawn.y))
    assert len(recorder.route.points) == 1 and recorder._save_requested
    recorder._stop_key_listener()
