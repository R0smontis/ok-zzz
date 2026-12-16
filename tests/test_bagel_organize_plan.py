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
