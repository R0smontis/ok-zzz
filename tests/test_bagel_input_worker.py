# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: tests/test_input_worker.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""前进线程的短按节拍：用真实线程和记录按键时刻的假控制器检查停顿下限。"""

import time
from unittest.mock import Mock

import pytest

from zzz_od.application.bagel.route import input_worker
from zzz_od.application.bagel.route.input_worker import STEP_REST_SECONDS, BagelInputWorker


class _Keys:
    """只记录 W 的按下和松开时刻。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, float]] = []

    def move_w(self, press: bool = False, release: bool = False) -> None:
        self.events.append(('down' if press else 'up', time.time()))

    def rests(self) -> list[float]:
        """每次松开到下一次按下的间隔。"""
        return [b[1] - a[1] for a, b in zip(self.events, self.events[1:], strict=False)
                if a[0] == 'up' and b[0] == 'down']


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> tuple[BagelInputWorker, _Keys]:
    keys = _Keys()
    ctx = Mock()
    ctx.controller.move_w = keys.move_w
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)
    result = BagelInputWorker(ctx)
    yield result, keys
    result.shutdown()


def _wait(predicate, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    while not predicate():
        assert time.time() < deadline, '等待超时'
        time.sleep(0.002)


def test_back_to_back_steps_keep_rest(worker: tuple[BagelInputWorker, _Keys]) -> None:
    """上一步一松键就请求下一步，按下也要等停顿满。"""
    w, keys = worker
    for _ in range(4):
        _wait(lambda: not w.forward_step_active())
        assert w.step_forward(0.03)
    _wait(lambda: not w.forward_step_active())
    rests = keys.rests()
    assert len(rests) == 3
    assert min(rests) >= STEP_REST_SECONDS


def test_hold_then_step_releases_and_rests(worker: tuple[BagelInputWorker, _Keys]) -> None:
    """持续前进中改为短按：先松键，停顿满了才按下这一步。"""
    w, keys = worker
    w.hold_forward()
    _wait(lambda: w.forward_held_seconds() is not None)
    assert w.step_forward(0.03)
    _wait(lambda: not w.forward_step_active())
    assert [e[0] for e in keys.events] == ['down', 'up', 'down', 'up']
    assert keys.rests()[0] >= STEP_REST_SECONDS


def test_trusted_initial_ratio_lifts_warmup_cap_and_chunks_large_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无记忆首局受 45 度热身限幅；跨局可信起步值放开上限，<=120 度单段直发，>120 度拆两段连发。"""
    monkeypatch.setattr(input_worker, 'TURN_SAMPLE_INTERVAL', 0.002)
    monkeypatch.setattr(input_worker, 'TURN_CHUNK_INTERVAL', 0.0)
    monkeypatch.setattr(input_worker, 'TURN_POST_TURN_QUIET', 10.0)

    mem = input_worker.TurnRatioMemory()
    assert not mem.trusted
    mem.absorb(1.5, input_worker.TURN_HINT_MIN_SAMPLES, -19.0)
    assert mem.trusted and mem.hint == 1.5

    cold_sent: list[float] = []
    cold = input_worker._TurnWorker(cold_sent.append, lambda: 0.0, initial_ratio=1.0, trust_initial_ratio=False)
    try:
        cold.submit(150.0)
        _wait(lambda: len(cold_sent) >= 1)
        assert cold_sent == [pytest.approx(45.0)]
    finally:
        cold.stop()

    mid_sent: list[float] = []
    mid = input_worker._TurnWorker(
        mid_sent.append, lambda: 0.0, initial_ratio=mem.hint, trust_initial_ratio=mem.trusted,
    )
    try:
        mid.submit(110.0)
        _wait(lambda: len(mid_sent) >= 1)
        assert mid_sent == [pytest.approx(110.0 / 1.5)]
    finally:
        mid.stop()

    warm_sent: list[float] = []
    warm = input_worker._TurnWorker(
        warm_sent.append, lambda: 0.0, initial_ratio=mem.hint, trust_initial_ratio=mem.trusted,
    )
    try:
        warm.submit(150.0)
        _wait(lambda: len(warm_sent) >= 2)
        assert len(warm_sent) == 2
        assert sum(warm_sent) == pytest.approx(100.0)
    finally:
        warm.stop()

