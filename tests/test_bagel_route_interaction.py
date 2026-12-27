# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: tests/test_route_interaction.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""逐帧驱动真实路线节点，检查鼠标和 F 的顺序、次数与停止条件。"""

from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum

from zzz_od.application.bagel.defs import INTERACT_HOLD_SECONDS, INTERACT_TAP_SECONDS
from zzz_od.application.bagel.operation import container, organize_backpack
from zzz_od.application.bagel.operation.container import ContainerRecovery
from zzz_od.application.bagel.operation import operation as bagel_operation
from zzz_od.application.bagel.operation.operation import BagelOperation
from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
from zzz_od.application.bagel.operation.unlock_safe import BagelUnlockSafe
from zzz_od.application.bagel.route import route_walker
from zzz_od.application.bagel.route.input_worker import STEP_REST_SECONDS, BagelInputWorker
from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT, KEYCARD_DOOR, BagelRoute, BagelRoutePoint
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.vision.prompt_list import PromptRow

from bagel_prompt_frames import ObservedFrame

DOOR = PromptRow(555, 'door', '金属单开门')
READER = PromptRow(634, 'card_reader', '芝邦邦餐厅1/1')
KEYCARD = PromptRow(555, 'pickup', '六昏街录像店一楼')
SEARCHED = PromptRow(634, 'searched', '公文包')
MECHANICAL = PromptRow(555, 'mechanical_safe', '机械保险箱')
ELECTRONIC = PromptRow(634, 'electronic_safe', '电子保险箱')


@dataclass
class Scene:
    walker: BagelRouteWalker
    worker: Mock
    panels: set[str] = field(default_factory=set)
    now: float = 100.0

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now

    def show(self, stamp: float, selected: PromptRow | None, *others: PromptRow) -> None:
        """时间由用例指定。同一时间戳代表同一张截图。"""
        self.now = stamp
        self.walker.last_screenshot_time = stamp
        self.walker.prompt_frame = ObservedFrame(stamp, selected, *others)

    def target(self, kind: str) -> None:
        point = BagelRoutePoint(0, 0, '测试层', kind)
        self.walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[point])]


@pytest.fixture
def scene(monkeypatch: pytest.MonkeyPatch) -> Scene:
    """替换窗口、输入线程、地图加载和等待。选行、节点和计数使用插件实现。"""
    ctx = Mock()
    ctx.controller.game_config.turn_dx = 1.0
    ctx.controller.game_win.get_hwnd.return_value = None
    worker = Mock(spec_set=BagelInputWorker)
    worker.instant_idle = True
    worker.forward_released_at = 0.0
    worker.forward_step_active.return_value = False
    monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
    monkeypatch.setattr(route_walker, 'BagelRouteStore', Mock())
    monkeypatch.setattr(route_walker, 'load_map_locators', Mock(return_value=[Mock()]))
    monkeypatch.setattr(route_walker, 'save_screenshot', Mock(return_value=None))
    monkeypatch.setattr(BagelOperation, '_after_round_wait', Mock())
    walker = BagelRouteWalker(ctx)
    result = Scene(walker, worker)
    walker.last_screenshot = np.zeros((1, 1, 3), np.uint8)
    monkeypatch.setattr(route_walker, 'time', result)
    monkeypatch.setattr(container, 'time', result)
    monkeypatch.setattr(walker, '_has', lambda area: area in result.panels)
    return result


@pytest.mark.parametrize(('item', 'neighbor'), [
    (KEYCARD, SEARCHED),
    (PromptRow(515, 'pickup', '纳米纤维×4'), ELECTRONIC),
], ids=['round-182', 'round-186'])
def test_moving_pickup_taps_once_without_stopping(scene: Scene, item: PromptRow, neighbor: PromptRow) -> None:
    walker = scene.walker
    scene.show(100, item, neighbor)
    walker._try_pickup(moving=True)
    walker._try_pickup(moving=True)
    assert scene.worker.method_calls == []
    scene.show(100.2, item, neighbor)
    walker._try_pickup(moving=True)
    scene.show(100.3, item, neighbor)
    walker._try_pickup(moving=True)
    assert scene.worker.method_calls == [call.tap_interact(INTERACT_TAP_SECONDS)]
    assert walker.pickup_presses == 1


def test_moving_past_loot_on_another_row_sends_no_input(scene: Scene) -> None:
    for stamp in (100, 100.2, 100.4):
        scene.show(stamp, SEARCHED, KEYCARD)
        scene.walker._try_pickup(moving=True)
    assert scene.worker.method_calls == []



def _pad_guard(scene: Scene):
    from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
    guard = Mock(spec=GamepadFocus)
    guard.blocked_time = 20.
    guard.blocked = guard.closed = False
    guard.last_reason = '焦点检测超时'
    scene.walker.ctx.controller.btn_controller.focus_guard = guard
    scene.worker.input_interrupted = False
    scene.walker._point_timeout = Mock(return_value='timeout')
    scene.target(BEACON)
    scene.show(100., None)
    scene.walker._enter_point(0, 0)
    return guard


def test_beacon_wait_excludes_only_this_points_blocked_time_and_is_bounded(scene: Scene) -> None:
    walker = scene.walker
    guard = _pad_guard(scene)
    guard.blocked_time += 28.
    scene.now = 156.
    assert walker._check_timeout(walker._current_point()) is None
    scene.now = 173.
    assert walker._check_timeout(walker._current_point()) == 'timeout'
    walker._enter_point(0, 0)
    scene.now += 45.
    assert walker._check_timeout(walker._current_point()) == 'timeout'
    walker._enter_point(0, 0)
    scene.now += 90.
    guard.blocked_time += 82.
    assert walker._check_timeout(walker._current_point()) == 'timeout'


@pytest.mark.parametrize('reset', ['device', 'container', 'fight'])
def test_beacon_wait_does_not_extend_other_operations(scene: Scene, reset: str) -> None:
    walker = scene.walker
    guard = _pad_guard(scene)
    if reset == 'device':
        from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
        other = Mock(spec=GamepadFocus)
        other.blocked_time = 1000.
        walker.ctx.controller.btn_controller.focus_guard = other
    elif reset == 'container':
        scene.target('box')
        guard.blocked_time += 70.
    else:
        guard.blocked_time += 30.
        walker.point_started_at += 30.
        walker._sample_point_wait(reset=True)
    scene.now = 145. if reset == 'device' else 175.
    assert walker._check_timeout(walker._current_point()) == 'timeout'


def test_pad_stuck_counts_observed_holds_across_interrupted_pushes(scene: Scene, monkeypatch) -> None:
    walker = scene.walker
    _pad_guard(scene)
    walker._open_blocking_door = Mock(return_value=None)
    walker._dodge_would_interact = Mock(return_value=False)
    monkeypatch.setattr(BagelOperation, '_wait_for_gamepad', lambda self: True)
    pos = (737, 296)
    point = walker._current_point()
    scene.worker.forward_held_seconds.return_value = None
    assert walker._check_stuck(pos, point, 0.) is None
    for i in range(3):
        scene.now += 5.
        scene.worker.forward_held_seconds.return_value = 1.
        result = walker._check_stuck(pos, point, 0.)
        if i == 2:
            assert '越障' in result.status
            break
        assert result is None
        scene.worker.input_interrupted = True
        assert walker._wait_for_gamepad()
        scene.worker.input_interrupted = False
        scene.now += 10.
        scene.worker.forward_held_seconds.return_value = None
        assert walker._check_stuck(pos, point, 0.) is None
        scene.worker.dodge.assert_not_called()
    assert scene.worker.release_all.call_count == 2
    assert scene.worker.forget_held_inputs.call_count == 2
    scene.worker.dodge.assert_called_once()


def test_pad_stuck_resets_after_position_change_and_manual_pause(scene: Scene) -> None:
    walker = scene.walker
    _pad_guard(scene)
    point = walker._current_point()
    scene.worker.forward_held_seconds.return_value = 2.
    for t, x in [(100., 737), (102., 737), (103., 746), (105., 746)]:
        scene.now = t
        assert walker._check_stuck((x, 296), point, 0.) is None
    walker.handle_pause()
    scene.now += 20.
    assert walker._check_stuck((746, 296), point, 0.) is None
    scene.worker.dodge.assert_not_called()
    scene.worker.side_step.assert_not_called()


def test_stuck_escape_does_not_reset_on_jitter_and_tries_both_sides(scene: Scene) -> None:
    """受阻时每轮 2px 抖动不能清零次数；同侧两步后换侧，仍走不通才退回上一个点。"""
    walker = scene.walker
    previous = BagelRoutePoint(0, 0, '测试层', BEACON)
    current = BagelRoutePoint(100, 0, '测试层', BEACON)
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[previous, current])]
    walker._enter_point(0, 1)
    walker._open_blocking_door = Mock(return_value=None)
    walker.input_worker.side_step = Mock()

    def blocked_cycle(start: float, x: float):
        scene.now = start
        assert walker._check_stuck((x, 6), current, 0) is None
        scene.now = start + 1
        assert walker._check_stuck((x + 2.2, 6), current, 0) is None
        scene.now = start + 4.1
        return walker._check_stuck((x + 2.2, 6), current, 0)

    first = blocked_cycle(100, 50)
    assert first is not None and first.result == OperationRoundResultEnum.WAIT
    assert first.status == '前进受阻，尝试冲刺闪避越障'
    scene.worker.dodge.assert_called_once_with()
    for cycle in range(1, 6):
        result = blocked_cycle(100 + cycle * 10, 50)
        assert result is not None and result.result == OperationRoundResultEnum.WAIT
    retry = route_walker.STUCK_RETRY_SIDE_STEP_SECONDS
    assert [call.args for call in walker.input_worker.side_step.call_args_list] == [
        (-1, route_walker.SIDE_STEP_SECONDS),
        (-1, retry),
        (1, retry),
        (1, retry),
        (1, retry),
    ]
    # 闪避和五次侧移后仍受阻：退回上一个点而不是继续原地循环。
    result = blocked_cycle(200, 50)
    assert result is not None and result.result == OperationRoundResultEnum.WAIT
    assert '退回上一个点' in (result.status or '')
    assert walker.retreat_point is previous
    assert walker.input_worker.side_step.call_count == 5


def test_round_175_stop_at_reader_then_scroll_off_door_and_hold(scene: Scene) -> None:
    walker = scene.walker
    scene.target(KEYCARD_DOOR)
    scene.show(100, DOOR, READER)
    assert walker._prompt_stop(41) is None
    assert walker._prompt_stop(40).is_success
    assert walker.current_kind == 'card_reader'
    for stamp in (100.1, 100.2, 100.2):
        scene.show(stamp, DOOR, READER)
        walker.interact()
    scene.worker.scroll_prompt.assert_called_once_with(True)
    scene.worker.hold_interact.assert_not_called()
    for stamp in (100.5, 100.6, 101.0):
        scene.show(stamp, READER, DOOR)
        walker.interact()
        scene.worker.hold_interact.assert_not_called()
    scene.show(101.2, READER, DOOR)
    walker.interact()
    scene.worker.hold_interact.assert_called_once_with()
    scene.worker.tap_interact.assert_not_called()
    assert scene.worker.scroll_prompt.call_count == 1


def test_missing_keycard_stops_before_any_hold(scene: Scene) -> None:
    scene.walker.current_kind = 'card_reader'
    scene.show(100, PromptRow(555, 'card_reader', '芝邦邦餐厅0/1'))
    result = scene.walker.interact()
    assert result.is_fail and result.status == scene.walker.STATUS_KEYCARD_MISSING
    scene.worker.hold_interact.assert_not_called()
    scene.worker.tap_interact.assert_not_called()


