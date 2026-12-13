# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/yolo/onnx_model_loader.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import os

import onnxruntime as ort

from onedragon.utils import yolo_config_utils
from onedragon.yolo.log_utils import log

_GH_PROXY_URL = 'https://ghfast.top'


class OnnxModelLoader:
    required_model_files = ('model.onnx',)

    def __init__(self,
                 model_name: str,
                 model_download_url: str,
                 model_parent_dir_path: str = os.path.dirname(os.path.abspath(__file__)),
                 gh_proxy: bool = True,
                 gh_proxy_url: str | None = _GH_PROXY_URL,
                 personal_proxy: str | None = '',
                 gpu: bool = False,
                 backup_model_name: str | None = None,
                 ):
        self.model_name: str = model_name
        self.backup_model_name: str = backup_model_name  # 备用模型 默认在本地一定有的模型 在新模型无法下载使用时使用
        self.model_download_url: str = model_download_url  # 模型下载地址
        self.model_parent_dir_path: str = model_parent_dir_path
        self.model_dir_path = os.path.join(self.model_parent_dir_path, self.model_name)
        self.gh_proxy: bool = gh_proxy
        self.gh_proxy_url: str = gh_proxy_url or _GH_PROXY_URL
        self.personal_proxy: str | None = personal_proxy
        self.gpu: bool = gpu  # 是否使用GPU加速

        # 从模型中读取到的输入输出信息
        self.session: ort.InferenceSession = None
        self.input_names: list[str] = []
        self.onnx_input_width: int = 0
        self.onnx_input_height: int = 0
        self.output_names: list[str] = []

        if not self.check_and_download_model():  # 新模型不ok
            log.error(f'模型 {self.model_name} 未下载成功 请尝试更换代理下载')
            log.info(f'尝试使用备用模型 {self.backup_model_name}')
            if not self.backup_model_name or self.backup_model_name == self.model_name:
                raise FileNotFoundError(f'识别模型缺失或下载失败：{self.model_name}')
            self.model_name = self.backup_model_name
            self.model_dir_path = os.path.join(self.model_parent_dir_path, self.model_name)
            if not self.check_and_download_model():
                raise FileNotFoundError(f'备用识别模型缺失或下载失败：{self.model_name}')

        self.load_model()

    def check_and_download_model(self) -> bool:
        """
        检查模型是否已经下载好了 如果目录不存在 或者缺少文件 则进行下载
        :return: 返回模型的目录
        """
        return self.check_model_exists() or (self.download_model() and self.check_model_exists())

    def check_model_exists(self) -> bool:
        """
        检查模型是否已经下载好了，这里只能统一判断onnx是否存在，其它附属文件需要子类自行判断。
        :return:
        """
        return yolo_config_utils.model_files_ready(self.model_dir_path, self.required_model_files)

    def download_model(self) -> bool:
        return yolo_config_utils.download_model(
            self.model_dir_path, self.model_name, self.model_download_url, self.required_model_files,
            proxy=self.personal_proxy or None,
            ghproxy=self.gh_proxy_url if self.gh_proxy and not self.personal_proxy else None,
        )

    def load_model(self) -> None:
        """
        加载模型
        :return:
        """
        onnx_path = os.path.join(self.model_dir_path, 'model.onnx')
        log.info('加载模型 %s', onnx_path)
        from src.runtime.inference import create_session
        self.session = create_session(onnx_path, gpu=self.gpu, label=self.model_name)
        log.info('创建ONNX Runtime会话完成 providers=%s', self.session.get_providers())
        self.get_input_details()
        self.get_output_details()

    def run_session(self, output_names: list[str], input_feed: dict):
        return self.session.run(output_names, input_feed=input_feed)

    def get_input_details(self):
        model_inputs = self.session.get_inputs()
        self.input_names = [model_inputs[i].name for i in range(len(model_inputs))]

        shape = model_inputs[0].shape
        self.onnx_input_height = shape[2]
        self.onnx_input_width = shape[3]

    def get_output_details(self):
        model_outputs = self.session.get_outputs()
        self.output_names = [model_outputs[i].name for i in range(len(model_outputs))]
