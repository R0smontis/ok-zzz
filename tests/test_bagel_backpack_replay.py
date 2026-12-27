"""手柄局内背包和键鼠搜查左栏。NPZ 仅含原片普通背包、固定栏和面板标题。"""
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext

from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from test_bagel_entry_navigation import FIXTURES, _ocr_rows, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation import organize_backpack as organizer
from zzz_od.application.bagel.vision import pad_transfer


@pytest.fixture
def op(real_ocr):
    ctx = Mock()
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.game_config.background_gamepad_type = 'xbox'
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.controller.background_mode = True
    ctx.run_context.is_context_running = True
    operation = organizer.BagelOrganizeBackpack(ctx)
    operation._after_round_wait = Mock()
    operation.last_screenshot_time = 10.
    return operation


def _load(op, frame):
    a = frame.startswith('A')
    w = 1280 if a else 1152
    screen = np.zeros((720, w, 3), np.uint8)
    with np.load(FIXTURES / 'backpack-limits.npz') as frames:
        left = frames[frame + 'left']
        x = 126 if a else 110
        screen[650 - len(left):650, x:x + left.shape[1]] = left
        label = frames[frame + 'label']
        x = 861 if a else 772
        screen[82:140, x:x + label.shape[1]] = label
    op.in_search_panel = True
    op.ctx.controller.frame_geometry = FrameGeometry(w, 720).snapshot()
    op.last_screenshot = normalize_bgr(screen)


@pytest.mark.parametrize('frame, count, capacity, x, rows', [
    ('A4590', 7, 50, 259, (559, 681)),
    ('B12690', 6, 35, 252, (514, 624, 733)),
    ('B53010', 13, 35, 252, (273, 382, 490, 600, 709)),
])
def test_large_inventory_after_scroll(op, frame, count, capacity, x, rows):
    _load(op, frame)
    assert op.open_backpack().is_success
    assert op._find_header()[1:] == (count, capacity)
    assert op.locate_grid().is_success
    assert len(op._centers) == len(rows) * 5
    for center, expected in zip(op._centers[::5], rows):
        assert center.x == x and abs(center.y - expected) <= 2
    assert [m.index for m in op._backpack_marks()] == list(range(count))
    op.ctx.controller.scroll.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('changed', [True, False])
def test_pick_all_switches_from_container_to_backpack_only_once(op, monkeypatch, changed):
    _load(op, 'A4590')
    assert op.open_backpack().is_success
    results = tuple(organizer.Point(1353 + i * 100, 245) for i in range(5))
    monkeypatch.setattr(organizer, 'locate_result_centers', lambda *_: results)
    left = False
    monkeypatch.setattr(organizer, 'grid_focus_index',
                        lambda _, centers, rows: 0 if (centers is results) != left else None)
    assert op.locate_grid().result.name == 'WAIT'
    assert op.locate_grid().result.name == 'WAIT'
    op.last_screenshot_time += 1
    left = changed
    result = op.locate_grid()
    assert result.is_success if changed else result.is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_ls_left', press_time=.12)


def test_open_and_close_backpack_on_pad_frames(op, monkeypatch):
    clock = [10.]
    monkeypatch.setattr(organizer.time, 'monotonic', lambda: clock[0])
    hud = normalize_bgr(cv2.imread(str(FIXTURES / 'p18-backpack-open.png')))
    panel = normalize_bgr(cv2.imread(str(FIXTURES / 'p16-btn-focus-backpack.png')))
    op.last_screenshot = hud
    assert op.open_backpack().status == '已长按 View 打开背包'
    clock[0] += 4
    assert op.open_backpack().result.name == 'WAIT'
    op.last_screenshot = panel
    op.last_screenshot_time += 1
    assert op.open_backpack().is_success
    assert op.locate_grid().is_success
    assert len(op._centers) == 15 and op._backpack_marks()[0].index == 0
    assert op.close_backpack().status == '关闭背包页'
    clock[0] += 2
    assert op.close_backpack().result.name == 'WAIT'
    op.last_screenshot_time += 1
    op.last_screenshot = hud
    assert op.close_backpack().is_success
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_back', press_time=.8), call('xbox_b', press_time=.12),
    ]


