"""离线对照 DirectML 动态 OCR 与两个固定尺寸的文字检测会话，不启动游戏或发送输入。"""
import argparse
from pathlib import Path
import sys
from time import perf_counter, process_time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]

from src.runtime.performance_policy import configure_native_threads

configure_native_threads()
import cv2
import numpy as np
import onnxruntime as ort
import psutil

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
from onedragon.base.matcher.template_matcher import TemplateMatcher
from onedragon.base.screen.screen_loader import ScreenContext
from onedragon.base.screen.template_loader import TemplateLoader
from onedragon.utils import gpu_executor, os_utils
from src.navigation.bagel import _RESULT_TITLE, result_title
from src.navigation.popups import update_message_visible
from src.runtime.frame_geometry import normalize_bgr
from src.runtime.gpu_ocr import GpuPaddleOcr, RESULT_SHAPE, UPDATE_SHAPE, application_ocr
from src.runtime.inference import directml_adapter
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.battle_presence import detect_battle_presence
from zzz_od.operation.enter_game.game_startup import at_title_screen
from zzz_od.yolo.flash_classifier import FlashClassifier

DML = 'DmlExecutionProvider'


def frame(path):
    return normalize_bgr(cv2.imdecode(np.fromfile(ROOT / 'tests/fixtures' / path, np.uint8), cv2.IMREAD_COLOR))


def verify_ocr(lib, dynamic, screens):
    """每个裁剪区独立跑两次完整 OCR，逐元素对照检测热图和最终识别结果。"""
    rects = (screens.get_area('打开游戏', '游戏数据更新提示').rect, _RESULT_TITLE)
    detector = lib.text_detector
    original = detector.run
    counts = dict.fromkeys((UPDATE_SHAPE, RESULT_SHAPE), 0)
    before = detector.session.fixed_hits.copy()
    lines = 0
    maps = []

    def capture(names, input_feed):
        outputs = dynamic(names, input_feed)
        maps.append([array.copy() for array in outputs])
        return outputs

    def compare(names, input_feed):
        shape = next(iter(input_feed.values())).shape
        candidate = original(names, input_feed)
        for a, b in zip(maps.pop(), candidate, strict=True):
            np.testing.assert_array_equal(a, b, strict=True, err_msg=f'{path.name} {shape}')
        counts[shape] += 1
        return candidate

    try:
        for path in sorted((ROOT / 'tests/fixtures').rglob('*')):
            if path.suffix.lower() not in ('.png', '.jpg', '.webp'):
                continue
            bgr = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            h, w = bgr.shape[:2]
            if h < 540 or not 1.55 <= w / h <= 1.85:
                continue
            rgb = normalize_bgr(bgr)
            for rect in rects:
                crop = cv2.cvtColor(rgb[rect.y1:rect.y2, rect.x1:rect.x2], cv2.COLOR_RGB2BGR)
                detector.run = capture
                expected = lib.ocr(crop.copy())
                detector.run = compare
                actual = lib.ocr(crop)
                if maps or actual != expected:
                    raise RuntimeError(f'{path.name} {rect} 检测框、文字或置信度不一致')
                lines += len(actual[0])
    finally:
        detector.run = original
    if not all(n and detector.session.fixed_hits.get(s, 0) - before.get(s, 0) == n for s, n in counts.items()):
        raise RuntimeError('样本未覆盖两个检测尺寸')
    print('逐元素一致的检测热图', counts, '框、文字和置信度一致的识别行数', lines)


