# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: tests/test_sell_safe.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""本局安全箱与撤离奖励的规划、弹窗核对与逐格点选测试。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
from onedragon.base.geometry.point import Point
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum
from onedragon.base.screen import screen_utils
from onedragon.utils import cv2_utils

from zzz_od.application.bagel.defs import DEFAULT_SELL_ITEMS, ITEM_QUALITIES
from zzz_od.application.bagel.operation import sell_safe
from zzz_od.application.bagel.operation.sell_safe import BagelSellSafeItems
from zzz_od.application.bagel.vision import item_vision, sale_preview
from zzz_od.application.bagel.vision.item_vision import ITEM_TYPE_OTHER, QUALITY_UNKNOWN, BagelSlotMark
from zzz_od.application.bagel.vision.sale_preview import (
    PREVIEW_CENTERS,
    SALE_CENTERS,
    PlannedSaleSlot,
    identify_preview_quality,
    is_sellable,
    verify_sale_preview,
)
from zzz_od.application.bagel.vision.slots import WAREHOUSE_REWARD_CENTERS, WAREHOUSE_SAFE_CENTERS

from .sale_frames import sale_frame

REPO_DIR = Path(__file__).resolve().parents[1] / 'fixtures' / 'bagel'
_IDLE = {'放入仓库', '批量出售', '返回研究站'}
_EMPTY_SELL = {'取消出售', '批量选择', '确认出售'}
_PENDING_SELL = {'取消出售', '取消选择', '确认出售'}
_PREVIEW = {'出售确认标题', '出售弹窗确认'}
_GAIN = {'出售获得标题', '出售获得货币', '出售获得确认'}


def _warehouse(title: str) -> Mock:
    """只替换左栏标题的 OCR 读数，格子、角标与品质仍从截图识别。"""
    ctx = Mock()
    ctx.ocr_service.get_ocr_result_list.return_value = [Mock(data=title, x=0, y=0)]
    return ctx


def _settle_screen() -> np.ndarray:
    return sale_frame('warehouse_after_settle')


def test_reward_only_sale_with_empty_safe() -> None:
    screen = _settle_screen()
    empty = sale_frame('warehouse_after_deposit')
    screen[830:960] = empty[830:960]
    plan = sale_preview.plan_safe_sale(_warehouse('撤离奖励'), screen, DEFAULT_SELL_ITEMS)
    assert plan is not None
    occupied, planned = plan
    assert [(s.center.tuple(), s.quality, s.item_type) for s in planned] == [((267, 230), 'A', '贵重物品')]
    assert occupied == (5,)


@pytest.mark.parametrize('title', ['背包(1/20)', 'Backpack (1/20)'])
def test_backpack_never_contributes_a_sale_slot(title: str) -> None:
    # 同一位置即使出现能卖的卡片也不能读作撤离奖励。
    ctx = _warehouse(title)
    plan = sale_preview.plan_safe_sale(ctx, _settle_screen(), DEFAULT_SELL_ITEMS)
    ctx.screen_loader.get_area.assert_called_once_with('贝果-仓库', '左栏首行标题')
    assert plan is not None
    assert plan[0] == (0, 1, 2, 3, 4)
    assert [s.index for s in plan[1]] == [0, 3, 4]


@pytest.mark.parametrize('title', ['', '撤离', '撤离奖励提示', 'Rewards', '背囊'])
def test_ambiguous_header_cannot_authorize_sale(title: str) -> None:
    assert sale_preview.plan_safe_sale(_warehouse(title), _settle_screen(), DEFAULT_SELL_ITEMS) is None


@pytest.mark.parametrize('title', ['撤离 奖励', 'Extraction Rewards', 'Evacuation Rewards'])
def test_mixed_sale_preserves_special_z_and_unknown_rewards(title: str) -> None:
    screen = _settle_screen()
    for center in WAREHOUSE_REWARD_CENTERS[1:]:
        x, y = center.tuple()
        screen[y - 60:y + 58, x - 50:x + 50] = screen[170:288, 217:317]
    # 模拟一排五件，依次为普通紫卡、切面钻石、Z 级、未知品质、未知角标。
    special = dict(item_vision._badge_templates())[item_vision.ITEM_TYPE_SPECIAL_REWARD]
    screen[170:196, 321:345] = special
    for center, color in zip(WAREHOUSE_REWARD_CENTERS[2:4], [(220, 45, 45), (100, 100, 100)], strict=True):
        x, y = center.tuple()
        screen[y - 28:y + 20, x - 36:x - 30] = color
        screen[y - 28:y + 20, x + 30:x + 36] = color
    screen[166:202, 627:667] = 0
    assert item_vision.identify_badge(screen, WAREHOUSE_REWARD_CENTERS[1]) == '特殊奖励'
    assert item_vision.identify_quality(screen, WAREHOUSE_REWARD_CENTERS[2]) == 'Z'
    assert item_vision.identify_quality(screen, WAREHOUSE_REWARD_CENTERS[3]) == QUALITY_UNKNOWN
    assert item_vision.identify_badge(screen, WAREHOUSE_REWARD_CENTERS[4]) == ITEM_TYPE_OTHER

    ctx = _warehouse(title)
    plan = sale_preview.plan_safe_sale(ctx, screen, DEFAULT_SELL_ITEMS)
    assert plan is not None and plan[0] == tuple(range(10))
    assert [s.index for s in plan[1]] == [0, 3, 4, 5]
    # 自定义允许卖安全箱的 Z 级贵重物品，也不能越过撤离奖励的保护。
    custom = sale_preview.plan_safe_sale(ctx, screen, ITEM_QUALITIES)
    assert custom is not None
    assert [s.index for s in custom[1]] == [0, 1, 2, 3, 4, 5]


