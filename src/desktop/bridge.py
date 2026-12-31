"""Desktop operations on ok-script's headless task manager."""
import base64
from collections import deque
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import threading
from types import SimpleNamespace

from ok import og
from ok.core.events import communicate
from onedragon.base.controller.pc_button.gamepad_focus import gamepad_wait
from src.controls.capture_compat import selected_capture
from src.controls.interaction import vigem_bus_status
from src.desktop.activity import RESET_PERIODS, live_status, record_changes, reset_today, reset_week, task_progress
from src.desktop.updates import Updates
from src.desktop.appearance import appearance, save_appearance
from src.desktop.forms import LABELS, RouteEditor, bagel_choices, fields, plan, save
from src.live.runtime import GuiCalls, GameRuntime
from src.runtime.logging_bridge import take_runtime_logs
from src.tasks.task_presentation import SUMMARY_KEYS

DAILY = 'OneDragonDailyTask'
FOLDERS = {'logs': 'logs', 'config': 'config', 'screenshots': 'screenshots',
           'reports': 'debug/reports', 'releases': 'debug/releases', 'debug': 'debug', 'root': '.'}


def display_logs(live=None):
    """只传递本批新增记录，框架启动时的设备字典留在原始日志中。"""
    from src.diagnostics.error_report import sanitize_text
    secrets = (getattr(live, 'token', None),)
    result = []
    for created, level, text in take_runtime_logs():
        if match := re.fullmatch(r'update:(.+?) did not produce a frame within ([\d.]+)s', text):
            text = f'{match[1]} 在 {match[2]} 秒内未收到游戏画面'
        if level == logging.INFO:
            if text.startswith(('DeviceManager:update_pc_device ', 'DeviceManager:first start ',
                                'DeviceManager:capture method ', 'DeviceManager:preferred device did change ',
                                'windows_graphics:start_or_stop start WGC capture',
                                'windows_graphics:destroy windows capture', 'globals:ZzzContext 已创建')):
                continue
            if text == 'ok:do_init, end':
                text = '初始化完成'
            elif match := re.fullmatch(r'update:use (.+?) capture(?: render_full: (?:True|False))?', text):
                text = '截图方式 · ' + match[1]
            elif text.startswith('一条龙:ZzzContext 初始化完成'):
                text = '序列任务已就绪'
            else:
                text = text.removeprefix('globals:').replace('一条龙:', '一条龙 · ', 1)
        result.append(dict(time=datetime.fromtimestamp(created).strftime('%H:%M:%S'), level=level,
                           text=' '.join(sanitize_text(text, secrets).splitlines())))
    return result


def _daily_details():
    """Read the two daily-only apps without creating a game context or opening their editors."""
    ready = getattr(getattr(og, 'my_app', None), 'context_if_ready', None)
    context = ready() if callable(ready) else None
    if context is None:
        return {}

    from onedragon.base.operation.application.application_run_context import DEFAULT_GROUP_ID
    from onedragon.utils.os_utils import get_work_dir
    from src.tasks.app_option_ui import option_schema
    from zzz_od.application.app_options_data import APP_OPTIONS

    index = context.current_instance_idx
    folder = Path(get_work_dir()) / 'config' / f'{index:02d}' / DEFAULT_GROUP_ID
    if not folder.is_dir():
        return {}
    details = {}
    for app, keys in (('daily_signin', ('selected_sign',)),
                      ('coffee', ('transport_point', 'run_charge_plan_afterwards'))):
        try:
            # ApplicationConfig migrates legacy files when first opened. Leave this to the editor.
            filename = f'{app}.yml'
            if not (folder / filename).exists() and (folder.parent / filename).exists():
                continue
            config = context.run_context.get_config(app, instance_idx=index)
            options = {o['key']: o for item in APP_OPTIONS if item.get('app_id') == app for o in item['options']}
            defaults = {key: options[key]['default'] for key in keys}
            schema = {key: option_schema(app, key) or {'options': options[key].get('choices', [])} for key in keys}
            if app == 'daily_signin':
                schema['selected_sign']['label'] = '签到地点'
            values = {key: getattr(config, key) for key in keys}
            if any(type(values[key]) is not type(defaults[key]) for key in keys):
                continue
            details[app] = fields(SimpleNamespace(default_config=defaults, config_type=schema), values)
        except Exception:
            logging.getLogger(__name__).debug('Unable to read daily options for %s', app, exc_info=True)
    return details


