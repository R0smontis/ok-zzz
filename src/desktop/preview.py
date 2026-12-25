"""Read-only game thumbnails for the desktop workspace."""
import base64
import logging
import threading
import time

import cv2
from ok import og

from src.controls.capture_compat import _window_shown, blank_frame
from src.desktop.preview_matches import draw_matches, enable_matches
from src.diagnostics.incident import sensitive_capture
from src.diagnostics.recorder import install_frame_observer, recorder
from src.runtime.frame_geometry import bgra_view, mask_uid

# A visible pane can keep a validated frame across slow dialogue / map polling.
# Closing the pane and timing out a PrintWindow call are independent of task FPS.
_VIEW_TIMEOUT = 2.5
_FRAME_MAX_AGE = 4.
_IDLE_TIMEOUT = 1.5
_IDLE_INTERVAL = .3


def _source(executor):
    try:
        method = executor.method
        if getattr(method, 'name', None) not in ('BitBlt', 'Windows Graphics Capture'):
            return None
        window = getattr(method, 'hwnd_window', None)
        hwnd = getattr(window, 'hwnd', 0)
        if not hwnd or og.my_app.window_hwnd() != hwnd or not method.connected():
            return None
        if method.name == 'Windows Graphics Capture' and method.capture_hwnd != hwnd:
            return None
        return method, hwnd, window.width, window.height
    except Exception:
        # The selected device can be torn down during either frame acquisition or polling.
        return None


def _idle(executor):
    if (recorder.active or getattr(getattr(og.app, 'start_controller', None), 'starting', False)
            or getattr(getattr(executor, '_live_debug', None), 'started', False)):
        return False
    return executor.paused or (executor.current_task is None and not any(
        t.enabled for t in executor.get_all_tasks()))


def _offscreen(source):
    """Use only the memory-DC PrintWindow path. Never touch the task's capture session."""
    from ok.device.capture_methods import bitblt_utils

    capture = bitblt_utils.capture_by_bitblt
    if getattr(capture, '_zzz_offscreen', False) is not True:
        return None
    method, hwnd, width, height = source
    window = method.hwnd_window
    signature = window.capture_target_signature
    x, y = window.real_x_offset, window.real_y_offset
    if not x and not y:
        x, y = bitblt_utils.get_crop_point(window.window_width, window.window_height, width, height)
    width, height = window.real_width or width, window.real_height or height
    if min(x, y) < 0 or min(width, height) <= 10 or window.hwnd != hwnd:
        return None
    context = bitblt_utils.BitBltCtxDummy()
    try:
        frame = capture(context, hwnd, width, height, x, y, True)
    finally:
        bitblt_utils.clean_up_bitblt(context)
    if (signature != window.capture_target_signature or frame is None
            or frame.shape != (height, width, 4) or blank_frame(frame)):
        return None
    return frame


class _Preview:
    """One reference to an approved frame. No image processing on the task thread."""
    latest = worker = session = None
    until = boxes_since = 0

    def __init__(self):
        self._launch_lock = threading.Lock()
        self._task_revision = 0
        self._idle_retry_at = 0.
        self.encoded = None
        self._rate_start = 0
        self._rate_count = 0
        self._rate = None

    def metrics(self, executor=None):
        self.expire()
        latest = self.latest
        if (latest is None or self.session != (latest[0], latest[2])
                or not sensitive_capture.allows(latest[1], latest[2])):
            return None
        if executor is not None and (latest[0] != _source(executor) or not _window_shown(latest[0][1])
                                     or (latest[4] and not _idle(executor))):
            return None
        h, w = latest[1].shape[:2]
        if latest[4]:
            return dict(width=w, height=h, fps=None, idleFps=self._rate)
        return dict(width=w, height=h, fps=self._rate)

    def expire(self):
        now = time.monotonic()
        latest = self.latest
        if now >= self.until:
            self.latest = self.session = self.encoded = None
        elif latest is not None and now - latest[3] > _FRAME_MAX_AGE:
            self.latest = self.encoded = None

    def source(self, executor):
        self.expire()
        return _source(executor) if self.session else None

    def observe(self, executor, source, frame, token, *, idle_revision=None):
        if (source is not None and frame is not None and source == self.source(executor)
                and self.session == (source, token)):
            if idle_revision is None:
                self._task_revision += 1
            elif self._task_revision != idle_revision:
                return
            now = time.monotonic()
            previous = self.latest
            # Only count newly accepted frames. Idle PrintWindow has a separate rate.
            idle = idle_revision is not None
            if previous is None or previous[4] != idle:
                self._rate_start, self._rate_count, self._rate = now, 0, None
            else:
                self._rate_count += 1
                span = now - self._rate_start
                if span >= 1:
                    self._rate = round(self._rate_count / span, 1)
                    self._rate_count, self._rate_start = 0, now
            self.encoded = None
            self.latest = (source, frame, token, now, idle)
            self._idle_retry_at = now + _IDLE_INTERVAL if idle else 0.

    def request_idle(self, executor):
        # PrintWindow can stall. Never wait on the Flutter channel or hold any task lock.
        with self._launch_lock:
            if time.monotonic() < self._idle_retry_at or (self.worker is not None and self.worker.is_alive()):
                return
            self.worker = threading.Thread(target=self._capture, args=(executor, self.session),
                                           name='GameThumbnail', daemon=True)
            self.worker.start()

    def _capture(self, executor, session):
        fallback = None
        try:
            source, token = session
            method, hwnd, _, _ = source
            window = method.hwnd_window
            signature = window.capture_target_signature
            revision = self._task_revision

            def current(frame=None):
                return (self.session is session and revision == self._task_revision
                        and sensitive_capture.allows(frame, token) and _idle(executor)
                        and _window_shown(hwnd) and signature == window.capture_target_signature
                        and source == self.source(executor))

            if not current():
                return
            started = time.monotonic()
            frame = _offscreen(source)
            if not current(frame):
                return
            if frame is None and method.name == 'Windows Graphics Capture':
                # A normal desktop process can receive WGC but no PrintWindow image from
                # an elevated game. Keep the task's frame queue and locks entirely separate.
                from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
                fallback = WindowsGraphicsCaptureMethod(window)
                while current() and fallback.connected() and fallback.capture_hwnd == hwnd:
                    started = time.monotonic()
                    frame = fallback.get_frame()
                    if not current(frame) or fallback.capture_hwnd != hwnd:
                        return
                    if frame is None or blank_frame(frame) or time.monotonic() - started > _IDLE_TIMEOUT:
                        break
                    self.observe(executor, source, frame, token, idle_revision=revision)
                    if fallback.exit_event.wait(_IDLE_INTERVAL):
                        return
                if self.session is session:
                    self._idle_retry_at = time.monotonic() + _IDLE_TIMEOUT
                return
            if frame is None or time.monotonic() - started > _IDLE_TIMEOUT:
                # Transient blank frames can occur during loading. Back off, then recover.
                self._idle_retry_at = time.monotonic() + _IDLE_TIMEOUT
                return
            self.observe(executor, source, frame, token, idle_revision=revision)
        except Exception:
            if session is self.session:
                self._idle_retry_at = time.monotonic() + _IDLE_TIMEOUT
            logging.getLogger(__name__).debug('Game thumbnail unavailable', exc_info=True)
        finally:
            if fallback is not None:
                fallback.close()