def test_mechanical_timeout_reselects_before_retry_and_releases_on_panel(scene: Scene) -> None:
    walker = scene.walker
    walker.current_kind = 'mechanical_safe'
    scene.show(100, MECHANICAL)
    walker.interact()
    scene.worker.hold_interact.assert_not_called()
    scene.show(100.1, MECHANICAL)
    walker.interact()
    scene.worker.hold_interact.assert_called_once_with()
    scene.show(105.2, ELECTRONIC, MECHANICAL)
    walker.interact()
    scene.worker.release_interact.assert_called_once_with()
    for stamp in (105.5, 105.6):
        scene.show(stamp, ELECTRONIC, MECHANICAL)
        walker.interact()
    scene.worker.scroll_prompt.assert_called_once_with(False)
    scene.worker.hold_interact.assert_called_once_with()
    scene.show(106, MECHANICAL)
    walker.interact()
    scene.worker.hold_interact.assert_called_once_with()
    scene.show(106.1, MECHANICAL)
    walker.interact()
    assert scene.worker.hold_interact.call_count == 2
    scene.panels.add('搜查安全箱')
    scene.show(107, None)
    assert walker.interact().is_success
    assert scene.worker.release_interact.call_count == 2
    scene.worker.tap_interact.assert_not_called()


def test_cleanup_selects_off_row_loot_then_advances_without_walking(scene: Scene) -> None:
    walker = scene.walker
    for stamp in (100, 100.2):
        scene.show(stamp, SEARCHED, KEYCARD)
        walker.advance()
    scene.worker.scroll_prompt.assert_called_once_with(False)
    scene.show(100.5, KEYCARD, SEARCHED)
    walker.advance()
    scene.worker.tap_interact.assert_not_called()
    scene.show(100.6, KEYCARD, SEARCHED)
    walker.advance()
    scene.worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    assert walker.cursor == 0
    scene.show(101.5, None)
    assert walker.advance().is_success
    assert walker.cursor == 1
    assert all(c[0] in {'stop_forward', 'stop_backward', 'tap_interact', 'scroll_prompt'}
               or c == call.submit_turn(None) for c in scene.worker.method_calls)


def test_repeated_pickup_failure_skips_item_and_eventually_treats_bag_as_full(scene: Scene) -> None:
    walker = scene.walker
    for item in ('诡异药粉', '纳米纤维', '弱酸液滴', '特化支撑件'):
        for _ in range(10):
            scene.show(scene.now + 0.5, PromptRow(555, 'pickup', item))
            walker._try_pickup(moving=True)
    assert walker.pickup_ignored == {'诡异药粉', '纳米纤维', '弱酸液滴'}
    assert walker.pickup_failures == 3
    assert scene.worker.method_calls == [call.tap_interact(INTERACT_TAP_SECONDS)] * 9


