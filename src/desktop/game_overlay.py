"""Click-through recognition layer for the selected game, including background play."""
import logging
import time

import win32con
import win32gui
from ok.core.events import communicate
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from src.controls.capture_compat import _window_shown
from src.desktop.match_painter import paint_matches
from src.desktop.preview import _source, framework_matches
from src.desktop.preview_matches import game_matches
from src.diagnostics.incident import sensitive_capture


def prepare_game_overlay(engine):
    """Give ok-script's persisted boxes switch a desktop-specific view before it opens one."""
    app = engine.headless_app
    if app.overlay_window is None:
        app.overlay_window = GameOverlay(engine.task_executor)
        communicate.window.connect(app.overlay_window.update_overlay)


def _place(layer, hwnd, window, width, height):
    # Stay immediately above the game, below any windows covering it. Never
    # use HWND_TOPMOST or steal focus when the user is working in another app.
    x, y = win32gui.ClientToScreen(hwnd, (0, 0))
    ox, oy = window.get_capture_origin()
    x, y = x + ox - window.x, y + oy - window.y
    above = win32gui.GetWindow(hwnd, win32con.GW_HWNDPREV)
    flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
    if above == layer:
        if win32gui.GetWindowRect(layer) == (x, y, x + width, y + height):
            return
        flags |= win32con.SWP_NOZORDER
    elif not above or win32gui.GetWindowLong(above, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST:
        above = win32con.HWND_TOP
    win32gui.SetWindowPos(layer, above, x, y, width, height, flags)


class GameOverlay(QWidget):
    # ok-script may signal device changes on a capture thread.
    refresh_requested = Signal()

    def __init__(self, executor):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.executor = executor
        self.session = None
        self.marks = ()
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.refresh)
        self.refresh_requested.connect(self.refresh, Qt.ConnectionType.QueuedConnection)

    def set_boxes_enabled(self, enabled):
        if enabled:
            self.timer.start()
            self.refresh()
        else:
            self.timer.stop()
            self._clear()

    def update_overlay(self, *_):
        self.refresh_requested.emit()

    sync_source_window = update_overlay

    def close(self, wait=True):
        self.set_boxes_enabled(False)
        closed = super().close()
        self.deleteLater()
        return closed

    def _clear(self):
        game_matches.enable(0)
        self.session = None
        self.marks = ()
        self.hide()

    def refresh(self):
        if not self.timer.isActive():
            return
        try:
            source = _source(self.executor)
            if not source or not _window_shown(source[1]) or not sensitive_capture.allows():
                self._clear()
                return
            method, hwnd, w, h = source
            session = source, sensitive_capture.capture_token()
            if self.session != session:
                self._clear()
                self.session = session
                self.since = time.time()
            game_matches.enable(hwnd)
            marks = game_matches.snapshot(hwnd) + framework_matches(self.executor, source, self.since)
            if not marks:
                self.marks = ()
                self.hide()
                return
            if self.marks != marks:
                self.marks = marks
                self.update()
            if not self.isVisible():
                self.show()
            _place(int(self.winId()), hwnd, method.hwnd_window, w, h)
        except Exception:
            # Windows may destroy either handle while the game is being moved/restarted.
            self._clear()
            logging.getLogger(__name__).debug('Game overlay unavailable', exc_info=True)

    def paintEvent(self, event):
        if self.session and sensitive_capture.allows(token=self.session[1]):
            with QPainter(self) as painter:
                paint_matches(painter, self.width(), self.height(), self.marks)
