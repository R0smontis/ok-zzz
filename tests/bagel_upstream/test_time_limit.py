# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_time_limit.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""结束条件（按局数 / 指定时刻 / 运行时长）纯时间函数单测。"""

from __future__ import annotations


from datetime import datetime


def test_parse_clock_next_occurrence_and_default_clock() -> None:
    """时刻解析兼容全角冒号；默认整点至少在当前时刻 1 小时之后；已过或正好到点取次日。"""
    from zzz_od.application.bagel import time_limit

    assert time_limit.parse_clock('1：05') == (1, 5)
    assert time_limit.parse_clock(' 23:59 ') == (23, 59)
    assert time_limit.parse_clock('24:00') is None
    assert time_limit.parse_clock('12:60') is None
    assert time_limit.parse_clock('abc') is None
    assert time_limit.format_clock(7, 5) == '07:05'

    base = datetime(2026, 12, 15, 22, 55, 0)
    assert time_limit.default_clock(base) == (0, 0)
    assert time_limit.default_clock(datetime(2026, 12, 15, 22, 0, 0)) == (23, 0)
    assert time_limit.default_clock(datetime(2026, 12, 15, 23, 30, 0)) == (1, 0)

    assert time_limit.next_occurrence(base, 23, 0) == datetime(2026, 12, 15, 23, 0, 0)
    assert time_limit.next_occurrence(base, 22, 55) == datetime(2026, 12, 16, 22, 55, 0)
    assert time_limit.next_occurrence(base, 9, 0) == datetime(2026, 12, 16, 9, 0, 0)


def test_plan_stop_bounds_and_warnings() -> None:
    """通宵 13 小时与 24 小时均允许启动并标 is_long；指定时刻不足 5 分钟标 is_soon；0.1h 换算为 6 分钟。"""
    from zzz_od.application.bagel import time_limit
    from zzz_od.application.bagel.defs import STOP_MODE_CLOCK, STOP_MODE_DURATION, STOP_MODE_OFF

    now = datetime(2026, 12, 15, 20, 0, 0)
    assert time_limit.plan_stop(now, now, STOP_MODE_OFF, '', 2.0) is None

    # 20:00 -> 次日 09:00（13 小时）：允许启动且标 is_long，不拒绝
    overnight = time_limit.plan_stop(now, now, STOP_MODE_CLOCK, '09:00', 2.0)
    assert overnight is not None
    assert overnight.is_long is True and overnight.is_soon is False
    assert overnight.stop_text == '指定时刻 09:00 到点'
    text, warn = time_limit.hint_text(overnight, now)
    assert warn is True and '超过 12 小时' in text

    # 22:55 -> 22:58（3 分钟）：标 is_soon
    late = datetime(2026, 12, 15, 22, 55, 0)
    soon = time_limit.plan_stop(late, late, STOP_MODE_CLOCK, '22:58', 2.0)
    assert soon is not None and soon.is_soon is True and soon.is_long is False
    text, warn = time_limit.hint_text(soon, late)
    assert warn is True and '不足 5 分钟' in text

    # 运行时长 0.1 小时 = 6 分钟；16 小时允许且标 is_long
    short_plan = time_limit.plan_stop(now, now, STOP_MODE_DURATION, '', 0.1)
    assert short_plan is not None and short_plan.planned_seconds == 360
    assert short_plan.stop_text == '运行时长 6 分 已满'
    assert short_plan.is_long is False

    long_plan = time_limit.plan_stop(now, now, STOP_MODE_DURATION, '', 16.0)
    assert long_plan is not None and long_plan.planned_seconds == 16 * 3600
    assert long_plan.is_long is True
