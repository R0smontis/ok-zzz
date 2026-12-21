"""Live-monitor actions and preview on the existing debug sidebar page."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy
from qfluentwidgets import PrimaryPushButton, PushButton, ComboBox, BodyLabel, FluentIcon
from ok import og


class LiveDebugPanel(QWidget):
    IDLE_TEXT = '监控默认关闭'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = None
        self.last_frame = 0
        self.start_error = ''
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        buttons = QHBoxLayout()
        self.start_button = PrimaryPushButton(FluentIcon.PLAY, '开始监控', self)
        self.mode = ComboBox(self)
        self.mode.addItems(['手柄后台', '窗口消息后台'])
        self.acquire_button = PushButton('停止自动任务并接管', self)
        self.release_button = PushButton('释放控制', self)
        self.stop_button = PushButton('停止监控', self)
        self.status_label = BodyLabel(self.IDLE_TEXT, self)
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        buttons.addWidget(self.status_label, 1)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        layout.addLayout(buttons)
        control_buttons = QHBoxLayout()
        for widget in (self.mode, self.acquire_button, self.release_button):
            control_buttons.addWidget(widget)
        control_buttons.addStretch(1)
        layout.addLayout(control_buttons)
        self.preview = QLabel(self)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(120)
        self.preview.setMaximumHeight(270)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.preview.hide()
        layout.addWidget(self.preview)
        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.stop)
        self.acquire_button.clicked.connect(self.acquire)
        self.release_button.clicked.connect(self.release)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self._set_controls(False, False)
        self.timer.start()
        # Off by default; started from this page, by --live-debug, or by an agent's request file.
        from src.live.request import requested_at_launch
        if self._in_app() and (requested_at_launch() or self._take_request()):
            self.start()

    def _set_controls(self, started, owned):
        self.start_button.setEnabled(not started)
        self.start_button.setVisible(not started)
        self.stop_button.setEnabled(started)
        self.stop_button.setVisible(started)
        self.acquire_button.setEnabled(started and not owned)
        self.release_button.setEnabled(started and owned)
        for control in (self.mode, self.acquire_button, self.release_button):
            control.setVisible(started)
        self.mode.setEnabled(not owned)

    @staticmethod
    def _in_app():
        return callable(getattr(getattr(og, 'my_app', None), 'window_hwnd', None))

    @staticmethod
    def live_folder():
        from onedragon.utils import os_utils
        return Path(os_utils.get_work_dir()) / 'debug/live'

    def _take_request(self):
        from src.live.request import take_request
        try:
            return take_request(self.live_folder())
        except Exception:
            return False

    def start(self):
        if self.service is not None and self.service.started:
            return
        from src.live.service import LiveDebugService
        from src.live.runtime import GameRuntime, GuiCalls
        self.start_error = ''
        try:
            self.gui = GuiCalls(self)
            adapter = GameRuntime(og.my_app, self.gui)
            self.service = LiveDebugService(adapter, self.live_folder())
            adapter.service = self.service
            self.service.start()
            og.my_app.live_debug = self.service
            og.executor._live_debug = self.service
        except Exception as error:
            self.service = None
            self._set_controls(False, False)
            self.start_error = f'实时监控启动失败：{error}'
            self.status_label.setText(self.start_error)
            return
        self.refresh()

    def stop(self):
        if self.service is not None:
            self.service.stop()
        self.preview.clear()
        self.last_frame = 0
        self.refresh()

    def acquire(self):
        try:
            self.service.submit({'op': 'acquire', 'mode': 'gamepad' if self.mode.currentIndex() == 0 else 'messages'})
        except Exception as error:
            self.status_label.setText(str(error))

    def release(self):
        if self.service is not None:
            self.service.release('用户释放控制')
        self.refresh()

    def refresh(self):
        service = self.service
        started = service is not None and service.started
        if not started and self._in_app() and self._take_request():
            self.start()  # start() refreshes again with the new service.
            return
        self._set_controls(started, started and service.owned)
        if not started:
            self.preview.hide()
            self.status_label.setText(self.start_error or (self.IDLE_TEXT if service is None else '监控已停止'))
            return
        status = service.status()
        frame = status['frame']
        self.status_label.setText(('已接管控制' if status['control'] else '只读监控') +
            f' · {service.url}\n' + (status['capture_error'] or
            (f'画面 #{frame["id"]} · {frame["source_size"][0]}×{frame["source_size"][1]} · '
             f'帧龄 {frame["age_seconds"]} 秒' if frame else '等待游戏画面')))
        # Show command failures in-place without modal interruptions.
        errors = [e for e in service.event_list()['events'] if e['kind'] == 'command_result'
                  and e['job']['state'] == 'error']
        if errors:
            self.status_label.setToolTip(errors[-1]['job']['error'])
            if __import__('time').time()-errors[-1]['time'] < 10:
                self.status_label.setText(self.status_label.text()+'\n'+errors[-1]['job']['error'])
        # Hidden pages keep monitoring, but need no JPEG/Qt preview work.
        if (self.isVisible() and not self.window().isMinimized()
                and frame and frame['id'] != self.last_frame):
            try:
                data, frame_id = service.screenshot(frame['id'], preview=True)
                image = QImage.fromData(data)
                self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                    max(120, self.width()-24), 270, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.preview.show()
                self.last_frame = frame_id
            except Exception:
                self.preview.clear()
                self.preview.hide()
