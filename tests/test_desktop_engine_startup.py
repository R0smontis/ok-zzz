"""The local Flutter process owns the window and system tray."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_window_search_discards_stale_win32_error_and_reports_new_errors(monkeypatch):
    import win32api
    from ok.device.capture_methods import hwnd_window
    from src.controls.win32_compat import prepare_window_search

    def find(*args, **kwargs):
        error = win32api.GetLastError()
        assert error == 0
        if args[0] == 'failure':
            raise OSError('window search failed')
        return args, kwargs

    monkeypatch.setattr(hwnd_window, 'find_hwnd', find)
    prepare_window_search()
    wrapped = hwnd_window.find_hwnd
    prepare_window_search()
    assert hwnd_window.find_hwnd is wrapped
    win32api.SetLastError(6)
    assert wrapped('game', selected_hwnd=7) == (('game',), {'selected_hwnd': 7})
    with pytest.raises(OSError, match='window search failed'):
        wrapped('failure')


def test_desktop_engine_prevents_duplicate_system_notifier(monkeypatch):
    import ok
    from PySide6 import QtCore, QtWidgets
    from src.desktop import host

    app = Mock()
    for mod, key in [(QtWidgets, 'QApplication'), (QtCore, 'QCoreApplication')]:
        monkeypatch.setattr(mod, key, SimpleNamespace(instance=lambda: app))
    manager = Mock()
    engine = SimpleNamespace(headless_app=SimpleNamespace(
        notification_manager=manager, overlay_state=lambda: {'boxes': False}))
    settings = {}
    def create(config):
        settings.update(config)
        return engine
    monkeypatch.setattr(ok, 'OK', create)
    assert host.create_engine({'gui': {}, 'onetime_tasks': ['task']}) == (app, engine)
    assert settings.get('web_runtime') is True
    assert settings['use_gui'] is False
    assert 'gui' not in settings and not settings.get('web_tabs')
    assert settings['onetime_tasks'] == ['task']
