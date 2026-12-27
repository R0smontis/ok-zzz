# -*- coding: utf-8 -*-
"""ok-zzz 全局单例（ok-script my_app）。

持有 ZzzContext（战斗引擎与应用框架装配点），并桥接 ok-script 运行时：
- OCR: og.app.executor.ocr_lib('default')（onnxocr）
- 截图: og.executor.next_frame / frame
- 应用注册: discover_factories(ctx)
"""
import threading

from ok import Logger
from ok import og

logger = Logger.get_logger(__name__)


class Globals:

    def __init__(self, exit_event):
        super().__init__()
        from src.controls.win32_compat import install_win32_compat
        install_win32_compat()
        from src.controls.capture_compat import install_capture_compat
        install_capture_compat()
        headless = getattr(og.app, 'headless', False) is True
        from src.runtime.logging_bridge import install_runtime_logging
        install_runtime_logging()
        from src.tasks.task_presentation import install_task_name_compat
        install_task_name_compat()
        if not headless:
            from src.controls.interaction import install_interaction_labels
            from src.tasks.option_widgets import install_option_widgets
            from src.tasks.desktop_ui import install_desktop_ui
            install_interaction_labels()
            install_option_widgets()
            install_desktop_ui()
        from src.runtime.gpu_ocr import install_gpu_ocr
        install_gpu_ocr()
        from src.runtime.startup import install_started_window_guard
        from src.runtime.game_launch import install_game_launch
        install_game_launch()
        install_started_window_guard()
        from src.runtime.window_resolution import install_window_resolution
        install_window_resolution()
        if not headless:
            from src.tasks.error_report_ui import install_error_reports
            install_error_reports()
        from src.runtime.game_discovery import install_game_discovery
        self._game_discovery_timer = install_game_discovery()
        self.exit_event = exit_event
        self._context = None
        self._context_lock = threading.Lock()
        self._context_callbacks = []
        self._shutdown_lock = threading.Lock()
        self._stopped = False
        from src.runtime.stage_watchdog import install as install_stage_watchdog
        self._stage_watchdog = install_stage_watchdog()
        if hasattr(exit_event, 'bind_stop'):
            exit_event.bind_stop(self)
        if headless:
            return
        self._stop_on_session_end()
        # 悬浮窗宿主必须在 GUI 主线程预建；录制节点跑在任务线程，首次录制前这里先碰一次。
        # Qt 不可用/无界面时内部静默不建，不影响启动。
        try:
            from src.tasks.bagel_recorder_overlay import prime_recorder_overlay_owner
            prime_recorder_overlay_owner()
        except Exception as error:
            logger.debug(f'预建贝果录制悬浮窗宿主跳过: {error}')

    def _stop_on_session_end(self):
        """Windows logoff/shutdown can end the process before the normal exit path runs."""
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            app.commitDataRequest.connect(lambda _manager: self._session_ending())

    def _session_ending(self):
        logger.info('Windows 正在注销或关机：停止任务并移除虚拟手柄')
        self.stop()

    def stop(self):
        """Framework ExitEvent callback; release inputs before captures are closed."""
        with self._shutdown_lock:
            if self._stopped:
                return
            self._stopped = True
            context = self._context
        for name in ('_stage_watchdog', 'live_debug'):
            service = getattr(self, name, None)
            if service is not None:
                try:
                    service.stop()
                except (OSError, RuntimeError) as error:
                    logger.warning(f'退出时停止 {name} 失败: {error}')
        executor = getattr(og, 'executor', None)
        for task in getattr(executor, 'trigger_tasks', ()):
            stop_engine = getattr(task, '_stop_engine', None)
            if callable(stop_engine):
                try:
                    stop_engine()
                except Exception as error:
                    logger.warning(f'退出时停止助手失败: {error}')
        if context is not None:
            self._close_context(context)
        from src.diagnostics.recorder import recorder
        from src.diagnostics.incident import collector
        from src.diagnostics.error_report import registry
        recorder.stop('程序退出', wait=True)
        collector.close()
        registry.close()
        from src.runtime.window_resolution import restore_game_window
        try:
            restore_game_window()
        except Exception as error:
            logger.warning(f'退出时恢复游戏分辨率失败: {error}')
        logger.info('程序退出清理完成：战斗输入、声音监听、调试录制、虚拟手柄与游戏分辨率已处理')

    # ------------------------------------------------------------------ #
    # ok-script 桥接
    # ------------------------------------------------------------------ #

    @staticmethod
    def _close_context(context):
        try:
            context.run_context.stop_running()
        except Exception as error:
            logger.warning(f'退出时停止任务失败: {error}')
        try:
            context.after_app_shutdown()
        except Exception as error:
            logger.warning(f'退出时清理上下文失败: {error}')
        controller = getattr(context, 'controller', None)
        if controller is not None:
            try:
                controller.disconnect_virtual_gamepad_bus()
            except Exception as error:
                logger.warning(f'退出时移除虚拟手柄失败: {error}')

    def _get_ocr_lib(self):
        """返回 ok-script 的 onnxocr 实例（供 OkOcrMatcher 惰性调用）。"""
        return og.executor.ocr_lib('default')

    def _frame_provider(self):
        """强制取新帧并返回 (截图时间, BGR 帧)，由控制器转换到 RGB。"""
        executor = og.executor
        from src.diagnostics.recorder import install_frame_observer
        install_frame_observer(executor)
        frame = executor.next_frame(time_out=12)
        if frame is None:
            from src.runtime.frozen_capture import CaptureUnavailable
            context = self._context
            if context is not None:
                context.auto_battle_context.stop_auto_battle()
                if context.controller is not None:
                    context.controller.cancel_inputs()
            raise CaptureUnavailable()
        return executor._last_frame_time, frame

    def _independent_frame(self):
        """取转向等辅助线程需要的新帧，保留任务的帧缓存和时间戳。"""
        from src.controls.capture_compat import _accept_captured_frame, _capture_frame_lock, capture_matches_selection
        executor = og.executor
        hwnd = self._window_provider()
        if not hwnd or executor is None:
            return None
        lock = _capture_frame_lock(executor)
        if not lock.acquire(blocking=False):
            return None
        try:
            method = executor.method
            if not capture_matches_selection(method, hwnd):
                return None
            signature = method.hwnd_window.capture_target_signature
            frame = method.get_frame()
            if (method is not executor.method or self._window_provider() != hwnd
                    or signature != method.hwnd_window.capture_target_signature
                    or not capture_matches_selection(method, hwnd)):
                return None
            return frame if _accept_captured_frame(executor, frame, method) else None
        finally:
            lock.release()

    def _window_provider(self):
        """Use the selected capture device; never rediscover a game by title."""
        manager = getattr(og, 'device_manager', None)
        if manager is None:
            return 0
        device = manager.get_preferred_device()
        if not device or device.get('device') != 'windows':
            return 0
        window = getattr(manager, 'hwnd_window', None)
        hwnd = getattr(window, 'hwnd', 0)
        return hwnd if hwnd and hwnd == device.get('real_hwnd') else 0

    def _sync_game_hotkeys(self, game_config):
        from src.config import key_config_option
        from src.controls.hotkey_settings import sync_hotkeys
        sync_hotkeys(og.global_config.get_config(key_config_option), game_config)
        from src.controls.interaction import background_mode_selected
        game_config._framework_background_mode = background_mode_selected()
        from src.controls.gamepad import bind_gamepad_desktop
        bind_gamepad_desktop(game_config, self._window_provider)

    def window_hwnd(self):
        """当前截图层选中的游戏窗口句柄（0 表示未选择）。"""
        return self._window_provider()

    def sync_game_hotkeys(self, game_config):
        """把界面上的键位设置同步到账号配置（任务启动时调用）。"""
        self._sync_game_hotkeys(game_config)

    def context_if_ready(self):
        """已初始化的 ZzzContext；未创建时返回 None，且不会触发创建。"""
        return self._context

    def when_context_ready(self, callback):
        """Run `callback(context)` now if the context exists, otherwise right after it is created.

        Startup registration must not build ZzzContext (and its battle engine) on the UI thread.
        """
        with self._context_lock:
            if self._stopped:
                return
            if self._context is None:
                self._context_callbacks.append(callback)
                return
            context = self._context
        callback(context)

    @property
    def context(self):
        """ZzzContext 惰性创建（需要 ok-script 完成设备初始化后调用）。

        GUI 线程与执行线程可能同时首次访问，双检加锁保证只创建一个实例。
        """
        context = self._context
        if context is not None:
            return context
        with self._context_lock:
            if self._context is None:
                if self._stopped:
                    raise RuntimeError('程序正在退出，无法创建游戏上下文')
                from zzz_od.application.app_registry import discover_factories
                from zzz_od.context.zzz_context import ZContext
                context = ZContext(
                    # 无界面模式先创建任务和上下文，再发布 executor。首次识别时才取 OCR 实例。
                    get_ocr_lib=self._get_ocr_lib,
                    frame_provider=self._frame_provider,
                    independent_frame_provider=self._independent_frame,
                    window_provider=self._window_provider,
                    game_config_sync=self._sync_game_hotkeys,
                )
                try:
                    discover_factories(context)
                    context.init()
                    if self._stopped:
                        raise RuntimeError('程序正在退出，无法创建游戏上下文')
                    self._adopt_game_path(context)
                    for callback in self._context_callbacks:
                        callback(context)
                    # 只在交接所有权时持有退出锁，退出线程无需等待耗时的资源初始化。
                    with self._shutdown_lock:
                        if self._stopped:
                            raise RuntimeError('程序正在退出，无法创建游戏上下文')
                        self._context = context
                    self._context_callbacks.clear()
                finally:
                    if self._context is not context:
                        self._close_context(context)
                logger.info('ZzzContext 已创建并完成应用注册')
            return self._context

    @staticmethod
    def _adopt_game_path(context):
        """Share the selected/detected executable with the account's launch config."""
        from src.runtime.game_discovery import configure_game_path, OPTION_NAME, PATH_KEY
        global_config = getattr(og, 'global_config', None)
        settings = global_config.get_config(OPTION_NAME) if global_config is not None else {}
        path = configure_game_path(getattr(og, 'device_manager', None),
            context.game_account_config, selected_path=settings.get(PATH_KEY, ''))
        if path:
            logger.info(f'已使用游戏路径：{path}')
