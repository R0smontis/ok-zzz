"""Low-rate, in-memory incident evidence. No input hooks, discovery, or uploads."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import traceback
import weakref


class SensitiveCaptureGuard:
    """Suppress diagnostic copies, not recognition, across overlapping login/capture threads."""

    def __init__(self):
        # GC inside allows() can run an older frame's discard callback on this same thread.
        self._lock = threading.RLock()
        self._depth = 0
        self._generation = 0
        self._frames = {}

    def begin(self):
        with self._lock:
            self._depth += 1
            self._generation += 1

    def end(self):
        with self._lock:
            self._depth -= 1
            self._generation += 1

    def capture_token(self):
        with self._lock:
            return self._generation

    def allows(self, frame=None, token=None):
        with self._lock:
            reference = self._frames.get(id(frame)) if frame is not None else None
            if (self._depth or token is not None and token != self._generation
                    or reference is not None and reference() is frame):
                if frame is not None and reference is None:
                    key = id(frame)

                    def discard(reference):
                        with self._lock:
                            if self._frames.get(key) is reference:
                                del self._frames[key]

                    try:
                        self._frames[key] = weakref.ref(frame, discard)
                    except TypeError:
                        pass
                return False
            return True


sensitive_capture = SensitiveCaptureGuard()

WINDOW_SECONDS = 300
SAMPLE_SECONDS = 2
MAX_FRAME_BYTES = 512 * 1024
MAX_RAW_FRAME_BYTES = 32 * 1024 * 1024
MAX_AUTO_REPORTS = 10
MAX_AUTO_REPORT_BYTES = 256 * 1024 * 1024
# In particular, never retain OCR text, typed text, call arguments, or physical keystrokes.
EVENT_FIELDS = frozenset((
    'task', 'operation', 'node', 'stage', 'phase', 'state', 'status', 'action', 'source',
    'reason', 'evidence', 'entry', 'previous', 'event', 'warning', 'response', 'allowed',
    'fallback_reason', 'attack_hud_visible', 'operator_running', 'passive', 'was_running',
    'duration', 'elapsed_seconds', 'model', 'provider', 'device', 'fallback', 'confidence',
    'target_reticle', 'enemy_health_bar', 'message', 'level', 'event_kind', 'sequence',
))


def compact_details(details):
    """Bound work and retained values; unknown/free-form input fields are not evidence."""
    result = {}
    for key in EVENT_FIELDS:
        value = details.get(key)
        if value is None or isinstance(value, (bool, int)):
            if key in details:
                result[key] = value
        elif isinstance(value, float):
            if math.isfinite(value):
                result[key] = round(value, 4)
        elif isinstance(value, str):
            result[key] = value[:240]
    return result


def system_snapshot():
    """Nonblocking counters only; never enumerate processes or start a GPU utility."""
    result = {'time': time.time()}
    try:
        import psutil
        process = psutil.Process()
        memory = psutil.virtual_memory()
        with process.oneshot():
            cpu = process.cpu_times()
            result.update(cpu_percent=psutil.cpu_percent(interval=None),
                          memory={'total': memory.total, 'available': memory.available,
                                  'percent': memory.percent},
                          process={'pid': process.pid, 'rss': process.memory_info().rss,
                                   'threads': process.num_threads(),
                                   'cpu_user_seconds': cpu.user, 'cpu_system_seconds': cpu.system})
    except (ImportError, OSError):
        result['counters_available'] = False
    except Exception as exc:
        # psutil's platform-specific AccessDenied/NoSuchProcess do not inherit OSError.
        result['counters_error'] = type(exc).__name__
    inference = sys.modules.get('src.runtime.inference')
    if inference is not None:
        result['recognition'] = inference.runtime_status()
        adapter = getattr(inference, 'directml_adapter', None)
        if adapter is not None and adapter.cache_info().currsize:
            # Calling an already populated lru_cache does not perform DXGI discovery.
            result['gpu'] = adapter()
    return result


@dataclass(eq=False)
class Keyframe:
    monotonic: float
    time: float
    source: str
    shape: tuple
    raw: object = field(default=None, repr=False)
    image: bytes | None = field(default=None, repr=False)
    error: str | None = None
    ready: threading.Event = field(default_factory=threading.Event, repr=False)


@dataclass(frozen=True)
class IncidentSnapshot:
    start: float
    end: float
    events: tuple
    frames: tuple
    performance: tuple
    dropped: dict


class IncidentCollector:
    """Keep 300 seconds at 0.5 keyframes/s, with independent byte/count limits.

    The observer only hands off a bounded frame reference. Resizing, masking, encoding,
    and performance sampling run on this collector's worker, not the capture/task thread.
    Frozen snapshots share immutable JSON/encoded bytes with the rolling history.
    """

    def __init__(self, *, enabled=True, window=WINDOW_SECONDS, sample_interval=SAMPLE_SECONDS,
                 max_events=6000, max_event_bytes=24 * 1024 * 1024,
                 max_frame_bytes=80 * 1024 * 1024, clock=time.monotonic, wall_clock=time.time):
        if window <= 0 or sample_interval <= 0 or min(max_events, max_event_bytes, max_frame_bytes) <= 0:
            raise ValueError('Incident limits must be positive')
        self.enabled = enabled
        self.window, self.sample_interval = window, sample_interval
        self.max_events, self.max_event_bytes = max_events, max_event_bytes
        self.max_frame_bytes = max_frame_bytes
        self.max_frames = math.ceil(window / sample_interval) + 2
        self.clock, self.wall_clock = clock, wall_clock
        self._lock = threading.Lock()
        self._events, self._frames, self._performance = deque(), deque(), deque()
        self._event_bytes = self._frame_bytes = 0
        self._next_frame = self._next_performance = 0
        self._event_second, self._second_events = -1, 0
        self._event_times = {}
        self._dropped = {'events': 0, 'frames': 0}
        self._queue = queue.Queue(maxsize=2)
        self._stop = threading.Event()
        self._worker = None

    def start(self):
        with self._lock:
            self.enabled = True
            self._stop.clear()
            self._start_worker()

    def _start_worker(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name='incident-sampler', daemon=False)
            self._worker.start()

    def close(self, timeout=10):
        with self._lock:
            self.enabled = False
            self._stop.set()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        return worker is None or not worker.is_alive()

    def _prune(self, now):
        cutoff = now - self.window
        while self._events and (self._events[0][0] < cutoff or len(self._events) > self.max_events
                                or self._event_bytes > self.max_event_bytes):
            self._event_bytes -= len(self._events.popleft()[1])
        while self._frames and (self._frames[0].monotonic < cutoff or len(self._frames) > self.max_frames
                                or self._frame_bytes > self.max_frame_bytes):
            self._frame_bytes -= len(self._frames.popleft().image or b'')
        while self._performance and self._performance[0][0] < cutoff:
            self._performance.popleft()

    def record(self, kind, **details):
        if not self.enabled or kind in ('user_input', 'observed_injected_input'):
            return
        now = self.clock()
        kind = str(kind)[:80]
        with self._lock:
            # At most 16 records per second preserves the full time window even during
            # noisy recognition/input loops. Per-kind throttling happens before JSON work.
            second = int(now)
            if second != self._event_second:
                self._event_second, self._second_events = second, 0
            key = (kind, str(details.get('task', ''))[:80])
            if self._second_events >= 16 or now - self._event_times.get(key, -math.inf) < .5:
                self._dropped['events'] += 1
                return
            self._second_events += 1
            self._event_times[key] = now
            if len(self._event_times) > 128:
                self._event_times = {k: v for k, v in self._event_times.items() if now - v < 1}
            from src.diagnostics.error_report import sanitize_config
            item = {'type': kind, 'time': self.wall_clock(), **compact_details(details)}
            line = json.dumps(sanitize_config(item), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            # All records are individually bounded as well as the whole history.
            if len(line) > 4096 or len(line) > self.max_event_bytes:
                self._dropped['events'] += 1
                return
            self._events.append((now, line))
            self._event_bytes += len(line)
            self._prune(now)

    def observe(self, frame, *, captured_at=None, source='ok-script'):
        if not self.enabled or frame is None or not sensitive_capture.allows(frame):
            return None
        now = self.clock()
        if now < self._next_frame:
            return None
        if (getattr(frame, 'ndim', 0) != 3 or frame.shape[2] != 3
                or frame.nbytes > MAX_RAW_FRAME_BYTES or not frame.size):
            return None
        with self._lock:
            if not self.enabled or now < self._next_frame:
                return None
            self._next_frame = now + self.sample_interval
            sample = Keyframe(now, self.wall_clock() if captured_at is None else captured_at,
                              str(source)[:40], tuple(frame.shape), raw=frame)
            try:
                self._queue.put_nowait(sample)
            except queue.Full:
                self._dropped['frames'] += 1
                return None
            self._frames.append(sample)
            self._prune(now)
            self._start_worker()
        return sample

    @staticmethod
    def _encode(frame):
        import cv2
        from src.runtime.frame_geometry import mask_uid
        height, width = frame.shape[:2]
        scale = min(1, 854 / width, 480 / height)
        image = (cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                            interpolation=cv2.INTER_AREA) if scale < 1 else frame.copy())
        mask_uid(image)
        ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 65])
        if not ok or encoded.nbytes > MAX_FRAME_BYTES:
            raise ValueError('Incident keyframe encoding exceeded its limit')
        return encoded.tobytes()

    def _run(self):
        try:
            while not self._stop.is_set() or not self._queue.empty():
                now = self.clock()
                if self.enabled and now >= self._next_performance:
                    self._next_performance = now + 5
                    try:
                        sample = system_snapshot()
                        with self._lock:
                            self._performance.append((now, sample))
                            self._prune(now)
                    except Exception:
                        pass
                try:
                    frame = self._queue.get(timeout=.1)
                except queue.Empty:
                    continue
                try:
                    encoded = self._encode(frame.raw)
                    with self._lock:
                        frame.image = encoded
                        if frame in self._frames:
                            self._frame_bytes += len(encoded)
                            self._prune(self.clock())
                except Exception as exc:
                    frame.error = type(exc).__name__
                    with self._lock:
                        self._dropped['frames'] += 1
                finally:
                    frame.raw = None
                    frame.ready.set()
                    self._queue.task_done()
        finally:
            with self._lock:
                self._worker = None

    def freeze(self):
        now, wall = self.clock(), self.wall_clock()
        with self._lock:
            self._prune(now)
            return IncidentSnapshot(wall - self.window, wall, tuple(line for _, line in self._events),
                                    tuple(self._frames), tuple(item for _, item in self._performance),
                                    dict(self._dropped))

    @property
    def usage(self):
        with self._lock:
            self._prune(self.clock())
            return {'events': len(self._events), 'event_bytes': self._event_bytes,
                    'frames': len(self._frames), 'frame_bytes': self._frame_bytes,
                    'pending_frames': self._queue.qsize(), **{f'dropped_{k}': v for k, v in self._dropped.items()}}


collector = IncidentCollector(enabled=False)


def write_incident(folder, snapshot, secrets=()):
    """Called only by a report writer; snapshotting itself performs no disk I/O."""
    from src.diagnostics.error_report import sanitize_config, sanitize_text
    folder = Path(folder) / 'incident'
    (folder / 'frames').mkdir(parents=True, exist_ok=True)

    def write_json(name, value):
        text = json.dumps(sanitize_config(value, secrets), ensure_ascii=False, indent=2, default=str)
        (folder / name).write_text(text, encoding='utf-8')

    lines = '\n'.join(json.dumps(sanitize_config(json.loads(line), secrets), ensure_ascii=False)
                      for line in snapshot.events)
    (folder / 'events.jsonl').write_text(lines + ('\n' if lines else ''), encoding='utf-8')
    frames = []
    for index, frame in enumerate(snapshot.frames):
        # Usually already encoded. An in-flight sampled reference is finished by the sampler,
        # never copied or encoded on the caller's task/UI thread.
        frame.ready.wait(2)
        item = {'time': frame.time, 'source': frame.source, 'shape': frame.shape}
        if frame.image is not None:
            name = f'frames/{index:04d}.jpg'
            (folder / name).write_bytes(frame.image)
            item['image'] = name
        else:
            item['error'] = frame.error or 'sampler_pending'
        frames.append(item)
    write_json('frames.json', frames)
    write_json('system.json', system_snapshot())
    write_json('window.json', {'start': snapshot.start, 'end': snapshot.end,
                               'seconds': snapshot.end - snapshot.start, 'dropped': snapshot.dropped})
    performance = '\n'.join(json.dumps(sanitize_config(item, secrets), ensure_ascii=False, default=str)
                            for item in snapshot.performance)
    (folder / 'performance.jsonl').write_text(performance, encoding='utf-8')
    # Stack formatting captures no locals, environment, command lines, or user input.
    stacks = ''.join(f'\nThread {ident}\n' + ''.join(traceback.format_stack(stack, limit=64))
                     for ident, stack in list(sys._current_frames().items())[:128])
    (folder / 'threads.log').write_text(sanitize_text(stacks, secrets), encoding='utf-8')


def prune_auto_reports(root, keep=MAX_AUTO_REPORTS, max_bytes=MAX_AUTO_REPORT_BYTES):
    """Count ZIPs and interrupted writes; never remove an unmarked/manual report."""
    reports = Path(root) / 'debug' / 'reports'
    folders = [marker.parent for marker in reports.glob('*-incident/automatic-incident.json')]

    def modified(folder):
        archive = folder.with_suffix('.zip')
        return (archive if archive.is_file() else folder / 'automatic-incident.json').stat().st_mtime

    used = 0
    for index, folder in enumerate(sorted(folders, key=modified, reverse=True)):
        archive = folder.with_suffix('.zip')
        size = (archive.stat().st_size if archive.is_file() else 0)
        size += sum(path.stat().st_size for path in folder.rglob('*') if path.is_file())
        used += size
        if index >= keep or used > max_bytes:
            archive.unlink(missing_ok=True)
            shutil.rmtree(folder)


def install_incident_collection(root, *, enabled=True, auto_package=True, version=None):
    """Project startup policy; both collection and local auto-packaging can be disabled."""
    from src.diagnostics.error_report import build_report, registry
    if enabled:
        collector.start()
    else:
        collector.enabled = False

    def package(failure):
        prune_auto_reports(root, keep=MAX_AUTO_REPORTS - 1)
        try:
            failure.archive = build_report(failure, root, version=version, automatic=True)
            failure.incident = None
        finally:
            prune_auto_reports(root)

    registry.set_auto_package(package if enabled and auto_package else None)
