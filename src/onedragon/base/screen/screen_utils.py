# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/screen/screen_utils.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from cv2.typing import MatLike

from onedragon.base.geometry.point import Point
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.screen.screen_area import ScreenArea
from onedragon.base.screen.screen_info import ScreenInfo
from onedragon.utils import cv2_utils, str_utils
from onedragon.utils.i18_utils import gt
from src.desktop.preview_matches import match_session, record_match

if TYPE_CHECKING:
    from onedragon.base.operation.one_dragon_context import OneDragonContext


class OcrClickResultEnum(Enum):

    OCR_CLICK_SUCCESS = 1  # OCR并点击成功
    OCR_CLICK_FAIL = 0  # OCR成功但点击失败 基本不会出现
    OCR_CLICK_NOT_FOUND = -1  # OCR找不到目标
    AREA_NO_CONFIG = -2  # 区域配置找不到


class FindAreaResultEnum(Enum):

    TRUE = 1  # 找到了
    FALSE = 0  # 找不到
    AREA_NO_CONFIG = -2  # 区域配置找不到


def find_area(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name: str,
    area_name: str,
    crop_first: bool = True,
) -> FindAreaResultEnum:
    """
    游戏截图中 是否能找到对应的区域
    Args:
        ctx: 上下文
        screen: 游戏截图
        screen_name: 画面名称
        area_name: 区域名称
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        bool: 是否可以匹配到指定区域
    """
    area: ScreenArea = ctx.screen_loader.get_area(screen_name, area_name)
    return find_area_in_screen(ctx, screen, area, crop_first)


def find_area_binary(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name: str,
    area_name: str,
    binary_threshold: int = 127,
    crop_first: bool = True,
) -> FindAreaResultEnum:
    """
    使用二值化图像在游戏截图中查找区域
    Args:
        ctx: 上下文
        screen: 游戏截图
        screen_name: 画面名称
        area_name: 区域名称
        binary_threshold: 二值化阈值，默认为127
        crop_first: 在传入区域时 是否先裁剪再进行识别

    Returns:
        FindAreaResultEnum: 是否可以匹配到指定区域
    """
    area: ScreenArea = ctx.screen_loader.get_area(screen_name, area_name)
    return find_area_in_screen_binary(ctx, screen, area, binary_threshold, crop_first)


def find_area_in_screen_binary(
    ctx: OneDragonContext,
    screen: MatLike,
    area: ScreenArea,
    binary_threshold: int = 127,
    crop_first: bool = True,
) -> FindAreaResultEnum:
    """
    使用二值化图像在截图中查找区域
    Args:
        ctx: 上下文
        screen: 游戏截图
        area: 区域
        binary_threshold: 二值化阈值，默认为127
        crop_first: 在传入区域时 是否先裁剪再进行识别

    Returns:
        FindAreaResultEnum: 是否可以匹配到指定区域
    """
    if area is None:
        return FindAreaResultEnum.AREA_NO_CONFIG
    if not area.can_match:
        return FindAreaResultEnum.FALSE
    if screen is None or screen.size == 0:
        return FindAreaResultEnum.FALSE

    session = match_session()
    find: bool = False
    if area.is_text_area:
        if crop_first:
            cropped = cv2_utils.crop_image_only(screen, area.rect)
            if cropped.size == 0:
                return FindAreaResultEnum.FALSE
            binary_screen = cv2_utils.to_binary(cropped, threshold=binary_threshold)
            ocr_result_list = ctx.ocr_service.get_ocr_result_list(
                image=binary_screen,
                color_range=area.color_range,
                crop_first=False,
            )
        else:
            binary_screen = cv2_utils.to_binary(screen, threshold=binary_threshold)
            ocr_result_list = ctx.ocr_service.get_ocr_result_list(
                image=binary_screen,
                rect=area.rect,
                color_range=area.color_range,
                crop_first=False,
            )

        for ocr_result in ocr_result_list:
            if str_utils.find_by_lcs(gt(area.text, 'game'), ocr_result.data, percent=area.lcs_percent):
                record_match(session, ctx, screen, ocr_result, area.rect if crop_first else None)
                find = True
                break
    elif area.is_template_area:
        # 模板区域直接先裁剪再在 match_template_binary 中二值化，避免整张 1080p 画面被二值化两次
        mrl = ctx.tm.crop_and_match_template_binary(
            screen,
            area.rect,
            area.template_sub_dir,
            area.template_id,
            threshold=area.template_match_threshold,
            binary_threshold=binary_threshold,
        )
        find = mrl.max is not None
        record_match(session, ctx, screen, mrl.max, area.rect, area.area_name or area.template_id)
    return FindAreaResultEnum.TRUE if find else FindAreaResultEnum.FALSE