class Desktop:
    first_setup = None
    restart_for_admin = False
    binding_key = False
    live = None

    def __init__(self, engine):
        self.engine = engine
        self.executor = engine.task_executor
        self.start = engine.headless_app.start_controller
        self.manager = engine.device_manager
        self.vigem_bus = vigem_bus_status()
        self.tasks = {type(t).__name__: t for t in self.executor.get_all_tasks()}
        self.options = {name: (owner, values) for name, values, owner in
                        engine.global_config.get_all_visible_configs() if owner and name not in ('Notification', 'App Launcher')}
        self.editors = {}
        self._activity = {}
        self._status_sequence = 0
        self._bagel_status = ''
        self.routes = None
        self._notifications = deque(maxlen=32)
        self.updates = Updates(engine.config['version'], engine.exit_event,
                               on_available=lambda tag: self._notifications.append(f'检测到新版本 {tag}'))
        self.exporting = False
        self.gui = GuiCalls()
        self._monitor_lock = threading.Lock()
        self.down = False
        communicate.notification.connect(self.notify)
        communicate.task_done.connect(self._task_done)
        communicate.config_validation.connect(lambda m: self.notify(m, '配置错误', True))
        communicate.starting_emulator.connect(self._start_result)

    def _task_done(self, task):
        # The executor also emits task_done after a normal return on failure or stop.
        if notice := getattr(task, 'completion_notice', None):
            task.completion_notice = None
            self._notifications.append(notice)

    def _start_result(self, finished, error, *_):
        if finished and error:
            daily = self.tasks.get(DAILY)
            if daily is not None and not daily.enabled and not daily.running:
                daily.cancel_pending_run()
            self.notify(error, '启动失败', True)

    def notify(self, message, title=None, error=False, tray=False, show_tab=None, params=None, images=None):
        if message == 'Game Exited':
            running = self.executor.current_task is not None and not self.executor.paused
            logging.getLogger('ok').log(logging.WARNING if running else logging.INFO,
                                        '任务运行期间游戏窗口已关闭' if running else '游戏已退出')
            return
        logging.getLogger('ok').log(logging.ERROR if error else logging.INFO,
                                    '%s%s', f'{title} · ' if title else '', message)
        if error:
            from src.tasks.error_report_ui import record_notification
            record_notification(message, title, images)

    def hotkey(self):
        import win32api
        key = self.options['Basic Options'][1].get('Start/Stop')
        down = key in ('F9', 'F10', 'F11', 'F12') and bool(win32api.GetAsyncKeyState(111 + int(key[1:])) & 0x8000)
        if down and not self.down and not self.start.starting and not self.binding_key:
            self.toggle()
        self.down = down

    def toggle(self):
        if self.executor.paused:
            self.start.start()
        else:
            self.executor.pause()

    def task(self, key, t):
        return dict(id=key, name=re.sub(r'^[^\w]+\s*', '', t.name), app=getattr(t, 'app_id', ''),
                    summaryKey=SUMMARY_KEYS.get(getattr(t, 'app_id', '') or key),
                    debug=bool(getattr(t, 'debug_tool', False)), trigger=t in self.executor.trigger_tasks,
                    alert=t.first_run_alert if not t.config.get('_first_run_alert') else '',
                    fields=fields(t, t.config))

    def init(self):
        from zzz_od.application.app_options_data import APP_OPTIONS
        from src.tasks.plan_model import app_has_settings
        return dict(appearance=appearance(), tasks=[self.task(k, t) for k, t in self.tasks.items()],
                    dailyDetails=_daily_details(),
                    resetPeriods=RESET_PERIODS,
                    dailyReset={o['app_name']: o['app_id'] for o in APP_OPTIONS
                                if o.get('default_group') and o.get('app_id') in RESET_PERIODS},
                    daily={o['app_name']: o['app_id'] for o in APP_OPTIONS if o.get('default_group')
                           and o.get('app_id') not in (None, 'notify') and app_has_settings(o['app_id'])},
                    settings=[dict(id=k, name=LABELS.get(k, k), fields=fields(*v))
                              for k, v in self.options.items()],
                    version=self.engine.config['version'], updates=self.updates.installed,
                    links=self.engine.config['links']['default'], status=self.status())

    def check_vigem_bus(self):
        from onedragon.base.controller.pc_button import pc_button_utils
        self.vigem_bus = vigem_bus_status()
        pc_button_utils.retry_failed_vgamepad_import()

    def status(self, preview=False):
        if cache := getattr(self.executor, '_desktop_preview', None):
            cache.expire()
        m = self.manager
        current = m.get_preferred_device() or {}
        active = self.executor.current_task
        methods = self.engine.config['windows']['capture_method']
        capture = selected_capture(m.get_preferred_capture(), methods)
        # A change of backend may still be in progress on the device thread.
        backend = getattr(m, 'capture_method', None)
        active_capture = capture
        if current.get('connected') and backend is not None:
            name = backend.get_name()
            active_capture = {'Windows Graphics Capture': 'WGC', 'BitBlt_True': 'BitBlt_RenderFull',
                              'BitBlt_False': 'BitBlt'}.get(name, name if name in methods else capture)
        states = {}
        live = {}
        for k, t in self.tasks.items():
            record = getattr(t, 'recording_status', {})
            paused = bool(record.get('paused') if record else t.paused)
            states[k] = dict(enabled=bool(t.enabled), running=bool(t.running), paused=paused)
            phase = ('已暂停' if paused or (t is active and self.executor.paused) else
                     '运行中' if t.running else '已启用' if t in self.executor.trigger_tasks else '排队中')
            info = {str(n): str(v) for n, v in dict(t.info).items() if v is not None and v != ''}
            live_status(live, t.name, t.enabled or t.running, info, record)
            self._activity[k] = record_changes(self._activity.get(k), t.name, phase if t.enabled or t.running else '', info)
        progress = None
        if not self.executor.paused and (active or any(t.enabled for t in getattr(self.executor, 'trigger_tasks', ()))):
            wait = gamepad_wait(getattr(og.my_app, '_context', None))
            if wait:
                live['gamepad'] = wait
        if active is not None and active not in self.executor.trigger_tasks:
            try:
                progress = task_progress(active, getattr(og.my_app, '_context', None))
            except (AttributeError, ValueError, TypeError, RuntimeError):
                # The application may already be tearing down during the poll.
                progress = {}
        from src.runtime.status_hub import status_hub
        event = status_hub.current()
        bagel = getattr(active, 'app_id', None) == 'bagel'
        if not bagel:
            self._bagel_status = ''
        if event and event.sequence != self._status_sequence:
            self._status_sequence = event.sequence
            if event.kind.startswith('bagel'):
                if event.kind.endswith('_done') or any(word in event.message for word in ('中止', '失败', '异常')):
                    from src.runtime.logging_bridge import append_runtime_log
                    append_runtime_log(event.message, logging.INFO if event.kind.endswith('_done') else logging.WARNING)
                    self._bagel_status = ''
                elif bagel:
                    from src.diagnostics.error_report import sanitize_text
                    self._bagel_status = sanitize_text(event.message)
        if self._bagel_status:
            live['bagel'] = self._bagel_status
        if cache and current.get('connected') and (metrics := cache.metrics(self.executor)):
            live['capture'] = metrics
        result = dict(states=states, current=type(active).__name__ if active else '', progress=progress, liveStatus=live,
                      paused=self.executor.paused, starting=self.start.starting,
                      connected=bool(current.get('connected')), path=m.config.get('pc_full_path') or '',
                      selected=current.get('imei'),
                      boxes=self.engine.headless_app.overlay_state()['boxes'],
                      devices=[dict(name=d.get('nick') or d.get('exe') or '绝区零', id=d.get('imei'),
                                    detail='  ·  '.join(str(d[k]) for k in ('address', 'resolution') if d.get(k)),
                                    connected=bool(d.get('connected'))) for d in m.get_devices() if d.get('device') == 'windows'],
                      capture=capture, activeCapture=active_capture, vigemBus=self.vigem_bus,
                      interaction=m.config.get('interaction') or 'BackgroundGamepad',
                      exporting=self.exporting, update=self.updates.status())
        if self.live and self.live.started:
            status = self.live.status()
            result.update(live=True, control=status['control'], captureError=status['capture_error'])
            if preview and status['frame']:
                try:
                    result['frame'] = base64.b64encode(self.live.screenshot(preview=True)[0]).decode()
                except ValueError as exc:
                    result['captureError'] = str(exc)
        return result

    def export_logs(self):
        from ok.util.file import get_downloads_folder
        from src.diagnostics.log_export import export_logs
        try:
            folder = Path(get_downloads_folder())
            folder.mkdir(parents=True, exist_ok=True)
            archive = folder / datetime.now().strftime('ok-zzz-log-%Y%m%d-%H%M%S-%f.zip')
            export_logs(Path.cwd(), archive)
            self.notify(str(archive), '日志已导出')
        except (OSError, ValueError, RuntimeError) as exc:
            self.notify(str(exc), '导出日志失败', True)
        finally:
            self.exporting = False

    def poll_monitor(self, *, launch=False):
        """Handle the same explicit opt-in requests as the Qt debug panel."""
        from src.live.request import requested_at_launch, take_request
        if take_request(Path.cwd() / 'debug/live') or (launch and requested_at_launch()):
            try:
                self.monitor('monitor')
            except Exception:
                logging.getLogger('ok').exception('实时监控启动失败')

    def monitor(self, op):
        # The Qt timer and the Flutter connection can both request a session.
        with self._monitor_lock:
            self._monitor(op)

    def _monitor(self, op):
        if op == 'monitor':
            if self.live and self.live.started:
                return
            from src.live.service import LiveDebugService
            adapter = GameRuntime(og.my_app, self.gui)
            service = LiveDebugService(adapter, Path.cwd() / 'debug/live')
            adapter.service = service
            service.start()
            self.live = og.my_app.live_debug = self.executor._live_debug = service
        elif op == 'endMonitor':
            self.live.stop()
        elif op == 'release':
            self.live.release('用户释放控制')
        else:
            self.live.submit({'op': 'acquire', 'mode': op})

    def editor(self, app):
        from src.tasks.plan_model import app_task_for_editor
        if app not in self.editors:
            self.editors[app] = app_task_for_editor(app, self.tasks[DAILY])
        return self.editors[app]

    def task_command(self, t, action, confirmed, *, mode=None, name=None):
        if action == 'start':
            if self.start.starting:
                raise ValueError('游戏正在启动')
            daily = type(t).__name__ == DAILY
            alert = t.first_run_alert and not t.config.get('_first_run_alert')
            if alert and not confirmed:
                raise ValueError('请确认首次运行提示')
            if daily:
                if t.running or t.enabled:
                    raise ValueError('序列任务已在运行或排队中')
                t.prepare_run(mode, name)
            elif mode is not None or name is not None:
                raise ValueError('仅序列任务支持按行运行')
            try:
                if alert:
                    t.config['_first_run_alert'] = t.first_run_alert
                if t in self.executor.trigger_tasks:
                    t.enable()
                else:
                    self.start.start(t)
            except Exception:
                if daily:
                    t.cancel_pending_run()
                raise
        elif action == 'pause':
            t.pause()
        elif action == 'resume':
            t.unpause()
            if not getattr(t, 'recording_controls', False):
                self.executor.start()
        elif action == 'stop':
            t.disable()
            if t not in self.executor.trigger_tasks:
                t.unpause()

    def call(self, msg):
        action, key = msg['action'], msg.get('id')
        if action == 'status':
            result = dict(self.status(msg.get('preview')), logs=display_logs(self.live))
            # Only the periodic poll consumes events, never editor and settings responses.
            if self._notifications:
                result['notification'] = self._notifications.popleft()
            return result
        if action == 'thumbnail':
            from src.desktop.preview import thumbnail
            return {'frame': thumbnail(self.executor, msg.get('boxes') is True)}
        if action == 'init':
            result = dict(self.init(), logs=display_logs(self.live))
            if self.first_setup == 'admin' or (self.first_setup == 'driver' and self.vigem_bus != 'running'):
                result['firstSetup'] = self.first_setup
            return result
        if action == 'finishSetup':
            if self.first_setup == 'admin' and msg.get('enableAdmin') is True:
                if self.start.starting or self.executor.current_task or any(t.enabled for t in self.tasks.values()):
                    raise ValueError('请先停止任务再设置管理员权限')
                from src.desktop.elevation import enable_on_first_launch
                self.restart_for_admin = enable_on_first_launch(from_dialog=True)
            self.first_setup = None
            return {'restarting': self.restart_for_admin}
        if action == 'keyBinding':
            # A bound F9-F12 must not toggle the executor when held past capture.
            self.down = True
            self.binding_key = msg.get('active') is True
            return {}
        if action == 'appearance':
            save_appearance(key, msg['value'])
            return {} if key in ('menuRatio', 'preview') else self.init()
        if action == 'plan':
            return plan(msg['hunt'], msg.get('row'), msg.get('changed'))
        if action == 'editor':
            return self.task(key, self.editor(key))
        if action == 'bagelEditor':
            from zzz_od.application.bagel.gui.route_web_editor import open_route_editor
            open_route_editor(og.my_app.context, lambda: self.tasks['App_Bagel'].running)
            return {}
        if action == 'bagelChoices':
            return bagel_choices(msg)
        if action == 'routes':
            self.routes = RouteEditor(og.my_app.context, msg['map'], msg['mode'])
            return dict(id='App_Bagel', name=f"{msg['map']} · 出生点路线", fields=self.routes.fields)
        if action in ('resetToday', 'resetWeek'):
            if (msg.get('confirmed') is not True or self.executor.current_task or self.start.starting
                    or not self.executor.paused or self.live and self.live.started
                    or any(t.running or t.enabled for t in self.tasks.values())):
                raise ValueError('请先停止任务和监控')
            from zzz_od.application.app_options_data import APP_OPTIONS
            weekly = action == 'resetWeek'
            reset = reset_week if weekly else reset_today
            reset(self.tasks[DAILY].ctx, key, self.tasks.values())
            name = next(o['app_name'] for o in APP_OPTIONS if o.get('app_id') == key)
            feedback = '已重置本周状态' if weekly else '已重置今日状态'
            if key == 'charge_plan':
                feedback = '已重置计划次数'
            logging.getLogger('ok').info('%s · %s', name, feedback)
            return self.init()
        if action == 'save':
            scope = msg['scope']
            if scope == 'routes':
                if self.routes is None or self.tasks['App_Bagel'].running:
                    raise ValueError('请先停止贝果计划，再打开路线设置')
                self.routes.save(msg['values'])
                return {}
            elif scope == 'settings':
                save(*self.options[key], msg['values'])
            else:
                task = self.editor(key) if scope == 'app' else self.tasks[key]
                save(task, task.config, msg['values'], apply=scope == 'app')
                if msg.get('partial') is True:
                    return dict(savedTask=self.task(type(task).__name__, task))
            return self.init()
        if action in ('start', 'pause', 'stop', 'resume'):
            self.task_command(self.tasks[key], action, msg.get('confirmed'),
                              mode=msg.get('mode'), name=msg.get('name'))
            if action == 'start':
                return self.init()
        elif action == 'toggle':
            self.toggle()
        elif action == 'connect':
            if not self.start.starting:
                self.start.start()
        elif action in ('refresh', 'checkVigemBus'):
            self.check_vigem_bus()
            if action == 'refresh':
                self.manager.refresh()
        elif action in ('capture', 'interaction', 'device'):
            if self.start.starting or not self.executor.paused:
                raise ValueError('请先暂停运行')
            if action == 'capture' and key in self.engine.config['windows']['capture_method']:
                self.manager.set_capture(key)
            elif action == 'interaction' and key in ('Pynput', 'BackgroundGamepad'):
                if key == 'BackgroundGamepad':
                    self.check_vigem_bus()
                self.manager.set_interaction(key)
            elif action == 'device' and key in [d.get('imei') for d in self.manager.get_devices()]:
                self.manager.set_preferred_device(imei=key)
            else:
                raise ValueError('设备选项无效')
        elif action == 'boxes':
            def toggle_boxes():
                enabled = msg['enabled'] is True
                if enabled:
                    from src.desktop.game_overlay import prepare_game_overlay
                    prepare_game_overlay(self.engine)
                self.engine.headless_app.set_overlay_setting('boxes', enabled)
            self.gui.call(toggle_boxes)
        elif action == 'log':
            from src.diagnostics.error_report import _session_secrets, sanitized_log_tail
            path = Path('logs/ok-script.log')
            text = sanitized_log_tail(path, _session_secrets(Path.cwd()), 65536)
            if text is None:
                return dict(text='暂无日志')
            return dict(text='\n'.join(text.splitlines()[-250:]))
        elif action == 'exportLogs':
            if not self.exporting:
                self.exporting = True
                threading.Thread(target=self.export_logs, name='ExportLogs', daemon=True).start()
        elif action == 'ocr':
            if self.executor.paused or self.executor.current_task:
                raise ValueError('请在游戏连接成功且没有任务运行时使用 OCR')
            from src.desktop.preview import manual_ocr
            result = manual_ocr(self.executor, self.tasks[DAILY])
            self.notify(f'识别到 {len(result or [])} 项', '文字识别完成')
        elif action == 'folder':
            folder = Path(FOLDERS[key]).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        elif action == 'link':
            os.startfile(self.engine.config['links']['default'][key])
        elif action == 'updates':
            if key == 'enabled':
                self.updates.configure(msg['value'], self.updates.channel)
            elif key == 'channel':
                self.updates.configure(self.updates.enabled, msg['value'])
            elif key == 'install':
                if (not self.executor.paused or self.start.starting or self.executor.current_task
                        or any(task.enabled for task in self.tasks.values()) or self.live and self.live.started):
                    raise ValueError('请先停止任务和监控')
                self.updates.apply(True)
            elif key == 'discard':
                self.updates.discard()
            elif key == 'repair':
                self.updates.start(self.updates.current)
            elif key == 'download':
                self.updates.start(msg['version'])
            elif key == 'check':
                self.updates.start()
            else:
                raise ValueError('未知更新操作')
        elif action in ('monitor', 'endMonitor', 'gamepad', 'messages', 'release'):
            self.monitor(action)
        elif action == 'screenshot':
            from src.diagnostics.recorder import private_frame
            import cv2
            adapter = GameRuntime(og.my_app, self.gui)
            adapter.service = SimpleNamespace(frames=())
            frame = adapter.capture()
            if frame is None:
                raise ValueError('截图不可用，请检查游戏连接')
            folder = Path('screenshots')
            folder.mkdir(exist_ok=True)
            path = folder / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.png')
            ok, data = cv2.imencode('.png', private_frame(frame[0]))
            if not ok:
                raise ValueError('截图失败')
            path.write_bytes(data.tobytes())
            self.notify(str(path), '截图已保存')
        elif action == 'report':
            from src.diagnostics.error_report import registry, build_report
            failure = registry.latest()
            if not failure:
                raise ValueError('暂无错误记录')
            archive = build_report(failure, Path.cwd(), version=self.engine.config['version'])
            os.startfile(Path(archive).parent)
        else:
            raise ValueError('未知操作')
        return self.status()

