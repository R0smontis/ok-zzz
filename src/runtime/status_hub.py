"""Thread-safe compact runtime status and a project-side StartCard augmentation."""
from dataclasses import dataclass
from functools import wraps
import threading
import time


@dataclass(frozen=True)
class RuntimeStatus:
    sequence: int
    updated_at: float
    kind: str
    message: str
    task: str = ''
    phase: str = ''
    state: str = ''


class StatusHub:
    """Listeners run on publisher/polling threads; Qt consumers must poll/queue instead."""

    def __init__(self, *, interval=.25, clock=time.monotonic):
        self.interval, self.clock = interval, clock
        self._lock = threading.Lock()
        self._latest = None
        self._pending = None
        self._times = {}
        self._listeners = []
        self._sequence = 0
        self._pinned = None
        self._pinned_until = 0.0

    def snapshot(self):
        listeners = ()
        with self._lock:
            pending = self._pending
            if pending is not None:
                kind, message, task, phase, state, observed = pending
                now = self.clock()
                if now - self._times.get((kind, task), -float('inf')) >= self.interval:
                    self._sequence += 1
                    self._latest = RuntimeStatus(self._sequence, observed, kind, message, task, phase, state)
                    self._times[(kind, task)] = now
                    self._pending = None
                    listeners = tuple(self._listeners)
            latest = self._latest
        self._notify(listeners, latest)
        return latest

    @staticmethod
    def _notify(listeners, status):
        for listener in listeners:
            try:
                listener(status)
            except Exception:
                pass

    def subscribe(self, listener):
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

        def unsubscribe():
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)
        return unsubscribe

    def publish(self, kind, message, *, task='', phase='', state='', pin_seconds=0.0):
        """发布一条状态；``pin_seconds`` 大于 0 时钉在状态栏短暂保留。"""
        if not message:
            return None
        now = self.clock()
        kind, message = str(kind)[:80], str(message).replace('\n', ' ')[:140]
        task, phase, state = (str(value or '')[:60] for value in (task, phase, state))
        try:
            pin = max(0.0, float(pin_seconds or 0.0))
        except (TypeError, ValueError):
            pin = 0.0
        with self._lock:
            previous = self._latest
            key = (kind, task)
            same = previous is not None and (
                previous.kind, previous.message, previous.task, previous.phase, previous.state
            ) == (kind, message, task, phase, state)
            if same:
                if pin > 0 and previous is not None:
                    self._pinned = previous
                    self._pinned_until = now + pin
                self._pending = None
                return None
            if pin <= 0 and now - self._times.get(key, -float('inf')) < self.interval:
                # Do not lose a one-off final phase merely because it arrived inside the
                # throttle interval. The GUI's bounded-rate poll flushes the latest value.
                self._pending = (kind, message, task, phase, state, now)
                return None
            self._pending = None
            self._times[key] = now
            if len(self._times) > 128:
                self._times = {k: v for k, v in self._times.items() if now - v < self.interval}
            self._sequence += 1
            status = RuntimeStatus(self._sequence, now, kind, message, task, phase, state)
            self._latest = status
            if pin > 0:
                self._pinned = status
                self._pinned_until = now + pin
            listeners = tuple(self._listeners)
        self._notify(listeners, status)
        return status

    def current(self):
        """状态栏当前应显示的状态：未过期的钉选状态优先于普通最新日志。"""
        with self._lock:
            pinned = self._pinned
            if pinned is not None and self.clock() >= self._pinned_until:
                self._pinned = None
                pinned = None
        return pinned if pinned is not None else self.snapshot()

    def clear(self):
        with self._lock:
            self._latest = None
            self._pending = None
            self._times.clear()
            self._pinned = None
            self._pinned_until = 0.0


status_hub = StatusHub()


def _executor():
    from ok import og
    return getattr(og, 'executor', None)


def _on_gui_thread(card):
    from PySide6.QtCore import QThread
    return QThread.currentThread() == card.thread()


def _queue_update(card):
    from PySide6.QtCore import QTimer
    # The context overload executes in the card's thread, including when called by a worker.
    QTimer.singleShot(0, card, card.update_status)


def _flag(owner, name, default=False):
    value = getattr(owner, name, default)
    if callable(value):
        try:
            value = value()
        except Exception:
            return bool(default)
    return bool(value)


def _active_status(card, executor):
    """Whether the latest runtime status may remain visible on the status bar."""
    bar = getattr(card, 'status_bar', None)
    hidden = _flag(bar, 'isHidden', _flag(bar, 'hidden', False))
    if executor is None or _flag(executor, 'paused') or hidden:
        return False
    # Keep the last useful status through the framework's disconnected/done state;
    # clearing StatusHub is the explicit transition to a plain title.
    return True


def _start_timer(card):
    from PySide6.QtCore import QTimer
    timer = QTimer(card)
    timer.setInterval(250)

    def refresh():
        latest = status_hub.current()
        sequence = latest.sequence if latest is not None else None
        if (sequence != getattr(card, '_zzz_status_sequence', None)
                or _active_status(card, _executor()) != getattr(card, '_zzz_status_active', None)):
            card.update_status()

    timer.timeout.connect(refresh)
    timer.start()
    return timer


def _augment_start_card(start_card):
    original = start_card.update_status
    if getattr(original, '_zzz_runtime_status', False):
        return

    @wraps(original)
    def update_status(card, *args, **kwargs):
        if not _on_gui_thread(card):
            _queue_update(card)
            return None
        # Keep all framework window/capture/task/pause decisions (including hide/show and
        # state icons). Only append to the title the framework just chose.
        bar = card.status_bar
        title_label = bar.titleLabel
        if title_label.text() == getattr(card, '_zzz_status_title', None):
            bar.setTitle(card._zzz_status_base)
        result = original(card, *args, **kwargs)
        if getattr(card, '_zzz_status_timer', None) is None:
            card._zzz_status_timer = _start_timer(card)
        latest = status_hub.current()
        card._zzz_status_sequence = latest.sequence if latest is not None else None
        card._zzz_status_base = title_label.text()
        card._zzz_status_active = _active_status(card, _executor())
        card._zzz_status_title = None
        if latest is not None and card._zzz_status_active:
            card._zzz_status_title = f'{title_label.text()} · {latest.message}'
            bar.setTitle(card._zzz_status_title)
        return result

    update_status._zzz_runtime_status = True
    start_card.update_status = update_status


def install_start_card_status():
    """Install before StartCard construction from the existing logging startup hook."""
    from ok.ui.qt.start.StartCard import StartCard
    _augment_start_card(StartCard)
