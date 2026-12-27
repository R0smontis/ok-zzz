"""Authenticated loopback monitor with one bounded, cancellable command worker.

The HTTP threads never touch a controller, a Qt widget or executor.next_frame.
Frames and commands carry the selected window identity; stale work is rejected.
"""
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import secrets
import threading
import sys
import traceback
import time
from urllib.parse import urlsplit, parse_qs
import uuid
from typing import NamedTuple

import cv2

from onedragon.base.operation import dry_run
from src.live import guards
from src.live.route_progress import patrol_catalog, valid_patrol_near, valid_route_id
from src.runtime.frame_geometry import bgra_view
from src.diagnostics.incident import sensitive_capture
from src.diagnostics.error_report import sanitize_config


def pad_combo(action, buttons):
    """'pad_lt+b' -> ['lt', 'b'] when every part is a known pad button, else None (held together)."""
    if not isinstance(action, str) or not action.startswith('pad_') or '+' not in action:
        return None
    parts = action[4:].split('+')
    return parts if 1 < len(parts) <= 3 and all(p in buttons for p in parts) else None


def supported_action(adapter, action):
    return action in adapter.actions or pad_combo(action, getattr(adapter, 'PAD_BUTTONS', ())) is not None


class InterruptedAction(NamedTuple):
    """至少一份按下报告已提交，动作在完成前中断。"""
    pressed_count: int
    requested_count: int

    def __bool__(self):
        return False


class LiveError(ValueError):
    pass


class _FrameRejected(LiveError):
    """输入尚未发送，画面或控制目标核验失败。"""


class _AnalysisExpired(LiveError):
    """只读分析的目标帧在任务执行前已过期。"""


LEASE_SECONDS = 60
FRAME_INTERVAL = .1  # Debug stream only; recognition runs on its own clock.
COMMANDS = ('acquire', 'release', 'heartbeat', 'analyze', 'click', 'drag', 'scroll',
            'key', 'action', 'action_once', 'task_start', 'task_run', 'task_pause', 'task_resume', 'task_stop',
            'task_resume_anchor', 'task_resume_squad', 'task_patrol_route')
_TRIALS = ('task_run', 'task_resume_anchor', 'task_resume_squad', 'task_patrol_route')


