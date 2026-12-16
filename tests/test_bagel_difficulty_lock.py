import cv2
import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from test_bagel_entry_navigation import FIXTURES, _operation, _rows, real_ocr  # noqa: F401


def test_hazard_stops_at_locked_hard_real_ocr(real_ocr):
    op = _operation('高危')
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    screen = np.zeros((1080, 1920, 3), np.uint8)
    for name, x, y in [('title', 615, 195), ('lock', 930, 540)]:
        crop = cv2.imread(str(FIXTURES / f'difficulty-hard-{name}.png'))
        h, w = crop.shape[:2]
        screen[y:y+h, x:x+w] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    op.prepare_shortcut_entry = True
    for check in (op.open_hub, op.choose_difficulty, op.open_prepare):
        result = check()
        assert result.is_fail, result.status
        assert '雅努斯幻境·困难未解锁' in result.status and '高危' in result.status
        assert '首要委托' in result.status
    assert op.difficulty == '高危'
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('target', ['常规', '高危'])
def test_other_locked_tabs_do_not_block_available_selection(target):
    op = _operation(target)
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    _rows(op, [
        {'text': '雅努斯幻境', 'rect': [650, 210, 140, 30]},
        {'text': '推荐等级：LV.20', 'rect': [650, 290, 180, 30]},
        {'text': 'LOCKED', 'rect': [1340, 130, 120, 30]},
        {'text': 'LOCKED', 'rect': [290, 740, 120, 30]},
        {'text': '前往备战', 'rect': [1500, 900, 160, 30]},
    ])
    result = op.choose_difficulty()
    if target == '常规':
        assert result.is_success
        op.ctx.controller.btn_press.assert_not_called()
    else:
        assert result.result == R.WAIT
        op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)


def test_central_lock_without_reason_stops_before_rb():
    op = _operation('高危')
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    _rows(op, [
        {'text': '雅努斯幻境', 'rect': [650, 210, 140, 30]},
        {'text': '推荐等级：LV.40', 'rect': [650, 290, 180, 30]},
        {'text': 'BLOCKED', 'rect': [954, 562, 448, 107]},
    ])
    result = op.choose_difficulty()
    assert result.is_fail and result.status == '雅努斯幻境·困难未解锁，无法切换至高危'
    op.ctx.controller.btn_press.assert_not_called()
