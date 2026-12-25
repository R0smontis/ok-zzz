# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/yolo/onnx_utils.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from typing import Tuple

import cv2
import numpy as np
from cv2.typing import MatLike


def scale_input_image_u(image: MatLike, onnx_input_width: int, onnx_input_height: int,
                        *, out: np.ndarray | None = None) -> Tuple[np.ndarray, int, int]:
    """
    按照 ultralytics 的方式，将图片缩放至模型使用的大小
    参考 https://github.com/orgs/ultralytics/discussions/6994?sort=new#discussioncomment-8382661
    :param image: 输入的图片 RBG通道
    :param onnx_input_width: 模型需要的图片宽度
    :param onnx_input_height: 模型需要的图片高度
    :param out: 可选的独占 NCHW 缓冲区，尺寸或布局不适用时重新分配
    :return: 缩放后的图片 RGB通道
    """
    img_height, img_width = image.shape[:2]

    # 将图像缩放到模型的输入尺寸中较短的一边
    min_scale = min(onnx_input_height / img_height, onnx_input_width / img_width)

    # 未进行padding之前的尺寸
    scale_height = int(round(img_height * min_scale))
    scale_width = int(round(img_width * min_scale))

    if (img_height, img_width) == (onnx_input_height, onnx_input_width):
        scaled = image
    else:
        # 整奇数倍降采样时，双线性插值的中心 (i + .5) * step - .5 恰好是源像素。
        # 两个轴都必须整除，避免宽高比取整后偏移一个像素。
        step = img_width // scale_width if scale_width else 0
        if (image.dtype == np.uint8 and step % 2 == 1
                and (img_height, img_width) == (scale_height * step, scale_width * step)):
            scaled = image[step // 2::step, step // 2::step]
        else:
            scaled = cv2.resize(image, (scale_width, scale_height), interpolation=cv2.INTER_LINEAR)
            scaled = scaled.astype(np.uint8, copy=False)

    shape = (1, 3, onnx_input_height, onnx_input_width)
    if (out is None or out.shape != shape or out.dtype != np.float32 or not out.flags.c_contiguous
            or not out.flags.writeable or np.may_share_memory(out, image)):
        out = np.empty(shape, dtype=np.float32)
    input_tensor = out
    content = input_tensor[0, :, :scale_height, :scale_width]
    content[:] = scaled.transpose(2, 0, 1)
    content /= np.float32(255)
    # 边框无需经过 HWC 转置与逐像素除法。
    padding = np.float32(114) / np.float32(255)
    if scale_height < onnx_input_height:
        input_tensor[0, :, scale_height:, :] = padding
    if scale_width < onnx_input_width:
        input_tensor[0, :, :scale_height, scale_width:] = padding

    return input_tensor, scale_height, scale_width