def measure_flash(detector, dynamic, job, loops):
    """在同一 GPU 队列先提交一次真实结算检测，立即发起闪光分类，计时含分类预处理。"""
    name = 'yolov8n-640-flash-20250921'
    if not (ROOT / 'assets/models/flash_classifier' / name / 'model.onnx').is_file():
        raise RuntimeError('需要本地闪光分类模型')
    model = FlashClassifier(model_download_url='', model_name=name, backup_model_name=name,
                            gpu=True, keep_result_seconds=0)
    images = [frame(f'combat_recording/{color}_warning.png') for color in ('red', 'yellow')]
    baseline = [model.run(image) for image in images]
    if any(pred.class_idx != i or pred.confidence < .9 for i, pred in enumerate(baseline, 1)):
        raise RuntimeError('预警分类基线不符')
    fixed = detector.run
    inputs = []

    def capture(names, input_feed):
        if next(iter(input_feed.values())).shape == RESULT_SHAPE:
            inputs.append((names, input_feed))
        return fixed(names, input_feed)

    detector.run = capture
    try:
        job()
    finally:
        detector.run = fixed
    args, = inputs
    samples = {'idle': [], 'dynamic': [], 'fixed': []}
    for i in range(loops + 2):
        for mode in (samples if i % 2 else reversed(samples)):
            pending = None
            if mode != 'idle':
                pending = gpu_executor.submit(dynamic if mode == 'dynamic' else fixed, *args)
            start = perf_counter()
            pred = model.run(images[i % 2])
            elapsed = (perf_counter() - start) * 1000
            if pending is not None:
                pending.result()
            expected = baseline[i % 2]
            if (pred.class_idx, pred.confidence) != (expected.class_idx, expected.confidence):
                raise RuntimeError('预警类别或置信度不一致')
            if i >= 2:
                samples[mode].append(elapsed)
    if DML not in model.session.get_providers():
        raise RuntimeError('预警分类已回退')
    for mode, elapsed in samples.items():
        p50, p95 = np.percentile(elapsed, [50, 95])
        print(f'flash            {mode:7} p50={p50:.2f} p95={p95:.2f} ms')