def test_electronic_safe_spends_budget_only_on_confirmed_f_and_rechecks_after_timeout(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    walker = scene.walker
    budget = ContainerRecovery(scene.monotonic)
    op = BagelUnlockSafe(walker.ctx, recovery=budget, prepare_open=walker._prepare_safe_open)
    monkeypatch.setattr(bagel_operation, 'bagel_result', lambda *_: None)
    monkeypatch.setattr(op, '_has', lambda area, *_: area == '按键-普通攻击')

    def open_frame(stamp: float, selected: PromptRow, other: PromptRow) -> None:
        scene.show(stamp, selected, other)
        op.last_screenshot = walker.last_screenshot
        op.last_screenshot_time = stamp
        op._open_container()

    for stamp in (100, 100.2):
        open_frame(stamp, MECHANICAL, ELECTRONIC)
    assert budget.interactions == 0
    scene.worker.scroll_prompt.assert_called_once_with(True)
    for stamp in (100.5, 100.6, 100.6, 101.0):
        open_frame(stamp, ELECTRONIC, MECHANICAL)
    assert budget.interactions == 1
    for stamp in (102.7, 102.8):
        open_frame(stamp, MECHANICAL, ELECTRONIC)
    assert budget.interactions == 1
    assert scene.worker.scroll_prompt.call_args_list == [call(True), call(True)]
    for stamp in (103.1, 103.2):
        open_frame(stamp, ELECTRONIC, MECHANICAL)
    assert budget.interactions == 2
    assert walker.ctx.controller.interact.call_args_list == [call(press=True, press_time=INTERACT_TAP_SECONDS, release=True)] * 2


NANO = PromptRow(555, 'pickup', '纳米纤维×4')
POWDER = PromptRow(555, 'pickup', '诡异药粉')


def test_moving_pickup_has_no_fixed_cooldown_except_same_item(scene: Scene) -> None:
    """换成别的拾取物两帧判稳就按；同名条目 0.4 秒内不重按。"""
    frames = [(100, POWDER), (100.1, POWDER), (100.15, None), (100.2, NANO), (100.25, NANO),
              (100.3, NANO), (100.4, NANO), (100.7, NANO)]
    taps = []
    for stamp, row in frames:
        scene.show(stamp, row)
        scene.walker._try_pickup(moving=True)
        taps.append(len(scene.worker.method_calls))
    assert taps == [0, 1, 1, 1, 2, 2, 2, 3]
    assert scene.walker.pickups == 1


def test_fast_round_skips_locate_until_time_limit(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """拾取物在选中行时只走快轮，不定位；满 0.6 秒交回完整一轮。"""
    walker = scene.walker
    scene.target('box')
    walker.last_position = (50.0, 0.0)
    monkeypatch.setattr(walker, 'locate', Mock(side_effect=RuntimeError('完整一轮')))
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    statuses = []
    for stamp, row in ((100, POWDER), (100.1, POWDER), (100.2, None), (100.3, NANO)):
        scene.show(stamp, row)
        statuses.append(walker._move_toward().status)
    assert statuses == ['快轮等拾取物判稳', '快轮已点按F拾取', '快轮等列表重排', '快轮等拾取物判稳']
    scene.show(100.7, NANO)
    with pytest.raises(RuntimeError, match='完整一轮'):
        walker._move_toward()


def test_fast_round_off_near_beacon_while_holding_forward(scene: Scene) -> None:
    """按住前进走向 20px 内的途径点时不走快轮，避免冲过到点半径。"""
    walker = scene.walker
    scene.target('beacon')
    scene.worker.forward_step_active.return_value = False
    scene.worker.forward_held_seconds.return_value = 1.0
    scene.show(100, POWDER)
    walker.last_position = (15.0, 0.0)
    assert walker._pickup_fast_round(walker._current_point()) is None
    walker.last_position = (30.0, 0.0)
    assert walker._pickup_fast_round(walker._current_point()) is not None


def test_fast_round_stays_off_after_location_loss(scene: Scene, monkeypatch):
    walker = scene.walker
    scene.target(BEACON)
    walker.last_position = (50.0, 0.0)
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', Mock(return_value=None))
    monkeypatch.setattr(walker, 'locate', Mock(return_value=None))
    for stamp, row in ((100, None), (100.1, POWDER), (100.2, POWDER)):
        scene.show(stamp, row)
        assert walker.navigate().status == '定位丢失，停下等待'
    assert walker.locate.call_count == 3
    scene.worker.tap_interact.assert_not_called()


def test_hud_throttled_when_located_but_forced_on_locate_fail(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """定位成功时暂停菜单检查按 0.5 秒节流；定位失败那一轮不看节流，必查。"""
    walker = scene.walker
    find = Mock(return_value=Mock(is_success=False))
    monkeypatch.setattr(walker, 'round_by_find_area', find)
    checks = []
    for stamp, force in ((100, False), (100.2, False), (100.45, False), (100.5, False),
                         (100.6, True), (100.7, False), (101.1, False)):
        scene.show(stamp, None)
        walker._check_hud(force=force)
        checks.append(find.call_count)
    assert checks == [1, 1, 1, 2, 3, 3, 4]


def test_pause_menu_found_on_locate_fail_round(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """节流期内定位失败，当轮就查到暂停菜单并停下。"""
    walker = scene.walker
    scene.target('beacon')
    walker.last_position = (5.0, 0.0)
    walker.hud_checked_at = 100.0
    paused = Mock(is_success=True)
    find = Mock(return_value=paused)
    monkeypatch.setattr(walker, 'round_by_find_area', find)
    monkeypatch.setattr(bagel_operation, 'bagel_result', lambda *_: None)
    monkeypatch.setattr(walker, 'locate', Mock(return_value=None))
    scene.show(100.1, None)
    assert walker._move_toward().status == '移动中打开了暂停菜单'
    find.assert_called_once()


def test_short_step_waits_for_frame_after_rest(scene: Scene) -> None:
    """碎步只在松键加停顿之后拍的截图上迈步，主线轮次再快也不提前。"""
    walker = scene.walker
    scene.worker.forward_step_active.return_value = False
    scene.worker.forward_released_at = 100.0
    statuses = []
    for stamp in (100.01, 100.05, 100.09, 100.1):
        scene.show(stamp, None)
        statuses.append(walker._short_step().status)
    assert statuses == ['前进停顿中'] * 4
    scene.worker.step_forward.assert_not_called()
    scene.show(100.0 + STEP_REST_SECONDS + 0.005, None)
    assert walker._short_step().status == '短步前进'
    scene.worker.step_forward.assert_called_once_with(0.10)


def test_box_f_not_retapped_while_panel_opening(scene: Scene) -> None:
    """面板开着时再按 F 是全部拾取：点按后 0.4 秒内只轮询，提示还在也不重按。"""
    box = PromptRow(555, 'box', '公文包')
    walker = scene.walker
    for stamp in (100, 100.1, 100.2, 100.3, 100.4):
        scene.show(stamp, box)
        walker._press_f('box')
    scene.worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    for stamp in (100.6, 100.7):
        scene.show(stamp, box)
        walker._press_f('box')
    assert scene.worker.tap_interact.call_count == 2


def test_pick_all_rest_skips_empty_and_finishes_early_when_cleared(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """结果区已空跳过全部拾取；有物时按一次 F，清空后提前放行，未清空到上限放行。"""
    walker = scene.walker
    walker.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    walker._last_result_centers = (Point(1353, 256),)
    scene.panels.update({'搜查容器标题', '搜查完成'})
    occupied = [False]
    monkeypatch.setattr(route_walker, 'slot_occupied', lambda *_: occupied[0])

    # 结果区已空：直接跳过
    assert walker.pick_all_rest().status == '结果区已空，跳过'
    assert walker.pickup_presses == 0
    scene.worker.tap_interact.assert_not_called()

    # 有物 → 点按 F，0.10s 清空即提前放行
    occupied[0] = True
    scene.now = 200.0
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    assert walker.pickup_presses == 1
    scene.worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    occupied[0] = False
    scene.show(200.10, None)
    assert walker.pick_all_rest().status == '全部拾取已清空'

    # 背包满一直未清空 → 满 2.0s 上限放行（手柄长按占用 0.9s，旧 0.4s 会在按住期间提前放行）
    occupied[0] = True
    scene.now = 300.0
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    scene.now = 301.20
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    scene.show(302.01, None)
    assert walker.pick_all_rest().status == '已点按全部拾取'


@pytest.mark.parametrize('busy', [True, False])
def test_pick_all_timeout_never_organizes_while_busy_or_stale(scene: Scene, busy: bool) -> None:
    walker = scene.walker
    scene.panels.update({'搜查容器标题', '搜查完成'})
    scene.show(100, None)
    walker.ctx.controller.background_mode = True
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    scene.worker.instant_idle = not busy
    walker._result_slots_empty = lambda: True
    scene.now += 1
    if busy:
        walker.last_screenshot_time += 1
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    scene.now += 1
    result = walker.pick_all_rest()
    assert result.is_fail and result.status == walker.STATUS_FAIL_SURVEY
    assert scene.worker.release_all.call_count == int(busy)
    scene.worker.tap_interact.assert_called_once_with(INTERACT_HOLD_SECONDS)


@pytest.mark.parametrize('after', ['empty', 'closed', 'remaining'])
def test_pick_all_pause_rechecks_new_frame_before_retry(scene: Scene, after: str) -> None:
    walker = scene.walker
    walker.ctx.controller.background_mode = True
    scene.panels.update({'搜查容器标题', '搜查完成'})
    scene.show(100, None)
    assert walker.pick_all_rest().result == OperationRoundResultEnum.WAIT
    walker.handle_pause()
    walker.handle_pause()
    walker.handle_resume()
    scene.now = 130
    assert walker.pick_all_rest().result == OperationRoundResultEnum.RETRY
    scene.show(131, None)
    scene.worker.instant_idle = False
    assert walker.pick_all_rest().result == OperationRoundResultEnum.RETRY
    scene.worker.tap_interact.assert_called_once_with(INTERACT_HOLD_SECONDS)
    scene.worker.instant_idle = True
    scene.show(132, None)
    walker._result_slots_empty = lambda: after == 'empty'
    if after == 'closed':
        scene.panels.clear()
    result = walker.pick_all_rest()
    if after == 'remaining':
        assert result.result == OperationRoundResultEnum.WAIT
        assert scene.worker.tap_interact.call_count == 2
    else:
        assert result.is_success
        scene.worker.tap_interact.assert_called_once_with(INTERACT_HOLD_SECONDS)


def test_organize_in_panel_last_container_and_followup_pickup(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非末容器跳过；末容器就地整理；后续途径点再拾取重新触发兜底；DEFEAT 透传。"""
    walker = scene.walker
    walker.organize_backpack = True
    walker.pickup_presses = 1
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试/L', 'box'),
        BagelRoutePoint(10, 0, '测试/L', 'box'),
        BagelRoutePoint(20, 0, '测试/L', BEACON),
    ])]
    outcomes: list[OperationResult] = []
    calls: list[dict[str, object]] = []

    def fake_op(ctx, **kwargs):
        calls.append(kwargs)
        op = Mock()
        op.last_screenshot = None
        op.refill_pending = refill_pending
        op.execute.return_value = outcomes.pop(0)
        return op

    refill_pending = False
    monkeypatch.setattr(route_walker, 'BagelOrganizeBackpack', fake_op)

    # 第 1 个容器后面还有容器：不整理
    walker.cursor = 0
    assert walker.organize_in_panel().status == '无需容器内整理'
    assert calls == []

    # 第 2 个容器后面只有途径点：就地整理成功
    walker.cursor = 1
    outcomes.append(OperationResult(True, BagelOrganizeBackpack.STATUS_DONE))
    assert walker.organize_in_panel().status == '容器内背包整理完成'
    assert calls[-1]['in_search_panel'] is True
    assert not walker.needs_backpack_organize

    # 收尾途径点路上又捡了东西：退出前重新需要兜底整理
    walker.pickup_presses += 1
    assert walker.needs_backpack_organize

    # 末尾现场容器：整理失败保留兜底；DEFEAT 透传失败
    walker.cursor = 3
    outcomes.append(OperationResult(False, '搜查面板已关闭'))
    assert walker.organize_in_panel().status == '容器内整理跳过'
    assert walker.needs_backpack_organize

    refill_pending = True
    outcomes.append(OperationResult(False, '回填失败'))
    stopped = walker.organize_in_panel()
    assert stopped.is_fail and '接管' in stopped.status

    outcomes.append(OperationResult(False, BagelOperation.STATUS_DEFEATED))
    defeat = walker.organize_in_panel()
    assert defeat.is_fail and defeat.status == BagelOperation.STATUS_DEFEATED


def test_organize_backpack_in_search_panel_and_empty_recheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """容器内模式不按 B/esc，失败直接透传；刚全部拾取后 0 件先复核一帧再跳过。"""
    ctx = Mock()
    clock = [100.0]
    monkeypatch.setattr(organize_backpack.time, 'monotonic', lambda: clock[0])
    op = BagelOrganizeBackpack(ctx, in_search_panel=True, pickup_at=99.9)
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(bagel_operation, 'bagel_result', lambda *_: None)

    # 面板已关闭：直接失败、不按 B/esc，关闭节点透传失败
    monkeypatch.setattr(op, '_has', lambda *_: False)
    opened = op.open_backpack()
    assert opened.is_fail
    op._previous_round_result = opened
    assert op.close_backpack().is_fail
    ctx.controller.btn_press.assert_not_called()

    # 面板开着、刚按过全部拾取且读到 0 件：先复核一帧再完成，结束不按 esc
    monkeypatch.setattr(op, '_has', lambda area, *_: area in {'搜查安全箱', '搜查容器标题'})
    monkeypatch.setattr(op, '_find_header', lambda: (480, 0, 15))
    assert op.open_backpack().is_success
    assert op.locate_grid().result == OperationRoundResultEnum.WAIT
    assert op.locate_grid().result == OperationRoundResultEnum.WAIT
    op.last_screenshot_time += 1
    done = op.locate_grid()
    assert done.is_success and done.status == op.STATUS_DONE
    op._previous_round_result = done
    monkeypatch.setattr(organize_backpack, 'record_safe_items', Mock())
    assert op.close_backpack().is_success
    ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('title,expected', [('搜索物资', True), ('残响容器', True), ('残响', False), ('容器', False)])
def test_container_title_single_ocr_matches_all_variants(title, expected) -> None:
    """同坐标关键词合并为单次 OCR 识别。"""
    ctx = Mock()
    areas = {
        '搜查容器标题': Mock(pc_rect=(1290, 140, 1745, 195), color_range=None, text='箱', lcs_percent=0.7),
        '搜查容器标题_包': Mock(text='包', lcs_percent=0.7),
        '搜查容器标题_柜': Mock(text='柜', lcs_percent=0.7),
        '搜查容器标题_搜索物资': Mock(text='搜索物资', lcs_percent=0.6),
        '搜查容器标题_医疗站': Mock(text='医疗站', lcs_percent=0.6),
        '搜查容器标题_残响容器': Mock(text='残响容器', lcs_percent=1.0),
    }
    ctx.screen_loader.get_area.side_effect = lambda _screen, name: areas.get(name)
    ctx.ocr_service.get_ocr_result_list.return_value = [Mock(data=title)]
    op = BagelOperation(ctx, op_name='test')
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    assert op._has('搜查容器标题') is expected
    assert ctx.ocr_service.get_ocr_result_list.call_count == 1


def test_cruise_stop_turn_hysteresis(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """巡航偏差 >16 度才停车，停车后降回 <=10 度恢复前进；未停车时按边走边转提交。"""
    walker = scene.walker
    pt = BagelRoutePoint(100.0, 0.0, '测试层', BEACON)
    scene.worker.hold_forward.return_value = False
    scene.worker.forward_held_seconds.return_value = None
    angle = [14.0]
    monkeypatch.setattr(walker, 'player_angle', lambda: angle[0])

    # 行进中 14 度（<=16）：不停车，cruise_only=True
    assert walker._cruise(pt, (0.0, 0.0)).status == '冲刺前进'
    assert scene.worker.submit_turn.call_args.kwargs['cruise_only'] is True

    # 偏到 17 度（>16）：松键停车，cruise_only=False
    angle[0] = 17.0
    assert walker._cruise(pt, (0.0, 0.0)).status.startswith('停车等转向')
    assert scene.worker.submit_turn.call_args.kwargs['cruise_only'] is False

    # 回到 12 度（仍 >10）：保持停车，不反复启停
    angle[0] = 12.0
    assert walker._cruise(pt, (0.0, 0.0)).status.startswith('停车等转向')

    # 降回 9 度（<=10）：恢复前进
    angle[0] = 9.0
    assert walker._cruise(pt, (0.0, 0.0)).status == '冲刺前进'


def test_pad_cruise_resumes_within_outer_band_after_stalled_turn(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    walker = scene.walker
    walker.ctx.controller.background_mode = True
    pt = BagelRoutePoint(70.0, 0.0, '测试层', BEACON)
    angle = [71.0]
    monkeypatch.setattr(walker, 'player_angle', lambda: angle[0])
    scene.worker.forward_held_seconds.return_value = None

    assert walker._cruise(pt, (0.0, 0.0)).status.startswith('停车等转向')
    scene.now = 101.5
    angle[0] = 13.0
    assert walker._cruise(pt, (0.0, 0.0)).status.startswith('停车等转向')
    scene.now = 102.5
    angle[0] = 18.1
    assert walker._cruise(pt, (0.0, 0.0)).status.startswith('停车等转向')
    scene.worker.hold_forward.assert_not_called()

    angle[0] = 16.36
    assert walker._cruise(pt, (0.0, 0.0)).status == '冲刺前进'
    scene.worker.hold_forward.assert_called_once_with()
    assert scene.worker.submit_turn.call_args.kwargs['cruise_only'] is True
    assert walker.turning_since is None

    scene.now = 102.6
    assert walker._cruise(pt, (1.0, 0.0)).status == '冲刺前进'
    assert scene.worker.hold_forward.call_count == 2


def test_slow_step_turn_dispatch_during_step_wait(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """慢步等待期：8px 外按键态分流；8px 内临近到点不抢发微调，仅停顿期 >60 度提前全速转。"""
    walker = scene.walker
    pt_far = BagelRoutePoint(9.0, 0.0, '测试层', BEACON)
    pt_near = BagelRoutePoint(5.0, 0.0, '测试层', BEACON)
    angle = [10.0]
    monkeypatch.setattr(walker, 'player_angle', lambda: angle[0])

    # 8px 外 + 短按进行中 + 小偏差（10 度 <=16）：提交边走边转
    scene.worker.forward_step_active.return_value = True
    assert walker._slow_step(pt_far, (0.0, 0.0)).status == '等待本次前进短按结束'
    scene.worker.submit_turn.assert_called_once_with(0.0, cruise_only=True, deadband=5.0)

    # 8px 外 + 短按进行中 + 大偏差（136 度 >16）：不抢发 15 度碎转
    scene.worker.submit_turn.reset_mock()
    angle[0] = 136.0
    assert walker._slow_step(pt_far, (0.0, 0.0)).status == '等待本次前进短按结束'
    scene.worker.submit_turn.assert_not_called()

    # 8px 外 + 已松键进入停顿期 + 大偏差（136 度）：直接提交全速停车转（cruise_only=False）
    scene.worker.forward_step_active.return_value = False
    scene.worker.forward_released_at = 100.0
    walker.last_screenshot_time = 100.05
    assert walker._slow_step(pt_far, (0.0, 0.0)).status == '前进停顿中'
    scene.worker.submit_turn.assert_called_once_with(0.0, cruise_only=False, deadband=5.0)

    # 8px 内 + 短按进行中 + 小偏差（10 度）：不抢发微调占坑
    scene.worker.submit_turn.reset_mock()
    scene.worker.forward_step_active.return_value = True
    angle[0] = 10.0
    assert walker._slow_step(pt_near, (0.0, 0.0)).status == '等待本次前进短按结束'
    scene.worker.submit_turn.assert_not_called()

    # 8px 内 + 已松键停顿期 + <=60 度偏差（25 度）：不抢发微调占坑
    scene.worker.forward_step_active.return_value = False
    angle[0] = 25.0
    assert walker._slow_step(pt_near, (0.0, 0.0)).status == '前进停顿中'
    scene.worker.submit_turn.assert_not_called()

    # 8px 内 + 已松键停顿期 + >60 度大偏差（95 度）：提前全速停车转
    angle[0] = 95.0
    assert walker._slow_step(pt_near, (0.0, 0.0)).status == '前进停顿中'
    scene.worker.submit_turn.assert_called_once_with(0.0, cruise_only=False, deadband=5.0)


def test_encounter_waits_for_navigation_and_resumes_same_point(scene: Scene):
    walker, worker = scene.walker, scene.worker
    scene.target(BEACON)
    scene.show(100, None)
    walker._enter_point(0, 0)
    layer = walker.locator.locators[0]
    layer.map_id = '雅努斯幻境'
    walker.locator.lock_map(layer.map_id)
    old_locator = walker.locator
    old_locator._current = 0
    old_locator._last_center = (42, 42)
    walker.combat = Mock()
    walker.combat.seen.return_value = True
    worker.movement_idle = False

    assert walker.navigate().status == '等待路线按键释放'
    walker.combat.fight.assert_not_called()
    worker.submit_turn.assert_called_once_with(None)
    worker.release_all.assert_called_once()

    scene.show(100.1, None)
    worker.movement_idle = True
    worker.instant_idle = False
    assert walker.navigate().status == '等待路线按键释放'
    walker.combat.fight.assert_not_called()

    scene.show(100.2, None)
    worker.instant_idle = True
    walker.combat.fight.return_value = 'cleared'
    assert walker.navigate().status == '战斗结束，重新定位'
    assert walker.cursor == 0 and walker.route_index == 0
    assert walker.locator is not old_locator and walker.locator.map_id == layer.map_id
    assert walker.locator.current is None
    worker.hold_forward.assert_not_called()


def test_encounter_cannot_resume_pickup_before_fresh_location(scene: Scene, monkeypatch):
    walker, worker = scene.walker, scene.worker
    scene.target(BEACON)
    walker.last_position = walker.position = (50.0, 0.0)
    scene.show(100, POWDER)
    assert walker.navigate().status == '快轮等拾取物判稳'

    walker.combat = Mock()
    walker.combat.seen.return_value = True
    walker.combat.fight.return_value = 'cleared'
    worker.movement_idle = True
    scene.show(100.1, POWDER)
    assert walker.navigate().status == '战斗结束，重新定位'
    walker.combat.seen.return_value = False
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', Mock(return_value=None))
    monkeypatch.setattr(walker, '_cruise', Mock(return_value=walker.round_wait('恢复导航')))
    misses = (101.0, 101.1, 101.2, 101.3, 110.8)
    monkeypatch.setattr(walker, 'locate', Mock(side_effect=[None] * len(misses) + [(35.0, 0.0)]))

    # 战斗末帧即使能定位也不能拿来恢复快轮。新帧定位失败时不累计拾取判稳帧。
    assert walker.navigate().status == '等待动作后的新截图'
    walker.locate.assert_not_called()
    for stamp in misses:
        scene.show(stamp, POWDER)
        assert walker.navigate().result == OperationRoundResultEnum.WAIT
        assert walker.locate_miss_since == misses[0]
        assert walker.position is walker.last_position is walker.pickup_fast_since is None
    scene.show(110.9, POWDER)
    assert walker.navigate().status == '恢复导航'
    assert walker.last_position == (35.0, 0.0)
    assert walker.locate_miss_since is None
    worker.tap_interact.assert_not_called()
    worker.hold_interact.assert_not_called()
    scene.show(111, POWDER)
    assert walker.navigate().status == '快轮已点按F拾取'
    worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    assert walker.locate.call_count == len(misses) + 1


def test_combat_relocation_uses_ten_seconds_instead_of_startup_retries(scene: Scene, monkeypatch):
    walker = scene.walker
    scene.target('box')
    walker.combat = Mock()
    walker.combat.seen.return_value = False
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', Mock(return_value=None))
    monkeypatch.setattr(walker, 'locate', Mock(return_value=None))
    scene.show(100, None)
    assert walker.small_step().result == OperationRoundResultEnum.RETRY

    # 首次移动前就遇敌，脱战后的首次定位缺失也要给足搜索时间。
    scene.worker.movement_idle = True
    walker.combat.seen.return_value = True
    walker.combat.fight.return_value = 'cleared'
    scene.show(100.1, None)
    assert walker.small_step().status == '战斗结束，重新定位'
    walker.combat.seen.return_value = False
    for stamp in (101.0, 101.1, 101.2, 101.3, 110.99):
        scene.show(stamp, POWDER)
        assert walker.small_step().result == OperationRoundResultEnum.WAIT
    scene.show(111.0, POWDER)
    result = walker.small_step()
    assert result.is_fail and isinstance(result.data, bagel_operation.BagelRecoverableFailure)
    assert result.status == '连续 10s 定位失败，停止移动'
    scene.worker.tap_interact.assert_not_called()
    scene.worker.hold_interact.assert_not_called()
    scene.worker.step_forward.assert_not_called()


def test_result_page_stops_the_walker_as_extraction_or_defeat(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """A VICTORY page is an extraction, not a defeat; only the title tells them apart."""
    import json
    from pathlib import Path

    walker = scene.walker
    walker.ctx.controller.background_mode = True
    scene.target('pickup')
    walker.last_position = (0.0, 0.0)
    monkeypatch.setattr(walker, 'locate', lambda: None)
    monkeypatch.setattr(walker, '_pickup_fast_round', lambda point: None)
    monkeypatch.setattr(walker, '_recover_pickup_panel', lambda: None)

    def show(name: str) -> None:
        path = Path(__file__).parent / 'fixtures/bagel' / f'{name}.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = [(row['text'], Rect(x, y, x + w, y + h))
                for row in data.get('result', data)['ocr'] for x, y, w, h in [row['rect']]]

        def read_rows(image, rect, **_):
            return [SimpleNamespace(data=text, center=box.center) for text, box in rows
                    if rect.x1 <= box.x1 and box.x2 <= rect.x2 and rect.y1 <= box.y1 and box.y2 <= rect.y2]

        walker.ctx.ocr_service.get_ocr_result_list = read_rows

    show('result-victory-pad')
    result = walker._move_toward()
    assert result.is_fail and result.status == BagelOperation.STATUS_EXTRACTED
    show('p9-run-result')
    result = walker._move_toward()
    assert result.is_fail and result.status == BagelOperation.STATUS_DEFEATED


def test_time_budget_skips_containers_as_waypoints_and_latches(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """预算返回 skip 后容器点按途径点走；预算读不到时仍然保持跳过。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', 'box'),
        BagelRoutePoint(10, 0, '测试层', 'box'),
        BagelRoutePoint(20, 0, '测试层', EXTRACT),
    ])]
    walker.cursor = 0
    walker.route_index = 0
    walker.last_position = (0.0, 0.0)
    budget = Mock()
    budget.decision.return_value = 'skip'
    walker.budget = budget
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', lambda: None)
    monkeypatch.setattr(walker, 'locate',
                        lambda: (walker._current_point().x, walker._current_point().y))

    scene.show(100, None)
    result = walker._move_toward()
    assert result.is_success and result.status == '已到点'
    assert walker.cursor == 1
    scene.worker.tap_interact.assert_not_called()
    scene.worker.hold_interact.assert_not_called()

    # 第二个容器：预算仍说 skip，这一轮定位丢失，游标不能推进
    monkeypatch.setattr(walker, 'locate', lambda: None)
    scene.show(100.2, None)
    assert walker._move_toward().result == OperationRoundResultEnum.WAIT
    assert walker.cursor == 1

    # 预算读不到（None）也不再交互，照样当途径点走到
    budget.decision.return_value = None
    monkeypatch.setattr(walker, 'locate', lambda: (10.0, 0.0))
    scene.show(100.3, None)
    result = walker._move_toward()
    assert result.is_success and result.status == '已到点'
    assert walker.cursor == 2
    assert [args.args for args in budget.decision.call_args_list] == [
        (100, 2), (100.2, 1), (100.3, 1),
    ]
    budget.observe.assert_called_with(walker.ctx, walker.last_screenshot, 100.3)


def test_time_budget_exit_stops_inputs_and_returns_time_low(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """预算判定 exit 时先松键清空输入，再返回时间不足；读不到预算时照常移动。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', BEACON),
    ])]
    walker.cursor = 0
    walker.route_index = 0
    walker.last_position = (0.0, 0.0)
    budget = Mock()
    budget.decision.return_value = 'exit'
    walker.budget = budget
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'locate', lambda: (0.0, 0.0))

    scene.show(100, None)
    result = walker._move_toward()
    assert result.is_fail and result.status == walker.STATUS_TIME_LOW
    assert walker.cursor == 0
    scene.worker.stop_forward.assert_called()  # _release_forward() + _stop_sprint()
    scene.worker.stop_backward.assert_called_once_with()
    scene.worker.submit_turn.assert_called_with(None)
    scene.worker.release_all.assert_called_once_with()
    scene.worker.hold_forward.assert_not_called()
    scene.worker.step_forward.assert_not_called()
    scene.worker.tap_interact.assert_not_called()

    budget.decision.return_value = None
    scene.show(100.2, None)
    result = walker._move_toward()
    assert result.is_success and result.status == '已到点'


def test_dispatch_accepts_arrival_from_small_step_node() -> None:
    """碎步移动到点必须能回点调度：跳过锁存在碎步逼近途中把容器点变成途径点，
    到点状态从「碎步移动」发出，点调度没有这条边就会断链判走完。"""
    edges = getattr(BagelRouteWalker.dispatch, 'operation_edge_annotation', [])
    incoming = {(edge.node_from_name, edge.status) for edge in edges}
    assert ('碎步移动', '已到点') in incoming
    assert ('碎步移动', '跳过此点') in incoming


def test_budget_skip_mid_small_step_arrives_as_waypoint(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """碎步逼近容器途中预算翻 skip：同一轮起按途径点处理，到点回 '已到点'，
    不点按 F，游标推进；之后真实点调度节点把下一个点分派出去。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(2.5, 0, '测试层', 'box'),
        BagelRoutePoint(30, 0, '测试层', 'beacon'),
    ])]
    walker.cursor = 0
    walker.route_index = 0
    walker.last_position = (0.0, 0.0)
    walker.skip_containers = True  # 锁在上一轮已翻，本轮进碎步后第一轮移动
    budget = Mock()
    budget.decision.return_value = None
    walker.budget = budget
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', lambda: None)
    monkeypatch.setattr(walker, 'locate', lambda: (0.2, 0.0))

    scene.show(100, MECHANICAL)  # 提示即便可见也不许转入交互
    result = walker._move_toward()
    assert result.is_success and result.status == '已到点'
    assert walker.cursor == 1
    scene.worker.tap_interact.assert_not_called()
    scene.worker.hold_interact.assert_not_called()

    dispatched = walker.dispatch()
    assert dispatched.is_success and dispatched.status == '下一格是途径点'


def test_budget_counts_only_containers_not_doors_or_elevators(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """剩余交互数只算容器点：门、电梯、房卡门、途径点、撤离点都不算。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', 'box'),
        BagelRoutePoint(10, 0, '测试层', 'door'),
        BagelRoutePoint(20, 0, '测试层', 'elevator'),
        BagelRoutePoint(30, 0, '测试层', KEYCARD_DOOR),
        BagelRoutePoint(40, 0, '测试层', 'mechanical_safe'),
        BagelRoutePoint(50, 0, '测试层', 'crate'),
        BagelRoutePoint(60, 0, '测试层', 'beacon'),
        BagelRoutePoint(70, 0, '测试层', EXTRACT),
    ])]
    walker.cursor = 0
    walker.route_index = 0
    # box + mechanical_safe + crate = 3；door、elevator、keycard_door、beacon、extract 不计入
    assert walker._remaining_interactions() == 3
    walker.cursor = 1
    assert walker._remaining_interactions() == 2
    walker.cursor = 5
    assert walker._remaining_interactions() == 1
    walker.cursor = 6
    assert walker._remaining_interactions() == 0

    # 走一轮真实移动，确认预算收到的就是容器数而不是全部交互点
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', 'beacon'),
        BagelRoutePoint(10, 0, '测试层', 'door'),
        BagelRoutePoint(20, 0, '测试层', 'box'),
    ])]
    walker.cursor = 0
    walker.last_position = (0.0, 0.0)
    budget = Mock()
    budget.decision.return_value = None
    walker.budget = budget
    monkeypatch.setattr(walker, '_check_hud', Mock(return_value=None))
    monkeypatch.setattr(walker, 'result_fail_status', lambda: None)
    monkeypatch.setattr(walker, 'locate', lambda: (0.0, 0.0))

    scene.show(100, None)
    walker._move_toward()
    assert budget.decision.call_args_list[0].args == (100, 1)


def test_skip_latch_blocks_route_end_container_but_not_door(
    scene: Scene,
) -> None:
    """路线末尾的现场交互判断：跳过锁存在时只看到门，容器不再发起交互。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, '测试层', 'beacon'),
    ])]
    walker.cursor = 1  # 游标已走过末点，_current_point() 为 None
    walker.route_index = 0
    walker.skip_containers = True

    scene.show(100, None, PromptRow(555, 'box', '公文包'))
    assert walker._nearby_kind() is None
    scene.show(100.1, None, DOOR)
    assert walker._nearby_kind() == 'door'

    walker.skip_containers = False
    scene.show(100.2, None, PromptRow(555, 'box', '公文包'))
    assert walker._nearby_kind() == 'box'