def test_reward_ring_samples_only_the_measured_center() -> None:
    center = WAREHOUSE_REWARD_CENTERS[0]
    before = _settle_screen()
    after = before.copy()
    after[168:198, 289:319] = (255, 230, 0)
    after[177:189, 298:310] = before[177:189, 298:310]
    assert sale_preview.safe_slot_select_patch(after, center).shape == (12, 12, 3)
    assert not sale_preview.selection_patch_changed(before, after, center)
    after[183:186, 298:310] = (255, 230, 0)
    assert sale_preview.selection_patch_changed(before, after, center)


def test_selection_ignores_ring_pulse_but_detects_dim_check() -> None:
    """空圈变色不算选中，暗色勾号也能独立识别。"""
    center = WAREHOUSE_SAFE_CENTERS[2]
    y, x = np.ogrid[-16:16, -16:16]
    radius_sq = x * x + y * y
    ring = (radius_sq >= 10 ** 2) & (radius_sq <= 13 ** 2)
    base = np.zeros((1080, 1920, 3), dtype=np.uint8)
    cx, cy = center.x + 37, center.y - 48
    base[cy - 16:cy + 16, cx - 16:cx + 16][ring] = (255, 230, 0)
    pulse = base.copy()
    pulse[cy - 16:cy + 16, cx - 16:cx + 16][ring] = (140, 145, 0)
    assert not sale_preview.selection_patch_changed(base, pulse, center)

    selected = pulse.copy()
    for dx in range(-5, 6):
        dy = 3 - abs(dx + 2)
        selected[cy + dy - 1:cy + dy + 2, cx + dx] = (145, 155, 0)
    assert sale_preview.selection_patch_changed(pulse, selected, center)
    assert sale_preview.selection_patch_changed(base, selected, center)


def test_is_sellable_protects_unknown_and_other() -> None:
    """未认出角标（其他）或未知品质的物品一律保留，不进入本局出售清单。"""
    sell_items = {'贵重物品': ('C', 'B', 'A', 'S'), '其他': ('C', 'B', 'A', 'S', 'Z')}
    assert is_sellable(BagelSlotMark(0, Point(267, 897), 'S', '贵重物品'), sell_items) is True
    assert is_sellable(BagelSlotMark(0, Point(267, 897), 'Z', '贵重物品'), sell_items) is False
    assert is_sellable(BagelSlotMark(0, Point(267, 897), 'S', ITEM_TYPE_OTHER), sell_items) is False
    assert is_sellable(BagelSlotMark(0, Point(267, 897), QUALITY_UNKNOWN, '贵重物品'), sell_items) is False


def test_safe_sale_disk_uses_warehouse_badge_and_selected_quality() -> None:
    """用结算仓库实拍存盘和模拟的 Z 品质色带验证逐格筛选，默认不卖存盘。"""
    strip = cv2_utils.read_image(str(REPO_DIR / 'item_badges/maze_disk_samples.webp'))
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for center in WAREHOUSE_SAFE_CENTERS:
        x, y = center.x, center.y
        screen[y - 70:y + 60, x - 50:x + 50] = strip[:, 275:375]
    last = WAREHOUSE_SAFE_CENTERS[-1]
    x, y = last.x, last.y
    screen[y - 28:y + 20, x - 36:x - 30] = (220, 45, 45)
    screen[y - 28:y + 20, x + 30:x + 36] = (220, 45, 45)
    for items, expected in (
        (DEFAULT_SELL_ITEMS, []),
        ({'数据存盘': ('S',)}, [0, 1, 2, 3]),
        ({'数据存盘': ('Z',)}, [4]),
    ):
        plan = sale_preview.plan_safe_sale(_warehouse('背包(0/20)'), screen, items)
        assert plan is not None
        assert [slot.index for slot in plan[1]] == expected
        assert all(slot.item_type == '数据存盘' for slot in plan[1])