def find_area_in_screen(
    ctx: OneDragonContext,
    screen: MatLike,
    area: ScreenArea,
    crop_first: bool = True,
) -> FindAreaResultEnum:
    """
    游戏截图中 是否能找到对应的区域

    Args:
        ctx: 上下文
        screen: 游戏截图
        area: 区域
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        bool: 是否可以匹配到指定区域
    """
    if area is None:
        return FindAreaResultEnum.AREA_NO_CONFIG
    if not area.can_match:
        return FindAreaResultEnum.FALSE

    session = match_session()
    find: bool = False
    if area.is_text_area:
        ocr_result_list = ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
            color_range=area.color_range,
            crop_first=crop_first,
        )

        for ocr_result in ocr_result_list:
            if str_utils.find_by_lcs(gt(area.text, 'game'), ocr_result.data, percent=area.lcs_percent):
                record_match(session, ctx, screen, ocr_result)
                find = True
                break
    elif area.is_template_area:
        rect = area.rect

        mrl = ctx.tm.crop_and_match_template(screen, rect, area.template_sub_dir, area.template_id,
                                             threshold=area.template_match_threshold)
        find = mrl.max is not None
        record_match(session, ctx, screen, mrl.max, rect, area.area_name or area.template_id)
    return FindAreaResultEnum.TRUE if find else FindAreaResultEnum.FALSE


def find_template_coord_in_area(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name: str,
    area_name: str,
) -> MatchResult | None:
    """
    在指定区域内进行模板匹配，返回匹配到的绝对坐标

    Args:
        ctx: 上下文
        screen: 游戏截图
        screen_name: 画面名称
        area_name: 区域名称

    Returns:
        MatchResult | None: 匹配结果（包含绝对坐标），如果未匹配到则返回 None
    """
    area: ScreenArea = ctx.screen_loader.get_area(screen_name, area_name)
    if area is None or not area.is_template_area:
        return None

    session = match_session()
    # 在裁剪区域内进行模板匹配
    mrl = ctx.tm.crop_and_match_template(
        screen,
        area.rect,
        area.template_sub_dir,
        area.template_id,
        threshold=area.template_match_threshold,
        only_best=True,
    )

    if mrl.max is None:
        return None

    record_match(session, ctx, screen, mrl.max, area.rect, area.area_name or area.template_id)
    # 将相对坐标转换为绝对坐标
    result = MatchResult(
        mrl.max.confidence,
        mrl.max.x + area.rect.x1,
        mrl.max.y + area.rect.y1,
        mrl.max.w,
        mrl.max.h
    )

    return result


