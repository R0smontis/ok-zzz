"""Frame-pinned live debugging workflows. Keep this client standard-library only."""
from __future__ import annotations

from copy import copy
import json
import math
from pathlib import Path
import re
import time

from src.live.client import AnalysisExpired, InputRejected
from src.live.route_progress import navigation_sample, valid_patrol_near, valid_route_id
from src.live.run_settings import run_settings
from src.live.trace_summary import GamepadDelta, matches_focus

_ASSISTANTS = ('AutoCombatTask', 'DodgeAssistantTriggerTask', 'AutoDialogueTriggerTask')
_BATTLE_ACTIONS = ('normal_attack', 'special_attack', 'ultimate', 'dodge', 'switch_next', 'switch_prev',
                   'switch_by_name', 'switch_backup', 'quick_assist', 'chain_left', 'chain_right',
                   'chain_cancel', 'move_w', 'move_a', 'move_s', 'move_d', 'lock')


def register(subs):
    inspect = subs.add_parser('inspect', help='查看活动任务、排队任务、内层指令和最近结果')
    inspect.set_defaults(roi=None, no_ocr=True)
    subs.add_parser('guards', help='列出当前服务支持的消费断点')
    subs.add_parser('patrol-routes', help='查看锄大地路线编号、区域、起点和指令数')
    run = subs.add_parser('run', help='只启动一次任务，等待本次结果或断点')
    run.add_argument('task', help='任务类名')
    resume = run.add_mutually_exclusive_group()
    resume.add_argument('--resume-anchor', action='store_true', help='只从当前贝果撤离锚点运行到结算页')
    resume.add_argument('--patrol-route', metavar='ID', help='单独运行一条锄大地路线，保留每日进度')
    resume.add_argument('--resume-squad', action='store_true', help='从上次枯萎之都、迷失之地或式舆双队出战断点核对编队并运行一局')
    run.add_argument('--app', help='一条龙单项应用 ID')
    run.add_argument('--guard', action='store_true', help='启用服务端登记的消费断点')
    run.add_argument('--before', action='append', default=[], help='追加节点或动作断点，可重复')
    run.add_argument('--timeout', type=float, default=300, help='等待结束的秒数，超时只结束观察')
    run.add_argument('--save', type=Path, help='保存结束或超时时的画面')
    snapshot = subs.add_parser('snapshot', help='同一帧的脱敏截图、文字和任务状态')
    snapshot.add_argument('path', type=Path, help='输出的 PNG 路径')
    wait = subs.add_parser('wait', help='等待任务、节点、断点或游戏画面')
    wait.add_argument('--idle', action='store_true', help='等待任务结束')
    wait.add_argument('--task', help='运行中的任务类名')
    wait.add_argument('--assistant', choices=_ASSISTANTS, help='等待指定助手启用且未暂停')
    wait.add_argument('--battle-action', choices=_BATTLE_ACTIONS, help='等待当前战斗发出指定动作')
    wait.add_argument('--min-actions', type=int, help='本轮至少已发出的次数，默认 1')
    wait.add_argument('--app', help='运行中的应用 ID')
    wait.add_argument('--node', help='应用节点或内层指令的节点名称')
    wait.add_argument('--counter', type=int, nargs=2, metavar=('CURRENT', 'TOTAL'),
                      help='等待指定的路点、指令、游历队伍或物资清理数，例如 6 30')
    wait.add_argument('--stalled', type=float, help='当前内层节点未观测到进度变化的秒数')
    wait.add_argument('--gamepad', choices=('blocked', 'resumed'), help='等待手柄被拦截，或本次拦截结束')
    wait.add_argument('--hit', help='最近一次演练触发的断点名称')
    wait.add_argument('--after', type=int, help='仅匹配此帧号之后的画面')
    wait.add_argument('--text', action='append', default=[], help='画面必须含有的文字，可指定多次')
    wait.add_argument('--stable', type=int, default=2, help='连续匹配的新帧数')
    wait.add_argument('--timeout', type=float, default=30)
    wait.add_argument('--interval', type=float, default=.35)
    wait.add_argument('--save', type=Path, help='将匹配的画面保存为 PNG 和 JSON')
    step = subs.add_parser('step', help='使用当前接管或 --once 发一次动作，并留存前后两帧')
    step.add_argument('action')
    step.add_argument('folder', type=Path, help='本次单步的全新目录')
    step.add_argument('--once', action='store_true', help='仅在空闲时临时使用手柄，动作后立即释放')
    step.add_argument('--expect', action='append', default=[], help='按键前逐行精确核验的文字，可指定多次')
    step.add_argument('--expect-world', action='store_true', help='仅在识别到普通大世界时按键')
    step.add_argument('--until', action='append', default=[], help='按键一次后等待逐行精确匹配的文字，可指定多次')
    step.add_argument('--until-world', action='store_true', help='按键一次后等待普通大世界')
    for option, help_text in (('--expect-bagel', '按键前核验贝果图层和位置'),
                              ('--until-bagel', '按键一次后等待贝果图层和位置')):
        step.add_argument(option, nargs=4, metavar=('MAP/LAYER', 'X', 'Y', 'RADIUS'), help=help_text)
    step.add_argument('--after-roi', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'),
                      help='操作后识别文字的区域，默认沿用 --roi')
    step.add_argument('--stable', type=int, help='等待目标画面连续匹配的新帧数，默认 2')
    step.add_argument('--duration', type=float, default=.08)
    step.add_argument('--settle', type=float, default=.55, help='按键完成后至少等待的秒数')
    step.add_argument('--timeout', type=float, default=6, help='等待操作后画面的最长秒数')
    for parser in (run, wait):
        parser.add_argument('--trace', type=Path, help='将节点、战斗和手柄拦截变化写入新的 .jsonl 文件')
        parser.add_argument('--trace-frames', type=int, metavar='N',
                            help='随时间线保存至多 N 张关键帧，在旁边新建同名 .frames 目录')
        parser.add_argument('--trace-focus', metavar='TEXT', action='append',
                            help='按任务、操作、步骤、战斗中或手柄拦截采图，状态变化时加拍，可指定多次')
    for parser in (inspect, snapshot, step):
        maps = parser.add_mutually_exclusive_group()
        maps.add_argument('--bagel-map', choices=('雅努斯幻境', '城郊幻境', '黑水基地'),
                          help='在指定贝果地图中定位并读取镜头方向和追踪引导点')
        maps.add_argument('--patrol-near', nargs=4, metavar=('ROUTE', 'X', 'Y', 'RADIUS'),
                          help='在巡逻路线的指定坐标附近定位，单步前须定位成功')
    for parser in (snapshot, wait, step, run):
        parser.add_argument('--roi', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'))
        parser.add_argument('--no-ocr', action='store_true')


def _range(value, low, high, label):
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{label}范围为 {low} 至 {high}')


def _summary(status):
    frame, runtime = status.get('frame') or {}, status.get('runtime') or {}
    active = runtime.get('current_task')
    pending = runtime.get('pending_tasks') or []
    battle = runtime.get('battle') or {}
    assistants = sorted(t['class'] for t in runtime.get('tasks', ())
                        if t.get('class') in _ASSISTANTS and t.get('enabled') and not t.get('paused')
                        and not runtime.get('executor_paused'))
    fighting = bool(battle.get('operator_running') and (active or any(
        name in assistants for name in ('AutoCombatTask', 'DodgeAssistantTriggerTask'))))
    hits = status.get('dry_run', {}).get('hits') or []
    return dict(frame_id=frame.get('id'), age_seconds=frame.get('age_seconds'), task=active,
                app=runtime.get('application') if active else None, node=runtime.get('node') if active else None,
                settings=run_settings(runtime.get('application'), runtime.get('settings')) if active else {},
                step=runtime.get('step') if active else None, pending=pending,
                fighting=fighting, assistants=assistants,
                battle_actions=battle.get('actions'),
                gamepad_blocked=runtime.get('gamepad_blocked', False),
                gamepad_interruptions=runtime.get('gamepad_interruptions', 0),
                gamepad_last_interruption=runtime.get('gamepad_last_interruption'),
                gamepad_wait_seconds=runtime.get('gamepad_wait_seconds', 0),
                reserves_defeated=bool(fighting and battle.get('reserves_defeated')),
                last_run=runtime.get('last_run') if not active and not pending else None,
                squad_checkpoint=status.get('dry_run', {}).get('squad_checkpoint'),
                hit=hits[-1] if hits else None, control=bool(status.get('control')), fresh=_fresh(status))


def _recent_runtime(status):
    observed = (status.get('runtime') or {}).get('observed_at')
    return observed is not None and 0 <= time.time() - observed <= 2


def _fresh(status):
    f = status.get('frame')
    runtime = status.get('runtime') or {}
    window = runtime.get('window') or {}
    return bool(f and f.get('hwnd') and 0 <= f.get('age_seconds', 99) <= 2
                and status.get('monitoring') and not status.get('capture_error')
                and runtime.get('capture_ready', True)
                and f['hwnd'] == window.get('hwnd') and f.get('geometry') == window.get('geometry'))


def _analysis(client, status, args):
    frame_id = status['frame']['id']
    command = {'op': 'analyze', 'frame_id': frame_id, 'ocr': not args.no_ocr}
    if getattr(args, 'bagel_map', None):
        command['bagel_map'] = args.bagel_map
    if getattr(args, 'patrol_near', None):
        route, *coords = args.patrol_near
        near = [route, *map(int, coords)]
        if not valid_patrol_near(near):
            raise ValueError('请指定巡逻路线编号、非负坐标和正整数半径')
        command['patrol_near'] = near
    if args.roi:
        command['roi'] = args.roi
    analysis = client.command(command)['result']
    frame = analysis['frame']
    if frame['id'] != frame_id or frame.get('hwnd') != status['frame']['hwnd']:
        raise ValueError('识别帧与预期画面不一致')
    # Omit session details, background task settings, window titles and raw messages.
    result = {k: analysis[k] for k in ('attack_hud_visible', 'enemy_panel', 'enemy_arrow',
              'chain_timer_visible', 'normal_world', 'ocr') if k in analysis}
    if 'bagel_map' in command:
        if not isinstance(analysis.get('bagel'), dict) or analysis['bagel'].get('map') != args.bagel_map:
            raise ValueError('未收到指定贝果地图的定位结果，请检查调试服务版本')
        result['bagel'] = analysis['bagel']
    if 'patrol_near' in command:
        patrol = analysis.get('patrol')
        if not isinstance(patrol, dict) or patrol.get('route') != route or 'position' not in patrol:
            raise ValueError('未收到指定巡逻路线的定位结果，请检查调试服务版本')
        pos = patrol['position']
        if pos is not None and (
            not isinstance(pos, list) or len(pos) != 2 or any(type(v) is not int or v < 0 for v in pos)
            or math.hypot(pos[0] - near[1], pos[1] - near[2]) > near[3]
        ):
            raise ValueError('巡逻定位结果无效或超出指定范围')
        result['patrol'] = {k: patrol[k] for k in ('route', 'position', 'heading') if k in patrol}
    result['frame'] = {k: frame[k] for k in ('id', 'captured_at', 'source_size', 'coordinate_size') if k in frame}
    return result


def _matches(analysis, words, *, exact=False):
    texts = [re.sub(r'\s+', '', row['text']) for row in analysis.get('ocr', ())]
    expected = [re.sub(r'\s+', '', word) for word in words]
    if exact:
        return all(word in texts for word in expected)
    return all(any(word in line for line in texts) for word in expected)


def _check_path(client, path):
    if path.suffix.lower() != '.png' or path.resolve().suffix.lower() != '.png':
        raise ValueError('截图路径需要以 .png 结尾')
    path = path.resolve()
    sidecar = path.with_suffix('.json')
    if any(item.resolve() == client.session.resolve() or
           item.exists() and client.session.exists() and item.samefile(client.session) for item in (path, sidecar)):
        raise ValueError('请将截图保存在会话文件之外')
    if path.exists() and sidecar.exists() and path.samefile(sidecar):
        raise ValueError('截图与识别结果不能指向同一文件')
    if any(item.is_dir() for item in (path, sidecar)):
        raise ValueError('截图与识别结果需要独立文件名')
    return path, sidecar


def _save(client, status, args, path, analysis=None, *, state=None):
    path, sidecar = _check_path(client, path)
    if not _fresh(status):
        raise ValueError('游戏画面尚未就绪或已过期')
    frame_id = status['frame']['id']
    png, headers = client.request(f'/frame.png?id={frame_id}', binary=True)
    if int(headers['X-Frame-Id']) != frame_id:
        raise ValueError('截图帧与预期画面不一致')
    analysis = analysis if analysis is not None else _analysis(client, status, args)
    state = _summary(status) if state is None else state
    payload = {'image_frame_id': frame_id, 'runtime': state, 'roi': args.roi, 'result': analysis}
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    if args.operation in ('run', 'step'):
        with path.open('xb') as image, sidecar.open('x', encoding='utf-8') as info:
            image.write(png)
            info.write(data)
    else:
        path.write_bytes(png)
        sidecar.write_text(data, encoding='utf-8')
    summary = {**state, 'path': str(path), 'analysis_file': str(sidecar),
               'ocr_count': len(analysis.get('ocr', []))}
    if 'patrol' in analysis:
        summary['patrol'] = analysis['patrol']
    if 'bagel' in analysis:
        summary['bagel'] = analysis['bagel']
    return summary


def _save_run_result(client, status, args, state):
    """结束留图期间若原帧已过期，只对同一批次、同一窗口的空闲终态重取画面。"""
    deadline = time.monotonic() + 5
    for attempt in range(3):
        try:
            # 识别有 3 秒帧龄上限。先启动识别，按同一个帧号读取脱敏图像。
            analysis = _analysis(client, status, args) if state['fresh'] else None
            return _save(client, status, args, args.save, analysis, state=state)
        except ValueError as exc:
            if (attempt == 2 or time.monotonic() >= deadline or str(exc) not in {
                    '画面过期，请等待新截图', '游戏画面尚未就绪或已过期',
                    '尚无游戏画面，请先选择游戏窗口，或重新获取截图'}
                    or not status.get('launch_id') or not status.get('frame')
                    or not (state['hit'] or state['last_run'])
                    or state['task'] or state['pending'] or state['control'] or state['assistants']):
                raise
            while True:
                latest = client.request('/status')
                current = _summary(latest)
                if (not latest.get('frame') or latest.get('capture_error') or not latest.get('monitoring')
                        or any(latest.get(k) != status.get(k) for k in ('session_id', 'launch_id', 'dry_run'))
                        or any(latest['frame'].get(k) != status['frame'].get(k) for k in ('hwnd', 'geometry'))
                        or any(current[k] != state[k] for k in ('task', 'pending', 'control', 'assistants'))
                        or latest['runtime'].get('last_run') != status['runtime'].get('last_run')):
                    raise
                if _recent_runtime(latest) and current['fresh'] and current['frame_id'] > state['frame_id']:
                    break
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.12)
            # 继续使用 _run 核过批次的结果，不能把原始状态中的旧记录写回。
            current.update(hit=state['hit'], last_run=state['last_run'], gamepad_delta=state['gamepad_delta'])
            status, state = latest, current


