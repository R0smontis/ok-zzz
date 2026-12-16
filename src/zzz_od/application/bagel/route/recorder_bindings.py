# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/route/recorder_bindings.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果录制按键绑定的数据定义、默认值与校验。

按键名是小写的 pynput 名字：单个字符、``keyboard.Key`` 成员名（f8、backspace…）
或 ``numpad_0`` 到 ``numpad_9``。校验规则与 ``src.controls.hotkey_settings.validate_hotkey``
一致（除去鼠标键：键盘监听器收不到鼠标键）；为保持录制模块不依赖 src 层，
这里不复用而按同一套规则实现，两者由测试对齐。

绑定可在配置里按账号自定义；缺项与无效项都回落到默认键位，
默认键位与插件原版完全一致：1-8 打点、退格撤销、F8 保存。
"""

from __future__ import annotations

from .route_model import POINT_KIND_LIST

DEFAULT_UNDO_KEY: str = 'backspace'
"""删除上一个点的默认按键。"""

DEFAULT_SAVE_KEY: str = 'f8'
"""保存并结束录制的默认按键。"""

DEFAULT_KIND_KEYS: dict[str, str] = {
    kind: str(index + 1) for index, (kind, _label) in enumerate(POINT_KIND_LIST)
}
"""各打点类型的默认按键：按类型清单顺序取 1-8。"""

MOUSE_BUTTONS: frozenset[str] = frozenset({'left', 'right', 'middle', 'x1', 'x2'})


def valid_key_name(value: object) -> bool:
    """按键名是否有效：单个字符、pynput Key 成员名、鼠标键名或 numpad_0-9。

    校验规则与 ``validate_hotkey`` 一致，调用方自行拒绝鼠标键。

    Args:
        value: 待检查的按键名。

    Returns:
        符合命名规则时为 True。
    """
    from pynput import keyboard
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    return bool(
        len(value) == 1
        or value in keyboard.Key.__members__
        or value.startswith('mouse_') and value[6:] in MOUSE_BUTTONS
        or value.startswith('numpad_') and len(value) == 8 and value[-1] in '0123456789'
    )


def validate_binding_keys(kind_keys: dict[str, str], undo_key: str, save_key: str) -> str | None:
    """校验一套录制绑定；合法返回 None，否则返回中文原因。

    要求：每个键名有效、不是鼠标键（键盘监听器收不到）、互不重复。

    Args:
        kind_keys: 类型标识到按键名的映射。
        undo_key: 撤销键。
        save_key: 保存键。
    """
    named: list[tuple[str, str]] = []
    for kind, label in POINT_KIND_LIST:
        key = kind_keys.get(kind)
        if not valid_key_name(key) or str(key).startswith('mouse_'):
            return f'{label}的按键「{key}」无效；请用单个字符、f8、space、backspace、numpad_0 这类按键名'
        named.append((key, label))
    for key, label in ((undo_key, '撤销'), (save_key, '保存')):
        if not valid_key_name(key) or str(key).startswith('mouse_'):
            return f'{label}键「{key}」无效；请用单个字符、f8、space、backspace、numpad_0 这类按键名'
        named.append((key, f'{label}键'))
    seen: dict[str, str] = {}
    for key, label in named:
        if key in seen:
            return f'按键「{key}」重复绑定：{seen[key]}与{label}不能使用同一个键'
        seen[key] = label
    return None


class RecorderBindings:
    """一套录制按键绑定：8 个打点键 + 撤销键 + 保存键。"""

    def __init__(
        self,
        kind_keys: dict[str, str] | None = None,
        undo_key: str = DEFAULT_UNDO_KEY,
        save_key: str = DEFAULT_SAVE_KEY,
    ) -> None:
        """
        Args:
            kind_keys: 类型标识到按键名；缺省用 1-8 默认键。
            undo_key: 删除上一个点的按键。
            save_key: 保存并结束录制的按键。
        """
        self.kind_keys: dict[str, str] = dict(DEFAULT_KIND_KEYS if kind_keys is None else kind_keys)
        self.undo_key: str = undo_key
        self.save_key: str = save_key

    @classmethod
    def defaults(cls) -> RecorderBindings:
        """默认绑定：1-8 打点、退格撤销、F8 保存。"""
        return cls()

    @classmethod
    def from_config(cls, data: object) -> RecorderBindings:
        """从配置值还原绑定；缺失或无效的部分回落到默认键位。

        Args:
            data: 配置里的 ``record_keys`` 值，期望是含按键名的字典。
        """
        bindings = cls.defaults()
        if not isinstance(data, dict):
            return bindings
        keys = data.get('keys')
        if isinstance(keys, dict):
            for kind in bindings.kind_keys:
                value = keys.get(kind)
                if valid_key_name(value) and not str(value).startswith('mouse_'):
                    bindings.kind_keys[kind] = value
        for field, attr in (('undo', 'undo_key'), ('save', 'save_key')):
            value = data.get(field)
            if valid_key_name(value) and not str(value).startswith('mouse_'):
                setattr(bindings, attr, value)
        return bindings

    def to_config(self) -> dict[str, object]:
        """序列化成可写进 yaml 配置的字典。"""
        return {'keys': dict(self.kind_keys), 'undo': self.undo_key, 'save': self.save_key}

    def key_to_kind(self) -> dict[str, tuple[str, str]]:
        """按键名到（类型标识, 中文名）的映射，录制时查表用。"""
        labels = dict(POINT_KIND_LIST)
        return {key: (kind, labels[kind]) for kind, key in self.kind_keys.items()}

    def key_of(self, kind: str) -> str:
        """某个类型的绑定按键。"""
        return self.kind_keys[kind]

    def display(self, key: str) -> str:
        """按键名的显示形式；退格用中文，其余原样展示。"""
        return {'backspace': '退格'}.get(key, key)

    def validate(self) -> str | None:
        """校验这套绑定；合法返回 None，否则返回中文原因。"""
        return validate_binding_keys(self.kind_keys, self.undo_key, self.save_key)
