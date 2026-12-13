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

_install_lock = threading.Lock()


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
    """整包解压、核验后再发布。安装中途失败时还原已替换的文件。"""
    try:
        unzip_dir_path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=unzip_dir_path) as temp:
            staged = Path(temp) / 'new'
            with zipfile.ZipFile(zip_file_path) as archive:
                for member in archive.infolist():
                    if progress_signal and progress_signal.get('signal') == 'cancel':
                        return False
                    archive.extract(member, staged)
            if not required_files or not all(
                is_nonempty_file(staged / Path(name).relative_to(unzip_dir_path)) for name in required_files
            ):
                log.warning('压缩包缺少必需文件或文件为空：%s', zip_file_path)
                return False
            # 下载和解压可并行，同一批文件的发布和回滚不能与另一批交错。
            with _install_lock, ExitStack() as rollback:
                for source in staged.rglob('*'):
                    if not source.is_file():
                        continue
                    if progress_signal and progress_signal.get('signal') == 'cancel':
                        return False
                    relative = source.relative_to(staged)
                    target = unzip_dir_path / relative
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
