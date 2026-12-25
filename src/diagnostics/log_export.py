"""Prepare local, shareable copies without changing the original logs or screenshots."""
from io import BytesIO
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from src.diagnostics.error_report import _session_secrets, is_local_file, sanitize_text

LOG_BATCH_BYTES = 256 * 1024
LOG_SUFFIX = re.compile(r'\.(?:log|txt)(?:\.[0-9]+)?$', re.I)
APP_LOG = re.compile(r'(?:ok-script(?:\.[0-9]{4}-[0-9]{2}-[0-9]{2})?|runtime|startup|app)\.log(?:\.[0-9]+)?', re.I)
IMAGE_FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.bmp': 'BMP', '.webp': 'WEBP'}


def _regular_files(folder):
    if folder.is_symlink() or folder.is_junction():
        return
    for parent, dirs, names in folder.walk():
        dirs[:] = [d for d in dirs if not (parent / d).is_junction() and not (parent / d).is_symlink()]
        for name in names:
            path = parent / name
            if is_local_file(path):
                yield path


def _write_log(stream, output, secrets):
    # Bound the read to the original length even while a task keeps appending.
    remaining = stream.seek(0, 2)
    stream.seek(0)
    batch = bytearray()
    while remaining and (line := stream.readline(min(remaining, LOG_BATCH_BYTES + 1))):
        remaining -= len(line)
        if len(line) > LOG_BATCH_BYTES:
            while remaining and line and not line.endswith(b'\n'):
                line = stream.readline(min(remaining, LOG_BATCH_BYTES))
                remaining -= len(line)
            line = '[已省略超长日志行]\n'.encode('utf-8')
        batch.extend(line)
        # Never split a credential across two batches.
        if len(batch) >= LOG_BATCH_BYTES:
            output.write(sanitize_text(batch.decode('utf-8', errors='replace'), secrets).encode('utf-8'))
            batch.clear()
    if batch:
        output.write(sanitize_text(batch.decode('utf-8', errors='replace'), secrets).encode('utf-8'))


def _screenshot(path, image_format):
    import numpy as np
    from PIL import Image
    from src.runtime.frame_geometry import mask_uid

    try:
        if path.stat().st_size > 64 * 1024**2:
            return None
        with Image.open(path, formats=[image_format]) as image:
            if image.width * image.height > 16 * 1024**2:
                return None
            frame = mask_uid(np.array(image.convert('RGB')))
        # Rebuild from pixels to avoid retaining metadata or an unmasked thumbnail.
        data = BytesIO()
        Image.fromarray(frame).save(data, format=image_format)
        return data.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def export_logs(root: Path, destination: Path):
    secrets = _session_secrets(root)
    temp = tempfile.NamedTemporaryFile(dir=destination.parent, delete=False)
    try:
        with temp, ZipFile(temp, 'w', ZIP_DEFLATED) as archive:
            logs = root / 'logs'
            for index, path in enumerate(sorted(_regular_files(logs)), start=1):
                suffix = LOG_SUFFIX.search(path.name)
                if not suffix:
                    continue
                # Only the application's own naming scheme is safe to keep. Number
                # other files so private names never appear or merge after masking.
                name = path.name if path.parent == logs and APP_LOG.fullmatch(path.name) else f'{index:04d}{suffix[0]}'
                try:
                    stream = path.open('rb')
                except FileNotFoundError:
                    continue
                with stream, archive.open(f'logs/{name}', 'w') as output:
                    _write_log(stream, output, secrets)
            for index, path in enumerate(sorted(_regular_files(root / 'screenshots')), start=1):
                suffix = path.suffix.lower()
                if suffix in IMAGE_FORMATS:
                    data = _screenshot(path, IMAGE_FORMATS[suffix])
                    if data is not None:
                        archive.writestr(f'screenshots/{index:04d}{suffix}', data, compress_type=ZIP_STORED)
        Path(temp.name).rename(destination)
    finally:
        Path(temp.name).unlink(missing_ok=True)
