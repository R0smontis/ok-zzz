"""Share the existing theme and language preferences with the Windows client."""
import json
import logging
from pathlib import Path

from PySide6.QtCore import QSaveFile, QIODevice

_FILE = Path('configs/ui_config.json')
_OPTIONS = {
    'menuRatio': ('MainWindow', 'MenuRatio', range(150, 851)),
    'preview': ('MainWindow', 'GamePreview', None),
    'runAsAdmin': ('MainWindow', 'RunAsAdmin', (False, True)),
    'theme': ('QFluentWidgets', 'ThemeMode', ('Auto', 'Light', 'Dark')),
    'language': ('MainWindow', 'Language', ('Auto', 'zh_CN', 'zh_TW', 'en_US', 'es_ES', 'ja_JP', 'ko_KR')),
}
_PREVIEW_FLAGS = {'locked', 'docked', 'open', 'boxes'}
_PREVIEW_RANGES = {'x': (0, 1), 'y': (0, 1), 'width': (200, 1000)}


def _valid(name, value):
    if name == 'preview':
        return (isinstance(value, dict) and value.keys() == _PREVIEW_FLAGS | _PREVIEW_RANGES.keys()
                and all(type(value[key]) is bool for key in _PREVIEW_FLAGS)
                and all(type(value[key]) in (int, float) and low <= value[key] <= high
                        for key, (low, high) in _PREVIEW_RANGES.items()))
    if name == 'runAsAdmin':
        return type(value) is bool
    if name == 'menuRatio' and type(value) is not int:
        return False
    return name in _OPTIONS and value in _OPTIONS[name][2]


def _read():
    if not _FILE.exists():
        return {}
    data = json.loads(_FILE.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or any(not isinstance(data.get(group, {}), dict)
                                         for group, _, _ in _OPTIONS.values()):
        raise ValueError('界面设置格式错误')
    return data


def appearance():
    try:
        data = _read()
    except (ValueError, OSError):
        logging.getLogger('ok').warning('无法读取界面设置，暂时使用系统设置')
        data = {}
    result = {}
    for name, (group, key, _) in _OPTIONS.items():
        value = data.get(group, {}).get(key)
        if _valid(name, value):
            result[name] = value
        elif name in ('theme', 'language'):
            result[name] = 'Auto'
    return result


def save_appearance(name, value):
    if not _valid(name, value):
        raise ValueError('界面选项无效')
    group, key, _ = _OPTIONS[name]
    data = _read()
    data.setdefault(group, {})[key] = value
    _FILE.parent.mkdir(exist_ok=True, parents=True)
    content = json.dumps(data, ensure_ascii=False, indent=4).encode()
    output = QSaveFile(str(_FILE))
    if (not output.open(QIODevice.WriteOnly) or output.write(content) != len(content)
            or not output.commit()):
        raise OSError(output.errorString())
