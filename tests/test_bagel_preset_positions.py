from types import SimpleNamespace

import numpy as np
from onedragon.base.geometry.rectangle import Rect

from src.navigation.bagel import match_preset_card, preset_cards


def _op_with_rows(entries):
    rows = [(text, Rect(x, y, x + width, y + height))
            for text, x, y, width, height in entries]
    op = SimpleNamespace(ctx=SimpleNamespace(
        controller=SimpleNamespace(frame_geometry=None),
        ocr_service=SimpleNamespace(),
    ))

    def read_rows(image, rect, **_):
        return [SimpleNamespace(data=text, center=box.center) for text, box in rows
                if rect.x1 <= box.x1 and box.x2 <= rect.x2
                and rect.y1 <= box.y1 and box.y2 <= rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read_rows
    return op


def test_preset_cards_keep_empty_physical_slot_before_recognized_card():
    op = _op_with_rows([
        ('方案甲', 100, 190, 100, 28), ('6600', 650, 220, 80, 30),
        # Physical slot 1 is empty and must remain represented.
        ('目标预设', 1640, 190, 150, 28), ('29500', 1770, 220, 100, 30),
    ])

    cards = preset_cards(op, np.zeros((1080, 1920, 3), dtype=np.uint8))

    assert cards == [('方案甲', '6600'), ('', ''), ('目标预设', '29500')]
    assert match_preset_card(cards, '目标预设') == 2


def test_duplicate_preset_name_hits_are_rejected_across_physical_slots():
    op = _op_with_rows([
        ('目标预设', 100, 190, 150, 28), ('6600', 650, 220, 80, 30),
        ('备用方案', 900, 190, 120, 28), ('29500', 1450, 220, 100, 30),
        ('目标预设', 1640, 190, 150, 28), ('18000', 1770, 220, 100, 30),
    ])

    cards = preset_cards(op, np.zeros((1080, 1920, 3), dtype=np.uint8))

    assert cards == [
        ('目标预设', '6600'), ('备用方案', '29500'), ('目标预设', '18000'),
    ]
    assert match_preset_card(cards, '目标预设') is None
