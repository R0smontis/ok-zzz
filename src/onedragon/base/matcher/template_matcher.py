# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/matcher/template_matcher.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import cv2
from cv2.typing import MatLike

from onedragon.base.debug.debug_trace_bus import DebugTraceBus, VisionTraceItem
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.match_result import MatchResult, MatchResultList
from onedragon.base.screen.template_info import TemplateInfo
from onedragon.base.screen.template_loader import TemplateLoader
from onedragon.utils import cv2_utils
from onedragon.utils.log_utils import log


class TemplateMatcher:

    def __init__(
        self,
        template_loader: TemplateLoader,
        debug_trace_bus: DebugTraceBus | None = None,
    ) -> None:
        self.template_loader: TemplateLoader = template_loader
        self.debug_trace_bus: DebugTraceBus | None = debug_trace_bus

    def match_template(self, source: MatLike,
                       template_sub_dir: str,
                       template_id: str,
                       template_type: str = 'raw',
                       threshold: float = 0.5,
                       mask: MatLike | None = None,
                       ignore_template_mask: bool = False,
                       only_best: bool = True,
                       ignore_inf: bool = True) -> MatchResultList:
        """
        在原图中 匹配模板 如果模板图中有掩码图 会自动使用
        :param source: 原图
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param template_type: 模板类型
        :param threshold: 匹配阈值
        :param mask: 额外使用的掩码 与原模板掩码叠加
        :param ignore_template_mask: 是否忽略模板自身的掩码
        :param only_best: 只返回最好的结果
        :param ignore_inf: 是否忽略无限大的结果
        :return: 所有匹配结果
        """
        template: TemplateInfo = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            log.error(f'未加载模板 {template_id}')
            return MatchResultList(only_best=only_best)

        mask_usage = None if ignore_template_mask else template.mask
        if mask is not None:
            mask_usage = cv2.bitwise_or(mask_usage, mask) if mask_usage is not None else mask
        result = cv2_utils.match_template(source, template.get_image(template_type), threshold, mask=mask_usage,
                                          only_best=only_best, ignore_inf=ignore_inf)
        self._emit_debug_vision(template_sub_dir, template_id, result)
        return result

    def match_one_by_feature(self, source: MatLike,
                             template_sub_dir: str,
                             template_id: str,
                             source_mask: MatLike | None = None,
                             knn_distance_percent: float = 0.7
                             ) -> MatchResult | None:
        """
        使用特征匹配找到模板的位置
        @param source:
        @param template_sub_dir:
        @param template_id:
        @param source_mask:
        @param knn_distance_percent: 越小要求匹配程度越高
        @return:
        """
        source_kps, source_desc = cv2_utils.feature_detect_and_compute(source, source_mask)
        template = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            return None
        template_kps, template_desc = template.features

        return cv2_utils.feature_match_for_one(
            source_kps, source_desc,
            template_kps, template_desc,
            template_width=template.raw.shape[1], template_height=template.raw.shape[0],
            source_mask=source_mask,
            knn_distance_percent=knn_distance_percent
        )

    def match_template_binary(self, source: MatLike,
                              template_sub_dir: str,
                              template_id: str,
                              threshold: float = 0.5,
                              binary_threshold: int = 127,
                              mask: MatLike | None = None,
                              ignore_template_mask: bool = False,
                              only_best: bool = True,
                              ignore_inf: bool = True) -> MatchResultList:
        """
        使用二值化图像进行模板匹配
        :param source: 原图
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param threshold: 匹配阈值
        :param binary_threshold: 二值化阈值，默认为127
        :param mask: 额外使用的掩码 与原模板掩码叠加
        :param ignore_template_mask: 是否忽略模板自身的掩码
        :param only_best: 只返回最好的结果
        :param ignore_inf: 是否忽略无限大的结果
        :return: 所有匹配结果
        """
        template: TemplateInfo = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            log.error(f'未加载模板 {template_id}')
            return MatchResultList(only_best=only_best)

        if not cv2_utils.template_fits(source, template.raw):
            return MatchResultList(only_best=only_best)

        # 对原图二值化，并按阈值缓存模板二值图避免重复转换
        source_binary = cv2_utils.to_binary(source, threshold=binary_threshold)
        binary_cache = getattr(template, '_binary_cache', None)
        if type(binary_cache) is not dict:
            binary_cache = {}
            template._binary_cache = binary_cache
        template_binary = binary_cache.get(binary_threshold)
        if template_binary is None:
            template_binary = cv2_utils.to_binary(template.raw, threshold=binary_threshold)
            binary_cache[binary_threshold] = template_binary
        # 处理掩码
        mask_usage = None if ignore_template_mask else template.mask
        if mask is not None:
            mask_usage = cv2.bitwise_or(mask_usage, mask) if mask_usage is not None else mask

        # 使用二值化图像进行匹配
        result = cv2_utils.match_template(
            source_binary,
            template_binary,
            threshold,
            mask=mask_usage,
            only_best=only_best,
            ignore_inf=ignore_inf
        )
        self._emit_debug_vision(template_sub_dir, template_id, result)
        return result

    def crop_and_match_template(
            self,
            source: MatLike,
            rect: Rect,
            template_sub_dir: str,
            template_id: str,
            **kwargs,
    ) -> MatchResultList:
        """
        裁剪图片后进行模板匹配 自动处理 overlay 坐标偏移
        :param source: 原图
        :param rect: 裁剪区域
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param kwargs: 传递给 match_template 的额外参数
        """
        bus = self.debug_trace_bus
        if bus is None or not bus.enabled:
            part = cv2_utils.crop_image_only(source, rect)
            return self.match_template(part, template_sub_dir, template_id, **kwargs)

        part, actual = cv2_utils.crop_image(source, rect)
        parent_x, parent_y = bus.crop_offset
        bus.set_crop_offset(parent_x + actual.x1, parent_y + actual.y1)
        try:
            return self.match_template(part, template_sub_dir, template_id, **kwargs)
        finally:
            bus.reset_crop_offset()

    def crop_and_match_template_binary(
            self,
            source: MatLike,
            rect: Rect,
            template_sub_dir: str,
            template_id: str,
            **kwargs,
    ) -> MatchResultList:
        """
        裁剪图片后进行二值化模板匹配 自动处理 overlay 坐标偏移
        :param source: 原图
        :param rect: 裁剪区域
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param kwargs: 传递给 match_template_binary 的额外参数
        """
        bus = self.debug_trace_bus
        if bus is None or not bus.enabled:
            part = cv2_utils.crop_image_only(source, rect)
            return self.match_template_binary(part, template_sub_dir, template_id, **kwargs)

        part, actual = cv2_utils.crop_image(source, rect)
        parent_x, parent_y = bus.crop_offset
        bus.set_crop_offset(parent_x + actual.x1, parent_y + actual.y1)
        try:
            return self.match_template_binary(part, template_sub_dir, template_id, **kwargs)
        finally:
            bus.reset_crop_offset()

    def _emit_debug_vision(
        self,
        template_sub_dir: str,
        template_id: str,
        result: MatchResultList,
    ) -> None:
        bus = self.debug_trace_bus
        if bus is None or not bus.enabled or result is None or len(result.arr) == 0:
            return

        for match in result.arr[:20]:
            bus.add_vision(
                VisionTraceItem(
                    source="template",
                    label=f"{template_sub_dir}/{template_id}",
                    x1=match.x,
                    y1=match.y,
                    x2=match.x + match.w,
                    y2=match.y + match.h,
                    score=match.confidence,
                )
            )
