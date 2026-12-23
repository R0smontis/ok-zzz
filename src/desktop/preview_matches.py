"""Short-lived, normalized match rectangles for the desktop thumbnail only."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

import cv2

from src.diagnostics.incident import sensitive_capture

_lock = Lock()
_boxes = OrderedDict()
_session = None
_until = 0.0


def enable_matches(hwnd):
    global _session, _until
    now = monotonic()
    current = (hwnd, sensitive_capture.capture_token()) if hwnd else None
    with _lock:
        if _session != current or now >= _until:
            _boxes.clear()
            _session = current
        _until = now + 1.0 if hwnd else 0.0


def match_session():
    # Snapshot before recognition so slow matches cannot cross preview sessions.
    session = _session
    return session if session and monotonic() < _until else None


def record_match(session, ctx, screen, result, crop=None):
    if session is None or session is not _session or result is None:
        return
    try:
        hwnd, token = session
        # The selected capture provider is authoritative. Do not search for or activate windows.
        if (ctx.controller.game_win.window_provider() != hwnd or not sensitive_capture.allows(token=token)
                or not sensitive_capture.allows(screen)):
            return
        h, w = screen.shape[:2]
        x = int(result.x) + (max(0, crop.x1) if crop else 0)
        y = int(result.y) + (max(0, crop.y1) if crop else 0)
        x2, y2 = min(w, x + int(result.w)), min(h, y + int(result.h))
        x, y = max(0, x), max(0, y)
        if x >= x2 or y >= y2:
            return
        rect = (x / w, y / h, x2 / w, y2 / h)
        with _lock:
            now = monotonic()
            if session is _session and now < _until:
                _boxes[rect] = now + 1.0
                _boxes.move_to_end(rect)
                if len(_boxes) > 32:
                    _boxes.popitem(last=False)
    except Exception:
        # Preview availability must never change recognition or click results.
        return


def draw_matches(image, hwnd):
    with _lock:
        session = match_session()
        if not session or session[0] != hwnd or not sensitive_capture.allows(token=session[1]):
            return
        now = monotonic()
        boxes = [box for box, expiry in _boxes.items() if now < expiry]
    h, w = image.shape[:2]
    for x1, y1, x2, y2 in boxes:
        p1 = min(w - 1, round(x1 * w)), min(h - 1, round(y1 * h))
        p2 = min(w - 1, round(x2 * w)), min(h - 1, round(y2 * h))
        cv2.rectangle(image, p1, p2, (92, 235, 64), 1, cv2.LINE_AA)