class _TraceFrames:
    """只读取时间线已观测的帧。使用调试服务遮挡 UID 后的 JPEG，不触发 OCR 或输入。"""

    def __init__(self, client, folder, limit):
        self.client, self.folder, self.limit = client, folder, limit
        self.saved = {}
        self.missed = 0
        self.error = None

    def capture(self, state):
        frame = state['frame_id']
        if not state['fresh'] or type(frame) is not int or frame < 0 or self.error:
            return None
        if frame in self.saved:
            return self.saved[frame]
        if len(self.saved) >= self.limit:
            return None
        try:
            data, headers = self.client.request(f'/frame.jpg?id={frame}', binary=True)
            if (int(headers.get('X-Frame-Id', -1)) != frame or not data.startswith(b'\xff\xd8')
                    or not data.endswith(b'\xff\xd9')):
                raise ValueError('画面与时间线不一致')
        except (OSError, ValueError, TypeError):
            # 截图可能已从服务的帧缓存淘汰，不能用最新截图冒充。
            self.missed += 1
            return None
        name = f'{frame}.jpg'
        try:
            with (self.folder / name).open('xb') as stream:
                if stream.write(data) != len(data):
                    raise OSError('关键帧写入不完整')
        except OSError as error:
            self.error = str(error)
            return None
        self.saved[frame] = name
        return name


