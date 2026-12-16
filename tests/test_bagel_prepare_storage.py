"""12 月 15 日备战手柄路径。仓库返回页脚和非空背包读数均为模拟。"""
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation import bagel as nav
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from test_bagel_preset_replay import _frame
from test_bagel_unload_replay import _clear
from zzz_od.application.bagel.operation import clear_loadout
from zzz_od.application.bagel.vision.slots import SafeSlotIndices


def _screen(name):
    # 复用同一套装备的备战页，仅替换当时的焦点掩码、背包读数及操作栏。
    image = _frame('prepare1')
    with np.load(FIXTURES / 'prepare-storage-169.npz') as samples:
        region = image[194:842, 1000:1830]
        mask = np.unpackbits(samples[name + '_focus']).reshape(region.shape[:2]).astype(bool)
        region[nav.focus_mask(region) & ~mask] = 45
        region[mask] = (240, 220, 0)
        image[1000:1065, 1260:1915] = samples[name + '_footer'][:, :, ::-1]
        if name + '_bag' in samples:
            image[30:226, 190:490] = samples[name + '_bag'][:, :, ::-1]
            image[780:840, 190:500] = samples[name + '_safe'][:, :, ::-1]
            image[980:1078, 185:450] = samples[name + '_button'][:, :, ::-1]
    return image


@pytest.fixture(scope='module')
def screens():
    loader = ScreenContext()
    loader.reload()
    return loader


@pytest.fixture
def op(real_ocr, screens):
    operation = _clear()
    operation.ctx.screen_loader = screens
    operation.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    operation.ctx.ocr_service = OcrService(real_ocr)
    operation.last_screenshot_time = 10
    yield operation
    operation.ctx.controller.click.assert_not_called()


def _step(op, method):
    op.last_screenshot_time += 1
    return method()


def _warehouse():
    # 在原结算仓库中清除右下整条提示，只拼入备战的普通返回按钮。
    image = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p9-run-warehouse-169.png')), cv2.COLOR_BGR2RGB)
    image[980:1065, 1310:] = 0
    image[1000:1065, 1760:1915] = _screen('view')[1000:1065, 1760:1915]
    return image


def test_observed_empty_inventory_bypasses_storage(op):
    op.last_screenshot = _screen('prep')
    assert _step(op, op.inspect_loadout).result == R.WAIT
    assert _step(op, op.inspect_loadout).status == '背包安全箱已空'
    op.ctx.controller.btn_press.assert_not_called()


def test_prepare_to_storage_then_back_to_equipment(op, monkeypatch):
    # 原片中两个容器为空。这段模拟携带一格，保留真实按键、高亮和槽位识别。
    read = nav._words
    occupied = True

    def change_count(operation, screen, rect):
        rows = read(operation, screen, rect)
        return [word.replace('0/35', '1/35') for word in rows] if occupied else rows

    monkeypatch.setattr(nav, '_words', change_count)
    op.last_screenshot = _screen('prep')
    assert _step(op, op.inspect_loadout).result == R.WAIT
    assert _step(op, op.inspect_loadout).status == '需要清空'
    assert op.before_counts == ((1, 35), (0, 2)) and op.required_slots == 10
    buttons = op.ctx.controller.btn_press
    for index, (frame, key) in enumerate([
        ('prep', 'dpad_down'), ('tool', 'dpad_down'), ('tool3', 'dpad_right'),
        ('armed3', 'dpad_right'), ('west', 'dpad_down'), ('bottom', 'a'), ('view', 'x'),
    ]):
        op.last_screenshot = _screen(frame)
        assert _step(op, op.open_warehouse).result == R.WAIT
        assert buttons.call_count == index
        result = _step(op, op.open_warehouse)
        assert result.result == R.WAIT and buttons.call_count == index + 1, (frame, result.status)
        assert buttons.call_args == call('xbox_' + key, press_time=1.0 if key == 'x' else .12)
        assert _step(op, op.open_warehouse).result == R.WAIT
        assert buttons.call_count == index + 1
    op.last_screenshot = _warehouse()
    assert _step(op, op.open_warehouse).is_success
    transfer = Mock()
    transfer.return_value.execute.return_value = op.op_success(data={'moved': 1, 'warehouse': (27, 70)})
    monkeypatch.setattr(clear_loadout, 'BagelStoreCarried', transfer)
    op.screenshot = Mock()
    assert op.store_contents().is_success and op.moved == 1
    transfer.assert_called_once_with(op.ctx, prepare_counts=((1, 35), (0, 2)))
    occupied = False
    # 原结算仓库是 15 格背包与 1 格箱子，这里的返回流程模拟当前备战的 35 格和 2 格。
    monkeypatch.setattr(clear_loadout, 'read_carried_backpack', Mock(return_value=(0, 35)))
    monkeypatch.setattr(clear_loadout, 'inspect_safe_slots', Mock(return_value=SafeSlotIndices((), (0, 1), (2, 3, 4))))
    buttons.reset_mock()
    for frame in (None, 'view', 'bottom', 'west'):
        if frame:
            op.last_screenshot = _screen(frame)
        assert _step(op, op.return_prepare).result == R.WAIT
        result = _step(op, op.return_prepare)
        assert result.is_success == (frame == 'west'), (frame, result.status)
    assert buttons.call_args_list == [call('xbox_b', press_time=.12), call('xbox_b', press_time=.12),
                                       call('xbox_dpad_up', press_time=.12)]
    assert _step(op, op.unload_next).result == R.WAIT
    assert buttons.call_count == 3


