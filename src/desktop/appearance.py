"""Share the existing theme and language preferences with the Windows client."""
import json
import logging
from pathlib import Path

from PySide6.QtCore import QSaveFile, QIODevice

_FILE = Path('configs/ui_config.json')
_OPTIONS = {
    'menuRatio': ('MainWindow', 'MenuRatio', range(150, 851)),
    'theme': ('QFluentWidgets', 'ThemeMode', ('Auto', 'Light', 'Dark')),
    'language': ('MainWindow', 'Language', ('Auto', 'zh_CN', 'zh_TW', 'en_US', 'es_ES', 'ja_JP', 'ko_KR')),
}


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
    for name, (group, key, options) in _OPTIONS.items():
        value = data.get(group, {}).get(key)
        if name == 'menuRatio':
            if type(value) is int and value in options:
                result[name] = value
        else:
            result[name] = value if value in options else 'Auto'
    return result


def save_appearance(name, value):
    if (name not in _OPTIONS or value not in _OPTIONS[name][2] or
            name == 'menuRatio' and type(value) is not int):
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
