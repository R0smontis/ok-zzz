# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/vision/template.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""读插件自带的模板图并做匹配，不经过主仓的全局模板库。

模板放在 ``assets/template/bagel/<模板 id>/``，跟着插件目录走：
插件装在两层目录里、换一台机器，都照样读得到。
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from cv2.typing import MatLike
from onedragon.base.geometry.rectangle import Rect
from onedragon.utils import cv2_utils
from onedragon.utils.log_utils import log

from ..defs import RESOURCE_ROOT, pad_driven

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

TEMPLATE_ROOT: Path = RESOURCE_ROOT / 'assets' / 'template' / 'bagel'
"""贝果模板根目录，按模板 id 分文件夹。"""

PAD_TEMPLATE_SUFFIX: str = '_pad'
"""手柄画面专用模板的 id 后缀；只有手柄输入下画法不同的模板才有这一份。"""


def input_template_id(ctx: ZContext, template_id: str) -> str:
    """提示区的键帽和图标随输入设备变：后台手柄模式且存在 ``<id>_pad`` 模板时用它，否则用原模板。"""
    pad_id = template_id + PAD_TEMPLATE_SUFFIX
    return pad_id if pad_driven(ctx) and template_exists(pad_id) else template_id


@cache
def template_exists(template_id: str) -> bool:
    """模板原图是否存在；只看文件，不读图，也不写缺失警告。"""
    return (TEMPLATE_ROOT / template_id / 'raw.png').is_file()


@cache
def load_template(template_id: str) -> tuple[MatLike, MatLike | None] | None:
    """读模板原图与掩码，同一个模板只读一次。

    Args:
        template_id: 模板 id，对应模板根目录下的子文件夹。

    Returns:
        (原图, 掩码)；缺原图时返回 None，掩码缺失时第二项为 None。
    """
    directory = TEMPLATE_ROOT / template_id
    raw = cv2_utils.read_image(str(directory / 'raw.png'))
    if raw is None:
        log.warning('缺少插件模板：%s', directory)
        return None
    return raw, cv2_utils.read_image(str(directory / 'mask.png'))


def has_template(
    screen: MatLike, pc_rect: Rect, template_id: str, threshold: float,
) -> bool:
    """在截图的指定区域内找插件自带模板。

    Args:
        screen: 整屏截图，RGB。
        pc_rect: 匹配区域。
        template_id: 模板 id。
        threshold: 相关系数阈值。

    Returns:
        区域里存在达到阈值的匹配时为 True。
    """
    loaded = load_template(template_id)
    if loaded is None or screen is None:
        return False
    raw, mask = loaded
    crop = cv2_utils.crop_image_only(screen, pc_rect)
    if crop is None or crop.size == 0:
        return False
    result = cv2_utils.match_template(crop, raw, threshold, mask=mask)
    return result.max is not None
