# -*- coding: utf-8 -*-
"""锚点清场后的短步复位，沿已走过的末段移动，不重跑路线或操作交互物。"""
from __future__ import annotations

from collections.abc import Callable
from math import dist, isfinite
from typing import TYPE_CHECKING

from onedragon.utils import cal_utils

from ..defs import pad_driven
from ..vision.map_locator import MultiMapLocator, crop_minimap
from ..vision.minimap_angle import analyze
from ..vision.timer import read_remaining_seconds
from .input_worker import STEP_REST_SECONDS, BagelInputWorker
from .route_model import BEACON, EXTRACT, map_id_of
from .route_walker import (
    ARRIVE_RADIUS, BEACON_SLOW_RADIUS, WALK_TURN_ANGLE, BagelRouteWalker, _closest_on_segment,
)
from .tuning import tuning_for

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext
    from ..vision.map_locator import MapLocator
    from ..vision.timer import ExtractionBudget
    from .route_model import BagelRoute, BagelRoutePoint


class AnchorReturn:
    """只在确认过清场、锚点提示丢失的局内帧调用；用完即关闭。"""

    def __init__(self, start: BagelRoutePoint, end: BagelRoutePoint, layers: list[MapLocator]):
        self.start, self.end = start, end
        self.locator = MultiMapLocator(layers)
        self.locator.lock_map(map_id_of(end.layer))
        self.worker: BagelInputWorker | None = None
        self._last_position: tuple[int, int] | None = None
        self._best_distance = float('inf')
        self._steps_without_progress = 0
        self._started_at: float | None = None

    @classmethod
    def from_route(cls, route: BagelRoute | None, layers: list[MapLocator] | None) -> AnchorReturn | None:
        if route is None or len(route.points) < 2 or not layers:
            return None
        start, end = route.points[-2:]
        if (start.kind != BEACON or end.kind != EXTRACT or start.layer != end.layer
                or not any(layer.name == end.layer for layer in layers)
                or not all(map(isfinite, (start.x, start.y, end.x, end.y)))):
            return None
        return cls(start, end, layers)

    def close(self) -> None:
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.shutdown()

    def _locate(self, ctx: ZContext, screen: MatLike):
        area = ctx.screen_loader.get_area('贝果-局内', '定位小地图')
        if area is None:
            return None
        minimap = crop_minimap(ctx, screen, area.pc_rect)
        if minimap is None or not minimap.size:
            return None
        # 重新搜索整张地图，拒绝其它楼层。仅在末点附近搜索会把相似墙线误判为原层。
        hit = self.locator.locate(minimap)
        if hit is None or hit[0].name != self.end.layer:
            return None
        pos = hit[2]
        distance = dist(pos, (self.end.x, self.end.y))
        foot = _closest_on_segment(self.start, self.end, pos)
        if not isfinite(distance) or distance > BEACON_SLOW_RADIUS or dist(pos, foot) > ARRIVE_RADIUS:
            return None
        return pos, distance, minimap

    def advance(
        self, ctx: ZContext, screen: MatLike, stamp: float, budget: ExtractionBudget,
        allowed: Callable[[], bool],
    ) -> str:
        if self._started_at is None:
            self._started_at = stamp
        if stamp - self._started_at >= 8:
            return '战后复位超时'
        remaining = read_remaining_seconds(ctx, screen)
        if remaining is None or remaining <= budget.threshold or budget.decision(stamp, 0) == 'exit':
            return '战后撤离时间不足或不明'
        worker = self.worker
        if worker is not None:
            released = worker.forward_released_at
            if released is None or stamp <= released + STEP_REST_SECONDS:
                return '复位中'
        located = self._locate(ctx, screen)
        if located is None:
            return '战后无法核实撤离末段'
        pos, distance, minimap = located
        if distance <= ARRIVE_RADIUS:
            return '已回到末点'
        previous, self._last_position = self._last_position, pos
        if previous is None or dist(previous, pos) > 2:
            if worker is not None:
                worker.submit_turn(None)
            return '复位中'
        if distance < self._best_distance:
            self._best_distance = distance
            self._steps_without_progress = 0
        if self._steps_without_progress >= 3:
            return '战后复位受阻'
        angle = analyze(minimap)[2]
        if angle is None or not isfinite(angle) or not allowed():
            return '战后复位方向或输入状态不明'
        target = BagelRouteWalker._target_angle(pos, self.end)
        tuning = tuning_for(ctx)
        if worker is None:
            self.worker = worker = BagelInputWorker(ctx)
        # 暂停回调会关闭并清空 worker。旧帧只能使用这次启动的线程。
        if not allowed() or self.worker is not worker:
            self.close()
            return '战后复位已中断'
        if abs(cal_utils.angle_delta(angle % 360, target)) > WALK_TURN_ANGLE:
            if pad_driven(ctx):
                worker.submit_turn(target, deadband=tuning.turn_deadband, observation=(stamp, angle))
            else:
                worker.submit_turn(target, deadband=tuning.turn_deadband)
        else:
            worker.submit_turn(None)
            if not allowed() or self.worker is not worker:
                self.close()
                return '战后复位已中断'
            if worker.step_forward(tuning.small_step_press):
                self._steps_without_progress += 1
                self._last_position = None
        return '复位中'
