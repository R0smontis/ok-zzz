"""录像 A、B 的右侧格子裁剪，以及历史手柄实帧的离线转存回放。"""

from pathlib import Path
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from src.runtime.frame_geometry import normalize_bgr
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation import store
from zzz_od.application.bagel.operation.store import BagelStoreSafe
from zzz_od.application.bagel.vision import pad_transfer, slots
from zzz_od.application.bagel.vision.search_panel import SearchPanelGuard
from zzz_od.application.bagel.vision.search_progress import BagelSearchProgress


def _grid(second, source='b'):
    native = np.zeros((720, 1280 if source == 'a' else 1152, 3), np.uint8)
    with np.load(Path(__file__).parent / f'fixtures/bagel/grid-{source}.npz') as samples:
        if source == 'a':
            native[110:299, 857:1216] = samples[str(second)]
        else:
            native[111:299, 770:1096] = samples[str(second)]
    return normalize_bgr(native)


@pytest.mark.parametrize('second,items', [(270, 4), (417, 0), (609, 5)])
def test_two_rows_with_compressed_borders(second, items):
    screen = _grid(second)
    centers = slots.locate_result_centers(screen, 2)
    assert [point.tuple() for point in centers] == [
        (x, y) for y in (232, 340) for x in (1345, 1446, 1547, 1648, 1749)
    ]
    assert slots.result_slot_states(screen, centers) == [slots.SLOT_ITEM] * items + [slots.SLOT_EMPTY] * (10 - items)
    assert slots.locate_result_centers(screen, 1) is None
    # 同列内外两层边缘不能计成两列。
    screen[285:397, 1495:1820] = 0
    assert slots.locate_result_centers(screen, 2) is None


@pytest.mark.parametrize('second', [972, 1239, 1740, 1761])
def test_partial_flash_or_sliding_panel_resets_observation(second):
    panel = SearchPanelGuard()
    stable = _grid(270)
    assert not panel.observe(stable, 1)
    assert panel.result_centers is not None
    assert not panel.observe(_grid(second), 2)
    assert panel.result_centers is None
    assert not panel.observe(stable, 3)
    assert not panel.observe(stable, 3)
    assert panel.observe(stable, 4)


@pytest.mark.parametrize('second,rows,items,loading', [
    (1302, 1, 2, 2), (1308, 1, 0, 0), (267, 2, 1, 4),
])
def test_wide_grid_recovers_faint_edges(second, rows, items, loading):
    screen = _grid(second, 'a')
    centers = slots.locate_result_centers(screen, rows)
    assert [point.tuple() for point in centers] == [
        (x, y) for y in (245, 366)[:rows] for x in (1353, 1453, 1554, 1655, 1756)
    ]
    assert slots.result_slot_states(screen, centers) == (
        [slots.SLOT_ITEM] * items + [slots.SLOT_LOADING] * loading + [slots.SLOT_EMPTY] * (5 * rows - items - loading)
    )
    assert slots.locate_result_centers(screen, 3 - rows) is None
    # 只剩两列时不能由前一排或相同坐标推断整排。
    screen[310 if rows == 2 else 183:425, 1500:1820] = 0
    assert slots.locate_result_centers(screen, rows) is None


def test_wide_grid_with_full_contours_cannot_be_read_as_one_row():
    screen = _grid(216, 'a')
    assert len(slots.locate_result_centers(screen, 2)) == 10
    assert slots.locate_result_centers(screen, 1) is None


@pytest.mark.parametrize('second', [207, 324, 1671])
def test_wide_grid_waits_for_flash_motion_or_notice(second):
    screen = _grid(second, 'a')
    assert slots.locate_result_centers(screen, 1) is None
    assert slots.locate_result_centers(screen, 2) is None


_INVALID_TIMES = (None, False, True, 0, -1, '3', float('nan'), float('inf'), -float('inf'))


@pytest.mark.parametrize('stamp', _INVALID_TIMES)
def test_invalid_time_cannot_seed_panel_or_progress(stamp):
    panel = SearchPanelGuard()
    progress = BagelSearchProgress()
    screen = _grid(417)
    assert not panel.observe(screen, stamp)
    assert panel.result_centers is None
    progress.observe([slots.SLOT_LOADING], stamp, 1)
    assert progress.frame_time is None and not progress.required
    assert not panel.observe(screen, 1)
    progress.observe([slots.SLOT_EMPTY], 1, 2)
    assert not progress.registered
    assert panel.observe(screen, 2)
    progress.observe([slots.SLOT_EMPTY], 2, 3)
    assert progress.registered and not progress.pending


