# -*- coding: utf-8 -*-
"""下载识别模型（YOLO 闪避分类器等）与 OCR 模型。

YOLO 模型来自 OneDragon-YOLO release（zzz_model tag），
onnx_model_loader 约定: {base_url}/{model_name}.zip → 解压出 model.onnx + labels.csv
用法:
    python tools/download_models.py                 # 按 config/model.yml 下载闪光分类器
    python tools/download_models.py --all           # 全部模型（闪光/空洞/迷失之地）
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from onedragon.envs.repo_config import RepoConfig  # noqa: E402
from onedragon.utils import yolo_config_utils  # noqa: E402
from zzz_od.config.model_config import ModelConfig  # noqa: E402


def download(category: str, model_name: str, source: str = 'github') -> bool:
    target_dir = yolo_config_utils.get_model_dir(category, model_name)
    base_url = RepoConfig().get_model_download_base_url(category, source)
    return yolo_config_utils.download_model(target_dir, model_name, base_url, source=source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    repo = RepoConfig()
    models = ModelConfig(repo)
    parser.add_argument('--all', action='store_true', help='下载全部模型')
    parser.add_argument('--source', default='github',
                        choices=[source.source_id for source in repo.resource_sources])
    args = parser.parse_args()

    categories = [resource.config_key for resource in repo.model_resources] if args.all else ['flash_classifier']
    ok = True
    for category in categories:
        default_name = getattr(models, category)
        backup_name = getattr(models, category + '_backup')
        if not download(category, default_name, args.source):
            if not download(category, backup_name, args.source):
                ok = False
    if not ok:
        sys.exit(1)


if __name__ == '__main__':
    main()
