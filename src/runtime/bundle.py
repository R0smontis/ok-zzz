"""Resources shared by the installer and the per-user runtime."""
import json
import logging
import re
import tempfile
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from stat import S_IFMT, S_IFREG, S_ISREG
from zipfile import ZipFile
from zlib import crc32

RESOURCES = 'resources.zip'
MAX_RESOURCE_BYTES = 256 * 1024**2


@lru_cache(maxsize=4096)
def _invalid_component(part):
    # Thousands of templates share the same directory components on startup.
    return not part or part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved()


def validate_member(name, roots=None):
    parts = name.split('/')
    if ((roots is not None and (len(parts) < 2 or parts[0] not in roots))
            or re.search(r'[\\:*?"<>|\x00-\x1f]', name) or any(map(_invalid_component, parts))):
        raise ValueError('安装包路径无效')


def check_file_parents(names):
    """Names must already be case-folded for the Windows destination."""
    for name in names:
        parent = name.rpartition('/')[0]
        while parent:
            if parent in names:
                raise ValueError('压缩包文件与目录路径冲突')
            parent = parent.rpartition('/')[0]


def checked_files(bundle, *, max_entries, max_bytes, roots=None, manifest=None):
    """Validate the complete ZIP directory before creating any output files."""
    entries = bundle.infolist()
    if len(entries) > max_entries or sum(e.file_size for e in entries) > max_bytes:
        raise ValueError('压缩包文件过多或解压后过大')
    files = {}
    for entry in entries:
        if entry.is_dir():
            continue  # Only file parents are created.
        name = entry.filename
        if name != entry.orig_filename or entry.flag_bits & 1 or S_IFMT(entry.external_attr >> 16) not in (0, S_IFREG):
            raise ValueError('压缩包文件类型或路径无效')
        if name != manifest:
            validate_member(name, roots)
        key = name.casefold()
        if key in files:
            raise ValueError('压缩包路径重复')
        files[key] = entry
    check_file_parents(files)
    return files


def _resources(bundle):
    return checked_files(bundle, roots=('assets', 'config'), max_entries=20000,
                         max_bytes=MAX_RESOURCE_BYTES).values()


def verify_resources(installation):
    with ZipFile(installation / RESOURCES) as bundle:
        _resources(bundle)
        for name in ('assets/game_data/compendium_data.yml', 'config/auto_battle/通用操作.sample.yml'):
            bundle.getinfo(name)
        if bundle.testzip() is not None:
            raise ValueError('资源包校验失败')


def seed_resources(installation, work):
    # Older bundles carry loose resources. Keep their startup path working.
    archive = installation / RESOURCES
    if not archive.is_file():
        return
    work = work.resolve()
    index = work / '.resource-index.json'
    try:
        info = index.lstat()
        cached = json.loads(index.read_bytes()) if S_ISREG(info.st_mode) and info.st_nlink == 1 else {}
        if not isinstance(cached, dict):
            cached = {}
    except (OSError, ValueError):
        cached = {}
    stamps = {}
    parents = set()
    with ZipFile(archive) as bundle:
        for member in _resources(bundle):
            name = member.filename
            path = work / name
            config = name.startswith('config/')
            try:
                info = path.lstat()
            except FileNotFoundError:
                info = None
            if info is not None:
                if config:
                    continue
                if not S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise ValueError('资源路径无效')
                stamp = [member.CRC, info.st_mtime_ns]
                if (info.st_size == member.file_size
                        and (cached.get(name) == stamp or crc32(path.read_bytes()) == member.CRC)):
                    stamps[name] = stamp
                    continue
            if path.parent not in parents:
                if not path.parent.resolve().is_relative_to(work):
                    raise ValueError('资源目录无效')
                path.parent.mkdir(parents=True, exist_ok=True)
                parents.add(path.parent)
            data = bundle.read(member)
            if config:
                # Another instance may already have created the user's template.
                try:
                    with path.open('xb') as output:
                        output.write(data)
                except FileExistsError:
                    pass
            else:
                path.write_bytes(data)
                stamps[name] = [member.CRC, path.stat().st_mtime_ns]
    # This cache only avoids re-reading unchanged files. Deletion or corruption
    # of the index causes an ordinary content check on the next launch.
    if stamps != cached:
        try:
            # Never truncate an existing link or expose a half-written index to a second instance.
            with tempfile.NamedTemporaryFile('w', dir=work, encoding='utf8', delete_on_close=False) as output:
                json.dump(stamps, output, ensure_ascii=False)
                output.close()
                Path(output.name).replace(index)
        except OSError:
            logging.getLogger('ok').debug('资源索引写入失败', exc_info=True)
