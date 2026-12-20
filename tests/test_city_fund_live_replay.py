"""A fresh full header may recover a clipped OCR label, never stale selection."""
from types import SimpleNamespace

import cv2
import pytest
from pathlib import Path

from src.navigation.city_fund import selected_fund_tab
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.geometry.rectangle import Rect
from test_bagel_entry_navigation import real_ocr  # noqa: F401
from test_daily_menu_results import operation, fixture, CityFundApp


def test_level_tab_pulses_yellow_green_but_still_requires_one_highlight():
    op = operation(CityFundApp)
    rows = fixture(op, 'city-task-tab')
    op.last_screenshot[:110] = 0
    for label in ('等级回馈', '成长任务'):
        center = next(r.center for r in rows if r.data == label and r.center.y < 90)
        op.last_screenshot[center.y-22:center.y+22, center.x-65:center.x+65] = (142, 184, 5)
        if label == '等级回馈':
            assert selected_fund_tab(op) == label
            op.click_task()
            op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)
        else:
            assert selected_fund_tab(op) is None
            op.click_task()
            assert op.ctx.controller.btn_press.call_count == 1


def test_missing_tight_header_recovers_only_from_verified_wide_header():
    op = operation(CityFundApp)
    fixture(op, 'city-task-tab')
    read = op.ctx.ocr_service.get_ocr_result_list
    tight = Rect(1100, 15, 1850, 90)
    op.ctx.ocr_service.get_ocr_result_list = lambda image, rect, **kw: [] if rect == tight else read(image, rect, **kw)
    assert selected_fund_tab(op) == '成长任务'
    op.ctx.controller.btn_press.assert_not_called()


def test_no_header_or_ambiguous_highlight_never_reuses_previous_tab():
    op = operation(CityFundApp)
    fixture(op, 'city-task-tab')
    assert selected_fund_tab(op) == '成长任务'
    op.ctx.ocr_service.get_ocr_result_list = lambda **kw: []
    assert selected_fund_tab(op) is None
    op.ctx.controller.btn_press.assert_not_called()


def test_actual_claim_frame_keeps_same_safe_action_through_real_ocr(real_ocr):
    op = operation(CityFundApp)
    op.handle_init()
    image = Path(__file__).parents[1] / 'docs/live-test-evidence/2026-12-08/city-fund-unclaimed.jpg'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(image)), cv2.COLOR_BGR2RGB)
    op.ctx.ocr_service = OcrService(real_ocr)
    assert selected_fund_tab(op) == '成长任务'
    result = op.click_task_claim()
    assert op.ctx.controller.btn_press.call_count, result.status
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=.12)


@pytest.mark.parametrize('words', [['全部领严'], ['X', '领取'], ['Y', '全部领和'], ['X', '全部丢弃']])
def test_claim_all_rejects_unverified_action(words):
    from src.navigation.city_fund import claim_all_visible
    op = SimpleNamespace(last_screenshot=None, ctx=SimpleNamespace(ocr_service=SimpleNamespace(
        get_ocr_result_list=lambda **kwargs: [SimpleNamespace(data=word) for word in words])))
    assert not claim_all_visible(op, Rect(1550, 980, 1900, 1060))