def test_preview_quality_and_verify_on_real_sell_confirm_archive() -> None:
    """在实机 1080p 归档图 sell_confirm.webp 上验证弹窗品质识别与分品质格数核对。"""
    screen = sale_frame('sell_confirm')
    assert screen is not None and screen.shape == (1080, 1920, 3)

    assert identify_preview_quality(screen, PREVIEW_CENTERS[0]) == 'Z'
    assert identify_preview_quality(screen, PREVIEW_CENTERS[1]) == 'A'

    planned_ok = (
        PlannedSaleSlot(0, WAREHOUSE_SAFE_CENTERS[0], 'Z', '贵重物品'),
        PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'A', '贵重物品'),
    )
    res_ok = verify_sale_preview(screen, planned_ok)
    assert res_ok.ok and res_ok.preview_count == 2

    # 只比较各品质格数，顺序不影响结果。
    assert verify_sale_preview(screen, (planned_ok[1], planned_ok[0])).ok

    # 数量不符（弹窗多出旧库存）必须拒绝
    res_extra = verify_sale_preview(screen, (planned_ok[0],))
    assert not res_extra.ok and '物品数不符' in res_extra.reason

    # 品质不符必须拒绝
    wrong_quality = (
        PlannedSaleSlot(0, WAREHOUSE_SAFE_CENTERS[0], 'S', '贵重物品'),
        planned_ok[1],
    )
    assert not verify_sale_preview(screen, wrong_quality).ok


def test_preview_counts_each_quality_in_mixed_sale() -> None:
    """同样三格、同样包含 S 和 A，也不能把两格 S 换成两格 A。"""
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    planned = (
        PlannedSaleSlot(0, SALE_CENTERS[0], 'S', '贵重物品'),
        PlannedSaleSlot(1, SALE_CENTERS[1], 'S', '数据存盘'),
        PlannedSaleSlot(5, SALE_CENTERS[5], 'A', '材料'),
    )
    for center, name in zip(PREVIEW_CENTERS[:3], ('yellow_preview', 'animated_preview', 'animated_preview'), strict=True):
        x, y = center.tuple()
        screen[y - 65:y + 65, x - 57:x + 57] = _sale_card(name)
    assert verify_sale_preview(screen, planned).ok
    x, y = PREVIEW_CENTERS[1].tuple()
    screen[y - 65:y + 65, x - 57:x + 57] = _sale_card('silver_preview')
    assert not verify_sale_preview(screen, planned).ok


def test_preview_qualities_across_warehouse_and_confirmation() -> None:
    """实拍安全箱的 Z 级泡面和上排的 A 级撤离奖励分别对应弹窗下标 0、1。"""
    warehouse = sale_frame('warehouse_after_settle')
    dialog = sale_frame('sell_confirm')
    plan = sale_preview.plan_safe_sale(_warehouse('撤离奖励'), warehouse, {'贵重物品': ('A', 'Z')})
    assert plan is not None and [slot.index for slot in plan[1]] == [2, 5]
    assert verify_sale_preview(dialog, plan[1][::-1]).ok


def test_same_quality_sale_uses_both_preview_rows() -> None:
    """把同一张实拍奖励卡和对应弹窗卡分别铺满两栏、两排，走完整图像核对。"""
    screen = _settle_screen()
    dialog = sale_frame('sell_confirm')
    source = screen[170:288, 217:317].copy()
    target = dialog[447:577, 641:755].copy()
    for center, preview in zip(SALE_CENTERS, PREVIEW_CENTERS[:10], strict=True):
        x, y = center.tuple()
        screen[y - 60:y + 58, x - 50:x + 50] = source
        x, y = preview.tuple()
        dialog[y - 65:y + 65, x - 57:x + 57] = target
    plan = sale_preview.plan_safe_sale(_warehouse('撤离奖励'), screen, DEFAULT_SELL_ITEMS)
    assert plan is not None and len(plan[1]) == 10
    assert verify_sale_preview(dialog, plan[1]).ok
    assert not verify_sale_preview(dialog, plan[1][:-1]).ok


def test_preview_requires_valid_frame_and_plan() -> None:
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    assert not verify_sale_preview(screen, ()).ok
    slot = PlannedSaleSlot(0, SALE_CENTERS[0], 'S', '贵重物品')
    assert not verify_sale_preview(screen[:-1], (slot,)).ok
    assert not verify_sale_preview(screen, (slot,) * 15).ok


