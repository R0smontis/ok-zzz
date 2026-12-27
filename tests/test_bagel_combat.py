"""Combat activation and release use new captures, not loop iterations."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from zzz_od.application.bagel.operation import combat
from zzz_od.application.bagel.operation import operation as bagel_operation_mod
from zzz_od.application.bagel.operation.combat import DEFAULT_COMBAT_TEMPLATE, BagelCombatGuard, build_combat_guard
from zzz_od.application.bagel.operation.operation import BagelOperation
from zzz_od.application.bagel.route import route_walker
from zzz_od.application.bagel.route.input_worker import BagelInputWorker
from zzz_od.application.bagel.route.route_model import BEACON, BagelRoute, BagelRoutePoint
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.vision import timer


def test_encounter_logs_both_confirmed_signals_and_delay(encounter, monkeypatch):
    guard, *_ = encounter
    info = Mock()
    monkeypatch.setattr(combat.log, 'info', info)
    assert not guard.seen('enemy', 1.0)
    assert not guard.seen('clear', 1.1)
    info.assert_not_called()
    assert not guard.seen('chain', 1.25)
    assert guard.seen('enemy', 1.5)
    assert info.call_args.args[1:] == ('连携技', '敌人血条', 250)


@pytest.fixture
def encounter(monkeypatch):
    battle = Mock()
    battle.directional_ultimate = None
    battle.match_boss_blocked_buttons.return_value = (False, False)
    battle.is_normal_attack_btn_available.side_effect = lambda frame: frame in ('enemy', 'clear')
    state = SimpleNamespace(is_context_stop=False, is_context_running=True)
    controller = SimpleNamespace(battle_action_guard=None)
    ctx = SimpleNamespace(auto_battle_context=battle, controller=controller, run_context=state)
    monkeypatch.setattr(combat, 'detect_battle_presence', lambda frame, *_args, **_kwargs:
                        {'enemy': '敌人血条', 'chain': '连携技'}.get(frame))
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


def test_in_battle_detects_enemy_panel_on_one_frame(monkeypatch):
    """锚点被战斗锁住时单帧即可确认，不依赖两次命中窗口。"""
    battle = Mock()
    battle.is_normal_attack_btn_available.return_value = True
    ctx = SimpleNamespace(auto_battle_context=battle, controller=SimpleNamespace(), run_context=SimpleNamespace())
    guard = BagelCombatGuard(ctx, '全配队通用')
    seen = []
    monkeypatch.setattr(combat, 'detect_battle_presence',
                        lambda frame, *_a, attack_hud_visible=None: seen.append((frame.shape, attack_hud_visible)) or '敌人血条')
    assert guard.in_battle(np.zeros((1080, 1920, 3), np.uint8))
    assert seen == [((1080, 1920, 3), True)]
    assert not guard.in_battle(np.zeros((720, 1280, 3), np.uint8))
    assert not guard.in_battle(None)


def test_lost_frame_with_reused_timestamp_cancels_enemy_confirmation(encounter):
    guard, _, _ = encounter
    assert not guard.seen('enemy', 1.0)
    assert not guard.seen(None, 1.0)
    assert not guard.seen('enemy', 1.1)
    assert guard.seen('enemy', 1.2)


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
    battle.stop_auto_battle.assert_called()
    battle.start_auto_battle.assert_called_once()


def test_obscured_target_needs_a_bordered_arc_near_the_bag():
    image = np.full((1080, 1920, 3), 170, np.uint8)
    square = image[420:467, 1756:1803]
    # 橙色实体图标、中心区域的圆环及黑边不足的圆环均不是背包遮挡。
    square[combat._LOCK_R2 <= 19**2] = (250, 165, 12)
    assert not combat._has_obscured_lock(image)
    square[combat._LOCK_R2 < 12**2] = 25
    assert not combat._has_obscured_lock(image)
    square[combat._LOCK_R2 <= 23**2] = 30
    square[(combat._LOCK_R2 >= 12**2) & (combat._LOCK_R2 <= 19**2)] = (245, 170, 20)
    square[:29, :23] = 37
    assert combat._has_obscured_lock(image)
    image[420:467, 756:803] = square
    square[:] = 170
    assert not combat._has_obscured_lock(image)


@pytest.mark.parametrize('enemy_returns', [True, False])
def test_bag_cover_delays_handoff_once_without_using_the_ring_to_attack(encounter, monkeypatch, enemy_returns):
    guard, battle, _ = encounter
    lock = Mock(return_value=True)
    monkeypatch.setattr(combat, '_has_obscured_lock', lock)
    samples = [(1.1, 'enemy'), (1.3, 'clear'), (3., 'clear'), (4.4, 'clear'), (4.9, 'clear')]
    if enemy_returns:
        samples.extend([(5.2, 'enemy'), (5.5, 'clear'), (7., 'clear'), (8.6, 'clear')])
        lock.side_effect = [True, False]
    else:
        samples.extend([(5.35, 'clear'), (6., 'clear')])
    frames = iter(samples)
    op = SimpleNamespace(last_screenshot_time=1., bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)
        if 4.9 <= op.last_screenshot_time <= 5.2:
            battle.stop_auto_battle.assert_called_once()
            assert not guard.ctx.controller.battle_action_guard('normal_attack')

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'cleared'
    assert op.last_screenshot_time == samples[-1][0]
    assert lock.call_count == (2 if enemy_returns else 1)
    assert battle.start_auto_battle.call_count == (2 if enemy_returns else 1)
    assert not any(4.4 <= c.args[1] < 5.2 for c in battle.check_battle_state.call_args_list)


@pytest.mark.parametrize('gap', [(2.5, None), (2.0, 'clear'), (1.8, 'enemy'), (5.2, 'clear')],
                         ids=['missing', 'replayed', 'out-of-order', 'capture-gap'])
def test_combat_lost_frames_cancel_actions_and_restart_clear_observation(encounter, gap, monkeypatch):
    guard, battle, _ = encounter
    monkeypatch.setattr(combat.time, 'sleep', lambda _: None)
    frames = iter([(1.1, 'enemy'), (2.0, 'clear'), gap, (4.6, 'clear'), (5.5, 'clear'),
                   (5.6, 'enemy'), (6.0, 'clear'), (7.5, 'clear'), (9.0, 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)
        if op.last_screenshot_time == 5.5:
            battle.stop_auto_battle.assert_called_once()
            battle.start_auto_battle.assert_called_once()

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'cleared'
    assert op.last_screenshot_time == 9.0
    assert battle.start_auto_battle.call_count == 2
    assert battle.stop_auto_battle.call_count == 2


def test_combat_does_not_start_on_a_menu_or_empty_hud(encounter):
    guard, battle, _ = encounter
    frames = iter([(1.1, 'menu'), (1.2, 'clear'), (3.1, 'clear'), (4.2, 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'cleared'
    battle.start_auto_battle.assert_not_called()
    battle.check_battle_state.assert_not_called()


def test_active_engine_stops_before_menu_ocr_and_waits_for_new_enemy(encounter):
    guard, battle, _ = encounter
    controller = guard.ctx.controller
    frames = iter([(1.1, 'enemy'), (1.3, 'clear'), (2.0, 'menu'), (2.1, 'clear'),
                   (4.5, 'clear'), (4.6, 'enemy'), (5.0, 'clear'), (7.0, 'clear'), (8.0, 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    def result():
        if 2.0 <= op.last_screenshot_time <= 4.6:
            battle.stop_auto_battle.assert_called_once()
            battle.start_auto_battle.assert_called_once()
            assert not controller.battle_action_guard('normal_attack')
            assert not controller.battle_action_guard('chain_left')

    op.screenshot, op.bagel_result = screenshot, result
    assert guard.fight(op, lambda: True) == 'cleared'
    assert op.last_screenshot_time == 8.0
    assert battle.start_auto_battle.call_count == battle.stop_auto_battle.call_count == 2
    assert [c.args[1] for c in battle.check_battle_state.call_args_list] == [1.1, 1.3, 4.6, 5.0, 7.0]
    assert controller.battle_action_guard is None


def test_no_attack_hud_only_allows_actions_for_the_verified_battle_phase(encounter):
    guard, battle, _ = encounter
    controller = guard.ctx.controller
    previous = controller.battle_action_guard = Mock(side_effect=lambda action: action != 'chain_cancel')
    frames = iter([(1.1, 'enemy'), (1.2, 'chain'), (1.3, 'ultimate'), (1.4, 'boss'),
                   (1.5, 'clear'), (3.0, 'clear'), (4.5, 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)
    battle.match_boss_blocked_buttons.side_effect = lambda frame, stamp: (frame == 'boss', False)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)
        battle.directional_ultimate = (SimpleNamespace(active=True, observe=Mock(), allows=lambda name: name == 'move_s')
                                       if op.last_screenshot == 'ultimate' else None)

    def check(frame, stamp, **kwargs):
        allowed = controller.battle_action_guard
        assert kwargs['chain_ui_visible'] == (frame == 'chain')
        assert not allowed('chain_cancel')  # 原守卫的限制仍然生效
        assert allowed('normal_attack') == (frame in ('enemy', 'clear', 'boss'))
        assert allowed('chain_left') == (frame in ('enemy', 'clear', 'chain'))
        assert allowed('move_s') == (frame in ('enemy', 'clear', 'ultimate'))
        if frame == 'boss':
            assert kwargs['blocked_buttons'] == (True, False)
        if frame == 'ultimate':
            battle.directional_ultimate.observe.assert_called_once_with(frame, stamp, False, (1920, 1080))

    op.screenshot = screenshot
    battle.check_battle_state.side_effect = check
    assert guard.fight(op, lambda: True) == 'cleared'
    assert [c.args[0] for c in battle.check_battle_state.call_args_list] == [
        'enemy', 'chain', 'ultimate', 'boss', 'clear', 'clear']
    battle.start_auto_battle.assert_called_once()
    battle.stop_auto_battle.assert_called_once()
    assert controller.battle_action_guard is previous


def test_pause_and_resume_inside_capture_invalidates_the_frame_and_extends_budget(encounter, monkeypatch):
    guard, battle, _ = encounter
    clock = SimpleNamespace(now=10.0)
    monkeypatch.setattr(combat, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    frames = iter([(10.1, 'enemy'), (11.0, 'clear'), (11.5, 'enemy'), (212.0, 'enemy'),
                   (213.0, 'clear'), (214.5, 'clear'), (216.0, 'clear')])
    op = SimpleNamespace(last_screenshot_time=10.0, bagel_result=lambda: None, pause_total_time=0.0)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)
        clock.now = op.last_screenshot_time
        if clock.now == 11.5:
            op.pause_total_time += 200.0
            clock.now += 200.0

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'cleared'
    assert battle.start_auto_battle.call_count == 2
    assert [c.args[1] for c in battle.check_battle_state.call_args_list] == [10.1, 11.0, 212.0, 213.0, 214.5]


def test_focus_change_invalidates_in_flight_result_and_rechecks_enemies(encounter):
    from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
    guard, battle, _ = encounter
    focus = GamepadFocus(lambda: None)
    controller = guard.ctx.controller
    controller.btn_controller = SimpleNamespace(focus_guard=focus)
    frames = iter([(1.1, 'enemy'), (1.2, 'enemy'), (1.3, 'enemy'), (1.5, 'clear'),
                   (1.6, 'enemy'), (2., 'clear'), (4., 'clear'), (5., 'clear')])
    op = SimpleNamespace(last_screenshot_time=1.0)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    def result():
        if op.last_screenshot_time == 1.2:
            assert controller.battle_action_guard('normal_attack')
            # 截图后发生完整的拦截和恢复，本帧与已经排队的动作均过期。
            focus.interruptions += 1
            focus._resumed_at = 1.4
            assert not controller.battle_action_guard('normal_attack')

    op.screenshot = screenshot
    op.bagel_result = result
    assert guard.fight(op, lambda: True) == 'cleared'
    assert [call.args[1] for call in battle.check_battle_state.call_args_list] == [1.1, 1.6, 2., 4.]
    assert battle.start_auto_battle.call_count == battle.stop_auto_battle.call_count == 2
    assert controller.battle_action_guard is None


def test_blocked_input_still_observes_bagel_settlement(encounter):
    from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
    guard, battle, _ = encounter
    focus = GamepadFocus(lambda: None)
    focus.interrupt()
    guard.ctx.controller.btn_controller = SimpleNamespace(focus_guard=focus)
    op = SimpleNamespace(last_screenshot_time=1., last_screenshot='enemy',
                         bagel_result=Mock(side_effect=[None, 'DEFEAT']))
    op.screenshot = lambda: setattr(op, 'last_screenshot_time', op.last_screenshot_time + .1)
    assert guard.fight(op, lambda: True) == 'defeated'
    battle.start_auto_battle.assert_not_called()
    battle.check_battle_state.assert_not_called()


def test_combat_stop_while_analyzing_does_not_send_input(encounter, monkeypatch):
    guard, battle, state = encounter
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: None)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = 1.1, 'enemy'

    def detect(*args, **kwargs):
        state.is_context_stop = True
        return '敌人血条'

    monkeypatch.setattr(combat, 'detect_battle_presence', detect)
    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'stopped'
    battle.start_auto_battle.assert_not_called()
    battle.check_battle_state.assert_not_called()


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
    assert guard.ctx.controller.battle_action_guard is None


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


@pytest.mark.parametrize('title, expected', [('VICTORY', 'extracted'), ('DEFEAT', 'defeated')])
def test_observed_result_wins_over_simultaneous_budget_cutoff(encounter, title, expected):
    guard, battle, _ = encounter
    budget = Mock()
    budget.decision.return_value = 'exit'
    op = SimpleNamespace(last_screenshot_time=1.0, bagel_result=lambda: title)

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = 1.2, 'result'

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True, budget=budget) == expected
    battle.start_auto_battle.assert_not_called()


@pytest.mark.parametrize('stamp', [None, True, float('nan'), float('inf'), -1])
def test_invalid_capture_timestamp_never_triggers_combat(encounter, stamp, monkeypatch):
    guard, battle, _ = encounter
    monkeypatch.setattr(combat.time, 'sleep', lambda _: None)
    assert not guard.seen('enemy', 1.1)
    assert not guard.seen('enemy', stamp)
    assert not guard.seen('enemy', 1.2)
    frames = iter([(stamp, 'enemy'), (1.2, 'result')])
    op = SimpleNamespace(last_screenshot_time=1.0)
    op.bagel_result = lambda: 'VICTORY' if op.last_screenshot == 'result' else None

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True) == 'extracted'
    battle.start_auto_battle.assert_not_called()


def test_combat_cannot_restart_the_timer_read_grace_period(encounter, monkeypatch):
    guard, battle, _ = encounter
    monkeypatch.setattr(timer, 'read_remaining_seconds', lambda *_: None)
    budget = timer.ExtractionBudget(300, 120)
    budget.observe(guard.ctx, 'enemy', 100)
    op = SimpleNamespace(last_screenshot_time=129.9, bagel_result=lambda: None)
    frames = iter([(129.9, 'enemy'), (130.0, 'enemy')])

    def screenshot():
        op.last_screenshot_time, op.last_screenshot = next(frames)

    op.screenshot = screenshot
    assert guard.fight(op, lambda: True, budget=budget) == 'time-low'
    battle.start_auto_battle.assert_not_called()
    battle.check_battle_state.assert_not_called()
    battle.stop_auto_battle.assert_called_once_with()
    assert guard.ctx.controller.battle_action_guard is None


# ---------- combat 模式接线：walker 交权门与构造工厂 ----------


def test_build_combat_guard_loads_the_default_template(monkeypatch):
    """工厂用默认模板构造守卫；应用层接线只需要一行。"""
    battle = Mock()
    ctx = SimpleNamespace(auto_battle_context=battle, controller=None)
    monkeypatch.setattr(combat, 'detect_battle_presence', lambda *_args, **_kwargs: None)
    guard = build_combat_guard(ctx)
    battle.init_auto_op.assert_called_once_with(DEFAULT_COMBAT_TEMPLATE)
    battle.init_screen_area.assert_called_once_with()
    assert isinstance(guard, BagelCombatGuard)


def test_build_combat_guard_accepts_a_preset_team_template(monkeypatch):
    """预设组合对应队伍的模板由应用层按配置传入。"""
    battle = Mock()
    ctx = SimpleNamespace(auto_battle_context=battle, controller=None)
    build_combat_guard(ctx, '自定义队伍模板')
    battle.init_auto_op.assert_called_once_with('自定义队伍模板')


@pytest.fixture
def walker_scene(monkeypatch):
    """最小 walker 场景：输入线程、地图加载与等待全换 mock，节点逻辑用真实实现。"""
    ctx = Mock()
    ctx.controller.game_config.turn_dx = 1.0
    ctx.controller.game_win.get_hwnd.return_value = None
    worker = Mock(spec_set=BagelInputWorker)
    worker.instant_idle = True
    worker.movement_idle = True
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    monkeypatch.setattr(route_walker, 'BagelRouteStore', Mock())
    monkeypatch.setattr(route_walker, 'load_map_locators', Mock(return_value=[Mock()]))
    monkeypatch.setattr(route_walker, 'save_screenshot', Mock(return_value=None))
    monkeypatch.setattr(BagelOperation, '_after_round_wait', Mock())
    walker = BagelRouteWalker(ctx)
    walker.last_screenshot = np.zeros((1, 1, 3), np.uint8)
    walker.last_screenshot_time = 100.0
    panels: set[str] = set()
    monkeypatch.setattr(walker, '_has', lambda area, *args, **kwargs: area in panels)
    return SimpleNamespace(walker=walker, worker=worker, panels=panels)


def _ready_for_fight(scene) -> None:
    scene.walker.combat = Mock()
    scene.walker.combat.seen.return_value = True
    scene.walker.point_started_at = 90.0


def test_expired_extraction_budget_preempts_encounter_and_releases_navigation(walker_scene, monkeypatch):
    walker, worker = walker_scene.walker, walker_scene.worker
    _ready_for_fight(walker_scene)
    walker.routes = [BagelRoute('r', '测试', 's', points=[BagelRoutePoint(0, 0, '测试层', BEACON)])]
    walker.route_index = walker.cursor = 0
    walker.budget = timer.ExtractionBudget(300, 120)
    monkeypatch.setattr(timer, 'read_remaining_seconds', lambda *_: 420)
    result = walker._move_toward()
    assert result.is_fail and result.status == walker.STATUS_TIME_LOW
    walker.combat.seen.assert_not_called()
    walker.combat.fight.assert_not_called()
    worker.submit_turn.assert_called_once_with(None)
    worker.stop_forward.assert_called()
    worker.stop_backward.assert_called()
    worker.release_all.assert_called_once_with()


@pytest.mark.parametrize('remaining, stamps', [
    (421, [100.1, 100.99, 101.0]),  # 5 秒采样间隔内也要根据上一读数倒推。
    (450, [100.1, 102.0, 104.5, 105.0]),  # 新读数把剩余时间提前到保护线。
])
def test_in_fight_budget_stops_inputs_before_processing_the_low_frame(
    walker_scene, encounter, monkeypatch, remaining, stamps,
):
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext

    walker, worker = walker_scene.walker, walker_scene.worker
    guard, battle, _ = encounter
    walker.combat = guard
    walker.routes = [BagelRoute('r', '测试', 's', points=[BagelRoutePoint(0, 0, '测试层', 'box')])]
    walker.route_index = walker.cursor = 0
    walker.budget = timer.ExtractionBudget(300, 120)
    walker.last_screenshot = 'enemy'
    walker.bagel_result = lambda: None
    assert not guard.seen('enemy', 99.9)
    previous = guard.ctx.controller.battle_action_guard = Mock(return_value=True)
    frames = iter(stamps)
    monkeypatch.setattr(combat, 'time', SimpleNamespace(monotonic=lambda: 50000.0))
    read = Mock(side_effect=[remaining, 420])
    monkeypatch.setattr(timer, 'read_remaining_seconds', read)

    def screenshot():
        walker.last_screenshot_time = next(frames)
        walker.last_screenshot = 'enemy'

    def stop():
        assert not guard.ctx.controller.battle_action_guard('normal_attack')
        AutoBattleContext.stop_context(battle)

    walker.screenshot = screenshot
    # 运行真实停战和松键流程，最终按键方法仍是替身。
    battle.ctx = guard.ctx
    battle.stop_auto_battle.side_effect = lambda: AutoBattleContext.stop_auto_battle(battle)
    battle.stop_context.side_effect = stop
    battle._release_keys.side_effect = lambda: AutoBattleContext._release_keys(battle)
    result = walker._move_toward()
    assert result.is_fail and result.status == walker.STATUS_TIME_LOW
    assert not walker._fighting and not walker._relocating_after_combat and walker.cursor == 0
    assert walker.last_screenshot_time == stamps[-1]
    assert [call.args[1] for call in battle.check_battle_state.call_args_list] == stamps[:-1]
    assert read.call_count == (1 if remaining == 421 else 2)
    battle.start_auto_battle.assert_called_once_with()
    battle.stop_auto_battle.assert_called_once_with()
    battle.auto_op.stop_running.assert_called_once_with()
    for release in (battle.normal_attack, battle.move_w, battle.dodge, battle.chain_left):
        release.assert_called_once_with(release=True)
    assert guard.ctx.controller.battle_action_guard is previous
    worker.release_all.assert_called_once_with()
    worker.submit_turn.assert_called_once_with(None)


def test_open_search_panel_vetoes_the_combat_handover(walker_scene):
    """搜查面板开着时确认了敌人也不交权：普攻不能打进 UI，也不松键翻页。"""
    walker, worker = walker_scene.walker, walker_scene.worker
    _ready_for_fight(walker_scene)
    walker_scene.panels.add('搜查容器标题')
    assert walker._check_encounter() is None
    walker.combat.fight.assert_not_called()
    worker.release_all.assert_not_called()
    worker.submit_turn.assert_not_called()

    # 保险箱标题与解锁提示同样否决
    for panel in ('电子保险箱标题', '大保险解锁提示'):
        walker_scene.panels.discard('搜查容器标题')
        walker_scene.panels.add(panel)
        assert walker._check_encounter() is None
        walker.combat.fight.assert_not_called()

    # 面板关掉后下一轮照常交权
    walker_scene.panels.clear()
    walker.combat.fight.return_value = 'cleared'
    result = walker._check_encounter()
    walker.combat.fight.assert_called_once()
    assert result is not None and result.status == '战斗结束，重新定位'


@pytest.mark.parametrize(('outcome', 'expect_status'), [
    ('cleared', '战斗结束，重新定位'),
    ('defeated', BagelOperation.STATUS_DEFEATED),
    ('extracted', BagelOperation.STATUS_EXTRACTED),
    ('stopped', '人工结束'),
    ('window-lost', BagelRouteWalker.STATUS_NOT_FOREGROUND),
    ('timeout', '战斗超时'),
], ids=['cleared-resume', 'defeated', 'extracted', 'stopped', 'window-lost', 'timeout'])
def test_fight_outcomes_map_to_walker_results(walker_scene, outcome, expect_status):
    """战斗结局到执行器结果的映射：撤离/团灭走结算链，超时按可恢复失败。"""
    walker = walker_scene.walker
    _ready_for_fight(walker_scene)
    walker.combat.fight.return_value = outcome
    result = walker._check_encounter()
    assert result is not None
    assert result.status == expect_status
    if outcome == 'cleared':
        assert not result.is_fail
    elif outcome == 'timeout':
        assert result.is_fail and isinstance(result.data, bagel_operation_mod.BagelRecoverableFailure)
    else:
        assert result.is_fail


def test_cleared_fight_resumes_the_same_point_with_a_fresh_locator(walker_scene, monkeypatch):
    """清场后游标不动、定位器重建并保留锁图，从同一点续走。"""
    walker = walker_scene.walker
    clock = SimpleNamespace(now=200.0)
    monkeypatch.setattr(route_walker.time, 'monotonic', lambda: clock.now)
    monkeypatch.setattr(route_walker.time, 'time', lambda: clock.now)
    _ready_for_fight(walker_scene)

    def fight_for_30_seconds(*_args, **_kwargs):
        clock.now += 30.0
        return 'cleared'

    walker.combat.fight.side_effect = fight_for_30_seconds
    walker.routes = [BagelRoute('r', '测试', 's', points=[BagelRoutePoint(0, 0, '测试层', BEACON)])]
    walker.route_index = 0
    walker.cursor = 0
    layer = walker.locator.locators[0]
    layer.map_id = '雅努斯幻境'
    walker.locator.lock_map(layer.map_id)
    old_locator = walker.locator
    started_point_time = walker.point_started_at

    result = walker._check_encounter()
    assert result.status == '战斗结束，重新定位'
    assert walker.cursor == 0 and walker.route_index == 0
    assert walker.locator is not old_locator
    assert walker.locator.map_id == '雅努斯幻境'
    # 战斗时长还给了单点超时：重新计时起点按战斗时长后移，不会占点内预算
    assert walker.point_started_at == started_point_time + 30.0
    assert walker.locate_miss_since is None and walker.angle_miss_since is None


def test_encounter_waits_for_input_release_before_starting_the_engine(walker_scene):
    """输入线程没闲时不交权，defer 把命中证据推迟到松键之后，防旧松键覆盖引擎首发输入。"""
    walker, worker = walker_scene.walker, walker_scene.worker
    _ready_for_fight(walker_scene)
    worker.movement_idle = False
    result = walker._check_encounter()
    assert result.status == '等待路线按键释放'
    walker.combat.fight.assert_not_called()
    walker.combat.defer.assert_called_once_with(walker.last_screenshot_time)
    worker.release_all.assert_called_once_with()


def test_pause_during_fight_stops_the_battle_engine(walker_scene):
    """暂停时若战斗进行中，松键之外必须停掉自动战斗，防止引擎在暂停期继续按。"""
    walker = walker_scene.walker
    walker.combat = Mock()
    walker._fighting = True
    walker.handle_pause()
    walker.combat.battle.stop_auto_battle.assert_called_once_with()

    walker.combat.battle.reset_mock()
    walker._fighting = False
    walker.handle_pause()
    walker.combat.battle.stop_auto_battle.assert_not_called()


# ---------- combat 模式注册：配置、难度、入场与 walker 接线 ----------

from zzz_od.application.bagel.bagel_config import BagelConfig, BagelMode
from zzz_od.application.bagel.defs import (
    LOADOUT_MODES, MODE_COMBAT, MODE_DEFAULT_MAPS, MODE_DIFFICULTIES, MODES,
)


def _combat_config(**overrides):
    """实例 99 是生成器共用的空白实例，不写回只读内存数据。"""
    config = BagelConfig(99, 'one_dragon')
    config.data['mode'] = MODE_COMBAT
    config.data['difficulty'] = '困难'
    config.data['loadout_preset'] = '跑刀套'
    for key, value in overrides.items():
        config.data[key] = value
    return config


def test_combat_mode_is_registered_with_loadout_modes():
    assert MODE_COMBAT in MODES
    assert MODE_COMBAT in LOADOUT_MODES
    assert BagelMode.COMBAT.value.value == MODE_COMBAT
    assert MODE_DEFAULT_MAPS[MODE_COMBAT] == '雅努斯幻境'


def test_combat_difficulty_excludes_hazard():
    """战斗不上高危：失败全损且消耗武备耐久（方案第 3 节）。"""
    assert '高危' not in MODE_DIFFICULTIES[MODE_COMBAT]
    assert set(MODE_DIFFICULTIES[MODE_COMBAT]) == {'常规', '困难'}


def test_combat_config_predicates_and_difficulty_fallback():
    config = _combat_config()
    assert config.is_combat and config.uses_loadout
    assert not config.is_extract and not config.is_keycard and not config.is_record
    # 沿用跑刀的高危时静默回落常规，不能按更危险的难度进局
    config.data['difficulty'] = '高危'
    assert config.difficulty == '常规'
    config.data['difficulty'] = '困难'
    assert config.difficulty == '困难'
    assert config.run_difficulty == '困难'


def test_zero_loadout_run_combat_is_opt_in_and_scoped_to_run():
    from zzz_od.application.bagel.bagel_app import BagelApp
    app = BagelApp.__new__(BagelApp)
    config = app.config = BagelConfig(99, 'one_dragon')
    config.data = {'mode': 'run', 'difficulty': '常规'}
    assert not app._needs_combat_guard()
    config.data['run_combat'] = True
    assert app._route_combat_enabled() and app._needs_combat_guard()
    assert not config.uses_loadout and app._extraction_budget() is None
    config.data['mode'] = 'extract'
    assert not app._route_combat_enabled() and not app._needs_combat_guard()
    config.data['mode'] = 'record'
    assert not app._route_combat_enabled()
    with pytest.raises(ValueError, match='布尔值'):
        config.run_combat = 'False'


def test_zero_carry_extraction_can_fight_without_switching_to_support_loadout():
    from zzz_od.application.bagel.bagel_app import BagelApp
    app = BagelApp.__new__(BagelApp)
    config = app.config = BagelConfig(99, 'one_dragon')
    config.data = {'mode': 'extract', 'difficulty': '常规', 'map': '城郊幻境'}
    assert not config.extract_combat and not app._needs_combat_guard()
    config.extract_combat = True
    config.validate()
    assert app._route_combat_enabled() and app._needs_combat_guard()
    assert config.is_extract and config.uses_loadout and not config.is_combat
    assert config.loadout_preset == ''
    for mode in ('run', 'red', 'keycard', 'record', 'rally'):
        config.data['mode'] = mode
        assert not app._route_combat_enabled()
    with pytest.raises(ValueError, match='布尔值'):
        config.extract_combat = 'False'
    config.data.update(mode='extract', extract_combat=1)
    with pytest.raises(ValueError, match='撤离途中遇敌应战'):
        config.validate()


def test_run_and_extract_modes_keep_their_predicates():
    config = BagelConfig(99, 'one_dragon')
    config.data['mode'] = 'run'
    assert not config.uses_loadout and not config.is_combat
    config.data['mode'] = 'extract'
    assert config.uses_loadout and config.is_extract and not config.is_combat
    config.data['mode'] = 'record'
    assert not config.uses_loadout and config.is_record


def test_combat_only_allows_support_kit_in_normal_difficulty():
    config = _combat_config(loadout_preset='')
    with pytest.raises(ValueError, match='困难战斗必须填写预设组合名称'):
        config.validate()
    _combat_config(loadout_preset='', difficulty='常规').validate()
    config = _combat_config(difficulty='高危')
    with pytest.raises(ValueError, match='战斗模式难度只能是 常规、困难'):
        config.validate()
    # 校验通过的最小配置
    _combat_config().validate()


def test_run_combat_ignores_passing_enemies_and_rechecks_a_blocked_box(walker_scene):
    walker = walker_scene.walker
    _ready_for_fight(walker_scene)
    walker.combat_at_container_only = True
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', BEACON), BagelRoutePoint(10, 0, '测试层', 'box')
    ])]
    walker.route_index = walker.cursor = 0
    walker.press_f_taps = 1
    assert walker._check_encounter() is None
    walker._enter_point(0, 1)
    assert walker._debug_counter == ('路点', 2, 2)
    assert walker._check_encounter() is None
    walker.combat.seen.assert_not_called()
    walker.box_reapproach_count = 1
    walker.combat.fight.return_value = 'cleared'
    assert walker._check_encounter().status == '战斗结束，重新定位'
    assert walker.cursor == 1 and walker._relocating_after_combat
    assert walker.box_reapproach_count == 0
    walker.combat.fight.assert_called_once_with(walker, walker._game_in_foreground, budget=None)


def test_preset_guard_only_engages_on_final_leg(walker_scene):
    walker = walker_scene.walker
    _ready_for_fight(walker_scene)
    walker.budget = Mock()
    walker.combat_at_extract_only = True
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(x, 0, '测试层', BEACON) for x in (0, 10)
    ])]
    walker.route_index = walker.cursor = 0
    assert walker._check_encounter() is None
    walker.combat.seen.assert_not_called()
    walker.cursor = 1
    walker.combat.fight.return_value = 'cleared'
    assert walker._check_encounter().status == '战斗结束，重新定位'
    assert walker.cursor == 1 and walker._relocating_after_combat
    walker.combat.fight.assert_called_once_with(walker, walker._game_in_foreground, budget=walker.budget)


def test_run_flow_guard_scope_by_mode_and_preset(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from zzz_od.application.bagel import bagel_app
    import zzz_od.application.bagel.operation.combat as combat_mod

    captured = []

    class FakeWalker:
        STATUS_DONE = bagel_app.BagelRouteWalker.STATUS_DONE
        STATUS_ANCHOR_MISS = bagel_app.BagelRouteWalker.STATUS_ANCHOR_MISS
        STATUS_TIME_LOW = bagel_app.BagelRouteWalker.STATUS_TIME_LOW
        STATUS_SPAWN_FAILED = bagel_app.BagelRouteWalker.STATUS_SPAWN_FAILED
        STATUS_KEYCARD_MISSING = bagel_app.BagelRouteWalker.STATUS_KEYCARD_MISSING
        STATUS_CONFIG_INVALID = bagel_app.BagelRouteWalker.STATUS_CONFIG_INVALID

        def __init__(self, ctx, **kwargs):
            captured.append(kwargs)
            self.ledger = None
            self.survey_value = 0
            self.spawn = None
            self.routes = []
            self.last_map_id = None
            self.card_swiped = False
            self.pickup_presses = 0
            self.needs_backpack_organize = False
            self.last_screenshot = None
            self.last_screenshot_time = 0.0

        def execute(self):
            return OperationResult(True, '路线走完')

        def remember_turn_ratio(self):
            pass

    monkeypatch.setattr(bagel_app, 'BagelRouteWalker', FakeWalker)
    monkeypatch.setattr(bagel_app, 'load_map_locators', Mock(return_value=[Mock()]))
    monkeypatch.setattr(bagel_app, 'collect_round_garbage', Mock())
    guard = Mock(name='guard')
    builder = Mock(return_value=guard)
    monkeypatch.setattr(combat_mod, 'build_combat_guard', builder)

    app = bagel_app.BagelApp.__new__(bagel_app.BagelApp)
    app.ctx = Mock()
    app._map_layers = [Mock()]
    app._turn_memory = None
    app._selected_route = None
    app._after_round_wait = Mock()

    for is_combat, uses_loadout, preset, needs_guard in (
        (True, True, '', True), (True, True, '2', True),
        (False, True, '0', True), (False, True, '', False), (False, False, '2', False),
    ):
        captured.clear()
        builder.reset_mock()
        app.config = SimpleNamespace(
            is_combat=is_combat, is_keycard=False, keycard_room='', blueprint_priority=True,
            uses_loadout=uses_loadout, loadout_preset=preset, run_difficulty='常规', map='雅努斯幻境',
        )
        result = app.run_flow()
        assert result.is_success and result.status == '路线走完'
        assert captured, 'walker 未被构造'
        assert captured[-1]['map_id'] == '雅努斯幻境'
        assert captured[-1]['combat_at_extract_only'] == (needs_guard and not is_combat)
        assert captured[-1]['combat'] is app._round_combat
        if needs_guard:
            builder.assert_called_once_with(app.ctx)
            assert captured[-1]['combat'] is guard
        else:
            builder.assert_not_called()
            assert captured[-1]['combat'] is None


def test_run_flow_rejects_when_combat_template_fails_to_load(monkeypatch):
    """模板加载失败按初始化失败拒绝，不进局。"""
    from zzz_od.application.bagel import bagel_app
    import zzz_od.application.bagel.operation.combat as combat_mod

    monkeypatch.setattr(bagel_app, 'load_map_locators', Mock(return_value=[Mock()]))
    monkeypatch.setattr(bagel_app, 'collect_round_garbage', Mock())
    monkeypatch.setattr(
        combat_mod, 'build_combat_guard',
        Mock(side_effect=Exception('模板不存在')),
    )
    walker_ctor = Mock()
    monkeypatch.setattr(bagel_app, 'BagelRouteWalker', walker_ctor)

    app = bagel_app.BagelApp.__new__(bagel_app.BagelApp)
    app.ctx = Mock()
    app._map_layers = [Mock()]
    app._turn_memory = None
    app._selected_route = None
    app._after_round_wait = Mock()
    app.config = SimpleNamespace(
        is_combat=True, is_keycard=False, keycard_room='', blueprint_priority=True,
        uses_loadout=True, run_difficulty='困难',
    )
    result = app.run_flow()
    assert result.is_fail and '战斗模板无法加载' in result.status
    walker_ctor.assert_not_called()


@pytest.mark.parametrize('is_combat,mode', [(True, '战斗'), (False, '预设撤离')])
def test_check_ready_rejects_missing_guard_template(monkeypatch, is_combat, mode):
    """启动检查阶段就确认模板能加载：init_auto_op 抛错时拒绝开始。"""
    from zzz_od.application.bagel import bagel_app
    import zzz_od.application.bagel.operation.combat as combat_mod

    monkeypatch.setattr(
        combat_mod, 'build_combat_guard',
        Mock(side_effect=Exception('模板不存在')),
    )
    config = Mock()
    config.validate = Mock()
    config.is_record = False
    config.is_keycard = False
    config.is_combat = is_combat
    config.loadout_preset = '0'
    config.is_red_collection = False
    config.uses_loadout = True
    config.route_override = ''
    config.map = '雅努斯幻境'
    store = Mock()
    catalog = Mock()
    catalog.selection_problems.return_value = []
    catalog.active_count.return_value = 1
    catalog.spawns = []
    monkeypatch.setattr(bagel_app, 'BagelRouteStore', Mock(return_value=store))
    store.load_catalog.return_value = catalog

    app = bagel_app.BagelApp.__new__(bagel_app.BagelApp)
    app.ctx = Mock()
    app.ctx.controller.background_mode = True
    app.config = config
    app._after_round_wait = Mock()
    result = app.check_ready()
    assert result.is_fail
    assert f'{mode}模式的自动战斗模板无法加载' in result.status
