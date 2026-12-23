"""Desktop permission requests are mocked. No app or UAC dialog is launched."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from src.desktop import appearance, elevation, updates


@pytest.fixture
def prompt(monkeypatch, tmp_path):
    exe = tmp_path / '安装 目录' / 'app' / 'ok-zzz.exe'
    monkeypatch.setattr(sys, 'executable', str(exe))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'argv', [str(exe)])
    monkeypatch.setattr(appearance, '_FILE', tmp_path / 'configs/ui_config.json')
    monkeypatch.delenv('OKZZZ_UPDATE_RESTART', raising=False)
    monkeypatch.setattr(elevation.win32security, 'OpenProcessToken', Mock())
    monkeypatch.setattr(elevation.win32security, 'GetTokenInformation', Mock(return_value=0))
    shell = Mock(return_value=42)
    monkeypatch.setattr(elevation.win32api, 'ShellExecute', shell)
    return shell


def test_default_off_strict_boolean_and_other_settings_preserved(prompt):
    assert not elevation.relaunch_if_requested()
    appearance.save_appearance('theme', 'Dark')
    for value in (0, 1, 'true', None, [], {}):
        with pytest.raises(ValueError):
            appearance.save_appearance('runAsAdmin', value)
    path = appearance._FILE
    path.write_text('{"MainWindow":{"RunAsAdmin":1},"QFluentWidgets":{"ThemeMode":"Dark"}}', encoding='utf8')
    assert not elevation.relaunch_if_requested()
    appearance.save_appearance('runAsAdmin', True)
    appearance.save_appearance('menuRatio', 590)
    assert appearance.appearance()['runAsAdmin'] is True
    appearance.save_appearance('runAsAdmin', False)
    assert not elevation.relaunch_if_requested()
    assert json.loads(path.read_text(encoding='utf8')) == {
        'MainWindow': {'RunAsAdmin': False, 'MenuRatio': 590}, 'QFluentWidgets': {'ThemeMode': 'Dark'}}
    prompt.assert_not_called()


def test_install_consent_is_saved_after_launch_and_child_never_repeats(prompt):
    sys.argv.append('--first-install-admin')
    assert elevation.relaunch_if_requested()
    assert sys.argv == [sys.executable]
    prompt.assert_called_once_with(0, 'runas', sys.executable, '--admin-relaunch',
                                   str(Path(sys.executable).parent), elevation.win32con.SW_SHOWNORMAL)
    assert appearance.appearance()['runAsAdmin'] is True
    sys.argv.append('--admin-relaunch')
    assert not elevation.relaunch_if_requested()
    assert sys.argv == [sys.executable]
    assert prompt.call_count == 1


@pytest.mark.parametrize('first_install', [True, False])
def test_cancel_falls_back_to_normal_launch_without_changing_preference(prompt, first_install):
    if first_install:
        sys.argv.append('--first-install-admin')
    else:
        appearance.save_appearance('runAsAdmin', True)
    prompt.side_effect = elevation.win32api.error(1223, 'ShellExecute', 'cancelled')
    assert not elevation.relaunch_if_requested()
    assert sys.argv == [sys.executable]
    prompt.assert_called_once()
    assert appearance.appearance().get('runAsAdmin', False) == (not first_install)


def test_shell_failure_or_invalid_preferences_keep_the_normal_process(prompt):
    sys.argv.append('--first-install-admin')
    prompt.return_value = 5
    assert not elevation.relaunch_if_requested()
    assert 'runAsAdmin' not in appearance.appearance()
    appearance._FILE.parent.mkdir()
    appearance._FILE.write_text('{', encoding='utf8')
    assert not elevation.relaunch_if_requested()
    prompt.assert_called_once()


def test_config_write_failure_after_consent_does_not_start_two_instances(prompt, monkeypatch):
    monkeypatch.setattr(elevation, 'save_appearance', Mock(side_effect=OSError('read only')))
    sys.argv.append('--first-install-admin')
    assert elevation.relaunch_if_requested()
    prompt.assert_called_once()


def test_already_elevated_saves_install_choice_without_relaunch(prompt):
    elevation.win32security.GetTokenInformation.return_value = 1
    sys.argv.append('--first-install-admin')
    assert not elevation.relaunch_if_requested()
    assert appearance.appearance()['runAsAdmin'] is True
    assert not elevation.relaunch_if_requested()
    prompt.assert_not_called()


def test_source_relaunch_only_runs_the_project_entry_point(prompt, monkeypatch):
    monkeypatch.setattr(sys, 'frozen', False)
    appearance.save_appearance('runAsAdmin', True)
    assert elevation.relaunch_if_requested()
    root = Path(__file__).resolve().parents[1]
    args = subprocess.list2cmdline([str(root / 'main.py'), '--admin-relaunch'])
    prompt.assert_called_once_with(0, 'runas', sys.executable, args, str(root), elevation.win32con.SW_SHOWNORMAL)


@pytest.mark.parametrize('flag', ['--task', '--headless', '--live-client', '--check-package',
                                  '--apply-update', '--verify-update', '--unknown'])
def test_non_desktop_commands_are_never_relaunched(prompt, flag):
    appearance.save_appearance('runAsAdmin', True)
    sys.argv.append(flag)
    assert not elevation.relaunch_if_requested()
    assert sys.argv == [sys.executable, flag]
    prompt.assert_not_called()


@pytest.mark.parametrize('failed', [False, True])
def test_update_repair_and_rollback_skip_only_the_automatic_restart(prompt, monkeypatch, failed):
    appearance.save_appearance('runAsAdmin', True)
    active = Path(sys.executable)
    active.parent.mkdir(parents=True)
    active.touch()
    staged = active.parents[1] / '.ok-zzz-update-test' / 'app'
    staged.mkdir(parents=True)
    monkeypatch.setattr(sys, 'executable', str(staged / active.name))
    monkeypatch.setattr(updates.psutil, 'Process', Mock(side_effect=updates.psutil.NoSuchProcess(123)))
    monkeypatch.setattr(updates, 'switch', Mock(side_effect=RuntimeError('rollback') if failed else None))
    spawn = Mock()
    monkeypatch.setattr(updates.subprocess, 'Popen', spawn)
    assert updates.complete_update(123, True) == int(failed)
    spawn.assert_called_once()
    assert spawn.call_args.args[0] == [str(active)]
    assert 'OKZZZ_UPDATE_RESTART' not in os.environ
    env = spawn.call_args.kwargs['env']
    assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    monkeypatch.setattr(sys, 'executable', str(active))
    monkeypatch.setenv('OKZZZ_UPDATE_RESTART', env['OKZZZ_UPDATE_RESTART'])
    assert not elevation.relaunch_if_requested()
    prompt.assert_not_called()
    assert 'OKZZZ_UPDATE_RESTART' not in os.environ
    assert elevation.relaunch_if_requested()
    prompt.assert_called_once()
