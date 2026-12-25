"""Short-lived recognition results shared by independent desktop display targets."""
from collections import OrderedDict
from numbers import Real
from threading import Lock
from time import monotonic

from src.diagnostics.incident import sensitive_capture

_lock = Lock()
_LIMIT = 32
_LIFETIME = 1.0
# A slow OCR call can outlive a displayed result while its view is still active.
VIEW_TIMEOUT = 2.5


class _Matches:
    def __init__(self):
        self.session = None
        self.until = 0.
        self.boxes = OrderedDict()

    def enable(self, hwnd):
        current = (hwnd, sensitive_capture.capture_token()) if hwnd else None
        with _lock:
            now = monotonic()
            if self.session != current or now >= self.until:
                self.boxes.clear()
                self.session = current
            self.until = now + VIEW_TIMEOUT if hwnd else 0.

    def active(self, now):
        return self.session if now < self.until else None

    def snapshot(self, hwnd):
        with _lock:
            now = monotonic()
            session = self.active(now)
            if not session or session[0] != hwnd or not sensitive_capture.allows(token=session[1]):
                return ()
            while self.boxes and next(iter(self.boxes.values()))[0] <= now:
                self.boxes.popitem(last=False)
            return tuple((rect, label, (77, 255, 135)) for rect, (_, label) in self.boxes.items())


_preview = _Matches()
game_matches = _Matches()


def enable_matches(hwnd):
    _preview.enable(hwnd)


def snapshot_matches(hwnd):
    return _preview.snapshot(hwnd)


def match_session():
    # Capture both identities before recognition. Toggling one target must not
    # cancel a match in flight for the other or replay it on a new window.
    if _preview.session is None and game_matches.session is None:
        return None
    now = monotonic()
    preview, game = _preview.active(now), game_matches.active(now)
    return (preview, game) if preview or game else None


def result_label(text, confidence=None):
    text = ' '.join(text.split()) if isinstance(text, str) else ''
    if 'UID' in text.upper():
        return ''
    if len(text) > 32:
        text = text[:31] + '…'
    if isinstance(confidence, Real) and 0 <= confidence <= 1:
        return f'{text} {confidence:.0%}'.strip()
    return text


def record_match(session, ctx, screen, result, crop=None, label=None, *, anchor=None):
    if session is not None and result is not None:
        record_matches(session, ctx, screen, (result,), crop, label, anchor)


def record_matches(session, ctx, screen, results, crop=None, label=None, anchor=None):
    if session is None or not results:
        return
    try:
        hwnd = ctx.controller.game_win.window_provider()
        if not hwnd or not sensitive_capture.allows(screen):
            return
        h, w = screen.shape[:2]
        geometry = getattr(ctx.controller, 'frame_geometry', None) if anchor else None
        if geometry:
            from src.runtime.frame_geometry import FrameGeometry
            geometry = FrameGeometry(*geometry['source'], w, h)
        dx, dy = (max(0, crop.x1), max(0, crop.y1)) if crop else (0, 0)
        items = []
        for result in results[:_LIMIT]:
            x, y = int(result.x) + dx, int(result.y) + dy
            x2, y2 = min(w, x + int(result.w)), min(h, y + int(result.h))
            x, y = max(0, x), max(0, y)
            if geometry:
                # Map aligned combat HUD crops back to the original screen.
                x, y = geometry.ui_point(x, y, anchor=anchor)
                x2, y2 = geometry.ui_point(x2, y2, anchor=anchor)
            if x >= x2 or y >= y2 or (x2 > w * 1814 / 1920 and y2 > h * 1059 / 1080):
                continue
            text = result_label(label or getattr(result, 'data', None), getattr(result, 'confidence', None))
            items.append(((x / w, y / h, x2 / w, y2 / h), text))

        with _lock:
            now = monotonic()
            for target, key in zip((_preview, game_matches), session):
                if (key is None or key is not target.active(now) or hwnd != key[0]
                        or not sensitive_capture.allows(token=key[1])):
                    continue
                for rect, text in items:
                    target.boxes[rect] = now + _LIFETIME, text
                    target.boxes.move_to_end(rect)
                    if len(target.boxes) > _LIMIT:
                        target.boxes.popitem(last=False)
    except Exception:
        # Availability of the display must never change recognition or clicks.
        return


def draw_matches(image, hwnd):
    from src.desktop.match_painter import paint_image
    paint_image(image, snapshot_matches(hwnd))
