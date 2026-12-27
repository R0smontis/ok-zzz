# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (e49672b + v1.2.1 1975f74b)
# 路径: bagel/vision/map_locator.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""按独立分层底图定位小地图，返回所属地图统一画布上的像素坐标。

每层底图各自记录在所属地图原画布上的偏移：层内匹配出圆心后加偏移，
得到跨层可比的全局坐标。不把楼层压平成一张底图。

本模块是插件 plugins/map_overlay 定位算法的独立移植，两边不共享代码。
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import time
from pathlib import Path

import cv2
import numpy as np
from cv2.typing import MatLike
from PIL import Image
from onedragon.utils import cv2_utils
from src.runtime.frame_geometry import FrameGeometry

from ..defs import MAP_BLACKWATER, RESOURCE_ROOT, pad_driven
from .track_path import tracking_path

WALL_MAX_THICKNESS = 9

MINIMAP_INNER_RADIUS = 88
"""小地图圆形有效区半径。圆外只可能是 UI 装饰，不参与匹配。"""

TEXTURE_PAD = 110
"""底图四周补齐量。贴边位置也要能容纳完整的 200×200 搜索窗口。"""

TEXTURE_HP_KERNEL = 15
"""高通核尺寸，用于压掉大面积明暗过渡、只留纹理。"""

MINIMAP_MIN_TEXTURE = 200.0
"""小地图纹理能量下限。低于此值认为是空白或全遮挡帧。"""

ACCEPT_SCORE = 0.18
"""当前层继续命中的分数门槛。"""

EDGE_ACCEPT_SCORE = 0.15
"""当前层在底图边缘追踪时的较低门槛；小地图窗口一部分落在底图外，正确匹配分数会降到 0.18 附近。"""

CROSS_MAP_SCORE = 0.22
"""切换到其它层所需的分数门槛，比留在当前层更严格。"""

NEAR_RADIUS = 10
"""追踪时在上一帧圆心附近搜索的半径。"""

OVERLAP_ACCEPT_RADIUS = 12
"""室内覆盖层与期望层圆心接近时，可借用覆盖层的坐标继续追踪。"""

LONG_MISS_SECONDS = 1.0
"""连续丢失超过此时长后放开全部层搜索。"""

MIN_WINDOW_ENERGY = 1e-4
"""底图窗口方差下限。零方差窗口会返回有限的 1.0 假高分。"""


