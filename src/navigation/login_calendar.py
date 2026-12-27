"""登录时弹出的「星途赴约」七日奖励。手柄焦点和可领取状态分别核验。"""
from dataclasses import dataclass

import numpy as np

from src.controls.gamepad import press as pad
from src.navigation.common import focus_mask, in_rect, norm_text
from src.navigation.menus import CENTER_REWARD_BUTTON, label_focused, obtained_confirm


# 以 1920×1080 画面中每张卡片的状态栏中心为基准。第七天独占一列。
_CELLS = ((1000, 570), (1250, 570), (1500, 570),
          (1000, 838), (1250, 838), (1500, 838), (1737, 838))
_STATES = ('领取', '已领取', '未解锁')


def _card_states(words):
    states = []
    for x, y in _CELLS:
        labels = {word for word, point in words if word in _STATES
                  and abs(point.x - x) <= 52 and abs(point.y - y) <= 22}
        states.append(next(iter(labels)) if len(labels) == 1 else None)
    return states


def _focus(mask):
    found = []
    for i, (x, y) in enumerate(_CELLS):
        # 奖励按钮也是绿色。只读两侧外框，避开按钮和卡片顶端的装饰。
        half_width = 105 if i == 6 else 119
        left = mask[y - 195:y - 45, x - half_width - 9:x - half_width + 9]
        right = mask[y - 195:y - 45, x + half_width - 9:x + half_width + 9]
        if min(np.mean(left), np.mean(right)) > .18:
            found.append(i)
    return found[0] if len(found) == 1 else None


def _direction(current, target):
    if current == 6:
        return 'dpad_left'
    if target == 6:
        return 'dpad_right'
    if current // 3 != target // 3:
        return 'dpad_down' if current < 3 else 'dpad_up'
    return 'dpad_right' if current < target else 'dpad_left'


@dataclass
class LoginCalendar:
    pending: int | None = None
    attempts: int = 0
    misses: int = 0
    actions: int = 0

    def _wait(self, op, reason):
        self.misses += 1
        if self.misses > 8:
            return op.round_fail(f'星途赴约：{reason}')
        return op.round_retry(f'星途赴约：{reason}', wait=.6)

    def _send(self, op, key, status, *, day=None):
        if self.actions >= 30:
            return op.round_fail('星途赴约操作次数达到上限')
        if op.gamepad_interrupted or not pad(op.ctx, key):
            return op.round_retry('星途赴约手柄操作受阻，重新核验画面', wait=.3)
        self.misses = 0
        self.actions += 1
        if day is not None:
            self.pending = day
            self.attempts += 1
        return op.round_wait(status, wait=1 if key == 'a' else .6)

    def step(self, op, screen, words):
        if self.pending is not None and any(w == '获得' for w, _ in words):
            confirm = obtained_confirm(op, screen)
            if (confirm is not None and in_rect(confirm.center, CENTER_REWARD_BUTTON)
                    and label_focused(screen, confirm.center)):
                return self._send(op, 'a', f'确认星途赴约第 {self.pending + 1} 天奖励')
            return self._wait(op, '等待奖励确认按钮')

        states = _card_states(words)
        if None in states or screen.shape[:2] != (1080, 1920):
            return self._wait(op, '等待七张卡片的状态')
        if self.pending is not None:
            if states[self.pending] == '已领取':
                self.pending = None
                self.attempts = 0
            elif self.attempts >= 2 or self.misses < 2:
                return self._wait(op, '等待领取状态更新')
        if '领取' not in states:
            if self.pending is not None:
                return self._wait(op, '等待已领取标记')
            return self._send(op, 'b', '星途赴约已无可领取奖励，返回')

        mask = focus_mask(screen)
        current = _focus(mask)
        if current is None:
            return self._wait(op, '等待唯一选框')
        target = states.index('领取')
        if current != target:
            return self._send(op, _direction(current, target), f'星途赴约第 {current + 1} 天，选择第 {target + 1} 天')
        x, y = _CELLS[target]
        if np.mean(mask[y - 12:y + 12, x - 86:x + 86]) < .45:
            return self._wait(op, '等待可领取按钮高亮')
        return self._send(op, 'a', f'领取星途赴约第 {target + 1} 天，等待实际结果', day=target)


def login_calendar_step(op, screen, result_map):
    calendar = getattr(op, '_login_calendar', None)
    if calendar is None:
        if not any(norm_text(key) == '星途赴约' for key in result_map):
            return None
        op._login_calendar = calendar = LoginCalendar()
    words = [(norm_text(key), row.center) for key, rows in result_map.items() for row in rows]
    if (calendar.pending is None and not any(word == '星途赴约' for word, _ in words)
            and sum(state is not None for state in _card_states(words)) < 4):
        op._login_calendar = None
        return None
    return calendar.step(op, screen, words)
