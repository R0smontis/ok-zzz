"""Build the complete Windows bundle and its optional runtime-reusing update."""
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from src.desktop.updates import ASSET, PATCH, REUSE, reusable


def build_archives(app, output):
    reuse = {}
    with (ZipFile(output / ASSET, 'w', ZIP_DEFLATED, compresslevel=6) as full,
          ZipFile(output / PATCH, 'w', ZIP_DEFLATED, compresslevel=6) as patch):
        for path in sorted(app.rglob('*')):
            if not path.is_file():
                continue
            name = path.relative_to(app).as_posix()
            full.write(path, 'app/' + name)
            # v0.2.23 ships Pillow 12. Reusing its extensions with Pillow 13
            # would force the updater to download the full archive as well.
            # Older bundles lack win32file, now used to detect volumes with persistent ACLs.
            if reusable(name) and not name.startswith('_internal/PIL/') and name != '_internal/win32/win32file.pyd':
                with path.open('rb') as stream:
                    reuse[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
            else:
                patch.write(path, 'app/' + name)
        if not reuse:
            raise ValueError('No runtime files found')
        patch.writestr(REUSE, json.dumps(reuse, sort_keys=True))
    for name in (ASSET, PATCH):
        print(f'{name}  {(output / name).stat().st_size / 1024**2:.2f} MiB')


if __name__ == '__main__':
    build_archives(Path('dist/ok-zzz'), Path('dist'))
