"""只读分析一张贝果画面。不持有游戏控制器或运行中路线的定位状态。"""
from functools import lru_cache

from zzz_od.application.bagel.defs import MAPS
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, crop_minimap, load_map_locators
from zzz_od.application.bagel.vision.minimap_angle import analyze
from zzz_od.application.bagel.vision.track_path import tracking_path


@lru_cache(maxsize=1)
def _layers(map_id):
    return load_map_locators(map_id=map_id)


def inspect_map(context, screen, source_size, map_id, hud):
    if map_id not in MAPS:
        raise ValueError('未知贝果地图')
    result = dict(map=map_id, hud=hud, layer=None, position=None, score=None, heading=None, dots=[])
    if not hud:
        return result
    area = context.screen_loader.get_area('贝果-局内', '定位小地图')
    if area is None:
        raise ValueError('缺少贝果定位小地图区域')
    minimap = crop_minimap(context, screen, area.pc_rect, source_size=source_size)
    locator = MultiMapLocator(_layers(map_id))
    locator.lock_map(map_id)
    hit = locator.locate(minimap)
    if hit is not None:
        layer, score, center = hit
        result.update(layer=layer.name, score=round(float(score), 4), position=list(map(int, center)))
    angle = analyze(minimap)[2]
    result['heading'] = round(float(angle), 1) if angle is not None else None
    result['dots'] = [list(p) for p in tracking_path(minimap)[0]]
    return result
