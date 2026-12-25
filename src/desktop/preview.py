"""Read-only game thumbnails for the desktop workspace."""
import base64
import logging
import threading
import time

import cv2
from ok import og

from src.controls.capture_compat import _window_shown, blank_frame, capture_matches_selection
from src.desktop.preview_matches import VIEW_TIMEOUT as _VIEW_TIMEOUT, enable_matches, result_label, snapshot_matches
from src.diagnostics.incident import sensitive_capture
from src.diagnostics.recorder import install_frame_observer, recorder
from src.runtime.frame_geometry import bgra_view, mask_uid

# A visible pane can keep a validated frame across slow dialogue / map polling.
# Closing the pane and timing out a PrintWindow call are independent of task FPS.
_FRAME_MAX_AGE = 4.
_IDLE_TIMEOUT = 1.5
_IDLE_INTERVAL = .3


def _source(executor):
    try:
        method = executor.method
        hwnd = og.my_app.window_hwnd()
        if not capture_matches_selection(method, hwnd):
            return None
        window = method.hwnd_window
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
            if self.session is not None:
                enable_matches(0)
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
            # Only count newly accepted frames. Idle capture has a separate rate.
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
        wgc = None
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
            if method.name == 'Windows Graphics Capture':
                # Keep the task's frame queue and locks entirely separate.
                from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
                wgc = WindowsGraphicsCaptureMethod(window)
                while current() and wgc.connected() and wgc.capture_hwnd == hwnd:
                    started = time.monotonic()
                    frame = wgc.get_frame()
                    if not current(frame) or wgc.capture_hwnd != hwnd:
                        return
                    if frame is None or blank_frame(frame) or time.monotonic() - started > _IDLE_TIMEOUT:
                        break
                    self.observe(executor, source, frame, token, idle_revision=revision)
                    if wgc.exit_event.wait(_IDLE_INTERVAL):
                        return
                if self.session is session:
                    self._idle_retry_at = time.monotonic() + _IDLE_TIMEOUT
                return
            started = time.monotonic()
            frame = _offscreen(source)
            if not current(frame):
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
            if wgc is not None:
                wgc.close()


def _ocr_source(source, token):
    method, hwnd, width, height = source
    return id(method), hwnd, width, height, token


def manual_ocr(executor, task):
    # Flutter requests (including thumbnail polls) are serialized. A full-screen
    # OCR call can outlast the preview lease. Bind its result to the capture
    # source so either view can still display it when polling resumes.
    source = _source(executor)
    token = sensitive_capture.capture_token()
    started = time.time()
    executor._desktop_ocr = None
    result = task.ocr(log=True, screenshot=True)
    if result and source and source == _source(executor) and sensitive_capture.allows(token=token):
        executor._desktop_ocr = _ocr_source(source, token), started
    return result


def framework_matches(executor, source, since, source_size=None):
    screenshot = getattr(og.ok, 'screenshot', None)
    h, w = source_size[:2] if source_size is not None else (source[3], source[2])
    if min(h, w) <= 0:
        return ()
    now = time.time()
    matches = []
    # ok-script stores colors in RGBA and rectangles in capture coordinates.
    for name, (boxes, stamp, color) in getattr(screenshot, 'ui_dict', {}).copy().items():
        if name == 'ocr' and '_desktop_ocr' in vars(executor):
            manual = executor._desktop_ocr
            if (not manual or manual[0] != _ocr_source(source, sensitive_capture.capture_token())
                    or stamp < manual[1] or not 0 <= now - stamp <= 4.):
                continue
        elif stamp < since or not 0 <= now - stamp <= .8 or name == 'ocr_zone':
            continue
        for box in boxes:
            confidence = getattr(box, 'confidence', None)
            if confidence is not None and confidence < 0:
                continue  # ok-script also publishes input markers here.
            rect = (box.x / w, box.y / h, (box.x + box.width) / w, (box.y + box.height) / h)
            if rect[2] > 1814 / 1920 and rect[3] > 1059 / 1080:
                continue
            label = result_label(getattr(box, 'name', None) or name, confidence)
            matches.append((rect, label, tuple(color[:3])))
    return tuple(matches)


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
    preview.expire()
    preview.until = time.monotonic() + _VIEW_TIMEOUT
    session = source, sensitive_capture.capture_token()
    if preview.session != session:
        enable_matches(0)
        preview.latest = preview.encoded = None
        preview.session = session
        preview.boxes_since = time.time()
        preview._idle_retry_at = 0.
    enable_matches(hwnd if show_boxes else 0)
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
    # Both sets of marks can change or expire between polls of the same frame.
    # Paint exactly the snapshots used for comparison, in their original order.
    layers = ()
    if show_boxes:
        layers = (framework_matches(executor, source, preview.boxes_since, frame.shape),
                  snapshot_matches(hwnd))
    key = stamp, layers
    cached = preview.encoded
    if cached is not None and cached[0] == key:
        if not show_boxes:
            return cached[1]
        encoded = cached[1]
    else:
        encoded = _encode_thumbnail(frame, layers)
    if (encoded and source == _source(executor) and _window_shown(hwnd)
            and (not was_idle or _idle(executor)) and sensitive_capture.allows(frame, token)):
        if latest is preview.latest:
            preview.encoded = (key, encoded)
        return encoded
    return None


def _encode_thumbnail(frame, layers):
    h, w = frame.shape[:2]
    scale = min(480 / w, 300 / h, 1)
    packed = bgra_view(frame)
    image = cv2.resize(frame if packed is None else packed,
                       (max(1, round(w * scale)), max(1, round(h * scale))))
    if image.shape[2] == 4:
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    if layers:
        from src.desktop.match_painter import paint_image
        for marks in layers:
            paint_image(image, marks)
    mask_uid(image)
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return base64.b64encode(data).decode('ascii') if ok else None
