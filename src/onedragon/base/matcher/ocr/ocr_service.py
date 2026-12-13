# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/matcher/ocr/ocr_service.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from collections import deque
from copy import deepcopy
import threading
from dataclasses import dataclass
import cv2
import numpy as np
from cv2.typing import MatLike

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResultList
from onedragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from onedragon.base.matcher.ocr.ocr_matcher import OcrMatcher
from onedragon.utils import cal_utils, cv2_utils, str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log


@dataclass(frozen=True, slots=True, eq=False)
class OcrCacheEntry:
    """OCR缓存条目"""
    image_id: int  # 图片在内存中的ID
    image: MatLike  # 将图片也缓存起来 防止旧图片没引用被回收 导致出现新图片ID与旧图片重复
    ocr_result_list: list[OcrMatchResult]  # OCR识别结果
    threshold: float
    merge_line_distance: float
    color_range: list[list[int]] | None  # 颜色范围
    rect: Rect | None = None  # 识别区域
    crop_first: bool = True  # 先裁剪再识别 用于从连续文本中只提取特定区域的文本


class OcrService:
    """
    OCR服务
    - 提供缓存
    - 提供并发识别 (未实现)

    缺点：
    - 全图识别后，识别得到的文本无法按选定区域进行精准切割。
      - 例如 [图标]真实文本，会将图标错误识别成某些文本拼在一起，无法通过选择区域精准识别真实文本部分.
    """

    def __init__(
        self,
        ocr_matcher: OcrMatcher,
        max_cache_size: int = 5,
    ):
        """
        初始化OCR服务

        Args:
            ocr_matcher: OCR匹配器实例
            max_cache_size: 最大缓存条目数
        """
        self.ocr_matcher = ocr_matcher
        self.max_cache_size = max_cache_size

        # 缓存存储：key=图片ID，value为缓存条目；多线程并发识别共享缓存时由 _cache_lock 保护
        self._cache_lock = threading.Lock()
        self._cache: dict[int, list[OcrCacheEntry]] = {}
        self._cache_list: deque[OcrCacheEntry] = deque()

    def _clean_expired_cache(self) -> None:
        """清除过期缓存（调用方需持有 self._cache_lock）。"""
        while len(self._cache_list) > self.max_cache_size:
            oldest_entry = self._cache_list.popleft()
            image_id = oldest_entry.image_id

            entries = self._cache.get(image_id)
            if entries is not None:
                try:
                    entries.remove(oldest_entry)
                    if not entries:
                        self._cache.pop(image_id, None)
                except ValueError:
                    pass
    def _apply_color_filter(self, image: MatLike, color_range: list[list[int]]) -> MatLike:
        """
        应用颜色过滤，最后返回RGB格式的黑白图，用于OCR。
        不返回原图颜色是因为，如果使用黑色过滤，最后得到会是一个全黑的图片，无法进行识别。

        Args:
            image: 输入图片
            color_range: 颜色范围 [[lower], [upper]]

        Returns:
            过滤后的图片
        """
        if color_range is None:
            return image

        lower_bound = np.asarray(color_range[0])
        upper_bound = np.asarray(color_range[1])
        if np.any(lower_bound.ravel() > upper_bound.ravel()):
            raise ValueError(
                f'颜色过滤配置的下界不能高于上界 下界 {color_range[0]} 上界 {color_range[1]} '
                f'请检查画面配置里该区域的 color_range'
            )
        mask = cv2.inRange(image, lower_bound, upper_bound)
        return cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)

    def _get_ocr_result_list_from_cache(
        self,
        image: MatLike,
        color_range: list[list[int]] | None,
        rect: Rect | None,
        crop_first: bool,
        threshold: float,
        merge_line_distance: float,
    ) -> OcrCacheEntry | None:
        """
        从缓存中获取OCR结果
        Args:
            image: 输入图片
            color_range: 颜色范围过滤 [[lower], [upper]]
            rect: 指定区域。识别结果后，筛选在指定区域中出现的结果，即文本所在的矩形有70%以上在指定区域内
            crop_first: 先裁剪再识别 用于从连续文本中只提取特定区域的文本

        Returns:
            缓存条目
        """
        image_id = id(image)
        with self._cache_lock:
            cache_list = self._cache.get(image_id)
            if cache_list is None:
                return None

            for cache_entry in cache_list:
                # Python 的列表 == 操作符会自动处理嵌套结构和值的比较 包括None
                if cache_entry.color_range != color_range:
                    continue
                if cache_entry.crop_first != crop_first:
                    continue
                if cache_entry.threshold != threshold or cache_entry.merge_line_distance != merge_line_distance:
                    continue
                if crop_first and cache_entry.rect != rect:
                    continue
                return cache_entry

        return None

    def get_ocr_result_list(
        self,
        image: MatLike,
        color_range: list[list[int]] | None = None,
        rect: Rect | None = None,
        crop_first: bool = True,
        threshold: float = 0,
        merge_line_distance: float = -1,
    ) -> list[OcrMatchResult]:
        """
        获取全图OCR结果，优先从缓存获取

        Args:
            image: 输入图片
            color_range: 颜色范围过滤 [[lower], [upper]]
            rect: 指定区域。识别结果后，筛选在指定区域中出现的结果，即文本所在的矩形有70%以上在指定区域内
            crop_first: 先裁剪再识别 用于从连续文本中只提取指定区域的文本
            threshold: OCR阈值
            merge_line_distance: 行合并距离

        Returns:
            ocr_result_list: OCR识别结果列表
        """
        # 全图识别后再筛选区域时，不同筛选框共用同一份原始结果。
        crop_first = crop_first and rect is not None
        cache_entity = self._get_ocr_result_list_from_cache(
            image, color_range, rect, crop_first, threshold, merge_line_distance,
        )

        # 检查缓存
        if cache_entity is not None:
            ocr_result_list = cache_entity.ocr_result_list
        else:
            # 缓存与过滤使用同一份范围快照，避免调用方原地修改已缓存的配置。
            if color_range is not None:
                color_range = deepcopy(color_range)
            if crop_first:
                rect = Rect(rect.x1, rect.y1, rect.x2, rect.y2)
                # 先裁剪再过滤：颜色过滤是逐像素操作，与"整帧过滤后裁剪"逐像素等价，
                # 但只处理目标区域（1920x1080 帧上实测约 40 倍差距）。
                ocr_image, crop_rect = cv2_utils.crop_image(image, rect)
                if not ocr_image.size:
                    return []
                ocr_image = self._apply_color_filter(ocr_image, color_range)
                bus = getattr(self.ocr_matcher, 'debug_trace_bus', None)
                if bus is not None:
                    parent_x, parent_y = bus.crop_offset
                    bus.set_crop_offset(parent_x + crop_rect.x1, parent_y + crop_rect.y1)
                try:
                    ocr_result_list = self.ocr_matcher.ocr(
                        ocr_image,
                        threshold,
                        merge_line_distance,
                    )
                finally:
                    if bus is not None:
                        bus.reset_crop_offset()
                if ocr_result_list and (crop_rect.x1 or crop_rect.y1):
                    offset = crop_rect.left_top
                    for ocr_result in ocr_result_list:
                        ocr_result.add_offset(offset)
            else:
                # 应用颜色过滤
                processed_image = self._apply_color_filter(image, color_range)
                # 执行OCR
                ocr_result_list = self.ocr_matcher.ocr(processed_image, threshold, merge_line_distance)

            # 存储到缓存
            image_id = id(image)
            cache_entry = OcrCacheEntry(
                ocr_result_list=ocr_result_list,
                threshold=threshold,
                merge_line_distance=merge_line_distance,
                color_range=color_range,
                image_id=image_id,
                image=image,
                rect=rect if crop_first else None,
                crop_first=crop_first,
            )
            with self._cache_lock:
                self._cache.setdefault(image_id, []).append(cache_entry)
                self._cache_list.append(cache_entry)
                self._clean_expired_cache()
        if rect is not None:
            # 过滤出指定区域内的结果
            area_result_list: list[OcrMatchResult] = []

            for ocr_result in ocr_result_list:
                # 检查匹配结果是否和指定区域重叠
                bounds = ocr_result.rect
                if cal_utils.cal_overlap_percent(bounds, rect, base=bounds) > 0.7:
                    area_result_list.append(ocr_result)

            return area_result_list
        else:
            return ocr_result_list

    def get_ocr_result_map(
        self,
        image: MatLike,
        color_range: list[list[int]] | None = None,
        rect: Rect | None = None,
        crop_first: bool = True,
        threshold: float = 0,
        merge_line_distance: float = -1,
    ) -> dict[str, MatchResultList]:
        """"
        获取全图OCR结果，优先从缓存获取

        Args:
            image: 输入图片
            color_range: 颜色范围过滤 [[lower], [upper]]
            rect: 指定区域。识别结果后，筛选在指定区域中出现的结果，即文本所在的矩形有70%以上在指定区域内
            crop_first: 先裁剪再识别 用于从连续文本中只提取特定区域的文本
            threshold: OCR阈值
            merge_line_distance: 行合并距离

        Returns:
            ocr_result_map: key=识别文本 value=识别结果列表
        """
        ocr_result_list = self.get_ocr_result_list(
            image=image,
            color_range=color_range,
            rect=rect,
            crop_first=crop_first,
            threshold=threshold,
            merge_line_distance=merge_line_distance
        )
        return self.convert_list_to_map(ocr_result_list)

    def convert_list_to_map(self, ocr_result_list: list[OcrMatchResult]) -> dict[str, MatchResultList]:
        """
        转换OCR识别结果 list -> map
        Args:
            ocr_result_list: OCR识别结果列表

        Returns:
            ocr_result_map: key=识别文本 value=识别结果列表
        """
        result_map: dict[str, MatchResultList] = {}
        for mr in ocr_result_list:
            word: str = mr.data
            if word not in result_map:
                result_map[word] = MatchResultList(only_best=False)
            result_map[word].append(mr, auto_merge=False)
        return result_map

    def find_text_in_area(
        self,
        image: MatLike,
        rect: Rect,
        crop_first: bool,
        target_text: str,
        color_range: list[list[int]] = None,
        threshold: float = 0.6
    ) -> bool:
        """
        在指定区域内查找目标文本

        Args:
            image: 输入图片
            rect: 目标区域
            crop_first: 先裁剪再识别 用于从连续文本中只提取特定区域的文本
            target_text: 要查找的文本
            color_range: 颜色范围过滤
            threshold: 文本匹配阈值

        Returns:
            是否找到目标文本
        """
        ocr_result_list: list[OcrMatchResult] = self.get_ocr_result_list(
            image=image,
            rect=rect,
            crop_first=crop_first,
            color_range=color_range,
        )
        ocr_word_list: list[str] = [i.data for i in ocr_result_list]

        target_word = gt(target_text, 'game')
        target_idx = str_utils.find_best_match_by_difflib(target_word, ocr_word_list, cutoff=threshold)
        return target_idx is not None and target_idx >= 0

    def clear_cache(self) -> None:
        """清空所有缓存"""
        with self._cache_lock:
            self._cache.clear()
            self._cache_list.clear()
        log.debug("OCR缓存已清空")
