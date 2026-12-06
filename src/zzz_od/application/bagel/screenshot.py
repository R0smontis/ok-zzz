# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/screenshot.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果现场截图：写到插件数据目录，不占用主仓的调试图片目录。"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike
from onedragon.utils.log_utils import log

from .defs import get_plugin_data_dir

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

RETENTION_DAYS: int = 3
"""现场截图保留天数；与主程序日志的 3 份轮转备份大致同步，超期的图也对不上日志。"""

MAX_TOTAL_BYTES: int = 500 * 1024 * 1024
"""现场截图总大小上限；失败集中时保留期内也可能超限，超限从最旧的开始删。"""

_SCREENSHOT_NAME: re.Pattern[str] = re.compile(r'.+_(\d+)\.png')
"""程序写入的文件名，分组 1 是毫秒时间戳；不匹配的文件不属于程序，清理时不动。"""


def screenshot_dir(ctx: ZContext) -> Path:
    """现场截图目录；跟路线数据同在插件数据目录下。

    Args:
        ctx: 运行上下文，用来取插件数据目录。

    Returns:
        插件数据目录下的 ``screenshots``。
    """
    return get_plugin_data_dir(ctx) / 'screenshots'


def save_screenshot(ctx: ZContext, image: MatLike | None, prefix: str) -> Path | None:
    """把现场截图写到插件数据目录。

    Args:
        ctx: 运行上下文，用来取插件数据目录。
        image: RGB 截图；None 表示没有可保存的画面。
        prefix: 文件名前缀，通常取操作名。

    Returns:
        保存的文件路径；没有截图或写入失败时返回 None。
    """
    if image is None:
        return None
    directory = screenshot_dir(ctx)
    path = directory / f'{prefix}_{round(time.time() * 1000)}.png'
    try:
        directory.mkdir(parents=True, exist_ok=True)
        written, encoded = cv2.imencode('.png', cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        if written:
            path.write_bytes(encoded.tobytes())
    except (OSError, cv2.error):
        log.warning('保存贝果现场截图失败', exc_info=True)
        return None
    if not written:
        log.warning('保存贝果现场截图失败：%s', path)
        return None
    return path


def prune_screenshots(ctx: ZContext, now: float | None = None) -> None:
    """删除超过保留期的现场截图，总大小仍超限时继续从最旧的开始删；出错只记警告。

    Args:
        ctx: 运行上下文，用来取插件数据目录。
        now: 当前时间戳（秒）；None 表示本机当前时间。
    """
    try:
        directory = screenshot_dir(ctx)
        if not directory.is_dir():
            return
        shots: list[tuple[int, int, Path]] = []
        for path in directory.iterdir():
            match = _SCREENSHOT_NAME.fullmatch(path.name)
            if match is not None and path.is_file():
                shots.append((int(match.group(1)), path.stat().st_size, path))
    except OSError:
        log.warning('读取贝果现场截图目录失败，本次不清理', exc_info=True)
        return

    shots.sort(key=lambda shot: shot[0])
    cutoff_ms = ((time.time() if now is None else now) - RETENTION_DAYS * 86400) * 1000
    total = sum(size for _, size, _ in shots)
    removed = 0
    for taken_ms, size, path in shots:
        if taken_ms >= cutoff_ms and total <= MAX_TOTAL_BYTES:
            break
        try:
            path.unlink()
        except OSError:
            # 图片可能正被看图软件占用；跳过这一张，下次任务启动再删。
            log.warning('删除贝果现场截图失败：%s', path, exc_info=True)
            continue
        total -= size
        removed += 1
    if removed > 0:
        log.info('贝果现场截图：删除 %s 张过期或超限的截图', removed)
