"""Combat activation and release use new captures, not loop iterations."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zzz_od.application.bagel.operation import combat
from zzz_od.application.bagel.operation.combat import BagelCombatGuard


@pytest.fixture
def encounter(monkeypatch):
    battle = Mock()
    battle.is_normal_attack_btn_available.side_effect = lambda frame: frame != 'menu'
    state = SimpleNamespace(is_context_stop=False, is_context_running=True)
    ctx = SimpleNamespace(auto_battle_context=battle, controller=None, run_context=state)
    monkeypatch.setattr(combat, 'detect_battle_presence', lambda frame, *_args, **_kwargs:
                        '敌人血条' if frame == 'enemy' else None)
    return BagelCombatGuard(ctx, '全配队通用'), battle, state


def test_enemy_confirmation_rejects_stale_frames_and_expired_hits(encounter):
    guard, _, _ = encounter
    assert not guard.seen('enemy', 1.0)
    assert not guard.seen('enemy', 1.0)
    assert not guard.seen('enemy', 0.9)
    assert not guard.seen('enemy', 1.6)
    assert not guard.seen('clear', 1.7)
    assert not guard.seen('enemy', 1.8)
    assert guard.seen('enemy', 2.0)


def test_clear_requires_three_seconds_of_fresh_visible_attack_hud(encounter):
    guard, battle, _ = encounter
    frames = iter([(1.1, 'enemy'), (2.0, 'clear'), (2.0, 'clear'), (5.0, 'menu'),
                   (5.1, 'clear'), (8.0, 'clear'), (8.1, 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'cleared'
    assert op.last_screenshot_time == 8.1
    battle.stop_auto_battle.assert_called_once()


def test_combat_pause_releases_before_waiting_and_cancellation_does_not_restart(encounter, monkeypatch):
    guard, battle, state = encounter
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time = 1.1
        op.last_screenshot = 'enemy'

    def pause(*_args, **_kwargs):
        state.is_context_running = False

    def cancel_after_pause(_):
        battle.stop_auto_battle.assert_called_once()
        state.is_context_stop = True

    op.screenshot = screenshot
    battle.check_battle_state.side_effect = pause
    monkeypatch.setattr(combat.time, 'sleep', cancel_after_pause)
    assert guard.fight(op, lambda: True) == 'stopped'
    battle.start_auto_battle.assert_called_once()


def test_exception_during_battle_releases_inputs(encounter):
    guard, battle, _ = encounter
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time = 1.1
        op.last_screenshot = 'enemy'

    op.screenshot = screenshot
    battle.check_battle_state.side_effect = RuntimeError('识别失败')
    with pytest.raises(RuntimeError, match='识别失败'):
        guard.fight(op, lambda: True)
    battle.stop_auto_battle.assert_called_once()


def test_captured_frame_cannot_start_combat_after_focus_moves(encounter):
    guard, battle, _ = encounter
    focused = True
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        nonlocal focused
        focused = False
        op.last_screenshot_time = 1.1
        op.last_screenshot = 'enemy'

    op.screenshot = screenshot
    assert guard.fight(op, lambda: focused) == 'window-lost'
    battle.start_auto_battle.assert_not_called()
    battle.stop_auto_battle.assert_called_once()


def test_result_page_ends_the_fight_with_its_outcome(encounter):
    """VICTORY and DEFEAT share one layout: the title decides the outcome the walker reports."""
    guard, _, _ = encounter
    for title, outcome in (('VICTORY', 'extracted'), ('DEFEAT', 'defeated')):
        op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda t=title: t)

        def screenshot(op=op):
            op.last_screenshot_time, op.last_screenshot = 1.1, 'result'

        op.screenshot = screenshot
        assert guard.fight(op, lambda: True) == outcome