def test_other_type_badge_confirms_without_stalling_collection_progress():
    """角标未识别按「其他」处理时仍须确认，不能永久待确认拖到 10 秒无进展。"""
    from onedragon.base.geometry.point import Point
    from zzz_od.application.bagel.vision.item_vision import BagelSlotMark, ITEM_TYPE_OTHER
    progress = BagelSearchProgress()
    progress.observe([slots.SLOT_ITEM], 1, 1)
    progress.observe([slots.SLOT_ITEM], 2, 2)
    mark = BagelSlotMark(0, Point(100, 100), 'S', ITEM_TYPE_OTHER)
    assert progress.ready_items([mark], 2) == []
    progress.observe([slots.SLOT_ITEM], 3, 3)
    assert progress.ready_items([mark], 3) == []
    progress.observe([slots.SLOT_ITEM], 3.5, 3.5)
    assert progress.ready_items([mark], 3.5) == [mark]
    assert not progress.pending
    assert progress.last_progress_time == 3.5


def test_drag_recheck_accepts_other_type_after_fix(monkeypatch):
    """已确认的「其他」结果格不能卡在有效角标复核，仍走原来的选择与跳过逻辑。"""
    from zzz_od.application.bagel.vision.item_vision import ITEM_TYPE_OTHER
    op = _store()
    op.last_screenshot = _grid(270)
    op.ITEM_READY_DELAY = 0
    op._result_centers = slots.locate_result_centers(op.last_screenshot, 2)
    op.last_screenshot_time = 2
    monkeypatch.setattr(op, 'screenshot', lambda: setattr(op, 'last_screenshot_time', 3))
    op._check_search_panel = Mock(return_value=None)
    monkeypatch.setattr(store, 'identify_type', lambda *_: ITEM_TYPE_OTHER)
    assert op._recheck_source(0, ITEM_TYPE_OTHER) is None


@pytest.mark.parametrize('stamp', (*_INVALID_TIMES, 1, 2))
def test_old_or_invalid_frame_is_ignored_without_losing_observations(stamp):
    panel = SearchPanelGuard()
    progress = BagelSearchProgress()
    screen = _grid(417)
    assert not panel.observe(screen, 2)
    progress.observe([slots.SLOT_EMPTY], 2, 1)
    assert not panel.observe(_grid(972), stamp)
    progress.observe([slots.SLOT_LOADING], stamp, 2)
    assert progress.frame_time == 2 and not progress.registered and not progress.required
    assert panel.observe(screen, 3)


def test_reset_retains_timestamp_of_last_observed_frame_even_if_obscured():
    panel = SearchPanelGuard()
    screen = _grid(417)
    assert not panel.observe(screen, 2)
    panel.reset()
    assert not panel.observe(screen, 2) and panel.result_centers is None
    assert not panel.observe(screen, 3)
    assert not panel.observe(_grid(972), 5)
    for stamp in (3, 4, 5):
        assert not panel.observe(screen, stamp) and panel.result_centers is None
    assert not panel.observe(screen, 6)
    assert panel.observe(screen, 7)


def _store():
    op = BagelStoreSafe(Mock())
    op.last_screenshot = _grid(417)
    op._after_round_wait = Mock()
    op.result_fail_status = Mock(return_value=None)
    op._check_collection_deadline = Mock(return_value=None)
    op._has = Mock(side_effect=lambda key: key in ('搜查容器标题', '搜查安全箱', '全部拾取_双行'))
    return op


def test_ambiguous_buttons_discard_panel_and_require_two_fresh_frames():
    op = _store()
    op.last_screenshot_time = 2
    assert op._check_search_panel() is not None
    valid = op._has
    op._has = Mock(return_value=True)
    op.last_screenshot_time = 4
    assert op._result_rows() is None and not op._search_ready()
    assert op._check_search_panel() is not None
    assert op._panel_guard.result_centers is None
    op._has = valid
    for stamp in (3, 4, None, float('inf')):
        op.last_screenshot_time = stamp
        assert op._check_search_panel() is not None
        assert op._panel_guard.result_centers is None
    assert op._search_progress.frame_time == 2
    op.last_screenshot_time = 5
    assert op._check_search_panel() is not None
    op.last_screenshot_time = 6
    assert op._check_search_panel() is None
    assert op._search_progress.frame_time == 6
    op.ctx.controller.drag_to.assert_not_called()


