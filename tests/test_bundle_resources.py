from stat import S_IFLNK
from zipfile import ZipFile, ZipInfo

import pytest

from src.runtime.bundle import RESOURCES, seed_resources, verify_resources


def make_bundle(root, value=b'abcd', extra=None):
    with ZipFile(root / RESOURCES, 'w') as z:
        z.writestr('assets/game_data/compendium_data.yml', value)
        z.writestr('config/auto_battle/通用操作.sample.yml', b'default')
        if extra:
            z.writestr(extra, b'bad')


def test_bundled_resources_and_cache_recover_without_overwriting_settings(tmp_path, monkeypatch):
    make_bundle(tmp_path)
    verify_resources(tmp_path)
    work = tmp_path / 'profile'
    seed_resources(tmp_path, work)
    setting = work / 'config/auto_battle/通用操作.sample.yml'
    asset = work / 'assets/game_data/compendium_data.yml'
    assert setting.read_bytes() == b'default' and asset.read_bytes() == b'abcd'
    setting.write_bytes(b'my settings')
    untouched = asset.stat().st_mtime_ns
    with monkeypatch.context() as patch:
        def unexpected_read(*args):
            pytest.fail('unchanged resource was read again')
        patch.setattr('src.runtime.bundle.crc32', unexpected_read)
        patch.setattr(ZipFile, 'read', unexpected_read)
        seed_resources(tmp_path, work)
    assert asset.stat().st_mtime_ns == untouched
    make_bundle(tmp_path, b'efgh')
    seed_resources(tmp_path, work)
    assert asset.read_bytes() == b'efgh'
    asset.write_bytes(b'bad!')
    (work / '.resource-index.json').write_bytes(b'broken')
    seed_resources(tmp_path, work)
    assert asset.read_bytes() == b'efgh'
    asset.unlink()
    seed_resources(tmp_path, work)
    assert asset.read_bytes() == b'efgh'
    assert setting.read_bytes() == b'my settings'


@pytest.mark.parametrize('path', ['config/../other', 'assets/./escape', 'config/file:stream',
                                  'assets/aux.png', 'assets//a', 'configs/accounts.json', 'top',
                                  'assets/game_data/COMPENDIUM_DATA.yml', 'assets/GAME_DATA'])
def test_invalid_resource_names_rejected_before_extraction(tmp_path, path):
    make_bundle(tmp_path, extra=path)
    work = tmp_path / 'profile'
    with pytest.raises(ValueError):
        verify_resources(tmp_path)
    with pytest.raises(ValueError):
        seed_resources(tmp_path, work)
    assert not work.exists()


@pytest.mark.parametrize('case', ['link', 'oversize'])
def test_archive_limits_and_file_types_are_checked_before_writing(tmp_path, monkeypatch, case):
    make_bundle(tmp_path)
    if case == 'link':
        link = ZipInfo('assets/link')
        link.create_system = 3
        link.external_attr = (S_IFLNK | 0o777) << 16
        with ZipFile(tmp_path / RESOURCES, 'a') as z:
            z.writestr(link, b'data')
    else:
        monkeypatch.setattr('src.runtime.bundle.MAX_RESOURCE_BYTES', 10)
    with pytest.raises(ValueError):
        verify_resources(tmp_path)
    with pytest.raises(ValueError):
        seed_resources(tmp_path, tmp_path / 'profile')
    assert not (tmp_path / 'profile').exists()


@pytest.mark.parametrize('relative', ['.resource-index.json', 'assets/game_data/compendium_data.yml'])
def test_resource_refresh_does_not_change_other_links(tmp_path, relative):
    make_bundle(tmp_path)
    work = tmp_path / 'profile'
    original = tmp_path / 'original'
    original.write_bytes(b'unchanged')
    link = work / relative
    link.parent.mkdir(parents=True)
    link.hardlink_to(original)
    if relative == '.resource-index.json':
        seed_resources(tmp_path, work)
        assert not link.samefile(original) and link.read_bytes().startswith(b'{')
    else:
        with pytest.raises(ValueError, match='资源路径'):
            seed_resources(tmp_path, work)
    assert original.read_bytes() == b'unchanged'