def find_and_click_area(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name: str,
    area_name: str,
    crop_first: bool = True,
    center_x: bool = False,
) -> OcrClickResultEnum:
    """
    在一个区域匹配成功后进行点击

    Args:
        ctx: 运行上下文
        screen: 游戏截图
        screen_name: 画面名称
        area_name: 区域名称
        crop_first: 在传入区域时 是否先裁剪再进行文本识别
        center_x: 模板区域点击时是否固定使用游戏中心点的 x 坐标

    Returns:
        OcrClickResultEnum: 点击结果
    """
    area: ScreenArea = ctx.screen_loader.get_area(screen_name, area_name)
    if area is None:
        return OcrClickResultEnum.AREA_NO_CONFIG
    if (area.is_text_area or area.is_template_area) and not area.can_match:
        return OcrClickResultEnum.OCR_CLICK_NOT_FOUND
    session = match_session()
    if area.is_text_area:
        ocr_result_list = ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
            color_range=area.color_range,
            crop_first=crop_first,
        )

        for ocr_result in ocr_result_list:
            if str_utils.find_by_lcs(gt(area.text, 'game'), ocr_result.data, percent=area.lcs_percent):
                record_match(session, ctx, screen, ocr_result)
                if ctx.controller.click(ocr_result.center, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key):
                    return OcrClickResultEnum.OCR_CLICK_SUCCESS
                else:
                    return OcrClickResultEnum.OCR_CLICK_FAIL

        return OcrClickResultEnum.OCR_CLICK_NOT_FOUND
    elif area.is_template_area:
        rect = area.rect

        mrl = ctx.tm.crop_and_match_template(screen, rect, area.template_sub_dir, area.template_id,
                                             threshold=area.template_match_threshold)
        if mrl.max is None:
            return OcrClickResultEnum.OCR_CLICK_NOT_FOUND

        record_match(session, ctx, screen, mrl.max, rect, area.area_name or area.template_id)
        matched_center = mrl.max.center + rect.left_top
        to_click = Point(ctx.controller.center_point.x, matched_center.y) if center_x else matched_center

        if ctx.controller.click(to_click, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key):
            return OcrClickResultEnum.OCR_CLICK_SUCCESS
        else:
            return OcrClickResultEnum.OCR_CLICK_FAIL
    else:
        ctx.controller.click(area.center, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key)
        return OcrClickResultEnum.OCR_CLICK_SUCCESS


def scroll_area(
    ctx: OneDragonContext,
    area: ScreenArea,
    direction: str = 'down',
    start_ratio: float = 0.9,
    end_ratio: float = 0.1,
    duration: float = 0.5
) -> None:
    """
    在指定区域内滚动屏幕

    Args:
        ctx: 运行上下文
        area: 区域
        direction: 滚动方向，'down' 表示往下滚（从下往上滑），'up' 表示往上滚（从上往下滑）
        start_ratio: 起始位置比例（距顶部的比例）。默认0.9，即区域底部10%处
        end_ratio: 结束位置比例（距顶部的比例）。默认0.1，即区域顶部10%处
        duration: 拖拽持续时间
    """
    rect = area.rect
    height = rect.height

    # 统一按“距顶部比例”计算位置，避免 start/end 计算成同一点
    start_ratio = max(0.0, min(1.0, start_ratio))
    end_ratio = max(0.0, min(1.0, end_ratio))
    y_start = rect.y1 + int(height * start_ratio)
    y_end = rect.y1 + int(height * end_ratio)

    if direction == 'up':
        # 往上滚：手势从上往下划
        start = Point(rect.center.x, y_end)
        end = Point(rect.center.x, y_start)
    else:
        # 往下滚：手势从下往上划
        start = Point(rect.center.x, y_start)
        end = Point(rect.center.x, y_end)

    # 防止极端情况下 start/end 重合导致“看起来没有滚动”
    if start.y == end.y:
        if start.y >= rect.center.y:
            end = Point(end.x, max(rect.y1 + 1, end.y - 1))
        else:
            end = Point(end.x, min(rect.y2 - 1, end.y + 1))

    ctx.controller.drag_to(start=start, end=end, duration=duration)


def get_match_screen_name(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name_list: list[str] | None = None,
    crop_first: bool = True,
) -> str | None:
    """
    根据游戏截图 匹配一个最合适的画面

    Args:
        ctx: 上下文
        screen: 游戏截图
        screen_name_list: 画面列表 传入时 只判断这里的画面
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        str | None: 画面名称
    """
    if screen_name_list is not None:
        for screen_info in ctx.screen_loader.screen_info_list:
            if screen_info.screen_name not in screen_name_list:
                continue
            if is_target_screen(ctx, screen, screen_info=screen_info, crop_first=crop_first):
                return screen_info.screen_name
    elif ctx.screen_loader.current_screen_name is not None or ctx.screen_loader.last_screen_name is not None:
        return get_match_screen_name_from_last(ctx, screen, crop_first=crop_first)
    else:
        for screen_info in ctx.screen_loader.active_screen_info_list:
            if is_target_screen(ctx, screen, screen_info=screen_info, crop_first=crop_first):
                return screen_info.screen_name

    return None


