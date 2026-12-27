"""背包整理规划：动作顺序、目标格唯一性和画面变化后的保护。"""

from unittest.mock import Mock

import numpy as np
import pytest
from onedragon.base.geometry.point import Point

from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
from zzz_od.application.bagel.vision.item_vision import (
    ACTION_FILL,
    ACTION_STACK,
    ACTION_SWAP,
    BagelSlotMark,
    StoreChoice,
    choose_stack_action,
    plan_store_moves,
)


def mark(index: int, quality: str, item_type: str = '贵重物品') -> BagelSlotMark:
    return BagelSlotMark(index, Point(index * 10, 100), quality, item_type)


def test_plan_fills_once_then_swaps_each_safe_slot_at_most_once() -> None:
    backpack = [mark(0, 'S'), mark(1, 'A'), mark(2, 'Z')]
    safe = [mark(0, 'C'), mark(1, 'B')]

    plan = plan_store_moves(backpack, safe, (2,))

    assert [(step.kind, step.source_index, step.dest_index) for step in plan] == [
        (ACTION_FILL, 2, 2),
        (ACTION_SWAP, 0, 0),
        (ACTION_SWAP, 1, 1),
    ]
    assert len({step.dest_index for step in plan}) == len(plan)
    assert [(step.dest_quality, step.dest_type) for step in plan[1:]] == [
        ('C', '贵重物品'), ('B', '贵重物品'),
    ]


def quantities(*entries):
    values = {id(item): n for item, n in entries}
    return Mock(side_effect=lambda item: values[id(item)])


def test_quantity_plan_swaps_each_original_safe_slot_at_most_once() -> None:
    a, b = [mark(i, 'C', '材料') for i in (0, 1)]
    x, y = [mark(i, 'C', '材料') for i in (0, 1)]
    read = quantities((a, 8), (b, 6), (x, 4), (y, 2))

    plan = plan_store_moves([a, b], [x, y], (), quantity=read)

    assert [(step.source_index, step.dest_index, step.source_quantity, step.dest_quantity)
            for step in plan] == [(0, 1, 8, 2), (1, 0, 6, 4)]
    assert read.call_count == 4


def test_sparse_slots_fill_largest_then_swap_only_original_targets() -> None:
    a, b, c, d = [mark(i, 'C', '材料') for i in (9, 13, 17, 22)]
    x, y = [mark(i, 'C', '材料') for i in (1, 5)]
    read = quantities((a, 3), (b, 9), (c, 7), (d, 8), (x, 6), (y, 2))

    plan = plan_store_moves([a, b, c, d], [x, y], (3,), quantity=read)

    assert [(s.kind, s.source_index, s.dest_index) for s in plan] == [
        (ACTION_FILL, 13, 3), (ACTION_SWAP, 22, 5), (ACTION_SWAP, 17, 1),
    ]
    assert len({s.source_index for s in plan}) == len({s.dest_index for s in plan}) == len(plan)
    assert read.call_count == 6


def test_priority_swap_evicts_smallest_stack() -> None:
    x, y = [mark(i, 'C', '材料') for i in (1, 4)]
    plan = plan_store_moves([mark(18, 'S')], [x, y], (), quantity=quantities((x, 9), (y, 2)))
    assert [(s.source_index, s.dest_index) for s in plan] == [(18, 4)]


def test_unknown_quality_is_neither_source_nor_swap_target():
    plan = plan_store_moves([mark(0, '?'), mark(1, 'S')], [mark(0, '?'), mark(1, 'C')], ())
    assert [(s.source_index, s.dest_index) for s in plan] == [(1, 1)]
    assert not plan_store_moves([mark(0, '?')], [], (0,))


@pytest.mark.parametrize('source,target', [(None, 2), (8, None), (4, 4), (2, 4)])
def test_equal_priority_requires_known_strict_gain(source, target) -> None:
    a, x = [mark(i, 'C', '材料') for i in (12, 2)]
    assert not plan_store_moves([a], [x], (), quantity=quantities((a, source), (x, target)))


def test_uncontested_moves_and_lower_priorities_skip_ocr() -> None:
    read = Mock(side_effect=AssertionError('unexpected OCR'))
    backpack = [mark(i, q, '材料') for i, q in enumerate('ZSBBC')]
    safe = [mark(i, q, '材料') for i, q in enumerate('CAA')]
    plan = plan_store_moves(backpack, safe, (3,), quantity=read)
    assert [(s.source_index, s.dest_index) for s in plan] == [(0, 3), (1, 0)]


