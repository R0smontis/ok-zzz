"""Measure the desktop probe without a debug session, game window or virtual controller."""
from collections import Counter, defaultdict
from math import ceil
import threading
import time

from onedragon.base.controller.pc_button import gamepad_focus


def _timings(samples, timeout):
    samples.sort()
    return dict(slow_queries=sum(value >= timeout for value in samples),
                max_ms=round(samples[-1] * 1000, 2),
                p95_ms=round(samples[ceil(.95 * len(samples)) - 1] * 1000, 2))


def _stability(samples, timeout, settle):
    """按实际采样间隔切段，只计入两次有效观测之间的时间。"""
    start = confirmed = previous = None
    windows = []
    longest = 0.
    slow = 0.
    for before, after, blocked in samples:
        late = previous is not None and after - previous >= timeout
        previous = before
        overdue = after - before >= timeout
        if overdue:
            slow += after - before
        if blocked or overdue or late:
            start = confirmed = None
        if blocked or overdue:
            continue
        if start is None:
            start = after
        longest = max(longest, after - start)
        # 每一段都从观察期结束后的第一张有效样本算起。
        if confirmed is None:
            if after - start >= settle:
                confirmed = after
                windows.append(0.)
        else:
            windows[-1] = after - confirmed
    return dict(settle_ms=round(settle * 1000), slow_seconds=round(slow, 3),
                longest_clean_ms=round(longest * 1000, 2),
                windows_after_settle=sum(value > 0 for value in windows),
                longest_after_settle_ms=round(max(windows, default=0.) * 1000, 2),
                seconds_after_settle=round(sum(windows), 3))


def _sample(seconds, timeout, *, details=False, clock=time.perf_counter, sleep=time.sleep):
    reasons = Counter()
    latencies = []
    phases = defaultdict(list)
    observations = []

    def checkpoint(name):
        nonlocal phase_started
        now = clock()
        phases[name].append(now - phase_started)
        phase_started = now

    late = 0
    max_gap = 0.
    start = clock()
    probe = gamepad_focus.InputDesktop()
    try:
        previous = clock()
        setup = previous - start
        while clock() - start < seconds:
            before = phase_started = clock()
            blocked = probe.blocked(checkpoint=checkpoint) if details else probe.blocked()
            after = clock()
            latencies.append(after - before)
            if details:
                observations.append((before, after, blocked))
            # 持键保护还会检查两次采样的间隔，独立记录线程调度过慢的情况。
            gap = after - previous
            max_gap = max(max_gap, gap)
            late += int(gap >= timeout)
            previous = before
            if blocked:
                reasons[probe.reason or '系统界面'] += 1
            sleep(.02)
        elapsed = clock() - start
    finally:
        probe.close()
    if not latencies:
        raise RuntimeError('未取得焦点样本')
    result = dict(ready=setup < timeout and not late and not reasons and len(latencies) >= 2,
                  seconds=round(elapsed, 3), samples=len(latencies),
                  setup_ms=round(setup * 1000, 2),
                  timeout_ms=round(timeout * 1000), late_samples=late,
                  max_gap_ms=round(max_gap * 1000, 2), blocked=dict(reasons),
                  **_timings(latencies, timeout))
    if details:
        result['stability'] = _stability(observations, timeout, gamepad_focus._SETTLE)
        result['phases'] = {name: dict(samples=len(values), **_timings(values, timeout))
                            for name, values in phases.items()}
    return result


def check_focus(seconds, *, details=False):
    if not 1 <= seconds <= 30:
        raise ValueError('焦点检测时长须为 1 到 30 秒')
    timeout = gamepad_focus._MAX_AGE
    result = {}

    def run():
        try:
            result.update(_sample(seconds, timeout, details=details))
        except Exception:
            result.update(ready=False, error='无法检测 Windows 输入桌面')

    # 线程附着到输入桌面。系统调用失去响应时，调用方仍能限时退出。
    thread = threading.Thread(target=run, name='focus-check', daemon=True)
    thread.start()
    # 单次检测前后各核对一次输入桌面，两次都可能落入系统调用的长等待。
    thread.join(seconds + 2)
    if thread.is_alive():
        return dict(ready=False, error='焦点检测未能在时限内返回')
    return result