def number(value, minimum, maximum, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise LiveError(f'{label}必须是有限数字')
    if not minimum <= value <= maximum:
        raise LiveError(f'{label}范围为{minimum}～{maximum}')
    return value


class LiveLog(logging.Handler):
    def __init__(self, service):
        super().__init__(logging.INFO)
        self.service = service

    def emit(self, record):
        self.service.event('log', level=record.levelname, message=record.getMessage()[:3000])


class LiveDebugService:
    def __init__(self, adapter, folder, interval=FRAME_INTERVAL):
        self.adapter = adapter
        self.folder = Path(folder)
        self.interval = interval
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.command_cancel = threading.Event()
        self.commands = queue.Queue(maxsize=8)
        self.jobs = OrderedDict()
        self.frames = deque(maxlen=12)
        self.events = deque(maxlen=600)
        self.sequence = 0
        self.frame_sequence = 0
        self.encoded_frames = OrderedDict()
        self.runtime = {}
        self.capture_error = ''
        self.owned = False
        self.lease_until = 0
        self.generation = 0
        self.started = False
        self.server = None
        self.token = secrets.token_urlsafe(32)
        self.session_id = uuid.uuid4().hex
        self.launch_id = None
        self.log_handler = LiveLog(self)
        self.threads = []

    def start(self):
        if self.started:
            return
        self.threads = [thread for thread in self.threads if thread.is_alive()]
        if self.threads:
            raise LiveError('上一轮监控线程仍在退出，请稍后重试')
        self.folder.mkdir(parents=True, exist_ok=True)
        self.stop_event.clear()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        discovery = {'protocol': 1, 'url': self.url, 'token': self.token, 'pid': os.getpid(),
                     'session_id': self.session_id, 'started_at': time.time()}
        temporary = self.folder / 'session.json.tmp'
        try:
            temporary.write_text(json.dumps(discovery), encoding='utf-8')
            temporary.replace(self.folder / 'session.json')
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            self.server.server_close()
            self.server = None
            raise
        logging.getLogger('ok').addHandler(self.log_handler)
        self.started = True
        start_observing = getattr(self.adapter, 'start_observing', None)
        try:
            for name, target in (('LiveHTTP', self.server.serve_forever),
                                 ('LiveMonitor', self._monitor), ('LiveCommands', self._worker)):
                thread = threading.Thread(target=target, name=name, daemon=True)
                self.threads.append(thread)
                thread.start()
            if callable(start_observing):
                start_observing()
        except Exception:
            self.stop()
            raise
        self.event('service_started', address=self.url)
        logging.getLogger('ok').info('实时调试已启动：%s（仅本机）', self.url)

    def stop(self):
        if not self.started:
            return
        with self.lock:
            self.stop_event.set()
        self.release('停止监控')
        stop_observing = getattr(self.adapter, 'stop_observing', None)
        if callable(stop_observing):
            try:
                stop_observing()
            except Exception as error:
                self.event('observer_stop_error', error=str(error))
                logging.getLogger('ok').error('实时调试停止输入监听失败：%s', error)
        http_thread = next((thread for thread in self.threads if thread.name == 'LiveHTTP'), None)
        if self.server is not None:
            if http_thread is not None and http_thread.is_alive():
                self.server.shutdown()
            self.server.server_close()
        for thread in self.threads:
            if thread is not threading.current_thread() and thread.ident is not None:
                thread.join(timeout=1)
        self.threads = [thread for thread in self.threads if thread.is_alive()]
        with self.lock:
            self.frames.clear()
            self.encoded_frames.clear()
        logging.getLogger('ok').removeHandler(self.log_handler)
        path = self.folder / 'session.json'
        try:
            if json.loads(path.read_text(encoding='utf-8')).get('session_id') == self.session_id:
                path.unlink()
        except (OSError, ValueError):
            pass
        with self.lock:
            self.started = False
            self.server = None
            self.capture_error = ''
            self.runtime = {}

    def event(self, kind, **details):
        if not sensitive_capture.allows() and kind in (
                'user_input', 'observed_injected_input', 'input_call', 'window_input'):
            return
        with self.lock:
            self.sequence += 1
            # Recognition events may include numpy scalars or engine objects.
            safe = sanitize_config(details)
            self.events.append({'seq': self.sequence, 'time': time.time(), 'kind': kind, **safe})

    def event_list(self, after=0):
        with self.lock:
            return {'events': [dict(item) for item in self.events if item['seq'] > after],
                    'latest_seq': self.sequence, 'oldest_seq': self.events[0]['seq'] if self.events else 0}

    def publish(self, frame, hwnd, captured_at=None, geometry=None):
        if self.stop_event.is_set():
            return
        token = sensitive_capture.capture_token()
        if frame is None or not sensitive_capture.allows(frame) or not hwnd or frame.size == 0:
            return
        captured_at = time.time() if captured_at is None else captured_at
        hwnd = int(hwnd)
        if not self._accepts_frame(hwnd, captured_at):
            return
        # Resize without the service lock: event() shares it on dodge/battle threads.
        source = bgra_view(frame)
        display = cv2.resize(frame if source is None else source, (1920, 1080), interpolation=
            cv2.INTER_AREA if frame.shape[1] > 1920 else cv2.INTER_CUBIC)
        if source is not None:
            display = cv2.cvtColor(display, cv2.COLOR_BGRA2BGR)
        with self.lock:
            # Another publisher may have appended while this frame was resized.
            if (self.stop_event.is_set() or not sensitive_capture.allows(frame, token)
                    or not self._accepts_frame(hwnd, captured_at)):
                return
            self.frame_sequence += 1
            self.frames.append({'id': self.frame_sequence, 'hwnd': hwnd,
                'captured_at': captured_at, 'source_size': [frame.shape[1], frame.shape[0]],
                'geometry': geometry, 'image': display})

    def _accepts_frame(self, hwnd, captured_at):
        with self.lock:
            if self.frames and captured_at <= self.frames[-1]['captured_at']:
                return False
            return not (self.frames and self.frames[-1]['hwnd'] == hwnd
                        and captured_at - self.frames[-1]['captured_at'] < FRAME_INTERVAL)

    def frame(self, frame_id=None):
        with self.lock:
            item = next((f for f in reversed(self.frames)
                         if frame_id is None or f['id'] == frame_id), None)
            if item is None:
                raise LiveError('尚无游戏画面，请先选择游戏窗口，或重新获取截图')
            return dict(item)

    @staticmethod
    def frame_metadata(item):
        return {k: v for k, v in item.items() if k != 'image'} | {
            'age_seconds': round(max(0, time.time()-item['captured_at']), 3),
            'coordinate_size': [1920, 1080]}

    def status(self):
        with self.lock:
            return {'protocol': 1, 'session_id': self.session_id, 'monitoring': self.started,
                'control': self.owned, 'lease_seconds': round(max(0, self.lease_until-time.monotonic()), 1),
                'capture_error': self.capture_error, 'runtime': self.runtime,
                'frame': self.frame_metadata(self.frames[-1]) if self.frames else None,
                'latest_event_seq': self.sequence, 'pending_commands': self.commands.qsize(),
                'launch_id': self.launch_id,
                'dry_run': dry_run.snapshot(),
                'commands': list(COMMANDS)}

    def thread_stacks(self):
        """Read-only stack positions; omit frame locals and command payloads."""
        frames = sys._current_frames()
        return {'captured_at': time.time(), 'threads': [
            {'name': thread.name, 'daemon': thread.daemon, 'native_id': thread.native_id,
             'stack': traceback.format_list(traceback.extract_stack(frames[thread.ident])[-32:])}
            for thread in threading.enumerate() if thread.ident in frames]}

    def screenshot(self, frame_id=None, preview=False, jpeg=False):
        item = self.frame(frame_id)
        if not sensitive_capture.allows(item['image']):
            raise LiveError('截图暂不可用')
        target = self.adapter.target()
        if item['hwnd'] != target.get('hwnd') or item['geometry'] != target.get('geometry'):
            raise LiveError('窗口已改变，请等待新截图')
        key = (item['id'], preview, jpeg)
        with self.lock:
            cached = self.encoded_frames.get(key)
            if cached is not None:
                return cached, item['id']
        from src.diagnostics.recorder import private_frame
        frame = private_frame(item['image'])  # publish already owns a 1920x1080 frame.
        if preview:
            frame = cv2.resize(frame, (960, 540))
        ok, encoded = cv2.imencode('.jpg' if preview or jpeg else '.png', frame,
                                  [cv2.IMWRITE_JPEG_QUALITY, 85] if preview or jpeg
                                  else [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise LiveError('截图编码失败')
        data = encoded.tobytes()
        with self.lock:
            if not self.stop_event.is_set():
                self.encoded_frames[key] = data
                while len(self.encoded_frames) > 8:
                    self.encoded_frames.popitem(last=False)
        return data, item['id']

    def _monitor(self):
        next_snapshot = 0.0
        previous_target = None
        while not self.stop_event.is_set():
            try:
                target = self.adapter.target()
                # Refresh target changes immediately; ordinary frames need no task introspection.
                identity = (target.get('hwnd'), target.get('geometry'))
                if identity != previous_target or time.monotonic() >= next_snapshot:
                    observed_at = time.time()
                    snapshot = self.adapter.snapshot()
                    with self.lock:
                        self.runtime = {**snapshot, 'observed_at': observed_at}
                    previous_target = identity
                    next_snapshot = time.monotonic() + .25
                if not target.get('hwnd'):
                    with self.lock:
                        self.frames.clear()
                        self.encoded_frames.clear()
                    raise LiveError('请选择有效的游戏窗口')
                with self.lock:
                    if self.frames and (self.frames[-1]['hwnd'] != target['hwnd']
                            or self.frames[-1]['geometry'] != target.get('geometry')):
                        self.frames.clear()
                        self.encoded_frames.clear()
                captured = self.adapter.capture()
                if captured is not None:
                    self.publish(*captured)
                    with self.lock:
                        self.capture_error = ''
                elif not self.frames or self.frame()['hwnd'] != target['hwnd']:
                    raise LiveError('游戏截图暂不可用')
                elif time.time()-self.frame()['captured_at'] > 2:
                    raise LiveError('游戏截图已停滞，操作将拒绝过期画面')
            except Exception as error:
                with self.lock:
                    self.capture_error = str(error)
            with self.lock:
                expired = self.owned and time.monotonic() > self.lease_until
            if expired or (self.owned and not self.adapter.control_target_valid()):
                self.release('连接超时或窗口改变')
            self.stop_event.wait(self.interval)

    def release(self, reason='释放控制'):
        # Always invalidate queued operations, even when acquire is in progress.
        with self.lock:
            self.generation += 1
            self.command_cancel.set()
            was_owned = self.owned
            self.owned = False
            self.lease_until = 0
        try:
            self.adapter.release()
        except Exception as error:
            self.event('release_error', error=str(error))
            logging.getLogger('ok').error('实时调试释放输入失败：%s', error)
        if was_owned:
            self.event('control_released', reason=reason)
            logging.getLogger('ok').info('实时调试已释放控制：%s', reason)

    def submit(self, command):
        if not isinstance(command, dict) or not isinstance(command.get('op'), str):
            raise LiveError('指令必须包含op')
        if not self.started or self.stop_event.is_set():
            raise LiveError('实时监控已停止')
        # Reject invalid input before it can affect ownership or enter the queue.
        self._validate(command)
        with self.lock:
            key = command.get('request_id', uuid.uuid4().hex)
            if not isinstance(key, str) or not 1 <= len(key) <= 80:
                raise LiveError('request_id无效')
            if key in self.jobs:
                if self.jobs[key]['command'] != command:
                    raise LiveError('request_id已用于另一条指令')
                return self.job(key)
            job = {'id': key, 'state': 'queued', 'command': dict(command),
                   'submitted_at': time.time(), 'generation': self.generation}
            self.jobs[key] = job
            try:
                self.commands.put_nowait(key)
            except queue.Full:
                self.jobs.pop(key)
                raise LiveError('操作队列已满')
            # Never evict jobs still running or waiting.
            while len(self.jobs) > 100:
                oldest = next((k for k, v in self.jobs.items()
                               if v['state'] in ('done', 'error', 'cancelled')), None)
                if oldest is None:
                    break
                self.jobs.pop(oldest)
            return self.job(key)

    def job(self, key):
        with self.lock:
            if key not in self.jobs:
                raise LiveError('未找到指令')
            return {k: v for k, v in self.jobs[key].items() if k not in ('command', 'generation')}

    def cancel(self, key):
        should_release = False
        with self.lock:
            job = self.jobs.get(key)
            if job is None:
                raise LiveError('未找到指令')
            if job['state'] == 'queued':
                job['state'] = 'cancelled'
            elif job['state'] == 'running':
                should_release = True
        if should_release:
            # Release outside self.lock: release() logs to 'ok', whose LiveLog
            # handler acquires LiveLog.lock -> self.lock (AB-BA deadlock if inverted).
            self.release('取消正在执行的指令')
        return self.job(key)

    def _validate(self, c):
        op = c['op']
        if op not in COMMANDS:
            raise LiveError('不支持的指令')
        if op in ('click', 'drag', 'scroll', 'key', 'action', 'action_once'):
            number(c.get('hwnd'), 1, 2**64, 'hwnd')
            number(c.get('frame_id'), 1, 2**53, 'frame_id')
        if op in ('click', 'drag', 'scroll'):
            number(c.get('x'), 0, 1919, 'x')
            number(c.get('y'), 0, 1079, 'y')
        if op == 'drag':
            number(c.get('end_x'), 0, 1919, 'end_x')
            number(c.get('end_y'), 0, 1079, 'end_y')
        if op in ('click', 'drag', 'key', 'action', 'action_once'):
            number(c.get('duration', .08), .01, 2, 'duration')
        if op == 'click' and c.get('button', 'left') not in ('left', 'right', 'middle'):
            raise LiveError('不支持的鼠标按钮')
        if op == 'scroll':
            number(c.get('amount'), -10, 10, 'amount')
        if op == 'key':
            from src.controls.hotkey_settings import validate_hotkey
            if not validate_hotkey('key', c.get('key'))[0]:
                raise LiveError('按键无效')
        if op in ('action', 'action_once') and not supported_action(self.adapter, c.get('action')):
            raise LiveError('不支持的游戏动作')
        if op == 'acquire' and c.get('mode', 'gamepad') not in ('messages', 'gamepad'):
            raise LiveError('操作方式必须是messages或gamepad')
        if op.startswith('task_') and not isinstance(c.get('task'), str):
            raise LiveError('请指定任务class')
        if op == 'task_resume_anchor' and (c['task'] != 'App_Bagel' or 'app' in c):
            raise LiveError('锚点接手仅支持 App_Bagel')
        if op == 'task_patrol_route' or 'route' in c:
            if (op != 'task_patrol_route' or c['task'] != 'App_WorldPatrol'
                    or 'app' in c or c.get('guard') or not valid_route_id(c.get('route'))):
                raise LiveError('单条路线需指定 App_WorldPatrol 和完整的巡逻路线 ID')
            if sum(item['id'] == c['route'] for item in patrol_catalog()) != 1:
                raise LiveError('巡逻路线不存在或编号重复')
        if op == 'task_resume_squad':
            if c['task'] not in ('App_WitheredDomain', 'App_LostVoid', 'App_ShiyuDefense') or 'app' in c:
                raise LiveError('编队接手仅支持 App_WitheredDomain、App_LostVoid 和 App_ShiyuDefense')
            if not isinstance(c.get('squad_from'), str) or not c['squad_from']:
                raise LiveError('请先运行同一任务并在出战前中止')
        start = op == 'task_start' or op in _TRIALS
        if 'app' in c and (not start or not isinstance(c['app'], str)
                           or not re.fullmatch(r'[a-z][a-z0-9_]{1,40}', c['app'])):
            raise LiveError('app应为task_start的应用ID')
        if 'stop_before' in c:
            nodes = c['stop_before']
            if (not start or not isinstance(nodes, list) or len(nodes) > 20
                    or not all(isinstance(n, str) and 0 < len(n) <= 40 and n == n.strip() for n in nodes)):
                raise LiveError('stop_before应为task_start的节点名称列表')
        if 'guard' in c and (op not in _TRIALS or type(c['guard']) is not bool):
            raise LiveError('guard 仅供 task_run 使用，值为布尔类型')
        if c.get('guard'):
            try:
                guards.profile(c['task'], c.get('app'))
            except ValueError as exc:
                raise LiveError(str(exc)) from exc
        if 'patrol_near' in c and (op != 'analyze' or 'bagel_map' in c or not valid_patrol_near(c['patrol_near'])):
            raise LiveError('patrol_near 仅用于巡逻定位，需要路线编号、横坐标、纵坐标和正整数半径')
        if 'bagel_map' in c and (op != 'analyze' or c['bagel_map'] not in ('雅努斯幻境', '城郊幻境', '黑水基地')):
            raise LiveError('bagel_map 仅支持分析已知贝果地图')
        if op == 'analyze' and 'roi' in c:
            if not isinstance(c['roi'], list) or len(c['roi']) != 4:
                raise LiveError('roi应为[x,y,width,height]')
            x, y, w, h = c['roi']
            number(x, 0, 1919, 'roi.x'); number(y, 0, 1079, 'roi.y')
            number(w, 1, 1920-x, 'roi.width'); number(h, 1, 1080-y, 'roi.height')

    def _fresh_frame(self, c, *, require_control=True):
        if require_control and not self.owned:
            raise _FrameRejected('请先接管控制')
        try:
            item = self.frame(c['frame_id'])
        except LiveError as exc:
            raise _FrameRejected(str(exc)) from exc
        target = self.adapter.target()
        if (item['hwnd'] != c['hwnd'] or item['hwnd'] != target['hwnd']
                or item['geometry'] != target.get('geometry')
                or require_control and not self.adapter.control_target_valid()
                or time.time()-item['captured_at'] > 3):
            raise _FrameRejected('画面过期、窗口或分辨率已改变，请重新截图')
        return item

    def _execute(self, c, generation):
        op = c['op']
        if op == 'release':
            self.release()
            return {'released': True}
        if op in ('acquire', 'action_once'):
            if self.owned:
                raise LiveError('已经接管，请先释放后再切换方式')
            single = op == 'action_once'
            if single:
                self._fresh_frame(c, require_control=False)
            self.command_cancel.clear()
            result = (self.adapter.acquire('gamepad', idle_only=True) if single
                      else self.adapter.acquire(c.get('mode', 'gamepad')))
            with self.lock:
                if self.generation != generation or self.stop_event.is_set():
                    self.adapter.release()
                    raise LiveError('接管已取消')
                self.owned = True
                self.lease_until = time.monotonic()+LEASE_SECONDS
            if single:
                # 一个串行作业内复查原帧、操作和释放。调用端中途断开也会释放。
                try:
                    response = self._execute({**c, 'op': 'action'}, generation)
                    response['gamepad_type'] = result['gamepad_type']
                    if 'gamepad_fallback' in result:
                        response['gamepad_fallback'] = result['gamepad_fallback']
                    return response
                finally:
                    self.release('单步结束')
            logging.getLogger('ok').info('实时调试接管控制，已停止自动任务；方式：%s', c.get('mode', 'gamepad'))
            return result
        if op == 'heartbeat':
            with self.lock:
                if not self.owned:
                    raise LiveError('未接管控制')
                self.lease_until = time.monotonic()+LEASE_SECONDS
            return {'lease_seconds': LEASE_SECONDS}
        if op == 'analyze':
            item = self.frame(c.get('frame_id'))
            target = self.adapter.target()
            if item['hwnd'] != target.get('hwnd') or item['geometry'] != target.get('geometry'):
                raise LiveError('画面过期，请等待新截图')
            if time.time()-item['captured_at'] > 3:
                raise _AnalysisExpired('画面过期，请等待新截图')
            result = self.adapter.analyze(item['image'], c, item['source_size'])
            return {'frame': self.frame_metadata(item), **result}
        if op.startswith('task_'):
            demo = (c['task'] == 'BattleDemoTask' and op == 'task_run'
                    and not any(c.get(k) for k in ('app', 'stop_before', 'guard')))
            if ((op in _TRIALS or c.get('stop_before'))
                    and not (demo or c['task'].startswith('App_') or c['task'] == 'OneDragonDailyTask')):
                raise LiveError('单次运行支持应用、一条龙或单场战斗演示，演示不支持断点')
            if self.owned:
                self.release('操作自动任务')
            kwargs = {'app': c['app']} if c.get('app') else {}
            if op != 'task_start' and op not in _TRIALS:
                result = self.adapter.task(c['task'], op[5:], **kwargs)
                if op == 'task_stop':
                    dry_run.end_run(owner=c['task'], pending_only=True)
                return result
            snapshot = self.adapter.snapshot()
            if snapshot.get('current_task') or snapshot.get('pending_tasks'):
                raise LiveError('已有任务运行或等待启动')
            nodes = set(c.get('stop_before') or ())
            resume_anchor = op == 'task_resume_anchor'
            if resume_anchor:
                nodes.add('零携带入场')
            if c.get('guard') or resume_anchor:
                nodes.update(guards.profile(c['task'], c.get('app')))
            launch_id = uuid.uuid4().hex
            owner = c['task'] if nodes or op in _TRIALS else None
            squad_from = None
            if op == 'task_resume_squad':
                squad_from = c['squad_from']
                if not squad_from or squad_from != self.launch_id:
                    raise LiveError('出战断点已过期')
                if c['task'] == 'App_WitheredDomain':
                    nodes.update(('购买', '鸣徽催化', '下一步'))
                elif c['task'] == 'App_ShiyuDefense':
                    nodes.update(('选择配队', '多间-出战', '多间-选择房间'))
                else:
                    nodes.update(('矩阵行动-开始挑战', '下一步', '选择预备编队', '恢复电量',
                                  '选择调查战略', '前往零号空洞-入口'))
            dry_run.set_stop_before(nodes, owner=owner, launch_id=launch_id, resume_anchor=resume_anchor,
                                    squad_from=squad_from, route=c.get('route'))
            try:
                result = self.adapter.task(c['task'], 'start', **kwargs)
            except Exception:
                dry_run.end_run(owner=c['task'], pending_only=True)
                raise
            with self.lock:
                self.launch_id = launch_id
                if op in _TRIALS:
                    return {**result, 'launch_id': self.launch_id, 'stop_before': sorted(nodes)}
            return result
        frame = self._fresh_frame(c)
        with self.lock:
            self.lease_until = time.monotonic()+LEASE_SECONDS
        if op == 'action':
            c = {**c, 'captured_at': frame['captured_at']}
        result = self.adapter.input(c, self.command_cancel)
        if isinstance(result, InterruptedAction):
            return dict(delivered=False, partial=True, pressed_count=result.pressed_count,
                        requested_count=result.requested_count, game_accepted='动作中途结束，请核对新画面',
                        coordinate_size=[1920, 1080])
        return {'delivered': result is not False, 'game_accepted': '需查看后续画面确认',
                'coordinate_size': [1920, 1080]}

    def _worker(self):
        while not self.stop_event.is_set():
            try:
                key = self.commands.get(timeout=.1)
            except queue.Empty:
                continue
            with self.lock:
                job = self.jobs[key]
                if job['state'] == 'cancelled':
                    continue
                # 释放手柄时取消原租约中排队的操作。只读分析独立核验截图的新鲜度和目标。
                if time.time()-job['submitted_at'] > 5 or (
                        job['generation'] != self.generation and job['command']['op'] != 'analyze'):
                    job.update(state='cancelled', error='指令已过期或控制状态已改变')
                    continue
                job['state'] = 'running'
            try:
                result = self._execute(job['command'], job['generation'])
                with self.lock:
                    job.update(state='done', result=result, finished_at=time.time())
            except Exception as error:
                with self.lock:
                    job.update(state='error', error=str(error), finished_at=time.time())
                    if isinstance(error, _FrameRejected):
                        job['input_sent'] = False
                    if isinstance(error, _AnalysisExpired):
                        job['frame_expired'] = True
            self.event('command_result', job=self.job(key), op=job['command']['op'])
            op = job['command']['op']
            logger = logging.getLogger('ok')
            if job['state'] == 'error':
                from src.diagnostics.error_report import sanitize_text
                logger.warning('实时调试指令失败：%s，%s', op, sanitize_text(job['error']))
            elif op in ('action', 'action_once', 'acquire', 'release', 'heartbeat'):
                logger.debug('实时调试指令完成：%s', op)
            else:
                logger.info('实时调试指令完成：%s', op)

    def _handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def reply(self, code, value, mime='application/json; charset=utf-8', frame_id=None):
                data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                if frame_id is not None:
                    self.send_header('X-Frame-Id', str(frame_id))
                self.end_headers()
                self.wfile.write(data)

            def authorized(self):
                auth = self.headers.get('Authorization', '')
                host = self.headers.get('Host', '')
                if (self.headers.get('Origin') or self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site')
                        or host != f'127.0.0.1:{service.server.server_port}'
                        or not auth.isascii() or not hmac.compare_digest(auth, 'Bearer '+service.token)):
                    self.reply(403, {'error': '仅接受本机已认证调试客户端'})
                    return False
                return True

            def do_GET(self):
                if not self.authorized():
                    return
                try:
                    url = urlsplit(self.path)
                    query = parse_qs(url.query)
                    if url.path == '/status':
                        self.reply(200, service.status())
                    elif url.path == '/guards':
                        self.reply(200, guards.profiles())
                    elif url.path == '/patrol-routes':
                        self.reply(200, {'routes': patrol_catalog()})
                    elif url.path == '/threads':
                        self.reply(200, service.thread_stacks())
                    elif url.path == '/events':
                        self.reply(200, service.event_list(int(query.get('after', ['0'])[0])))
                    elif url.path.startswith('/jobs/'):
                        self.reply(200, service.job(url.path.split('/')[-1]))
                    elif url.path in ('/frame.png', '/frame.jpg', '/preview.jpg'):
                        frame_id = int(query['id'][0]) if 'id' in query else None
                        data, frame_id = service.screenshot(frame_id, url.path == '/preview.jpg',
                                                            url.path == '/frame.jpg')
                        self.reply(200, data, 'image/jpeg' if url.path.endswith('jpg') else 'image/png', frame_id)
                    else:
                        self.reply(404, {'error': '接口不存在'})
                except ValueError as error:  # 含 LiveError
                    self.reply(409, {'error': str(error)})
                except Exception as error:
                    self.reply(500, {'error': str(error)})

            def do_POST(self):
                if not self.authorized():
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 1 <= length <= 8192 or self.headers.get('Content-Type') != 'application/json':
                        raise LiveError('仅支持不超过8192字节的JSON请求')
                    body = json.loads(self.rfile.read(length))
                    if self.path == '/commands':
                        self.reply(202, service.submit(body))
                    elif self.path == '/release':
                        service.release('紧急释放')
                        self.reply(200, {'released': True})
                    elif self.path.startswith('/cancel/'):
                        self.reply(200, service.cancel(self.path.split('/')[-1]))
                    else:
                        self.reply(404, {'error': '接口不存在'})
                except (ValueError, TypeError) as error:  # 含 LiveError
                    self.reply(400, {'error': str(error)})
                except Exception as error:
                    self.reply(500, {'error': str(error)})

        return Handler
