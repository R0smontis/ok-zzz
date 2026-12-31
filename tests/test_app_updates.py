"""Offline checks for the Windows standalone update protocol."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from src.desktop import updates as u


def bundle(tag):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        for name in (u.EXE, '_internal/python312.dll', 'flutter_ui/ok_zzz.exe', 'flutter_ui/data/app.so'):
            archive.writestr('app/' + name, b'test')
        archive.writestr('app/' + u.MARKER, tag)
    return stream.getvalue()


def release(tag, data=b'data'):
    return dict(tag_name=tag, prerelease='-beta.' in tag, draft=False, assets=[dict(
        name=u.ASSET, digest='sha256:' + sha256(data).hexdigest(), size=len(data),
        browser_download_url=f'https://github.com/{u.REPO}/releases/download/{tag}/{u.ASSET}')])


def response(*, data=b'', payload=None):
    from unittest.mock import MagicMock
    result = MagicMock()
    result.__enter__.return_value = result
    result.json.return_value = payload
    result.iter_content.return_value = [data[:3], data[3:]]
    return result


def test_channels_and_version_order():
    releases = [release(t) for t in ['v1.0.0-beta.2', 'v1.0.0-beta.10', 'v1.0.0', 'v2.0.0-beta.1', 'vbad']]
    releases += [dict(release('v2.0.0'), draft=True), dict(release('v3.0.0'), assets=[])]
    assert list(u.candidates(releases, False)) == ['v1.0.0']
    assert list(u.candidates(releases, True)) == ['v2.0.0-beta.1', 'v1.0.0', 'v1.0.0-beta.10', 'v1.0.0-beta.2']


@pytest.mark.parametrize('field, value', [
    ('name', 'legacy.exe'), ('size', 0), ('digest', None), ('browser_download_url', 'https://example.com/app'),
])
def test_untrusted_or_incomplete_release_is_skipped(field, value):
    record = release('v1.0.0')
    record['assets'][0][field] = value
    assert not u.candidates([record], True)


@pytest.mark.parametrize('data', [b'same', b'short', b''])
def test_bad_download_is_rejected(tmp_path, monkeypatch, data):
    asset = u.candidates([release('v1.0.0')], False)['v1.0.0']
    monkeypatch.setattr(u.requests, 'get', Mock(return_value=response(data=data)))
    with pytest.raises(ValueError):
        u.download(asset, tmp_path / 'download', Mock(), threading.Event())


@pytest.mark.parametrize('path', ['app/../escape', 'app/windows\\..\\escape', 'C:/not-app', 'app/file:bad',
                                  '/abs', 'app/TEST', 'app/TEST/sub/file', 'reuse.json'])
def test_extract_rejects_invalid_paths_before_writing(tmp_path, path):
    archive = tmp_path / 'package.zip'
    with ZipFile(archive, 'w') as z:
        z.writestr('app/test', b'a')
        z.writestr(path, b'b')
    with pytest.raises(ValueError, match='路径'):
        u.extract(archive, tmp_path, 'v1.0.0')
    assert list(tmp_path.iterdir()) == [archive]


def test_wrong_version_is_rejected(tmp_path):
    with pytest.raises(ValueError, match='版本'):
        u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.1.0')


def test_existing_installation_is_never_used_as_a_staging_directory(tmp_path):
    app = u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.0.0')
    with pytest.raises(FileExistsError):
        u.extract(BytesIO(bundle('v1.1.0')), tmp_path, 'v1.1.0')
    assert (app / u.MARKER).read_text() == 'v1.0.0'


def test_patch_reuse_cannot_overlap_an_archive_directory(tmp_path):
    installed = tmp_path / 'installed'
    library = installed / '_internal/reuse.dll'
    library.parent.mkdir(parents=True)
    library.write_bytes(b'original')
    stream = BytesIO(bundle('v1.1.0'))
    with ZipFile(stream, 'a') as z:
        z.writestr('app/_internal/REUSE.dll/extra', b'extra')
        z.writestr(u.REUSE, json.dumps({'_internal/reuse.dll': sha256(b'original').hexdigest()}))
    with pytest.raises(ValueError, match='路径冲突'):
        u.extract(stream, tmp_path / 'stage', 'v1.1.0', installed=installed)
    assert not (tmp_path / 'stage').exists()
    assert library.read_bytes() == b'original'


@pytest.mark.parametrize('fail_at', [None, 'incoming', 'app'])
def test_replace_or_rollback_preserves_user_files(tmp_path, fail_at, monkeypatch):
    def check(app):
        if app.name == fail_at:
            raise RuntimeError('verification failed')
    config = tmp_path / 'config'
    config.write_text('saved')
    active = u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.0.0')
    temp = tmp_path / '.ok-zzz-update-test'
    candidate = u.extract(BytesIO(bundle('v1.1.0')), temp, 'v1.1.0')
    (temp / '.owner').write_text('1234')
    if fail_at:
        with pytest.raises(RuntimeError):
            u.switch(tmp_path, candidate, check)
    else:
        u.switch(tmp_path, candidate, check)
    assert (active / u.MARKER).read_text() == ('v1.0.0' if fail_at else 'v1.1.0')
    assert config.read_text() == 'saved'
    assert not list(tmp_path.glob('.switch-*'))
    assert (temp / 'incoming').exists() == bool(fail_at)
    monkeypatch.setattr(u.psutil, 'pid_exists', lambda pid: False)
    u.clean_staging(tmp_path)
    assert not temp.exists() and (active / u.EXE).is_file()


@pytest.mark.skipif(os.name != 'nt', reason='Windows directory permissions')
@pytest.mark.parametrize('protected', [True, False])
def test_switch_preserves_install_permissions_outside_private_staging(tmp_path, protected):
    import win32security as security

    def permissions(path):
        sd = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
        acl = sd.GetSecurityDescriptorDacl()
        return bool(sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED), sorted(
            (header, mask, str(sid)) for header, mask, sid in (acl.GetAce(i) for i in range(acl.GetAceCount())))

    # Represent the desktop user separately from the worker that owns the staging tree.
    root = tmp_path / 'install'
    root.mkdir()
    app = root / 'app'
    if protected:
        app.mkdir()
    descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        'D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)', 1)
    security.SetNamedSecurityInfo(str(app if protected else root), security.SE_FILE_OBJECT,
                                  security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                  None, None, descriptor.GetSecurityDescriptorDacl(), None)
    if not protected:
        app.mkdir()
    (app / u.MARKER).write_text('v1.0.0')
    expected = permissions(app)
    expected_file = permissions(app / u.MARKER)
    temp = Path(tempfile.mkdtemp(prefix='.ok-zzz-update-', dir=root))
    stage = u.extract(BytesIO(bundle('v1.1.0')), temp, 'v1.1.0')
    private = permissions(temp)
    assert permissions(stage / u.EXE) != expected_file

    u.switch(root, stage, check=Mock())

    assert permissions(temp) == private
    assert permissions(app) == expected
    for name in (u.EXE, '_internal/python312.dll', 'flutter_ui/ok_zzz.exe', 'flutter_ui/data/app.so'):
        assert permissions(app / name) == expected_file


@pytest.mark.skipif(os.name != 'nt', reason='Windows directory permissions')
@pytest.mark.parametrize('operation', ['GetNamedSecurityInfo', 'SetNamedSecurityInfo'])
def test_permission_failure_preserves_old_install(tmp_path, monkeypatch, operation):
    import win32security

    active = u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.0.0')
    stage = u.extract(BytesIO(bundle('v1.1.0')), tmp_path / 'download', 'v1.1.0')
    monkeypatch.setattr(win32security, operation, Mock(side_effect=PermissionError('denied')))
    check = Mock()
    with pytest.raises(PermissionError, match='denied'):
        u.switch(tmp_path, stage, check=check)
    if operation == 'GetNamedSecurityInfo':
        check.assert_not_called()
        assert not (stage.parent / 'incoming').exists()
    else:
        check.assert_called_once_with(stage.parent / 'incoming')
    assert (active / u.MARKER).read_text() == 'v1.0.0'
    assert not list(tmp_path.glob('.switch-*'))


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.0.0')
    monkeypatch.setattr(u.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(u.sys, 'executable', str(app / u.EXE))
    monkeypatch.setattr(u, 'verify', Mock())
    Path('configs').mkdir()
    Path('configs/update-channel.txt').write_text('manual')
    updater = u.Updates('1.0.0', threading.Event())
    assert updater.installed and not updater.enabled and updater.channel == 'stable'
    return updater


def run_update(updater, target=None, automatic=False):
    assert updater.lock.acquire(False)
    updater._run(target, automatic)
    assert not updater.lock.locked()


def test_automatic_update_only_upgrades_and_installs_on_exit(installed, monkeypatch):
    installed.on_available = Mock()
    data = bundle('v1.1.0')
    get = Mock(side_effect=[response(payload=[release('v0.9.0')]),
                            response(payload=[release('v1.1.0', data)]), response(data=data)])
    monkeypatch.setattr(u.requests, 'get', get)
    spawn = Mock()
    monkeypatch.setattr(u.subprocess, 'Popen', spawn)
    installed.channel = 'stable'
    run_update(installed, automatic=True)
    assert not installed.stage
    installed.on_available.assert_not_called()
    run_update(installed, automatic=True)
    installed.on_available.assert_called_once_with('v1.1.0')
    assert installed.status()['ready'] and not spawn.called
    with pytest.raises(ValueError):
        installed.configure(False, 'stable')
    installed.close()
    assert spawn.call_args.args[0][1:] == ['--apply-update', str(os.getpid()), '0']


def test_notify_only_newest_eligible_release_once_per_session(installed, monkeypatch):
    notices = []
    installed.on_available = notices.append
    releases = [release('v1.0.0'), release('v1.0.1'), release('v1.1.0'), release('v2.0.0-beta.2'),
                dict(release('v3.0.0'), draft=True), dict(release('v4.0.0'), assets=[])]
    monkeypatch.setattr(u.requests, 'get', Mock(return_value=response(payload=releases)))
    for channel in ('stable', 'stable', 'beta', 'stable'):
        installed.configure(False, channel)
        run_update(installed)
    assert notices == ['v1.1.0', 'v2.0.0-beta.2']
    releases.append(release('v1.2.0'))
    run_update(installed)
    assert notices == ['v1.1.0', 'v2.0.0-beta.2', 'v1.2.0']


def test_notification_failure_does_not_interrupt_automatic_update(installed, monkeypatch):
    data = bundle('v1.1.0')
    installed.on_available = Mock(side_effect=RuntimeError('unavailable'))
    monkeypatch.setattr(u.requests, 'get', Mock(side_effect=[
        response(payload=[release('v1.1.0', data)]), response(data=data)]))
    run_update(installed, automatic=True)
    installed.on_available.assert_called_once_with('v1.1.0')
    assert installed.status()['ready']


def test_manual_check_and_repair_require_confirmation(installed, monkeypatch):
    data = bundle(installed.current)
    get = Mock(side_effect=[response(payload=[release('v1.1.0')]),
                            response(payload=release(installed.current, data)), response(data=data)])
    monkeypatch.setattr(u.requests, 'get', get)
    run_update(installed)
    assert installed.status()['latest'] == 'v1.1.0' and installed.stage is None
    run_update(installed, installed.current)
    assert installed.status()['ready'] and not installed.automatic
    spawn = Mock()
    monkeypatch.setattr(u.subprocess, 'Popen', spawn)
    installed.apply(True)
    assert installed.restart and spawn.call_args.args[0][-1] == '1'
    assert spawn.call_args.kwargs['env']['PYINSTALLER_RESET_ENVIRONMENT'] == '1'


def test_cancel_and_orphan_cleanup(installed, monkeypatch):
    installed.stop.set()
    target = installed.root / 'cancel'
    monkeypatch.setattr(u.requests, 'get', Mock(return_value=response(data=b'data')))
    with pytest.raises(InterruptedError):
        u.download(('test', '', 4), target, Mock(), installed.stop)
    old, live, unknown = [installed.root / ('.ok-zzz-update-' + i) for i in ('old', 'live', 'unknown')]
    for path in (old, live, unknown):
        path.mkdir()
    (old / '.owner').write_text('111')
    (live / '.owner').write_text('222')
    monkeypatch.setattr(u.psutil, 'pid_exists', lambda pid: pid == 222)
    u.clean_staging(installed.root)
    assert not old.exists() and live.exists() and unknown.exists()


def test_channel_survives_disabling_and_restarting(installed, monkeypatch):
    start = Mock()
    monkeypatch.setattr(u.Updates, 'start', start)
    installed.configure(False, 'beta')
    restarted = u.Updates('1.0.0', threading.Event())
    assert restarted.channel == 'beta' and not restarted.status()['enabled']
    start.assert_not_called()
    restarted.configure(True, 'beta')
    start.assert_called_once_with(automatic=True)
    restarted.configure(False, 'stable')
    assert not restarted.enabled and restarted.channel == 'stable'
    with pytest.raises(ValueError):
        restarted.configure('false', 'stable')
    with pytest.raises(ValueError):
        restarted.configure(True, 'manual')


@pytest.mark.parametrize('channel,expected', [('stable', 'v1.1.0'), ('beta', 'v1.2.0-beta.1')])
def test_manual_check_uses_selected_branch_when_automatic_is_off(installed, monkeypatch, channel, expected):
    installed.configure(False, channel)
    releases = [release('v1.1.0'), release('v1.2.0-beta.1')]
    monkeypatch.setattr(u.requests, 'get', Mock(return_value=response(payload=releases)))
    run_update(installed)
    assert installed.status()['versions'] == [expected]
    assert not installed.stage and not installed.enabled


def test_source_check_and_verified_download_never_swap_checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(u.sys, 'frozen', False, raising=False)
    updater = u.Updates('1.0.0', threading.Event())
    assert not updater.installed and not updater.enabled
    updater.configure(False, 'beta')
    tag = 'v0.9.0-beta.1'
    data = bundle(tag)
    get = Mock(side_effect=[response(payload=[release(tag, data)]), response(data=data)])
    monkeypatch.setattr(u.requests, 'get', get)
    spawn = Mock()
    monkeypatch.setattr(u.subprocess, 'Popen', spawn)
    run_update(updater)
    assert updater.status()['versions'] == [tag]
    run_update(updater, tag)
    assert updater.status()['exported'] and not updater.stage
    assert next(Path('debug/releases').glob('*.zip')).read_bytes() == data
    with pytest.raises(ValueError):
        updater.apply(True)
    updater.close()
    spawn.assert_not_called()


def test_pending_update_can_be_discarded_before_repair_or_downgrade(installed, monkeypatch):
    data = bundle('v1.1.0')
    get = Mock(side_effect=[response(payload=[release('v1.1.0', data)]), response(data=data)])
    monkeypatch.setattr(u.requests, 'get', get)
    run_update(installed, automatic=True)
    stage = installed.stage
    assert stage.is_dir() and installed.status()['ready']
    installed.discard()
    assert not stage.exists() and not installed.stage and not installed.automatic
    assert installed.status()['versions'] == ['v1.1.0']
    assert (installed.root / 'app' / u.MARKER).read_text() == 'v1.0.0'


def patch_release(updater, tag):
    from tools.build_archives import build_archives

    # Use the production builder, including a changed UI, a stable library and
    # a file that only exists in the installed, older release.
    app = updater.root / 'app'
    payload = os.urandom(8192)
    (app / '_internal/python312.dll').write_bytes(payload)
    (app / 'obsolete').write_text('old')
    source = u.extract(BytesIO(bundle(tag)), updater.root / 'build', tag)
    (source / '_internal/python312.dll').write_bytes(payload)
    (source / 'flutter_ui/data/app.so').write_bytes(b'new UI')
    build_archives(source, updater.root)
    full = (updater.root / u.ASSET).read_bytes()
    patch = (updater.root / u.PATCH).read_bytes()
    record = release(tag, full)
    meta = release(tag, patch)['assets'][0]
    meta.update(name=u.PATCH, browser_download_url=meta['browser_download_url'].replace(u.ASSET, u.PATCH))
    record['assets'].append(meta)
    assert len(patch) < len(full)
    return record, patch, full


def test_patch_includes_new_and_changed_extensions(tmp_path):
    from tools.build_archives import build_archives

    installed = u.extract(BytesIO(bundle('v1.0.0')), tmp_path / 'old', 'v1.0.0')
    source = u.extract(BytesIO(bundle('v1.1.0')), tmp_path / 'build', 'v1.1.0')
    extension = '_internal/PIL/_imaging.cp312-win_amd64.pyd'
    for app, content in ((installed, b'Pillow 12'), (source, b'Pillow 13')):
        (app / extension).parent.mkdir()
        (app / extension).write_bytes(content)
    win32file = '_internal/win32/win32file.pyd'
    (source / win32file).parent.mkdir()
    (source / win32file).write_bytes(b'new extension')
    build_archives(source, tmp_path)
    staged = u.extract(tmp_path / u.PATCH, tmp_path / 'stage', 'v1.1.0', installed=installed)
    assert (staged / win32file).read_bytes() == b'new extension'
    assert (staged / extension).read_bytes() == b'Pillow 13'
    assert (installed / extension).read_bytes() == b'Pillow 12'


@pytest.mark.parametrize('tag,mode', [('v1.1.0', 'incremental'), ('v0.9.0', 'incremental'),
                                     ('v1.0.0', 'repair'), ('v1.1.0', 'missing'),
                                     ('v1.1.0', 'corrupt'), ('v1.1.0', 'bad patch'),
                                     ('v1.1.0', 'self-test')])
def test_incremental_install_or_clean_full_fallback(installed, monkeypatch, tag, mode):
    record, patch, full = patch_release(installed, tag)
    library = installed.root / 'app/_internal/python312.dll'
    if mode == 'missing':
        library.unlink()
    if mode == 'corrupt':
        library.write_bytes(b'X' * library.stat().st_size)
    if mode == 'bad patch':
        patch = patch[:-1] + b'X'
    if mode == 'self-test':
        monkeypatch.setattr(u, 'verify', Mock(side_effect=[RuntimeError('bad patch'), None]))
    replies = [response(payload=[record])]
    if mode != 'repair':
        replies.append(response(data=patch))
    if mode != 'incremental':
        replies.append(response(data=full))
    get = Mock(side_effect=replies)
    monkeypatch.setattr(u.requests, 'get', get)
    run_update(installed)
    run_update(installed, tag)
    assert installed.stage and installed.stage.parent.parent == installed.root
    assert get.call_count == len(replies)
    assert get.call_args.args[0].endswith(u.PATCH if mode == 'incremental' else u.ASSET)
    with ZipFile(BytesIO(full)) as expected:
        assert {p.relative_to(installed.stage.parent).as_posix(): p.read_bytes()
                for p in installed.stage.rglob('*') if p.is_file()} == {
                    name: expected.read(name) for name in expected.namelist()}
    assert (installed.root / 'app/obsolete').read_text() == 'old'
    if library.exists():
        assert not library.samefile(installed.stage / '_internal/python312.dll')


def test_cancel_during_patch_never_falls_back_to_full(installed, monkeypatch):
    record, _, _ = patch_release(installed, 'v1.1.0')
    monkeypatch.setattr(u.requests, 'get', Mock(return_value=response(payload=[record])))
    run_update(installed)
    download = Mock(side_effect=InterruptedError)
    monkeypatch.setattr(u, 'download', download)
    run_update(installed, 'v1.1.0')
    assert download.call_count == 1 and download.call_args.args[1].name == u.PATCH
    assert not installed.stage and not list(installed.root.glob('.ok-zzz-update-*'))


@pytest.mark.parametrize('name', ['_internal/../escape.dll', '_internal/con.dll', '_internal/path:ads.dll',
                                  '_internal/PYTHON312.DLL', 'ok-zzz.exe', 'config/game.yml'])
def test_patch_paths_and_destination_collisions_are_rejected(tmp_path, name):
    stream = BytesIO(bundle('v1.1.0'))
    with ZipFile(stream, 'a') as z:
        z.writestr(u.REUSE, json.dumps({name: '0' * 64}))
    with pytest.raises(ValueError):
        u.extract(stream, tmp_path, 'v1.1.0', installed=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('locked', [False, True])
def test_switch_moves_available_payload_and_copies_locked_folders(tmp_path, monkeypatch, locked):
    app = u.extract(BytesIO(bundle('v1.0.0')), tmp_path, 'v1.0.0')
    stage = u.extract(BytesIO(bundle('v1.1.0')), tmp_path / 'download', 'v1.1.0')
    original = Path.rename

    def rename(path, target):
        if locked and path == stage / 'flutter_ui':
            raise PermissionError('locked')
        return original(path, target)

    monkeypatch.setattr(Path, 'rename', rename)
    u.switch(tmp_path, stage, check=Mock())
    assert (app / u.MARKER).read_text() == 'v1.1.0'
    assert (app / 'flutter_ui/data/app.so').is_file()
    assert (stage / 'flutter_ui').exists() is locked
    assert not (app / u.EXE).samefile(stage / u.EXE)
    assert not (app / '_internal/python312.dll').samefile(stage / '_internal/python312.dll')