def test_pad_exposes_three_rows_before_full_safe_swap(op, monkeypatch):
    # 15 格背包：在半遮挡的末排上移动会改变整个左栏的 y 坐标。
    op.last_screenshot = normalize_bgr(cv2.imread(str(FIXTURES / 'p16-btn-focus-backpack.png')))
    assert op.open_backpack().is_success
    original = organizer._backpack_centers
    monkeypatch.setattr(organizer, '_backpack_centers', lambda *args: original(*args)[:10])
    monkeypatch.setattr(organizer, 'grid_focus_index', lambda *_: 0)
    monkeypatch.setattr(organizer, 'inspect_safe_slots', lambda _: Mock(empty=(), occupied=(0, 1)))
    assert op.locate_grid().status == '等待背包滚动后重新定位'
    assert op.locate_grid().result.name == 'WAIT'
    op.last_screenshot_time += 1
    monkeypatch.setattr(organizer, '_backpack_centers', original)
    assert op.locate_grid().is_success and len(op._centers) == 15
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)


@pytest.mark.parametrize('frame, y', [('B1365', 80), ('B3270', 112)])
def test_25_slot_title_in_preparation_or_warehouse_cannot_open_inventory(op, frame, y):
    # 这两帧只验证容量读数。仅有标题时不能推断已进入局内背包。
    screen = np.zeros((720, 1152, 3), np.uint8)
    with np.load(FIXTURES / 'backpack-limits.npz') as frames:
        screen[y - 28:y + 24, 110:330] = frames[frame + 'header']
    op.last_screenshot = normalize_bgr(screen)
    op.ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    assert op._find_header()[1:] == (0, 25)
    assert not op._backpack_open()
    assert op.locate_grid().result.name == 'WAIT'
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.scroll.assert_not_called()


def test_pad_tab_fallback_requires_all_three_labels(op, monkeypatch):
    panel = normalize_bgr(cv2.imread(str(FIXTURES / 'p16-btn-focus-backpack.png')))
    monkeypatch.setattr(op, '_has', lambda name: name == '搜查安全箱')
    op.last_screenshot = panel
    assert op._backpack_open()
    op.last_screenshot = panel.copy()
    op.last_screenshot[25:80, 420:510] = 0
    assert not op._backpack_open()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('hide', ['first_row', 'title', 'part_of_first_row'])
def test_incomplete_pad_frame_cannot_trigger_scrolling(op, hide):
    _load(op, 'B12690')
    screen = op.last_screenshot
    if hide == 'title':
        screen[415:463, 200:500] = 0
    else:
        screen[466:570, 200:720 if hide == 'first_row' else 500] = 0
    assert op.locate_grid().result.name == 'WAIT'
    assert not op._centers
    op.ctx.controller.scroll.assert_not_called()


def test_pad_only_uses_visible_rows_and_rechecks_position(op, monkeypatch):
    _load(op, 'B12690')
    y, _, capacity = op._find_header()
    monkeypatch.setattr(op, '_find_header', lambda screen=None: (y, 35, capacity))
    assert op.locate_grid().is_success and len(op._centers) == 15
    assert op.store_next().result.name == 'WAIT'
    y += 108
    op.last_screenshot_time += 1
    assert op.store_next().status == '背包格位置变化'
    op.ctx.controller.scroll.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('change', ['rotation', 'name', 'price', 'safe', 'missing', 'unidentified'])