def _draw_boxes(image, source_size, since):
    screenshot = getattr(og.ok, 'screenshot', None)
    sx, sy = image.shape[1] / source_size[1], image.shape[0] / source_size[0]
    now = time.time()
    # ok-script stores colors in RGBA and rectangles in capture coordinates.
    for boxes, stamp, color in getattr(screenshot, 'ui_dict', {}).copy().values():
        if stamp < since or not 0 <= now - stamp <= .8:
            continue
        for box in boxes:
            p1 = round(box.x * sx), round(box.y * sy)
            p2 = round((box.x + box.width) * sx), round((box.y + box.height) * sy)
            cv2.rectangle(image, p1, p2, color[2::-1], 1, cv2.LINE_AA)


def thumbnail(executor, show_boxes: bool) -> str | None:
    """Called only while visible. Never call executor.frame, which can resume acquisition."""
    preview = vars(executor).get('_desktop_preview')
    if preview is None:
        install_frame_observer(executor)
        preview = executor._desktop_preview = _Preview()
    source = _source(executor)
    if source is None or not _window_shown(source[1]) or not sensitive_capture.allows():
        enable_matches(0)
        preview.latest = preview.session = preview.encoded = None
        return None
    hwnd = source[1]
    enable_matches(hwnd if show_boxes else 0)
    preview.expire()
    preview.until = time.monotonic() + _VIEW_TIMEOUT
    session = source, sensitive_capture.capture_token()
    if preview.session != session:
        preview.latest = preview.encoded = None
        preview.session = session
        preview.boxes_since = time.time()
        preview._idle_retry_at = 0.
    latest = preview.latest
    idle = _idle(executor)
    if idle:
        preview.request_idle(executor)
    if latest is None:
        return None
    target, frame, token, stamp, was_idle = latest
    if ((was_idle and not idle) or source != target or time.monotonic() - stamp > _FRAME_MAX_AGE
            or not sensitive_capture.allows(frame, token)):
        return None
    # Overlays expire independently of the source. Only the plain JPEG can be reused.
    cached = preview.encoded
    if not show_boxes and cached is not None and cached[0] == stamp:
        return cached[1]
    h, w = frame.shape[:2]
    scale = min(480 / w, 300 / h, 1)
    packed = bgra_view(frame)
    image = cv2.resize(frame if packed is None else packed,
                       (max(1, round(w * scale)), max(1, round(h * scale))))
    if image.shape[2] == 4:
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    if show_boxes:
        _draw_boxes(image, frame.shape, preview.boxes_since)
        draw_matches(image, hwnd)
    mask_uid(image)
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if (ok and source == _source(executor) and _window_shown(hwnd)
            and (not was_idle or _idle(executor)) and sensitive_capture.allows(frame, token)):
        encoded = base64.b64encode(data).decode('ascii')
        if not show_boxes and latest is preview.latest:
            preview.encoded = (stamp, encoded)
        return encoded
    return None
