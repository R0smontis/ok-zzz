# -*- coding: utf-8 -*-
"""常驻战斗助手：统一输入接管、配置切换和帧调度。"""
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from ok import TriggerTask
from onedragon.base.controller.pc_button.gamepad_focus import current_focus
from onedragon.utils import thread_utils
from onedragon.utils.log_utils import log
from src.diagnostics.recorder import record_event
from src.runtime.recognition_queue import SingleFlightChecks
from src.tasks.zzz_base_task import ZzzBaseTask


_enemy_scan_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='enemy-scan')


def list_battle_templates(sub_dir: str) -> list[str]:
    """枚举 merged/sample/用户配置，去除重复名称。"""
    from onedragon.utils import os_utils
    suffixes = ('.merged.yml', '.sample.yml', '.yml')
    fallback = '闪避' if sub_dir == 'dodge' else '全配队通用'
    try:
        directory = os_utils.get_path_under_work_dir('config', sub_dir)
        names = set()
        for entry in os.scandir(directory):
            if not entry.is_file():
                continue
            for ending in suffixes:
                if entry.name.endswith(ending):
                    names.add(entry.name[:-len(ending)])
                    break
        names.discard('_od_merged')
        return sorted(names) or [fallback]
    except OSError:
        return [fallback]


class BattleFrameTask(ZzzBaseTask):
    """常驻助手和单场演示共用的识别、动作和输入保护。"""

    stop_on_result = False
    config_key = '战斗配置'
    config_sub_dir = 'auto_battle'
    COMBAT_DURATION = 10.0
    ENEMY_SCAN_INTERVAL = 0.15
    FIRST_MISS_RECHECK_DELAY = 0.08
    RECHECK_WINDOW = 1.0
    ARROW_CONFIRM_DELAY = 0.12

    # 一轮战斗会话的运行时状态：__init__ 与停止引擎共用这份默认值，避免两处手写清单漂移。
    _SESSION_DEFAULTS = {
        '_engine_started': False,
        '_engine_op': None,
        '_engine_hwnd': None,
        '_last_settings': None,
        '_actions_running': False,
        '_engaged': False,
        '_input_phase': 'idle',
        '_clash_until': 0.0,
        '_clash_last_seen': 0.0,
        '_clash_next_tap': 0.0,
        '_clash_sender': None,
        '_ui_paused': False,
        '_last_burst_end': None,
        '_input_until': 0.0,
        '_counter_only_at': 0.0,
        '_last_screen_time': 0.0,
        '_last_frame_seen': 0.0,
        '_last_capture_time': None,
        '_next_detail_check': 0.0,
        '_last_flash': None,
        '_last_flash_time': 0.0,
        '_flash_absent_since': None,
        '_last_visual_warning_time': 0.0,
        '_last_event_time': 0.0,
        '_next_enemy_scan': 0.0,
        '_arrow_since': None,
        '_arrow_last_seen': 0.0,
        '_watchdog_stop': None,
    }

    def _reset_session_state(self):
        """清空一轮战斗会话的运行时状态；输入代际、会话起点与固定回调不重置。"""
        for name, value in self._SESSION_DEFAULTS.items():
            setattr(self, name, value)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.trigger_interval = 0.02
        self._detail_interval = 1 / 30
        self._engine_lock = threading.RLock()
        self._enemy_scans = SingleFlightChecks()
        self._input_generation = 0
        self._session_started = 0.0
        self._input_guard = self._input_allowed
        self._action_guard = self._action_allowed
        self._event_listener = self._on_dodge_event
        self._reset_session_state()
        self.config_description.update({
            '截图间隔秒': '识别的最短间隔，范围 0.01～1 秒；预警帧率同时受战斗识别上限约束',
        })

    def validate_config(self, key, value):
        error = super().validate_config(key, value)
        if error:
            return error
        if key == '截图间隔秒':
            try:
                interval = float(value)
            except (TypeError, ValueError):
                return '截图间隔秒必须是数字'
            if not math.isfinite(interval) or not 0.01 <= interval <= 1:
                return '截图间隔秒应在 0.01～1 之间'

    def _start_engine(self, config_name: str) -> bool:
        from zzz_od.application.battle_assistant.battle_assistant_input_mode import (
            apply_battle_assistant_input_mode,
        )
        ctx = self.ctx
        battle_ctx = ctx.auto_battle_context
        try:
            self.stop_battle_triggers()
            ctx.init_for_application(activate=False)
            if not ctx.controller.init_game_win():
                raise RuntimeError('未找到游戏窗口，请先启动游戏并在界面选择窗口')
            success, message = apply_battle_assistant_input_mode(ctx, activate=False)
            if not success:
                raise RuntimeError(message)
            battle_ctx.init_auto_op(config_name, sub_dir=self.config_sub_dir)
            with self._engine_lock:
                # 用户可能在模型加载期间取消；取消后不再发送游戏输入。
                if not self.enabled:
                    return False
                self._engine_op = battle_ctx.auto_op
                self._engine_hwnd = ctx.controller.game_win.get_hwnd()
                self._session_started = time.time()
                ctx.controller.battle_input_guard = self._input_guard
                ctx.controller.battle_action_guard = self._action_guard
                self._engine_op.execution_allowed = self._input_guard
                self._engine_op.execution_guard_factory = self._make_input_guard
                self._engine_op.event_only = self.config_sub_dir == 'dodge'
                self._engine_op.event_started_at = self._session_started
                battle_ctx.dodge_context.event_listener = self._event_listener
                battle_ctx.init_battle_context()
                battle_ctx.clear_all_states()
                battle_ctx.start_context_async()
                self._engine_started = True
                from src.controls.interaction import background_mode_selected
                self._last_settings = (config_name, background_mode_selected())
                self._watchdog_stop = threading.Event()
                self._actions_wake = threading.Event()
                threading.Thread(target=self._watch_input, args=(self._watchdog_stop, self._actions_wake),
                                 name='battle-input-watchdog', daemon=True).start()
                if self.config_sub_dir == 'dodge':
                    # Passive event subscription; both normal and periodic input are gated.
                    self._engine_op.start_running_async()
            self.info['助手状态'] = '等待闪避事件' if self.config_sub_dir == 'dodge' else '等待敌人'
            self.info['输入方式'] = message
            log.info(f'{self.name}识别已启动: {config_name}')
            return True
        except Exception as exc:
            self._stop_engine()
            self.log_error(f'{self.name}启动失败：{exc}', notify=True)
            return False

    def _stop_engine(self):
        with self._engine_lock:
            self._stop_engine_locked()

    def _stop_engine_locked(self):
        self._input_until = 0.0
        self._input_generation += 1
        if self._watchdog_stop is not None:
            self._watchdog_stop.set()
            self._actions_wake.set()
            self._watchdog_stop = None
        if self._engine_op is not None:
            try:
                battle_ctx = self.ctx.auto_battle_context
                # 上下文可能已被独立应用接管，不停止其它应用的新指令。
                if battle_ctx.auto_op is self._engine_op:
                    battle_ctx.stop_auto_battle()
                else:
                    self._engine_op.stop_running()
                # Cached templates may be reused by ordinary applications later.
                self._engine_op.execution_allowed = None
                self._engine_op.execution_guard_factory = None
                self._engine_op.event_only = False
                if battle_ctx.dodge_context.event_listener is self._event_listener:
                    battle_ctx.dodge_context.event_listener = None
                if self.ctx.controller.battle_input_guard is self._input_guard:
                    self.ctx.controller.battle_input_guard = None
                if getattr(self.ctx.controller, 'battle_action_guard', None) is self._action_guard:
                    self.ctx.controller.battle_action_guard = None
            except Exception as exc:
                log.warning(f'{self.name}停止异常: {exc}')
        self._reset_session_state()

    def _input_allowed(self):
        if self._input_phase == 'clash':
            return (self._clash_sender == threading.get_ident()
                    and self._session_input_allowed(self._clash_until))
        pending = getattr(self.ctx.auto_battle_context, 'directional_ultimate', None)
        phase_allowed = self._input_phase in ('normal', 'chain', 'boss') or (
            self._input_phase == 'ultimate' and pending is not None and pending.active)
        return phase_allowed and self._session_input_allowed()

    def _action_allowed(self, action):
        if not self._input_allowed():
            return False
        if self._counter_only_at and time.monotonic() >= self._counter_only_at:
            return self._input_phase == 'normal' and action == 'normal_attack'
        if self._input_phase == 'clash':
            return action == 'normal_attack'
        if self._input_phase == 'ultimate':
            pending = self.ctx.auto_battle_context.directional_ultimate
            return pending is not None and pending.allows(action)
        if self._input_phase == 'boss':
            return action in ('normal_attack', 'switch_next', 'dodge')
        return self._input_phase == 'normal' or action in ('chain_left', 'chain_right', 'chain_cancel')

    def _session_input_allowed(self, deadline=None):
        focus = current_focus(self.ctx)
        return (self.enabled and self._engine_started
                and self._engine_op is self.ctx.auto_battle_context.auto_op
                and (focus is None or focus.accepts_frame(getattr(self, '_gamepad_frame_time', None)))
                and time.monotonic() < (self._input_until if deadline is None else deadline)
                and time.monotonic() - self._last_frame_seen < self._frame_lease()
                and self._window_input_allowed())

    def _window_input_allowed(self):
        controller = self.ctx.controller
        window = controller.game_win
        return (window.get_hwnd() == self._engine_hwnd and window.is_win_valid
                and (controller.background_mode or getattr(controller, 'message_mode', False) or window.is_win_active))

    def _make_input_guard(self):
        generation = self._input_generation
        return lambda: generation == self._input_generation and self._input_allowed()

    def _suspend_actions(self, preserve_states=False):
        self._counter_only_at = 0.0
        record_event('assistant_suspend', task=self.name, was_running=self._actions_running,
                     throttle=f'assistant_suspend:{self.name}')
        self._input_until = 0.0
        self._input_generation += 1
        self._last_burst_end = time.monotonic() if preserve_states else None
        self._next_enemy_scan = 0.0
        self._arrow_since = None
        if not self._actions_running:
            return
        self._actions_running = False
        self._ui_paused = False
        if self._engine_op is not self.ctx.auto_battle_context.auto_op:
            return
        # Keep the model/audio alive; cancel the current sequence and held keys.
        if self.config_sub_dir == 'dodge':
            with self._engine_op._task_lock:
                self._engine_op._stop_running_task()
        else:
            self._engine_op.stop_running()
            if not preserve_states:
                self.ctx.auto_battle_context.clear_all_states()
        self.ctx.controller.btn_controller.reset()
        self.ctx.controller.is_moving = False
        self.info['助手状态'] = '等待闪避事件' if self.config_sub_dir == 'dodge' else '等待敌人'

    def _set_input_phase(self, phase, screenshot_time):
        if phase == self._input_phase:
            return
        previous = self._input_phase
        # A running directional ultimate owns a bounded, frame-verified selection.
        # Preserve its executor through HUD-free selection frames, but no other task.
        pending = getattr(self.ctx.auto_battle_context, 'directional_ultimate', None)
        continuing_ultimate = (self._actions_running and phase == 'ultimate'
                              and pending is not None and pending.active)
        self._input_phase = phase
        self._next_detail_check = 0.0
        self._last_screen_time = screenshot_time
        self._last_flash = None
        self._flash_absent_since = None
        self._next_enemy_scan = 0.0
        self._arrow_since = None
        if not continuing_ultimate:
            self._input_generation += 1
        record_event('assistant_input_phase', task=self.name, previous=previous, phase=phase,
                     captured_at=screenshot_time)
        if continuing_ultimate:
            self._ui_paused = False
            return
        if self._actions_running:
            # Cancel the old sequence before entering a cinematic/chain screen.
            # Keep the fixed deadline and character state across the animation.
            self._engine_op.stop_running()
            self.ctx.controller.btn_controller.reset()
            self.ctx.controller.is_moving = False
            self._ui_paused = phase in ('idle', 'clash')
            if not self._ui_paused:
                self._engine_op.start_running_async()
        elif self.config_sub_dir == 'dodge' and previous == 'idle' and phase == 'normal':
            self._engine_op.start_running_async()

    def _watch_input(self, stop_event, wake_event):
        while not stop_event.is_set():
            if not self._actions_running:
                # 每轮会话独立唤醒，重启时新线程不能清掉旧线程的停机通知。
                wake_event.clear()
                if not self._actions_running and not stop_event.is_set():
                    wake_event.wait()
                continue
            if stop_event.wait(0.02):
                return
            with self._engine_lock:
                if stop_event.is_set():
                    return
                if self._actions_running and not self._session_input_allowed():
                    self._suspend_actions(preserve_states=(self.config_sub_dir != 'dodge'
                        and self._input_phase == 'normal' and time.monotonic() >= self._input_until))
    def _on_dodge_event(self, state_name, screenshot_time):
        with self._engine_lock:
            now = time.time()
            if state_name is not None:
                record_event('assistant_dodge_event', task=self.name, event=state_name,
                             age=now-screenshot_time, captured_at=screenshot_time)
            reason = self._warning_rejection(screenshot_time, now)
            if reason is not None:
                if state_name is not None:
                    record_event('assistant_warning_rejected', warning=state_name, reason=reason,
                                 captured_at=screenshot_time, age=now-screenshot_time,
                                 throttle=f'warning_rejected:{self.name}:{reason}')
                return False
            if state_name is None:
                # One missed model frame must not re-arm the same attack.
                if self._flash_absent_since is None:
                    self._flash_absent_since = screenshot_time
                return False
            reason, throttle = self._warning_duplicate(state_name, screenshot_time)
            if reason is not None:
                record_event('assistant_warning_rejected', warning=state_name, reason=reason,
                             captured_at=screenshot_time, throttle=f'{throttle}:{self.name}')
                return False
            self._last_event_time = screenshot_time
            if self.config_sub_dir != 'dodge':
                # A fresh warning is also direct evidence of an active fight.
                if self._actions_running and time.monotonic() >= self._input_until:
                    self._suspend_actions(preserve_states=True)
                self._activate_combat(state_name)
                self._publish_dodge_event(state_name, screenshot_time)
                return True
            self._suspend_actions()
            # 本帧刚识别的后场状态仍有效，清理上次预警的动作即可。
            self.ctx.auto_battle_context.clear_all_states(preserve_team=True)
            self._engine_op.event_started_at = screenshot_time
            # Bounded response permits configured dodge/counter/assist follow-ups.
            self._input_until = time.monotonic() + 0.8
            # 极限支援的停顿比闪避长。原响应时间结束后仅接受模板中的普攻追击。
            self._counter_only_at = 0.0
            if state_name == '闪避识别-黄光':
                self._counter_only_at = self._input_until
                self._input_until += .45
            self._actions_running = True
            self._engaged = True
            self._actions_wake.set()
            self.info['助手状态'] = f'响应{state_name}'
            self._publish_dodge_event(state_name, screenshot_time)
            return True

    def _warning_rejection(self, screenshot_time, now):
        """当前预警不可处理的原因；None 表示可以进入去重与响应。"""
        if not self.enabled or not self._engine_started:
            return '助手已停止'
        if self._input_phase != 'normal':
            return '攻击按钮不可见或连携画面'
        if not self._window_input_allowed():
            return '窗口输入条件不满足'
        focus = current_focus(self.ctx)
        if focus is not None and not focus.accepts_frame(screenshot_time):
            return '等待手柄恢复后的新画面'
        if self._engine_op is not self.ctx.auto_battle_context.auto_op:
            return '战斗引擎已切换'
        if screenshot_time < self._session_started or screenshot_time < self._last_screen_time:
            return '旧画面结果'
        if not 0 <= now-screenshot_time <= .25:
            return '识别结果过期'
        return None

    def _warning_duplicate(self, state_name, screenshot_time):
        """重复预警判定 → (拒绝原因, 诊断节流名)；None 表示需要响应的新预警。

        同时推进闪光/声音时间戳：接受与拒绝路径都要调用本方法，保持跟踪节奏与拆分前一致。
        """
        # Audio and a colored flash often describe the same attack.
        if (state_name == '闪避识别-声音'
                and 0 <= screenshot_time-self._last_visual_warning_time < .35):
            return '同一次视觉预警的声音', 'warning_audio_duplicate'
        # A continuous flash is one event, even if the classifier sees it in many frames.
        is_flash = state_name != '闪避识别-声音'
        if (is_flash and self._flash_absent_since is not None
                and screenshot_time-self._flash_absent_since >= .08):
            self._last_flash = None
        repeated = (is_flash and self._last_flash == state_name
                    and screenshot_time - self._last_flash_time < 0.3)
        if is_flash:
            self._last_flash = state_name
            self._last_flash_time = screenshot_time
            self._flash_absent_since = None
            self._last_visual_warning_time = screenshot_time
        if repeated:
            return '持续闪光重复帧', 'warning_duplicate'
        if screenshot_time - self._last_event_time < 0.1:
            return '事件间隔过短', 'warning_duplicate'
        return None, None

    def _publish_dodge_event(self, state_name, screenshot_time):
        from onedragon.base.conditional_operation.state_recorder import StateRecord
        battle = self.ctx.auto_battle_context
        service = battle.state_record_service
        if (self.config_sub_dir == 'dodge' and state_name == '闪避识别-黄光'
                and getattr(battle, 'reserves_defeated', False)):
            # 保留黄光检测和去重记录，只切换模板动作，避免已阵亡的队友无法弹刀。
            record_event('assistant_dodge_fallback', task=self.name, warning=state_name,
                         response='红光动作', reason='后场角色均已阵亡', captured_at=screenshot_time)
            state_name = '闪避识别-红光'
        if self.config_sub_dir == 'auto_battle' and self.config.get('优先实时闪避', True):
            from zzz_od.auto_battle.atomic_op.realtime_response import WARNING_CODES
            service.batch_update_states([StateRecord('按键可用-普通攻击', screenshot_time),
                StateRecord(state_name, screenshot_time),
                StateRecord('自定义-实时闪避事件', screenshot_time, value=WARNING_CODES[state_name])])
        else:
            service.update_state(StateRecord(state_name, screenshot_time))

    def _frame_lease(self):
        return max(0.25, float(self.config.get('截图间隔秒', 0.02)) * 2)

    def _activate_combat(self, evidence, *, attack_hud_at=None):
        if not self._actions_running:
            record_event('assistant_combat_start', task=self.name, evidence=evidence,
                         duration=self.COMBAT_DURATION)
            # Immediate re-confirmation must not erase the current role/mode
            # and wait for avatar recognition to bootstrap a second time.
            continuing = (self._last_burst_end is not None
                          and time.monotonic() - self._last_burst_end <= .5)
            battle_ctx = self.ctx.auto_battle_context
            if not continuing:
                battle_ctx.clear_all_states(preserve_team=True)
            if attack_hud_at is not None:
                # 本帧已提交实时识别，清状态后用本帧已核验的普攻按钮启动首击。
                from onedragon.base.conditional_operation.state_recorder import StateRecord
                from zzz_od.auto_battle.auto_battle_state import BattleStateEnum
                battle_ctx.state_record_service.update_state(
                    StateRecord(BattleStateEnum.STATUS_NORMAL_ATTACK_READY.value, attack_hud_at))
            self._last_burst_end = None
            self._input_until = time.monotonic() + self.COMBAT_DURATION
            self._actions_running = True
            self._engaged = True
            self._actions_wake.set()
            self._ui_paused = False
            self._engine_op.start_running_async()
            self.info['触发原因'] = evidence

    def _confirm_combat(self, evidence, observed_at, *, attack_hud_at=None):
        if not self._actions_running:
            self._activate_combat(evidence, attack_hud_at=attack_hud_at)
        elif time.monotonic() < self._input_until <= observed_at + self.RECHECK_WINDOW:
            # 依据本次画面的时间续期，保持执行器和已按下的键连续。
            self._input_until = observed_at + self.COMBAT_DURATION
            record_event('assistant_combat_renew', task=self.name, evidence=evidence)

    def _schedule_enemy_scan(self, screen, battle_ctx, observed_at, screen_time, generation):
        with self._engine_lock:
            if (generation != self._input_generation or self._input_phase != 'normal'
                    or observed_at < self._next_enemy_scan
                    or (self._actions_running and self._input_until > observed_at + self.RECHECK_WINDOW)):
                return
            previous_due = self._next_enemy_scan
            self._next_enemy_scan = observed_at + self.ENEMY_SCAN_INTERVAL
            future = self._enemy_scans.submit('enemy', _enemy_scan_executor, self._scan_enemy,
                                              screen, battle_ctx, observed_at, screen_time, generation,
                                              previous_due == 0.0)
            if future is None:
                self._next_enemy_scan = previous_due
            else:
                future.add_done_callback(thread_utils.handle_future_result)

    def _scan_enemy(self, screen, battle_ctx, observed_at, screen_time, generation, first_probe):
        from zzz_od.auto_battle.battle_presence import detect_battle_presence

        evidence = detect_battle_presence(screen, battle_ctx, attack_hud_visible=True)
        with self._engine_lock:
            now = time.monotonic()
            if (generation != self._input_generation or not self.enabled or not self._engine_started
                    or battle_ctx is not self.ctx.auto_battle_context
                    or self._engine_op is not battle_ctx.auto_op or not self._window_input_allowed()
                    or self._input_phase != 'normal' or now - observed_at >= self._frame_lease()):
                return
            if evidence == '敌人方向箭头':
                if self._arrow_since is None or observed_at - self._arrow_last_seen > .3:
                    self._arrow_since = observed_at
                self._arrow_last_seen = observed_at
                if observed_at < self._arrow_since + self.ARROW_CONFIRM_DELAY:
                    self._next_enemy_scan = observed_at + self.ARROW_CONFIRM_DELAY
                    evidence = None
            else:
                self._arrow_since = None
            record_event('enemy_detection', task=self.name, evidence=evidence, captured_at=screen_time)
            if evidence is not None:
                self._confirm_combat(evidence, observed_at, attack_hud_at=screen_time)
            elif self._arrow_since is None:
                self._last_burst_end = None
                if first_probe and not self._actions_running:
                    # 开场敌人血条可能晚于普攻按钮出现，只提前补查一次。
                    self._next_enemy_scan = observed_at + self.FIRST_MISS_RECHECK_DELAY

    def on_create(self):
        super().on_create()
        if self.config_sub_dir == 'auto_battle' and isinstance(self, TriggerTask):
            # Creating ZzzContext here built the whole battle engine on the UI thread at startup.
            from ok import og
            og.my_app.when_context_ready(self._install_realtime_dodge_provider)
        from ok.core.events import communicate
        communicate.executor_paused.connect(self._on_executor_paused)

    def _install_realtime_dodge_provider(self, context):
        # Runs under the context lock: use only the passed context, never self.ctx.
        context.auto_battle_context.realtime_dodge_enabled_provider = (
            lambda: bool(self.config.get('优先实时闪避', True)))

    def _on_executor_paused(self, paused):
        if paused:
            self._stop_engine()

    def disable(self):
        with self._engine_lock:
            try:
                self._stop_engine()
            finally:
                super().disable()

    def on_destroy(self):
        from ok.core.events import communicate
        communicate.executor_paused.disconnect(self._on_executor_paused)
        self._stop_engine()
        super().on_destroy()

    def _update_interval(self):
        interval = self.config.get('截图间隔秒', 0.02)
        error = self.validate_config('截图间隔秒', interval)
        if error:
            self.log_error(error, notify=True)
            self.disable()
            return False
        from src.runtime.inference import recognition_interval
        self._detail_interval = recognition_interval()
        frame_interval = recognition_interval(battle=True)
        if self._input_phase == 'idle' and not self._actions_running:
            frame_interval = max(frame_interval, self._detail_interval)
        self.trigger_interval = max(float(interval), frame_interval)
        return self.enabled

    def _handle_clash(self, battle_ctx, screen_time, now):
        # A cinematic can outlast the ordinary ten-second burst. Never extend
        # that burst or run the template while the central prompt owns input.
        first = self._input_phase != 'clash'
        if first:
            self._set_input_phase('clash', screen_time)
            self._clash_until = now + 3.0
            self._clash_next_tap = now
        gap = now - self._clash_last_seen
        self._clash_last_seen = now
        self.info['助手状态'] = '首领对拼'
        if first or not 0 < gap <= .25 or now < self._clash_next_tap or now >= self._clash_until:
            return
        self._clash_sender = threading.get_ident()
        try:
            if self._action_allowed('normal_attack'):
                self._clash_next_tap = now + .12
                battle_ctx.normal_attack()
        finally:
            self._clash_sender = None

    def _process_battle_frame(self):
        if not self.enabled:
            return
        config_name = str(self.config.get(self.config_key,
                                          self.default_config.get(self.config_key, '全配队通用')))
        from src.controls.interaction import background_mode_selected
        settings = (config_name, background_mode_selected())
        if self._engine_started and (
                self._last_settings != settings or
                self.ctx.controller.game_win.get_hwnd() != self._engine_hwnd or
                self._engine_op is not self.ctx.auto_battle_context.auto_op):
            self._stop_engine()
        if not self._engine_started and not self._start_engine(config_name):
            self.disable()
            return
        if not self._window_input_allowed():
            with self._engine_lock:
                self._last_screen_time = time.time()
                self._suspend_actions()
                self.info['助手状态'] = '等待游戏前台（切走时暂停）'
            return
        battle_ctx = self.ctx.auto_battle_context
        battle_ctx.auto_ultimate_enabled = bool(self.config.get('自动终结技', True))
        raw_frame = self.frame
        captured_at = getattr(self.executor, '_last_frame_time', None) or None
        if raw_frame is not None and captured_at is not None and captured_at == self._last_capture_time:
            return
        self._last_capture_time = captured_at
        # 先跳过采集时已过期的共享帧，转换后仍需复查耗时导致的过期。
        if raw_frame is not None and captured_at is not None:
            wall_now = time.time()
            if wall_now - captured_at >= self._frame_lease():
                with self._engine_lock:
                    self._last_screen_time = wall_now
                    self._suspend_actions()
                return
        frame = self.ctx.controller.normalize_frame(raw_frame)
        geometry = getattr(self.ctx.controller, 'frame_geometry', None)
        if geometry:
            self.info['窗口分辨率'] = '×'.join(map(str, geometry['source']))
        if frame is None:
            with self._engine_lock:
                self._last_screen_time = time.time()
                self._suspend_actions()
            return
        now = time.monotonic()
        # 共享截图使用原始取帧时间，避免旧画面延长输入许可或触发过期预警。
        wall_now = time.time()
        screen_time = captured_at if captured_at is not None else wall_now
        frame_age = max(0.0, wall_now - screen_time)
        focus = current_focus(self.ctx)
        if frame_age >= self._frame_lease() or focus is not None and not focus.accepts_frame(screen_time):
            with self._engine_lock:
                self._last_screen_time = wall_now
                self._suspend_actions()
            return
        self._gamepad_frame_time = screen_time
        observed_at = now - frame_age
        self._last_frame_seen = observed_at
        from zzz_od.auto_battle.battle_presence import align_combat_hud
        hud_frame = align_combat_hud(frame, raw_frame.shape[1::-1])
        attack_hud = battle_ctx.is_normal_attack_btn_available(hud_frame)
        pending = getattr(battle_ctx, 'directional_ultimate', None)
        if pending is not None:
            pending.observe(frame, screen_time, attack_hud, raw_frame.shape[1::-1])
        selecting_ultimate = (self.config_sub_dir != 'dodge' and self._actions_running
                              and pending is not None and pending.active)
        if not attack_hud and not selecting_ultimate and self.config_sub_dir == 'auto_battle':
            from zzz_od.auto_battle.battle_presence import has_boss_clash
            if has_boss_clash(frame):
                with self._engine_lock:
                    if self.enabled and self._engine_started and self._engine_op is battle_ctx.auto_op:
                        self._handle_clash(battle_ctx, screen_time, now)
                return
        blocked_buttons = (False, False)
        if self._actions_running and self.config_sub_dir != 'dodge' and not selecting_ultimate:
            blocked_buttons = battle_ctx.match_boss_blocked_buttons(hud_frame, screen_time)
        boss_phase = blocked_buttons[0]
        with self._engine_lock:
            if not self.enabled or not self._engine_started:
                return
            if not attack_hud and not selecting_ultimate and not boss_phase and self._input_phase == 'normal':
                self._set_input_phase('idle', screen_time)
        chain_ui = False
        if not attack_hud and not selecting_ultimate and not boss_phase and self.config_sub_dir != 'dodge':
            from zzz_od.auto_battle.battle_presence import detect_chain_presence, has_chain_timer
            # A small UI probe is the only exception. No enemy/flash/role model
            # runs without the attack button; chain portraits confirm its UI.
            if has_chain_timer(frame):
                chain_ui = detect_chain_presence(frame, battle_ctx, timer_confirmed=True) is not None
        with self._engine_lock:
            if not self.enabled or not self._engine_started:
                return
            if selecting_ultimate:
                phase = 'ultimate'
            elif boss_phase:
                phase = 'boss'
            else:
                phase = 'normal' if attack_hud else 'chain' if chain_ui else 'idle'
            self._set_input_phase(phase, screen_time)
            if (self.config_sub_dir != 'dodge' and self._actions_running
                    and now >= self._input_until):
                self._suspend_actions(preserve_states=attack_hud)
            if self.config_sub_dir == 'dodge':
                if not attack_hud:
                    self._last_screen_time = screen_time
                    self._last_flash = None
                    self._suspend_actions()
            else:
                if chain_ui:
                    if not self._actions_running:
                        record_event('chain_detection', task=self.name, captured_at=screen_time)
                    self._confirm_combat('连携技', observed_at)
                elif not self._actions_running and not attack_hud:
                    self._last_burst_end = None
                    self.info['助手状态'] = '等待攻击按钮（暂停敌人检测）'
                if self._actions_running and self._ui_paused:
                    self.info['助手状态'] = '等待攻击按钮（动画期间暂停操作与战斗识别）'
                elif self._actions_running:
                    remaining = max(0.0, self._input_until - time.monotonic())
                    self.info['助手状态'] = f'战斗中：剩余 {remaining:.1f} 秒，到期前复检'
            scan_generation = self._input_generation
            check_detail = (attack_hud or boss_phase) and now >= self._next_detail_check
            if check_detail:
                next_due = self._next_detail_check + self._detail_interval
                self._next_detail_check = next_due if next_due > now else now + self._detail_interval
        stop_on_end = self.stop_on_result or bool(self.config.get('战斗结束停止', False))
        in_battle = battle_ctx.check_battle_state(
            frame, screen_time,
            check_battle_end_normal_result=stop_on_end,
            check_battle_end_hollow_result=stop_on_end,
            check_battle_end_defense_result=stop_on_end,
            passive=self.config_sub_dir == 'dodge' or not self._actions_running,
            attack_hud_visible=attack_hud, chain_ui_visible=chain_ui,
            hud_screen=hud_frame, blocked_buttons=blocked_buttons,
            frame_paced_warnings=True, check_detail=check_detail,
        )
        if stop_on_end and not in_battle:
            result = self._battle_result(frame)
            if result is not None:
                return result
        # 先提交实时预警；单独的敌情线程只接收空闲时的最新画面。
        if attack_hud and self.config_sub_dir != 'dodge':
            self._schedule_enemy_scan(hud_frame, battle_ctx, observed_at, screen_time, scan_generation)

    def _battle_result(self, frame):
        return self.ctx.auto_battle_context.last_check_end_result