class _SafeSaleHarness:
    """用真实节点和边回放 BagelSellSafeItems。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, planned: tuple[PlannedSaleSlot, ...], occupied_before: tuple[int, ...]) -> None:
        self.op = op = BagelSellSafeItems(Mock(), planned, occupied_before)
        op.ctx.run_context.is_context_running = True
        self.time: float = 0.0
        self.warehouse_text: str = '全部(216/280)'
        self.gain_text: str = '320000'
        self.occupied: tuple[int, ...] | None = occupied_before
        self.changed_slots: set[int] = set()
        self.preview_qualities = [slot.quality for slot in planned]
        self.area_clicks: list[str] = []
        self.point_clicks: list[Point] = []
        self.shots = Mock()

        monkeypatch.setattr(sell_safe, 'sale_occupied_indices', lambda *_: self.occupied)
        monkeypatch.setattr(
            sell_safe,
            'read_area',
            lambda *args: self.warehouse_text if args[-1] == '仓库数量' else self.gain_text,
        )
        monkeypatch.setattr(
            sell_safe,
            'selection_patch_changed',
            lambda _before, _after, center: any(
                center == SALE_CENTERS[idx] for idx in self.changed_slots
            ),
        )
        # 只模拟弹窗图像读数，格数和品质的判断走正式核对逻辑。
        monkeypatch.setattr(
            sale_preview, 'slot_occupied', lambda _, center: center in PREVIEW_CENTERS[:len(self.preview_qualities)],
        )
        monkeypatch.setattr(
            sale_preview, 'identify_preview_quality', lambda _, center: self.preview_qualities[PREVIEW_CENTERS.index(center)],
        )
        monkeypatch.setattr('zzz_od.application.bagel.screenshot.save_screenshot', self.shots)
        monkeypatch.setattr(BagelSellSafeItems, 'operation_usage_time', property(lambda _: self.time))
        # 保留框架的 until_find_all 和节点转移逻辑，只替换图像识别、点击与点击前等待。
        monkeypatch.setattr('onedragon.base.operation.operation.time.sleep', lambda _: None)
        monkeypatch.setattr(screen_utils, 'find_and_click_area', self._click_area)
        monkeypatch.setattr(screen_utils, 'find_area', self._find_area)
        monkeypatch.setattr(sell_safe, 'warehouse_button_center', lambda _, name: name if name in self.visible else None)
        op.ctx.screen_loader.get_area.return_value.goto_list = []
        op.ctx.controller.click.side_effect = self._click_point
        op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
        op.need_check_game_win = False
        op._init_network()

    def _find_area(self, area_name: str, **_kwargs) -> screen_utils.FindAreaResultEnum:
        return screen_utils.FindAreaResultEnum.TRUE if area_name in self.visible else screen_utils.FindAreaResultEnum.FALSE

    def _click_area(self, area_name: str, **_kwargs) -> screen_utils.OcrClickResultEnum:
        assert area_name in self.visible
        self.area_clicks.append(area_name)
        return screen_utils.OcrClickResultEnum.OCR_CLICK_SUCCESS

    def open_sell(self) -> None:
        assert self.step(_IDLE).result == OperationRoundResultEnum.WAIT
        assert self.step(_EMPTY_SELL).is_success

    def open_preview(self) -> None:
        self.open_sell()
        assert self.step(_EMPTY_SELL).result == OperationRoundResultEnum.WAIT
        for i, slot in enumerate(self.op.planned, 1):
            self.changed_slots.add(slot.index)
            selected = self.step(_PENDING_SELL)
            assert not selected.is_fail and selected.is_success == (i == len(self.op.planned))
        assert self.step(_PENDING_SELL).result == OperationRoundResultEnum.WAIT
        assert self.step(_PREVIEW).is_success

    def _click_point(self, point: Point | str) -> bool:
        if isinstance(point, str):
            self.area_clicks.append(point)
        else:
            self.point_clicks.append(point)
        return True

    def step(self, visible: set[str], delta: float = 0.5):
        op = self.op
        self.time += delta
        op.last_screenshot_time = self.time
        self.visible = visible
        op._has_area = visible.__contains__  # type: ignore[method-assign]
        result = op._current_node.op_method(op)
        if result.is_success:
            op._current_node = op._get_next_node(result)
            op._reset_status_for_new_node()
        return result


def test_slow_sell_bar_does_not_toggle_selected_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '战术棱镜')
    h = _SafeSaleHarness(monkeypatch, (slot,), occupied_before=(0, 1))
    assert h.step(_IDLE).result == OperationRoundResultEnum.WAIT
    for _ in range(4):
        assert h.step(set()).result == OperationRoundResultEnum.RETRY
    assert h.step(_EMPTY_SELL).is_success
    assert not h.point_clicks
    assert h.step(_EMPTY_SELL).result == OperationRoundResultEnum.WAIT
    h.changed_slots.add(1)
    for visible in [set()] * 4 + [_EMPTY_SELL] * 4:
        assert h.step(visible).result == OperationRoundResultEnum.WAIT
    assert h.step(_PENDING_SELL).is_success
    assert h.point_clicks == [slot.center]


@pytest.mark.parametrize('change', ['pause', 'during_ocr', 'stopped', 'unrequested', 'changed', 'device'])
def test_modified_or_interrupted_sale_never_confirms(sale, monkeypatch, change):
    sale.open_preview()
    op = sale.op
    if change == 'pause':
        op.handle_pause()
    elif change == 'during_ocr':
        def pause(_, name):
            op.handle_pause()
            return name
        monkeypatch.setattr(sell_safe, 'warehouse_button_center', pause)
    elif change == 'stopped':
        op.ctx.run_context.is_context_running = False
    elif change == 'unrequested':
        op._preview_requested = False
    elif change == 'changed':
        op._selected.clear()
    elif change == 'device':
        op.ctx.controller.background_mode = True
    assert sale.step(_PREVIEW).is_fail
    assert '出售弹窗确认' not in sale.area_clicks


def test_sale_checkpoint_before_actual_confirmation(sale, monkeypatch):
    sale.open_preview()
    gate = Mock(return_value=True)
    monkeypatch.setattr(sell_safe.dry_run, 'checkpoint', gate)
    assert sale.step(_PREVIEW).status == '调试演练停止'
    gate.assert_called_once_with(sale.op, '贝果-出售')
    assert '出售弹窗确认' not in sale.area_clicks
    assert not sale.op._confirmation_sent


def test_delayed_preview_does_not_request_or_submit_sale_twice(sale):
    sale.open_sell()
    sale.step(_EMPTY_SELL)
    sale.changed_slots.add(1)
    assert sale.step(_PENDING_SELL).is_success
    for _ in range(3):
        assert sale.step(_PENDING_SELL).result == OperationRoundResultEnum.WAIT
    assert sale.area_clicks.count('确认出售') == 1
    assert sale.step(_PREVIEW).is_success
    assert sale.step(_PREVIEW, delta=0).result == OperationRoundResultEnum.WAIT
    assert sale.step(_PREVIEW).is_success
    for _ in range(3):
        assert sale.step(_PREVIEW).result == OperationRoundResultEnum.WAIT
    assert sale.area_clicks.count('出售弹窗确认') == 1


def test_rejected_confirmation_does_not_retry(sale):
    sale.open_preview()
    sale.op.ctx.controller.click.side_effect = None
    sale.op.ctx.controller.click.return_value = False
    sale.op.ctx.controller.click.reset_mock()
    assert sale.step(_PREVIEW).is_fail
    assert sale.step(_PREVIEW).is_fail
    sale.op.ctx.controller.click.assert_called_once_with('出售弹窗确认')


def test_unchanged_slot_can_retry_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '战术棱镜')
    h = _SafeSaleHarness(monkeypatch, (slot,), occupied_before=(1,))
    h.open_sell()
    h.step(_EMPTY_SELL)
    h.step(_EMPTY_SELL, delta=1.6)
    assert h.point_clicks == [slot.center, slot.center]


def test_sell_safe_items_happy_path_keeps_old_stock_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅点选计划中的 2 个安全箱格、弹窗 1 对 1 通过后确认，保留格与右侧仓库旧库存零变动。"""
    planned = (
        PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '战术棱镜'),
        PlannedSaleSlot(2, WAREHOUSE_SAFE_CENTERS[2], 'A', '贵重物品'),
    )
    h = _SafeSaleHarness(monkeypatch, planned, occupied_before=(0, 1, 2, 3))

    h.open_sell()
    assert h.area_clicks == ['批量出售']

    # 点第 1 个计划格并核对选中态
    first_wait = h.step(_EMPTY_SELL)
    assert not first_wait.is_success and not first_wait.is_fail
    assert h.point_clicks == [WAREHOUSE_SAFE_CENTERS[1]]
    h.changed_slots.add(1)
    second_wait = h.step(_PENDING_SELL)
    assert not second_wait.is_success and not second_wait.is_fail
    assert h.point_clicks == [WAREHOUSE_SAFE_CENTERS[1], WAREHOUSE_SAFE_CENTERS[2]]
    h.changed_slots.add(2)
    assert h.step(_PENDING_SELL).is_success  # 点选完成

    assert h.step(_PENDING_SELL).result == OperationRoundResultEnum.WAIT  # 点击确认出售
    assert h.step(_PREVIEW).is_success  # 确认弹窗已出现
    assert h.step(_PREVIEW).is_success  # 核对通过并确认出售弹窗
    assert h.area_clicks[-2:] == ['确认出售', '出售弹窗确认']

    gain_wait = h.step(_GAIN)
    assert not gain_wait.is_success and not gain_wait.is_fail
    assert h.area_clicks[-1] == '出售获得确认'
    # 模拟售出后：格 1、2 清空，保留格 0、3 仍在，仓库旧库存 216 不变
    h.occupied = (0, 3)
    done = h.step(_IDLE)
    assert done.is_success and done.status == BagelSellSafeItems.STATUS_DONE
    assert done.data == {'sale_coins': 320000, 'sold_count': 2}
    h.shots.assert_not_called()