def test_collection_finishes_only_from_next_observed_frame():
    op = _store()
    op._record_safe_items = Mock()
    op.last_screenshot_time = 1
    assert not op._observe_panel()
    op.last_screenshot_time = 2
    assert op._observe_panel()
    assert not op._finish_collection(op.STATUS_EMPTY).is_success
    for stamp in (*_INVALID_TIMES, 1, 2, 3):
        op.last_screenshot_time = stamp
        assert not op._finish_collection(op.STATUS_EMPTY).is_success
    op._record_safe_items.assert_not_called()
    assert op._observe_panel()
    assert op._finish_collection(op.STATUS_EMPTY).is_success
    op._record_safe_items.assert_called_once()


@pytest.mark.parametrize('stamp', (*_INVALID_TIMES, 1, 2))
def test_drag_recheck_waits_on_invalid_or_old_frame(stamp, monkeypatch):
    op = _store()
    op.ITEM_READY_DELAY = 0
    op._result_centers = slots.locate_result_centers(op.last_screenshot, 2)
    op.last_screenshot_time = 2
    monkeypatch.setattr(op, 'screenshot', lambda: setattr(op, 'last_screenshot_time', stamp))
    op._check_search_panel = Mock()
    assert not op._recheck_source(0, '贵重物品').is_success
    op._check_search_panel.assert_not_called()


@pytest.mark.parametrize('bad', [None, np.zeros((720, 1280, 3), np.uint8)])
def test_missing_frame_resets_panel_before_ocr_and_cannot_be_replayed(bad):
    op = _store()
    frame = op.last_screenshot
    op.last_screenshot_time = 1
    assert op._check_search_panel() is not None
    op.result_fail_status.reset_mock()
    op.last_screenshot = bad
    op.last_screenshot_time = 2
    assert op._check_search_panel() is not None
    op.last_screenshot = frame
    assert op._check_search_panel() is not None
    op.result_fail_status.assert_not_called()
    op.last_screenshot_time = 3
    assert op._check_search_panel() is not None
    op.last_screenshot_time = 4
    assert op._check_search_panel() is None


@pytest.mark.parametrize('change', ['pause', 'stop', 'mode'])
@pytest.mark.parametrize('pad', [True, False])
def test_interruption_after_panel_ocr_never_dispatches_drag(change, pad):
    op = _store()
    op.ctx.controller.background_mode = pad
    op.ctx.run_context.is_context_running = True
    op._pad_store_to_safe = Mock(return_value=True)
    op.last_screenshot_time = 1
    assert op._check_search_panel() is not None
    op.last_screenshot_time = 2
    assert op._check_search_panel() is None
    if change == 'pause':
        op.handle_pause()
        op.handle_resume()
    elif change == 'stop':
        op.ctx.run_context.is_context_running = False
    else:
        op.ctx.controller.background_mode = not pad
    assert not op._drag_item(op.result_centers[0], slots.SAFE_SLOT_CENTERS[0])
    op.ctx.controller.drag_to.assert_not_called()
    op._pad_store_to_safe.assert_not_called()
    if change == 'mode':
        op.last_screenshot_time = 3
        assert op._check_search_panel().is_fail
    if change == 'pause':
        op.last_screenshot_time = 3
        assert op._check_search_panel() is not None
        op.last_screenshot_time = 4
        assert op._check_search_panel() is None


def _probe(name):
    return cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.png')), cv2.COLOR_BGR2RGB)


