"""红色品质收集：资料库、状态持久化、优先排序与图鉴扫描辅助函数。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from onedragon.base.geometry.point import Point
from test_bagel_entry_navigation import FIXTURES, real_ocr
from zzz_od.application.bagel.operation.scan_compendium import (
    BagelScanCompendium,
    FocusBox,
    focus_boxes,
    focused_card_is_red,
    grid_inner_signature,
    hub_focus_box,
    list_active_tab,
    list_focus_box,
    TAB_KEYCARD,
)
from zzz_od.application.bagel.operation.store import BagelStoreSafe
from zzz_od.application.bagel.operation.organize_backpack import BagelOrganizeBackpack
from zzz_od.application.bagel.red_collection import (
    AVAILABILITY_COLLECTIBLE,
    AVAILABILITY_NOT_PICKABLE,
    AVAILABILITY_OUT_OF_PRINT,
    RedCollectionError,
    RedCollectionTracker,
    load_red_collection_catalog,
    normalize_item_name,
)
from zzz_od.application.bagel.stats import BagelSafeLedger
from zzz_od.application.bagel.vision.item_value import read_item_name
from zzz_od.application.bagel.vision.item_vision import BagelSlotMark, choose_store_action


def _ctx_with_dir(tmp_path: Path):
    return SimpleNamespace(get_plugin_data_dir=lambda _app_id: tmp_path)


def _tracker(tmp_path: Path) -> RedCollectionTracker:
    return RedCollectionTracker(_ctx_with_dir(tmp_path))


def test_catalog_records_collectible_out_of_print_and_non_pickable_items():
    catalog = load_red_collection_catalog()
    assert catalog.game_version == '3.4.0'
    counts = catalog.availability_counts()
    assert counts[AVAILABILITY_COLLECTIBLE] == 87
    assert counts[AVAILABILITY_OUT_OF_PRINT] == 5
    assert counts[AVAILABILITY_NOT_PICKABLE] == 13
    by_name = {item.name: item for item in catalog.items}
    for name in ('摆件·恶魔布', '摆件·天使布', '摆件·胆小布', '摆件·古怪萝卜', '挂饰·百兽之王'):
        assert by_name[name].availability == AVAILABILITY_OUT_OF_PRINT
    assert by_name['高速迷宫存盘'].availability == AVAILABILITY_NOT_PICKABLE
    assert by_name['未知贵重物品'].availability == AVAILABILITY_NOT_PICKABLE
    assert by_name['骸影·焚昼余火'].availability == AVAILABILITY_NOT_PICKABLE
    assert by_name['骸影·太初梦魇'].availability == AVAILABILITY_COLLECTIBLE
    assert by_name['巴哈姆特仓库二层'].availability == AVAILABILITY_COLLECTIBLE
    assert by_name['光映中心顶层会议室'].availability == AVAILABILITY_COLLECTIBLE
    checklist_names = {item.name for item in catalog.checklist}
    assert '金摆件·招财纳福' in checklist_names
    assert '巴哈姆特仓库二层' in checklist_names
    assert '摆件·恶魔布' not in checklist_names
    assert catalog.excluded_categories


def test_name_matching_normalizes_punctuation_and_only_accepts_unique_match():
    catalog = load_red_collection_catalog()
    assert normalize_item_name('《戴珍珠耳环的邦布》') == '戴珍珠耳环的邦布'
    assert catalog.match('《戴珍珠耳环的邦布》').name == '《戴珍珠耳环的邦布》'
    assert catalog.match('【《拾萝布》】').name == '《拾萝布》'
    assert catalog.match('不存在的神秘物品') is None
    assert catalog.match('珍珠') is None
    assert catalog.match('') is None
    # 实机 OCR 把「稳定萝卜」读成「稳定夢卜」；唯一高相似条目仍能匹配。
    assert catalog.match('稳定夢卜').name == '稳定萝卜'


def test_tracker_scans_owned_names_and_completion_ignores_excluded_items(tmp_path):
    tracker = _tracker(tmp_path)
    total = len(tracker.catalog.checklist)
    assert total == 87
    assert len(tracker.missing) == total
    assert not tracker.complete

    excluded = [item.name for item in tracker.catalog.excluded_items]
    tracker.apply_scan(['摆件·恶魔布', '高速迷宫存盘', '不在库中的物品'])
    owned_excluded = tracker.owned_catalog_items
    assert {item.name for item in owned_excluded} == {'摆件·恶魔布', '高速迷宫存盘'}
    assert len(tracker.missing) == total  # 已绝版/非局内拾取不计入清单

    all_names = [item.name for item in tracker.catalog.checklist] + excluded
    count = tracker.apply_scan(all_names)
    assert count == len(all_names)
    assert tracker.complete
    assert tracker.owned_checklist_count() == total
    assert '87/87' in tracker.summary_text()

    reloaded = _tracker(tmp_path)
    assert reloaded.complete
    assert reloaded.state.database_game_version == '3.4.0'
    assert reloaded.state.scanned_at

    # 新一局带出一件清单物品后立即持久化；写盘内容为规范物品名。
    tracker2 = _tracker(tmp_path)
    tracker2.apply_scan([])
    assert not tracker2.complete
    name = tracker2.catalog.checklist[0].name
    assert tracker2.record_acquired([name, '未知名称']) == (name,)
    assert tracker2.record_acquired([name]) == ()
    raw = json.loads((tmp_path / 'red_collection_state.json').read_text(encoding='utf-8'))
    assert raw['owned'] == [name]
    assert _tracker(tmp_path).missing[0].name != name


@pytest.mark.parametrize('deposited', [False, True])
def test_last_missing_red_requires_confirmed_nonempty_deposit(tmp_path, monkeypatch, deposited):
    from unittest.mock import Mock
    from onedragon.base.operation.operation_base import OperationResult
    from test_bagel_entry_navigation import _operation
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.bagel_config import BagelConfig
    from zzz_od.application.bagel.operation.deposit import BagelDeposit

    config = BagelConfig(99, 'one_dragon')
    config.data.update(mode='red', auto_clean_warehouse=False)
    app = bagel_app.BagelApp(_operation('常规').ctx, config, None)
    tracker = app._red_tracker = _tracker(tmp_path)
    names = [item.name for item in tracker.catalog.checklist]
    tracker.apply_scan(names[:-1])
    app._round_ledger = BagelSafeLedger()
    app._round_ledger.start_transfer(0, ('贵重物品', 'Z'), action='fill', name=names[-1])
    app._round_ledger.confirm_transfer(value=1000)
    settle = Mock()
    status = BagelDeposit.STATUS_DONE if deposited else BagelDeposit.STATUS_EMPTY
    settle.return_value.execute.return_value = OperationResult(True, status)
    monkeypatch.setattr(bagel_app, 'BagelSettleWarehouse', settle)
    assert app._settle_warehouse().success
    assert _tracker(tmp_path).complete == deposited
    if deposited:
        assert app.decide_success_rounds().status == bagel_app.STATUS_RED_DONE


def test_tracker_rejects_corrupt_state_file(tmp_path):
    (tmp_path / 'red_collection_state.json').write_text('{bad', encoding='utf-8')
    with pytest.raises(RedCollectionError):
        _tracker(tmp_path)


def test_unowned_red_priority_outranks_value_ranking():
    unowned = BagelSlotMark(0, Point(10, 10), 'Z', '贵重物品')
    owned = BagelSlotMark(1, Point(20, 20), 'Z', '贵重物品')
    values = {0: 100, 1: 9_999_999}
    choice = choose_store_action(
        [unowned, owned], [], [0], True,
        value_of=lambda mark: values.get(mark.index),
        preferred_of=lambda mark: 1 if mark.index == 0 else 0,
    )
    assert choice is not None and choice.source_index == 0
    baseline = choose_store_action(
        [unowned, owned], [], [0], True,
        value_of=lambda mark: values.get(mark.index),
    )
    assert baseline is not None and baseline.source_index == 1


def test_store_priority_uses_focused_item_name_cache():
    op = BagelStoreSafe(SimpleNamespace(), missing_targets=['金摆件·招财纳福', '玄墨黑玉'])
    mark = BagelSlotMark(0, Point(10, 10), 'Z', '贵重物品')
    assert op._missing_target_priority(mark) == 0  # 未 OCR 到名称时不猜
    op._name_cache[0] = (mark.item_type, mark.quality, '金摆件·招财纳福')
    assert op._missing_target_priority(mark) == 1
    op._name_cache[0] = (mark.item_type, mark.quality, '金摆件·思考布')
    assert op._missing_target_priority(mark) == 0


def test_red_mode_filters_non_red_in_store_and_backpack():
    from zzz_od.application.bagel.operation.store import BagelStoreSafe as Store
    op = BagelStoreSafe(SimpleNamespace(), collect_quality='Z')
    red = BagelSlotMark(0, Point(10, 10), 'Z', '贵重物品')
    gold = BagelSlotMark(1, Point(20, 20), 'S', '贵重物品')
    kept = op._filter_results_for_mode([red, gold])
    assert kept == [red] and op._filtered_count == 1
    organizer = BagelOrganizeBackpack(SimpleNamespace(), collect_quality='Z')
    assert organizer.collect_quality == 'Z'


def test_ledger_records_names_with_stack_and_visible_refresh():
    ledger = BagelSafeLedger()
    ledger.start_transfer(0, ('贵重物品', 'Z'), action='fill', name='金摆件·招财纳福')
    ledger.confirm_transfer(value=1_000_000)
    assert ledger.loot_names() == ['金摆件·招财纳福']
    ledger.start_transfer(1, ('贵重物品', 'Z'), action='fill', name='玄墨黑玉')
    ledger.confirm_transfer(value=200_000, name='玄墨黑玉')
    assert ledger.loot_names() == ['金摆件·招财纳福', '玄墨黑玉']
    ledger.record_visible_items({
        0: ('贵重物品', 'Z', None), 1: ('贵重物品', 'Z', None),
    })
    assert ledger.loot_names() == ['金摆件·招财纳福', '玄墨黑玉']
    ledger.start_transfer(0, ('贵重物品', 'S'), action='swap', name='某金品')
    ledger.confirm_transfer(value=10, name='某金品')
    assert ledger.loot_names() == ['某金品', '玄墨黑玉']
    ledger.start_transfer(1, None, action='swap')
    ledger.confirm_transfer()
    assert ledger.loot_names() == ['某金品']


def test_real_ocr_reads_search_panel_title(real_ocr):
    screen = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p14-store-detail-live.png')), cv2.COLOR_BGR2RGB,
    )
    name = read_item_name(SimpleNamespace(ocr=real_ocr), screen)
    assert name is not None and '进阶武备·防护' in name


def _empty_frame() -> np.ndarray:
    return np.zeros((1080, 1920, 3), np.uint8)


def test_scan_visual_helpers_detect_focus_and_red_cards():
    frame = _empty_frame()
    # 焦点外框：中心 (200,264)，154×153 的黄色/黄绿色细框。
    x1, y1, x2, y2 = 123, 188, 276, 340
    frame[y1:y2, x1:x1 + 7] = (210, 230, 20)
    frame[y1:y2, x2 - 7:x2] = (210, 230, 20)
    frame[y1:y1 + 7, x1:x2] = (210, 230, 20)
    frame[y2 - 7:y2, x1:x2] = (210, 230, 20)
    boxes = focus_boxes(frame)
    assert boxes and boxes[0].w >= 145 and boxes[0].h >= 145
    card_box = list_focus_box(frame)
    assert card_box is not None
    # 卡片内部填入红品质底色则判红；灰色未拥有卡不判红。
    # 内沿四条色带为红色底：在黄框内再画 8px 红边（不覆盖焦点黄框）。
    frame[204:328, 139:152] = (190, 40, 45)
    frame[204:328, 248:261] = (190, 40, 45)
    frame[203:215, 145:255] = (190, 40, 45)
    frame[316:328, 145:255] = (190, 40, 45)
    assert focused_card_is_red(frame, card_box)
    gray = _empty_frame()
    gray[204:328, 139:152] = (120, 120, 120)
    gray[204:328, 248:261] = (120, 120, 120)
    gray[203:215, 145:255] = (120, 120, 120)
    gray[316:328, 145:255] = (120, 120, 120)
    assert not focused_card_is_red(gray, card_box)
    # 金色底上加一点红色图案不应判红。
    gold = _empty_frame()
    for spot in ((slice(204, 328), slice(139, 152)), (slice(204, 328), slice(248, 261)),
                 (slice(203, 215), slice(145, 255)), (slice(316, 328), slice(145, 255))):
        gold[spot] = (200, 150, 40)
    gold[250:290, 170:230] = (210, 40, 40)
    assert not focused_card_is_red(gold, card_box)
    # 滚动签名在卡片图案变化时改变。
    sig_a = grid_inner_signature(frame)
    changed = frame.copy()
    stale = _empty_frame()
    for row in range(4):
        for col in range(8):
            cx, cy = 200 + 153 * col, 264 + 158 * row
            stale[cy - 30:cy + 30, cx - 30:cx + 30] = (30 * (row + 1), 25 * (col + 1), 90)
    sig_b = grid_inner_signature(stale)
    assert sig_a is not None and sig_b is not None
    assert float(np.mean(np.abs(sig_a - sig_b))) > 2.0


def test_list_active_tab_reads_selected_badge_and_keycard_order():
    frame = _empty_frame()
    # 第 4 个页签（门禁卡，index 3）选中：金圆约 66px，中心 x=1500。
    cv2.circle(frame, (1500, 53), 33, (190, 150, 30), -1)
    assert TAB_KEYCARD == 3
    assert list_active_tab(frame) == 3
    frame2 = _empty_frame()
    cv2.circle(frame2, (1129, 53), 33, (190, 150, 30), -1)
    assert list_active_tab(frame2) == 0
    assert list_active_tab(_empty_frame()) is None


def test_rescan_includes_last_tactical_row_and_preserves_owned_drop(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from zzz_od.application.bagel.operation import scan_compendium as scan

    tracker = _tracker(tmp_path)
    name = '骸影·太初梦魇'
    tracker.record_acquired([name])
    op = BagelScanCompendium(Mock(), tracker)
    op._scan_started = scan.time.monotonic()
    frame = _empty_frame()
    for method in ('_capture', '_ensure_hub_main', '_open_compendium', '_open_valuable_list',
                   '_wait_list_ready', '_wait_top_left_focus', '_return_to_hub'):
        monkeypatch.setattr(op, method, lambda *args: frame)
    tab, row, col = 0, 0, 0

    def switch(screen, target):
        nonlocal tab, row, col
        tab, row, col = target, 0, 0
        return screen

    def move(screen, button):
        nonlocal row, col
        row += button == 'dpad_down'
        col += (button == 'dpad_right') - (button == 'dpad_left')
        return screen

    monkeypatch.setattr(op, '_switch_tab', switch)
    monkeypatch.setattr(op, '_move_focus', move)
    monkeypatch.setattr(scan, 'list_focus_box', lambda _: FocusBox(123, 188, 153, 152, 2000))
    monkeypatch.setattr(scan, 'focused_card_is_red', lambda *_: tab == 4 and row == 3 and col == 0)
    monkeypatch.setattr(op, '_read_focused_title', lambda *_: tracker.catalog.match(name))
    assert op.scan().is_success
    assert name not in _tracker(tmp_path).missing_names


def test_hub_focus_and_target_identification():
    frame = _empty_frame()
    # 模拟 图鉴 卡焦点框 176×176，中心与目标一致。
    x, y, w, h = 1309, 448, 176, 176
    frame[y:y + h, x:x + 8] = (220, 235, 20)
    frame[y:y + h, x + w - 8:x + w] = (220, 235, 20)
    frame[y:y + 8, x:x + w] = (220, 235, 20)
    frame[y + h - 8:y + h, x:x + w] = (220, 235, 20)
    box = hub_focus_box(frame)
    assert box is not None
    op = BagelScanCompendium.__new__(BagelScanCompendium)
    assert op._hub_target(box)
    wrong = FocusBox(1309, 831, 356, 135, 3000)
    assert not op._hub_target(wrong)


def test_app_passes_red_filter_and_missing_targets_to_walker(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from test_bagel_entry_navigation import _operation
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker

    config = SimpleNamespace(
        is_record=False, is_combat=False, is_keycard=False, is_red_collection=True,
        blueprint_priority=True, uses_loadout=False, min_profit=1234, map='雅努斯幻境',
        keycard_room='', route_override='',
    )
    app = bagel_app.BagelApp(_operation('常规').ctx, config, None)
    app._map_layers = []
    app._red_tracker = SimpleNamespace(missing_names=('金摆件·招财纳福', '玄墨黑玉'))
    outcome = SimpleNamespace(
        success=True, status=BagelRouteWalker.STATUS_DONE, data=None,
    )
    walker = SimpleNamespace(
        execute=Mock(return_value=outcome), remember_turn_ratio=Mock(),
        ledger=None, survey_value=0, spawn=None, routes=[], last_map_id=None,
        card_swiped=False, pickup_presses=0, needs_backpack_organize=False,
        last_screenshot=None, last_screenshot_time=0,
    )
    factory = Mock(return_value=walker)
    factory.STATUS_DONE = BagelRouteWalker.STATUS_DONE
    factory.STATUS_ANCHOR_MISS = BagelRouteWalker.STATUS_ANCHOR_MISS
    monkeypatch.setattr(bagel_app, 'BagelRouteWalker', factory)
    result = app.run_flow()
    assert result.is_success
    kwargs = factory.call_args.kwargs
    assert kwargs['collect_quality'] == 'Z'
    assert kwargs['min_profit'] == 1234
    assert kwargs['missing_targets'] == ('金摆件·招财纳福', '玄墨黑玉')


def test_pending_value_prefers_container_delta_when_detail_ocr_is_100x(monkeypatch):
    from unittest.mock import Mock
    from zzz_od.application.bagel.operation import store as store_module

    op = BagelStoreSafe(SimpleNamespace())
    op._pending_item_value = 342_000
    op._pending_container_before = 34_200
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(store_module, 'read_container_value', lambda ctx, screen: 30_780)
    assert op._pending_observed_value() == 3_420
    op._pending_container_before = None
    op._pending_item_value = 3420
    assert op._pending_observed_value() == 3420
    op._pending_item_value = None
    op._pending_container_before = 8400
    monkeypatch.setattr(store_module, 'read_container_value', lambda ctx, screen: 5000)
    assert op._pending_observed_value() == 3400
