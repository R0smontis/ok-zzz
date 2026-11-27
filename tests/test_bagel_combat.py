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