def test_pause_before_dispatch_rechecks_item_instead_of_recording_a_miss():
    op = _store()
    op.ctx.controller.background_mode = True
    op.ctx.run_context.is_context_running = True
    op.ITEM_READY_DELAY = 0
    op.last_screenshot = _probe('p15-btn-focus-container')
    op.ctx.controller.screenshot.side_effect = [(4, op.last_screenshot), (8, op.last_screenshot)]

    def navigate(source):
        if op.last_screenshot_time == 4:
            op.handle_pause()
            op.handle_resume()
            return False
        return True

    op._pad_store_to_safe = Mock(side_effect=navigate)
    for stamp in (1, 2, 3):
        op.last_screenshot_time = stamp
        assert not op.store_next().is_success
    op._pad_store_to_safe.assert_called_once()
    assert op._pending_before is None and not op._unstorable and not op._search_progress.handled
    assert op.moved == op._consecutive_failures == 0
    for stamp in (4, 5, 6):
        op.last_screenshot_time = stamp
        assert not op.store_next().is_success
    op._pad_store_to_safe.assert_called_once()
    op.last_screenshot_time = 7
    assert op.store_next().is_success
    assert op._pad_store_to_safe.call_count == 2 and op._pending_source_index == 0
    op.ctx.controller.drag_to.assert_not_called()


@pytest.fixture
def pad_store(monkeypatch):
    op = _store()
    op.ctx.controller.background_mode = True
    op.ctx.run_context.is_context_running = True
    op.last_screenshot = _probe('p14-store-detail-live')
    op.last_screenshot_time = 1
    assert op._check_search_panel() is not None
    op.last_screenshot_time = 2
    assert op._check_search_panel() is None
    op._pending_before = op.last_screenshot.copy()
    op._pending_source_index = 0
    op._pending_source = op.result_centers[0]
    op._pending_destination = slots.SAFE_SLOT_CENTERS[0]
    op._pending_kind = store.ACTION_FILL
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    monkeypatch.setattr(store.gamepad, 'press', Mock(return_value=True))
    return op


@pytest.mark.parametrize('stamp', [*_INVALID_TIMES, 1, 2, 3])
def test_pad_button_navigation_rejects_invalid_and_old_frames(pad_store, stamp):
    op = pad_store
    op.ctx.controller.screenshot.side_effect = [
        (3, op.last_screenshot), (stamp, _probe('p15-btn-focus-container')),
    ]
    assert not op._pad_store_to_safe(op._pending_source)
    store.gamepad.press.assert_called_once_with(op.ctx, 'r_thumb')
    op.ctx.controller.drag_to.assert_not_called()


@pytest.mark.parametrize('change', ['mode', 'missing', 'single', 'shift', 'empty', 'quality', 'type'])
def test_pad_focus_rechecks_layout_and_item_before_pressing(pad_store, change):
    op = pad_store
    replacements = {'missing': None, 'single': _grid(1302, 'a'), 'shift': _grid(270),
                    'empty': _probe('p17-safebox-toast'), 'quality': _probe('p13-search-panel-live'),
                    'type': _probe('p22-esafe-nonequippable-btnfocus')}

    def capture():
        if change == 'mode':
            op.ctx.controller.background_mode = False
            return 3, op.last_screenshot
        return 3, replacements[change]

    op.ctx.controller.screenshot.side_effect = capture
    assert not op._pad_store_to_safe(op._pending_source)
    store.gamepad.press.assert_not_called()
    op.ctx.controller.drag_to.assert_not_called()
    assert not op._panel_guard.is_new(3)


def test_pad_confirmation_uses_only_frames_newer_than_button_navigation(pad_store, real_ocr):
    # 各次实拍的第一格都是 B 级战术棱镜，按键顺序由测试重放，并非同一段连续录像。
    op = pad_store
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.ctx.controller.screenshot.side_effect = [
        (3, op.last_screenshot), (4, _probe('p15-btn-focus-container')), (5, _probe('p19-confirm-frame')),
    ]
    assert op._drag_item(op._pending_source, op._pending_destination, kind=store.ACTION_FILL)
    assert store.gamepad.press.call_args_list == [
        call(op.ctx, 'r_thumb'), call(op.ctx, 'dpad_down'), call(op.ctx, 'a'),
    ]
    op.last_screenshot = _probe('p17-safebox-toast')
    for stamp in (3, 4, 5, 6):
        op.last_screenshot_time = stamp
        assert not op.confirm_transfer().is_success
        assert op.moved == 0
    op.last_screenshot_time = 7
    assert op.confirm_transfer().is_success
    assert op.moved == 1 and op._pending_before is None
    assert store.gamepad.press.call_count == 3
    op.ctx.controller.drag_to.assert_not_called()
