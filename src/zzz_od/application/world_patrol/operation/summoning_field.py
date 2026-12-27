"""颂礼赞者的区域状态在远离敌人时仍可保留，此时小地图向右偏移。"""
import numpy as np

from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper
from zzz_od.auto_battle.battle_presence import (
    find_enemy_direction_arrow, find_world_health_bar, has_target_reticle,
)

_Y, _X = np.ogrid[-27:31, -26:27]
_DIST2 = _Y * _Y + _X * _X
_RING = (_DIST2 >= 13 ** 2) & (_DIST2 < 20 ** 2)
_CENTER = _DIST2 <= 9 ** 2

class _FieldMap(MiniMapWrapper):
    @property
    def road_mask(self):
        return self.striped_road_mask


def summoning_field_map(screen) -> MiniMapWrapper | None:
    """只接收完整的双条和黑色圆心白色光环。实际接敌时仍交给战斗。"""
    if not isinstance(screen, np.ndarray) or screen.shape != (1080, 1920, 3):
        return None
    end = screen[54:64, 1680:1700]
    if np.mean((end[:, :, 1] > 180) & (end[:, :, 2] < 150)) < .85:
        return None
    red = screen[69:79, 1150:1610]
    if np.mean((red[:, :, 0] > 120) & (red[:, :, 1] < 95)) < .90:
        return None
    badge = screen[50:108, 1744:1797]
    if (np.mean(badge[_CENTER].max(axis=1) < 100) < .65
            or np.mean(badge[_RING].min(axis=1) > 160) < .55):
        return None
    # 召唤区内的箭头轮廓受背景红光影响，实测最小面积 234，周长及居中要求不变。
    mini = _FieldMap(screen[201:411, 1616:1826], player_min_area=230)
    if not mini.play_mask_found:
        return None
    if has_target_reticle(screen) or find_enemy_direction_arrow(screen) or find_world_health_bar(screen):
        return None
    return mini