def crop_minimap(ctx, screen: MatLike, rect, *, source_size=None) -> MatLike:
    """Restore only the top-right anchored minimap for controller captures."""
    geometry = getattr(ctx.controller, 'frame_geometry', None)
    if source_size is None and pad_driven(ctx) and isinstance(geometry, dict):
        source_size = geometry['source']
    if source_size is not None and screen.shape[:2] == (1080, 1920):
        size = FrameGeometry(*source_size)
        sx, sy = size.ui_scale
        if (sx, sy) != (1, 1):
            x, y = size.ui_point(rect.x1, rect.y1, anchor=(1919, 0))
            matrix = np.array([[sx, 0, x], [0, sy, y]], dtype=np.float32)
            return cv2.warpAffine(screen, matrix, (rect.x2 - rect.x1, rect.y2 - rect.y1),
                                  flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    return cv2_utils.crop_image_only(screen, rect)


def high_pass(gray: MatLike, kernel: int = TEXTURE_HP_KERNEL) -> MatLike:
    """灰度减高斯模糊，提取纹理。

    Args:
        gray: 单通道灰度图。
        kernel: 高斯核尺寸。

    Returns:
        与输入同尺寸的纹理图。
    """
    return gray - cv2.GaussianBlur(gray, (kernel, kernel), 0)


def minimap_texture(rgb: MatLike) -> tuple[MatLike, MatLike]:
    """提取小地图纹理和有效区掩码，排除圆外区域。

    Args:
        rgb: 小地图 RGB 图，正方形。

    Returns:
        (纹理图, 有效区掩码)。
    """
    height, width = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    valid = np.zeros((height, width), np.float32)
    cv2.circle(valid, (width // 2, height // 2), MINIMAP_INNER_RADIUS, 1.0, -1)
    return high_pass(gray) * valid, valid


def _texture_candidates(rgb: MatLike):
    """保持已录路线的定位基准，原图未达到定位门槛时再去除引导线重试。"""
    texture, valid = minimap_texture(rgb)
    yield texture, valid
    _, overlay = tracking_path(rgb)
    if overlay is not None:
        masked = valid.copy()
        masked[overlay > 0] = 0
        yield texture * masked, masked


def _blackwater_texture(rgb: MatLike, valid: MatLike) -> MatLike:
    """提取黑水小地图的灰色横墙和竖墙，避免把导航黄点、彩色房间和背景当成墙。

    颜色只能筛出「灰色、中等亮度」的候选；半透明背景透出浅色场景时，整片背景也符合。
    墙线细、背景成片，所以先减掉开运算后仍保留的粗块（白顶帽），只留细线。
    """
    low = rgb.min(axis=2).astype(np.float32)
    high = rgb.max(axis=2).astype(np.float32)
    # 实机墙线约为 RGB(103,107,114)。视频压缩会把墙线与背景混合，亮度范围留渐变。
    gray = np.clip(1 - (high - low) / 40, 0, 1)
    walls = gray * np.clip((low - 36) / 48, 0, 1) * np.clip((175 - high) / 50, 0, 1)
    block = np.ones((WALL_MAX_THICKNESS, WALL_MAX_THICKNESS), np.uint8)
    walls = cv2.morphologyEx(walls, cv2.MORPH_TOPHAT, block)
    horizontal = cv2.morphologyEx(walls, cv2.MORPH_OPEN, np.ones((1, 9), np.uint8))
    vertical = cv2.morphologyEx(walls, cv2.MORPH_OPEN, np.ones((9, 1), np.uint8))
    valid = valid.copy()  # 只在本函数里挖掉角色箭头，不改调用方的掩码。
    height, width = valid.shape
    cv2.circle(valid, (width // 2, height // 2), 12, 0, -1)
    return high_pass(100 * np.maximum(horizontal, vertical)) * valid


def base_texture(rgba: MatLike) -> MatLike:
    """透明区填黑后提取底图纹理。

    Args:
        rgba: 底图 RGBA 数组。

    Returns:
        单通道纹理图。
    """
    gray = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)
    gray[rgba[:, :, 3] <= 128] = 0
    return high_pass(gray.astype(np.float32))


class MapLocator:
    """单层底图；复用纹理和有效窗口掩码，搜索结果加偏移返回全局坐标。

    底图可在多局之间共用；每局的定位状态放在 ``MultiMapLocator``。
    """

    def __init__(
        self,
        name: str,
        image_path: Path,
        origin: tuple[int, int] = (0, 0),
        map_id: str | None = None,
    ) -> None:
        """
        Args:
            name: 完整分层名，含地图前缀，如 ``雅努斯幻境/Custom``。
            image_path: 该层底图路径。
            origin: 该层在所属地图原画布上的偏移。
            map_id: 所属地图标识，缺省取 ``name``。
        """
        self.name: str = name
        self.image_path: Path = image_path
        self.origin: tuple[int, int] = origin
        self.map_id: str = name if map_id is None else map_id
        rgba = np.array(Image.open(image_path).convert('RGBA'))
        self.width: int = int(rgba.shape[1])
        self.height: int = int(rgba.shape[0])
        self._pad: int = TEXTURE_PAD
        if self.map_id == MAP_BLACKWATER:
            # #154 的 PNG 用 111 表示墙线，32 和 48 是底图绘制的斜纹，游戏画面没有这些斜纹。
            walls = (rgba[:, :, 0] >= 100) & (rgba[:, :, 3] > 128)
            texture = high_pass(walls.astype(np.float32) * 100)
        else:
            texture = base_texture(rgba)
        self._texture: MatLike = np.pad(texture, self._pad)
        self._window_mask: MatLike | None = None

    def _valid_windows(self, height: int, width: int) -> MatLike:
        """同尺寸小地图共享底图方差判定，只保留最近一种尺寸的布尔掩码。"""
        rows, cols = self._texture.shape
        mask = self._window_mask
        if mask is not None and mask.shape == (rows - height + 1, cols - width + 1):
            return mask

        sums, squares = cv2.integral2(self._texture, sdepth=cv2.CV_64F, sqdepth=cv2.CV_64F)
        window_sum = (
            sums[height:, width:] - sums[:-height, width:]
            - sums[height:, :-width] + sums[:-height, :-width]
        )
        energy = (
            squares[height:, width:] - squares[:-height, width:]
            - squares[height:, :-width] + squares[:-height, :-width]
            - window_sum * window_sum / (height * width)
        )
        mask = energy > MIN_WINDOW_ENERGY
        self._window_mask = mask
        return mask

    def intersects(self, center: tuple[int, int], radius: int) -> bool:
        """判断圆形视窗是否与本层画布相交，坐标均为地图全局坐标。

        Args:
            center: 视窗圆心的全局坐标。
            radius: 视窗半径。

        Returns:
            相交时为 True。
        """
        left, top = self.origin
        nearest_x = min(max(center[0], left), left + self.width - 1)
        nearest_y = min(max(center[1], top), top + self.height - 1)
        return (center[0] - nearest_x) ** 2 + (center[1] - nearest_y) ** 2 <= radius ** 2

    def near_boundary(self, center: tuple[int, int], margin: int) -> bool:
        """以 center 为中心的方形窗口是否超出本层底图边界。"""
        local_x = center[0] - self.origin[0]
        local_y = center[1] - self.origin[1]
        return (
            local_x - margin < 0 or local_y - margin < 0
            or local_x + margin >= self.width or local_y + margin >= self.height
        )

    def locate(
        self,
        minimap_rgb: MatLike,
        last_center: tuple[int, int] | None = None,
        radius: int | None = None,
    ) -> tuple[float, tuple[int, int]] | None:
        """在本层搜索，last_center 和返回坐标均包含地图偏移。

        Args:
            minimap_rgb: 小地图 RGB 图。
            last_center: 上一帧圆心，给定时只在其附近搜索。
            radius: 局部搜索半径，配合 last_center 使用。

        Returns:
            (评分, 全局坐标圆心)，无法匹配时返回 None。
        """
        texture, valid = minimap_texture(minimap_rgb)
        if self.map_id == MAP_BLACKWATER:
            texture = _blackwater_texture(minimap_rgb, valid)
        return self.search_with_texture(texture, last_center, radius)

    def search_with_texture(
        self,
        texture: MatLike,
        last_center: tuple[int, int] | None = None,
        radius: int | None = None,
    ) -> tuple[float, tuple[int, int]] | None:
        """使用共用的小地图模板搜索，拒绝零方差窗口和非有限评分。

        Args:
            texture: 已提取的小地图纹理。
            last_center: 上一帧圆心，给定时只在其附近搜索。
            radius: 局部搜索半径。

        Returns:
            (评分, 全局坐标圆心)，无法匹配时返回 None。
        """
        if float(np.abs(texture).sum()) < MINIMAP_MIN_TEXTURE:
            return None
        height, width = texture.shape[:2]
        x1, y1 = 0, 0
        y2, x2 = self._texture.shape[:2]
        if last_center is not None and radius is not None:
            local_x = last_center[0] - self.origin[0] + self._pad
            local_y = last_center[1] - self.origin[1] + self._pad
            x1 = max(0, local_x - width // 2 - radius)
            y1 = max(0, local_y - height // 2 - radius)
            x2 = min(x2, local_x - width // 2 + radius + width)
            y2 = min(y2, local_y - height // 2 + radius + height)
        if x2 - x1 < width or y2 - y1 < height:
            return None

        valid = self._valid_windows(height, width)[y1:y2 - height + 1, x1:x2 - width + 1]
        if not valid.any():
            return None
        response = cv2.matchTemplate(
            self._texture[y1:y2, x1:x2], texture, cv2.TM_CCOEFF_NORMED,
        )
        response[~valid | ~np.isfinite(response)] = -np.inf
        _, score, _, point = cv2.minMaxLoc(response)
        if not np.isfinite(score):
            return None
        center = (
            point[0] + x1 + width // 2 - self._pad + self.origin[0],
            point[1] + y1 + height // 2 - self._pad + self.origin[1],
        )
        # 四周补齐的像素只用于容纳小地图边缘，角色圆心不能落在补齐区。
        if not self.intersects(center, 0):
            return None
        return float(score), center


class MultiMapLocator:
    """未定位时搜全部层，成功后追踪当前层，丢失时逐步放开搜索。

    锁定地图后，所有搜索只在该地图的层里进行。全屏界面挡住小地图时，
    全层搜索会以门槛附近的分数锁到其它地图；一局只在一张地图里，
    出生点确定后锁定，就不会跨地图误锁。
    """

    def __init__(self, locators: list[MapLocator], near_radius: int = NEAR_RADIUS) -> None:
        """
        Args:
            locators: 全部独立层，顺序即搜索顺序。
            near_radius: 追踪时在上一帧圆心附近搜索的半径。

        Raises:
            ValueError: 没有传入任何层。
        """
        if not locators:
            raise ValueError('至少要有一张底版')
        self.locators: list[MapLocator] = locators
        self.near_radius: int = near_radius
        self._current: int | None = None
        self._last_center: tuple[int, int] | None = None
        self._last_hit_time: float = 0.0
        self._map_id: str | None = None
        """锁定的地图；None 表示搜索全部地图。"""

    @property
    def current(self) -> MapLocator | None:
        """当前命中的独立层。"""
        return None if self._current is None else self.locators[self._current]

    @property
    def map_id(self) -> str | None:
        """锁定的地图，未锁定时为 None。"""
        return self._map_id

    def lock_map(self, map_id: str) -> None:
        """之后只在指定地图的层里搜索。

        当前层不属于该地图时清掉追踪状态，下一帧在该地图内重新全层搜索。

        Args:
            map_id: 要锁定的地图标识。

        Raises:
            ValueError: 没有任何层属于该地图。
        """
        if not any(locator.map_id == map_id for locator in self.locators):
            raise ValueError(f'没有属于地图 {map_id} 的分层')
        self._map_id = map_id
        if self._current is not None and self.locators[self._current].map_id != map_id:
            self.reset_tracking()

    def reset_tracking(self) -> None:
        """放弃错误的局部追踪，保留本局选定的地图。"""
        self._current = None
        self._last_center = None
        self._last_hit_time = 0.0

    def locate(
        self,
        minimap_rgb: MatLike,
        preferred_layers: tuple[str, ...] | None = None,
    ) -> tuple[MapLocator, float, tuple[int, int]] | None:
        """比较当前位置附近相交的楼层，丢失满一秒再搜索全部层。

        锁定地图后，“全部层”只含该地图的层。路线执行器给出当前点与上一
        点所在层时，只在这些层中定位：重叠的室内层即使分数略高，也不能
        把同一段路线带离期望层。

        Args:
            minimap_rgb: 小地图 RGB 图。
            preferred_layers: 路线执行器允许的完整分层名；None 表示全部层。

        Returns:
            (命中的层, 评分, 全局坐标圆心)，无法定位时返回 None。
        """
        for texture, valid in _texture_candidates(minimap_rgb):
            result = self._locate_texture(minimap_rgb, preferred_layers, texture, valid)
            if result is not None:
                return result
        return None

    def _locate_texture(self, minimap_rgb, preferred_layers, texture, valid):
        if self._map_id == MAP_BLACKWATER:
            texture = _blackwater_texture(minimap_rgb, valid)
        if float(np.abs(texture).sum()) < MINIMAP_MIN_TEXTURE:
            return None
        margin = min(texture.shape[:2]) // 2
        if preferred_layers:
            indices = [
                index for index, locator in enumerate(self.locators)
                if locator.name in preferred_layers
                and (self._map_id is None or locator.map_id == self._map_id)
            ]
            if not indices:
                return None
            reference = self._last_center
            if reference is not None:
                near = [
                    index for index in indices
                    if self.locators[index].intersects(reference, self.near_radius)
                ]
                best = self._search_explicit(
                    near, texture, reference, self.near_radius,
                    allow_edge=True, margin=margin,
                )
                if best is not None:
                    return self._accept(best[0], (best[1], best[2]))
            # 一次全层搜索同时保留低于门槛的候选，供相邻覆盖层复核。
            raw: list[tuple[int, float, tuple[int, int]]] = []
            for index in indices:
                hit = self.locators[index].search_with_texture(texture, None, None)
                if hit is not None:
                    raw.append((index, hit[0], hit[1]))
            if raw:
                preferred_index, preferred_score, preferred_center = max(
                    raw, key=lambda item: item[1],
                )
                if preferred_score >= ACCEPT_SCORE:
                    return self._accept(preferred_index, (preferred_score, preferred_center))
                # 仓库室内等覆盖层可能遮住底图纹理，仅借用其圆心，保持期望层身份。
                others = [
                    index for index, locator in enumerate(self.locators)
                    if index not in indices
                    and (self._map_id is None or locator.map_id == self._map_id)
                ]
                overlap = self._search_explicit(
                    others, texture, preferred_center, OVERLAP_ACCEPT_RADIUS,
                )
                if overlap is not None:
                    return self._accept(
                        preferred_index, (overlap[1], overlap[2]),
                    )
            return None
        current = self._current
        reference = self._last_center
        if current is not None and reference is not None:
            # 当前层仍能稳定命中时不得被重叠层的微弱高分带走：仓库室内外两层
            # 仅差 0.01 分，切错层后路线执行器会把它当作层不匹配而持续丢定位。
            layer = self.locators[current]
            hit = layer.search_with_texture(texture, reference, self.near_radius)
            if hit is not None:
                threshold = ACCEPT_SCORE
                if (hit[0] < threshold and hit[0] >= EDGE_ACCEPT_SCORE
                        and isinstance(layer, MapLocator)
                        and layer.near_boundary(hit[1], margin)):
                    threshold = EDGE_ACCEPT_SCORE
                if hit[0] >= threshold:
                    return self._accept(current, hit)
            if time.monotonic() - self._last_hit_time < LONG_MISS_SECONDS:
                indices = [
                    index for index, locator in enumerate(self.locators)
                    if index != current and locator.map_id == layer.map_id
                    and locator.intersects(reference, self.near_radius)
                ]
                best = self._search(indices, texture, reference, self.near_radius)
                return None if best is None else self._accept(best[0], (best[1], best[2]))

        indices = [
            index for index, locator in enumerate(self.locators)
            if self._map_id is None or locator.map_id == self._map_id
        ]
        if self._map_id is None and any(self.locators[i].map_id == MAP_BLACKWATER for i in indices):
            # 未锁图的录制/定位，分开匹配两种地图纹理。
            ordinary = [i for i in indices if self.locators[i].map_id != MAP_BLACKWATER]
            black = [i for i in indices if self.locators[i].map_id == MAP_BLACKWATER]
            candidates = (self._search(ordinary, texture, None, None),
                          self._search(black, _blackwater_texture(minimap_rgb, valid), None, None))
            best = max((hit for hit in candidates if hit), key=lambda hit: hit[1], default=None)
        else:
            best = self._search(indices, texture, None, None)
        return None if best is None else self._accept(best[0], (best[1], best[2]))

    def locate_at(
        self,
        minimap_rgb: MatLike,
        anchors: Sequence[tuple[str, tuple[int, int], int]],
    ) -> tuple[MapLocator, float, tuple[int, int]] | None:
        """只在给定分块的给定位置附近搜索，取最高分，命中后从该分块继续追踪。

        出生点识别用它：出生点只会在登记位置附近，在这些位置之间比较比全层搜索可靠。
        黑水基地各分块的墙线相似，全层搜索的最高分可能落到别的分块。
        未加载的分块和锁定地图以外的分块会被跳过。

        Args:
            minimap_rgb: 小地图 RGB 图。
            anchors: (完整分层名, 全局坐标, 搜索半径) 列表。

        Returns:
            (命中的层, 评分, 全局坐标圆心)；没有候选达到 ``ACCEPT_SCORE`` 时返回 None。
        """
        for texture, valid in _texture_candidates(minimap_rgb):
            result = self._locate_at_texture(minimap_rgb, anchors, texture, valid)
            if result is not None:
                return result
        return None

    def _locate_at_texture(self, minimap_rgb, anchors, texture, valid):
        if float(np.abs(texture).sum()) < MINIMAP_MIN_TEXTURE:
            return None
        indices = {locator.name: index for index, locator in enumerate(self.locators)}
        textures: dict[bool, MatLike] = {False: texture}
        best: tuple[int, float, tuple[int, int]] | None = None
        for name, center, radius in anchors:
            index = indices.get(name)
            if index is None:
                continue
            layer = self.locators[index]
            if self._map_id is not None and layer.map_id != self._map_id:
                continue
            blackwater = layer.map_id == MAP_BLACKWATER
            if blackwater and True not in textures:
                textures[True] = _blackwater_texture(minimap_rgb, valid)
            hit = layer.search_with_texture(textures[blackwater], center, radius)
            if hit is None or hit[0] < ACCEPT_SCORE:
                continue
            if best is None or hit[0] > best[1]:
                best = (index, hit[0], hit[1])
        return None if best is None else self._accept(best[0], (best[1], best[2]))

    def _search(
        self,
        indices: list[int],
        texture: MatLike,
        reference: tuple[int, int] | None,
        radius: int | None,
    ) -> tuple[int, float, tuple[int, int]] | None:
        """比较本帧有效候选，不用历史最高分阻挡换层。"""
        best: tuple[int, float, tuple[int, int]] | None = None
        for index in indices:
            hit = self.locators[index].search_with_texture(texture, reference, radius)
            threshold = ACCEPT_SCORE if index == self._current else CROSS_MAP_SCORE
            if hit is None or hit[0] < threshold:
                continue
            if best is None or hit[0] > best[1]:
                best = (index, hit[0], hit[1])
        return best

    def _search_explicit(
        self, indices: list[int], texture: MatLike,
        reference: tuple[int, int] | None, radius: int | None,
        *, allow_edge: bool = False, margin: int = 0,
    ) -> tuple[int, float, tuple[int, int]] | None:
        """在路线明确允许的层中取最高分，不再套用跨层切换门槛。"""
        best: tuple[int, float, tuple[int, int]] | None = None
        for index in indices:
            locator = self.locators[index]
            hit = locator.search_with_texture(texture, reference, radius)
            if hit is not None and hit[0] < ACCEPT_SCORE:
                if not (
                    allow_edge and hit[0] >= EDGE_ACCEPT_SCORE
                    and isinstance(locator, MapLocator)
                    and locator.near_boundary(hit[1], margin)
                ):
                    hit = None
            if hit is None:
                continue
            if best is None or hit[0] > best[1]:
                best = (index, hit[0], hit[1])
        return best

    def _accept(
        self, index: int, hit: tuple[float, tuple[int, int]],
    ) -> tuple[MapLocator, float, tuple[int, int]]:
        self._current = index
        self._last_center = hit[1]
        self._last_hit_time = time.monotonic()
        return self.locators[index], hit[0], hit[1]


def default_layer_dir() -> Path:
    """返回自带的分层底图目录。

    Returns:
        含 ``layers.json`` 与各层图片的目录路径。
    """
    return RESOURCE_ROOT / 'assets' / 'game_data' / 'map_locator'


def load_map_locators(map_dir: Path | None = None, *, map_id: str | None = None) -> list[MapLocator]:
    """按独立层清单加载图像及其在所属地图上的偏移。

    Args:
        map_dir: 分层底图目录，缺省用主仓资源目录。

    Returns:
        按清单顺序排列的层列表。
    """
    directory = default_layer_dir() if map_dir is None else map_dir
    data = json.loads((directory / 'layers.json').read_text(encoding='utf-8'))
    return [
        MapLocator(
            name=f"{layer['map_id']}/{layer['name']}",
            image_path=directory / layer['image'],
            origin=tuple(layer['origin']),
            map_id=layer['map_id'],
        )
        for layer in data['layers'] if map_id is None or layer['map_id'] == map_id
    ]