@pytest.fixture
def sale(monkeypatch: pytest.MonkeyPatch) -> _SafeSaleHarness:
    slot = PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '贵重物品')
    return _SafeSaleHarness(monkeypatch, (slot,), occupied_before=(0, 1))


@pytest.mark.parametrize('qualities', [['S', 'S'], ['A'], [QUALITY_UNKNOWN], []])
def test_preview_count_or_quality_mismatch_stops_on_second_frame(
    sale: _SafeSaleHarness, qualities: list[str],
) -> None:
    sale.open_preview()
    sale.preview_qualities = qualities
    assert sale.step(_PREVIEW).result == OperationRoundResultEnum.WAIT
    assert '出售弹窗确认' not in sale.area_clicks
    sale.shots.assert_not_called()
    failed = sale.step(_PREVIEW)
    assert failed.is_fail and '拒绝确认出售' in failed.status
    assert '出售弹窗确认' not in sale.area_clicks
    sale.shots.assert_called_once()
    assert sale.shots.call_args.args[-1] == 'BagelSalePreviewMismatch'


def test_preview_recheck_requires_new_frame(sale: _SafeSaleHarness) -> None:
    sale.open_preview()
    sale.preview_qualities = ['A']
    assert sale.step(_PREVIEW).result == OperationRoundResultEnum.WAIT
    assert sale.step(_PREVIEW, delta=0).result == OperationRoundResultEnum.WAIT
    sale.preview_qualities = ['S']
    assert sale.step(_PREVIEW, delta=0).result == OperationRoundResultEnum.WAIT
    assert '出售弹窗确认' not in sale.area_clicks
    assert sale.step(_PREVIEW).is_success
    assert sale.area_clicks.count('出售弹窗确认') == 1


