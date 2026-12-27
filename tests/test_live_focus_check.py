"""Read-only input desktop diagnostics use neither a live session nor a virtual pad."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.live import client, focus_check


def sample(monkeypatch, delays, reasons=(), pause=.02):
    t = 0.
    index = 0

    def blocked():
        nonlocal index, t
        t += delays[index % len(delays)]
        probe.reason = reasons[index] if index < len(reasons) else ''
        index += 1
        return bool(probe.reason)

    def sleep(_):
        nonlocal t
        t += pause

    probe = SimpleNamespace(blocked=blocked, close=Mock())
    monkeypatch.setattr(focus_check.gamepad_focus, 'InputDesktop', lambda: probe)
    result = focus_check._sample(1, .15, clock=lambda: t, sleep=sleep)
    probe.close.assert_called_once()
    return result


def test_clean_samples_and_shell_are_separate_from_slow_calls(monkeypatch):
    clean = sample(monkeypatch, [.001])
    assert 'stability' not in clean
    assert clean['ready'] and clean['max_ms'] == clean['p95_ms'] == 1
    assert clean['late_samples'] == clean['slow_queries'] == 0
    shell = sample(monkeypatch, [.001], ['文件资源管理器', '', '开始菜单', '开始菜单'])
    assert not shell['ready'] and not shell['slow_queries']
    assert shell['blocked'] == {'文件资源管理器': 1, '开始菜单': 2}


def test_slow_desktop_query_and_thread_delay_fail_closed(monkeypatch):
    slow = sample(monkeypatch, [.79, .002, .001])
    assert not slow['ready'] and slow['max_ms'] == 790 and slow['slow_queries'] == 2
    assert slow['late_samples'] >= slow['slow_queries'] and not slow['blocked']
    delayed = sample(monkeypatch, [.005], pause=.2)
    assert delayed['late_samples'] and not delayed['slow_queries'] and not delayed['ready']


@pytest.mark.parametrize('seconds', [0, 31])
def test_invalid_duration_does_not_start_thread(seconds):
    with pytest.raises(ValueError):
        focus_check.check_focus(seconds)


def test_probe_error_is_closed_and_sanitized(monkeypatch):
    probe = SimpleNamespace(blocked=Mock(side_effect=OSError('private')), close=Mock())
    monkeypatch.setattr(focus_check.gamepad_focus, 'InputDesktop', lambda: probe)
    result = focus_check.check_focus(1)
    assert not result['ready'] and 'private' not in result['error']
    probe.close.assert_called_once()


def test_blocked_native_probe_does_not_block_cli(monkeypatch):
    thread = Mock()
    thread.is_alive.return_value = True
    monkeypatch.setattr(focus_check.threading, 'Thread', Mock(return_value=thread))
    result = focus_check.check_focus(2)
    thread.join.assert_called_once_with(4)
    assert not result['ready'] and '时限' in result['error']


@pytest.mark.parametrize('ready', [True, False])
def test_cli_offline_exit_and_reserved_output(tmp_path, monkeypatch, ready):
    query = Mock(return_value=dict(ready=ready))
    monkeypatch.setattr(focus_check, 'check_focus', query)
    monkeypatch.setattr(client, 'LiveClient', Mock(side_effect=AssertionError))
    target = tmp_path / 'focus.json'
    assert client.run(['--root', str(tmp_path), '--output', str(target), 'focus-check',
                       '--seconds', '5']) == int(not ready)
    assert json.loads(target.read_text(encoding='utf-8')) == dict(ready=ready)
    assert client.run(['--output', str(tmp_path/'session.json'), 'focus-check']) == 1
    assert not (tmp_path/'session.json').exists()
    query.assert_called_once_with(5, details=False)


def test_detailed_query_keeps_partial_samples_separate(monkeypatch):
    t = 0.

    def blocked(*, checkpoint):
        nonlocal t
        t += .002
        checkpoint('input_desktop')
        if t < .1:
            return True
        t += .2
        checkpoint('foreground')
        return False

    def sleep(_):
        nonlocal t
        t += .03

    probe = SimpleNamespace(blocked=blocked, close=Mock(), reason='输入桌面切换')
    monkeypatch.setattr(focus_check.gamepad_focus, 'InputDesktop', lambda: probe)
    result = focus_check._sample(1, .15, details=True, clock=lambda: t, sleep=sleep)
    assert not result['ready'] and result['slow_queries'] > 0
    phases = result['phases']
    assert phases['input_desktop']['samples'] == result['samples']
    assert phases['input_desktop']['max_ms'] == 2
    assert phases['foreground']['samples'] == result['slow_queries'] < result['samples']
    assert phases['foreground']['slow_queries'] == result['slow_queries']
    assert phases['foreground']['p95_ms'] == 200
    assert result['stability']['slow_seconds'] == pytest.approx(.202 * result['slow_queries'])
    assert result['stability']['windows_after_settle'] == 0
    probe.close.assert_called_once()


def test_stability_counts_observed_windows_without_adding_slow_queries_or_gaps():
    def span(start, steps):
        return [(start + n / 10, start + n / 10 + .005, False) for n in range(steps)]

    records = span(0, 8) + [(.8, .805, True)] + span(.9, 6)
    records += [(1.5, 2.25, False)] + span(2.3, 5) + span(4.0, 7)
    assert focus_check._stability(records, .15, .35) == dict(
        settle_ms=350, slow_seconds=.75, longest_clean_ms=700,
        windows_after_settle=3, longest_after_settle_ms=300, seconds_after_settle=.6)


@pytest.mark.parametrize('data', [
    [], [(0., .3, False)], [(0., .001, True)], [(0., .001, False)],
    [(.1, .11, False), (.3, .31, False), (.6, .61, False)],
])
def test_stability_requires_consecutive_good_observations(data):
    result = focus_check._stability(data, .15, .35)
    assert result['longest_clean_ms'] == 0
    assert result['windows_after_settle'] == result['seconds_after_settle'] == 0
    assert result['longest_after_settle_ms'] == 0


def test_cli_details_do_not_open_a_live_session(monkeypatch):
    query = Mock(return_value=dict(ready=True, phases={}))
    monkeypatch.setattr(focus_check, 'check_focus', query)
    monkeypatch.setattr(client, 'LiveClient', Mock(side_effect=AssertionError))
    assert client.run(['focus-check', '--details']) == 0
    query.assert_called_once_with(4, details=True)
