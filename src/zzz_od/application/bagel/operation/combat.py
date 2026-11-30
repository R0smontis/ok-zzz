"""Give the battle engine exclusive input ownership during a Bagel encounter."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from onedragon.utils.log_utils import log
from zzz_od.auto_battle.battle_presence import align_combat_hud, detect_battle_presence

#: 战斗模式的默认自动战斗模板；预设对应队伍的模板由应用层按配置传入。
DEFAULT_COMBAT_TEMPLATE: str = '全配队通用'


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
    from .operation import BagelOperation


class BagelCombatGuard:
    def __init__(self, ctx: ZContext, op_name: str) -> None:
        self.ctx = ctx
        self.battle = ctx.auto_battle_context
        self.battle.init_auto_op(op_name)
        self.battle.init_screen_area()
        self._observed: float | None = None
        self._hit: float | None = None

    def _hud(self, screen: MatLike) -> MatLike:
        geometry = getattr(self.ctx.controller, 'frame_geometry', None)
        return align_combat_hud(screen, geometry['source']) if isinstance(geometry, dict) else screen

    def seen(self, screen: MatLike, now: float) -> bool:
        """Require two positive captures within half a second; rereads never count twice."""
        if self._observed is not None and now <= self._observed:
            return False
        self._observed = now
        if screen is None or detect_battle_presence(self._hud(screen), self.battle) is None:
            self._hit = None
            return False
        if self._hit is not None and now - self._hit <= 0.5:
            self._hit = None
            return True
        if self._hit is not None:
            # 第一次命中后确认帧来得太晚：walker 一轮超过 0.5 秒时这里会反复出现，
            # 是实机校准确认窗口的直接证据；留日志而不是静默放过。
            log.info('贝果战斗：敌人证据确认超时（间隔 %.2fs），重新计第一次命中', now - self._hit)
        self._hit = now
        return False

    def defer(self, stamp: float) -> None:
        """Require a fresh positive frame after waiting for navigation to release input."""
        self._hit = stamp

    def fight(self, op: BagelOperation, input_allowed: Callable[[], bool]) -> str:
        deadline = time.monotonic() + 180
        last_stamp = op.last_screenshot_time
        clear_since = None
        running = False
        try:
            while time.monotonic() < deadline:
                if self.ctx.run_context.is_context_stop:
                    return 'stopped'
                if not input_allowed():
                    return 'window-lost'
                if not self.ctx.run_context.is_context_running:
                    if running:
                        self.battle.stop_auto_battle()
                        running = False
                    clear_since = None
                    time.sleep(0.1)
                    continue
                op.screenshot()
                screen, stamp = op.last_screenshot, op.last_screenshot_time
                if screen is None or stamp <= last_stamp:
                    time.sleep(0.02)
                    continue
                last_stamp = stamp
                title = op.bagel_result()
                if title is not None:
                    return 'extracted' if title == 'VICTORY' else 'defeated'
                if not self.ctx.run_context.is_context_running:
                    continue
                if not input_allowed():
                    return 'window-lost'
                if not running:
                    self.battle.start_auto_battle()
                    running = True
                hud = self._hud(screen)
                attack = self.battle.is_normal_attack_btn_available(hud)
                evidence = detect_battle_presence(hud, self.battle, attack_hud_visible=attack)
                if evidence is not None or not attack:
                    clear_since = None
                elif clear_since is None:
                    clear_since = stamp
                elif stamp - clear_since >= 3.0:
                    return 'cleared'
                self.battle.check_battle_state(screen, stamp, attack_hud_visible=attack, hud_screen=hud)
            return 'timeout'
        finally:
            self._hit = None
            self._observed = last_stamp
            self.battle.stop_auto_battle()