class BattleTriggerTask(BattleFrameTask, TriggerTask):
    def enable(self):
        # UI 线程只更新启用状态，模型与控制器初始化交给执行线程。
        self.stop_battle_triggers()
        self.enable_passive_trigger()

    def should_trigger(self):
        return self._update_interval() and super().should_trigger()

    def run(self):
        result = self._process_battle_frame()
        if result is not None:
            self.log_info(f'战斗结束（{result}），已停用自动战斗', notify=True)
            self.disable()


class AutoCombatTask(BattleTriggerTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '自动战斗'
        self.description = '等待时每 150 毫秒扫描敌情，战斗到期前确认并续战；与闪避助手互斥'
        self.default_config.update({
            '_enabled': False, '战斗配置': '全配队通用', '自动终结技': True,
            '优先实时闪避': True, '战斗结束停止': False, '截图间隔秒': 0.02,
        })
        self.config_type['战斗配置'] = {
            'type': 'drop_down', 'options': list_battle_templates('auto_battle'),
        }
        self.config_description.update({
            '战斗配置': '切换后在下一次识别时重新加载指令',
            '自动终结技': '控制终结技自动释放，可在运行中调整',
            '优先实时闪避': '开启：黄光优先支援弹刀（默认空格/手柄RB），红光或声音闪避反击；关闭：按角色模板处理支援、闪避及无敌动作',
            '战斗结束停止': '识别到结算画面后停用此助手；下一场需重新启用',
        })

    @property
    def combat_active(self) -> bool:
        """Keep story detection suspended until the confirmed burst is rechecked."""
        # The dodge listener starts bursts on another thread under _engine_lock.
        with self._engine_lock:
            now = time.monotonic()
            clash = (self._input_phase == 'clash' and now < self._clash_until
                     and now - self._clash_last_seen < self._frame_lease())
            return (self.enabled and self._engine_started
                    and (self._actions_running or clash or (self._last_burst_end is not None
                         and now - self._last_burst_end <= .5)))


class DodgeAssistantTriggerTask(BattleTriggerTask):
    config_key = '闪避配置'
    config_sub_dir = 'dodge'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '闪避助手'
        self.description = '实时响应红光、黄光或声音提示，无事件时不操作；与自动战斗互斥'
        self.default_config.update({
            '_enabled': False, '闪避配置': '闪避', '截图间隔秒': 0.02,
        })
        self.config_type['闪避配置'] = {
            'type': 'drop_down', 'options': list_battle_templates('dodge'),
        }
        self.config_description['闪避配置'] = '切换后在下一次识别时重新加载闪避指令'
