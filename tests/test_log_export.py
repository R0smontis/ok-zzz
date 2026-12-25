from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import cv2
import numpy as np
import pytest

from src.diagnostics import log_export


def test_desktop_export_masks_copies_and_skips_unrelated_files(tmp_path, monkeypatch):
    from src.desktop.bridge import Desktop

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('ok.util.file.get_downloads_folder', lambda: str(tmp_path / 'downloads'))
    for folder in ('logs', 'debug/live', 'screenshots'):
        Path(folder).mkdir(parents=True)
    Path('debug/live/session.json').write_text('{"token":"SESSIONVALUE"}', encoding='utf-8')
    Path('logs/runtime.log.1').write_text('event SESSIONVALUE\nCookie: a=x; b=PRIVATE\n', encoding='utf-8')
    Path('logs/ok-script.log').write_text('last password=PRIVATE', encoding='utf-8')
    Path('logs/unrelated.zip').write_bytes(b'PRIVATE')
    Path('screenshots/corrupt.png').write_bytes(b'PRIVATE')
    frame = np.full((540, 960, 3), 140, np.uint8)
    original = cv2.imencode('.png', frame)[1].tobytes()
    Path('screenshots/PRIVATE.png').write_bytes(original)
    desktop = object.__new__(Desktop)
    desktop.notify = Mock()
    desktop.exporting = True
    desktop.export_logs()
    assert not desktop.exporting
    assert desktop.notify.call_args.args[1] == '日志已导出'
    with ZipFile(desktop.notify.call_args.args[0]) as archive:
        assert len(archive.namelist()) == 3
        for name in archive.namelist():
            assert 'PRIVATE' not in name
            data = archive.read(name)
            if name.startswith('screenshots/'):
                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                assert image[-1, -1].max() == 0 and image[0, 0].min() == 140
            else:
                assert b'***' in data and b'PRIVATE' not in data and b'SESSIONVALUE' not in data
        assert archive.read('logs/ok-script.log').startswith(b'last')
    assert Path('screenshots/PRIVATE.png').read_bytes() == original
    assert 'PRIVATE' in Path('logs/runtime.log.1').read_text(encoding='utf-8')


def test_streamed_log_does_not_split_sensitive_records(tmp_path, monkeypatch):
    monkeypatch.setattr(log_export, 'LOG_BATCH_BYTES', 32)
    (tmp_path / 'logs').mkdir()
    (tmp_path / 'logs/app.log').write_bytes(
        b'a' * 27 + b'\npassword=PRIVATE\n' + b'x' * 65 + b'PRIVATE\nnext\n')
    archive = tmp_path / 'report.zip'
    log_export.export_logs(tmp_path, archive)
    with ZipFile(archive) as z:
        result = z.read('logs/app.log')
        assert b'PRIVATE' not in result and b'password=***' in result and result.endswith(b'next\n')


def test_log_names_are_unique_without_user_folders_and_links_are_skipped(tmp_path):
    from src.diagnostics.error_report import sanitized_log_tail

    logs = tmp_path / 'logs'
    for i in (1, 2):
        folder = logs / f'PRIVATE-{i}'
        folder.mkdir(parents=True)
        (folder / 'runtime.log').write_text(str(i), encoding='utf-8')
    (logs / 'ok-script.2026-12-25.log').write_bytes(b'status')
    private = tmp_path / 'outside.txt'
    private.write_bytes(b'PRIVATE')
    link = logs / 'ok-script.log'
    link.hardlink_to(private)
    assert sanitized_log_tail(link) is None
    archive = tmp_path / 'report.zip'
    log_export.export_logs(tmp_path, archive)
    with ZipFile(archive) as z:
        assert 'logs/ok-script.2026-12-25.log' in z.namelist()
        assert len(set(z.namelist())) == 3
        assert all('PRIVATE' not in name for name in z.namelist())
        assert {z.read(name) for name in z.namelist()} == {b'1', b'2', b'status'}


def test_export_stops_at_initial_log_size(monkeypatch):
    monkeypatch.setattr(log_export, 'LOG_BATCH_BYTES', 5)
    stream = BytesIO(b'line\nlast')
    output = BytesIO()
    write = output.write

    def append_while_exporting(data):
        if not output.tell():
            pos = stream.tell()
            stream.seek(0, 2)
            stream.write(b' later')
            stream.seek(pos)
        return write(data)

    monkeypatch.setattr(output, 'write', append_while_exporting)
    log_export._write_log(stream, output, [])
    assert output.getvalue() == b'line\nlast'


def test_export_removes_screenshot_metadata_and_ignores_mismatched_format(tmp_path):
    from PIL import Image, PngImagePlugin

    folder = tmp_path / 'screenshots'
    folder.mkdir()
    png = folder / 'test.png'
    meta = PngImagePlugin.PngInfo()
    meta.add_text('Comment', 'PRIVATE')
    Image.new('RGB', (256, 160), 'white').save(png, pnginfo=meta)
    (folder / 'mislabeled.jpg').write_bytes(png.read_bytes())
    archive = tmp_path / 'report.zip'
    log_export.export_logs(tmp_path, archive)
    with ZipFile(archive) as z:
        name, = z.namelist()
        assert name.endswith('.png')
        with Image.open(BytesIO(z.read(name))) as image:
            assert 'Comment' not in image.info
            assert image.getpixel((255, 159)) == (0, 0, 0)
    assert b'PRIVATE' in png.read_bytes()


def test_export_io_failure_removes_partial_archive(tmp_path, monkeypatch):
    (tmp_path / 'logs').mkdir()
    (tmp_path / 'logs/app.log').write_text('start')
    monkeypatch.setattr(log_export, '_write_log', Mock(side_effect=OSError('disk full')))
    with pytest.raises(OSError):
        log_export.export_logs(tmp_path, tmp_path / 'report.zip')
    assert list(tmp_path.iterdir()) == [tmp_path / 'logs']
