"""贝果在 ok-zzz 后台模式下的输入改道：按键走虚拟手柄，不发键盘键、滚轮和光标点击。"""

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum

from zzz_od.application.bagel.operation import open_compendium, operation
from zzz_od.application.bagel.operation.open_compendium import BagelOpenCompendium
from zzz_od.application.bagel.operation.operation import BagelOperation
from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
from zzz_od.application.bagel.route import input_worker, route_walker
from zzz_od.application.bagel.route.input_worker import TAP_CENTER, BagelInputWorker, _Command
from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
from zzz_od.application.bagel.vision.prompt_list import PromptRow
from zzz_od.application.bagel.vision import template

from bagel_prompt_frames import ObservedFrame


def _ctx(background: bool) -> Mock:
    ctx = Mock()
    ctx.controller.background_mode = background
    ctx.game_config.background_gamepad_type = 'xbox'
    return ctx


def _keys(ctx: Mock) -> list[str]:
    """控制器实际收到的按键名。"""
    return [c.args[0] for c in ctx.controller.btn_press.call_args_list]


@pytest.fixture
def wheel(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """替换系统滚轮，避免测试向真实桌面发输入。"""
    user32 = Mock()
    monkeypatch.setattr(operation.ctypes, 'windll', Mock(user32=user32), raising=False)
    return user32.mouse_event


@pytest.mark.parametrize(('send', 'key'), [
    (operation.press_back, 'xbox_b'),
    (operation.press_pause_menu, 'xbox_start'),
    (lambda ctx: operation.select_prompt_row(ctx, True), 'xbox_dpad_down'),
    (lambda ctx: operation.select_prompt_row(ctx, False), 'xbox_dpad_up'),
], ids=['back', 'pause-menu', 'row-down', 'row-up'])
def test_background_sends_pad_buttons_only(send, key: str, wheel: Mock) -> None:
    ctx = _ctx(True)
    send(ctx)
    assert _keys(ctx) == [key]
    wheel.assert_not_called()


def test_foreground_keeps_keyboard_and_wheel(wheel: Mock) -> None:
    ctx = _ctx(False)
    operation.press_back(ctx)
    operation.press_pause_menu(ctx)
    operation.select_prompt_row(ctx, True)
    assert _keys(ctx) == ['esc', 'esc']
    wheel.assert_called_once_with(0x0800, 0, 0, -120, 0)


def test_pad_template_used_only_in_background_when_sampled(monkeypatch: pytest.MonkeyPatch) -> None:
    """手柄专用模板只在后台且已采样时生效；没有这一份就用原模板。"""
    monkeypatch.setattr(template, 'template_exists', lambda template_id: template_id == 'interact_key_f_pad')
    assert template.input_template_id(_ctx(True), 'interact_key_f') == 'interact_key_f_pad'
    assert template.input_template_id(_ctx(True), 'interact_icon') == 'interact_icon'
    assert template.input_template_id(_ctx(False), 'interact_key_f') == 'interact_key_f'


@pytest.fixture
def worker_factory(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(input_worker._TurnWorker, '_loop', lambda self: None)
    created: list[BagelInputWorker] = []

    def create(ctx: Mock) -> BagelInputWorker:
        created.append(BagelInputWorker(ctx))
        return created[-1]

    yield create
    for item in created:
        item.shutdown()


@pytest.mark.parametrize('background', [True, False])
def test_tap_center_confirms_by_pad_in_background(worker_factory, background: bool) -> None:
    """后台没有可点的光标位置，推进对话改按交互键；前台仍点屏幕中间。"""
    ctx = _ctx(background)
    worker = worker_factory(ctx)
    worker._run_instant(_Command(TAP_CENTER, duration=0.08))
    assert ctx.controller.click.called is not background
    confirms = [c for c in ctx.controller.interact.call_args_list if c.kwargs.get('press')]
    assert len(confirms) == (1 if background else 0)


def _wait(predicate, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    while not predicate():
        assert time.time() < deadline, '等待超时'
        time.sleep(0.002)


def test_background_pad_writes_never_overlap(worker_factory) -> None:
    """转向占着手柄时，前进线程的按键必须排在它后面：两次写交错会丢掉其中一次状态。"""
    active: list[str] = []
    overlaps: list[tuple[str, ...]] = []
    guard = threading.Lock()

    def pad_call(name: str, hold: float):
        def call(*_args, **_kwargs) -> None:
            with guard:
                active.append(name)
                if len(active) > 1:
                    overlaps.append(tuple(active))
            time.sleep(hold)
            with guard:
                active.remove(name)
        return call

    ctx = _ctx(True)
    ctx.controller.turn_by_angle_diff = pad_call('turn', 0.2)
    ctx.controller.move_w = pad_call('forward', 0.0)
    worker = worker_factory(ctx)
    worker._turn_enabled = True
    turning = threading.Thread(target=worker._run_turn, args=(30.0,))
    turning.start()
    _wait(lambda: 'turn' in active)
    worker.hold_forward()
    turning.join()
    _wait(lambda: worker.forward_held_seconds() is not None)
    assert overlaps == []


def test_shell_interrupt_cancels_queued_actions_and_requires_new_route_input(worker_factory, walker_factory):
    from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus
    walker, _ = walker_factory(True)
    guard = GamepadFocus(lambda: None)
    ctx = walker.ctx
    ctx.controller.btn_controller.focus_guard = guard
    walker.input_worker = worker = worker_factory(ctx)
    worker.hold_forward()
    _wait(lambda: worker.forward_held_seconds() is not None)
    old = _Command(input_worker.DODGE, epoch=worker._action_epoch)
    guard.interrupt()
    worker._run_instant(old)
    ctx.controller.dodge.assert_not_called()
    walker._gamepad_clock = None
    walker._gamepad_waiting = False
    walker._current_node = None
    walker._report_round_progress = Mock()
    assert walker._wait_for_gamepad()
    assert not worker.input_interrupted and worker.forward_held_seconds() is None
    guard._until = 0
    guard._blocked = False
    worker._run_instant(old)
    ctx.controller.dodge.assert_not_called()
    assert worker.hold_forward()
    _wait(lambda: worker.forward_held_seconds() is not None)
    assert sum(c.kwargs.get('press', False) for c in ctx.controller.move_w.call_args_list) == 2
    guard.close()


def test_refused_movements_do_not_count_as_held_or_retry(worker_factory):
    ctx = _ctx(True)
    ctx.controller.move_w.return_value = False
    ctx.controller.move_s.return_value = False
    worker = worker_factory(ctx)
    worker.hold_forward()
    worker.hold_backward()
    _wait(lambda: ctx.controller.move_w.called and ctx.controller.move_s.called)
    _wait(lambda: worker.movement_idle)
    assert not worker._forward_down and not worker._backward_down
    assert worker.forward_held_seconds() is None
    assert ctx.controller.move_w.call_count == ctx.controller.move_s.call_count == 1


@pytest.fixture
def walker_factory(monkeypatch: pytest.MonkeyPatch):
    def create(background: bool) -> tuple[BagelRouteWalker, Mock]:
        ctx = _ctx(background)
        ctx.controller.game_config.turn_dx = 1.0
        ctx.controller.game_win.get_hwnd.return_value = 5
        worker = Mock(spec_set=BagelInputWorker)
        monkeypatch.setattr(route_walker, 'BagelInputWorker', Mock(return_value=worker))
        monkeypatch.setattr(route_walker, 'BagelRouteStore', Mock())
        monkeypatch.setattr(route_walker, 'load_map_locators', Mock(return_value=[Mock()]))
        return BagelRouteWalker(ctx), worker

    return create


@pytest.mark.parametrize('background', [True, False])
def test_other_foreground_window_stops_only_keyboard_runs(
    walker_factory, monkeypatch: pytest.MonkeyPatch, background: bool,
) -> None:
    """用户切到别的窗口：前台键鼠必须停，后台手柄不受影响。"""
    monkeypatch.setattr(route_walker, 'is_foreground', lambda hwnd: False)
    walker, _ = walker_factory(background)
    assert walker._game_in_foreground() is background


@pytest.mark.parametrize(('background', 'prompt', 'dodges'), [
    (True, True, 0),
    (True, False, 1),
    (False, True, 1),
], ids=['pad-prompt', 'pad-clear', 'keyboard-prompt'])
def test_sprint_dodge_skipped_while_pad_prompt_highlighted(
    walker_factory, background: bool, prompt: bool, dodges: int,
) -> None:
    """手柄上闪避和交互同键：有高亮提示时点闪避会变成交互。"""
    walker, worker = walker_factory(background)
    worker.forward_held_seconds.return_value = 10.0
    walker.last_screenshot_time = 1.0
    walker.prompt_frame = ObservedFrame(1.0, PromptRow(555, 'pickup', '纳米纤维×4') if prompt else None)
    walker._dodge_tap()
    assert worker.dodge.call_count == dodges


def test_background_backpack_opens_with_long_press_view(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-11-27 手动 probe 实证：手柄模式开局内背包 = 长按 View（⧉）0.8 秒。
    按键走虚拟手柄 back 键，不发键盘 B。"""
    ctx = _ctx(True)
    op = BagelOrganizeBackpack(ctx)
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(operation, 'bagel_result', lambda *_: None)
    monkeypatch.setattr(op, '_has', lambda *_: False)
    monkeypatch.setattr(op, 'in_run_hud', lambda: True)
    monkeypatch.setattr(op, '_backpack_open', lambda: False)
    result = op.open_backpack()
    assert result.result == OperationRoundResultEnum.WAIT
    calls = ctx.controller.btn_press.call_args_list
    assert len(calls) == 1
    key, = calls[0].args[:1]
    assert key in ('xbox_back', 'ds4_share')
    assert calls[0].kwargs.get('press_time') == 0.8 or (len(calls[0].args) > 1 and calls[0].args[1] == 0.8)


def test_background_pad_uses_measured_turn_and_step_tuning() -> None:
    """后台手柄的最小转角和步长比键鼠粗，死区与碎步时长按实测另取；前台仍是上游值。"""
    from zzz_od.application.bagel.route.tuning import BACKGROUND, FOREGROUND, tuning_for
    assert tuning_for(_ctx(True)) is BACKGROUND and tuning_for(_ctx(False)) is FOREGROUND
    assert (FOREGROUND.turn_deadband, FOREGROUND.turn_deadband_fast, FOREGROUND.small_step_press) == (5.0, 2.0, 0.10)
    assert BACKGROUND.turn_deadband_fast > 3.1 and BACKGROUND.small_step_press < FOREGROUND.small_step_press


def test_background_compendium_uses_pad_navigation(monkeypatch: pytest.MonkeyPatch) -> None:
    """后台切页签和选卡片交给宿主的手柄导航，不发窗口点击和拖拽；确认后只等主页面。"""
    import src.navigation.menus as menus
    ctx = _ctx(True)
    op = BagelOpenCompendium(ctx)
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(BagelOperation, '_after_round_wait', Mock(), raising=False)
    monkeypatch.setattr(open_compendium, 'gt', lambda text, *_: text)
    at_combat = [False]
    monkeypatch.setattr(op, '_at_combat_tab', lambda: at_combat[0])
    monkeypatch.setattr(op, '_in_compendium', lambda: True)
    monkeypatch.setattr(op, '_at_bagel_hub', lambda: False)
    tab = Mock(side_effect=lambda o, screen, target: o.round_wait('手柄切换页签'))
    monkeypatch.setattr(menus, 'compendium_tab', tab)
    assert op.open_combat().result == OperationRoundResultEnum.WAIT
    assert tab.call_args.args[2] == '快捷手册-作战'

    at_combat[0] = True
    seen: list[bool] = []

    def card(o, screen, is_target, label):
        seen.extend([is_target('迷宫诡域：古怪试炼'), is_target('迷失之地')])
        return o.round_success('手柄前往')

    monkeypatch.setattr(menus, 'compendium_card', card)
    op.node_clicked = False
    assert op.open_bagel().result == OperationRoundResultEnum.WAIT
    assert seen == [True, False]
    assert op.node_clicked is True
    ctx.controller.click.assert_not_called()
    ctx.controller.drag_to.assert_not_called()


def test_background_confirms_observed_bagel_title_and_waits_for_hub(monkeypatch):
    ctx = _ctx(True)
    op = BagelOpenCompendium(ctx)
    path = Path(__file__).parent / 'fixtures/bagel/handbook-bagel-focus.png'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    ocr = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))['result']['ocr']
    rows = [SimpleNamespace(data=row['text'], center=Rect(x, y, x + w, y + h).center)
            for row in ocr for x, y, w, h in [row['rect']]]
    ctx.ocr_service.get_ocr_result_list.side_effect = lambda image, rect: [
        row for row in rows if rect.x1 <= row.center.x < rect.x2 and rect.y1 <= row.center.y < rect.y2
    ]
    monkeypatch.setattr(op, '_at_combat_tab', lambda: True)
    monkeypatch.setattr(op, '_at_bagel_hub', lambda: False)
    monkeypatch.setattr(op, '_after_round_wait', Mock())
    assert op.open_bagel().result == OperationRoundResultEnum.WAIT
    assert op.open_bagel().result == OperationRoundResultEnum.WAIT
    assert _keys(ctx) == ['xbox_a']
