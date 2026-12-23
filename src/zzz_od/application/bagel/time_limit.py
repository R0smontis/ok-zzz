# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/time_limit.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""时间结束条件：按局数、指定时刻（``HH:mm``）或运行时长（小时）三选一。

纯时间计算，不依赖 one_dragon 与 Qt：app 用它算截止时刻和停止原因，设置页用同一套
函数显示预计停止时间与提醒，两处口径不会分家。判定点只拿 ``TimeLimitPlan.deadline`` 和
``reason``，不自己拼文案。

时间口径是墙钟：运行时长从整个应用启动算起，暂停、等待、入场准备都照算；系统时间被
改时会跟着提前或延后，这是「墙钟」的代价，不做补偿。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from .defs import (
    LONG_RUN_WARN_SECONDS,
    MAX_RUN_HOURS,
    MIN_RUN_HOURS,
    SOON_STOP_WARN_SECONDS,
    STOP_MODE_CLOCK,
    STOP_MODE_DURATION,
)

_CLOCK_PATTERN = re.compile(r'(\d{1,2})\s*[:：]\s*(\d{1,2})')
"""抄写时刻常见全角冒号，一起接受；其他字符（含多余文字）一律视为非法。"""


def parse_clock(text: str) -> tuple[int, int] | None:
    """解析 ``HH:mm``，接受 ``H:mm`` 与全角冒号。

    Args:
        text: 设置页存下的时刻文本。

    Returns:
        (小时, 分钟)；空文本、格式不对或超出 0-23 / 0-59 时返回 None。
    """
    if type(text) is not str:
        return None
    matched = _CLOCK_PATTERN.fullmatch(text.strip())
    if matched is None:
        return None
    hour, minute = int(matched.group(1)), int(matched.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def format_clock(hour: int, minute: int) -> str:
    """写成两位的 ``HH:mm``，存回配置和日志都用这一种写法。"""
    return f'{hour:02d}:{minute:02d}'


def next_occurrence(now: datetime, hour: int, minute: int) -> datetime:
    """取 ``now`` 之后的最近一次 ``hour:minute``：还没到就今天，已过或正好到点就明天。"""
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target = target + timedelta(days=1)
    return target


def default_clock(now: datetime) -> tuple[int, int]:
    """首次启用指定时刻时的默认整点：至少在当前时刻 1 小时之后，避免临近整点仅剩几分钟。"""
    offset = 2 if (now.minute > 0 or now.second > 0 or now.microsecond > 0) else 1
    return (now.hour + offset) % 24, 0


def clamp_hours(hours: float) -> float:
    """将小时数夹在合法范围内，供内部时长换算兜底；启动校验由 ``BagelConfig.validate`` 负责。"""
    return min(max(hours, MIN_RUN_HOURS), MAX_RUN_HOURS)


def duration_minutes(hours: float) -> int:
    """小时换成整分钟：精确到分钟，最少 1 分钟。"""
    return max(1, round(clamp_hours(hours) * 60))


def format_span(seconds: float) -> str:
    """时长文案：「1 小时 05 分」「42 分」「42 秒」，不比秒更细。"""
    total = int(max(0.0, seconds))
    hours, rest = divmod(total, 3600)
    minutes, seconds_part = divmod(rest, 60)
    if hours:
        return f'{hours} 小时 {minutes:02d} 分' if minutes else f'{hours} 小时'
    if minutes:
        return f'{minutes} 分' if seconds_part == 0 else f'{minutes} 分 {seconds_part} 秒'
    return f'{seconds_part} 秒'


def _day_text(now: datetime, target: datetime) -> str:
    """提示里的日子：今天 / 明天 / 后天，再远写月日。"""
    days = (target.date() - now.date()).days
    return {0: '今天', 1: '明天', 2: '后天'}.get(days, f'{target.month} 月 {target.day} 日')


@dataclass(frozen=True)
class TimeLimitPlan:
    """本次运行的结束计划：启动时算一次，运行中不重算。"""

    mode: str
    """``STOP_MODE_CLOCK`` 或 ``STOP_MODE_DURATION``。"""
    start: datetime
    """本次运行的启动时刻，算「预计运行多久」的起点。"""
    deadline: datetime
    """到点时刻；判定点拿它和墙钟比，不看已跑多少局。"""
    reason: str
    """到点后的停止原因，写进应用结果、日志和运行记录。"""
    is_long: bool
    """预计运行超过 ``LONG_RUN_WARN_SECONDS``（12 小时）。"""
    is_soon: bool = False
    """指定时刻距离启动不足 ``SOON_STOP_WARN_SECONDS``（5 分钟）。"""

    @property
    def deadline_seconds(self) -> float:
        """截止时刻的 epoch 秒，和 ``time.time()`` 直接比。"""
        return self.deadline.timestamp()

    @property
    def planned_seconds(self) -> float:
        """预计运行总时长（截止时刻 - 启动时刻）。"""
        return (self.deadline - self.start).total_seconds()

    @property
    def stop_text(self) -> str:
        """总结与推送里的结束原因：写明是指定时刻到点还是运行时长已满。"""
        if self.mode == STOP_MODE_CLOCK:
            return f'指定时刻 {self.deadline:%H:%M} 到点'
        return f'运行时长 {format_span(self.planned_seconds)} 已满'

    def remaining_seconds(self, now: datetime) -> float:
        """离到点还有多少秒；已过点为负数。"""
        return self.deadline_seconds - now.timestamp()

    def describe(self, now: datetime) -> str:
        """一句话说明预计什么时候停：设置页提示行和启动日志共用。"""
        if self.remaining_seconds(now) <= 0:
            return f'预计停止时刻 {self.deadline:%H:%M} 已过，跑完当前这局就停'
        return (
            f'预计{_day_text(now, self.deadline)} {self.deadline:%H:%M} 停止'
            f'（约 {format_span(self.remaining_seconds(now))}后）'
        )


def plan_stop(
    start: datetime, now: datetime, mode: str, stop_at_time: str, max_run_hours: float,
) -> TimeLimitPlan | None:
    """按配置算本次运行的结束计划。

    Args:
        start: 应用启动时刻。指定时刻模式按 ``now`` 找下一个该时刻（天然在 24 小时内），
            运行时长模式按 ``start`` 加时长。
        now: 当前时刻；启动校验刚通过时与 ``start`` 相同，设置页做预览时也填当前时刻。
        mode: ``''`` / ``clock`` / ``duration``。
        stop_at_time: 指定时刻模式的 ``HH:mm``。
        max_run_hours: 运行时长模式的小时数。

    Returns:
        结束计划；未启用或时刻文本无法解析时返回 None（启动校验会先拦下非法配置）。
    """
    is_soon = False
    if mode == STOP_MODE_CLOCK:
        clock = parse_clock(stop_at_time)
        if clock is None:
            return None
        deadline = next_occurrence(now, *clock)
        planned = (deadline - start).total_seconds()
        is_soon = 0 < planned < SOON_STOP_WARN_SECONDS
        reason = f'已到指定时间 {format_clock(*clock)}'
    elif mode == STOP_MODE_DURATION:
        minutes = duration_minutes(max_run_hours)
        deadline = start + timedelta(minutes=minutes)
        reason = f'已运行 {format_span(minutes * 60)}'
    else:
        return None
    planned = (deadline - start).total_seconds()
    return TimeLimitPlan(
        mode=mode,
        start=start,
        deadline=deadline,
        reason=reason,
        is_long=planned > LONG_RUN_WARN_SECONDS,
        is_soon=is_soon,
    )


def hint_text(plan: TimeLimitPlan | None, now: datetime) -> tuple[str, bool]:
    """设置页提示行的文案和是否需要提醒标色。

    Args:
        plan: 当前启用条件的计划；配置不可用时为 None。
        now: 当前时刻。

    Returns:
        (文案, 是否提醒)。超过 12 小时或指定时刻不足 5 分钟时返回提醒态，但不拒绝启动。
    """
    if plan is None:
        return '填入合法的时刻或时长后开始计时', True
    description = plan.describe(now)
    if plan.is_long:
        limit_hours = LONG_RUN_WARN_SECONDS // 3600
        return (
            f'{description}，超过 {limit_hours} 小时请确认',
            True,
        )
    if plan.is_soon:
        return (
            f'{description}，不足 5 分钟可能只跑 1 局',
            True,
        )
    return description, False