def test_moving_icon_needs_matching_details_before_confirm(op, monkeypatch, change):
    from onedragon.base.geometry.point import Point
    from zzz_od.application.bagel.vision.slots import SafeSlotIndices
    crops = cv2.imread(str(FIXTURES / 'document-rotation.png'))[:, :, ::-1]
    first, next_frame = [np.zeros((1080, 1920, 3), np.uint8) for _ in range(2)]
    first[430:550, 209:309] = crops[:, :100]
    next_frame[430:550, 209:309] = crops[:, 100:]
    op._centers = (Point(259, 490),)
    assert organizer.slot_appearance_changed(first, next_frame, op._centers[0])
    if change == 'missing':
        next_frame[:] = 0
    op._pending_before = first
    op._pending_item_name = None if change == 'unidentified' else '机密资料'
    op._pending_item_value = 100000
    op._pending_safe = SafeSlotIndices((), (0,), (1, 2, 3, 4))
    op.ctx.controller.screenshot.return_value = (11., next_frame)
    monkeypatch.setattr(organizer, 'read_item_name', lambda *_: '其他' if change == 'name' else '机密资料')
    monkeypatch.setattr(organizer, 'read_item_worth', lambda *_: Mock(total=300 if change == 'price' else 100000))
    monkeypatch.setattr(organizer, 'inspect_safe_slots', lambda *_: None if change == 'safe' else op._pending_safe)

    def navigate(ctx, *args, screenshot, on_before_confirm, press, **kwargs):
        frame = screenshot()
        return frame is not None and on_before_confirm(frame) and press('a'), 0

    monkeypatch.setattr(pad_transfer, 'pad_store_to_safe', navigate)
    assert op._pad_store(0) is (change == 'rotation')
    assert op.ctx.controller.btn_press.call_count == int(change == 'rotation')


@pytest.mark.parametrize('fresh', [True, False])
def test_pad_waits_for_fresh_initial_frame_only(op, monkeypatch, fresh):
    _load(op, 'B12690')
    assert op.locate_grid().is_success
    op._pending_before = op.last_screenshot
    op._transfer_time = op.last_screenshot_time
    op.ctx.controller.screenshot.side_effect = [
        (stamp, op.last_screenshot) for stamp in (10., 10., 11. if fresh else 10., 10.)
    ]
    monkeypatch.setattr(organizer.time, 'sleep', lambda _: None)

    def navigate(ctx, *args, screenshot, press, **kwargs):
        return screenshot() is not None and press('r_thumb'), 0

    monkeypatch.setattr(pad_transfer, 'pad_store_to_safe', navigate)
    assert op._pad_store(0) is fresh
    assert op.ctx.controller.btn_press.call_count == int(fresh)


@pytest.mark.parametrize('case', ['valid', 'scroll', 'source_changed', 'obscured', 'repeated', 'mode_switch'])
def test_pad_rechecks_source_during_navigation(op, monkeypatch, case):
    _load(op, 'B12690')
    assert op.locate_grid().is_success
    source = op.last_screenshot.copy()
    op._pending_before = source
    next_frame = source.copy()
    if case == 'source_changed':
        next_frame[475:550, 215:290] = 0
    if case == 'scroll':
        next_frame = np.roll(source, -109, axis=0)
    if case == 'obscured':
        next_frame[466:570, 320:720] = 0
    op.ctx.controller.screenshot.side_effect = [(11., source), (11. if case == 'repeated' else 12., next_frame)]

    def navigate(ctx, *args, screenshot, press, **kwargs):
        assert screenshot() is not None and press('r_thumb')
        if case == 'mode_switch':
            ctx.controller.background_mode = False
        return screenshot() is not None and press('a'), 0

    monkeypatch.setattr(pad_transfer, 'pad_store_to_safe', navigate)
    assert op._pad_store(0) == (case == 'valid')
    if case == 'valid':
        assert op._transfer_time == 12.
    assert op.ctx.controller.btn_press.call_count == (2 if case == 'valid' else 1)
    op.ctx.controller.drag_to.assert_not_called()


@pytest.mark.parametrize('labels', [
    ['背包（2/35）', '背包（0/15）'], ['活动背包(2/5)'], ['背包(36/35)'], ['背包(1/500)'],
])
def test_invalid_inventory_title(op, labels):
    op.ctx.ocr_service = Mock()
    op.ctx.ocr_service.get_ocr_result_list.return_value = _ocr_rows(*[(s, 295, 420) for s in labels])
    assert op._find_header() is None
