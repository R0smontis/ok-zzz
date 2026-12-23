# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/sale_frames.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""出售回放只缓存解码结果，修改像素前取独立副本。"""

from functools import cache
from pathlib import Path

import numpy as np
from onedragon.utils import cv2_utils


@cache
def _original(name: str) -> np.ndarray:
    path = Path(__file__).resolve().parents[1] / 'fixtures' / 'bagel' / 'screens' / f'{name}.webp'
    image = cv2_utils.read_image(str(path))
    image.setflags(write=False)
    return image


def sale_frame(name: str) -> np.ndarray:
    return _original(name).copy()
