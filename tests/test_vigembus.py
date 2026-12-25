"""Driver discovery must never create a ViGEm client or start an installer."""
import builtins
from unittest.mock import Mock, call

import pytest
import win32service as service
import winerror

from src.controls import interaction


@pytest.mark.parametrize('code,expected', [
    (winerror.ERROR_SERVICE_DOES_NOT_EXIST, 'missing'),
    (winerror.ERROR_ACCESS_DENIED, 'unknown'),
    (winerror.ERROR_SERVICE_MARKED_FOR_DELETE, 'unknown'),
])
def test_vigembus_only_missing_service_suggests_installation(monkeypatch, code, expected):
    monkeypatch.setattr(service, 'OpenSCManager', Mock(return_value=1))
    monkeypatch.setattr(service, 'OpenService', Mock(side_effect=service.error(code, 'OpenService', 'error')))
    close = Mock()
    monkeypatch.setattr(service, 'CloseServiceHandle', close)
    assert interaction.vigem_bus_status() == expected
    close.assert_called_once_with(1)
    assert ('安装指引' in interaction.background_unavailable()) == (expected == 'missing')


@pytest.mark.parametrize('state,expected', [
    (service.SERVICE_RUNNING, 'running'), (service.SERVICE_STOPPED, 'stopped'),
])
def test_vigembus_only_queries_status_and_releases_handles(monkeypatch, state, expected):
    real_import = builtins.__import__

    def guard(name, *args, **kwargs):
        assert not name.startswith('vgamepad')
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', guard)
    manager, driver, close = Mock(return_value=1), Mock(return_value=2), Mock()
    monkeypatch.setattr(service, 'OpenSCManager', manager)
    monkeypatch.setattr(service, 'OpenService', driver)
    monkeypatch.setattr(service, 'QueryServiceStatus', Mock(return_value=(1, state)))
    monkeypatch.setattr(service, 'CloseServiceHandle', close)
    assert interaction.vigem_bus_status() == expected
    manager.assert_called_once_with(None, None, service.SC_MANAGER_CONNECT)
    driver.assert_called_once_with(1, 'ViGEmBus', service.SERVICE_QUERY_STATUS)
    assert close.call_args_list == [call(2), call(1)]
    assert '安装指引' not in interaction.background_unavailable()
