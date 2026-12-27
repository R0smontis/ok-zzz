"""The desktop application owns the task engine and a single, local Flutter client."""
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading


def executable():
    root = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
    for folder in ('flutter_ui', 'desktop/build/windows/x64/runner/Release'):
        path = root / folder / 'ok_zzz.exe'
        if path.is_file():
            return path
    raise FileNotFoundError('缺少 Flutter 界面，请先运行 tools/build_desktop.ps1')


def _serve(server, token, bridge, process, done):
    try:
        server.settimeout(.5)
        while process.poll() is None and not done.is_set():
            try:
                sock, _ = server.accept()
            except TimeoutError:
                continue
            with sock, sock.makefile('rb') as reader:
                sock.settimeout(3)
                try:
                    if not secrets.compare_digest(reader.readline(128).strip(), token.encode()):
                        continue
                except OSError:
                    continue
                server.close()
                sock.settimeout(None)
                while not done.is_set():
                    data = reader.readline(2 ** 20)
                    if not data:
                        return
                    try:
                        result = bridge.call(json.loads(data))
                        reply = json.dumps({'value': result}, ensure_ascii=False, default=str, allow_nan=False)
                    except Exception as error:
                        logging.getLogger(__name__).exception('桌面操作失败')
                        reply = json.dumps({'error': str(error) or '操作失败'})
                    sock.sendall((reply + '\n').encode('utf8'))
                return
    except (ConnectionError, OSError):
        logging.getLogger(__name__).debug('桌面连接关闭', exc_info=True)
    finally:
        done.set()


def create_engine(config):
    from ok import OK
    from src.controls.win32_compat import prepare_window_search
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['ok-zzz'])
    # Closing the transparent game layer must not quit the Flutter host.
    app.setQuitOnLastWindowClosed(False)
    from src.desktop.appearance import appearance
    from PySide6.QtCore import QLocale
    config.pop('gui', None)
    language = appearance()['language']
    prepare_window_search()
    # ok-script's external UI mode skips its own tray notifier. Flutter owns the tray.
    config.update(locale=QLocale.system().name() if language == 'Auto' else language,
                  use_gui=False, web_runtime=True)
    engine = OK(config)
    # Keep local diagnostics on the framework signal without dispatching to external channels.
    headless = engine.headless_app
    if headless.overlay_state()['boxes']:
        from src.desktop.game_overlay import prepare_game_overlay
        prepare_game_overlay(engine)
    if headless.notification_manager is not None:
        headless.notification_manager.stop()
        headless.notification_manager = None
    return app, engine


def run(config, *, first_setup=None):
    from PySide6.QtCore import QTimer
    from src.desktop.bridge import Desktop
    exe = executable()
    app, engine = create_engine(config)
    done = threading.Event()
    process = bridge = None
    try:
        bridge = Desktop(engine)
        bridge.first_setup = first_setup
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen(1)
            token = secrets.token_urlsafe(32)
            env = dict(os.environ, OKZZZ_UI_PORT=str(server.getsockname()[1]), OKZZZ_UI_TOKEN=token)
            process = subprocess.Popen([str(exe)], env=env, cwd=exe.parent)
            threading.Thread(target=_serve, args=(server, token, bridge, process, done),
                             name='FlutterUI', daemon=True).start()
            engine.start_runtime()
            bridge.poll_monitor(launch=True)
            monitor_timer = QTimer()
            monitor_timer.timeout.connect(bridge.poll_monitor)
            monitor_timer.start(500)
            timer = QTimer()
            def tick():
                if bridge.restart_for_admin or bridge.updates.restart or done.is_set() or engine.exit_event.is_set() or process.poll() is not None:
                    app.quit()
                else:
                    bridge.hotkey()
            timer.timeout.connect(tick)
            timer.start(80)
            return app.exec()
    finally:
        done.set()
        engine.quit()
        if process and process.poll() is None:
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                process.terminate()
        if bridge is not None:
            if bridge.restart_for_admin:
                # Never swap the executable beneath an elevated process that is taking over.
                bridge.updates.automatic = False
            bridge.updates.close()