@pytest.mark.parametrize('overlays', [('west',), ('prep', 'west'), ('bottom',)])
def test_left_and_right_highlights_do_not_move_or_open_warehouse(op, overlays):
    # 把不同采样帧的实拍框叠在左侧背包焦点上，模拟切栏时残留的高亮。
    op.last_screenshot = _screen('view')
    region = op.last_screenshot[194:842, 1000:1830]
    for name in overlays:
        region[nav.focus_mask(_screen(name)[194:842, 1000:1830])] = (240, 220, 0)
    op.before_counts = ((0, 35), (0, 2))
    op.before_states = (True,) * 10
    for _ in range(2):
        assert _step(op, op.open_warehouse).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['backpack', 'safe', 'bag_size', 'safe_size', 'warehouse', 'sale'])
def test_return_checks_inventory_again_before_pressing_b(op, monkeypatch, change):
    op.last_screenshot = _warehouse()
    op.before_counts = ((1, 15), (0, 1))
    op._stored_warehouse = (27, 70)
    assert _step(op, op.return_prepare).result == R.WAIT
    if change == 'backpack':
        monkeypatch.setattr(clear_loadout, 'read_carried_backpack', Mock(return_value=(1, 15)))
    elif change == 'safe':
        monkeypatch.setattr(clear_loadout, 'inspect_safe_slots', Mock(return_value=SafeSlotIndices((0,), (), (1, 2, 3, 4))))
    elif change == 'bag_size':
        monkeypatch.setattr(clear_loadout, 'read_carried_backpack', Mock(return_value=(0, 35)))
    elif change == 'safe_size':
        monkeypatch.setattr(clear_loadout, 'inspect_safe_slots', Mock(return_value=SafeSlotIndices((), (0, 1), (2, 3, 4))))
    elif change == 'warehouse':
        monkeypatch.setattr(nav, 'warehouse_capacity', Mock(return_value='28/70'))
    elif change == 'sale':
        monkeypatch.setattr(clear_loadout, 'warehouse_sale_state', Mock(return_value='取消出售'))
    assert _step(op, op.return_prepare).is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('reader', ['read_carried_backpack', 'inspect_safe_slots'])
def test_missing_return_read_resets_both_frames_and_warehouse_b_is_not_repeated(op, monkeypatch, reader):
    op.last_screenshot = _warehouse()
    op.before_counts = ((1, 15), (0, 1))
    op._stored_warehouse = (27, 70)
    assert _step(op, op.return_prepare).result == R.WAIT
    with monkeypatch.context() as patch:
        patch.setattr(clear_loadout, reader, Mock(return_value=None))
        assert _step(op, op.return_prepare).result == R.WAIT
    assert _step(op, op.return_prepare).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    assert _step(op, op.return_prepare).result == R.WAIT
    assert _step(op, op.return_prepare).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)


@pytest.mark.parametrize('case', ['keyboard', 'marker', 'color', 'label', 'focus', 'two', 'header', 'other_layout'])
def test_obscured_prepare_controls_never_authorize_x(op, case):
    screen = _screen('return1' if case == 'keyboard' else 'view')
    if case == 'two':
        screen[86:217, 320:432] = screen[86:217, 210:322].copy()
    elif case == 'other_layout':
        op.ctx.controller.frame_geometry = {'source': [1152, 720]}
    elif case != 'keyboard':
        screen[{'marker': np.s_[994:1006, 205:231], 'color': np.s_[1008:1041, 204:234],
                'label': np.s_[1008:1041, 260:410], 'focus': np.s_[85:217, 201:325],
                'header': np.s_[30:87, 190:490]}[case]] = 0
    assert nav.prepare_storage_focus(op, screen, {'背包数量': '0/35', '安全箱数量': '0/2'}) is None
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('case', ['stale', 'pause', 'switch', 'stopped', 'changed', 'delivery'])
def test_interruptions_on_way_to_storage(op, case):
    op.last_screenshot = _screen('view')
    op.before_counts = ((0, 35), (0, 2))
    op.before_states = (True,) * 10
    assert _step(op, op.open_warehouse).result == R.WAIT
    if case == 'stale':
        assert op.open_warehouse().result == R.WAIT
        assert _step(op, op.open_warehouse).result == R.WAIT
        op.ctx.controller.btn_press.assert_not_called()
        return
    if case == 'pause':
        op.handle_pause()
        op.handle_resume()
    elif case == 'switch':
        op.ctx.controller.background_mode = False
    elif case == 'stopped':
        op.ctx.run_context.is_context_running = False
    elif case == 'changed':
        op.before_counts = ((1, 35), (0, 2))
    elif case == 'delivery':
        op.ctx.controller.btn_press.return_value = False
    result = _step(op, op.open_warehouse)
    if result.result == R.WAIT:
        result = _step(op, op.open_warehouse)
    assert result.is_fail
    assert op.ctx.controller.btn_press.call_count == int(case == 'delivery')


@pytest.mark.parametrize('part', [np.s_[994:1008, 204:231], np.s_[1008:1040, 204:234],
                                  np.s_[1000:1065, 1760:1915], np.s_[184:267, 1040:1280]])
def test_warehouse_requires_return_and_complete_hold_control(op, part):
    screen = _warehouse()
    assert nav.prepare_warehouse_visible(op, screen)
    other = screen.copy()
    other[part] = 0
    assert not nav.prepare_warehouse_visible(op, other)
