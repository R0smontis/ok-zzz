"""Finish a directional ultimate only while its selection wheel is observed."""
import threading
import time

from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.conditional_operation.state_recorder import StateRecord
from onedragon.base.controller.input_guard import execution_input_allowed
from zzz_od.auto_battle.battle_presence import has_directional_ultimate_wheel


class AtomicDirectionalUltimate(AtomicOp):
    OP_NAME = '方向终结技'
    TIMEOUT = 6.0
    FRAME_TTL = 0.25

    def __init__(self, ctx, op_def):
        direction = op_def.data[0] if op_def.data else None
        if direction not in ('上', '下'):
            raise ValueError('方向终结技需要上或下分支')
        super().__init__(op_name=f'{self.OP_NAME}-{direction}')
        self.ctx = ctx
        self.direction = direction
        self.action = 'move_w' if direction == '上' else 'move_s'
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._deadline = 0.0
        self._frame_time = 0.0
        self._attack_hud = False
        self._wheel = False
        self._selected = False
        self._complete = False
        self._cast_started_at = 0.0

    @property
    def active(self):
        return (not self._stop_event.is_set() and not self._complete
                and self.ctx.auto_ultimate_enabled and time.monotonic() < self._deadline)

    def allows(self, action):
        if not self.active or not 0 <= time.time() - self._frame_time <= self.FRAME_TTL:
            return False
        return ((action == 'ultimate' and self._attack_hud and not self._selected)
                or (action == self.action and self._wheel))

    def observe(self, screen, screenshot_time, attack_hud, source_size=(1920, 1080)):
        if (not self.active or screenshot_time <= self._frame_time
                or not 0 <= time.time() - screenshot_time <= self.FRAME_TTL):
            return
        wheel = not attack_hud and has_directional_ultimate_wheel(screen, source_size)
        completed = False
        with self._lock:
            if screenshot_time <= self._frame_time or not self.active:
                return
            self._frame_time = screenshot_time
            self._attack_hud, self._wheel = attack_hud, wheel
            # A sent direction followed by the wheel disappearing into the cast is
            # distinct from returning to the ordinary HUD without casting.
            if self._selected and not wheel and not attack_hud:
                if not self._cast_started_at:
                    self._cast_started_at = screenshot_time
                elif screenshot_time - self._cast_started_at >= .1:
                    self._complete = completed = True
            else:
                self._cast_started_at = 0.0
        if completed:
            now = time.time()
            records = [StateRecord('自定义-快速释放天光', now),
                       StateRecord('自定义-不使用快速支援', now + .5)]
            if self.direction == '下':
                records.append(StateRecord('自定义-佩洛伊斯-buff', now))
            self.ctx.state_record_service.batch_update_states(records)

    def execute(self):
        if not self.ctx.auto_ultimate_enabled or not execution_input_allowed():
            return
        with self._lock:
            self._stop_event.clear()
            self._deadline = time.monotonic() + self.TIMEOUT
            self._frame_time = 0.0
            self._attack_hud = self._wheel = self._selected = self._complete = False
            self._cast_started_at = 0.0
        self.ctx.directional_ultimate = self
        attempts = 0
        try:
            if self.ctx.ultimate() is False:
                return
            now = time.time()
            self.ctx.state_record_service.batch_update_states([
                StateRecord('自定义-失衡时间', now, trigger_time_add=-2),
                StateRecord('自定义-动作不打断', now + (6 if self.direction == '上' else 5)),
            ])
            next_press = time.monotonic() + .15
            while self.active and execution_input_allowed():
                now = time.monotonic()
                if now >= next_press:
                    if self.allows(self.action) and attempts < 4:
                        method = getattr(self.ctx, self.action)
                        if method(press=True, press_time=.08) is not False:
                            with self._lock:
                                self._selected = True
                            attempts += 1
                        next_press = now + .2
                    elif self.allows('ultimate') and now < self._deadline - 3:
                        self.ctx.ultimate()
                        next_press = now + .15
                self._stop_event.wait(.02)
        finally:
            getattr(self.ctx, self.action)(release=True)
            if self.ctx.directional_ultimate is self:
                self.ctx.directional_ultimate = None

    def stop(self):
        self._stop_event.set()
        getattr(self.ctx, self.action)(release=True)
