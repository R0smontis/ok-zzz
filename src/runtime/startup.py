"""Standalone GUI startup: runtime directories, diagnostics and game window guards."""
import functools
import logging
import sys
import time
from pathlib import Path

import win32gui

logger = logging.getLogger('ok')


def runtime_directory():
    import os
    return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'ok-zzz'


def prepare_client_directory():
    """Live clients must not install assets, migrate settings or start a second engine."""
    import os
    if not getattr(sys, 'frozen', False):
        return prepare_source_directory()
    if sys.stderr is None or sys.stdout is None:
        ensure_output_streams(os.devnull)
    root = runtime_directory()
    if root.is_dir():
        os.chdir(root)
    return root


def prepare_runtime_directory():
    """Keep installed binaries read-only; seed per-user resources before imports."""
    import os
    import shutil

    if not getattr(sys, 'frozen', False):
        return None
    installation = Path(sys.executable).resolve().parent
    work = runtime_directory()
    work.mkdir(parents=True, exist_ok=True)
    if sys.stderr is None or sys.stdout is None:
        ensure_output_streams(work / 'logs/startup.log')
    from src.runtime.bundle import seed_resources
    seed_resources(installation, work)
    # Configs are copied only when absent, including settings from older releases.
    # Bundled assets refresh on upgrade; downloaded models remain untouched.
    for folder in ('config', 'configs', 'assets', 'icons', 'i18n'):
        source = installation / folder
        if not source.is_dir():
            continue
        for original in source.rglob('*'):
            if not original.is_file():
                continue
            target = work / folder / original.relative_to(source)
            if target.exists():
                if folder in ('config', 'configs'):
                    continue
                old, new = target.stat(), original.stat()
                if old.st_size == new.st_size and old.st_mtime_ns == new.st_mtime_ns:
                    continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
    from onedragon.utils import os_utils
    os_utils.set_work_dir(work)
    os.chdir(work)
    return work


def prepare_source_directory():
    """Make source execution resolve Config files from the repository root."""
    if getattr(sys, 'frozen', False):
        return None
    root = Path(__file__).resolve().parents[2]
    import os
    os.chdir(root)
    return root


def ensure_output_streams(output_path=None):
    # Windowed PyInstaller bootloaders intentionally provide no stdio handles.
    # Dependencies still print and create StreamHandlers during initialization.
    if output_path is None and sys.stdout is not None and sys.stderr is not None:
        return
    path = Path(output_path or 'logs/startup.log')
    path.parent.mkdir(parents=True, exist_ok=True)
    # Libraries keep references to this stream. Rotate before handing it out,
    # never replace an arbitrary --check-package-output file.
    if path.name == 'startup.log' and path.parent.name == 'logs':
        try:
            if path.exists() and path.stat().st_size >= 4 * 1024 * 1024:
                path.replace(path.with_suffix('.log.1'))
        except OSError:
            # A second running instance can still own the file on Windows.
            pass
    stream = path.open('a', encoding='utf-8', buffering=1)
    if output_path is not None or sys.stdout is None:
        sys.stdout = stream
    if output_path is not None or sys.stderr is None:
        sys.stderr = stream


def _started_window_min_size(controller):
    """Use the app's configured capture minimum, falling back to the framework's."""
    from src.runtime.window_resolution import should_check_standard_resolution

    fallback = getattr(controller, 'STARTED_WINDOW_MIN_SIZE', (100, 100))
    if not should_check_standard_resolution():
        return fallback
    config = getattr(controller, 'config', None) or {}
    supported = config.get('supported_resolution') or {}
    configured = supported.get('min_size') if hasattr(supported, 'get') else None
    if configured:
        try:
            width, height = int(configured[0]), int(configured[1])
        except (IndexError, KeyError, TypeError, ValueError):
            pass
        else:
            if width > 0 and height > 0:
                return width, height
    return fallback


def _started_window_target(hwnd_window):
    """Return (hwnd, client width, client height) once the window can be captured.

    Hidden and minimized windows still have a client rect, so they must be rejected
    explicitly; the game creates a small hidden client area before its real window appears.
    Foreground state is deliberately irrelevant: background capture is supported.
    """
    hwnd = getattr(hwnd_window, 'hwnd', 0)
    if not hwnd:
        return None
    try:
        if not win32gui.IsWindow(hwnd):
            return None
        if not win32gui.IsWindowVisible(hwnd):
            return None
        if win32gui.IsIconic(hwnd):
            return None
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
    except Exception as error:
        logger.debug(f'cannot use started window {hwnd}: {error}')
        return None
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    return hwnd, width, height


def _wait_until_started_window_stable(controller):
    from ok import og
    from ok.core.events import communicate

    wait_until = time.monotonic() + controller.start_timeout
    stable_target = None
    stable_since = None
    min_width, min_height = _started_window_min_size(controller)

    while not controller.exit_event.is_set():
        hwnd_window = getattr(getattr(og, 'device_manager', None), 'hwnd_window', None)
        target = None
        if hwnd_window is not None:
            hwnd_window.do_update_window_size()
            target = _started_window_target(hwnd_window)
        if target is not None and target[1] >= min_width and target[2] >= min_height:
            now = time.monotonic()
            if target != stable_target:
                logger.info(f'waiting for started window to stabilize, hwnd {target[0]} '
                            f'client {target[1]}x{target[2]}')
                stable_target = target
                stable_since = now
            elif now - stable_since >= controller.STARTED_WINDOW_STABLE_SECONDS:
                logger.info(f'started window stable for {controller.STARTED_WINDOW_STABLE_SECONDS}s: '
                            f'hwnd {target[0]} client {target[1]}x{target[2]}')
                return True
        else:
            stable_target = None
            stable_since = None

        remaining_time = wait_until - time.monotonic()
        if remaining_time <= 0:
            communicate.starting_emulator.emit(True, controller.tr('Start game timeout!'), 0)
            return False
        time.sleep(controller.STARTED_WINDOW_POLL_INTERVAL)
    return False


def install_started_window_guard():
    """Refuse to hand hidden or minimized startup windows to the capture backend."""
    from ok.core.start_controller import StartController

    current = StartController._wait_until_started_window_stable
    if getattr(current, '_zzz_started_window_guard', False):
        return

    @functools.wraps(current)
    def wait_until_started_window_stable(controller):
        return _wait_until_started_window_stable(controller)

    wait_until_started_window_stable._zzz_started_window_guard = True
    StartController._wait_until_started_window_stable = wait_until_started_window_stable