class _Timeline:
    """一次观察的状态变化与心跳。避免存储窗口、会话信息、画面文字和原始日志。"""

    def __init__(self, stream, frames=None, focus=()):
        self.stream = stream
        self.frames = frames
        self.focus = tuple(text.strip().casefold() for text in focus)
        self.last_status = None
        self.last_navigation = None
        self.start = time.monotonic()
        self.last = self.start
        self.previous = None
        self.settings = {}
        self.count = 0
        self.error = None

    def observe(self, state):
        if self.error:
            return
        step = state['step'] or {}
        event = {k: state[k] for k in ('task', 'app', 'node', 'fresh', 'fighting', 'reserves_defeated',
                                        'gamepad_blocked', 'gamepad_interruptions')}
        event.update(operation=step.get('operation'), step=step.get('node'), queued=bool(state['pending']),
                     assistants=state.get('assistants', []),
                     counter=step.get('counter'),
                     interruption=(state.get('gamepad_last_interruption') or {}).get('reason'),
                     hit=(state['hit'] or {}).get('node'), outcome=(state['last_run'] or {}).get('reason'))
        now = time.monotonic()
        capture = self.frames is not None and (
            not self.focus or any(matches_focus(event, text) for text in self.focus))
        # 同一节点里的报价、确认与结果可能只间隔一秒。状态只在本地比较，不写入时间线。
        changed = (capture and self.focus and step.get('status') != self.last_status
                   and len(self.frames.saved) < self.frames.limit and not self.frames.error
                   and state['fresh'] and state['frame_id'] not in self.frames.saved)
        settings = run_settings(event['app'], state.get('settings'))
        nav = navigation_sample(step.get('navigation'))
        moved = nav is not None and nav != self.last_navigation and now - self.last >= 1
        if event == self.previous and now - self.last < 15 and not changed and not moved and settings == self.settings:
            return
        was_fighting = self.previous and self.previous['fighting']
        self.previous, self.last = event, now
        # 计数随战斗节点或定期采样写入，不让每次动作产生一行日志。
        extra = {}
        self.last_navigation = nav
        if nav is not None:
            extra['navigation'] = nav
        if settings and settings != self.settings:
            extra['settings'] = settings
        self.settings = settings
        countdown = step.get('countdown_seconds')
        if type(countdown) is int and 0 <= countdown <= 86400:
            extra['countdown_seconds'] = countdown
        if capture:
            image = self.frames.capture(state)
            if image:
                extra['image'] = image
            self.last_status = step.get('status')
        if (event['fighting'] or was_fighting) and state.get('battle_actions'):
            extra['battle_actions'] = state['battle_actions']
        self.write(dict(**event, elapsed=round(now - self.start, 3),
                        frame_id=state['frame_id'], step_seconds=step.get('seconds'),
                        stalled_seconds=step.get('stalled_seconds'), gamepad_wait_seconds=state['gamepad_wait_seconds'],
                        **extra))

    def write(self, event):
        if self.error:
            return
        try:
            if 'elapsed' not in event:
                event['elapsed'] = round(time.monotonic() - self.start, 3)
            data = (json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8')
            if self.stream.write(data) != len(data):
                raise OSError('时间线写入不完整')
            self.count += 1
        except OSError as exc:
            # 观察过程中磁盘写入失败仍要等到已启动任务的实际结果。
            self.error = str(exc)


def _wait(client, args, timeline=None):
    active = bool(args.task or args.app or args.node or args.counter or args.stalled is not None
                  or args.assistant or args.battle_action)
    if args.min_actions is not None and (not args.battle_action or not 1 <= args.min_actions <= 100000):
        raise ValueError('动作次数需要指定 --battle-action，范围为 1 至 100000')
    if args.counter and not (0 <= args.counter[0] <= args.counter[1] <= 100000 and args.counter[1]):
        raise ValueError('进度计数必须满足 0 ≤ 当前值 ≤ 总数，且总数为正整数')
    if args.idle and active:
        raise ValueError('等待空闲与运行中任务条件冲突')
    if args.gamepad == 'blocked' and args.stalled is not None:
        raise ValueError('手柄拦截期间不计入节点停滞时间')
    if not (args.idle or active or args.hit or args.gamepad or args.text or args.after is not None):
        raise ValueError('请提供等待条件')
    if args.stalled is not None:
        _range(args.stalled, .1, 86400, '无进展秒数')
    _range(args.stable, 1, 100, '连续帧数')
    _range(args.interval, .1, 60, '轮询间隔')
    _range(args.timeout, .1, 86400, '等待秒数')
    if args.save:
        _check_path(client, args.save)
    deadline = time.monotonic() + args.timeout
    screen = bool(args.text or args.save or args.after is not None)
    run = active or args.idle or bool(args.hit or args.gamepad)
    previous, streak, target = None, 0, None
    while True:
        status = client.request('/status')
        state = _summary(status)
        if timeline:
            timeline.observe(state)
        runtime, frame = status.get('runtime') or {}, status.get('frame') or {}
        step = state['step'] or {}
        identity = (status.get('session_id'), frame.get('hwnd'), frame.get('geometry'))
        counter = step.get('counter') or {}
        if args.counter:
            identity += (state['task'], state['app'], step.get('operation'), counter.get('unit'))
        counts = state.get('battle_actions') or {}
        if args.battle_action:
            identity += (counts.get('index'),)
        if args.gamepad:
            identity += (state['gamepad_interruptions'], (state['gamepad_last_interruption'] or {}).get('at'))
        pad_ok = (not args.gamepad
                  or args.gamepad == 'blocked' and runtime.get('gamepad_blocked') is True
                  or args.gamepad == 'resumed' and runtime.get('gamepad_blocked') is False
                  and state['gamepad_interruptions'] > 0)
        assistant_ok = not args.assistant or (args.assistant in state['assistants']
                                              and state['task'] in (None, args.assistant))
        matches = (status.get('monitoring') and (not run or _recent_runtime(status))
                   and assistant_ok and pad_ok
                   and (not args.battle_action or state['fighting']
                        and counts.get('sent', {}).get(args.battle_action, 0) >= (args.min_actions or 1))
                   and (not args.idle or not state['task'] and not state['pending'])
                   and (not args.task or state['task'] == args.task)
                   and (not args.app or state['app'] == args.app)
                   and (not args.node or args.node in (state['node'], step.get('node')))
                   and (not args.counter or [counter.get('current'), counter.get('total')] == args.counter)
                   and (args.stalled is None or not state['gamepad_blocked']
                        and step.get('stalled_seconds', 0) >= args.stalled)
                   and (not args.hit or (state['hit'] or {}).get('node') == args.hit)
                   and (not screen or _fresh(status))
                   and (args.after is None or state['frame_id'] > args.after))
        observed = runtime.get('observed_at') if run else None
        key = (state['frame_id'] if screen else None, observed)
        if identity != target or not matches:
            streak, previous, target = 0, None, identity
        if matches and (previous is None or (not screen or key[0] != previous[0])
                        and (not run or key[1] != previous[1])):
            previous = key
            analysis = _analysis(client, status, args) if args.text else None
            streak = streak + 1 if not args.text or _matches(analysis, args.text) else 0
            if streak >= args.stable:
                if args.save:
                    state = _save(client, status, args, args.save, analysis)
                return dict(matched=True, stable=streak, **state)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return dict(error='等待超时', matched=False, stable=streak, **state)
        time.sleep(min(args.interval, remaining))


def _bagel_target(args, values):
    if not values:
        return None
    layer, *coords = values
    map_id, _, name = layer.partition('/')
    if (map_id not in ('雅努斯幻境', '城郊幻境', '黑水基地') or not re.fullmatch(r'[a-zA-Z0-9_]{1,80}', name)
            or args.patrol_near or args.bagel_map not in (None, map_id)
            or any(not re.fullmatch(r'[0-9]{1,5}', v) or int(v) > 65535 for v in coords)
            or int(coords[-1]) == 0):
        raise ValueError('请指定同一贝果地图的图层、非负坐标和正整数半径')
    args.bagel_map = map_id
    return layer, *map(int, coords)


def _at_bagel_position(analysis, target):
    if not target:
        return True
    layer, x, y, radius = target
    location = analysis.get('bagel') or {}
    pos = location.get('position')
    return (location.get('hud') is True and location.get('layer') == layer and
            isinstance(pos, list) and len(pos) == 2 and all(type(p) is int and p >= 0 for p in pos)
            and math.hypot(pos[0] - x, pos[1] - y) <= radius)


def _step(client, args):
    args = copy(args)
    expected = _bagel_target(args, args.expect_bagel)
    args.until_bagel = _bagel_target(args, args.until_bagel)
    _range(args.duration, .01, 2, '按键时长')
    _range(args.timeout, .1, 120, '等待秒数')
    _range(args.settle, 0, args.timeout - .05, '画面稳定时间')
    if args.stable is not None:
        if not (args.until or args.until_world or args.until_bagel):
            raise ValueError('--stable 需要指定 --until、--until-world 或 --until-bagel')
        _range(args.stable, 1, 30, '连续匹配帧数')
    status = client.request('/status')
    before = _summary(status)
    if args.once and 'action_once' not in status.get('commands', ()):
        raise ValueError('当前运行版本不支持临时单步')
    if args.once and (before['control'] or before['task'] or before['pending'] or before['assistants']
                      or not _recent_runtime(status)):
        raise ValueError('临时单步需要任务空闲且无人接管')
    if not args.once and (not before['control'] or before['task'] or before['pending'] or not _recent_runtime(status)):
        raise ValueError('单步操作需要已接管控制且自动任务空闲')
    if not _fresh(status):
        raise ValueError('操作前画面尚未就绪或已过期')
    if before['gamepad_blocked']:
        raise ValueError('系统界面正在使用手柄，未发送动作')
    folder = args.folder.resolve()
    # Reserve a unique folder before sending any input. A retry with the same path is read-only.
    folder.mkdir(parents=True, exist_ok=False)
    analysis = _analysis(client, status, args)
    before = _save(client, status, args, folder/'before.png', analysis)
    result = dict(action=args.action, delivered=False, before=before)
    if args.expect_world and analysis.get('normal_world') is not True:
        return dict(error='未核验普通大世界，未发送动作', **result)
    if not _at_bagel_position(analysis, expected):
        return dict(error='未核验贝果定位或图层，未发送动作', **result)
    if args.patrol_near and analysis['patrol']['position'] is None:
        return dict(error='巡逻定位失败，未发送动作', **result)
    if not _matches(analysis, args.expect, exact=True):
        return dict(error='操作前文字不匹配，未发送动作', **result)
    frame = status['frame']
    try:
        job = client.command(dict(op='action_once' if args.once else 'action', action=args.action, duration=args.duration,
                                  frame_id=frame['id'], hwnd=frame['hwnd']))
    except InputRejected as exc:
        return dict(error=f'未发送动作，{exc}', **result)
    except Exception as exc:
        return dict(action=args.action, before=before, delivered=None, error=f'请核对动作送达情况，{exc}')
    result['delivered'] = job['result']['delivered']
    if args.once:
        result['gamepad_type'] = job['result']['gamepad_type']
        if 'gamepad_fallback' in job['result']:
            result['gamepad_fallback'] = job['result']['gamepad_fallback']
    if job['result'].get('partial'):
        result.update(partial=True, pressed_count=job['result']['pressed_count'],
                      requested_count=job['result']['requested_count'], error='动作中途结束，请核对新画面')
    elif not result['delivered']:
        return dict(error='动作未送达', **result)
    return _step_after(client, args, status, job, folder, result)


def _step_after(client, args, status, job, folder, result):
    """动作已经结束。仅观察同一会话中的新帧，不重发按键。"""
    frame = status['frame']
    if args.after_roi is not None:
        args = copy(args)
        args.roi = args.after_roi
    goal = bool(args.until or args.until_world or args.until_bagel)
    required = args.stable or 2
    last = None
    if goal:
        result.update(matched=False, stable=0, observed=0)
    earliest = job['finished_at'] + args.settle
    deadline = time.monotonic() + args.timeout
    last_id = frame['id']
    time.sleep(args.settle)
    try:
        while time.monotonic() < deadline:
            after = client.request('/status')
            new = after.get('frame')
            if (after.get('session_id') != status.get('session_id') or
                    new and (new['hwnd'] != frame['hwnd'] or new['geometry'] != frame['geometry'])):
                return dict(result, error='动作后窗口或会话已改变')
            if _fresh(after) and new['id'] > last_id and new['captured_at'] >= earliest:
                last_id = new['id']
                try:
                    analysis = _analysis(client, after, args)
                except AnalysisExpired:
                    if goal:
                        result['stable'] = 0
                    continue
                if goal:
                    last = after, analysis
                    result['observed'] += 1
                    match = ((not args.until_world or analysis.get('normal_world') is True)
                             and _at_bagel_position(analysis, args.until_bagel)
                             and _matches(analysis, args.until, exact=True))
                    result['stable'] = result['stable'] + 1 if match else 0
                    result['matched'] = result['stable'] >= required
                if not goal or result['matched']:
                    result['after'] = _save(client, after, args, folder/'after.png', analysis)
                    return result
            elif goal and not _fresh(after):
                result['stable'] = 0
            time.sleep(.1)
        if last is not None:
            result['after'] = _save(client, last[0], args, folder/'after.png', last[1])
            result.setdefault('error', '动作已发出，目标画面未在时限内稳定出现')
            return result
    except Exception as exc:
        return dict(result, error=f'操作后取图失败，{exc}')
    return dict(result, error='已发送动作，等待后续新画面超时')


def _run(client, args, timeline=None):
    _range(args.timeout, .1, 86400, '等待秒数')
    if args.save:
        path, sidecar = _check_path(client, args.save)
        if path.exists() or sidecar.exists():
            raise ValueError('请使用新的截图文件名')
        path.parent.mkdir(parents=True, exist_ok=True)
    initial = client.request('/status')
    op = 'task_resume_anchor' if args.resume_anchor else 'task_run'
    if args.resume_anchor and (args.task != 'App_Bagel' or args.app):
        raise ValueError('锚点接手仅支持 App_Bagel')
    if args.patrol_route is not None:
        if args.task != 'App_WorldPatrol' or args.app or args.guard:
            raise ValueError('单条路线仅支持 App_WorldPatrol，可用 --before 设置断点')
        if not valid_route_id(args.patrol_route):
            raise ValueError('需要完整的巡逻路线 ID')
        op = 'task_patrol_route'
    if args.resume_squad:
        if args.task not in ('App_WitheredDomain', 'App_LostVoid', 'App_ShiyuDefense') or args.app:
            raise ValueError('编队接手仅支持 App_WitheredDomain、App_LostVoid 和 App_ShiyuDefense')
        op = 'task_resume_squad'
    if op not in initial.get('commands', ()):
        raise ValueError('当前运行版本不支持单次调试运行，未启动')
    if not _recent_runtime(initial) or not _fresh(initial):
        raise ValueError('等待最新任务状态后再启动')
    state = _summary(initial)
    if state['task'] or state['pending'] or state['control']:
        raise ValueError('请先结束运行中、排队或已接管的任务')
    pad = GamepadDelta()
    pad.observe(state)
    guarded = args.guard or args.resume_anchor
    command = dict(op=op, task=args.task, guard=guarded, stop_before=list(dict.fromkeys(args.before)))
    if args.resume_squad:
        command['squad_from'] = initial.get('launch_id')
    if op == 'task_patrol_route':
        command['route'] = args.patrol_route
    if args.app:
        command['app'] = args.app
    # Use a separate verb so an older service can never ignore --guard and start unprotected.
    job = client.command(command)
    started = job['result']
    result = dict(launched=True, requested=args.task, before=started['stop_before'],
                  guarded=guarded, reached_breakpoint=False)
    if op == 'task_patrol_route':
        result['route'] = args.patrol_route
    deadline = time.monotonic() + args.timeout
    seen, idle_at = False, None
    while True:
        status = client.request('/status')
        if (initial.get('session_id') != status.get('session_id')
                or status.get('launch_id') != started['launch_id']):
            return dict(error='会话或启动批次已改变，已结束观察', **result)
        state = _summary(status)
        trial = status.get('dry_run') or {}
        task_error = trial.get('task_error') if trial.get('launch_id') == started['launch_id'] else None
        if state['hit'] and ((status.get('dry_run') or {}).get('launch_id') != started['launch_id']
                             or state['hit'].get('node') not in started['stop_before']):
            state['hit'] = None
        observed = (status.get('runtime') or {}).get('observed_at')
        current = _recent_runtime(status) and observed >= job['finished_at']
        outcome = state['last_run'] or {}
        if ((outcome.get('started_at') or 0) < job['submitted_at']
                or ('launch_id' in outcome and outcome['launch_id'] != started['launch_id'])
                or (args.app and outcome.get('application') != args.app)):
            state['last_run'] = None
        if current and state['task'] in (None, args.task):
            pad.observe(status['runtime'])
            if timeline:
                timeline.observe(state)
        if current and (state['task'] or state['pending']):
            if state['task'] == args.task or (not state['task'] and args.task in state['pending']):
                seen = True
            else:
                return dict(error='其他任务已启动，已结束观察', **result, **state)
            idle_at = None
        elif current and (seen or state['hit'] or state['last_run'] or task_error):
            if idle_at is not None and observed > idle_at:
                if task_error:
                    result.update(error=f'任务执行异常（{task_error}），请查看本机任务日志', task_error=task_error)
                elif state['hit']:
                    result['stopped_before'] = state['hit']['node']
                    result['reached_breakpoint'] = True
                elif (state['last_run'] or {}).get('reason') != 'COMPLETED':
                    result['error'] = '任务未正常完成，请核对最近结果'
                elif result['before']:
                    result['notice'] = '任务正常结束，本次未到达断点'
                break
            idle_at = observed
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            result['error'] = '等待本次运行超时，未发送停止指令'
            break
        time.sleep(min(.35, remaining))
    state['gamepad_delta'] = pad.result()
    if args.save:
        try:
            state = _save_run_result(client, status, args, state)
        except Exception as exc:
            result['capture_error'] = str(exc)
            result.setdefault('error', '任务已启动，留存画面失败')
    return {**result, **state}


def execute(client, args):
    if args.operation == 'inspect':
        status = client.request('/status')
        state = _summary(status)
        if args.bagel_map or args.patrol_near:
            if not state['fresh']:
                raise ValueError('定位需要当前游戏的新画面')
            key = 'bagel' if args.bagel_map else 'patrol'
            state[key] = _analysis(client, status, args)[key]
        return state
    if args.operation == 'guards':
        return client.request('/guards')
    if args.operation == 'patrol-routes':
        return client.request('/patrol-routes')
    words = getattr(args, 'text', []) + getattr(args, 'expect', []) + getattr(args, 'until', [])
    regions = [r for r in (args.roi, getattr(args, 'after_roi', None)) if r is not None]
    if any(not word.strip() for word in words) or (args.no_ocr and (words or regions)):
        raise ValueError('文字核验需要有效文字并开启 OCR')
    for x, y, width, height in regions:
        if min(x, y) < 0 or min(width, height) < 1 or x + width > 1920 or y + height > 1080:
            raise ValueError('识别区域必须在 1920×1080 画面内')
    if args.operation == 'snapshot':
        return _save(client, client.request('/status'), args, args.path)
    if args.operation == 'step':
        return _step(client, args)
    workflow = _run if args.operation == 'run' else _wait
    if args.trace_focus and (not args.trace_frames or any(not text.strip() for text in args.trace_focus)):
        raise ValueError('定向采图需要 --trace-frames 和非空的 --trace-focus')
    if args.trace_frames is not None:
        if not args.trace:
            raise ValueError('保存时间线关键帧需要 --trace')
        _range(args.trace_frames, 1, 1000, '关键帧数量')
    if not args.trace:
        return workflow(client, args)
    path = args.trace.resolve()
    if (args.trace.is_symlink() or args.trace.suffix.lower() != '.jsonl'
            or path.suffix.lower() != '.jsonl' or ':' in path.name):
        raise ValueError('运行时间线需要新的 .jsonl 文件')
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = None
    if args.trace_frames:
        folder = path.with_suffix('.frames')
        if folder.exists() or folder.is_symlink():
            raise FileExistsError('关键帧目录已存在，请更换时间线文件名')
        frames = _TraceFrames(client, folder, args.trace_frames)
    with path.open('xb', buffering=0) as stream:
        if frames:
            frames.folder.mkdir()
        timeline = _Timeline(stream, frames, args.trace_focus or ())
        result = workflow(client, args, timeline)
        timeline.write(dict(end=True, workflow=args.operation, success=not bool(result.get('error')),
                            matched=result.get('matched'), task_error=result.get('task_error'),
                            task_reason=(result.get('last_run') or {}).get('reason'),
                            reached_breakpoint=bool(result.get('reached_breakpoint'))))
    result.update(trace=str(path), trace_entries=timeline.count)
    if frames:
        result['trace_frames'] = dict(folder=str(frames.folder), saved=len(frames.saved),
                                      limit=frames.limit, missed=frames.missed, error=frames.error)
    if timeline.error:
        result['trace_error'] = timeline.error
    return result