def test_preview_fade_in_recovers_on_second_frame(sale: _SafeSaleHarness) -> None:
    sale.open_preview()
    sale.preview_qualities = []
    assert sale.step(_PREVIEW).result == OperationRoundResultEnum.WAIT
    sale.preview_qualities = ['S']
    assert sale.step(_PREVIEW).is_success
    assert sale.area_clicks.count('出售弹窗确认') == 1
    sale.shots.assert_not_called()


@pytest.mark.parametrize('recover', [True, False])
@pytest.mark.parametrize('header', ['', '门禁卡(12/280)', '非全部(12/280)'])
def test_before_sale_rechecks_unreadable_count_once(sale: _SafeSaleHarness, recover: bool, header: str) -> None:
    sale.warehouse_text = header
    assert sale.step(_IDLE).result == OperationRoundResultEnum.RETRY
    assert not sale.area_clicks
    if recover:
        sale.warehouse_text = '全部(216/280)'
        sale.open_preview()
        assert sale.step(_PREVIEW).is_success
        # 售前复核不能占用售后等待安全箱刷新的机会。
        assert sale.step(_IDLE).result == OperationRoundResultEnum.RETRY
        sale.occupied = (0,)
        assert sale.step(_IDLE).is_success
        assert sale.area_clicks == ['批量出售', '确认出售', '出售弹窗确认']
    else:
        assert sale.step(_IDLE).is_fail
        assert not sale.area_clicks


def test_open_sell_overlapping_bars_still_lead_to_selection(sale: _SafeSaleHarness) -> None:
    """已点击后两套底栏同时命中，框架直接返回区域名，仍应进入点选。"""
    assert sale.step(_IDLE).result == OperationRoundResultEnum.WAIT
    assert sale.step(_IDLE | _EMPTY_SELL).status == '批量出售'
    assert sale.step(_EMPTY_SELL).result == OperationRoundResultEnum.WAIT
    assert sale.area_clicks == ['批量出售']
    assert sale.point_clicks == [WAREHOUSE_SAFE_CENTERS[1]]


