# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/config/yaml_operator.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import copy
import os
import shutil
import tempfile
import threading

import yaml

from onedragon.utils import yaml_utils
from onedragon.utils.log_utils import log

cached_yaml_data: dict[str, tuple[tuple[int, int, int], dict | list]] = {}
_yaml_cache_lock = threading.Lock()


def read_cache_or_load(file_path: str) -> dict | list:
    stat = os.stat(file_path)
    # 文件替换可能保留原时间戳和长度，文件标识仍会变化。
    signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    with _yaml_cache_lock:
        cached = cached_yaml_data.get(file_path)
    if cached is not None and cached[0] == signature:
        return copy.deepcopy(cached[1])

    with open(file_path, encoding="utf-8") as file:
        log.debug(f"加载yaml: {file_path}")
        data = yaml_utils.safe_load(file)
        if data is None:
            data = {}
        if not isinstance(data, dict | list):
            raise TypeError(f"YAML root must be a dict or list: {file_path}")
        with _yaml_cache_lock:
            cached_yaml_data[file_path] = (signature, data)
        return copy.deepcopy(data)


def invalidate_cache(file_path: str | None) -> None:
    if file_path is None:
        return
    with _yaml_cache_lock:
        cached_yaml_data.pop(file_path, None)


class YamlOperator:

    def __init__(self, file_path: str | None = None):
        """
        yml文件的操作器
        :param file_path: yml文件的路径。不传入时认为是mock，用于测试。
        """

        self.file_path: str | None = file_path
        """yml文件的路径"""

        self._write_file_path: str | None = file_path
        """实际写入路径 兼容 onedir 下读写路径分离"""

        self._copy_on_write_source_path: str | None = None
        """首次写入前需要复制到写入路径的来源文件"""

        self.data: dict | list = {}
        """存放数据的地方"""

        self.__read_from_file()

    def __read_from_file(self) -> None:
        """
        从yml文件中读取数据
        :return:
        """
        if self.file_path is None:
            return
        if not os.path.exists(self.file_path):
            return

        try:
            self.data = read_cache_or_load(self.file_path)
        except Exception:
            log.error(f'文件读取失败 将使用默认值 {self.file_path}', exc_info=True)
            # 解析失败时内存里是空数据，再落盘会把用户配置整体覆盖掉
            self._load_failed = True
            return

        if self.data is None:
            self.data = {}

    def _ensure_write_path_ready(self) -> bool:
        write_path = self._get_write_path()
        if write_path is None:
            return False

        parent_dir = os.path.dirname(write_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        if self._copy_on_write_source_path is not None and not os.path.exists(write_path):
            try:
                shutil.copyfile(self._copy_on_write_source_path, write_path)
            except FileNotFoundError:
                log.error(
                    f'复制配置文件失败 来源文件不存在 source={self._copy_on_write_source_path} write_path={write_path}'
                )
                return False

        if self._copy_on_write_source_path is not None:
            # save() re-reads the write path after this method. Switch the active
            # file before clearing the copy marker, or it writes back to the sample.
            self.file_path = write_path
            if hasattr(self, 'old_file_path'):
                self.old_file_path = write_path
        self._copy_on_write_source_path = None
        return True

    def _get_write_path(self) -> str | None:
        if self._copy_on_write_source_path is None:
            return self.file_path if self.file_path is not None else self._write_file_path
        return self._write_file_path if self._write_file_path is not None else self.file_path

    def save(self) -> None:
        if getattr(self, '_load_failed', False):
            # 原文件解析失败，内存里只有空数据，写下去等于清空用户配置
            log.error(f'配置解析失败 拒绝覆盖写入 {self.file_path}')
            return
        if not self._ensure_write_path_ready():
            return
        write_path = self._get_write_path()
        if write_path is None:
            return

        # 把要写入的内容转成字符串
        new_content = yaml.dump(self.data, allow_unicode=True, sort_keys=False)
        try:
            with open(write_path, 'r', encoding='utf-8') as file:
                if file.read() == new_content:
                    return
        except FileNotFoundError:
            pass
        self._write_atomically(write_path, new_content)
        invalidate_cache(write_path)

        if self.file_path != write_path:
            self.file_path = write_path
            if hasattr(self, 'old_file_path'):
                self.old_file_path = write_path

    def save_diy(self, text: str):
        """
        按自定义的文本格式
        :param text: 自定义的文本
        :return:
        """
        if getattr(self, '_load_failed', False):
            log.error(f'配置解析失败 拒绝覆盖写入 {self.file_path}')
            return
        if not self._ensure_write_path_ready():
            return

        write_path = self._get_write_path()
        if write_path is None:
            return

        self._write_atomically(write_path, text)
        invalidate_cache(write_path)

        if self.file_path != write_path:
            self.file_path = write_path
            if hasattr(self, 'old_file_path'):
                self.old_file_path = write_path

    def _write_atomically(self, write_path: str, content: str) -> None:
        """先写独立临时文件再替换，避免崩溃/断电或并发写入把配置截断成半个文件。"""
        directory = os.path.dirname(os.path.abspath(write_path)) or '.'
        prefix = f'.{os.path.basename(write_path)}.'
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w', encoding='utf-8', dir=directory, prefix=prefix, suffix='.tmp', delete=False,
            ) as file:
                tmp_path = file.name
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            try:
                os.replace(tmp_path, write_path)
                tmp_path = None
            except OSError:
                # 只允许首次创建时回退。已有文件被占用或磁盘写满时，绝不能截断原配置。
                if os.path.exists(write_path):
                    raise
                os.link(tmp_path, write_path)
        finally:
            if tmp_path is not None:
                os.remove(tmp_path)

    def get(self, prop: str, value=None):
        if not isinstance(self.data, dict):
            return value
        return self.data.get(prop, value)

    def update(self, key: str, value, save: bool = True):
        if not isinstance(self.data, dict):
            # 根节点为 list 是合法 YAML；keyed update 只适用于 dict。
            return
        if key in self.data and not isinstance(value, (dict, list)) and self.data[key] == value:
            return
        existed = key in self.data
        previous = self.data.get(key)
        self.data[key] = value
        if save:
            try:
                self.save()
            except (OSError, UnicodeError):
                # 保持本次修改可重试，避免相同值被上面的去重逻辑跳过。
                if existed:
                    self.data[key] = previous
                else:
                    del self.data[key]
                raise
