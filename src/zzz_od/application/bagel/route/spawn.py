# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/route/spawn.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果出生点匹配：用一次定位结果在出生点清单中找唯一命中。

只做纯计算，不截图、不读写配置。连续几帧才算确认、最多观察多久，由调用方决定。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .route_model import BagelSpawnPoint

SPAWN_HIT: str = 'hit'
"""定位落在唯一一个出生点的识别半径内。"""

SPAWN_MISS: str = 'miss'
"""定位不在任何出生点的识别半径内。"""

SPAWN_AMBIGUOUS: str = 'ambiguous'
"""定位同时落在多个出生点的识别半径内，不能任取一个。"""


@dataclass(frozen=True)
class BagelSpawnMatch:
    """一次匹配的结果。"""

    kind: str
    """``SPAWN_HIT`` / ``SPAWN_MISS`` / ``SPAWN_AMBIGUOUS``。"""
    spawn: BagelSpawnPoint | None = None
    """唯一命中的出生点；其余情况为 None。"""
    candidates: tuple[str, ...] = ()
    """半径内全部出生点的标识，歧义时用于日志。"""

    def same_as(self, other: BagelSpawnMatch | None) -> bool:
        """两次匹配结论是否相同：类型相同，命中时出生点也相同。"""
        if other is None or other.kind != self.kind:
            return False
        if self.kind == SPAWN_HIT:
            return self.spawn is not None and other.spawn is not None \
                and self.spawn.spawn_id == other.spawn.spawn_id
        return True

    def describe(self) -> str:
        """日志用的结论文字。"""
        if self.kind == SPAWN_HIT and self.spawn is not None:
            return f'出生点 {self.spawn.name}'
        if self.kind == SPAWN_AMBIGUOUS:
            return f'多个出生点同时命中：{"、".join(self.candidates)}'
        return '不在任何已登记出生点范围内'


def fresh_spawn_frame(stamp: float, previous: float | None) -> bool:
    return (type(stamp) in (int, float) and isfinite(stamp) and stamp > 0
            and (previous is None or stamp > previous))


def match_spawn(
    spawns: list[BagelSpawnPoint], layer: str, position: tuple[float, float],
) -> BagelSpawnMatch:
    """在当前完整分层的全部出生点中匹配当前位置。

    不同楼层共享全局坐标。只比较地图名可能把楼上识别成楼下的出生点。
    同层不能先排除没有开启路线的出生点，避免把无路线的出生点误判成另一个。

    Args:
        spawns: 全部已登记出生点。
        layer: 当前定位的完整分层名。
        position: 当前全局坐标。

    Returns:
        匹配结论。
    """
    hits = [
        spawn for spawn in spawns
        if spawn.layer == layer and spawn.distance_to(*position) <= spawn.radius
    ]
    if not hits:
        return BagelSpawnMatch(SPAWN_MISS)
    if len(hits) > 1:
        return BagelSpawnMatch(
            SPAWN_AMBIGUOUS, candidates=tuple(spawn.name for spawn in hits),
        )
    return BagelSpawnMatch(SPAWN_HIT, spawn=hits[0], candidates=(hits[0].name,))