@pytest.mark.parametrize(('count', 'safe'), [('', (0,)), ('门禁卡(216/280)', (0,)), ('全部(216/300)', (0,)), ('全部(216/280)', None), ('全部(216/280)', (0, 1))])
@pytest.mark.parametrize('recover', [True, False])
def test_after_sale_rechecks_warehouse_once(
    sale: _SafeSaleHarness, count: str, safe: tuple[int, ...] | None, recover: bool,
) -> None:
    sale.open_preview()
    assert sale.step(_PREVIEW).is_success
    assert sale.step(_GAIN).result == OperationRoundResultEnum.WAIT
    sale.warehouse_text, sale.occupied = count, safe
    assert sale.step(_IDLE).result == OperationRoundResultEnum.RETRY
    sale.shots.assert_not_called()
    if recover:
        sale.warehouse_text, sale.occupied = '全部(216/280)', (0,)
        assert sale.step(_IDLE).is_success
        sale.shots.assert_not_called()
    else:
        assert sale.step(_IDLE).is_fail
        sale.shots.assert_called_once()
        assert sale.shots.call_args.args[-1] == 'BagelSalePreview'
    assert sale.area_clicks == ['批量出售', '确认出售', '出售弹窗确认', '出售获得确认']


def test_sell_safe_fails_if_unintended_slot_changes_or_warehouse_shrinks(monkeypatch: pytest.MonkeyPatch) -> None:
    """点选期间其他格子意外变化、或出售后右侧仓库旧库存减少，均立即失败。"""
    planned = (PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '战术棱镜'),)
    h1 = _SafeSaleHarness(monkeypatch, planned, occupied_before=(0, 1))
    h1.open_sell()
    wait_res1 = h1.step(_EMPTY_SELL)
    assert not wait_res1.is_success and not wait_res1.is_fail
    h1.changed_slots.update({0, 1})  # 保留格 0 意外被选中
    failed_sel = h1.step(_PENDING_SELL)
    assert failed_sel.is_fail and '意外变化' in failed_sel.status

    h2 = _SafeSaleHarness(monkeypatch, planned, occupied_before=(0, 1))
    h2.open_preview()
    assert h2.step(_PREVIEW).is_success
    # 即使安全箱也没刷新，仓库占用下降仍优先立即停止。
    h2.warehouse_text = '全部(215/280)'  # 旧库存意外减少 1
    failed_wh = h2.step(_IDLE)
    assert failed_wh.is_fail and '仓库占用下降' in failed_wh.status
    h2.shots.assert_called_once()


def test_selection_must_still_match_before_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """待售底栏仍在，但已选格被替换时不能继续点确认。"""
    planned = (PlannedSaleSlot(1, WAREHOUSE_SAFE_CENTERS[1], 'S', '战术棱镜'),)
    h = _SafeSaleHarness(monkeypatch, planned, occupied_before=(0, 1))
    h.open_sell()
    h.step(_EMPTY_SELL)
    h.changed_slots.add(1)
    assert h.step(_PENDING_SELL).is_success
    h.changed_slots = {0}
    assert h.step(_PENDING_SELL).is_fail
    assert h.area_clicks == ['批量出售']


def test_unrequested_preview_cannot_bypass_final_selection_check(sale: _SafeSaleHarness) -> None:
    sale.open_sell()
    sale.step(_EMPTY_SELL)
    sale.changed_slots.add(1)
    assert sale.step(_PENDING_SELL).is_success
    assert sale.step(_PREVIEW).is_fail
    assert sale.area_clicks == ['批量出售']


@pytest.mark.parametrize('indices', [(5,), (1, 5), tuple(range(10))])
def test_sell_across_both_rows(monkeypatch: pytest.MonkeyPatch, indices: tuple[int, ...]) -> None:
    planned = tuple(PlannedSaleSlot(i, SALE_CENTERS[i], 'A', '贵重物品') for i in indices)
    before = (5,) if indices == (5,) else tuple(range(10))
    h = _SafeSaleHarness(monkeypatch, planned, before)
    h.open_preview()
    assert h.point_clicks == [SALE_CENTERS[i] for i in indices]
    assert h.step(_PREVIEW).is_success
    h.occupied = tuple(i for i in before if i not in indices)
    result = h.step(_IDLE)
    assert result.is_success and result.data['sold_count'] == len(indices)
    assert h.area_clicks == ['批量出售', '确认出售', '出售弹窗确认']


