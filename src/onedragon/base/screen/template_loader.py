# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/screen/template_loader.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import os
import time
from cv2.typing import MatLike
from typing import List, Optional

from onedragon.base.screen.template_info import TemplateInfo, get_template_dir_path, is_template_existed
from onedragon.utils import os_utils

_MISSING_RECHECK_SECONDS = 1.0


class TemplateLoader:

    def __init__(self):
        self.template: dict[str, TemplateInfo] = {}
        self._missing: set[str] = set()
        self._missing_signatures: dict[str, tuple[str, int | None, int | None]] = {}
        self._missing_checked_at: dict[str, float] = {}

    def _missing_directory_signature(self, sub_dir: str, template_id: str) -> tuple[str, int | None, int | None]:
        """Keep parent and template-directory changes visible to the negative cache."""
        directory = get_template_dir_path(sub_dir, template_id)
        parent = os.path.dirname(directory)

        def mtime(path: str) -> int | None:
            try:
                return os.stat(path).st_mtime_ns
            except OSError:
                return None

        return directory, mtime(parent), mtime(directory)

    def get_all_template_info_from_disk(self, need_raw: bool = True, need_config: bool = False) -> List[TemplateInfo]:
        """
        从硬盘加载模板信息
        模板存放在 assets/template 中，再按二级目录区分，例如 assets/template/x/y/
        x = 页面或者类别
        y = 具体的模板文件夹
        :param need_raw: 至少需要有扣出来的原图 开发工具中使用=False
        :param need_config: 是否需要有模板的配置文件 开发工具中使用=True
        :return:
        """
        info_list: List[TemplateInfo] = []

        template_dir = os_utils.get_path_under_work_dir('assets', 'template')
        sub_name_list_1 = os.listdir(template_dir)
        for sub_name_1 in sub_name_list_1:
            sub_dir_1 = os.path.join(template_dir, sub_name_1)
            if not os.path.isdir(sub_dir_1):
                continue
            sub_name_list_2 = os.listdir(sub_dir_1)
            for sub_name_2 in sub_name_list_2:
                sub_dir_2 = os.path.join(sub_dir_1, sub_name_2)
                if not os.path.isdir(sub_dir_2):
                    continue

                if not is_template_existed(sub_name_1, sub_name_2, need_raw=need_raw, need_config=need_config):
                    continue

                info_list.append(TemplateInfo(sub_name_1, sub_name_2))

        return info_list

    def load_template(self, sub_dir: str, template_id: str, only_mask: bool = False,
                      _exists: bool | None = None) -> Optional[TemplateInfo]:
        """
        加载某个模板到内存
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :param only_mask:
        :return: 模板图片
        """
        key = '%s:%s' % (sub_dir, template_id)
        missing_signature = None
        if _exists is None:
            missing, _exists = self._negative_cache_is_valid(sub_dir, template_id)
            if missing:
                return None
            if _exists is None:
                # Snapshot before probing: a file appearing between the probe and
                # cache publication must change the signature on the next check.
                missing_signature = self._missing_directory_signature(sub_dir, template_id)
                _exists = is_template_existed(sub_dir, template_id, need_raw=False)
        if not _exists:
            if missing_signature is None:
                missing_signature = self._missing_directory_signature(sub_dir, template_id)
            self._missing_signatures[key] = missing_signature
            self._missing_checked_at[key] = time.monotonic()
            self._missing.add(key)
            return None
        template: TemplateInfo = TemplateInfo(sub_dir, template_id)
        self._missing.discard(key)
        self._missing_signatures.pop(key, None)
        self._missing_checked_at.pop(key, None)
        self.template[key] = template
        return template

    def _negative_cache_is_valid(self, sub_dir: str, template_id: str) -> tuple[bool, bool | None]:
        """Throttle all disk probes, then recheck files only after directory changes."""
        key = '%s:%s' % (sub_dir, template_id)
        if key not in self._missing:
            return False, None
        now = time.monotonic()
        if now - self._missing_checked_at[key] < _MISSING_RECHECK_SECONDS:
            return True, False
        self._missing_checked_at[key] = now
        signature = self._missing_directory_signature(sub_dir, template_id)
        if signature == self._missing_signatures.get(key):
            return True, False
        exists = is_template_existed(sub_dir, template_id, need_raw=False)
        if not exists:
            self._missing_signatures[key] = signature
            return True, False
        self._missing.discard(key)
        self._missing_signatures.pop(key, None)
        self._missing_checked_at.pop(key, None)
        return False, True

    def get_template(self, sub_dir: str, template_id: str) -> Optional[TemplateInfo]:
        """
        获取某个模板 会存在内容
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :return: 模板图片
        """
        key = '%s:%s' % (sub_dir, template_id)
        if key in self.template:
            return self.template[key]
        return self.load_template(sub_dir, template_id)

    def get_template_mask(self, sub_dir: str, template_id: str) -> Optional[MatLike]:
        """
        获取某个模板的掩码
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :return: 模板图片
        """
        key = '%s:%s' % (sub_dir, template_id)
        if key in self.template:
            return self.template[key].mask
        template = self.load_template(sub_dir, template_id, only_mask=True)
        return template.mask if template is not None else None
