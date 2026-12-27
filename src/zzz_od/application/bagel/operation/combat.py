"""Give the battle engine exclusive input ownership during a Bagel encounter."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

import cv2
import numpy as np

from onedragon.base.controller.pc_button.gamepad_focus import current_focus
from onedragon.utils.log_utils import log
from zzz_od.auto_battle.battle_presence import align_combat_hud, detect_battle_presence
from ..route.spawn import fresh_spawn_frame

#: 战斗模式的默认自动战斗模板；预设对应队伍的模板由应用层按配置传入。
DEFAULT_COMBAT_TEMPLATE: str = '全配队通用'
_CLEAR_SECONDS = 3.0
_RECHECK_LOCK_SECONDS = 1.5
_LOCK_R2 = np.arange(-23, 24) ** 2
_LOCK_R2 = _LOCK_R2[:, None] + _LOCK_R2[None, :]
_LOCK_BAND = (14**2 <= _LOCK_R2) & (_LOCK_R2 <= 17**2)
_LOCK_CORE = _LOCK_R2 <= 10**2
_LOCK_RIM = (21**2 <= _LOCK_R2) & (_LOCK_R2 <= 23**2)


def _has_obscured_lock(screen) -> bool:
    """右上角背包栏可能盖住血条，只用残留锁定圈延后交还导航。"""
    if getattr(screen, 'shape', None) != (1080, 1920, 3):
        return False
    hsv = cv2.cvtColor(screen[300:700, 1440:1920], cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, (10, 140, 125), (30, 255, 255))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        _, _, w, h = cv2.boundingRect(c)
        if not (32 <= max(w, h) <= 43 and min(w, h) >= 22):
            continue
        (cx, cy), radius = cv2.minEnclosingCircle(c)
        x, y = round(cx), round(cy)
        if not (17 <= radius <= 22 and 23 <= x < mask.shape[1] - 23 and 23 <= y < mask.shape[0] - 23):
            continue
        ring = mask[y-23:y+24, x-23:x+24]
        dark = hsv[y-23:y+24, x-23:x+24, 2] < 105
        if (np.count_nonzero(ring[_LOCK_BAND]) >= _LOCK_BAND.sum() * .40
                and np.count_nonzero(dark[_LOCK_CORE]) >= _LOCK_CORE.sum() * .63
                and np.count_nonzero(dark[_LOCK_RIM]) >= _LOCK_RIM.sum() * .66):
            return True
    return False


def build_combat_guard(ctx: 'ZContext', op_name: str = DEFAULT_COMBAT_TEMPLATE) -> 'BagelCombatGuard':
    """构造战斗守卫；模板缺失时 ``init_auto_op`` 抛错，由应用层在启动检查阶段拒绝开始。

    集中在这一处构造是为了让应用层的接线只有一行：战斗模式在
    ``run_flow`` 里按模式分派时传 ``combat=build_combat_guard(self.ctx, ...)``。

    Args:
        ctx: 运行上下文。
        op_name: 自动战斗模板名；预设组合对应队伍的模板由应用层按配置选择，
            缺省用全配队通用。
    """
    return BagelCombatGuard(ctx, op_name)


if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext
    from collections.abc import Callable
    from ..vision.timer import ExtractionBudget
    from .operation import BagelOperation


class BagelCombatGuard:
    def __init__(self, ctx: ZContext, op_name: str) -> None:
        self.ctx = ctx
        self.battle = ctx.auto_battle_context
        self.battle.init_auto_op(op_name)
        self.battle.init_screen_area()
        self._observed: float | None = None
        self._hit: float | None = None
        self._first_evidence: str | None = None

    def _source_size(self) -> tuple[int, int]:
        geometry = getattr(self.ctx.controller, 'frame_geometry', None)
        source = geometry.get('source') if isinstance(geometry, dict) else None
        return tuple(source) if source else (1920, 1080)

    def _hud(self, screen: MatLike) -> MatLike:
        source = self._source_size()
        return align_combat_hud(screen, source) if source != (1920, 1080) else screen

    def seen(self, screen: MatLike, now: float) -> bool:
        """Require two positive captures within half a second; rereads never count twice."""
        if not fresh_spawn_frame(now, self._observed):
            # 采集失败可能沿用上一帧的时间戳，仍须丢掉之前的命中。
            self._hit = None
            return False
        self._observed = now
        evidence = detect_battle_presence(self._hud(screen), self.battle) if screen is not None else None
        if evidence is None:
            self._hit = None
            return False
        if self._hit is not None and now - self._hit <= 0.5:
            log.info('贝果战斗：确认接战，首帧%s，复核%s，间隔 %.0f 毫秒',
                     self._first_evidence, evidence, (now - self._hit) * 1000)
            self._hit = None
            return True
        if self._hit is not None:
            # 第一次命中后确认帧来得太晚：walker 一轮超过 0.5 秒时这里会反复出现，
            # 是实机校准确认窗口的直接证据；留日志而不是静默放过。
            log.info('贝果战斗：敌人证据确认超时（间隔 %.2fs），重新计第一次命中', now - self._hit)
        self._hit = now
        self._first_evidence = evidence
        return False

    def in_battle(self, screen: MatLike) -> bool:
        """单帧判断当前画面是否处于战斗（敌人血条/方向箭头/连携条任一可见）。"""
        if screen is None or getattr(screen, 'shape', None) != (1080, 1920, 3):
            return False
        hud = self._hud(screen)
        attack = self.battle.is_normal_attack_btn_available(hud)
        return detect_battle_presence(hud, self.battle, attack_hud_visible=attack) is not None

    def defer(self, stamp: float) -> None:
        """Require a fresh positive frame after waiting for navigation to release input."""
        self._hit = stamp
        self._first_evidence = '导航交接'

    def fight(
        self, op: BagelOperation, input_allowed: Callable[[], bool], *, budget: ExtractionBudget | None = None,
    ) -> str:
        deadline = time.monotonic() + 180
        from src.runtime import stage_watchdog
        from ..vision.timer import read_remaining_seconds
        next_clock_read = 0.0
        paused = getattr(op, 'pause_total_time', 0.0)
        last_stamp = op.last_screenshot_time
        clear_since = None
        lock_until = None
        running = False
        stopped_at_cutoff = False
        phase = None
        controller = self.ctx.controller
        previous_guard = getattr(controller, 'battle_action_guard', None)
        focus = current_focus(self.ctx)
        interruptions = focus.interruptions if focus is not None else 0

        def action_allowed(action: str) -> bool:
            # 异步模板可能仍在执行前一帧排下的动作；连携时不能把普攻送进选择界面。
            if (phase is None or not running or self.ctx.run_context.is_context_stop
                    or (focus is not None and not focus.accepts_frame(last_stamp, interruptions))
                    or getattr(op, 'pause_total_time', 0.0) != paused
                    or not self.ctx.run_context.is_context_running or not input_allowed()
                    or (previous_guard is not None and not previous_guard(action))):
                return False
            if phase == 'chain':
                return action in ('chain_left', 'chain_right', 'chain_cancel')
            if phase == 'ultimate':
                pending = self.battle.directional_ultimate
                return pending is not None and pending.allows(action)
            if phase == 'boss':
                return action in ('normal_attack', 'switch_next', 'dodge')
            return phase == 'normal'

        def suspend() -> None:
            nonlocal running, clear_since, phase, lock_until
            phase = None
            if running:
                self.battle.stop_auto_battle()
                running = False
            clear_since = None
            lock_until = None

        if controller is not None:
            controller.battle_action_guard = action_allowed
        try:
            while True:
                if self.ctx.run_context.is_context_stop:
                    return 'stopped'
                if not input_allowed():
                    return 'window-lost'
                if not self.ctx.run_context.is_context_running:
                    suspend()
                    time.sleep(0.1)
                    continue
                # 暂停/恢复也可能完整发生在一次截图或识别期间。路线的暂停回调
                # 已停止引擎，恢复后不能沿用旧的 running 标记或清场计时。
                total = getattr(op, 'pause_total_time', 0.0)
                if total != paused:
                    deadline += total - paused
                    paused = total
                    suspend()
                if time.monotonic() >= deadline:
                    return 'timeout'
                if focus is not None:
                    if focus.closed or current_focus(self.ctx) is not focus:
                        return 'window-lost'
                    if focus.interruptions != interruptions:
                        suspend()
                        interruptions = focus.interruptions
                op.screenshot()
                screen, stamp = op.last_screenshot, op.last_screenshot_time
                if screen is None or not fresh_spawn_frame(stamp, last_stamp):
                    suspend()
                    time.sleep(0.02)
                    continue
                if stamp - last_stamp >= _CLEAR_SECONDS:
                    # 两帧之间整个清场观察窗口都没有画面，不能直接判清场。
                    suspend()
                last_stamp = stamp
                if budget is not None:
                    # 与路线共用截图时间轴。只检查撤离底线，是否跳过容器由导航接回后决定。
                    budget.observe(self.ctx, screen, stamp)
                    if budget.decision(stamp, 0) == 'exit':
                        # 结算页会遮住倒计时。在本局截止帧已经结算时仍须按标题分流。
                        phase = None
                        self.battle.stop_auto_battle()
                        stopped_at_cutoff = True
                        title = op.bagel_result()
                        if title in ('VICTORY', 'DEFEAT'):
                            return 'extracted' if title == 'VICTORY' else 'defeated'
                        return 'time-low'
                monitor = stage_watchdog.active
                if monitor is not None and stamp >= next_clock_read:
                    next_clock_read = stamp + .5
                    seconds = read_remaining_seconds(self.ctx, screen)
                    if seconds is not None:
                        monitor.countdown(op, seconds)
                hud = self._hud(screen)
                attack = self.battle.is_normal_attack_btn_available(hud)
                if not attack or phase != 'normal':
                    phase = None
                evidence = detect_battle_presence(hud, self.battle, attack_hud_visible=attack)
                chain = evidence == '连携技'
                blocked = None if attack else (False, False)
                next_phase = 'normal' if attack else 'chain' if chain else None
                if running and next_phase is None:
                    # 与常驻战斗助手一致，仅保留已有方向终结技和已核验的首领禁用阶段。
                    pending = self.battle.directional_ultimate
                    if pending is not None and pending.active:
                        # 在放行动作之前更新轮盘状态，避免沿用上一帧的方向输入许可。
                        pending.observe(screen, stamp, attack, self._source_size())
                        if pending.active:
                            next_phase = 'ultimate'
                    else:
                        blocked = self.battle.match_boss_blocked_buttons(hud, stamp)
                        if blocked[0]:
                            next_phase = 'boss'
                if next_phase is None:
                    # 暂停菜单、搜查面板与过场均会遮住普攻；先停异步输入，再做结算 OCR。
                    suspend()
                title = op.bagel_result()
                if title is not None:
                    return 'extracted' if title == 'VICTORY' else 'defeated'
                # 系统界面拦截期间游戏仍会倒计时或结算。恢复后重新核验敌情再启动战斗。
                if focus is not None and not focus.accepts_frame(stamp, interruptions):
                    suspend()
                    continue
                if self.ctx.run_context.is_context_stop:
                    return 'stopped'
                if not self.ctx.run_context.is_context_running or getattr(op, 'pause_total_time', 0.0) != paused:
                    suspend()
                    continue
                if not input_allowed():
                    return 'window-lost'
                if next_phase is None:
                    continue
                if evidence is not None or not attack:
                    clear_since = None
                    lock_until = None
                elif clear_since is None:
                    clear_since = stamp
                elif stamp - clear_since >= _CLEAR_SECONDS:
                    # 右侧背包栏可能短暂挡住敌人。锁定圈只能延后交还导航，
                    # 不单独接战、不继续出招，最多复查一次。
                    if lock_until is None:
                        if not _has_obscured_lock(hud):
                            return 'cleared'
                        phase = None
                        if running:
                            self.battle.stop_auto_battle()
                            running = False
                        lock_until = stamp + _RECHECK_LOCK_SECONDS
                    elif stamp >= lock_until:
                        return 'cleared'
                    continue
                if not running:
                    # 交权后可能已离开战斗；暂停、丢帧后也需要重新看到敌人或连携。
                    if evidence is None:
                        continue
                    self.battle.start_auto_battle()
                    running = True
                phase = next_phase
                self.battle.check_battle_state(screen, stamp, attack_hud_visible=attack, hud_screen=hud,
                                               chain_ui_visible=chain, blocked_buttons=blocked)
        finally:
            self._hit = None
            self._observed = last_stamp
            phase = None
            try:
                if not stopped_at_cutoff:
                    self.battle.stop_auto_battle()
            finally:
                if controller is not None and controller.battle_action_guard is action_allowed:
                    controller.battle_action_guard = previous_guard