@pytest.mark.parametrize('stage', ['打开前', '点选前', '点选中', '确认前'])
def test_reward_row_must_still_be_present(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    """连格子也保持原样，仅改变首行标题，模拟背包替换奖励栏。"""
    screen = _settle_screen()
    ctx = _warehouse('撤离奖励')
    before, planned = sale_preview.plan_safe_sale(ctx, screen, DEFAULT_SELL_ITEMS)
    h = _SafeSaleHarness(monkeypatch, planned, before)
    monkeypatch.setattr(sell_safe, 'sale_occupied_indices', lambda *_: sale_preview.sale_occupied_indices(ctx, screen))
    if stage != '打开前':
        h.open_sell()
    if stage in ('点选中', '确认前'):
        h.step(_EMPTY_SELL)
        for slot in planned:
            h.changed_slots.add(slot.index)
            if stage == '点选中' and slot == planned[-2]:
                break
            h.step(_PENDING_SELL)
    ctx.ocr_service.get_ocr_result_list.return_value[0].data = '背包(1/20)'
    visible = {'打开前': _IDLE, '点选前': _EMPTY_SELL}.get(stage, _PENDING_SELL)
    assert h.step(visible).is_fail
    assert '确认出售' not in h.area_clicks
    if stage != '确认前':
        assert WAREHOUSE_REWARD_CENTERS[0] not in h.point_clicks


@pytest.mark.parametrize(('target', 'other'), [(0, 5), (5, 0)])
@pytest.mark.parametrize('before_confirm', [False, True])
def test_other_row_changed_blocks_sale(
    monkeypatch: pytest.MonkeyPatch, target: int, other: int, before_confirm: bool,
) -> None:
    slot = PlannedSaleSlot(target, SALE_CENTERS[target], 'A', '贵重物品')
    h = _SafeSaleHarness(monkeypatch, (slot,), (0, 5))
    h.open_sell()
    h.step(_EMPTY_SELL)
    h.changed_slots.add(target)
    if before_confirm:
        assert h.step(_PENDING_SELL).is_success
    h.changed_slots.add(other)
    assert h.step(_PENDING_SELL).is_fail
    assert h.area_clicks == ['批量出售']


@pytest.mark.parametrize('after', [(0, 5, 6), (0, 5), (0,), (6,), None])
def test_partial_reward_sale_rejects_missing_or_shifted_items(
    monkeypatch: pytest.MonkeyPatch, after: tuple[int, ...] | None,
) -> None:
    slot = PlannedSaleSlot(5, SALE_CENTERS[5], 'A', '贵重物品')
    h = _SafeSaleHarness(monkeypatch, (slot,), (0, 5, 6))
    h.open_preview()
    assert h.step(_PREVIEW).is_success
    h.occupied = after  # 保留格必须仍为 (0, 6)，不能只看剩余数量。
    assert h.step(_IDLE).result == OperationRoundResultEnum.RETRY
    assert h.step(_IDLE).is_fail
    h.shots.assert_called_once()
    assert h.point_clicks == [slot.center]


def _sale_card(name: str) -> np.ndarray:
    # run6 实拍，只保留单格像素。安全箱为 100×120，弹窗为 114×130。
    return cv2_utils.read_image(str(REPO_DIR / 'sale' / f'{name}.png'))


@pytest.mark.parametrize(('source', 'target', 'accepted'), [
    ('yellow_2', 'yellow_preview', True),
    ('silver_2', 'silver_preview', True),
    ('silver_2', 'yellow_preview', True),
    ('yellow_2', 'silver_preview', True),
    ('yellow_4', 'yellow_preview', True),
    ('animated', 'animated_preview', True),
    ('animated', 'yellow_preview', False),
    ('silver_2', 'animated_preview', False),
])
def test_confirm_actual_sale_cards(
    monkeypatch: pytest.MonkeyPatch, source: str, target: str, accepted: bool,
) -> None:
    # 同品质换图案、堆叠件数变化不再拦截，跨品质仍须拒绝。
    warehouse = _settle_screen()
    warehouse[837:957, 217:317] = _sale_card(source)
    items = {'贵重物品': ('S',)} if source == 'animated' else {'材料': ('A',)}
    occupied, slots = sale_preview.plan_safe_sale(_warehouse('背包'), warehouse, items)
    planned = tuple(slot for slot in slots if slot.index == 0)
    assert len(planned) == 1
    op = BagelSellSafeItems(Mock(), planned, occupied)
    op._warehouse_before = (216, 280)
    op._selected = set(op._planned_indices)
    op._preview_requested = True
    op.ctx.run_context.is_context_running = True
    op.last_screenshot = np.zeros_like(warehouse)
    op.last_screenshot[447:577, 509:623] = _sale_card(target)
    op.last_screenshot_time = 1
    click = op.ctx.controller.click
    monkeypatch.setattr(op, '_has_area', lambda _: True)
    monkeypatch.setattr(op, '_after_round_wait', Mock())
    monkeypatch.setattr(sell_safe, 'warehouse_button_center', lambda *_: '出售弹窗确认')
    monkeypatch.setattr(op, '_save_preview', Mock())
    monkeypatch.setattr(BagelSellSafeItems, 'operation_usage_time', property(lambda _: 1))
    info = Mock()
    monkeypatch.setattr(sell_safe.log, 'info', info)
    for _ in range(2):
        op.last_screenshot_time += 1
        result = op.confirm_sale_dialog()
        assert '匹配' not in (result.status or '')
        if result.is_success or result.is_fail:
            break
    assert result.is_success if accepted else result.is_fail
    assert click.call_count == int(accepted)
    assert '匹配' not in str(info.call_args_list)
