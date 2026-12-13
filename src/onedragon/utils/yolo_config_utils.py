# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/utils/yolo_config_utils.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import os

from typing import List

from onedragon.base.web.common_downloader import CommonDownloaderParam
from onedragon.base.web.zip_downloader import ZipDownloader
from onedragon.utils import file_utils, os_utils


MODEL_FILES = ('model.onnx', 'labels.csv')


def model_files_ready(directory: str, required_files: tuple[str, ...] = MODEL_FILES) -> bool:
    return all(file_utils.is_nonempty_file(os.path.join(directory, name)) for name in required_files)


def download_model(directory: str, model_name: str, base_url: str, required_files: tuple[str, ...] = MODEL_FILES,
                   *, proxy: str | None = None, ghproxy: str | None = None, source: str = 'github') -> bool:
    archive = f'{model_name}.zip'
    param = CommonDownloaderParam(
        save_file_path=directory, save_file_name=archive,
        download_urls={source: f"{base_url.rstrip('/')}/{archive}"} if base_url else {},
        check_existed_list=[os.path.join(directory, name) for name in required_files],
    )
    return ZipDownloader(param).download(proxy_url=proxy, ghproxy_url=ghproxy)


def get_model_category_dir(category: str) -> str:
    return os_utils.get_path_under_work_dir('assets', 'models', category)


def get_model_dir(category: str, model_name: str) -> str:
    """
    获取具体模型的目录
    :param category: 分类
    :param model_name: 模型名称
    :return:
    """
    return os_utils.get_path_under_work_dir('assets', 'models', category, model_name)


def get_available_models(category: str) -> List[str]:
    """
    获取某文件夹下可用的模型列表
    """
    result_list: List[str] = []
    dir_path = get_model_category_dir(category)
    for sub_dir_name in os.listdir(dir_path):
        if is_model_existed(category, sub_dir_name):
            result_list.append(sub_dir_name)

    return result_list


def is_model_existed(category: str, model_name: str) -> bool:
    """
    判断模型是否存在
    :param category:
    :param model_name:
    :return:
    """
    dir_path = os_utils.get_path_under_work_dir('assets', 'models', category)
    model_dir_path = os.path.join(dir_path, model_name)
    return model_files_ready(model_dir_path)
