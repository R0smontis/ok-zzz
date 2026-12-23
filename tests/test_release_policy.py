from pathlib import Path

import pytest

from tools.check_release import check_order, release_info


@pytest.mark.parametrize('tag', ['v1.0', '1.0.0', 'v1.00.0', 'v1.0.0-beta.0', 'v1.0.0-beta.01', 'v1.0.0-rc.1'])
def test_invalid_tag(tmp_path, tag):
    with pytest.raises(ValueError, match='格式'):
        release_info(tmp_path, tag)


@pytest.mark.parametrize(('version', 'branch'), [('1.0.0', 'main'), ('1.0.0-beta.2', 'develop')])
def test_release_inputs_must_agree(tmp_path, version, branch):
    tag = f'v{version}'
    (tmp_path / 'src').mkdir()
    (tmp_path / 'docs/releases').mkdir(parents=True)
    config = tmp_path / 'src/config.py'
    project = tmp_path / 'pyproject.toml'
    notes = tmp_path / f'docs/releases/{tag}.md'
    config.write_text(f'version = "{version}"')
    project.write_text(f'[project]\nversion = "{version}"')
    with pytest.raises(FileNotFoundError):
        release_info(tmp_path, tag)
    for text in [f'## {tag} 摘要\n', '## v0.9.0 摘要\n修复', f'## {tag} Summary\n修复']:
        notes.write_text(text, encoding='utf-8')
        with pytest.raises(ValueError, match='中文'):
            release_info(tmp_path, tag)
    notes.write_text(f'## {tag} 日常修复\n修复任务重复执行', encoding='utf-8')
    assert release_info(tmp_path, tag) == (branch, f'{tag} — 日常修复')
    for path in (config, project):
        original = path.read_text()
        path.write_text(original.replace(version, '0.9.0'))
        with pytest.raises(ValueError, match='版本'):
            release_info(tmp_path, tag)
        path.write_text(original)


def test_version_order_across_channels():
    ordered = ['v0.2.9', 'v0.2.10-beta.2', 'v0.2.10-beta.10', 'v0.2.10', 'v0.3.0-beta.1', 'v1.0.0']
    for index, tag in enumerate(ordered):
        check_order(tag, ordered[:index])
        for previous in ordered[index:]:
            if '-' not in tag and '-' in previous:
                check_order(tag, [previous])  # 较高版本 beta 不阻塞正式版热修复
            else:
                with pytest.raises(ValueError, match='未超过'):
                    check_order(tag, [previous])


def test_installer_admin_option_is_exclusive_to_interactive_first_installs():
    deploy = Path(__file__).resolve().parents[1] / 'deploy'
    script = (deploy / 'ok-zzz.nsi').read_text(encoding='utf-8')
    assert 'RequestExecutionLevel user' in script and 'runas' not in script.lower()
    assert 'uac_admin=True' not in (deploy / 'ok-zzz.spec').read_text(encoding='utf-8').replace(' ', '')
    assert '!define MUI_FINISHPAGE_RUN_NOTCHECKED' in script
    assert 'ShowWindow $mui.FinishPage.Run ${SW_HIDE}' in script
    init = script.split('Function .onInit')[1].split('FunctionEnd')[0]
    assert init.index('"InstallLocation"') < init.index('${ElseIfNot} ${Silent}') < init.index('StrCpy $FirstInstall 1')
    assert init.index('StrCpy $FirstInstall 1') < init.index('StrCpy $InstallMode "portable"')
    before_swap = script.split('Section "ok-zzz"')[1].split('stage:')[0]
    for previous in (r'app\ok-zzz-version.txt', 'uninstall.exe', r'\ok-zzz\configs\*.*', r'\ok-zzz\config\*.*'):
        assert before_swap.index(previous) < before_swap.index('StrCpy $FirstInstall 0')
    assert script.count('--first-install-admin') == 1
    assert '!define MUI_FINISHPAGE_RUN_FUNCTION StartAsAdmin' in script
    run = script.split('Function StartAsAdmin')[1].split('FunctionEnd')[0]
    launch = r"""Exec '"$INSTDIR\app\ok-zzz.exe" --first-install-admin'"""
    assert run.index('StrCmp $FirstInstall 1 0 done') < run.index(launch)
