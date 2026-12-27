"""Summarize a run/wait JSONL trace locally, including an in-progress one."""
from collections import Counter
import json
import math
from pathlib import Path

from src.live.route_progress import navigation_sample
from src.live.run_settings import run_settings


class GamepadDelta:
    """累计相邻采样之间的增量。更换设备使计数归零时从新基数继续。"""

    def __init__(self):
        self._last = {}
        self._interruptions = 0
        self._seconds = 0.

    def observe(self, row):
        for key in ('gamepad_interruptions', 'gamepad_wait_seconds'):
            if key not in row:
                continue
            value = row[key]
            delta = max(0, value - self._last.get(key, value))
            self._last[key] = value
            if key == 'gamepad_interruptions':
                self._interruptions += delta
            else:
                self._seconds += delta

    def result(self):
        return dict(interruptions=self._interruptions, seconds=round(self._seconds, 3))


def _valid_fields(row):
    if 'navigation' in row and navigation_sample(row['navigation']) is None:
        return False
    if 'countdown_seconds' in row:
        value = row['countdown_seconds']
        if type(value) is not int or not 0 <= value <= 86400:
            return False
    if 'gamepad_interruptions' in row:
        count = row['gamepad_interruptions']
        if type(count) is not int or count < 0:
            return False
    if 'gamepad_wait_seconds' in row:
        waited = row['gamepad_wait_seconds']
        if type(waited) not in (float, int) or not 0 <= waited < math.inf:
            return False
    if 'image' in row:
        frame = row.get('frame_id')
        if type(frame) is not int or frame < 0 or row['image'] != f'{frame}.jpg':
            return False
    if any(row.get(k) is not None and not isinstance(row[k], str)
           for k in ('operation', 'step', 'node', 'app', 'task', 'hit', 'interruption')):
        return False
    if any(k in row and type(row[k]) is not bool for k in ('fresh', 'fighting', 'gamepad_blocked', 'end')):
        return False
    counts = row.get('battle_actions')
    if counts is None:
        return True
    if not isinstance(counts, dict) or type(counts.get('index')) is not int:
        return False
    for kind in ('sent', 'skipped'):
        values = counts.get(kind, {})
        if not isinstance(values, dict) or any(type(n) is not int or n < 0 for n in values.values()):
            return False
    return True


def _events(path):
    elapsed = 0.
    ended = False
    with path.open('rb') as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                if not line.endswith(b'\n') and not ended:
                    # The writer can be in the middle of its final record.
                    return
                raise ValueError(f'时间线第 {number} 行格式错误') from None
            when = event.get('elapsed') if isinstance(event, dict) else None
            if (ended or type(when) not in (float, int) or when > 1e12 or not math.isfinite(when)
                    or when < elapsed or not ('frame_id' in event or event.get('end') is True)
                    or not _valid_fields(event)):
                raise ValueError(f'时间线第 {number} 行缺少采样字段或时间顺序错误')
            elapsed = when
            ended = event.get('end') is True
            yield event


def _phase(row):
    if row.get('gamepad_blocked'):
        return 'gamepad'
    if not row.get('fresh', True):
        return 'stale'
    if row.get('fighting'):
        return 'battle'
    return 'step' if row.get('step') or row.get('node') else 'other'


def matches_focus(row, text):
    """无应用节点的战斗演示和常驻助手同样可以按运行状态取帧。"""
    term = text.casefold()
    if any(term in (row.get(key) or '').casefold()
           for key in ('task', 'app', 'operation', 'step', 'node', 'hit')):
        return True
    if row.get('gamepad_blocked') and (term in ('手柄', '手柄拦截') or term in (row.get('interruption') or '').casefold()):
        return True
    return bool(row.get('fighting') and term in ('战斗', '战斗中'))


