"""Bridge live debugging to selected game capture and background input."""
import threading
import time

import win32gui
from PySide6.QtCore import QObject, Signal, Slot
from ok import og

from src.live.run_settings import run_settings
from src.live.service import FRAME_INTERVAL, InterruptedAction, LiveError
from src.diagnostics.incident import sensitive_capture


def application_progress(run):
    """Give the monitor a small, consistent view of the innermost operation."""
    from src.diagnostics.error_report import sanitize_text
    from src.runtime import stage_watchdog
    app = run.current_application
    if app is None:
        last = getattr(run, 'last_run_result', None)
        if last is None:
            return {}
        outcome = getattr(run, 'last_application_result', None)
        detail = getattr(outcome, 'status', None)
        result = {'application': last.app_id, 'reason': str(last.finish_reason),
                  'status': sanitize_text(str(detail or ''))[:240]}
        if hasattr(run, 'debug_launch_id'):
            result['launch_id'] = run.debug_launch_id
        start, finish = getattr(run, 'started_at', None), getattr(run, 'finished_at', None)
        if start is not None and finish is not None:
            result.update(started_at=start, finished_at=finish, seconds=round(max(finish - start, 0), 2))
        return {'last_run': result}
    progress = {'application': run.current_app_id,
                'node': getattr(getattr(app, '_current_node', None), 'cn', None)}
    settings = run_settings(progress['application'], getattr(app, 'config', None))
    if settings:
        progress['settings'] = settings
    monitor = stage_watchdog.active
    step = monitor.current_step(run) if monitor is not None else None
    if step:
        name = f"{step['operation']} · {step['node']}"
        status = run.progress_value('步骤状态') if run.progress_value('当前步骤') == name else ''
        step.update(operation=sanitize_text(str(step['operation']))[:120],
                    node=sanitize_text(str(step['node']))[:120], status=sanitize_text(status)[:240])
        progress['step'] = step
    return progress


def runtime_xbox_pad(context):
    """Keep one application device across debugging leases and task resumes."""
    if context.controller is None:
        context.init_controller(activate=False)
    controller = context.controller
    if controller.xbox_controller is None:
        controller.enable_xbox()
    return controller.xbox_controller


class GuiCalls(QObject):
    request = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.request.connect(self._execute)

    @Slot(object)
    def _execute(self, job):
        with job['lock']:
            if job['cancelled']:
                return
            try:
                job['result'] = job['call']()
            except Exception as error:
                job['error'] = error
            finally:
                job['done'].set()

    def call(self, callback):
        if self.thread().isCurrentThread():
            return callback()
        job = {'call': callback, 'done': threading.Event(), 'lock': threading.Lock(), 'cancelled': False}
        self.request.emit(job)
        if not job['done'].wait(5):
            # Pending GUI work must never run later after the caller timed out.
            with job['lock']:
                if not job['done'].is_set():
                    job['cancelled'] = True
                    raise LiveError('界面没有响应，指令已取消')
        if 'error' in job:
            raise job['error']
        return job.get('result')