def test_turn_worker_waits_without_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """暂停转向时不应以固定频率截图；收到目标后才恢复采样。"""
    monkeypatch.setattr(input_worker, 'TURN_SAMPLE_INTERVAL', 0.002)
    calls = 0
    sent: list[float] = []

    def sample() -> float:
        nonlocal calls
        calls += 1
        return 0.0

    worker = input_worker._TurnWorker(sent.append, sample)
    try:
        time.sleep(0.03)
        assert calls == 0
        worker.submit(20.0)
        _wait(lambda: bool(sent))
        assert calls >= input_worker.TURN_STABLE_FRAMES
        assert sent == [pytest.approx(20.0)]
    finally:
        worker.stop()
    assert not worker._thread.is_alive()


@pytest.fixture
def manual_turn_loop(monkeypatch):
    """Drive the real loop at exact wakeups without sleeps or background sampling."""
    loop = input_worker._TurnWorker._loop
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)
    now = [100.0]
    monkeypatch.setattr(input_worker.time, 'monotonic', lambda: now[0])
    sample = Mock(return_value=0.0)
    sent = []
    worker = input_worker._TurnWorker(sent.append, sample)

    def run(*actions):
        remaining = iter(actions)
        worker._wake = Mock()
        worker._wake.wait.side_effect = lambda timeout=None: next(remaining)(timeout)
        loop(worker)

    yield worker, now, sample, sent, run
    worker.stop()


