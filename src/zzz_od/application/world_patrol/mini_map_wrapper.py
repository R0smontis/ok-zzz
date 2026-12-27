# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/world_patrol/mini_map_wrapper.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from functools import cached_property

import cv2
import numpy as np
from cv2.typing import MatLike

from onedragon.utils import mini_map_angle_utils

TOTAL_VIEW_ANGLE: int = 105  # 光映广场 - 喵吉长官 往南走有大块空地 在这里截图多个取的平均值
RADIUS_RANGE: tuple[float, float] = (0.2, 0.4)  # 计算视野角度时使用的半价范围

_DEGREES = np.arange(360)
_DIRECTIONS = np.exp(1j * np.deg2rad(_DEGREES))
_RADII = np.arange(21, 34)[:, None]
_RING_X = np.rint(104.5 + _RADII * _DIRECTIONS.real).astype(int)
_RING_Y = np.rint(104.5 - _RADII * _DIRECTIONS.imag).astype(int)

# 道路斜纹沿横轴每 8 像素重复。两相位响应的幅值与画面平移无关。
_STRIPE_COS, _STRIPE_SIN = (cv2.getGaborKernel((9, 9), 3., -np.pi / 4, 8 / np.sqrt(2), 1.,
                                 psi=phase, ktype=cv2.CV_32F) for phase in (0, np.pi / 2))
_STRIPE_WEIGHT = np.hypot(_STRIPE_COS, _STRIPE_SIN).sum()
_STRIPE_COS /= _STRIPE_WEIGHT
_STRIPE_SIN /= _STRIPE_WEIGHT


def _dominant_view_sector(rgb: MatLike) -> float | None:
    """从标准 210 像素小地图的多圈采样中找连续的金色视野扇区。"""
    if rgb.shape[:2] != (210, 210):
        return None
    # 中央制造区宝箱、追踪虚线、红色警戒底纹都会干扰原有的单通道阈值。
    ring = cv2.cvtColor(rgb[_RING_Y, _RING_X], cv2.COLOR_RGB2HSV)
    yellow = cv2.inRange(ring, (13, 45, 72), (34, 236, 255))
    profile = (yellow > 0).mean(axis=0)
    # 按约 108 度宽度定位扇区，边缘留出 6 度计算方向。按圆周平均处理 0/360 接缝。
    integral = np.pad(profile, 54, mode='wrap').cumsum()
    scores = integral[108:] - integral[:-108]
    center = int(np.argmax(scores))
    peak = scores[center]
    if peak < 75 or profile.sum() - peak > 50:
        return None
    inside = np.abs((_DEGREES - center + 180) % 360 - 180) <= 60
    return float(np.angle((profile * inside) @ _DIRECTIONS, deg=True) % 360)