class GameRuntime:
    actions = {'normal_attack', 'special_attack', 'ultimate', 'dodge', 'switch_next', 'switch_prev',
               'chain_left', 'chain_right', 'move_w', 'move_a', 'move_s', 'move_d',
               'confirm', 'back', 'menu', 'dpad_up', 'dpad_down', 'dpad_left', 'dpad_right',
               'turn_left', 'turn_right', 'turn_up', 'turn_down'}
    actions |= {'map', 'region_list', 'focus_details', 'tab_prev', 'tab_next', 'interact', 'compendium'}
    PAD_BUTTONS = ('a', 'b', 'x', 'y', 'lb', 'rb', 'lt', 'rt', 'start', 'back', 'l_thumb', 'r_thumb',
                   'ls_up', 'ls_down', 'ls_left', 'ls_right')
    PAD_ACTIONS = {
        'confirm': ('a',), 'back': ('b',),
        'region_list': ('l_thumb',), 'focus_details': ('r_thumb',),
        'tab_prev': ('lb',), 'tab_next': ('rb',),
        **{f'turn_{d}': (f'rs_{d}',) for d in ('up', 'down', 'left', 'right')},
        **{f'dpad_{d}': (f'dpad_{d}',) for d in ('up', 'down', 'left', 'right')},
        **{f'pad_{b}': (b,) for b in PAD_BUTTONS},
    }
    actions |= {'pad_' + button for button in PAD_BUTTONS}  # raw buttons for exploring new pages

    def __init__(self, app, gui):
        self.app = app
        self.gui = gui
        self.service = None
        self.lock = threading.RLock()
        self.window_input = None
        self.pad = None
        self.pad_type = 'xbox'
        self._idle_context = None
        self.control_target = None
        self.mode = 'messages'
        self.keys = {}
        self.input_trace = None
        self.pad_restore = None

    def start_observing(self):
        from src.controls.user_input_trace import GameInputTrace
        self.input_trace = GameInputTrace(lambda: self.target()['hwnd'], self.service.event,
                                         enabled_provider=sensitive_capture.allows)
        try:
            self.input_trace.start()
        except Exception as error:
            self.service.event('user_input_trace_error', error=str(error))

    def stop_observing(self):
        if self.input_trace is not None:
            self.input_trace.stop()
            self.input_trace = None

    def target(self):
        hwnd = int(self.app.window_hwnd() or 0)
        try:
            if (not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd)
                    or win32gui.IsIconic(hwnd)):
                return {'hwnd': 0, 'geometry': None}
            rect = win32gui.GetClientRect(hwnd)
            if rect[2] <= 10 or rect[3] <= 10:
                return {'hwnd': 0, 'geometry': None}
            return {'hwnd': hwnd, 'geometry': list(rect),
                    'title': win32gui.GetWindowText(hwnd),
                    'foreground': win32gui.GetForegroundWindow() == hwnd}
        except Exception:
            return {'hwnd': 0, 'geometry': None}

    def capture(self, *, permitted=None):
        executor = og.executor
        token = sensitive_capture.capture_token()
        if not sensitive_capture.allows():
            return None
        target = self.target()
        method = getattr(executor, 'method', None)
        if not target['hwnd'] or method is None:
            return None
        # Ordinary tasks already publish frames. Avoid extra WGC requests during
        # active high-frequency combat; independently capture while F9 is paused.
        if self.service is not None and self.service.frames:
            frame = self.service.frame()
            if frame['hwnd'] == target['hwnd'] and time.time() - frame['captured_at'] < FRAME_INTERVAL:
                return None
        if getattr(getattr(method, 'hwnd_window', None), 'hwnd', 0) != target['hwnd']:
            return None
        from src.controls.capture_compat import _accept_captured_frame, _capture_frame_lock
        from src.diagnostics.recorder import observe_preview, preview_source, recorder
        source = preview_source(executor)
        with _capture_frame_lock(executor):
            if method is not executor.method or (permitted is not None and not permitted()):
                return None
            image = method.get_frame()  # WGC/BitBlt serialize their native resources.
            if image is None or method is not executor.method or (permitted is not None and not permitted()):
                return None
            current = self.target()
            if current['hwnd'] != target['hwnd'] or current['geometry'] != target['geometry']:
                return None
            if not _accept_captured_frame(executor, image, method):
                return None
        if not sensitive_capture.allows(image, token):
            return None
        now = time.time()
        # A paused or low-frequency task may have no next_frame calls for several seconds.
        # Share the approved live frame without taking another screenshot.
        if method is executor.method:
            observe_preview(executor, source, image, token)
        recorder.observe(image, captured_at=now)
        return image, target['hwnd'], now, target['geometry']

    def snapshot(self):
        executor = og.executor
        ready = getattr(self.app, 'context_if_ready', None)
        context = ready() if callable(ready) else None
        current = getattr(executor, 'current_task', None)
        from src.runtime.inference import runtime_status
        result = {'executor_paused': bool(executor.paused), 'window': self.target(),
            'capture_ready': bool(executor.can_capture()),
            'interaction_class': type(executor.interaction).__name__,
            'capture_backend': type(executor.method).__name__, 'recognition': runtime_status(),
            'capture_name': executor.method.get_name() if executor.method is not None else None,
            'capture_health': getattr(executor.method, '_zzz_capture_error', ''),
            'pending_tasks': [type(t).__name__ for t in getattr(executor, 'onetime_tasks', ())
                              if t.enabled and not t.running],
            'tasks': [{'class': type(t).__name__, 'name': t.name, 'enabled': bool(t.enabled),
                       'running': bool(t.running), 'paused': bool(t.paused),
                       'info': {str(k): str(v)[:2000] for k, v in list(t.info.copy().items())}}
                      for t in executor.get_all_tasks()],
            'current_task': type(current).__name__ if current else None}
        if context is not None:
            pad = self.pad if self.pad is not None else getattr(getattr(context, 'controller', None), 'btn_controller', None)
            guard = getattr(pad, 'focus_guard', None)
            if guard is not None:
                result['gamepad_blocked'] = guard.blocked is True
                if type(guard.interruptions) is int:
                    result['gamepad_interruptions'] = guard.interruptions
                    result['gamepad_wait_seconds'] = round(guard.blocked_time, 2)
                    if isinstance(getattr(guard, 'last_interrupted_at', None), (int, float)):
                        result['gamepad_last_interruption'] = {
                            'at': guard.last_interrupted_at, 'reason': guard.last_reason}
            run = context.run_context
            result.update(application_progress(run))
            if current is None:
                # 单场演示直接驱动帧循环，不创建一条龙应用。
                for task in executor.get_all_tasks():
                    outcome = getattr(task, 'last_debug_result', None)
                    if (isinstance(outcome, dict) and outcome.get('launch_id')
                            and outcome['started_at'] > (result.get('last_run', {}).get('started_at') or 0)):
                        result['last_run'] = dict(outcome)
            battle = context.__dict__.get('_auto_battle_context')
            if battle is not None:
                result['recognition_queue'] = battle.recognition_checks.snapshot()
                op = battle.auto_op
                team = battle.agent_context.team_info
                result['battle'] = {'attack_hud_visible': battle.last_check_in_battle,
                    'reserves_defeated': getattr(battle, 'reserves_defeated', False) is True,
                    'operator_running': bool(op and op.is_running),
                    'template': getattr(op, 'module_name', None),
                    'expression': getattr(getattr(op, 'current_execution_info', None), 'expr_display', None),
                    'team': [{'agent': getattr(i.agent, 'agent_name', None), 'energy': i.energy,
                              'special_ready': i.special_ready, 'ultimate_ready': i.ultimate_ready}
                             for i in list(team.agent_list)]}
                counts = getattr(battle, 'action_counts', None)
                if counts is not None:
                    result['battle']['actions'] = counts.snapshot()
        return result

    def _stop_automation(self):
        if self.service.stop_event.is_set():
            raise LiveError('监控已停止')
        from onedragon.base.controller.input_guard import debug_control_owned
        debug_control_owned.set()
        executor = og.executor
        executor.pause()
        for task in executor.get_all_tasks():
            if task.enabled and not getattr(task, 'recording_controls', False):
                task.disable()
        ready = getattr(self.app, 'context_if_ready', None)
        context = ready() if callable(ready) else None
        if context is not None:
            context.run_context.stop_running()
            # 停止运行状态不会停止战斗指令线程；接管时必须同时停止，否则周期转向会持续输入。
            battle = context.__dict__.get('_auto_battle_context')
            if battle is not None:
                battle.stop_auto_battle()
            if context.controller is not None:
                context.controller.cancel_inputs()
        return self.app.context

    @staticmethod
    def _idle_for_step(context):
        executor = og.executor
        battle = getattr(context.__dict__.get('_auto_battle_context'), 'auto_op', None)
        return (executor.current_task is None and context.run_context.is_context_stop
                and not getattr(battle, 'is_running', False)
                and not any(t.enabled and not getattr(t, 'recording_controls', False)
                            for t in executor.get_all_tasks()))

    def _claim_idle(self):
        from onedragon.base.controller.input_guard import debug_control_owned
        context = self.app.context
        if self.service.stop_event.is_set() or debug_control_owned.is_set() or not self._idle_for_step(context):
            raise LiveError('临时单步需要任务空闲且无人接管')
        debug_control_owned.set()
        self._idle_context = context
        return context

    def acquire(self, mode, *, idle_only=False):
        target = self.target()
        if not target['hwnd']:
            raise LiveError('请选择有效的游戏窗口')
        # 手柄也要先投递 WM_ACTIVATE。已知会被系统拦截时不要停掉任务或连接手柄。
        from src.controls.window_input import ELEVATION_MESSAGE, WindowMessageInput, input_blocked_by_elevation
        if input_blocked_by_elevation(target['hwnd']):
            raise LiveError(ELEVATION_MESSAGE)
        try:
            context = self.gui.call(self._claim_idle if idle_only else self._stop_automation)
            from onedragon.base.controller.pc_game_window import PcGameWindow
            window = PcGameWindow()
            def bound_hwnd():
                owned_target = self.control_target
                return (target['hwnd'] if owned_target is not None
                        and self.target()['hwnd'] == target['hwnd'] else 0)
            window.window_provider = bound_hwnd
            backend = WindowMessageInput(window)
            self.app.sync_game_hotkeys(context.game_config)
            pad = None
            if mode == 'gamepad':
                # Reuse the application's device. Recreating a ViGEm device on
                # each lease leaves multiple XInput slots until cyclic bindings
                # are collected; the game can keep listening to an older slot.
                pad = self.gui.call(lambda: self._acquire_gamepad(context))
                if pad is None or pad.pad is None:
                    from src.controls.interaction import background_unavailable
                    raise LiveError(background_unavailable())
            with self.lock:
                self.control_target = target
                self.window_input, self.pad, self.mode = backend, pad, mode
                self.keys = dict(context.game_config.get_action_keys(self.pad_type if pad else 'keyboard'))
                if pad:
                    # Transport opens the area map via the minimap shortcut. On DS4 this is
                    # the touchpad, while the raw Xbox Back equivalent remains Share.
                    shortcuts = context.game_config.get_gamepad_action_keys(self.pad_type)
                    for action, name in (('map', 'minimap'), ('menu', 'menu'), ('compendium', 'compendium')):
                        if shortcuts.get(name):
                            self.keys[action] = list(shortcuts[name])
                window.init_win()
            result = {'mode': mode, 'hwnd': target['hwnd'], 'automatic_tasks_stopped': not idle_only}
            if pad:
                result['gamepad_type'] = self.pad_type
                if getattr(context.game_config, '_isolated_gamepad', False) is True:
                    result['gamepad_fallback'] = 'isolated_desktop'
            return result
        except Exception:
            if not idle_only or self._idle_context is not None:
                self.release()
            raise

    def release(self):
        from onedragon.base.controller.input_guard import debug_control_owned
        try:
            with self.lock:
                self.control_target = None
                try:
                    if self.window_input is not None:
                        self.window_input.reset()
                    if self.pad is not None:
                        self.pad.reset()
                finally:
                    self.window_input = self.pad = None
                    self._idle_context = None
                    self._restore_controller()
        finally:
            debug_control_owned.clear()

    def _acquire_gamepad(self, context):
        """复用账号的虚拟设备，首次创建时保留原控制器及键位供释放控制后还原。"""
        if context.controller is None:
            context.init_controller(activate=False)
        controller = context.controller
        configured = getattr(getattr(context, 'game_config', None), 'background_gamepad_type', None)
        self.pad_type = 'ds4' if configured == 'ds4' else 'xbox'
        existing = getattr(controller, self.pad_type + '_controller', None)
        if getattr(existing, 'pad', None) is not None:
            return existing
        previous = (controller.btn_controller,
                    getattr(controller, 'action_keys', None),
                    getattr(controller, 'gamepad_action_keys', None))
        if self.pad_type == 'ds4':
            controller.enable_ds4()
            pad_controller = controller.ds4_controller
        else:
            pad_controller = runtime_xbox_pad(context)
        if pad_controller is not None:
            self.pad_restore = (controller, pad_controller, previous)
        return pad_controller

    def _restore_controller(self):
        """Put back the controller mode the lease switched away from."""
        restore = self.pad_restore
        self.pad_restore = None
        if restore is None:
            return
        controller, pad_controller, (btn_controller, action_keys, gamepad_keys) = restore
        if controller.btn_controller is not pad_controller:
            return  # 任务已自行切换模式：保持现状
        controller.btn_controller = btn_controller
        controller.action_keys = action_keys
        controller.gamepad_action_keys = gamepad_keys

    def control_target_valid(self):
        with self.lock:
            target = self.control_target
            idle_context = self._idle_context
        if idle_context is not None and not self._idle_for_step(idle_context):
            return False
        current = self.target()
        return bool(target and current['hwnd'] == target['hwnd']
                    and current['geometry'] == target['geometry'])

    def input(self, command, cancel):
        from onedragon.base.geometry.point import Point
        c = command
        duration = c.get('duration', .08)
        with self.lock:
            if cancel.is_set() or not self.control_target_valid():
                raise LiveError('操作已取消或窗口改变')
            backend, pad = self.window_input, self.pad
            op = c['op']
            if op == 'action':
                action = c['action']
                if pad:
                    from src.controls.gamepad import button_key
                    from src.live.service import pad_combo
                    combo = pad_combo(action, self.PAD_BUTTONS)
                    diagonal = combo and all(part.startswith('ls_') for part in combo)
                    buttons = combo or self.PAD_ACTIONS.get(action)
                    key = ([button_key(self.pad_type, b) for b in buttons]
                           if buttons else self.keys.get(action))
                else:
                    extras = {'confirm': 'enter', 'back': 'esc', 'menu': 'esc',
                              **{f'dpad_{d}': d for d in ('up', 'down', 'left', 'right')}}
                    key = extras.get(action) or self.keys.get(action)
                if pad and action in ('map', 'menu', 'compendium') and not key:
                    raise LiveError('未配置该手柄快捷键')
                if key is None:
                    raise LiveError('该动作需要手柄后台模式')
                if pad:
                    backend.activate(self.control_target['hwnd'])
                    guard = getattr(pad, 'focus_guard', None)
                    epoch = guard.interruptions if guard is not None else None
                    if guard is not None and 'captured_at' in c and not guard.accepts_frame(c['captured_at'], epoch):
                        return False
                    pressed = []
            else:
                key = c.get('key')
        if op == 'action' and pad:
            parts = key if isinstance(key, list) else [key]

            def interrupted():
                return InterruptedAction(len(pressed), len(parts)) if pressed else False

            try:
                for index, part in enumerate(parts):
                    if index and not diagonal and cancel.wait(pad.combo_press_time):
                        return interrupted()
                    with self.lock:
                        if (cancel.is_set() or self.pad is not pad or not self.control_target_valid()
                                or guard is not None and epoch != guard.interruptions):
                            return interrupted()
                        before = getattr(pad, 'pressed_reports', None)
                        if pad.press(part) is False:
                            if type(before) is int and pad.pressed_reports > before:
                                pressed.append(part)
                            return interrupted()
                        pressed.append(part)
                deadline = time.perf_counter() + duration
                while not cancel.wait(min(.025, max(0, deadline - time.perf_counter()))):
                    if guard is not None and epoch != guard.interruptions:
                        return interrupted()
                    if not self.control_target_valid():
                        return interrupted()
                    if time.perf_counter() >= deadline:
                        break
                if (cancel.is_set() or not self.control_target_valid()
                        or guard is not None and epoch != guard.interruptions):
                    return interrupted()
                return True
            finally:
                with self.lock:
                    for part in reversed(pressed):
                        pad.release(part)
        if cancel.is_set() or not self.control_target_valid():
            return False
        if op in ('key', 'action'):
            return backend.press(key, duration)
        if op == 'click':
            return backend.click(Point(c['x'], c['y']), duration, button=c.get('button', 'left'))
        if op == 'drag':
            return backend.drag(Point(c['x'], c['y']), Point(c['end_x'], c['end_y']), duration)
        if op == 'scroll':
            return backend.scroll(int(c['amount']), Point(c['x'], c['y']))

    def analyze(self, image, command, source_size):
        from src.runtime.frame_geometry import normalize_bgr
        from src.diagnostics.recorder import private_frame
        from zzz_od.auto_battle.battle_presence import (align_combat_hud, find_enemy_health_bar,
            find_enemy_direction_arrow, has_chain_timer)
        context = self.gui.call(lambda: self.app.context)
        context.auto_battle_context.init_screen_area()
        screen = normalize_bgr(private_frame(image))
        hud_screen = align_combat_hud(screen, source_size)
        # Use the same HUD gate as the running assistant, not an independent heuristic.
        hud = context.auto_battle_context.is_normal_attack_btn_available(hud_screen)
        result = {'attack_hud_visible': bool(hud), 'enemy_detection_skipped': not hud,
                  'enemy_panel': find_enemy_health_bar(hud_screen) if hud else None,
                  'enemy_arrow': find_enemy_direction_arrow(hud_screen) if hud else None,
                  'chain_timer_visible': bool(has_chain_timer(screen))}
        from onedragon.base.screen import screen_utils
        result['normal_world'] = screen_utils.is_target_screen(context, screen, screen_name='大世界-普通')
        result['capture_ready'] = bool(og.executor.can_capture())
        result['interaction_class'] = type(og.device_manager.interaction).__name__
        result['controller_frame_geometry'] = getattr(context.controller, 'frame_geometry', None)
        if 'bagel_map' in command:
            from src.live.bagel import inspect_map
            result['bagel'] = inspect_map(context, screen, source_size, command['bagel_map'], bool(hud))
        if 'patrol_near' in command:
            from src.live.route_progress import inspect_position
            result['patrol'] = inspect_position(context, screen, command['patrol_near'])
        if command.get('ocr', True):
            x, y, w, h = (int(v) for v in command.get('roi', [0, 0, 1920, 1080]))
            result['ocr'] = [{'text': r.data, 'confidence': r.confidence,
                              'rect': [r.x+x, r.y+y, r.w, r.h]}
                             for r in context.ocr.ocr(screen[y:y+h, x:x+w])]
        return result

    def task(self, name, action, app=None):
        def invoke():
            executor = og.executor
            found = [t for t in executor.get_all_tasks() if type(t).__name__ == name]
            if len(found) != 1:
                raise LiveError('任务class不存在或不唯一')
            task = found[0]
            if action == 'start':
                # 校准和有时限的单场演示共享单次执行器。录制、指令模板仍由调试页管理。
                if getattr(task, 'debug_tool', False) and name not in (
                        'App_PredefinedTeamChecker', 'App_MouseSensitivityChecker', 'BattleDemoTask'):
                    raise LiveError('调试工具请从调试页面启动')
                if executor.current_task is not None or any(t.enabled for t in executor.onetime_tasks):
                    raise LiveError('已有任务运行或等待启动')
                if app is not None:
                    # One application by id (e.g. 刮刮卡, a 每日签到 choice) for a single debug run.
                    if not hasattr(task, 'run_single_application'):
                        raise LiveError('该任务不能按应用ID运行')
                    if app not in task.ctx.run_context.get_application_name_map():
                        raise LiveError('未知应用 ID')
                    task.live_application = app
                try:
                    task.enable()
                    executor.start()
                except Exception:
                    if app is not None:
                        task.live_application = None
                    if task.enabled and not task.running:
                        task.disable()
                    raise
            elif action == 'pause':
                task.pause()
            elif action == 'resume':
                task.unpause()
                executor.start()
            elif action == 'stop':
                task.disable()
                if not task.running and hasattr(task, 'live_application'):
                    task.live_application = None
            return {'task': name, 'action': action}
        return self.gui.call(invoke)