def test_stack_action_is_selected_before_fill_or_swap() -> None:
    high = mark(0, 'S')
    stackable = mark(1, 'C', '材料')

    choice = choose_stack_action(
        [high, stackable], stack_target=lambda item: 3 if item is stackable else None,
    )

    assert choice is not None
    assert (choice.kind, choice.source_index, choice.dest_index) == (ACTION_STACK, 1, 3)


@pytest.fixture
def organizer(monkeypatch):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.stats import BagelSafeLedger
    from zzz_od.application.bagel.vision.slots import SafeSlotIndices

    op = BagelOrganizeBackpack(Mock(), ledger=BagelSafeLedger())
    op.ctx.controller.background_mode = False
    op._after_round_wait = Mock()
    op._backpack_open = lambda: True
    op._drag = Mock()
    op.last_screenshot = np.zeros((10, 10, 3), np.uint8)
    op.last_screenshot_time = 1
    op.items = [mark(0, 'S'), mark(1, 'A')]
    op.targets = [mark(0, 'C')]
    op.empty = ()
    op._backpack_marks = lambda: [m for m in op.items if m.index not in op._skipped]
    monkeypatch.setattr(module, 'inspect_safe_slots', lambda _: SafeSlotIndices(
        tuple(m.index for m in op.targets), op.empty, (4,)))
    monkeypatch.setattr(module, 'inspect_occupied', lambda _, centers, occupied: op.targets)
    monkeypatch.setattr(module, 'find_stack_target', lambda *args: None)
    return op


def test_new_frame_required_and_changed_target_replanned(organizer):
    op = organizer
    assert op.store_next().result.name == 'WAIT'
    assert op.store_next().result.name == 'WAIT'
    op.targets = [mark(0, 'B')]
    op.last_screenshot_time += 1
    assert op.store_next().result.name == 'WAIT'
    op._drag.assert_not_called()
    op.last_screenshot_time += 1
    op.store_next()
    op._drag.assert_called_once_with(0, 0)


