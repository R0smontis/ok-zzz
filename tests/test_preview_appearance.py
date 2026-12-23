import json

import pytest

from src.desktop import appearance


PREVIEW = dict(x=0.0, y=0.0, width=340.0, locked=True, docked=True, open=True, boxes=False)


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / 'ui_config.json'
    monkeypatch.setattr(appearance, '_FILE', path)
    return path


@pytest.mark.parametrize('preview', [
    PREVIEW,
    dict(PREVIEW, x=1, y=0.25, width=200, docked=False, boxes=True),
    dict(PREVIEW, x=0, y=1.0, width=1000.0, locked=False, open=False),
])
def test_preview_round_trip_preserves_other_preferences(config, preview):
    assert appearance.appearance() == {'theme': 'Auto', 'language': 'Auto'}
    appearance.save_appearance('runAsAdmin', False)
    appearance.save_appearance('preview', preview)
    appearance.save_appearance('menuRatio', 640)
    assert appearance.appearance() == dict(theme='Auto', language='Auto', runAsAdmin=False,
                                           menuRatio=640, preview=preview)
    assert json.loads(config.read_text(encoding='utf8'))['MainWindow']['GamePreview'] == preview


@pytest.mark.parametrize('invalid', [
    None, [], 0, 'preview', {}, dict(PREVIEW, extra=1),
    *[{k: v for k, v in PREVIEW.items() if k != missing} for missing in PREVIEW],
    *[dict(PREVIEW, **{flag: 1}) for flag in ('locked', 'docked', 'open', 'boxes')],
    dict(PREVIEW, x=True), dict(PREVIEW, y='1'), dict(PREVIEW, width=None),
    dict(PREVIEW, x=-0.01), dict(PREVIEW, y=1.01),
    dict(PREVIEW, width=199.99), dict(PREVIEW, width=1000.01),
    dict(PREVIEW, x=float('nan')), dict(PREVIEW, y=float('inf')), dict(PREVIEW, width=-float('inf')),
])
def test_invalid_preview_is_ignored_on_read_and_rejected_on_save(config, invalid):
    saved = json.dumps({'MainWindow': {'GamePreview': invalid, 'Language': 'zh_CN'}})
    config.write_text(saved, encoding='utf8')
    assert appearance.appearance() == {'theme': 'Auto', 'language': 'zh_CN'}
    with pytest.raises(ValueError, match='界面选项无效'):
        appearance.save_appearance('preview', invalid)
    assert config.read_text(encoding='utf8') == saved
