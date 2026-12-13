# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/matcher/ocr/ocr_utils.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from typing import List, Optional

from onedragon.base.matcher.match_result import MatchResult, MatchResultList
from onedragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from onedragon.utils import str_utils
from onedragon.utils.i18_utils import gt


def merge_ocr_result_to_single_line(ocr_map, join_space: bool = True) -> str:
    """
    将OCR结果合并成一行 用于过长的文体产生换行
    :param ocr_map: run_ocr的结果
    :param join_space: 连接时是否加入空格
    :return:
    """
    lines: List[List[MatchResult]] = []
    for text, result_list in ocr_map.items():
        for result in result_list:
            in_line: int = -1
            for line_idx in range(len(lines)):
                for line_item in lines[line_idx]:
                    if abs(line_item.center.y - result.center.y) <= 5:
                        in_line = line_idx
                        break
                if in_line != -1:
                    break

            if in_line == -1:
                lines.append([result])
            else:
                lines[in_line].append(result)

    result_str: str = ''
    for line in lines:
        sorted_line = sorted(line, key=lambda x: x.center.x)
        for result_item in sorted_line:
            if len(result_str) == 0:
                result_str = result_item.data
            else:
                result_str += (' ' if join_space else '') + result_item.data

    return result_str


def merge_ocr_lines(results: list[OcrMatchResult], distance: float) -> list[OcrMatchResult]:
    """按首个文字框的中心高度分行，避免中间的文字把相邻两行连成一行。"""
    if distance < 0 or len(results) < 2:
        return results
    results.sort(key=lambda item: item.y + item.h // 2)
    merged = []
    start = 0
    while start < len(results):
        first = results[start]
        limit = first.y + first.h // 2 + distance
        end = start + 1
        while end < len(results) and results[end].y + results[end].h // 2 <= limit:
            end += 1
        if end == start + 1:
            merged.append(first)
        else:
            line = results[start:end]
            line.sort(key=lambda item: item.x)
            x = line[0].x
            y = min(item.y for item in line)
            right = max(item.x + item.w for item in line)
            bottom = max(item.y + item.h for item in line)
            merged.append(OcrMatchResult(min(item.confidence for item in line), x, y, right - x, bottom - y,
                                         data=' '.join(item.data for item in line)))
        start = end
    return merged


def match_word_list_by_priority(
        ocr_result_map: dict[str, MatchResultList],
        word_list: list[str],
        ignore_list: Optional[list[str]] = None
) -> tuple[str, MatchResultList]:
    """
    在OCR匹配结果中 找到目标匹配结果
    最终按传入word_list的顺序 返回第一个匹配的结果
    :param ocr_result_map: OCR识别结果
    :param word_list: 按顺序匹配的目标列表
    :param ignore_list: 目标列表中部分元素只是为了防止匹配错误例如传入 ["领取", "已领取"] 可以防止 "已领取*1" 匹配到 "领取"，而"已领取"又不需要真正匹配
    :return: 匹配结果
    """
    to_match_list: list[str] = [
        gt(i, 'game') for i in word_list
    ]
    match_map: dict[str, MatchResultList] = {}
    for ocr_result, mrl in ocr_result_map.items():
        match_idx: int = str_utils.find_best_match_by_difflib(ocr_result, to_match_list)
        if match_idx is None or match_idx < 0:
            continue

        match_word: str = word_list[match_idx]
        if match_word not in match_map:
            match_map[match_word] = MatchResultList(only_best=False)

        match_map[match_word].extend(mrl)

    for word in word_list:
        if ignore_list is not None and word in ignore_list:
            continue
        result = match_map.get(word)
        if result is not None:
            return word, result

    return None, None