def get_match_screen_name_from_last(
    ctx: OneDragonContext,
    screen: MatLike,
    crop_first: bool = True,
) -> str | None:
    """
    根据游戏截图 从上次记录的画面开始 匹配一个最合适的画面
    Args:
        ctx: 上下文
        screen: 游戏截图
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        str | None: 画面名称
    """
    active_names = ctx.screen_loader.active_screen_names  # set or None

    bfs_list = []
    seen = set()
    for name in (ctx.screen_loader.current_screen_name, ctx.screen_loader.last_screen_name):
        if name is not None and name not in seen:
            seen.add(name)
            bfs_list.append(name)

    if len(bfs_list) == 0:
        return None

    bfs_idx = 0
    while bfs_idx < len(bfs_list):
        current_screen_name = bfs_list[bfs_idx]
        bfs_idx += 1

        # 配置重载后历史画面可能已不存在。非活跃画面仍需展开邻居以保持图连通性。
        screen_info = ctx.screen_loader.screen_info_map.get(current_screen_name)
        if screen_info is None:
            continue
        if active_names is None or current_screen_name in active_names:
            if is_target_screen(ctx, screen, screen_info=screen_info, crop_first=crop_first):
                return current_screen_name
        for area in screen_info.area_list:
            for goto_screen in area.goto_list or ():
                if goto_screen not in seen:
                    seen.add(goto_screen)
                    bfs_list.append(goto_screen)

    # 最后 尝试搜索中没有出现的画面
    for screen_info in ctx.screen_loader.active_screen_info_list:
        if screen_info.screen_name in seen:
            continue
        if is_target_screen(ctx, screen, screen_info=screen_info, crop_first=crop_first):
            return screen_info.screen_name

    return None

def is_target_screen(
    ctx: OneDragonContext,
    screen: MatLike,
    screen_name: str | None = None,
    screen_info: ScreenInfo | None = None,
    crop_first: bool = True,
) -> bool:
    """
    根据游戏截图 判断是否目标画面

    Args:
        ctx: 上下文
        screen: 游戏截图
        screen_name: 目标画面名称
        screen_info: 目标画面信息 传入时优先使用
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        bool: 是否目标画面
    """
    if screen_info is None:
        if screen_name is None:
            return False
        screen_info = ctx.screen_loader.get_screen(screen_name)
        if screen_info is None:
            return False

    # 标识必须全部匹配。先用模板排除不符的画面，避免为它们调用 OCR。
    marks = [area for area in screen_info.area_list if area.id_mark and area.can_match]
    if not marks:
        return False
    marks.sort(key=lambda area: area.is_text_area)
    return all(find_area_in_screen(ctx, screen, area, crop_first) == FindAreaResultEnum.TRUE
               for area in marks)


def find_by_ocr(
    ctx: OneDragonContext,
    screen: MatLike,
    target_cn: str,
    area: ScreenArea | None = None,
    lcs_percent: float = 0.5,
    color_range: list[list[int]] | None = None,
    crop_first: bool = True,
) -> bool:
    """
    判断画面中是否有目标文本

    Args:
        ctx: 上下文
        screen: 游戏截图
        target_cn: 目标中文文本
        area: 指定区域
        lcs_percent: 文本匹配阈值
        color_range: 区域筛选的颜色范围
        crop_first: 在传入区域时 是否先裁剪再进行文本识别

    Returns:
        bool: 是否有目标文本
    """
    if lcs_percent is None:
        lcs_percent = area.lcs_percent

    if color_range is None and area is not None:
        color_range = area.color_range
    session = match_session()
    ocr_result_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect if area is not None else None,
        color_range=color_range,
        crop_first=crop_first,
    )

    to_click: Point | None = None
    for ocr_result in ocr_result_list:
        if str_utils.find_by_lcs(gt(target_cn, 'game'), ocr_result.data, percent=lcs_percent):
            record_match(session, ctx, screen, ocr_result)
            to_click = ocr_result.center
            break

    return to_click is not None