def summarize(path: Path, limit=5, *, sheet=None, match=None, between=None, tiles=None):
    """Use observed intervals, never extrapolate past the last complete row."""
    if not 1 <= limit <= 50 or path.suffix.lower() != '.jsonl':
        raise ValueError('请指定 .jsonl 时间线，条数范围为 1 至 50')
    if sheet is None and any(x is not None for x in (match, between, tiles)):
        raise ValueError('拼图筛选参数需要与 --sheet 一起使用')
    if tiles is not None and not 1 <= tiles <= 24:
        raise ValueError('拼图张数应为 1 至 24')
    if between is not None and not 0 <= between[0] <= between[1] < math.inf:
        raise ValueError('拼图起止时间须为递增的非负秒数')
    selected = {}
    totals, actions = Counter(), {'sent': Counter(), 'skipped': Counter()}
    latest_actions = {}
    last_navigation = None
    settings = {}
    longest, repeats, pauses, battles = [], [], [], []
    last = current = group = result = point = None
    at = 0.
    samples = 0
    images = set()
    pad = GamepadDelta()
    for row in _events(path):
        at = row['elapsed']
        if last is not None:
            totals[_phase(last)] += at - last['elapsed']
        if current is not None:
            current['seconds'] = round(at - current['start'], 3)
        if group is not None:
            group['seconds'] = round(at - group['start'], 3)
        if row.get('end'):
            result = {k: row.get(k) for k in ('workflow', 'success', 'matched', 'task_reason',
                                              'task_error', 'reached_breakpoint')}
            continue
        samples += 1
        if 'navigation' in row:
            last_navigation = dict(elapsed=at, **navigation_sample(row['navigation']))
        values = run_settings(row.get('app'), row.get('settings'))
        if values:
            settings[row['app']] = values
        # 服务累计时钟包含采样间隙里的短中断。仅计入这段观察期间的增量。
        pad.observe(row)
        if row.get('hit'):
            point = row['hit']
        counts = row.get('battle_actions') or {}
        if counts:
            if counts.get('index') != latest_actions.get('index'):
                latest_actions = {}
            for kind, total in actions.items():
                before = latest_actions.get(kind, {})
                for name, n in counts.get(kind, {}).items():
                    total[name] += max(0, n - before.get(name, 0))
            latest_actions = counts

        phase = _phase(row)
        operation = row.get('operation') or row.get('app') or row.get('task')
        step = row.get('step') or row.get('node')
        if group and (phase != 'step' or (operation, row.get('task')) != (group['operation'], group['task'])
                      or row.get('counter') != last.get('counter')):
            group = None
        if phase == 'step':
            if group is None:
                group = dict(task=row.get('task'), operation=operation, start=at, seconds=0.,
                             frame_id=row.get('frame_id'), visits=Counter())
                repeats.append(group)
            if not group['visits'] or not current or current['step'] != step:
                group['visits'][step] += 1
        if phase == 'battle':
            # 仅用战斗中的实际采样。系统拦截、过场和换队均另起一段。
            if (not last or _phase(last) != 'battle' or row.get('task') != last.get('task')
                    or operation != current['operation'] or step != current['step']):
                current = dict(start=at, seconds=0., frame_id=row.get('frame_id'), operation=operation, step=step)
                battles.append(current)
            if 'countdown_seconds' in row:
                current.setdefault('first_countdown', row['countdown_seconds'])
                current['last_countdown'] = row['countdown_seconds']
        elif phase not in ('step', 'gamepad'):
            current = None
        elif phase == 'gamepad':
            if (not current or 'reason' not in current
                    or row.get('gamepad_interruptions') != last.get('gamepad_interruptions')):
                current = dict(start=at, seconds=0., frame_id=row.get('frame_id'),
                               reason=row.get('interruption'), step=step)
                pauses.append(current)
        elif (current is None or 'reason' in current or _phase(last) == 'battle' or current['step'] != step
              or current['operation'] != operation or row.get('task') != last.get('task')
              or row.get('counter') != last.get('counter')):
            current = dict(start=at, seconds=0., frame_id=row.get('frame_id'), operation=operation, step=step)
            longest.append(current)
        if 'image' in row:
            images.add(row['image'])
            if sheet is not None and (between is None or between[0] <= at <= between[1]):
                if not match or matches_focus(row, match):
                    selected.setdefault(row['image'], dict(image=row['image'], frame_id=row['frame_id'],
                        elapsed=at, phase=_phase(row), operation=row.get('operation'),
                        step=row.get('step') or row.get('node')))
            for span in (current, group):
                if span is not None:
                    span.setdefault('first_image', row['image'])
                    span['last_image'] = row['image']
        last = row
    if not samples and result is None:
        raise ValueError('时间线中尚无完整记录')

    def top(items):
        return sorted(items, key=lambda item: item['seconds'], reverse=True)[:limit]

    summary = dict(samples=samples, images=len(images), elapsed=at, finished=result is not None, result=result, hit=point,
                   observed_seconds={key: round(value, 3) for key, value in totals.items()},
                   gamepad_delta=pad.result(),
                   longest_steps=top(longest),
                   repeated_steps=top(g for g in repeats if any(n >= 3 for n in g['visits'].values())),
                   gamepad_waits=top(pauses), battle_actions=actions)
    if settings:
        summary['settings'] = settings
    if last_navigation is not None:
        summary['last_navigation'] = last_navigation
    if battles:
        summary['battles'] = battles[-limit:]
    if sheet is not None:
        from src.live.trace_sheet import write_sheet
        summary['sheet'] = write_sheet(path, sheet, list(selected.values()), tiles or 12)
    return summary
