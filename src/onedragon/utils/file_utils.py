# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/utils/file_utils.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import os
import stat
import tempfile
import threading
import zipfile
import zlib
from contextlib import ExitStack
from pathlib import Path

from onedragon.utils.log_utils import log
from src.runtime.bundle import checked_files, validate_member

_install_lock = threading.Lock()
MAX_MODEL_ARCHIVE_BYTES = 512 * 1024**2
MAX_MODEL_UNPACKED_BYTES = 1024**3
MAX_MODEL_ENTRIES = 256


def find_src_dir(file_path: Path | str) -> Path | None:
    """从文件路径中查找最后一个 'src' 目录

    反向查找路径中最后一个名为 'src' 的目录，返回该目录的完整路径。

    Args:
        file_path: 文件或目录的路径

    Returns:
        Path | None: src 目录路径（含 src 本身），找不到返回 None
    """
    parts = Path(file_path).parts
    try:
        src_index = len(parts) - parts[::-1].index('src') - 1
        return Path(*parts[:src_index + 1])
    except ValueError:
        return None


def is_nonempty_file(path: str | Path) -> bool:
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0


def unzip_file(zip_file_path: Path, unzip_dir_path: Path, required_files: list[str],
               progress_signal: dict[str, str | None] | None = None) -> bool:
    """只提取模型声明的文件。全部校验通过后再发布，安装中途失败时回滚。"""
    try:
        if not required_files or zip_file_path.stat().st_size > MAX_MODEL_ARCHIVE_BYTES:
            return False
        required = [Path(name).relative_to(unzip_dir_path) for name in required_files]
        for relative in required:
            validate_member(relative.as_posix())
        unzip_dir_path.mkdir(parents=True, exist_ok=True)
        root = unzip_dir_path.resolve()
        with tempfile.TemporaryDirectory(dir=unzip_dir_path) as temp:
            staged = Path(temp) / 'new'
            with zipfile.ZipFile(zip_file_path) as archive:
                files = checked_files(archive, max_entries=MAX_MODEL_ENTRIES, max_bytes=MAX_MODEL_UNPACKED_BYTES)
                members = [files.get(path.as_posix().casefold()) for path in required]
                if any(member is None or not member.file_size for member in members):
                    log.warning('压缩包缺少必需文件或文件为空：%s', zip_file_path)
                    return False
                for relative, member in zip(required, members):
                    source = staged / relative
                    source.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as stream, source.open('xb') as output:
                        while block := stream.read(1024 * 1024):
                            if progress_signal and progress_signal.get('signal') == 'cancel':
                                return False
                            output.write(block)
                        if output.tell() != member.file_size:
                            raise ValueError('解压文件大小不匹配')
            # 下载和解压可并行，同一批文件的发布和回滚不能与另一批交错。
            with _install_lock, ExitStack() as rollback:
                for relative in required:
                    if progress_signal and progress_signal.get('signal') == 'cancel':
                        return False
                    source = staged / relative
                    target = unzip_dir_path / relative
                    if not target.parent.resolve().is_relative_to(root) or target.is_symlink():
                        raise ValueError('模型文件路径无效')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.is_file():
                        old = Path(temp) / 'old' / relative
                        old.parent.mkdir(parents=True, exist_ok=True)
                        target.replace(old)
                        rollback.callback(old.replace, target)
                    source.replace(target)
                    rollback.callback(target.unlink)
                rollback.pop_all()
        return True
    except (OSError, ValueError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
        log.exception('资源解压或安装失败：%s', zip_file_path)
        return False
