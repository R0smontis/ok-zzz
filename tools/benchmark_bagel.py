"""本机离线对照，使用插件 v1.2.1 发布仓库内的实机小地图。"""
import argparse
from pathlib import Path
import platform
from statistics import median, quantiles
import sys
from time import perf_counter_ns, process_time_ns

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]

from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, load_map_locators


def load_once(area):
    start = perf_counter_ns()
    layers = load_map_locators(map_id=area)
    elapsed = (perf_counter_ns() - start) / 1e6
    size = sum(layer._texture.nbytes for layer in layers) / 1024 ** 2
    return len(layers), size, elapsed


def bench_load(loops):
    """预热后轮换顺序，只统计初始化产生的地图纹理，不计其他进程内存。"""
    from zzz_od.application.bagel.defs import MAPS
    results = {area: [] for area in (None, *MAPS)}
    for i in range(loops + 1):
        for area in (list(results) if i % 2 else list(reversed(results))):
            count, size, elapsed = load_once(area)
            if i:
                results[area].append(elapsed)
            if i == loops:
                print(area or 'all', count, f'texture={size:.2f}MiB median={median(results[area]):.2f}ms')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--loops', type=int, default=10)
    parser.add_argument('--load-only', action='store_true')
    options = parser.parse_args()
    loops = options.loops
    if loops < 1:
        parser.error('--loops 必须至少为 1')
    if options.load_only:
        return bench_load(loops)
    captures = ROOT / 'tests/fixtures/bagel/spawns'
    spawns = BagelRouteStore(None, data_dir=captures).load_spawns()
    layers = load_map_locators()
    frames = []
    for file in sorted(captures.glob('*.webp')):
        name = file.stem.removesuffix('_live')
        expected = next(s for s in spawns if s.spawn_id == name)
        screen = np.asarray(Image.open(file).convert('RGB'))
        if screen.shape[:2] == (1080, 1920):
            screen = screen[206:407, 1533:1734]
        frames.append((screen, expected))
    if not frames:
        raise RuntimeError('缺少出生点样本')
    print(platform.platform(), platform.python_version(), cv2.__version__, cv2.getNumThreads())
    for scope in ('single', 'rally'):
        jobs = []
        for screen, expected in frames:
            locator = MultiMapLocator(layers)
            if scope == 'single':
                locator.lock_map(expected.map_id)
            anchors = [(s.layer, (round(s.x), round(s.y)), min(round(s.radius), 16))
                       for s in spawns if s.appears_in('高危', rally=scope == 'rally')]
            jobs.append((locator, screen, expected, anchors))
        results = {'full': [], 'anchors': []}
        for i in range(loops + 1):
            for locator, screen, expected, anchors in jobs:
                for mode in (list(results) if i % 2 else list(reversed(results))):
                    locator.reset_tracking()
                    start = perf_counter_ns()
                    cpu = process_time_ns()
                    hit = locator.locate(screen) if mode == 'full' else locator.locate_at(screen, anchors)
                    duration, cpu_ms = (perf_counter_ns() - start) / 1e6, (process_time_ns() - cpu) / 1e6
                    correct = hit is not None and hit[0].name == expected.layer and expected.distance_to(*hit[2]) <= 16
                    if i:
                        results[mode].append((duration, cpu_ms, correct))
                    elif not correct:
                        print(scope, mode, 'miss', expected.spawn_id, (hit[0].name, hit[2]) if hit else None)
        for mode, samples in results.items():
            elapsed, cpu, hits = zip(*samples)
            print(scope, mode, f'median={median(elapsed):.2f}ms p95={quantiles(elapsed, n=20)[18]:.2f}ms '
                  f'cpu={sum(cpu)/len(samples):.2f}ms hit={sum(hits)}/{len(hits)}')


if __name__ == '__main__':
    main()