def _box_scene(scene: Scene) -> BagelRouteWalker:
    """游标停在普通箱子点上，按类型交互节点正在处理它。"""
    walker = scene.walker
    scene.target('box')
    walker.cursor = 0
    walker.route_index = 0
    return walker


def test_anchor_closes_start_supply_panel_and_retries_location(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """开局启程配给面板遮住小地图时先按 B 关闭，不能当成定位失败直接超时。"""
    from src.navigation import common as common_nav
    walker = scene.walker
    walker.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    scene.now = 100.0
    walker.last_screenshot_time = 100.0
    monkeypatch.setattr(walker, 'locate', lambda: None)
    monkeypatch.setattr(
        common_nav, 'ocr_rows',
        lambda *args, **kwargs: [SimpleNamespace(data='启程配给')],
    )
    press = Mock()
    monkeypatch.setattr(route_walker, 'press_back', press)

    result = walker.anchor()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '关闭开局启程配给面板'
    press.assert_called_once_with(walker.ctx)
    assert walker.spawn_last_match is None


@pytest.mark.parametrize('prompt_returns', [False, True])
def test_box_wait_starts_on_a_settled_frame(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, prompt_returns: bool,
) -> None:
    walker = _box_scene(scene)
    monkeypatch.setattr(walker, 'locate', lambda: (1.0, 0.0))
    monkeypatch.setattr(walker, '_check_hud', lambda **_: None)
    scene.worker.forward_step_active.return_value = False
    scene.worker.forward_released_at = None

    scene.show(100.0, None)
    assert walker.small_step().result == OperationRoundResultEnum.WAIT
    assert walker.target_wait_since is None

    scene.worker.forward_released_at = 101.0
    scene.show(101.05, None)
    assert walker.small_step().result == OperationRoundResultEnum.WAIT
    assert walker.target_wait_since is None

    scene.show(101.2, None)
    assert walker.small_step().status == '原地等待交互提示'
    assert walker.cursor == 0

    box = PromptRow(555, 'box', '普通箱子')
    scene.show(101.8, box if prompt_returns else None)
    result = walker.small_step()
    if prompt_returns:
        assert result.is_success and result.status == '提示已出现'
        assert walker.cursor == 0
    else:
        assert result.result == OperationRoundResultEnum.WAIT
        scene.show(102.3, None)
        assert walker.small_step().status == '跳过此点'
        assert walker.cursor == 1
    scene.worker.step_forward.assert_not_called()
    scene.worker.tap_interact.assert_not_called()


def test_box_wait_tolerates_locator_jitter_and_skips_missing_prompt(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """等待中定位抖动越过半径不能清零计时，否则无提示箱子拖到 75 秒超时。"""
    walker = _box_scene(scene)
    positions = iter([(1.0, 0.0), (1.0, 0.0), (1.0, 0.0), (2.6, 0.0), (1.0, 0.0)])
    monkeypatch.setattr(walker, 'locate', lambda: next(positions))
    monkeypatch.setattr(walker, '_check_hud', lambda **_: None)
    scene.worker.forward_step_active.return_value = False
    scene.worker.forward_released_at = None

    scene.show(100.0, None)
    assert walker.small_step().result == OperationRoundResultEnum.WAIT
    assert walker.target_wait_since is None
    scene.worker.forward_released_at = 101.0
    scene.show(101.05, None)
    assert walker.small_step().result == OperationRoundResultEnum.WAIT
    assert walker.target_wait_since is None
    scene.show(101.2, None)
    assert walker.small_step().status == '原地等待交互提示'
    started = walker.target_wait_since
    assert started is not None

    scene.show(101.6, None)
    result = walker.small_step()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '原地等待交互提示'
    assert walker.target_wait_since == started

    scene.show(102.4, None)
    result = walker.small_step()
    assert result.status == '跳过此点'
    assert walker.cursor == 1
    assert walker.target_wait_since is None


def test_box_small_step_timeout_survives_wait_radius_jitter(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """短步和等待半径抖动时不能清掉 5 秒超时，否则贴不上的箱子会耗到输入上限。"""
    walker = _box_scene(scene)
    positions = iter([(2.2, 0.0), (1.0, 0.0), (2.2, 0.0)])
    monkeypatch.setattr(walker, 'locate', lambda: next(positions))
    monkeypatch.setattr(walker, '_check_hud', lambda **_: None)
    scene.worker.forward_released_at = 100.0
    scene.worker.forward_step_active.return_value = False

    scene.show(100.5, None)
    assert walker.small_step().status == '短步前进'
    started = walker.small_step_since
    assert started == 100.5

    scene.worker.forward_step_active.return_value = True
    scene.show(101.2, None)
    walker.small_step()
    assert walker.small_step_since == started
    assert walker.target_wait_since is None

    scene.worker.forward_step_active.return_value = False
    scene.show(105.6, None)
    result = walker.small_step()
    assert result.status == '跳过此点'
    assert walker.cursor == 1
    assert walker.small_step_since is None


def test_box_small_step_timeout_survives_above_radius_jitter(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """越过 3px 的定位抖动不能清掉碎步 5 秒超时，否则会蹭到单点输入上限。"""
    walker = _box_scene(scene)
    positions = iter([(2.2, 0.0), (3.2, 0.0), (2.0, 0.0)])
    monkeypatch.setattr(walker, 'locate', lambda: next(positions))
    monkeypatch.setattr(walker, '_check_hud', lambda **_: None)
    monkeypatch.setattr(walker, 'player_angle', lambda: None)
    scene.worker.forward_released_at = 100.0
    scene.worker.forward_step_active.return_value = False

    scene.show(100.5, None)
    assert walker.small_step().status == '短步前进'
    started = walker.small_step_since
    assert started == 100.5

    scene.show(103.0, None)
    assert walker.small_step().result == OperationRoundResultEnum.WAIT
    assert walker.small_step_since == started

    scene.show(105.6, None)
    result = walker.small_step()
    assert result.status == '跳过此点'
    assert walker.cursor == 1
    assert walker.small_step_since is None


def test_box_prompt_vanish_returns_to_small_step(scene: Scene) -> None:
    """2026-11-27 二次实机：4.5px 处提示出现后点按 F 一次，提示随即消失。

    不再原地空转等选中行到超时判失败，提示整列稳定消失 0.5 秒即回碎步移动重新靠近。
    """
    walker = _box_scene(scene)
    box = PromptRow(555, 'box', '普通箱子')
    # 提示可见、选中行稳定后点按 F 一次（事故时序）。
    for stamp in (100.0, 100.1, 100.2):
        scene.show(stamp, box)
        walker._press_f('box')
    scene.worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    # 提示整列消失：先等满 0.4 秒点按结果窗，再持续 0.5 秒无提示才判消失。
    scene.show(100.9, None)
    result = walker._press_f('box')
    assert result.status != '提示消失'
    scene.show(101.3, None)
    assert walker._press_f('box').status != '提示消失'
    scene.show(101.5, None)
    result = walker._press_f('box')
    assert result.status == '提示消失'
    assert result.is_success
    assert walker.box_reapproach_count == 1
    # 重新靠近要的现场：种类清空、选行重计、移动节点的小步计时重来。
    assert walker.current_kind is None
    assert walker.select_since is None
    assert walker.small_step_since is None


def test_box_prompt_single_frame_flicker_is_not_vanish(scene: Scene) -> None:
    """提示整列消失不足 0.5 秒就回来，不触发重新靠近。"""
    walker = _box_scene(scene)
    scene.show(100.0, None)
    walker._press_f('box')
    scene.show(100.3, None)
    walker._press_f('box')
    scene.show(100.4, PromptRow(555, 'box', '普通箱子'))
    result = walker._press_f('box')
    assert result.status != '提示消失'
    assert walker.box_reapproach_count == 0
    assert walker.box_prompt_missing_since is None


def test_box_prompt_vanish_needs_a_real_route_point(scene: Scene) -> None:
    """路线走完后的现场交互没有可回的点：提示消失也维持原等待逻辑。"""
    walker = scene.walker
    walker.routes = [BagelRoute('r', '测试', 's', points=[BagelRoutePoint(0, 0, '测试层', 'box')])]
    walker.cursor = 1  # 游标已走过末点，_current_point() 为 None
    walker.route_index = 0
    for stamp in (100.0, 100.3, 100.6, 101.0):
        scene.show(stamp, None)
        result = walker._press_f('box')
    assert result.status != '提示消失'
    assert walker.box_reapproach_count == 0


def test_box_reapproach_limit_falls_back_to_wait(scene: Scene) -> None:
    """重新靠近次数用完后不再回碎步移动，按原逻辑等选中行直到超时。"""
    walker = _box_scene(scene)
    walker.box_reapproach_count = 3  # BOX_PROMPT_LOST_LIMIT
    scene.show(100.0, None)
    walker._press_f('box')
    scene.show(100.6, None)
    result = walker._press_f('box')
    assert result.status != '提示消失'
    assert walker.box_reapproach_count == 3


def test_box_reapproach_count_resets_per_point(scene: Scene) -> None:
    """换点（面板打开后）时重新靠近次数清零，不带进下一个箱子。"""
    walker = _box_scene(scene)
    walker.box_reapproach_count = 2
    walker.box_prompt_missing_since = 100.0
    walker._reset_point_state()
    assert walker.box_reapproach_count == 0
    assert walker.box_prompt_missing_since is None


def test_box_prompt_vanish_close_waits_in_place(scene: Scene) -> None:
    """2026-11-27 四次实机：2.0px 处提示消失是闪烁不是缺席，原地等复现；
    回移动节点反而在贴脸距离上镜头狂转、角色被搅到 19px 外。"""
    walker = _box_scene(scene)
    walker.position = (1.0, 1.0)  # 距 (0,0) 点约 1.4px，贴脸
    walker.current_kind = 'box'
    box = PromptRow(555, 'box', '普通箱子')
    for stamp in (100.0, 100.1, 100.2):
        scene.show(stamp, box)
        walker._press_f('box')
    scene.worker.tap_interact.assert_called_once_with(INTERACT_TAP_SECONDS)
    # 提示消失：0.5 秒确认窗内不动作
    scene.show(100.9, None)
    assert walker._press_f('box').status != '提示消失'
    # 确认窗满、进入原地等复现：不回碎步移动、不计重靠近次数
    scene.show(101.5, None)
    result = walker._press_f('box')
    assert result.status == '提示消失，原地等待复现'
    assert walker.box_reapproach_count == 0
    assert walker.current_kind == 'box'  # 原地等不清交互种类，只有移动重靠近才清
    scene.worker.submit_turn.assert_called_with(None)
    # 等待中提示复现：照常重新选行，等待状态清零
    scene.show(101.7, box)
    walker._press_f('box')
    assert walker.box_prompt_wait_since is None
    assert walker.box_prompt_missing_since is None


def test_box_prompt_close_wait_expiry_falls_back_to_reapproach(scene: Scene) -> None:
    """原地等满 2 秒提示仍不复现，才回碎步移动重新靠近。"""
    walker = _box_scene(scene)
    walker.position = (1.0, 1.0)
    box = PromptRow(555, 'box', '普通箱子')
    for stamp in (100.0, 100.1, 100.2):
        scene.show(stamp, box)
        walker._press_f('box')
    scene.show(100.9, None)
    walker._press_f('box')
    # 原地等复现期间
    scene.show(101.5, None)
    assert walker._press_f('box').status == '提示消失，原地等待复现'
    # 等满 2 秒（从提示消失算起）：转为移动重靠近，计第 1 次
    scene.show(103.0, None)
    result = walker._press_f('box')
    assert result.status == '提示消失'
    assert walker.box_reapproach_count == 1
    assert walker.box_prompt_wait_since is None


def test_box_prompt_vanish_far_skips_the_close_wait(scene: Scene) -> None:
    """距离超过 6px 时提示消失是离席不是闪烁，直接回移动节点，不原地等。"""
    walker = _box_scene(scene)
    walker.position = (10.0, 10.0)  # 距 (0,0) 点约 14px
    box = PromptRow(555, 'box', '普通箱子')
    for stamp in (100.0, 100.1, 100.2):
        scene.show(stamp, box)
        walker._press_f('box')
    scene.show(100.9, None)
    walker._press_f('box')
    scene.show(101.5, None)
    result = walker._press_f('box')
    assert result.status == '提示消失'
    assert walker.box_reapproach_count == 1
    assert walker.box_prompt_wait_since is None


def test_press_f_saves_the_decision_frame_for_the_first_taps(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """点按 F 的决策帧逐次存盘（每点前 3 次），供实机分辨吃键/打断/闪避。"""
    walker = _box_scene(scene)
    saved = []
    monkeypatch.setattr(
        route_walker, 'save_screenshot',
        lambda ctx, image, prefix: saved.append(prefix) or None,
    )
    box = PromptRow(555, 'box', '普通箱子')
    # 第一次点按：两帧判稳后发出，存第一张决策帧
    for stamp in (100.0, 100.1):
        scene.show(stamp, box)
        walker._press_f('box')
    assert saved == ['BagelTapF']
    # 结果窗满后再次判稳点按：存第二张
    for stamp in (100.7, 100.8, 100.9):
        scene.show(stamp, box)
        walker._press_f('box')
    assert saved == ['BagelTapF', 'BagelTapF']


def test_pickup_press_duration_is_long_in_pad_mode_and_tap_on_keyboard(scene: Scene) -> None:
    """手柄模式拾取/全部拾取按 0.9 秒长按（进度环实证约 0.7s），键盘模式仍 0.12 秒点按。"""
    walker = scene.walker
    # 场景 harness 的 ctx 是 Mock：background_mode 是 Mock 而非 True → 键盘路径
    assert walker._pickup_press_seconds() == INTERACT_TAP_SECONDS
    walker.ctx.controller.background_mode = True
    assert walker._pickup_press_seconds() == INTERACT_HOLD_SECONDS


def test_angle_miss_closes_occluding_search_panel_on_positive_evidence(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-11-29 probe 9 实机事故：跳点后箱子交互迟到触发，面板在转向途中打开遮住
    罗盘条，朝向连读 10s 失败整局判死。朝向丢失期间证据确凿（标题+安全箱标记都在）
    必须就地关闭——先停前进清转向，关完朝向计时清零、游标不动继续导航。"""
    walker = scene.walker
    scene.panels.update(('搜查容器标题', '搜查安全箱'))
    closed = []

    class FakeClose:
        def __init__(self, ctx):
            self.last_screenshot = None
            self.last_screenshot_time = 0.0

        def execute(self):
            closed.append(True)
            return OperationResult(True, '已关闭搜查面板')

    monkeypatch.setattr(route_walker, 'BagelCloseSearch', FakeClose)
    scene.show(100.0, None)
    result = walker._angle_miss_result(None)
    assert result.status == '已关闭遮挡导航的搜查面板'
    assert closed == [True]
    # 关面板前必须停住：前进松开、转向清空（排队的转向不会在面板里乱打）
    assert scene.worker.submit_turn.call_args.args[0] is None
    # 朝向计时清零：下一轮读不到重新计满一个失败窗口，不会沿用关面板前的累计
    assert walker.angle_miss_since is None


def test_navigation_closes_late_search_panel_when_minimap_is_obscured(
    scene: Scene, monkeypatch: pytest.MonkeyPatch,
) -> None:
    walker = scene.walker
    scene.target(BEACON)
    walker.last_position = (12.0, 0.0)
    walker.locate_miss_since = 90.0
    walker.angle_miss_since = 91.0
    locate = Mock(side_effect=[None, None, (0.0, 0.0)])
    monkeypatch.setattr(walker, 'locate', locate)
    monkeypatch.setattr(walker, '_check_hud', lambda **_: None)
    monkeypatch.setattr(walker, 'result_fail_status', lambda: None)
    closer = Mock(last_screenshot=None, last_screenshot_time=0.0)
    closer.execute.return_value = OperationResult(True, '已关闭搜查面板')
    monkeypatch.setattr(route_walker, 'BagelCloseSearch', Mock(return_value=closer))

    scene.panels.add('搜查容器标题')
    scene.show(99.9, None)
    assert walker.navigate().result == OperationRoundResultEnum.WAIT
    closer.execute.assert_not_called()

    scene.panels.add('搜查安全箱')
    scene.show(100.0, None)
    assert walker.navigate().status == '已关闭遮挡导航的搜查面板'
    closer.execute.assert_called_once_with()
    assert walker.locate_miss_since is None and walker.angle_miss_since is None
    assert walker.cursor == 0
    scene.worker.submit_turn.assert_called_with(None)
    scene.worker.step_forward.assert_not_called()
    scene.worker.tap_interact.assert_not_called()

    scene.panels.clear()
    scene.show(100.5, None)
    assert walker.navigate().status == '已到点'
    assert walker.cursor == 1


def test_angle_miss_never_closes_without_positive_evidence(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """未知画面（朝向读不到但没有任何面板证据）绝不调用关闭、绝不按 B——
    贴墙/转视角的普通丢失行为不变：只松键等待，满 10s 才判失败。"""
    walker = scene.walker
    close_cls = Mock()
    monkeypatch.setattr(route_walker, 'BagelCloseSearch', close_cls)
    # 完全无证据
    scene.show(100.0, None)
    result = walker._angle_miss_result(None)
    assert result.status.startswith('未识别到朝向')
    close_cls.assert_not_called()
    walker.ctx.controller.btn_press.assert_not_called()
    # 部分证据（只有标题没有安全箱标记）也不算确凿，同样不碰
    scene.panels.add('搜查容器标题')
    scene.show(100.5, None)
    walker._angle_miss_result(None)
    close_cls.assert_not_called()
    # 超时时限行为不变：无证据时满 10s 仍判失败
    scene.panels.clear()
    scene.show(111.0, None)
    result = walker._angle_miss_result(None)
    assert '识别不到镜头朝向' in result.status
    close_cls.assert_not_called()
    walker.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('specified', [False, True])
def test_changed_route_without_extract_is_rejected_before_moving(scene: Scene, specified):
    walker = scene.walker
    walker.locator = Mock()
    spawn = route_walker.BagelSpawnPoint('s', '出生点', '测试层', 0, 0, 10)
    route = BagelRoute('r', '测试', 's', points=[BagelRoutePoint(0, 0, spawn.layer, BEACON)])
    walker.store.active_route.return_value = route
    walker.trial_route = route if specified else None
    walker.budget = Mock()
    result = walker._start_route_at(spawn)
    assert result.is_fail and result.status == walker.STATUS_CONFIG_INVALID
    assert '缺少撤离点' in result.data
    assert scene.worker.method_calls == []
    route.points.append(BagelRoutePoint(15, 0, spawn.layer, EXTRACT))
    assert walker._start_route_at(spawn).is_success
    assert walker.routes[0].points[-1].kind == BEACON
    assert route.points[-1].kind == EXTRACT


@pytest.mark.parametrize('map_id', ['雅努斯幻境', '城郊幻境'])
def test_initial_search_stays_on_selected_map(scene: Scene, map_id: str):
    layers = [SimpleNamespace(map_id=name) for name in ('雅努斯幻境', '城郊幻境')]
    walker = BagelRouteWalker(scene.walker.ctx, map_layers=layers, map_id=map_id)
    assert walker.locator.map_id == map_id
    with pytest.raises(ValueError, match='没有属于地图'):
        BagelRouteWalker(scene.walker.ctx, map_layers=layers, map_id='缺少底图')


def test_selected_route_moved_to_other_map_is_rejected_before_start(scene: Scene, tmp_path, monkeypatch):
    from zzz_od.application.bagel.route.route_store import BagelRouteStore
    store = BagelRouteStore(None, data_dir=tmp_path)
    route = next(r for r in store.load_routes()[0] if r.keycard is None)
    other_map = next(s.map_id for s in store.load_spawns() if s.map_id != route.map_id)
    monkeypatch.setattr(route_walker, 'BagelRouteStore', Mock(return_value=store))
    route_walker.BagelInputWorker.reset_mock()
    with pytest.raises(ValueError, match='指定路线与本局地图不一致'):
        BagelRouteWalker(scene.walker.ctx, route_ref=route.ref, skip_other_spawns=True,
                         map_id=other_map, map_layers=[SimpleNamespace(map_id=other_map)])
    route_walker.BagelInputWorker.assert_not_called()


@pytest.mark.parametrize('hit', [True, False])
def test_spawn_confirmation_ignores_repeated_or_older_frames(scene: Scene, hit: bool):
    walker = scene.walker
    spawn = route_walker.BagelSpawnPoint('s', '出生点', '测试层', 0, 0, 10)
    walker.spawns = [spawn]
    walker.last_map_id = spawn.map_id
    walker.locator = SimpleNamespace(current=SimpleNamespace(name=spawn.layer))
    walker.locate = Mock(return_value=(0, 0) if hit else (30, 0))
    walker._start_route_at = Mock(return_value=walker.round_success('已锚定'))
    # 采集时间可以异常，观察超时使用的单调时钟仍正常前进。
    for i, stamp in enumerate((0, 100, 100, 99.9, float('nan'), float('inf'))):
        scene.show(100 + i * 0.02, None)
        walker.last_screenshot_time = stamp
        assert walker.anchor().result == OperationRoundResultEnum.WAIT
    walker.locate.assert_called_once_with()
    walker._start_route_at.assert_not_called()
    scene.show(100.2, None)
    outcome = walker.anchor()
    if hit:
        assert outcome.is_success
        walker._start_route_at.assert_called_once_with(spawn)
    else:
        assert outcome.is_fail and outcome.status == walker.STATUS_ANCHOR_MISS


def test_spawn_confirmation_times_out_even_if_capture_freezes(scene: Scene):
    walker = scene.walker
    walker.locate = Mock(return_value=None)
    scene.show(100.0, None)
    assert walker.anchor().result == OperationRoundResultEnum.WAIT
    scene.now += route_walker.SPAWN_OBSERVE_SECONDS + 0.1
    assert walker.anchor().status == walker.STATUS_SPAWN_FAILED
    walker.locate.assert_called_once_with()
    assert not scene.worker.method_calls


@pytest.mark.parametrize('endpoint', [BEACON, EXTRACT])
def test_single_layer_route_cannot_advance_on_matching_coordinates_upstairs(scene: Scene, endpoint):
    walker = scene.walker
    spawn = route_walker.BagelSpawnPoint('s', '仓库', '城郊幻境/05_1_0', 0, 0, 10)
    walker.store.active_route.return_value = BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, spawn.layer, BEACON), BagelRoutePoint(10, 0, spawn.layer, endpoint),
    ])
    if endpoint == EXTRACT:
        walker.budget = Mock()
        walker.budget.decision.return_value = None
    walker._check_hud = Mock(return_value=None)
    walker.result_fail_status = Mock(return_value=None)
    walker.minimap = Mock()
    walker.locator = Mock()
    same = SimpleNamespace(name=spawn.layer, map_id=spawn.map_id)
    other = SimpleNamespace(name='城郊幻境/05_2_0', map_id=spawn.map_id)
    walker.locator.locate.side_effect = [(same, .99, (0, 0)), (other, .99, (10, 0)), (same, .99, (10, 0))]
    scene.show(100, None)
    assert walker._start_route_at(spawn).is_success
    assert walker.navigate().status == '已到点'
    scene.worker.reset_mock()
    scene.show(101, None)
    assert walker.navigate().status == '定位丢失，停下等待'
    walker.locator.reset_tracking.assert_called_once_with()
    assert walker.position == (0, 0) and walker.cursor == 1
    scene.worker.stop_forward.assert_called()
    scene.worker.hold_forward.assert_not_called()
    scene.worker.hold_interact.assert_not_called()
    scene.show(102, None)
    assert walker.navigate().status == '已到点'
    assert walker.dispatch().status == '路线走完'


@pytest.mark.parametrize('kind', [BEACON, KEYCARD_DOOR, 'electronic_safe'])
def test_cross_floor_leg_approaches_but_cannot_finish_or_interact_downstairs(scene: Scene, kind):
    walker = scene.walker
    lower = SimpleNamespace(name='城郊幻境/Custom4', map_id='城郊幻境')
    upper = SimpleNamespace(name='城郊幻境/Custom4_1', map_id='城郊幻境')
    source = BagelRoutePoint(1034, 181, lower.name, BEACON)
    target = BagelRoutePoint(1033, 225, upper.name, kind)
    walker.routes = [BagelRoute('r', '仓储中心', 's', points=[source, target])]
    walker._enter_point(0, 1)
    walker._check_hud = Mock(return_value=None)
    walker.minimap = Mock()
    walker.locator = Mock()
    walker.locator.locate.side_effect = [
        (lower, .6, (1034, 200)), (lower, .6, (1033, 219)), (lower, .6, (1033, 225)),
        (upper, .6, (1033, 225)),
    ]
    walker._cruise = Mock(return_value=walker.round_wait('前进'))
    walker._slow_step = Mock(return_value=walker.round_wait('慢步'))
    walker._pickup_fast_round = Mock(side_effect=AssertionError('楼层切换期间应先定位'))
    walker._try_pickup = Mock(return_value=None)
    move = walker.navigate if kind == BEACON else walker.small_step
    for n, expected in enumerate(('前进', '慢步', '等待确认目标楼层')):
        scene.show(100 + n, READER if kind == KEYCARD_DOOR else ELECTRONIC)
        assert move().status == expected
        assert walker.cursor == 1 and walker.current_kind is None
        assert walker.state_snapshot()['layer'] == lower.name
    scene.worker.stop_forward.assert_called()
    scene.worker.hold_interact.assert_not_called()
    scene.worker.tap_interact.assert_not_called()
    walker._try_pickup.assert_not_called()
    scene.show(103, READER if kind == KEYCARD_DOOR else ELECTRONIC)
    assert move().status == ('已到点' if kind == BEACON else '提示已出现')
    assert walker.state_snapshot()['layer'] == upper.name
    walker.locator.reset_tracking.assert_not_called()


@pytest.mark.parametrize('with_combat', [False, True])
def test_extraction_leg_waits_for_stop_and_bypasses_loot(scene: Scene, with_combat: bool):
    walker = scene.walker
    spawn = route_walker.BagelSpawnPoint('s', '出生点', '测试层', 0, 0, 10)
    walker.store.active_route.return_value = BagelRoute('r', '测试', 's', points=[
        BagelRoutePoint(0, 0, spawn.layer, BEACON),
        BagelRoutePoint(15, 0, spawn.layer, EXTRACT),
    ])
    walker.locator = Mock()
    walker.budget = Mock()
    walker.budget.decision.return_value = None
    if with_combat:
        walker.combat = Mock()
        walker.combat.seen.return_value = False
    walker._check_hud = Mock(return_value=None)
    walker.locate = Mock(return_value=(0, 0))
    scene.show(100, None)
    assert walker._start_route_at(spawn).is_success
    assert walker.navigate().status == '已到点'
    assert walker.dispatch().status == '下一格是途径点'

    # 松键前到达 3px 半径，松键后飘出半径，必须继续靠近。附近的物品不能打断撤离。
    walker.locate.return_value = (13, 0)
    scene.worker.forward_released_at = None
    scene.show(100.2, KEYCARD, ELECTRONIC)
    assert walker.navigate().result == OperationRoundResultEnum.WAIT
    scene.worker.forward_released_at = 100.3
    scene.show(100.3, KEYCARD, ELECTRONIC)
    assert walker.navigate().result == OperationRoundResultEnum.WAIT
    walker._slow_step = Mock(return_value=walker.round_wait('慢步前进'))
    walker.locate.return_value = (19, 0)
    scene.show(101, KEYCARD, ELECTRONIC)
    assert walker.navigate().status == '慢步前进'
    assert walker.cursor == 1
    walker.locate.return_value = (16, 0)
    scene.show(102, KEYCARD, ELECTRONIC)
    assert walker.navigate().status == '已到点'
    assert walker.dispatch().status == '路线走完'
    scene.show(102.2, ELECTRONIC, KEYCARD)
    assert walker.check_surroundings().status == '现场无交互物'
    assert walker.finish_route().status == walker.STATUS_DONE
    scene.worker.tap_interact.assert_not_called()
    scene.worker.hold_interact.assert_not_called()
    scene.worker.scroll_prompt.assert_not_called()
    scene.worker.submit_turn.assert_called_with(None)
    if with_combat:
        walker.combat.seen.assert_called_with(walker.last_screenshot, 102)


@pytest.mark.parametrize('position,previous_kind,expected', [
    ((930, 192), BEACON, (940, 221)),  # 野人镇东实机清场落在餐厅围栏内
    ((946, 220), BEACON, (967, 217)),  # 仍在路线上
    ((965, 202), BEACON, (967, 217)),  # 已接近目标，不能退回
    ((930, 192), 'box', (967, 217)),
])
def test_after_combat_rejoins_displaced_leg_without_replaying_interactions(scene, position, previous_kind, expected):
    walker = scene.walker
    walker.routes = [BagelRoute('r', '出巷', 's', points=[
        BagelRoutePoint(940, 221, '测试层', previous_kind), BagelRoutePoint(967, 217, '测试层', BEACON),
    ])]
    walker._enter_point(0, 1)
    walker._relocating_after_combat = True
    walker._check_hud = Mock(return_value=None)
    walker.locate = Mock(return_value=position)
    walker._cruise = Mock(return_value=walker.round_wait('前进'))
    scene.show(101, None)
    assert walker.navigate().status == '前进'
    target = walker._cruise.call_args.args[0]
    assert (target.x, target.y) == expected and walker.cursor == 1
    scene.worker.tap_interact.assert_not_called()


@pytest.mark.parametrize('label,arrive', [('撤离锚点·巴哈姆特仓库', True), ('付费撤离锚点', False), ('储物箱', False)])
def test_near_extract_requires_a_verified_prompt_and_stopped_frame(scene, label, arrive):
    walker = scene.walker
    walker.routes = [BagelRoute('r', '撤离', 's', points=[
        BagelRoutePoint(0, 0, '测试层', BEACON), BagelRoutePoint(20, 0, '测试层', BEACON),
    ])]
    walker._enter_point(0, 1)
    walker.budget = Mock()
    walker.locator = Mock()
    walker._check_hud = Mock(return_value=None)
    walker.locate = Mock(return_value=(15, 0))
    walker._slow_step = Mock(return_value=walker.round_wait('慢步'))
    walker.ctx.ocr_service.get_ocr_result_list.return_value = [SimpleNamespace(data=label)]
    scene.worker.forward_released_at = None
    scene.show(100, PromptRow(555, 'unknown', label))
    assert walker.navigate().result == OperationRoundResultEnum.WAIT
    assert walker.cursor == 1
    scene.worker.forward_released_at = 100.2
    scene.show(101, PromptRow(555, 'unknown', label))
    assert walker.navigate().status == ('已到点' if arrive else '慢步')
    scene.worker.tap_interact.assert_not_called()
    scene.worker.hold_interact.assert_not_called()


def test_run_mode_still_checks_surroundings_near_route_end(scene: Scene):
    scene.target(BEACON)
    scene.walker.cursor = 1
    scene.show(100, ELECTRONIC)
    assert scene.walker.check_surroundings().status == '现场有交互物'


def test_elevator_exit_waits_for_real_map_instead_of_angle_in_cutscene(scene: Scene) -> None:
    walker = scene.walker
    lower = BagelRoutePoint(1080, 501, '城郊幻境/Custom4', 'elevator')
    upper = BagelRoutePoint(1077, 532, '城郊幻境/05_1_0', BEACON)
    walker.routes = [BagelRoute('r', '电梯', 's', points=[
        BagelRoutePoint(1086, 447, '城郊幻境/Custom4', BEACON), lower, upper,
    ])]
    walker._enter_point(0, 1)
    walker.elevator_phase = route_walker.ELEVATOR_PHASE_EXIT
    walker.elevator_since = None
    walker.player_angle = Mock(return_value=42.0)
    walker.locate = Mock(return_value=None)
    walker._hud_timer_visible = Mock(return_value=True)
    scene.show(100, None)
    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT
    assert walker.cursor == 1
    scene.worker.hold_forward.assert_called_once()
    walker._position_layer = '城郊幻境/Custom4'
    walker.locate.return_value = (1128, 425)
    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT and walker.cursor == 1
    assert result.status == '仍在上层电梯口，重新进入'
    assert walker.elevator_phase == route_walker.ELEVATOR_PHASE_ENTER
    assert scene.worker.hold_forward.call_count == 1
    walker.elevator_phase = route_walker.ELEVATOR_PHASE_EXIT
    walker.elevator_since = 100.0
    walker.locate.return_value = None
    scene.now = 102.1
    walker._hud_timer_visible.return_value = False
    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT
    scene.worker.side_step.assert_called_once_with(
        1, route_walker.ELEVATOR_EXIT_SIDE_STEP_SECONDS,
    )
    scene.now = 103.1
    walker.elevator()
    assert [call.args[0] for call in scene.worker.side_step.call_args_list] == [1, -1]
    walker._hud_timer_visible.return_value = True
    walker._position_layer = '城郊幻境/05_1_0'
    walker.locate.return_value = (1077, 532)
    result = walker.elevator()
    assert result.is_success and result.status == '已离开电梯'
    assert walker.cursor == 2
    scene.worker.stop_forward.assert_called()
    scene.worker.stop_backward.assert_called()


def test_locate_allows_elevator_destination_layer(scene: Scene) -> None:
    walker = scene.walker
    lower = '城郊幻境/Custom4'
    upper = '城郊幻境/05_1_0'
    walker.routes = [BagelRoute('r', '电梯', 's', points=[
        BagelRoutePoint(1086, 447, lower, BEACON),
        BagelRoutePoint(1080, 501, lower, 'elevator'),
        BagelRoutePoint(1077, 532, upper, BEACON),
    ])]
    walker._enter_point(0, 1)
    walker.minimap = Mock(return_value=np.zeros((10, 10, 3), np.uint8))
    walker.locator = Mock()
    walker.locator.locate.return_value = None
    scene.show(100, None)
    assert walker.locate() is None
    assert walker.locator.locate.call_args.kwargs['preferred_layers'] == (lower, upper)
    layer = SimpleNamespace(name=upper, map_id='城郊幻境')
    walker.locator.locate.return_value = (layer, .8, (1077, 532))
    assert walker.locate() == (1077.0, 532.0)
    assert walker.state_snapshot()['layer'] == upper
    walker.locator.reset_tracking.assert_not_called()


def test_elevator_entry_needs_hud_and_map_to_disappear(scene: Scene) -> None:
    """电梯点附近方向图标被遮挡时，不能把正常场景当成已进电梯。"""
    walker = scene.walker
    lower = '城郊幻境/Custom4'
    upper = '城郊幻境/05_1_0'
    walker.routes = [BagelRoute('r', '电梯', 's', points=[
        BagelRoutePoint(1086, 447, lower, BEACON),
        BagelRoutePoint(1080, 501, lower, 'elevator'),
        BagelRoutePoint(1077, 532, upper, BEACON),
    ])]
    walker._enter_point(0, 1)
    walker.player_angle = Mock(return_value=None)
    walker._hud_timer_visible = Mock(return_value=True)
    walker.locate = Mock(return_value=(1082, 494))
    scene.show(100, None)

    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '朝向暂缺，继续走向电梯'
    assert walker.elevator_phase == route_walker.ELEVATOR_PHASE_ENTER
    assert walker.cursor == 1
    scene.worker.hold_forward.assert_called_once()

    walker._hud_timer_visible.return_value = False
    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '朝向暂缺，继续走向电梯'
    assert walker.elevator_phase == route_walker.ELEVATOR_PHASE_ENTER
    assert scene.worker.hold_forward.call_count == 2

    scene.now = 112.0
    assert walker.elevator().status == '朝向暂缺，继续走向电梯'
    scene.now = 100 + route_walker.ELEVATOR_ENTRY_TIMEOUT
    walker.locate.return_value = None
    result = walker.elevator()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '小地图已消失，这电梯没有楼层选项'
    assert walker.elevator_phase == route_walker.ELEVATOR_PHASE_EXIT
    scene.worker.stop_forward.assert_called()


def test_elevator_still_outside_at_deadline_stops_walking(scene: Scene) -> None:
    scene.target('elevator')
    walker = scene.walker
    walker._enter_point(0, 0)
    walker.player_angle = Mock(return_value=None)
    walker._hud_timer_visible = Mock(return_value=True)
    scene.show(100, None)
    walker.elevator()
    scene.show(100 + route_walker.ELEVATOR_ENTRY_TIMEOUT, None)
    assert walker.elevator().is_fail
    scene.worker.stop_forward.assert_called()


@pytest.mark.parametrize('slow', [True, False])
def test_stuck_pad_never_dodges_into_interaction(scene: Scene, slow: bool) -> None:
    walker = scene.walker
    walker.ctx.controller.background_mode = True
    walker.routes = [BagelRoute('r', 'r', 's', points=[
        BagelRoutePoint(0, 0, '测试层', BEACON), BagelRoutePoint(40, 0, '测试层', BEACON),
    ])]
    walker._enter_point(0, 1)
    check = walker._check_slow_stuck if slow else walker._check_stuck
    scene.show(100, READER)
    check((30, 0), walker._current_point(), 0)
    scene.show(106, READER)
    result = check((30, 0), walker._current_point(), 0)
    assert '侧' in result.status
    scene.worker.dodge.assert_not_called()
    scene.worker.tap_interact.assert_not_called()


def test_slow_stuck_dodges_once_before_retreat(scene: Scene) -> None:
    """近点慢步被矮栏挡住时，先借前进闪避越障，再一次停滞才退回。"""
    walker = scene.walker
    previous = BagelRoutePoint(0, 0, '测试层', BEACON)
    current = BagelRoutePoint(20, 0, '测试层', BEACON)
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[previous, current])]
    walker._enter_point(0, 1)
    scene.show(100, None)

    assert walker._check_slow_stuck((10, 0), current, 0) is None
    scene.now = 105.1
    result = walker._check_slow_stuck((10, 0), current, 0)
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '慢步受阻，尝试冲刺闪避越障'
    scene.worker.dodge.assert_called_once_with()
    assert walker.last_input_frame >= 105.1

    scene.now = 110.2
    result = walker._check_slow_stuck((10, 0), current, 0)
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '慢步受阻，已在路径线上，试着往左侧移动一步'
    scene.worker.dodge.assert_called_once_with()
    scene.worker.side_step.assert_called_once_with(
        -1, route_walker.SIDE_STEP_SECONDS,
    )


@pytest.mark.parametrize('phase', ['wait_option', 'click_option', 'exit'])
def test_elevator_phase_timeout_stops_without_further_input(scene: Scene, phase: str) -> None:
    scene.target('elevator')
    walker = scene.walker
    walker.elevator_phase = phase
    walker.elevator_since = 100.
    scene.now = 100. + route_walker.ELEVATOR_PHASE_TIMEOUT
    result = walker.elevator()
    assert result.is_fail and '超时' in result.status and result.data is None
    scene.worker.release_all.assert_called_once()
    scene.worker.tap_center.assert_not_called()
    scene.worker.hold_forward.assert_not_called()
    walker.ctx.controller.click.assert_not_called()


def test_reentering_an_elevator_does_not_restart_the_whole_budget(scene: Scene) -> None:
    scene.target('elevator')
    walker = scene.walker
    walker.elevator_started_at = 100.
    scene.now = 100. + route_walker.ELEVATOR_TOTAL_TIMEOUT
    assert walker.elevator().is_fail
    scene.worker.release_all.assert_called_once()


def test_pad_turn_progress_only_resets_for_real_progress_or_changed_target(scene, monkeypatch):
    monkeypatch.setattr(route_walker, 'pad_driven', lambda ctx: True)
    scene.target('box')
    walker = scene.walker
    point = walker._current_point()
    check = walker._check_turn_progress
    assert check(point, 359, -30, True) is None
    scene.now += 7.
    assert check(point, 1, -27, True) is None
    scene.now += 7.
    assert check(point, 2, -26, True) is None
    scene.now += 1.
    result = check(point, 358, -27, True)
    assert result.is_fail and '转向 8s 无进展' in result.status
    scene.worker.submit_turn.assert_called_with(None)
    assert check(point, 25, 27, True) is None
    assert check(point, 25, 9, False) is None
    assert walker.turn_progress is None


def test_near_timeout_beacon_skips_only_within_radius(scene: Scene) -> None:
    """纯导航途径点贴近但被箱角/矮栏卡住超时，跳过它继续；远或交互点仍失败。"""
    walker = scene.walker
    before = BagelRoutePoint(0, 0, '测试层', BEACON)
    current = BagelRoutePoint(20, 0, '测试层', BEACON)
    after = BagelRoutePoint(40, 0, '测试层', BEACON)
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[before, current, after])]
    walker._enter_point(0, 1)
    walker.point_started_at = 100.0
    walker.position = (10, 0)
    scene.now = 200.0
    result = walker._check_timeout(current)
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '近点受阻，跳过当前途径点'
    assert walker.cursor == 2

    walker._enter_point(0, 1)
    walker.point_started_at = 100.0
    walker.position = (-10, 0)
    result = walker._check_timeout(current)
    assert result.is_fail and '超时' in result.status

    box = BagelRoutePoint(20, 0, '测试层', 'box')
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[before, box, after])]
    walker._enter_point(0, 1)
    walker.point_started_at = 100.0
    walker.position = (18, 0)
    result = walker._check_timeout(box)
    assert result.is_fail and '超时' in result.status


def _prepare_return_leg(scene):
    walker = scene.walker
    # 两个方向各经过一次 (0, 0)。交互目标位于短支路末端。
    points = [BagelRoutePoint(x, 0, '测试层', kind) for x, kind in (
        (0, BEACON), (-15, BEACON), (-25, 'electronic_safe'), (0, BEACON),
        (15, BEACON), (30, BEACON), (45, BEACON),
    )]
    walker.routes = [BagelRoute('test', '折返', 'spawn', points=points)]
    walker._enter_point(0, 1)
    walker._relocating_after_combat = True
    walker._position_layer = '测试层'
    walker.budget = Mock()
    walker._check_hud = Mock(return_value=None)
    walker.locate = Mock(return_value=(30, 0))
    walker._cruise = Mock(return_value=walker.round_wait('前进'))
    walker._try_pickup = Mock()
    return walker


def test_combat_return_confirms_then_reverses_without_skipping_the_safe(scene):
    walker = _prepare_return_leg(scene)
    scene.show(101., None)
    assert walker.navigate().status == '核对清场后所在路段'
    walker._cruise.assert_not_called()
    scene.show(101.2, None)
    assert walker.navigate().status == '前进'
    assert walker._cruise.call_args.args[0].x == 15
    scene.show(103., None)
    walker.locate.return_value = (14, 1)
    assert walker.navigate().status == '清场后沿途径点返回'
    scene.show(105., None)
    walker.locate.return_value = (1, 0)
    assert walker.navigate().status == '已回到原路段'
    assert walker.cursor == 1 and walker.point_started_at == 100.
    assert walker.retreat_point is None and not walker._combat_leg
    walker._try_pickup.assert_not_called()
    scene.worker.tap_interact.assert_not_called()
    scene.show(105.3, None)
    assert walker.navigate().status == '前进'
    assert walker._cruise.call_args.args[0].x == -15


@pytest.mark.parametrize('stamp,position,layer', [
    (101., (30, 0), '测试层'), (103., (30, 0), '测试层'),
    (101.2, (40, 0), '测试层'), (101.2, (30, 0), '楼上'),
])
def test_combat_return_requires_a_new_consistent_position(scene, stamp, position, layer):
    walker = _prepare_return_leg(scene)
    scene.show(101., None)
    assert walker.navigate().status == '核对清场后所在路段'
    scene.show(stamp, None)
    walker._position_layer = layer
    assert walker._check_combat_return(position) is None
    assert not walker._combat_leg and walker._return_candidate is None


@pytest.mark.parametrize('kind', ['elevator', KEYCARD_DOOR, 'lost_item'])
def test_combat_return_never_crosses_mandatory_interactions(scene, kind):
    walker = _prepare_return_leg(scene)
    points = walker.routes[0].points
    points[2] = BagelRoutePoint(-25, 0, '测试层', kind)
    assert not route_walker.combat_return_path(points, 1, '测试层', (30, 0))


def test_retreat_and_retry_share_the_original_point_deadline(scene: Scene) -> None:
    """城郊纸箱前可能往返多次，退回和重新出发都不能延长原路点的时限。"""
    walker = scene.walker
    before = BagelRoutePoint(0, 0, '测试层', BEACON)
    current = BagelRoutePoint(40, 0, '测试层', BEACON)
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[before, current])]
    scene.now = 100.
    walker._enter_point(0, 1)
    walker.position = (15, 0)
    scene.now = 129.
    assert walker._blocked('纸箱受阻').result == OperationRoundResultEnum.WAIT
    assert walker.retreat_since == 129.
    assert walker.point_started_at == 100.
    scene.now = 133.
    assert walker._retreat((0, 0)).result == OperationRoundResultEnum.WAIT
    assert walker.point_started_at == 100.
    scene.now = 144.9
    assert walker._check_timeout(current) is None
    scene.now = 145.
    result = walker._check_timeout(current)
    assert result.is_fail and '超时 45s' in result.status


def test_blocked_near_beacon_skips_but_far_still_retreats(scene: Scene) -> None:
    """侧移耗尽时贴近的纯导航点直接跳过；远离或交互点仍走退回/失败。"""
    walker = scene.walker
    before = BagelRoutePoint(0, 0, '测试层', BEACON)
    current = BagelRoutePoint(20, 0, '测试层', BEACON)
    after = BagelRoutePoint(40, 0, '测试层', BEACON)
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[before, current, after])]
    walker._enter_point(0, 1)
    walker.position = (15, 0)
    result = walker._blocked('持续受阻')
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '受阻贴近途径点，跳过当前点'
    assert walker.cursor == 2

    walker._enter_point(0, 1)
    walker.position = (-10, 0)
    result = walker._blocked('持续受阻')
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '受阻，退回上一个点'
    assert walker.retreat_point is before

    box = BagelRoutePoint(20, 0, '测试层', 'box')
    walker.routes = [BagelRoute('test', '测试路线', 'spawn', points=[before, box, after])]
    walker._enter_point(0, 1)
    walker.position = (15, 0)
    result = walker._blocked('持续受阻')
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status == '受阻，退回上一个点'