def verify_switches(lib, jobs, expected, cycles):
    """每次切换先运行原动态检测，捕获过早析构其他 DML 会话导致的故障。"""
    session = lib.text_detector.session
    graphs = {key: id(s) for key, s in session._graphs.items()}
    elapsed = []
    for i in range(cycles):
        if jobs['title']() != expected['title'] or session._fixed:
            raise RuntimeError('动态检测未恢复')
        app_id = 'bagel' if i % 2 else 'one_dragon'
        start = perf_counter()
        with application_ocr(app_id, lambda: lib):
            elapsed.append((perf_counter() - start) * 1000)
            if any(jobs[name]() != expected[name] for name in ('update', 'result')):
                raise RuntimeError('切换任务后识别结果不一致')
            if session.fixed_hits.get(RESULT_SHAPE, 0) != i % 2 or session.fixed_hits.get(UPDATE_SHAPE) != 1:
                raise RuntimeError('切换任务后固定尺寸选用错误')
        if len(graphs) != 2 or graphs != {key: id(s) for key, s in session._graphs.items()}:
            raise RuntimeError('切换任务时重建了固定尺寸会话')
    print(f'连续切换 {cycles} 次，复用会话 p50={np.median(elapsed):.2f} ms')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first', choices=('title', 'update', 'result'), default='title')
    parser.add_argument('--loops', type=int, default=24)
    parser.add_argument('--verify', action='store_true', help='遍历仓库截图，对照热图、检测框、文字和置信度')
    parser.add_argument('--flash', action='store_true', help='对照共用 DirectML 队列时的红黄闪光分类延迟')
    parser.add_argument('--cycles', type=int, default=4, help='同进程交替运行一条龙和贝果的检测，检查会话复用')
    args = parser.parse_args()
    if args.loops < 1 or args.cycles < 1:
        parser.error('--loops 和 --cycles 必须为正数')
    os_utils.set_work_dir(ROOT)
    cv2.setNumThreads(2)
    screens = ScreenContext()
    screens.reload()
    lib = GpuPaddleOcr(use_angle_cls=False)
    det = lib.text_detector
    if any(DML not in p.session.get_providers() for p in (det, lib.text_recognizer)):
        raise RuntimeError('此对照需使用 DirectML')
    # 重复使用样本但模拟每次收到新截图，避免 OCR 结果缓存影响计时。
    ctx = SimpleNamespace(ocr_service=OcrService(OkOcrMatcher(lambda: lib), max_cache_size=0),
                          screen_loader=screens, tm=TemplateMatcher(TemplateLoader()))
    op = SimpleNamespace(ctx=ctx)
    battle = AutoBattleContext(ctx)
    battle.init_screen_area()
    hud = frame('bagel/p1-run-hud-169.png')
    enemy = frame('combat_recording/battle_169.jpg')
    update = frame('daily_map/game-data-updated.png')
    defeat = frame('bagel/p13-run-result-defeat-live.png')

    def combat():
        attack = battle.is_normal_attack_btn_available(enemy)
        return detect_battle_presence(enemy, battle, attack), result_title(op, enemy)

    jobs = {
        'title': lambda: at_title_screen(ctx, hud),
        'update': lambda: update_message_visible(ctx, hud),
        'result': lambda: result_title(op, enemy),
        'combat': combat,
        'positive_update': lambda: update_message_visible(ctx, update),
        'positive_defeat': lambda: result_title(op, defeat),
    }
    jobs[args.first]()
    expected = {name: fn() for name, fn in jobs.items()}
    print(directml_adapter()['name'], ort.__version__, 'first', args.first, expected)
    if expected != dict(title=False, update=False, result=None, combat=('敌人血条', None),
                        positive_update=True, positive_defeat='DEFEAT'):
        raise RuntimeError('基线结果与样本预期不符')

    original = det.run

    def dynamic(names, input_feed):
        return gpu_executor.run_session(det.session.session, names, input_feed)

    process = psutil.Process()
    before = process.memory_info().rss
    start = perf_counter()
    with application_ocr('bagel', lambda: lib):
        print(f'创建与预热 {(perf_counter() - start)*1000:.1f} ms，RSS 增量 {(process.memory_info().rss-before)/2**20:.1f} MiB')
        for name, job in jobs.items():
            samples = {'dynamic': [], 'fixed': []}
            cpu = dict.fromkeys(samples, 0.)
            for i in range(args.loops + 1):
                for mode in (samples if i % 2 else reversed(samples)):
                    det.run = dynamic if mode == 'dynamic' else original
                    cpu_start = process_time()
                    start = perf_counter()
                    result = job()
                    wall = perf_counter() - start
                    used = process_time() - cpu_start
                    if result != expected[name]:
                        raise RuntimeError(f'{name} 输出不一致 {expected[name]} / {result}')
                    if i:
                        samples[mode].append(wall * 1000)
                        cpu[mode] += used * 1000
            for mode, elapsed in samples.items():
                p50, p95 = np.percentile(elapsed, [50, 95])
                print(f'{name:16} {mode:7} p50={p50:.2f} p95={p95:.2f} cpu={cpu[mode]/args.loops:.2f} ms')
        det.run = original
        if args.verify:
            verify_ocr(lib, dynamic, screens)
        hits = det.session.fixed_hits
        if not (hits.get(UPDATE_SHAPE) and hits.get(RESULT_SHAPE)) or len(det.session._fixed) != 2:
            raise RuntimeError('固定尺寸未命中或推理失败')
        if any(DML not in p.session.get_providers() for p in (det, lib.text_recognizer)):
            raise RuntimeError('推理后端已回退')
        print('固定尺寸命中次数', hits)
        end = perf_counter()
    print(f'退出耗时 {(perf_counter() - end)*1000:.1f} ms')
    verify_switches(lib, jobs, expected, args.cycles)
    if args.flash:
        with application_ocr('bagel', lambda: lib):
            measure_flash(det, dynamic, jobs['result'], args.loops)
            if det.session.fixed_hits.get(RESULT_SHAPE) != args.loops + 3:
                raise RuntimeError('预警对照中结算检测未命中固定尺寸')


if __name__ == '__main__':
    main()
