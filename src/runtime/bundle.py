"""Resources shared by the installer and the per-user runtime."""
import json
import logging
import re
from pathlib import PureWindowsPath
from stat import S_ISLNK
from zipfile import ZipFile
from zlib import crc32

RESOURCES = 'resources.zip'


def validate_member(name, roots):
    parts = name.split('/')
    if (len(parts) < 2 or parts[0] not in roots or re.search(r'[\\:*?"<>|\x00-\x1f]', name)
            or any(not part or part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved()
                   for part in parts)):
        raise ValueError('安装包路径无效')


def _resources(bundle):
    entries = bundle.infolist()
    for entry in entries:
        validate_member(entry.filename, ('assets', 'config'))
    return entries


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
        cached = json.loads(index.read_bytes())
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
                if S_ISLNK(info.st_mode):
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
    if stamps != cached and not index.is_symlink():
        try:
            index.write_text(json.dumps(stamps, ensure_ascii=False), encoding='utf8')
        except OSError:
            logging.getLogger('ok').debug('资源索引写入失败', exc_info=True)