def test_idle_history_is_discarded_before_the_first_submitted_turn(manual_turn_loop):
    worker, _, sample, sent, run = manual_turn_loop
    worker._history.extend([0.0] * input_worker.TURN_STABLE_FRAMES)
    worker._still_since = 99.0

    def idle(timeout):
        assert timeout is None
        sample.assert_not_called()
        assert not worker._history and worker._still_since is None
        worker.submit(20.0)

    def collecting(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        assert not sent

    def dispatched(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        assert sample.call_count == input_worker.TURN_STABLE_FRAMES
        assert sent == [20.0]
        worker.stop()

    run(idle, collecting, collecting, dispatched)


@pytest.mark.parametrize('pending,quiet', [
    (3.0, input_worker.TURN_SMALL_POST_QUIET),
    (12.0, input_worker.TURN_POST_TURN_QUIET),
])
def test_post_turn_quiet_skips_sampling_until_the_deadline(manual_turn_loop, pending, quiet):
    worker, now, sample, sent, run = manual_turn_loop
    worker._pending = pending
    worker._anchor = 0.0
    worker._pending_at = now[0]

    def first_quiet(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        sample.assert_not_called()
        now[0] += quiet / 2

    def second_quiet(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        sample.assert_not_called()
        now[0] = worker._pending_at + quiet + 1e-6

    def sampled(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        sample.assert_called_once_with()
        assert not sent
        worker.stop()

    run(first_quiet, second_quiet, sampled)


def test_expired_target_becomes_idle_even_when_heading_is_unreadable(manual_turn_loop):
    worker, now, sample, sent, run = manual_turn_loop
    sample.return_value = None
    worker.submit(20.0)

    def expire(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        now[0] += input_worker.TURN_TARGET_FRESH_SECONDS + 1e-6

    def idle(timeout):
        assert timeout is None
        sample.assert_called_once_with()
        assert not sent and not worker._history
        worker.stop()

    run(expire, idle)


def test_navigation_turn_reuses_three_distinct_fresh_frames(manual_turn_loop, monkeypatch):
    worker, now, sample, sent, run = manual_turn_loop
    monkeypatch.setattr(input_worker.time, 'time', lambda: now[0])
    worker.submit(29, observation=(100., 0.))

    def repeat(timeout):
        assert not sent and list(worker._history) == [0.]
        worker.submit(29, observation=(100., 0.))

    def advance(timeout):
        assert not sent
        now[0] += .1
        worker.submit(29, observation=(now[0], 0.))

    def dispatched(timeout):
        sample.assert_not_called()
        assert sent == [29.]
        worker.stop()

    run(repeat, repeat, advance, advance, dispatched)


def test_stale_navigation_frame_cannot_complete_a_turn(manual_turn_loop, monkeypatch):
    worker, now, sample, sent, run = manual_turn_loop
    monkeypatch.setattr(input_worker.time, 'time', lambda: now[0])
    worker.submit(29, observation=(100., 0.))

    def second(timeout):
        now[0] += .1
        worker.submit(29, observation=(now[0], 0.))

    def stale(timeout):
        assert len(worker._history) == 2
        now[0] += 2
        worker.submit(29, observation=(100.2, 0.))

    def fresh(timeout):
        worker.submit(29, observation=(now[0], 0.))

    def stopped(timeout):
        sample.assert_not_called()
        assert not sent and list(worker._history) == [0.]
        worker.stop()

    run(second, stale, fresh, stopped)


def test_cancel_inside_a_split_turn_cannot_rearm_old_work(manual_turn_loop):
    worker, _, sample, sent, _ = manual_turn_loop
    worker.submit(70.)
    worker._pending = 70.
    worker._anchor = 0.

    def interrupt(part):
        sent.append(part)
        worker.submit(None)
        worker.submit(10.)

    worker._handler = interrupt
    worker._dispatch_turn(70., 2, worker._epoch)
    assert sent == [35.]
    assert worker._target == 10.
    assert worker._pending is worker._anchor is None
    sample.assert_not_called()


def test_delayed_frame_from_the_turn_quiet_period_is_ignored(manual_turn_loop, monkeypatch):
    worker, now, sample, sent, run = manual_turn_loop
    monkeypatch.setattr(input_worker.time, 'time', lambda: now[0])
    worker._pending = 14.
    worker._pending_at = now[0]
    worker._anchor = 0.
    now[0] += input_worker.TURN_POST_TURN_QUIET + .03
    worker.submit(18, observation=(100.01, 8.))

    def quiet(_):
        assert not sent and not worker._history
        worker.submit(None)

    def idle(timeout):
        assert timeout is None
        assert worker._anchor is worker._pending is None
        sample.assert_not_called()
        worker.stop()

    run(quiet, idle)


def test_pausing_discards_history_before_a_new_target(manual_turn_loop):
    worker, _, sample, sent, run = manual_turn_loop
    worker._history.extend([0.0] * input_worker.TURN_STABLE_FRAMES)
    worker._still_since = 99.0
    worker.submit(None)
    worker.submit(20.0)

    def collecting(timeout):
        assert timeout == input_worker.TURN_SAMPLE_INTERVAL
        assert not sent and worker._still_since is None

    def dispatched(timeout):
        assert sample.call_count == input_worker.TURN_STABLE_FRAMES
        assert sent == [20.0]
        worker.stop()

    run(collecting, collecting, dispatched)

 
def test_chunked_sample_isolated_and_prior_plus_outlier_guard_protect_ratio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """拆段样本不写单段峰值箱；跨局先验权重防早局噪声劫持；偶发离群值忽略、连续 3 次放行。"""
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)
    tw = input_worker._TurnWorker(
        lambda _: None, lambda: 0.0, initial_ratio=1.5, trust_initial_ratio=True,
    )
    try:
        # 拆 2 段样本（倍率 1.7）：只消费放行，不污染单段比例，也不计入 turn_samples
        tw._pending = 80.0
        tw._pending_chunks = 2
        tw._anchor = 0.0
        assert tw._learn(0.0, 80.0, 136.0) is True
        assert tw.turn_ratio == pytest.approx(1.5)
        assert tw.turn_samples == 0

        # 跨局先验权重 3 票：2 个略偏高样本（1.90，在 1.5*1.4=2.1 内）仍不撼动 1.5
        for _ in range(2):
            tw._pending = 40.0
            tw._pending_chunks = 1
            tw._anchor = 0.0
            assert tw._learn(0.0, 40.0, 76.0) is True
        assert tw.turn_ratio == pytest.approx(1.5)
        assert tw.turn_samples == 2

        # 偶发离群样本（3.0 > 1.5*1.4=2.1）连续 2 次均被忽略，正常样本到达后清零离群计数
        for _ in range(2):
            tw._pending = 20.0
            tw._pending_chunks = 1
            tw._anchor = 0.0
            assert tw._learn(0.0, 20.0, 60.0) is True
        assert tw.turn_samples == 2
        tw._pending = 40.0
        tw._pending_chunks = 1
        tw._anchor = 0.0
        assert tw._learn(0.0, 40.0, 60.0) is True
        assert tw._outlier_streak == 0
        assert tw.turn_samples == 3
        assert tw._peak_count == input_worker.TURN_RATIO_PRIOR_WEIGHT + 1

        # 真实灵敏度变化到 2.5：前 2 次带外样本拦截，第 3 次起连续放行，累计超过先验（4 票）后切到 2.5
        for _ in range(6):
            tw._pending = 20.0
            tw._pending_chunks = 1
            tw._anchor = 0.0
            assert tw._learn(0.0, 20.0, 50.0) is True
        assert tw.turn_ratio == pytest.approx(1.5)
        tw._pending = 20.0
        tw._pending_chunks = 1
        tw._anchor = 0.0
        assert tw._learn(0.0, 20.0, 50.0) is True
        assert tw.turn_ratio == pytest.approx(2.5)
    finally:
        tw.stop()


def test_small_turn_releases_without_still_timeout_and_big_target_preempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """<8 度微调需有 >=0.5 度变化或满 0.4 秒宽限才放行；>=8 度转向宽限后遇 >=45 度新目标抢先放行。"""
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)
    now = [100.0]
    monkeypatch.setattr(input_worker.time, 'monotonic', lambda: now[0])
    tw = input_worker._TurnWorker(lambda _: None, lambda: 0.0)
    try:
        # <8 度小微调：宽限内画面未动仍等待，避免转稳前提前补转；满 0.4 秒宽限或已有变化即放行
        tw._pending = 3.0
        tw._pending_at = 100.0
        tw._anchor = 10.0
        now[0] = 100.2
        assert tw._learn(10.0, 3.0, 10.0) is False
        assert tw._learn(10.0, 3.0, 11.0) is True
        assert tw._pending is None

        tw._pending = 3.0
        tw._pending_at = 100.0
        tw._anchor = 10.0
        now[0] = 100.45
        assert tw._learn(10.0, 3.0, 10.0) is True
        assert tw._pending is None

        # >=8 度转向：宽限内仍等待；宽限过后无大目标进静止计时，遇 >=45 度新目标立刻放行
        tw._pending = 12.0
        tw._pending_at = 100.0
        tw._anchor = 10.0
        tw._target = 15.0
        now[0] = 100.2
        assert tw._learn(10.0, 12.0, 10.0) is False
        now[0] = 100.5
        assert tw._learn(10.0, 12.0, 10.0) is False
        assert tw._still_since == 100.5
        tw._target = 100.0
        assert tw._learn(10.0, 12.0, 10.0) is True
        assert tw._pending is None
    finally:
        tw.stop()


def test_tap_interact_presses_pad_a_through_the_controller_chain() -> None:
    """开箱与拾取的交互键：后台手柄模式下 controller.interact 解析为 xbox A，不是键盘 F。

    2026-11-27 手动 probe 误判「walker 键盘 F 手柄模式失效」——实际上 input_worker
    的 tap_interact 走 controller.interact，后台模式 enable_xbox 后 action_keys
    的 interact 就是 XboxButtonEnum.A；开箱失败是提示闪烁时序问题，不是按错键。
    本条锁住整条链路：配置 → 控制器 → input_worker。
    """
    from zzz_od.config.game_config import GameConfig
    from onedragon.base.controller.pc_button.xbox_button_controller import XboxButtonEnum
    from zzz_od.application.bagel.route.input_worker import BagelInputWorker, TAP_INTERACT

    ctx = Mock()
    game_config = GameConfig(instance_idx=0)
    assert game_config.get_action_keys('xbox')['interact'] == XboxButtonEnum.A.value.value

    # input_worker 的 tap 指令调用 controller.interact（press→sleep→release），
    # 全程不接触键盘键名。
    pressed = []
    ctx.controller.interact = lambda press=False, release=False, **kw: pressed.append('down' if press else 'up')
    w = BagelInputWorker(ctx)
    try:
        command = input_worker._Command(TAP_INTERACT, duration=0.01)
        w._run_instant(command)
    finally:
        w.shutdown()
    assert pressed[:2] == ['down', 'up']  # shutdown 还会补一次松开