def test_replay_cannot_complete_or_seed_next_plan(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.empty = (1, 2)
    op.store_next()
    op.last_screenshot_time = 2
    op.store_next()
    op.targets.append(mark(1, 'S'))
    op.empty = (2,)
    op.last_screenshot_time = 5
    op.confirm_transfer()
    op.items = []
    op.last_screenshot_time = 3
    assert op.store_next().result.name == 'WAIT'
    op.items = [mark(0, 'A')]
    for timestamp in (4, 5):
        op.last_screenshot_time = timestamp
        op.store_next()
    op._drag.assert_called_once_with(0, 1)
    op.last_screenshot_time = 6
    op.store_next()
    assert op._drag.call_count == 2


def test_mouse_fill_waits_for_unlocked_destination(organizer, monkeypatch):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.slots import SafeSlotIndices

    op = organizer
    op.empty = (1,)
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    monkeypatch.setattr(module, 'slot_occupied', lambda screen, _: screen is op.last_screenshot)
    monkeypatch.setattr(module, 'inspect_safe_slots', lambda _: SafeSlotIndices((0,), (), (1, 4)))
    op.last_screenshot_time += 1
    assert op.confirm_transfer().result.name == 'WAIT'
    assert not op.moved and not op.ledger.slot_items
    op._drag.assert_called_once_with(0, 1)
    monkeypatch.setattr(module, 'inspect_safe_slots', lambda _: SafeSlotIndices((0, 1), (), (4,)))
    op.last_screenshot_time += 1
    assert op.confirm_transfer().is_success and op.moved == 1


@pytest.mark.parametrize('counts', [(1, 6), (6, 6), (None, 2), (8, None), (8, 2)])
def test_quantity_swap_rechecked(organizer, monkeypatch, counts):
    op = organizer
    op.items = [mark(7, 'C', '材料')]
    op.targets = [mark(0, 'C', '材料')]
    values = [8, 2]
    monkeypatch.setattr('zzz_od.application.bagel.operation.organize_backpack.read_quantity',
                        lambda ctx, screen, center: values[int(center.x == 0)])
    assert op.store_next().result.name == 'WAIT'
    values[:] = counts
    op.last_screenshot_time += 1
    op.store_next()
    assert op._drag.call_count == int(counts == (8, 2))


def test_locked_target_not_reused(organizer):
    op = organizer
    op.targets = [mark(4, 'C')]
    op.store_next()
    op.targets = []
    op.last_screenshot_time += 1
    op.store_next()
    op._drag.assert_not_called()


def test_pad_skips_full_safe(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    assert op.store_next().status == op.STATUS_DONE
    op._drag.assert_not_called()


@pytest.mark.parametrize('in_panel', [True, False])
@pytest.mark.parametrize('unknown', ['safe', 'best', 'both'])
def test_pad_never_marks_partial_values_as_full_safe_done(organizer, in_panel, unknown):
    op = organizer
    op.ctx.controller.background_mode = True
    op.in_search_panel = in_panel
    op.targets = [mark(0, 'A', '战术棱镜')]
    op.ledger.remember_slot(0, '战术棱镜', 'A', 9270 if unknown == 'best' else None)
    op._value_cache = {0: ('贵重物品', 'S', 150000 if unknown == 'safe' else None),
                       1: ('贵重物品', 'A', 3000)}
    op._value_signature = op._value_signature_for(op.items, op.targets)
    result = op.store_next()
    assert result.is_fail
    assert ('留待独立背包整理' if in_panel else '保留背包现场') in result.status
    op._drag.assert_not_called()


def test_pad_auto_placement_and_compaction(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.empty = (1, 3)
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    op._drag.assert_called_once_with(0, 1)
    assert op.confirm_transfer().result.name == 'WAIT'
    op.targets.append(mark(3, 'S'))
    op.empty = (1,)
    op.items = [mark(0, 'A')]
    op.last_screenshot_time += 1
    op.confirm_transfer()
    assert op.moved == 1 and op.ledger.slot_items == {3: ('贵重物品', 'S', None)}
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    assert op._drag.call_count == 2
    op._drag.assert_called_with(0, 1)


def test_failed_fill_tries_next_candidate(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.empty = (2,)
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    op.last_screenshot_time += 1
    op.confirm_transfer()
    op.last_screenshot_time += 1
    op.confirm_transfer()
    assert not op.ledger.slot_items and op.moved == 0
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    assert op._drag.call_count == 2
    op._drag.assert_called_with(1, 2)


def test_unsent_transfer_skips_source_without_ledger_entry(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.empty = (1,)
    op._drag.return_value = False
    op.store_next()
    op.last_screenshot_time += 1
    assert op.store_next().result.name == 'WAIT'
    assert op._skipped == {0}
    assert op._pending_before is None and not op.ledger._pending
    assert op.moved == 0


def test_unstable_safe_cancels_transfer_on_timeout(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.empty = (1,)
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    op.targets = [mark(1, 'S')]
    op.empty = (0,)
    for _ in range(op.PANEL_WAIT_LIMIT - 1):
        op.last_screenshot_time += 1
        assert op.confirm_transfer().result.name == 'WAIT'
    op.last_screenshot_time += 1
    assert not op.confirm_transfer().is_success
    assert not op.ledger._pending and not op.ledger.slot_items
    assert op.moved == 0


@pytest.mark.parametrize('background', [False, True])
def test_replayed_frame_never_retries_or_records_transfer(organizer, background):
    op = organizer
    op.ctx.controller.background_mode = background
    op.empty = (1,)
    op.store_next()
    op.last_screenshot_time += 1
    op.store_next()
    op.targets.append(mark(1, 'S'))
    op.empty = ()
    for _ in range(op.PANEL_WAIT_LIMIT - 1):
        assert op.confirm_transfer().result.name == 'WAIT'
    assert op.confirm_transfer().result.name == 'FAIL'
    op._drag.assert_called_once_with(0, 1)
    assert not op.ledger._pending and not op.ledger.slot_items
    assert op.moved == 0


def test_stack_requires_two_fresh_matching_frames(organizer, monkeypatch):
    op = organizer
    monkeypatch.setattr('zzz_od.application.bagel.operation.organize_backpack.find_stack_target',
                        lambda *_: 0)
    op.store_next()
    op.store_next()
    op._drag.assert_not_called()
    op.last_screenshot_time += 1
    op.store_next()
    op._drag.assert_called_once_with(0, 0)


def test_stale_candidate_fails_even_after_return_to_hud(organizer):
    op = organizer
    for _ in range(op.PANEL_WAIT_LIMIT - 1):
        assert op.store_next().result.name == 'WAIT'
    op._previous_round_result = op.store_next()
    op.result_fail_status = lambda: None
    op.in_run_hud = lambda: True
    result = op.close_backpack()
    assert result.is_fail and result.status == '整理目标持续不稳定'
    op._drag.assert_not_called()


def test_value_plan_fills_highest_value_then_swaps_only_strict_gains():
    backpack = [mark(0, 'C'), mark(1, 'A'), mark(2, 'S'), mark(3, 'Z')]
    safe = [mark(0, 'Z'), mark(1, 'S')]
    values = {0: 10_000, 1: 9000, 2: 8000, 3: 100}
    safe_values = {0: 3000, 1: 8000}

    plan = plan_store_moves(
        backpack, safe, (),
        value_of=lambda mark: values.get(mark.index),
        safe_value_of=lambda mark: safe_values.get(mark.index),
    )

    assert [(step.kind, step.source_index, step.dest_index) for step in plan] == [
        (ACTION_SWAP, 0, 0),
        (ACTION_SWAP, 1, 1),
    ]
    assert plan[0].dest_type == '贵重物品' and plan[0].dest_quality == 'Z'


def test_value_plan_fills_empty_slots_by_value_not_quality():
    backpack = [mark(0, 'S'), mark(1, 'C'), mark(2, 'A')]
    values = {0: 1000, 1: 9000, 2: 5000}
    plan = plan_store_moves(
        backpack, [], (4, 5),
        value_of=lambda mark: values.get(mark.index), safe_value_of=lambda _: None,
    )
    assert [(step.kind, step.source_index, step.dest_index) for step in plan] == [
        (ACTION_FILL, 1, 4),
        (ACTION_FILL, 2, 5),
    ]


@pytest.mark.parametrize('candidate,safe', [(5000, 5000), (4000, 5000), (None, 5000), (9000, None)])
def test_value_plan_never_swaps_equal_or_unverified_items(candidate, safe):
    backpack = [mark(0, 'S')]
    safe_marks = [mark(1, 'C')]
    plan = plan_store_moves(
        backpack, safe_marks, (),
        value_of=lambda _: candidate,
        safe_value_of=lambda _: safe,
    )
    assert plan == []


def test_pad_exit_organizer_fills_highest_value_candidate(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.items = [mark(0, 'S'), mark(1, 'A'), mark(2, 'B')]
    op.targets = []
    op.empty = (2,)
    op._value_cache = {
        0: ('贵重物品', 'S', 1000),
        1: ('贵重物品', 'A', 9000),
        2: ('贵重物品', 'B', 2000),
    }
    op._value_signature = op._value_signature_for(op._backpack_marks(), [])

    assert op.store_next().result.name == 'WAIT'
    op.last_screenshot_time += 1
    assert op.store_next().is_success
    op._drag.assert_called_once_with(1, 2)
    assert op._pending_item_value == 9000


def test_mouse_exit_organizer_scans_values_before_fill(organizer, monkeypatch):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.item_value import ItemWorth

    op = organizer
    op.ctx.controller.background_mode = False
    op.items = [mark(0, 'S'), mark(1, 'A')]
    op.targets = []
    op.empty = (2,)
    op._centers = ()
    op.last_screenshot_time = 1
    stamp = [10.0]

    def screenshot():
        stamp[0] += 1
        return stamp[0], np.zeros((1080, 1920, 3), np.uint8)

    op.ctx.controller.screenshot.side_effect = screenshot
    op.ctx.controller.click.return_value = True
    values = {op.items[0].center.tuple(): 1000, op.items[1].center.tuple(): 9000}
    monkeypatch.setattr(module, 'read_item_worth', lambda ctx, frame, center: ItemWorth(
        values[center.tuple()], 1, values[center.tuple()],
    ))
    monkeypatch.setattr(module, 'read_item_name', lambda ctx, frame: None)
    monkeypatch.setattr(module.time, 'sleep', lambda *_: None)

    first = op.store_next()
    assert first.result.name == 'WAIT' and '价值比对' in first.status
    assert op.ctx.controller.click.call_count == 2
    assert op._value_cache[1][2] == 9000

    op.last_screenshot_time = 14
    assert op.store_next().result.name == 'WAIT'
    op.last_screenshot_time = 15
    assert op.store_next().is_success
    op._drag.assert_called_once_with(1, 2)
    assert op._pending_item_value == 9000


@pytest.fixture
def full_safe(organizer):
    op = organizer
    op.ctx.controller.background_mode = True
    op.items = [mark(0, 'B')]
    op.targets = [mark(0, 'S')]
    op.empty = ()
    op.ledger.remember_slot(0, '贵重物品', 'S', 2000)
    op._value_cache = {0: ('贵重物品', 'B', 9000)}
    op._value_signature = op._value_signature_for(op._backpack_marks(), op.targets)
    op._pad_unstore_safe = Mock(return_value=True)
    op._find_header = Mock(return_value=(400, 1, 15))
    return op


@pytest.mark.parametrize('header', [None, (400, 15, 15)])
def test_pad_no_eviction_without_backpack_space(full_safe, header):
    op = full_safe
    op._find_header.return_value = header
    assert op.store_next().result.name == 'WAIT'
    op.last_screenshot_time += 1
    assert op.store_next().status == op.STATUS_DONE
    op._pad_unstore_safe.assert_not_called()
    assert op.ledger.loot_value() == (2000, True)


def test_pad_unconfirmed_eviction_keeps_scene(full_safe):
    op = full_safe
    op._pad_unstore_safe.return_value = False
    assert op.store_next().result.name == 'WAIT'
    op._pad_unstore_safe.assert_not_called()
    op.last_screenshot_time += 1
    result = op.store_next()
    assert result.is_fail and '无法将低价值物品移回背包' in result.status
    assert op.refill_pending
    op.result_fail_status = Mock(return_value=None)
    assert op.close_backpack().is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.fixture
def vacated_safe(full_safe):
    op = full_safe
    assert op.store_next().result.name == 'WAIT'
    op._pad_unstore_safe.assert_not_called()
    op.last_screenshot_time += 1

    result = op.store_next()
    assert result.result.name == 'WAIT' and '移回背包' in result.status
    op._pad_unstore_safe.assert_called_once()
    assert op._pad_unstore_safe.call_args.args[0].slot == 0
    op._drag.assert_not_called()
    op.targets = []
    op.empty = (0,)
    op.ledger.clear_slot(0)
    op._value_signature = op._value_signature_for(op.items, [])
    op.last_screenshot_time += 1
    return op


@pytest.mark.parametrize('value', [None, 100, 2000, 8999])
def test_pad_refill_stops_if_new_scan_loses_value(vacated_safe, value):
    op = vacated_safe
    op._value_cache[0] = ('贵重物品', 'B', value)
    assert op.store_next().is_fail
    op._drag.assert_not_called()
    assert op.refill_pending


@pytest.mark.parametrize('outcome', ['success', 'rejected', 'unchanged', 'wrong_item'])
def test_pad_refill_requires_transfer_and_verified_result(vacated_safe, outcome):
    op = vacated_safe
    op._drag.return_value = outcome != 'rejected'
    assert op.store_next().result.name == 'WAIT'
    op.last_screenshot_time += 1
    result = op.store_next()
    op._drag.assert_called_once_with(0, 0)
    if outcome == 'rejected':
        assert result.is_fail and op.refill_pending
    elif outcome == 'unchanged':
        op.last_screenshot_time += 1
        assert op.confirm_transfer().result.name == 'WAIT'
        op.last_screenshot_time += 1
        assert op.confirm_transfer().is_fail and op.refill_pending
    elif outcome == 'wrong_item':
        op.targets = [mark(0, 'S')]
        op.empty = ()
        for _ in range(op.PANEL_WAIT_LIMIT):
            op.last_screenshot_time += 1
            result = op.confirm_transfer()
        assert result.is_fail and op.refill_pending
    else:
        assert result.is_success
        op.targets = [mark(0, 'B')]
        op.empty = ()
        op.last_screenshot_time += 1
        assert op.confirm_transfer().is_success
        assert not op.refill_pending and op.swapped == 1
        assert op.ledger.loot_value() == (9000, True)
        return
    assert not op.ledger.slot_values and not op.swapped


def test_mouse_unknown_candidate_cannot_replace_known_safe_item(organizer):
    op = organizer
    op.ledger.remember_slot(0, '贵重物品', 'C', 10000)
    assert op.store_next().status == op.STATUS_DONE
    op._drag.assert_not_called()


def _pad_focus_frame(center=None, button_focus=None):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    yellow = (198, 202, 0)
    if center is not None:
        cx, cy = int(center.x), int(center.y)
        frame[cy - 56:cy + 56, cx - 46:cx + 46] = 0
        frame[cy - 56:cy - 48, cx - 46:cx + 46] = yellow
        frame[cy + 48:cy + 56, cx - 46:cx + 46] = yellow
        frame[cy - 56:cy + 56, cx - 46:cx - 38] = yellow
        frame[cy - 56:cy + 56, cx + 38:cx + 46] = yellow
    if button_focus is not None:
        cx, cy = button_focus
        frame[cy - 22:cy - 17, cx - 90:cx + 90] = yellow
        frame[cy + 17:cy + 22, cx - 90:cx + 90] = yellow
        frame[cy - 22:cy + 22, cx - 90:cx - 85] = yellow
        frame[cy - 22:cy + 22, cx + 85:cx + 90] = yellow
    return frame


def test_grid_value_retry_does_not_credit_a_different_slot(monkeypatch):
    from zzz_od.application.bagel.vision import pad_transfer

    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda _: None)
    centers = (Point(250, 600), Point(370, 600))
    frames = iter(_pad_focus_frame(center) for center in centers)
    read = Mock(side_effect=[None, 99999])
    press = Mock()
    values = pad_transfer.scan_grid_item_values(
        Mock(), [0, 1], centers, 1, screenshot=lambda: next(frames), press=press, value_reader=read,
    )
    assert values == {0: None}
    read.assert_called_once()
    press.assert_not_called()


@pytest.fixture
def safe_only(organizer, monkeypatch):
    from src.controls import gamepad
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS

    op = organizer
    op.ctx.controller.background_mode = True
    op.min_profit = 8000
    op.items = []
    op.targets = [mark(0, 'C'), mark(1, 'A')]
    op.ledger.record_visible_items({0: ('贵重物品', 'C', None)})
    op.ledger.remember_slot(1, '贵重物品', 'A', None)
    op._find_header = Mock(return_value=(400, 0, 15))
    op.last_screenshot = _pad_focus_frame()
    op.frames = [_pad_focus_frame(center) for center in (None, *SAFE_SLOT_CENTERS[:2], SAFE_SLOT_CENTERS[1])]
    op.ctx.controller.screenshot.side_effect = list(enumerate(op.frames, 2))
    op.buttons = []
    monkeypatch.setattr(gamepad, 'press', lambda _, button: op.buttons.append(button) or True)
    monkeypatch.setattr(module, 'read_item_worth', Mock(return_value=Mock(total=9100)))
    monkeypatch.setattr(module, 'read_item_name', Mock(return_value='本局物品'))
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    return op


@pytest.mark.parametrize('count', [0, 2])
def test_safe_valuation_checks_two_frames_and_never_moves_items(safe_only, count):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS

    op = safe_only
    op.verify_safe_only = count > 0
    op._find_header.return_value = (400, count, 15)
    assert op.locate_grid().status == op.STATUS_DONE
    assert op.ledger.loot_value() == (9100, True)
    assert op.ledger.slot_values == {1: 9100}
    assert op.ledger.slot_names[1] == '本局物品'
    assert op.buttons == ['dpad_down', 'dpad_right']
    assert [c.args[2] for c in module.read_item_worth.call_args_list] == [SAFE_SLOT_CENTERS[1]] * 2
    assert op._input_stamp == op._transfer_time == 5
    assert not op._after_input()
    op._drag.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('change', [
    'stale', 'pause', 'device', 'slot', 'header', 'value', 'focus', 'name', 'original_name', 'unknown',
])
def test_safe_valuation_never_banks_a_changed_or_replayed_item(safe_only, monkeypatch, change):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS

    op = safe_only
    if change == 'stale':
        op.ctx.controller.screenshot.side_effect = [(2, op.frames[2]), (2, op.frames[3])]
    elif change in ('pause', 'device', 'slot', 'header'):
        def read(*_):
            if change == 'pause':
                op.handle_pause()
            elif change == 'device':
                op.ctx.controller.background_mode = False
            elif change == 'slot':
                op.targets.pop()
            else:
                op._find_header.return_value = (400, 1, 15)
            return Mock(total=9100)
        monkeypatch.setattr(module, 'read_item_worth', read)
    elif change == 'focus':
        op.ctx.controller.screenshot.side_effect = [(2, op.frames[2]), (3, _pad_focus_frame(SAFE_SLOT_CENTERS[0]))]
    elif change == 'value':
        module.read_item_worth.side_effect = [Mock(total=9100), Mock(total=5000)]
    elif change == 'unknown':
        module.read_item_worth.side_effect = [None, Mock(total=9100)]
    elif change == 'name':
        module.read_item_name.side_effect = ['新物品', '旧物品']
    else:
        op.ledger.slot_names[1] = '原物'
    result = op.locate_grid()
    assert result.is_fail == (change in ('stale', 'pause', 'device', 'slot', 'header'))
    assert op.ledger.loot_value() == (0, False)
    assert set(op.buttons) <= {'dpad_down', 'dpad_right'}
    op._drag.assert_not_called()


@pytest.mark.parametrize('blocked', ['search', 'no_profit', 'known', 'untracked', 'mismatch'])
def test_do_not_navigate_if_no_tracked_safe_value_is_needed(safe_only, blocked):
    op = safe_only
    if blocked == 'search':
        op.in_search_panel = True
    elif blocked == 'no_profit':
        op.min_profit = 0
    elif blocked == 'known':
        op.ledger.remember_slot_value(1, 1000)
    elif blocked == 'untracked':
        op.ledger.slot_values.clear()
    else:
        op.targets[1] = mark(1, 'B')
    assert op.locate_grid().is_success
    assert op.buttons == []
    op.ctx.controller.screenshot.assert_not_called()


def test_safe_valuation_never_uses_negative_slot():
    from zzz_od.application.bagel.vision import pad_transfer

    capture = Mock()
    assert pad_transfer.scan_grid_item_values(
        Mock(), [-1, 1, False], (Point(250, 600),), 1, safe_row=True,
        screenshot=capture, press=Mock(), value_reader=Mock(),
    ) == {}
    capture.assert_not_called()


def _ocr_rows(*specs):
    from onedragon.base.geometry.rectangle import Rect
    rows = []
    for text, cx, cy in specs:
        row = Mock()
        row.data = text
        row.rect = Rect(cx - 40, cy - 14, cx + 40, cy + 14)
        row.center = Point(cx, cy)
        rows.append(row)
    return rows


@pytest.mark.parametrize('scenario', [
    'vacated', 'locked', 'backpack_filled', 'unreadable', 'changed_value', 'higher', 'changed_name',
])
def test_pad_eviction_checks_space_again_and_requires_a_real_empty_slot(full_safe, monkeypatch, scenario):
    from src.controls import gamepad
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS, SafeSlotIndices

    op = full_safe
    del op._pad_unstore_safe
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    op.ledger.slot_names[0] = '原物'
    value = {'higher': 9900, 'changed_value': 1200}.get(scenario, 2000)
    monkeypatch.setattr(module, 'read_item_worth', lambda *_: None if scenario == 'unreadable' else Mock(total=value))
    monkeypatch.setattr(module, 'read_item_name', lambda *_: '另一件' if scenario == 'changed_name' else '原物')
    pressed = []
    monkeypatch.setattr(gamepad, 'press', lambda _, key: pressed.append(key) or True)
    focused = _pad_focus_frame(SAFE_SLOT_CENTERS[0])
    button = _pad_focus_frame(button_focus=(868, 779))
    after = _pad_focus_frame()
    op.last_screenshot = _pad_focus_frame()
    op.ctx.ocr_service.get_ocr_result_list.return_value = _ocr_rows(
        ('放入背包', 868, 779), ('丢弃', 1070, 779),
    )
    op.ctx.controller.screenshot.side_effect = [(3, focused), (4, focused), (5, button), (6, after)]
    op._find_header.side_effect = [(400, 1, 15), (400, 15 if scenario == 'backpack_filled' else 1, 15)]
    before = SafeSlotIndices((0,), (), (4,))
    changed = SafeSlotIndices((), (), (0, 4)) if scenario == 'locked' else SafeSlotIndices((), (0,), (4,))
    monkeypatch.setattr(module, 'inspect_safe_slots', lambda frame: changed if frame is after else before)
    assert op.store_next().result.name == 'WAIT'
    op.last_screenshot_time += 1
    result = op.store_next()
    assert pressed == (['r_thumb', 'a'] if scenario in ('vacated', 'locked') else ['r_thumb'])
    if scenario == 'vacated':
        assert result.result.name == 'WAIT' and op.refill_pending
        assert not op.ledger.slot_values and not op._value_cache
    else:
        assert result.is_fail and op.ledger.loot_value() == (2000, True)


@pytest.mark.parametrize('event', ['pause', 'drop', 'device'])
def test_mouse_value_scan_cancels_before_clicking_any_other_cell(organizer, monkeypatch, event):
    from zzz_od.application.bagel.operation import organize_backpack as module
    op = organizer
    op.ctx.run_context.is_context_running = True
    op._input_mode = False
    frame = np.zeros((1080, 1920, 3), np.uint8)
    op.ctx.controller.screenshot.side_effect = [(2., frame), (2. if event == 'drop' else 3., frame)]
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    monkeypatch.setattr(module, 'read_item_name', lambda *_: None)

    def read(*_):
        if event == 'pause':
            op.handle_pause()
        if event == 'device':
            op.ctx.controller.background_mode = True
        return Mock(total=1000)

    monkeypatch.setattr(module, 'read_item_worth', read)
    assert op.store_next().is_fail
    op.ctx.controller.click.assert_called_once()
    op._drag.assert_not_called()
    assert not op._value_cache


@pytest.mark.parametrize('value,allowed', [(None, False), (100, False), (9000, True)])
def test_pad_refill_button_rechecks_item_value(vacated_safe, monkeypatch, value, allowed):
    from zzz_od.application.bagel.operation import organize_backpack as module
    from zzz_od.application.bagel.vision import pad_transfer
    from zzz_od.application.bagel.vision.slots import SafeSlotIndices

    op = vacated_safe
    op._centers = (Point(250, 600),)
    op._pending_safe = SafeSlotIndices((), (0,), (4,))
    op._pending_item_value = 9000
    monkeypatch.setattr(module, 'read_item_worth', lambda *_: None if value is None else Mock(total=value))
    monkeypatch.setattr(module, 'read_item_name', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'pad_store_to_safe',
                        lambda *args, **kwargs: (kwargs['on_before_confirm'](op.last_screenshot), 0))
    assert op._pad_store(0) is allowed


@pytest.mark.parametrize('check,allowed', [
    (None, True), (lambda _: False, False), (Mock(side_effect=ValueError), False),
])
def test_pad_move_safe_to_backpack_verifies_focus_and_button(monkeypatch, check, allowed):
    from zzz_od.application.bagel.vision import pad_transfer
    from zzz_od.application.bagel.vision.pad_transfer import pad_move_safe_to_backpack
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS

    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    rows = _ocr_rows(('放入背包', 868, 779), ('丢弃', 1070, 779))
    frames = [
        _pad_focus_frame(),
        _pad_focus_frame(SAFE_SLOT_CENTERS[0]),
        _pad_focus_frame(SAFE_SLOT_CENTERS[0]),
        _pad_focus_frame(button_focus=(868, 779)),
    ]
    pressed = []

    def screenshot():
        return frames.pop(0) if len(frames) > 1 else frames[-1]

    def press(key):
        pressed.append(key)
        return True

    ctx = Mock()
    ctx.ocr_service.get_ocr_result_list.return_value = rows
    assert pad_move_safe_to_backpack(
        ctx, 0, SAFE_SLOT_CENTERS, screenshot=screenshot, press=press, on_before_confirm=check,
    ) is allowed
    assert pressed == ['dpad_down', 'r_thumb'] + (['a'] if allowed else [])


def test_pad_move_safe_to_backpack_never_presses_a_without_target_focus(monkeypatch):
    from zzz_od.application.bagel.vision import pad_transfer
    from zzz_od.application.bagel.vision.pad_transfer import pad_move_safe_to_backpack
    from zzz_od.application.bagel.vision.slots import SAFE_SLOT_CENTERS

    monkeypatch.setattr(pad_transfer.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(pad_transfer, 'STEP_WAIT_SECONDS', 0)
    rows = _ocr_rows(('放入背包', 868, 779), ('丢弃', 1070, 779))
    frames = [
        _pad_focus_frame(),
        _pad_focus_frame(SAFE_SLOT_CENTERS[0]),
        _pad_focus_frame(SAFE_SLOT_CENTERS[0]),
        _pad_focus_frame(button_focus=(1070, 779)),
    ]
    pressed = []

    def screenshot():
        return frames.pop(0) if len(frames) > 1 else frames[-1]

    def press(key):
        pressed.append(key)
        return True

    ctx = Mock()
    ctx.ocr_service.get_ocr_result_list.return_value = rows
    assert pad_move_safe_to_backpack(
        ctx, 0, SAFE_SLOT_CENTERS, screenshot=screenshot, press=press,
    ) is False
    assert 'a' not in pressed