class MiniMapWrapper:

    def __init__(self, rgb: MatLike, *, player_min_area: int = 240):
        self.rgb: MatLike = rgb
        self._player_min_area = player_min_area
        self.kernel = np.ones((3, 3), np.uint8)

    @cached_property
    def _yuv_and_channels(self) -> tuple[MatLike, list[MatLike]]:
        yuv = cv2.cvtColor(self.rgb, cv2.COLOR_RGB2YUV)
        channels = cv2.split(yuv)
        return yuv, list(channels)

    @cached_property
    def yuv(self) -> MatLike:
        return self._yuv_and_channels[0]

    @cached_property
    def yuv_y(self) -> MatLike:
        return self._yuv_and_channels[1][0]

    @cached_property
    def yuv_u(self) -> MatLike:
        return self._yuv_and_channels[1][1]

    @cached_property
    def yuv_v(self) -> MatLike:
        return self._yuv_and_channels[1][2]

    @cached_property
    def _hsv_and_channels(self) -> tuple[MatLike, list[MatLike]]:
        hsv = cv2.cvtColor(self.rgb, cv2.COLOR_RGB2HSV)
        channels = cv2.split(hsv)
        return hsv, list(channels)

    @cached_property
    def hsv(self) -> MatLike:
        return self._hsv_and_channels[0]

    @cached_property
    def hsv_h(self) -> MatLike:
        return self._hsv_and_channels[1][0]

    @cached_property
    def hsv_s(self) -> MatLike:
        return self._hsv_and_channels[1][1]

    @cached_property
    def hsv_v(self) -> MatLike:
        return self._hsv_and_channels[1][2]

    @cached_property
    def view_mask(self) -> MatLike:
        """视野区域的扇形"""
        u = self.yuv_u
        v = self.yuv_v
        u_mask = cv2.inRange(u, np.array([100]), np.array([110]))
        v_mask = cv2.inRange(v, np.array([140]), np.array([150]))
        view_mask = cv2.bitwise_or(u_mask, v_mask)
        # 填充白色区域内部的小黑洞，让扇形区域变得更加完整和连通。可以想象成它会“关闭”物体上的小裂缝。
        view_mask = cv2.morphologyEx(view_mask, cv2.MORPH_CLOSE, self.kernel)
        # 移除背景中的孤立白点（噪声），让背景更干净。可以想象成它会“开启”物体之间的狭窄连接，抹去小杂物。
        view_mask = cv2.morphologyEx(view_mask, cv2.MORPH_OPEN, self.kernel)
        # 让扇形区域的边缘从锐利的黑白分界线，变成一个平滑过渡的灰色地带。
        return cv2.GaussianBlur(view_mask, (3, 3), 0)

    @cached_property
    def view_angle(self) -> float | None:
        """视野朝向 正右=0 逆时针=加"""
        sector = _dominant_view_sector(self.rgb)
        if sector is not None:
            return sector
        return mini_map_angle_utils.calculate(view_mask = self.view_mask, view_angle=TOTAL_VIEW_ANGLE, radius_range=RADIUS_RANGE)[0]

    @cached_property
    def road_mask(self) -> MatLike:
        """道路部分 中间正方形区域"""
        # 半透明道路在蓝色建筑上实测约 RGB(36, 40, 43)，保留轻微色偏。
        return self._make_road_mask(48, 9)

    @cached_property
    def striped_road_mask(self) -> MatLike:
        """暗色背景与路面同色时，按斜纹区分，抑制图标和外圈亮边。"""
        gray = self.yuv_y.astype(np.float32)
        detail = np.clip(gray - cv2.blur(gray, (9, 9)), -6, 6)
        a = cv2.filter2D(detail, -1, _STRIPE_COS)
        b = cv2.filter2D(detail, -1, _STRIPE_SIN)
        mask = self.circle_mask.copy()
        mask[a * a + b * b <= .95] = 0
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        mask = cv2.bitwise_or(mask, self.player_mask)
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

    @cached_property
    def tinted_road_mask(self) -> MatLike:
        """半透明路面透出彩色场景时，仅供已丢失定位的局部复核。"""
        return self._make_road_mask(63, 20)

    def _make_road_mask(self, max_channel: int, max_spread: int) -> MatLike:
        rgb_max = np.max(self.rgb, axis=2)
        spread = rgb_max - np.min(self.rgb, axis=2)
        road_mask = self.circle_mask.copy()
        road_mask[(rgb_max > max_channel) | (spread > max_spread)] = 0

        road_mask = cv2.bitwise_or(road_mask, self.player_mask)
        # 填充白色区域内部的小黑洞，让扇形区域变得更加完整和连通。可以想象成它会“关闭”物体上的小裂缝。
        road_mask = cv2.morphologyEx(road_mask, cv2.MORPH_CLOSE, self.kernel)
        # 移除背景中的孤立白点（噪声），让背景更干净。可以想象成它会“开启”物体之间的狭窄连接，抹去小杂物。
        road_mask = cv2.morphologyEx(road_mask, cv2.MORPH_OPEN, self.kernel)
        return road_mask

    @cached_property
    def player_mask(self) -> MatLike:
        # 步骤1: HSV 颜色范围过滤
        # 根据docstring中的 hsv_color 和 hsv_diff 计算上下限
        # H: 24 ± 10 => [14, 34]
        # S: 180 ± 90 => [90, 270] -> 裁剪到OpenCV范围 [90, 255]
        # V: 255 ± 80 => [175, 335] -> 裁剪到OpenCV范围 [175, 255]
        lower_bound = np.array([14, 90, 175])
        upper_bound = np.array([34, 255, 255])
        hsv_mask = cv2.inRange(self.hsv, lower_bound, upper_bound)

        # 步骤2: 查找轮廓
        # RETR_EXTERNAL: 只检测最外层的轮廓
        # CHAIN_APPROX_SIMPLE: 压缩水平、垂直和对角线段，只保留其端点
        contours, _ = cv2.findContours(hsv_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # 步骤3-5: 过滤轮廓
        filtered_contours = []
        for contour in contours:
            # 按周长过滤
            perimeter = cv2.arcLength(contour, True)
            if not (60 <= perimeter <= 70):
                continue

            # 按面积过滤
            area = cv2.contourArea(contour)
            if not (self._player_min_area <= area <= 300):
                continue

            # 如果所有检查都通过，则认为是目标轮廓
            filtered_contours.append(contour)

        # 步骤6: 创建最终掩码
        # 创建一个与原图同样大小的黑色背景
        h, w = self.rgb.shape[:2]
        final_mask = np.zeros((h, w), dtype=np.uint8)

        # 如果找到了符合条件的轮廓，就将其填充为白色
        if filtered_contours:
            # 将所有找到的轮廓画到掩码上（通常只会找到一个）
            cv2.drawContours(final_mask, filtered_contours, -1, 255, thickness=cv2.FILLED)

        return final_mask

    @cached_property
    def play_mask_found(self) -> bool:
        """
        Returns:
            bool: 是否能找到玩家的指标
        """
        # 战斗时手柄小地图整体右移约 80 px，原裁剪仍包含完整人物箭头。
        # 只接受穿过裁剪中心的箭头，避免把战斗中的偏移地图用于路面定位。
        mask = self.player_mask
        y, x = mask.shape[0] // 2, mask.shape[1] // 2
        return cv2.countNonZero(mask[max(0, y - 10):y + 10, max(0, x - 10):x + 10]) > 50

    @cached_property
    def circle_mask(self) -> MatLike:
        """
        Returns:
            MatLike: 圆形的掩码图
        """
        r = self.rgb.shape[0] // 2
        circle_mask: MatLike = np.zeros((self.rgb.shape[0], self.rgb.shape[1]), dtype=np.uint8)
        cv2.circle(circle_mask, [r, r], r - 7, [255], -1)
        cv2.circle(circle_mask, [207, 189], 50, [0], -1)
        return circle_mask
