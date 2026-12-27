"""撤离清场只允许沿原来的最后一段短步复位。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_bagel_extract import _extract_op, _ocr_rows
from zzz_od.application.bagel.route import anchor_return
from zzz_od.application.bagel.route.anchor_return import AnchorReturn
from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT, BagelRoute, BagelRoutePoint
from zzz_od.application.bagel.vision.timer import ExtractionBudget


LAYER = '城郊幻境/05_1_0'
LAYERS = [SimpleNamespace(name=LAYER, map_id='城郊幻境')]
APPROACH = BagelRoutePoint(940, 677, LAYER, BEACON)
END = BagelRoutePoint(931, 677, LAYER, EXTRACT)


@pytest.mark.parametrize('points', [
    [], [END], [APPROACH, APPROACH], [END, END],
    [BagelRoutePoint(935, 677, '城郊幻境/Custom3', BEACON), END],
    [BagelRoutePoint(float('nan'), 677, LAYER, BEACON), END],
])
def test_return_requires_verified_same_layer_final_segment(points):
    assert AnchorReturn.from_route(BagelRoute('test', '测试', 'north', points=points), LAYERS) is None


@pytest.fixture
def scene(monkeypatch):
    op = _extract_op()
    op.last_screenshot.fill(45)
    op.ctx.run_context.is_context_running = True
    op.ctx.run_context.is_context_pause = False
    op.ctx.run_context.is_context_stop = False
    op.budget = ExtractionBudget(300, 120)
    op.combat = Mock()
    op.combat.fight.return_value = 'cleared'
    op.combat.in_battle.return_value = False
    route = BagelRoute('test', '测试', 'north', points=[APPROACH, END])
    recovery = op.recovery = AnchorReturn.from_route(route, LAYERS)
    recovery.locator.locate = Mock(return_value=(LAYERS[0], .95, (938, 677)))
    monkeypatch.setattr(anchor_return, 'crop_minimap', lambda *_: op.last_screenshot[:100, :100])
    monkeypatch.setattr(anchor_return, 'analyze', Mock(return_value=(None, None, 180)))
    monkeypatch.setattr(anchor_return, 'read_remaining_seconds', Mock(return_value=850))
    worker = Mock(forward_released_at=0)
    worker.step_forward.return_value = True
    monkeypatch.setattr(anchor_return, 'BagelInputWorker', Mock(return_value=worker))
    _ocr_rows(op, [])
    return op, recovery, worker


def _next(op, delta=.3):
    op.last_screenshot_time += delta
    return op.hold_anchor()


def test_missed_prompt_without_fight_never_moves(scene):
    op, recovery, worker = scene
    assert [_next(op) for _ in range(3)] == ['retry'] * 3
    recovery.locator.locate.assert_not_called()
    anchor_return.BagelInputWorker.assert_not_called()
    op._press_interact_hold.assert_not_called()


def test_fight_displacement_relocates_then_rechecks_the_same_anchor(scene):
    op, recovery, worker = scene
    _ocr_rows(op, [{'text': '撤离锚点·巴哈姆特仓库', 'rect': [1360, 500, 240, 30]}])
    op.combat.in_battle.return_value = True
    assert op.hold_anchor().status == op.STATUS_CLEAR_BATTLE
    op.last_screenshot_time += .3
    assert op.clear_battle().status == '战斗已清场'
    op.combat.in_battle.return_value = False
    _ocr_rows(op, [])
    assert _next(op) == 'wait'
    anchor_return.BagelInputWorker.assert_not_called()
    assert _next(op) == 'wait'
    worker.step_forward.assert_called_once_with(.05)
    worker.forward_released_at = None
    assert _next(op) == 'wait'
    worker.step_forward.assert_called_once()
    _ocr_rows(op, [{'text': '撤离锚点·巴哈姆特仓库', 'rect': [1360, 500, 240, 30]}])
    assert _next(op) == 'wait'
    worker.shutdown.assert_called_once_with()
    op._press_interact_hold.assert_not_called()
    assert _next(op) == 'wait'
    op._press_interact_hold.assert_called_once_with()
    worker.interact.assert_not_called()
    worker.dodge.assert_not_called()


def test_arrival_with_no_prompt_returns_to_manual_verification(scene):
    op, recovery, worker = scene
    assert op.clear_battle().is_success
    assert _next(op) == _next(op) == 'wait'
    recovery.locator.locate.return_value = (LAYERS[0], .98, (933, 677))
    assert _next(op) == 'wait'
    worker.shutdown.assert_called_once_with()
    assert _next(op) == 'retry'
    assert op.recovery is None
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('event', ['ambiguous', 'unsafe', 'pause', 'stop', 'stale', 'battle', 'result', 'countdown'])
def test_any_new_scene_releases_return_before_handoff(scene, event):
    op, recovery, worker = scene
    assert op.clear_battle().is_success
    assert _next(op) == _next(op) == 'wait'
    if event in ('ambiguous', 'unsafe', 'countdown'):
        text = {'ambiguous': '打开容器', 'unsafe': '撤离锚点 需消耗 1000', 'countdown': '撤离倒计时: 3'}[event]
        box = [830, 190, 240, 30] if event == 'countdown' else [1340, 500, 260, 30]
        _ocr_rows(op, [{'text': text, 'rect': box}])
    elif event == 'battle':
        op.combat.in_battle.return_value = True
    elif event == 'result':
        op.bagel_result.return_value = 'VICTORY'
    elif event in ('pause', 'stop'):
        setattr(op.ctx.run_context, f'is_context_{event}', True)
    result = _next(op, 0 if event == 'stale' else .3)
    if event in ('unsafe', 'stop', 'stale'):
        assert result.is_fail
    if event == 'battle':
        assert result.status == op.STATUS_CLEAR_BATTLE
    if event == 'countdown':
        assert result.status == '倒计时已出现'
    worker.shutdown.assert_called_once_with()
    worker.step_forward.assert_called_once()
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('cause', [
    'layer', 'distance', 'off_segment', 'no_hud', 'time', 'lost', 'angle', 'window', 'timestamp',
])
def test_unverified_return_blocks_before_any_input(scene, cause):
    op, recovery, worker = scene
    assert op.clear_battle().is_success
    assert _next(op) == 'wait'
    if cause == 'layer':
        recovery.locator.locate.return_value = (SimpleNamespace(name='城郊幻境/Custom3'), .99, (938, 677))
    if cause == 'distance':
        recovery.locator.locate.return_value = (LAYERS[0], .98, (942, 677))
    if cause == 'off_segment':
        recovery.locator.locate.return_value = (LAYERS[0], .98, (935, 682))
    if cause in ('no_hud', 'time'):
        anchor_return.read_remaining_seconds.return_value = None if cause == 'no_hud' else 420
    if cause == 'lost':
        recovery.locator.locate.return_value = None
    if cause == 'angle':
        anchor_return.analyze.return_value = (None, None, None)
    if cause == 'window':
        op._game_in_foreground = Mock(return_value=False)
    result = _next(op, 8 if cause == 'timestamp' else .3)
    assert result.is_fail
    anchor_return.BagelInputWorker.assert_not_called()
    op._press_interact_hold.assert_not_called()


def test_no_progress_stops_with_no_additional_interactions(scene):
    op, recovery, worker = scene
    assert op.clear_battle().is_success
    for _ in range(7):
        assert _next(op) == 'wait'
    assert _next(op).status == '战后复位受阻'
    assert worker.step_forward.call_count == 3
    worker.shutdown.assert_called_once_with()
    worker.dodge.assert_not_called()
    worker.interact.assert_not_called()
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('event', ['creating', 'turning'])
def test_pause_while_arming_a_return_never_sends_a_step(scene, event):
    op, recovery, worker = scene
    assert op.clear_battle().is_success
    assert _next(op) == 'wait'

    def pause(*_):
        op.ctx.run_context.is_context_pause = True
        op._finish_recovery()
        return worker

    if event == 'creating':
        anchor_return.BagelInputWorker.side_effect = pause
    else:
        worker.submit_turn.side_effect = pause
    assert _next(op) == 'wait'
    assert recovery.worker is None and op.recovery is None
    worker.shutdown.assert_called_once_with()
    worker.step_forward.assert_not_called()
    op._press_interact_hold.assert_not_called()


def test_changed_target_after_clear_blocks_hold(scene):
    op, recovery, worker = scene
    _ocr_rows(op, [{'text': '撤离锚点·巴哈姆特仓库', 'rect': [1360, 500, 240, 30]}])
    op.combat.in_battle.return_value = True
    assert op.hold_anchor().status == op.STATUS_CLEAR_BATTLE
    op.last_screenshot_time += .3
    assert op.clear_battle().status == '战斗已清场'
    op.combat.in_battle.return_value = False
    _ocr_rows(op, [{'text': '撤离锚点·风蚀公路', 'rect': [1360, 500, 240, 30]}])
    assert _next(op).status == op.STATUS_UNSAFE_ANCHOR
    op._press_interact_hold.assert_not_called()


def test_keyboard_return_keeps_independent_camera_sampling(scene, monkeypatch):
    op, recovery, worker = scene
    monkeypatch.setattr(anchor_return, 'pad_driven', lambda ctx: False)
    anchor_return.analyze.return_value = (None, None, 90)
    assert op.clear_battle().is_success
    assert _next(op) == _next(op) == 'wait'
    worker.submit_turn.assert_called_once_with(180, deadband=7.9)
    worker.step_forward.assert_not_called()


def test_heading_is_verified_before_forward_and_pause_stops_turn(scene):
    op, recovery, worker = scene
    anchor_return.analyze.return_value = (None, None, 90)
    assert op.clear_battle().is_success
    assert _next(op) == _next(op) == 'wait'
    worker.step_forward.assert_not_called()
    worker.submit_turn.assert_called_once_with(180, deadband=7.9, observation=(op.last_screenshot_time, 90))
    op.handle_pause()
    worker.shutdown.assert_called_once_with()
    op._press_interact_hold.assert_not_called()
