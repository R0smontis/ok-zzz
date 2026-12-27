"""撤离模式的离线回归：预设卡焦点、配置校验、锚点识别与撤离节点逻辑。"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.ocr.ocr_match_result import OcrMatchResult

from src.navigation.bagel import (
    match_preset_card, preset_cards, preset_focused_card, preset_page,
    preset_panel_visible,
)
from zzz_od.application.bagel.bagel_config import BagelConfig
from zzz_od.application.bagel.defs import MODE_EXTRACT
from zzz_od.application.bagel.operation.extract import (
    BagelExtract, anchor_prompt_visible, countdown_visible,
)
from zzz_od.application.bagel.operation.loadout import BagelChooseLoadout


FIXTURES = Path(__file__).parent / 'fixtures/bagel'


def _ocr_rows(op, ocr):
    rows = [(row['text'], Rect(row['rect'][0], row['rect'][1],
                               row['rect'][0] + row['rect'][2], row['rect'][1] + row['rect'][3]))
            for row in ocr]

    def read_rows(image, rect, **_):
        return [OcrMatchResult(1, box.x1, box.y1, box.width, box.height, data=text)
                for text, box in rows
                if rect.x1 <= box.x1 and box.x2 <= rect.x2 and rect.y1 <= box.y1 and box.y2 <= rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read_rows


def _preset_screen():
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p12-preset-panel.png')), cv2.COLOR_BGR2RGB)
    data = json.loads((FIXTURES / 'p12-preset-panel.json').read_text(encoding='utf-8'))
    return screen, (data.get('result', data))['ocr']


def _mock_op():
    op = Mock()
    op.ctx.controller.frame_geometry = {'source': [3024, 1898]}
    return op


# ── 预设面板识别（实机帧证据）────────────────────────────

def test_preset_focused_card_reads_card_zero_on_fixture():
    screen, ocr = _preset_screen()
    op = _mock_op()
    _ocr_rows(op, ocr)
    assert preset_panel_visible(op, screen)
    assert preset_page(op, screen) == (2, 5)
    assert preset_cards(op, screen) == [('0', '6600'), ('', '29500'), ('未命名方案', '')]
    assert preset_focused_card(op, screen) == 0


def test_preset_focus_absent_when_no_yellow_band():
    """没有高亮带的画面（取卡身不含顶缘的区域涂黑高亮带）读不出焦点。"""
    screen, ocr = _preset_screen()
    op = _mock_op()
    _ocr_rows(op, ocr)
    screen = screen.copy()
    screen[190:202, 60:810] = 40  # 涂掉第 0 卡的高亮带
    assert preset_focused_card(op, screen) is None


def test_match_preset_card_unique_hit_and_ambiguity():
    cards = [('跑刀套', '6600'), ('未命名方案', ''), ('跑刀备用', '100')]
    assert match_preset_card(cards, '跑刀套') == 0
    # 「跑刀」同时命中两张卡 → None（反幻觉护栏）
    assert match_preset_card(cards, '跑刀') is None
    assert match_preset_card(cards, '不存在的预设') is None


# ── 配置校验 ─────────────────────────────────────────

@pytest.mark.parametrize('preset', ['', '  ', '0'])
def test_extract_entry_uses_zero_checks_without_a_preset(monkeypatch, preset):
    from onedragon.base.operation.operation_base import OperationResult
    from test_bagel_entry_navigation import _operation
    from zzz_od.application.bagel import bagel_app

    config = BagelConfig(99, 'one_dragon')
    config.data.update(mode=MODE_EXTRACT, difficulty='常规', loadout_preset=preset, max_loadout_value=100)
    config.validate()
    app = bagel_app.BagelApp(_operation('常规').ctx, config, None)
    app.screenshot = Mock()
    app._after_round_wait = Mock()
    begin = Mock()
    begin.return_value.execute.return_value = OperationResult(False, '停止在备战页')
    monkeypatch.setattr(bagel_app, 'BagelEnter', begin)
    assert app.enter().is_fail
    assert begin.call_args.kwargs['loadout_preset'] == (preset.strip() or None)
    assert begin.call_args.kwargs['max_loadout_value'] == (100 if preset.strip() else 0)
    assert app._extraction_budget().threshold == 420


def test_corrupted_preset_does_not_silently_start_empty():
    config = BagelConfig(99, 'one_dragon')
    config.data.update(mode=MODE_EXTRACT, difficulty='常规', loadout_preset=0)
    with pytest.raises(ValueError, match='预设组合名称必须是文本'):
        config.validate()


@pytest.mark.parametrize('limit', [True, -1, 1000000, '100', 100.0])
def test_extract_rejects_invalid_loadout_limit(limit):
    config = BagelConfig(99, 'one_dragon')
    config.data.update(mode=MODE_EXTRACT, difficulty='常规', loadout_preset='2', max_loadout_value=limit)
    with pytest.raises(ValueError, match='预设装备总价上限'):
        config.validate()


def test_extract_difficulty_restriction():
    """撤离模式只允许常规/困难：MODE_DIFFICULTIES 不含高危。"""
    from zzz_od.application.bagel.defs import MODE_DIFFICULTIES
    assert '高危' not in MODE_DIFFICULTIES[MODE_EXTRACT]
    assert set(MODE_DIFFICULTIES[MODE_EXTRACT]) == {'常规', '困难'}


def test_extraction_budget_constants_exist():
    from zzz_od.application.bagel.defs import (
        EXTRACTION_CLOSES_AT, EXTRACT_HOLD_SECONDS, EXTRACTION_MARGIN_SECONDS,
    )
    assert EXTRACTION_CLOSES_AT['常规'] == 300
    assert EXTRACTION_CLOSES_AT['困难'] == 300
    assert EXTRACTION_MARGIN_SECONDS == 120
    assert EXTRACT_HOLD_SECONDS == 4.0


# ── 锚点提示与倒计时识别 ──────────────────────────────

def _ctx_with_rows(rows_by_rect):
    """ctx 桩：get_ocr_result_list 按 rect 返回预置行。"""
    ctx = Mock()

    def read_rows(image, rect, **_):
        matched = []
        for box, text in rows_by_rect:
            if rect.x1 <= box[0] and box[2] <= rect.x2 and rect.y1 <= box[1] and box[3] <= rect.y2:
                matched.append(SimpleNamespace(data=text))
        return matched

    ctx.ocr_service.get_ocr_result_list = read_rows
    return ctx


def test_anchor_prompt_visible_with_exact_text():
    # 提示行在交互提示区 (1285,440)-(1660,740) 内
    ctx = _ctx_with_rows([
        ((1300, 500, 1600, 540), '长按 LT / A [图标] 撤离锚点·高塔'),
    ])
    assert anchor_prompt_visible(ctx, None) is True


@pytest.mark.parametrize('confusion', ['锁', '错', '销'])
def test_anchor_prompt_visible_with_ocr_misread(confusion):
    """低分辨率 OCR 会把「锚」误读为「锁」或「错」，其他字仍须匹配。"""
    ctx = _ctx_with_rows([
        ((1300, 500, 1600, 540), f'长按 A 撤离{confusion}点·高塔'),
    ])
    assert anchor_prompt_visible(ctx, None) is True

@pytest.mark.parametrize('text', ['撤离点', '前往撤离点位'])
def test_anchor_prompt_invisible_for_generic_extraction_text(text):
    ctx = _ctx_with_rows([((1300, 500, 1600, 540), text)])
    assert anchor_prompt_visible(ctx, None) is False


@pytest.mark.parametrize('text', [
    '撤离任务锚点', '撤离锚点·高塔 已关闭', '消耗门禁卡 撤离锚点', '付费撤离锚点',
    '前往撤离锚点', '撤离锚点·高塔 2000', '撤离锚点·高塔 票价', '撤离锚点·高塔 需要车票',
    '撤离锚点·高塔 扣款', '撤离锚点·高塔 收费', '撤离锚点·高塔 使用道具', '撤离锚点·高塔 1/1',
    '撤离锚点·高塔需交费', '撤离锚点·高塔费用不足', '撤离锚点·高塔需要材料', '撤离锚点·高塔缴费',
    '撤离销点·巴哈姆特仓库已关闭', '撤离销点·巴哈姆特仓库 2000', '付费撤离销点·仓库',
])
def test_anchor_prompt_rejects_other_or_unavailable_interactions(text):
    ctx = _ctx_with_rows([((1300, 500, 1600, 540), text)])
    assert not anchor_prompt_visible(ctx, None)


def test_anchor_ocr_from_native_video_frame():
    ctx = _ctx_with_rows([((1300, 500, 1600, 540), '撤商锁点·巴哈姆特仓库')])
    assert anchor_prompt_visible(ctx, None)


def test_anchor_prompt_invisible_for_container_prompt():
    ctx = _ctx_with_rows([
        ((1300, 500, 1600, 540), '按 F 开启容器'),
    ])
    assert anchor_prompt_visible(ctx, None) is False


def test_countdown_visible_title_and_subtitle():
    ctx = _ctx_with_rows([
        ((830, 190, 1070, 225), '锚点激活倒计时：3'),
    ])
    assert countdown_visible(ctx, None) is True
    ctx2 = _ctx_with_rows([
        ((826, 231, 1078, 253), '倒计时结束后可通过锚点撤离'),
    ])
    assert countdown_visible(ctx2, None) is True
    ctx3 = _ctx_with_rows([])
    assert countdown_visible(ctx3, None) is False


@pytest.mark.parametrize('text', [
    '锁点激活倒计时：3', '错点 激活 倒计时 2', '铺点激活倒计时：1',
    '撤离倒计时: 3', '撤离倒计时：1', '锁点激酒倒计时：3',
    '倒计时结束后可通过锁点撤离', '倒计时结束后可通过错点撤离',
])
def test_countdown_accepts_known_anchor_confusions(text):
    assert countdown_visible(_ctx_with_rows([((830, 190, 1070, 225), text)]), None)


@pytest.mark.parametrize('text', [
    '倒计时：3', '装置激活倒计时：3', '据点激活倒计时', '锚点未激活倒计时',
    '倒计时结束后可通过传送门撤离', '倒计时结束后可通过锚点传送',
    '撤离倒计时：30', '撤离倒计时未开始', '关闭撤离倒计时：3',
    '锚点激活倒计时：30', '锚点激活倒计时81', '锚点激活倒计时未开始', '取消锚点激活倒计时：3',
    '倒计时结束后可通过锚点撤离已失效',
])
def test_countdown_rejects_unrelated_messages(text):
    assert not countdown_visible(_ctx_with_rows([((830, 190, 1070, 225), text)]), None)


@pytest.mark.parametrize('second', ['倒计时结束后司通过锚点撤离', '倒计时结束后可通过锚点撤离已失效', ''])
def test_faded_subtitle_alone_is_not_enough(second):
    ctx = Mock()
    ctx.ocr_service.get_ocr_result_list.side_effect = [
        [SimpleNamespace(data='倒计时结束后司通过锚点撤离')], [SimpleNamespace(data=second)],
    ]
    assert not countdown_visible(ctx, np.zeros((1080, 1920, 3), np.uint8))
    assert ctx.ocr_service.get_ocr_result_list.call_count == 2


# ── BagelChooseLoadout 步进逻辑 ─────────────────────────

def _loadout_harness(monkeypatch, cards, focus, panel_visible=True, prepare=False):
    """可控的预设面板环境：固定的卡片读数与焦点读数（测试内可再覆盖为动态）。

    Returns:
        (loadout, op, presses)：presses 记录所有手柄按键。
    """
    import src.navigation.bagel as nav
    ctx = Mock()
    ctx.controller.frame_geometry = {'source': [3024, 1898]}
    ctx.controller.background_mode = True
    ctx.game_config.background_gamepad_type = 'xbox'
    presses = []

    def fake_press(ctx_arg, button, duration=.12):
        presses.append((button, duration))
        return True

    monkeypatch.setattr('src.controls.gamepad.press', fake_press)
    monkeypatch.setattr(nav, 'preset_panel_visible', lambda op, screen: panel_visible)
    monkeypatch.setattr(nav, 'preset_cards', lambda op, screen: cards)
    monkeypatch.setattr(nav, 'preset_focused_card', lambda op, screen: focus)
    monkeypatch.setattr(nav, 'prepare_visible', lambda op, screen: prepare)

    op = Mock()
    op.ctx = ctx
    loadout = BagelChooseLoadout(ctx, '跑刀套')
    return loadout, op, presses


def test_loadout_no_match_without_verified_layout_stops_without_input(monkeypatch):
    """没有可核验的画面/焦点布局时不能盲翻页，也不按 A。"""
    loadout, op, presses = _loadout_harness(
        monkeypatch,
        [('未命名方案', '6600'), ('备用', '100'), ('第三套', '200')],
        0,
    )
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and outcome != 'done'
    assert '翻页' in outcome
    assert presses == []  # 没有发出任何按键，特别是没有 ls_right


def test_loadout_incomplete_names_stop_even_with_unique_hit(monkeypatch):
    """有卡名称读不出（空串）时视野不完整：即使目标唯一命中也停止。"""
    loadout, op, presses = _loadout_harness(
        monkeypatch,
        [('跑刀套', '6600'), ('', '29500'), ('未命名方案', '')],
        0,
    )
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and outcome != 'done'
    assert '视野不完整' in outcome or '读不出' in outcome
    assert ('a', .12) not in presses


def test_loadout_verified_focus_presses_a(monkeypatch):
    """当帧焦点核验在目标卡：立即按 A，不按 Y 或 LS。"""
    loadout, op, presses = _loadout_harness(
        monkeypatch,
        [('跑刀套', '6600'), ('备用', '100'), ('第三套', '200')],
        0,
    )
    outcome = loadout.step(op, None)
    assert outcome is None  # 按 A 后等待面板关闭
    assert presses == [('a', .12)]
    assert not any(btn in ('y', 'ls_right', 'ls_left') for btn, _ in presses)


@pytest.mark.parametrize('limit,allowed', [(0, True), (6600, True), (6599, False)])
def test_loadout_limit_checked_before_apply(monkeypatch, limit, allowed):
    loadout, op, presses = _loadout_harness(
        monkeypatch, [('跑刀套', '6600'), ('备用', '100'), ('第三套', '200')], 0,
    )
    loadout.max_value = limit
    result = loadout.step(op, None)
    if allowed:
        assert result is None and presses == [('a', .12)]
    else:
        assert '超过上限' in result and not presses and not loadout.applied_value


def test_loadout_direction_step_stalled_aborts(monkeypatch):
    """焦点未移动时终止，迟到的焦点变化不能触发应用。"""
    cards = [('备用', '100'), ('跑刀套', '6600'), ('第三套', '200')]
    state = {'focus': 0, 'cards': cards}
    loadout, op, presses = _loadout_harness(monkeypatch, cards, state['focus'])

    import src.navigation.bagel as nav
    # 焦点读数改为动态
    monkeypatch.setattr(nav, 'preset_focused_card', lambda op, screen: state['focus'])

    # 第 1 帧：焦点 0，目标卡 1 → 按 dpad_right
    outcome = loadout.step(op, None)
    assert outcome is None
    assert presses == [('dpad_right', .12)]

    # 第 2 帧：焦点不动（仍为 0）→ 步进失败，绝不再按
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and '不能移动卡焦点' in outcome
    state['focus'] = 1
    assert loadout.step(op, None) == outcome
    assert len(presses) == 1  # 没有第二次按键


@pytest.mark.parametrize('change', ['closed', 'moved', 'unreadable', 'value'])
def test_loadout_changed_panel_after_direction_aborts(monkeypatch, change):
    import src.navigation.bagel as nav
    cards = [('备用', '100'), ('第二套', '200'), ('跑刀套', '6600')]
    loadout, op, presses = _loadout_harness(monkeypatch, cards, 0)
    monkeypatch.setattr(nav, 'open_presets', Mock(side_effect=AssertionError('意外重开面板')))
    assert loadout.step(op, None) is None
    monkeypatch.setattr(nav, 'preset_focused_card', lambda *_: 1)
    if change == 'closed':
        monkeypatch.setattr(nav, 'preset_panel_visible', lambda *_: False)
    elif change == 'moved':
        cards[1], cards[2] = cards[2], cards[1]
    elif change == 'value':
        cards[2] = ('跑刀套', '9900')
    else:
        cards[0] = ('', '')
    error = loadout.step(op, None)
    assert error and '停止' in error
    assert loadout.step(op, None) == error
    assert presses == [('dpad_right', .12)]


def test_loadout_direction_step_unexpected_focus_aborts(monkeypatch):
    """方向步进后焦点跳到意外的卡：中止，绝不再按。"""
    cards = [('备用', '100'), ('跑刀套', '6600'), ('第三套', '200')]
    state = {'focus': 0}
    loadout, op, presses = _loadout_harness(monkeypatch, cards, 0)
    import src.navigation.bagel as nav
    monkeypatch.setattr(nav, 'preset_focused_card', lambda op, screen: state['focus'])

    outcome = loadout.step(op, None)
    assert presses == [('dpad_right', .12)]
    # 焦点跳到卡 2（跳格）→ 中止
    state['focus'] = 2
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and '意外' in outcome
    assert len(presses) == 1


def test_loadout_direction_step_unreadable_focus_aborts(monkeypatch):
    """方向步进后焦点高亮带读不出：中止，绝不再按。"""
    cards = [('备用', '100'), ('跑刀套', '6600'), ('第三套', '200')]
    state = {'focus': 0}
    loadout, op, presses = _loadout_harness(monkeypatch, cards, 0)
    import src.navigation.bagel as nav
    monkeypatch.setattr(nav, 'preset_focused_card', lambda op, screen: state['focus'])

    outcome = loadout.step(op, None)
    assert presses == [('dpad_right', .12)]
    state['focus'] = None
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and '读不出' in outcome
    assert len(presses) == 1


def test_loadout_multi_step_navigation_with_verification(monkeypatch):
    """逐步核验的多步导航：每步核验通过才按下一步，到目标卡按 A。"""
    cards = [('备用', '100'), ('中间', '200'), ('跑刀套', '6600')]
    state = {'focus': 0}
    loadout, op, presses = _loadout_harness(monkeypatch, cards, 0)
    import src.navigation.bagel as nav
    monkeypatch.setattr(nav, 'preset_focused_card', lambda op, screen: state['focus'])

    # 帧 1：焦点 0，目标 2 → 按 dpad_right
    assert loadout.step(op, None) is None
    assert presses == [('dpad_right', .12)]
    # 帧 2：焦点核验到 1（步进通过）→ 同一帧继续：焦点 1 != 目标 2 → 再按 dpad_right
    state['focus'] = 1
    assert loadout.step(op, None) is None
    assert presses == [('dpad_right', .12), ('dpad_right', .12)]
    # 帧 3：焦点核验到 2（步进通过）→ 焦点 == 目标 → 按 A
    state['focus'] = 2
    assert loadout.step(op, None) is None
    assert presses[-1] == ('a', .12)
    assert loadout.applied_value == '6600'
    assert not any(btn in ('y', 'ls_right', 'ls_left') for btn, _ in presses)


def test_loadout_panel_close_alone_is_not_success(monkeypatch):
    """按 A 后面板关闭但备战页核验不上：不算成功，超时后失败。"""
    loadout, op, presses = _loadout_harness(
        monkeypatch,
        [('跑刀套', '6600'), ('备用', '100'), ('第三套', '200')],
        0,
        panel_visible=True, prepare=False,
    )
    import src.navigation.bagel as nav
    # 第 1 帧：面板在，焦点核验 → 按 A
    assert loadout.step(op, None) is None
    assert presses == [('a', .12)]
    # 面板关闭但备战页核验不上（可能有未知弹窗）
    monkeypatch.setattr(nav, 'preset_panel_visible', lambda op, screen: False)
    # 立即问：还在等待期，返回 None
    loadout._applied_at -= 0  # 保持时间
    outcome = loadout.step(op, None)
    assert outcome is None
    # 超时后：失败，不报成功
    loadout._applied_at -= 11
    outcome = loadout.step(op, None)
    assert isinstance(outcome, str) and outcome != 'done'


def test_loadout_panel_close_with_prepare_verified_is_done(monkeypatch):
    """按 A 后面板关闭且备战页正面核验可读：成功。"""
    loadout, op, presses = _loadout_harness(
        monkeypatch,
        [('跑刀套', '6600'), ('备用', '100'), ('第三套', '200')],
        0,
        panel_visible=True, prepare=False,
    )
    import src.navigation.bagel as nav
    assert loadout.step(op, None) is None
    assert presses == [('a', .12)]
    # 面板关闭 + 备战页核验通过
    monkeypatch.setattr(nav, 'preset_panel_visible', lambda op, screen: False)
    monkeypatch.setattr(nav, 'prepare_visible', lambda op, screen: True)
    outcome = loadout.step(op, None)
    assert outcome == 'done'


def test_loadout_unique_match_guard():
    """同名目标命中两张卡时必须中止而不是猜。"""
    cards = [('跑刀套', ''), ('跑刀套', '')]
    assert match_preset_card(cards, '跑刀套') is None


# ── BagelExtract 节点逻辑 ──────────────────────────────

def _extract_op():
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.game_config.background_gamepad_type = 'xbox'
    op = BagelExtract(ctx)
    op.last_screenshot_time = 1.0
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    op.bagel_result = Mock(return_value=None)
    op._press_interact_hold = Mock(return_value=True)
    op._release_interact = Mock()
    op.round_wait = Mock(return_value='wait')
    op.round_retry = Mock(return_value='retry')
    return op


def test_resume_only_requires_a_stable_active_anchor():
    op = _extract_op()
    op._resume_only = True
    op.in_run_hud = Mock(return_value=False)
    _ocr_rows(op, [{'text': '撤离锚点·巴哈姆特仓库', 'rect': [1398, 582, 202, 26]}])
    assert op.hold_anchor() == 'retry'
    op.in_run_hud.return_value = True
    op.last_screenshot_time = 1.5
    assert op.hold_anchor() == 'wait'
    op.last_screenshot_time = 3.5
    assert op.hold_anchor() == 'wait'
    _ocr_rows(op, [{'text': '撤离锚点·高塔', 'rect': [1398, 582, 202, 26]}])
    op.last_screenshot_time = 4
    assert op.hold_anchor() == 'wait'
    op._press_interact_hold.assert_not_called()
    op.last_screenshot_time = 4.5
    assert op.hold_anchor() == 'wait'
    op._press_interact_hold.assert_called_once()


@pytest.mark.parametrize('title', ['VICTORY', 'DEFEAT', None])
def test_resume_only_rejects_an_inherited_result_or_countdown(monkeypatch, title):
    op = _extract_op()
    op._resume_only = True
    op.bagel_result.return_value = title
    monkeypatch.setattr('zzz_od.application.bagel.operation.extract.countdown_visible', lambda *a: True)
    result = op.hold_anchor()
    assert result.is_fail
    assert '本次未长按' in result.status
    op._press_interact_hold.assert_not_called()


def test_resume_only_skips_entry_and_warehouse(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from test_bagel_entry_navigation import _operation
    from zzz_od.application.bagel import bagel_app

    app = bagel_app.BagelApp(_operation('常规').ctx, BagelConfig(99, 'one_dragon'), None)
    app._after_round_wait = Mock()
    extract = Mock()
    extract.return_value.execute.return_value = OperationResult(True, '已到贝果结算')
    monkeypatch.setattr('zzz_od.application.bagel.operation.extract.BagelExtract', extract)
    monkeypatch.setattr(bagel_app.dry_run, 'resuming_anchor', lambda: True)
    assert app.check_ready().status == '仅接手撤离锚点'
    assert app.resume_anchor().is_success
    extract.assert_called_once_with(app.ctx, resume_only=True)
    monkeypatch.setattr(bagel_app.dry_run, 'resuming_anchor', lambda: False)
    assert app.resume_anchor().is_fail
    extract.assert_called_once()


def test_anchor_prompt_missing_during_battle_hands_over_to_clear(monkeypatch):
    """锚点被敌人锁定、交互提示消失时，不能只重试三次后放弃。"""
    op = _extract_op()
    op.combat = Mock()
    op.combat.in_battle.return_value = True
    _ocr_rows(op, [])
    result = op.hold_anchor()
    assert result.status == op.STATUS_CLEAR_BATTLE
    op.combat.in_battle.assert_called_once_with(op.last_screenshot)
    op.combat.fight.assert_not_called()


def test_anchor_prompt_ready_during_battle_hands_over_to_clear():
    """战斗中锚点提示仍然可见（且可能只显示 LT）时，必须先清场再长按。"""
    op = _extract_op()
    op.combat = Mock()
    op.combat.in_battle.return_value = True
    _ocr_rows(op, [{'text': '长按 LT 撤离锚点·巴哈姆特仓库', 'rect': [1300, 500, 280, 30]}])
    result = op.hold_anchor()
    assert result.status == op.STATUS_CLEAR_BATTLE
    op._press_interact_hold.assert_not_called()


def test_clear_battle_success_returns_to_anchor_verification():
    op = _extract_op()
    op.combat = Mock()
    op.combat.fight.return_value = 'cleared'
    op._game_in_foreground = Mock(return_value=True)
    result = op.clear_battle()
    assert result.status == '战斗已清场'
    op.combat.fight.assert_called_once_with(op, op._game_in_foreground, budget=None)


def test_clear_battle_shares_route_deadline_and_stops_at_cutoff():
    op = _extract_op()
    op.combat = Mock()
    op.budget = Mock()
    op.combat.fight.return_value = 'time-low'
    result = op.clear_battle()
    op.combat.fight.assert_called_once_with(op, op._game_in_foreground, budget=op.budget)
    assert result.is_fail and '时间不足' in result.status
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('interrupt', ['pause', 'stop'])
def test_interrupt_during_check_does_not_start_hold_or_new_battle(interrupt):
    op = _extract_op()
    op.combat = Mock()
    _ocr_rows(op, [{'text': '撤离锚点·高塔', 'rect': [1400, 500, 170, 30]}])

    def check(screen):
        setattr(op.ctx.run_context, f'is_context_{interrupt}', True)
        return interrupt == 'pause'

    op.combat.in_battle.side_effect = check
    result = op.hold_anchor()
    assert result == 'wait' if interrupt == 'pause' else result.is_fail
    op._press_interact_hold.assert_not_called()
    op.combat.fight.assert_not_called()


@pytest.mark.parametrize('outcome,success,status', [
    ('defeated', False, BagelExtract.STATUS_DEFEATED),
    ('extracted', True, '已到贝果结算'),
    ('unknown', False, '撤离前战斗结果未确认，保留现场'),
])
def test_anchor_battle_terminal_outcomes_do_not_resume_hold(outcome, success, status):
    op = _extract_op()
    op.combat = Mock()
    op.combat.fight.return_value = outcome
    result = op.clear_battle()
    assert result.is_success == success and result.status == status
    op._press_interact_hold.assert_not_called()


def test_clear_battle_timeout_keeps_scene():
    op = _extract_op()
    op.combat = Mock()
    op.combat.fight.return_value = 'timeout'
    op._game_in_foreground = Mock(return_value=True)
    result = op.clear_battle()
    assert result.is_fail
    assert '战斗超时' in result.status


def _extract_with_highlight():
    op = _extract_op()
    crop = cv2.imread(str(FIXTURES / 'prompt_pickup_over_safe.webp'))
    op.last_screenshot[430:760, 1260:1650] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    return op


@pytest.mark.parametrize('selected', [True, False])
def test_hold_checks_anchor_against_archived_row_highlight(selected):
    op = _extract_with_highlight()
    anchor_y, item_y = (555, 634) if selected else (634, 555)
    _ocr_rows(op, [
        {'text': '撤离锚点·高塔', 'rect': [1400, anchor_y - 15, 180, 30]},
        {'text': '诡异药粉', 'rect': [1400, item_y - 15, 140, 30]},
    ])
    if selected:
        assert op.hold_anchor() == 'wait'
        op._press_interact_hold.assert_called_once_with()
    else:
        assert op.hold_anchor() == 'retry'
        op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('holding', [False, True])
def test_two_highlights_do_not_fall_back_to_one_ocr_row(holding):
    op = _extract_with_highlight()
    _ocr_rows(op, [{'text': '撤离锚点·高塔', 'rect': [1400, 540, 180, 30]}])
    if holding:
        assert op.hold_anchor() == 'wait'
        op.last_screenshot_time += .2
    # 复制同一高亮，模拟第二行文字漏识别。
    op.last_screenshot[620:710] = op.last_screenshot[510:600]
    result = op.hold_anchor()
    if holding:
        assert result.status == op.STATUS_UNSAFE_ANCHOR
    else:
        assert result == 'retry'
    assert op._press_interact_hold.call_count == int(holding)
    assert op._release_interact.call_count == int(holding)


@pytest.mark.parametrize('left, right', [
    ('付', '费撤离'), ('需 消', '耗 1000'), ('支', '付'), ('已关', '闭'), ('无法', '撤离'),
])
@pytest.mark.parametrize('holding', [False, True])
def test_split_warning_stops_highlighted_anchor_even_if_boxes_are_out_of_order(left, right, holding):
    op = _extract_with_highlight()
    anchor = {'text': '撤离锚点·高塔', 'rect': [1400, 540, 180, 30]}
    if holding:
        _ocr_rows(op, [anchor])
        assert op.hold_anchor() == 'wait'
        op.last_screenshot_time += 0.1
    _ocr_rows(op, [
        {'text': right, 'rect': [1460, 613, 120, 30]},
        anchor,
        {'text': left, 'rect': [1400, 621, 50, 30]},
    ])
    result = op.hold_anchor()
    assert op._press_interact_hold.call_count == int(holding)
    assert op._release_interact.call_count == int(holding)
    assert result.status == op.STATUS_UNSAFE_ANCHOR


def test_split_warning_across_lines_rejects_even_without_highlight():
    op = _extract_op()
    _ocr_rows(op, [
        {'text': '耗 1000', 'rect': [1400, 572, 90, 30]},
        {'text': '撤离锚点·高塔 需消', 'rect': [1400, 540, 210, 30]},
    ])
    assert op.hold_anchor().status == op.STATUS_UNSAFE_ANCHOR
    op._press_interact_hold.assert_not_called()


def test_hold_rejects_highlight_when_ocr_position_is_missing():
    op = _extract_with_highlight()
    op.ctx.ocr_service = _ctx_with_rows([((1400, 540, 1580, 570), '撤离锚点')]).ocr_service
    assert op.hold_anchor() == 'retry'
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('labels', [
    ['撤离', '锚点·高塔'], ['撤离锚点·高塔', '撤商锁点·仓库'], ['撤离锚点·高塔 撤商锁点·仓库'],
    ['撤离锚点·高塔', ''],
])
def test_hold_needs_one_unambiguous_anchor_even_with_highlight(labels):
    op = _extract_with_highlight()
    _ocr_rows(op, [{'text': text, 'rect': [1400, 540 + i * 79, 245, 30]} for i, text in enumerate(labels)])
    assert op.hold_anchor() == 'retry'
    op._press_interact_hold.assert_not_called()


def test_hold_rejects_unconfirmed_focus_with_multiple_rows():
    op = _extract_op()
    _ocr_rows(op, [
        {'text': '撤离锚点', 'rect': [1400, 500, 160, 30]},
        {'text': '诡异药粉', 'rect': [1400, 580, 140, 30]},
    ])
    assert op.hold_anchor() == 'retry'
    op._press_interact_hold.assert_not_called()


def test_hold_rejects_separate_price_box_on_the_selected_row():
    op = _extract_with_highlight()
    _ocr_rows(op, [
        {'text': '撤离锚点·高塔', 'rect': [1400, 540, 160, 30]},
        {'text': '2000', 'rect': [1565, 540, 70, 30]},
    ])
    assert op.hold_anchor() == 'retry'
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('tail,expected', [('3', True), ('30', False)])
def test_countdown_requires_the_whole_line_when_seconds_are_split(tail, expected):
    op = _extract_op()
    rows = [{'text': '3', 'rect': [1041, 191, 15, 30]},
            {'text': '锚点激活倒计时：', 'rect': [830, 190, 210, 30]}]
    if tail == '30':
        rows.append({'text': '0', 'rect': [1056, 191, 15, 30]})
    _ocr_rows(op, rows)
    assert countdown_visible(op.ctx, op.last_screenshot) is expected


@pytest.mark.parametrize('after_timeout', [True, False])
def test_hold_requires_same_location_during_press_and_retry(monkeypatch, after_timeout):
    op = _extract_op()
    monkeypatch.setattr('zzz_od.application.bagel.operation.extract.time',
                        SimpleNamespace(monotonic=lambda: op.last_screenshot_time))
    _ocr_rows(op, [{'text': '撤商锁点·巴哈姆特仓库', 'rect': [1400, 500, 200, 30]}])
    assert op.hold_anchor() == 'wait'
    op.last_screenshot_time += 4 if after_timeout else .2
    _ocr_rows(op, [{'text': '撤离锚点·巴哈姆特仓库', 'rect': [1400, 500, 200, 30]}])
    assert op.hold_anchor() == 'wait'
    assert op._hold_retried is after_timeout
    op.last_screenshot_time += .5
    _ocr_rows(op, [{'text': '撤离锁点·风蚀公路', 'rect': [1400, 500, 200, 30]}])
    assert op.hold_anchor().status == op.STATUS_UNSAFE_ANCHOR
    op._release_interact.assert_called_once_with()
    op._press_interact_hold.assert_called_once_with()


@pytest.mark.parametrize('message', ['需消耗 1000', '打开容器', '门禁卡 1/1'])
def test_hold_stops_on_cost_or_changed_interaction(message):
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    assert op.hold_anchor() == 'wait'
    op.last_screenshot_time += 0.1
    _ocr_rows(op, [{'text': message, 'rect': [1400, 580, 180, 30]}])
    assert op.hold_anchor().status == op.STATUS_UNSAFE_ANCHOR
    op._press_interact_hold.assert_called_once_with()
    op._release_interact.assert_called_once_with()


@pytest.mark.parametrize('text, key', [
    ('长按 LT / A 撤离锚点·高塔', 'xbox_a'),
    ('长按 A 撤离锚点·高塔', 'xbox_a'),
    ('长按 LT 撤离锚点·高塔', 'xbox_lt'),
])
def test_gamepad_hold_uses_prompt_allowed_key(text, key):
    """提示只显示 LT（仅 LT 设置或战斗提示）时不能仍硬按 A。"""
    op = _extract_op()
    del op._press_interact_hold, op._release_interact
    op.ctx.controller.btn_press.return_value = True
    _ocr_rows(op, [{'text': text, 'rect': [1300, 500, 270, 30]}])
    assert op.hold_anchor() == 'wait'
    op.ctx.controller.btn_press.assert_called_once_with(key, press_time=None)


@pytest.mark.parametrize('selected, other, key', [
    ('长按 LT 撤离锚点·高塔', 'A 拾取', 'xbox_lt'),
    ('撤离锚点·高塔', 'LT 拾取', 'xbox_a'),
])
def test_gamepad_hold_only_reads_key_on_verified_highlight(selected, other, key):
    op = _extract_with_highlight()
    del op._press_interact_hold, op._release_interact
    _ocr_rows(op, [
        {'text': selected, 'rect': [1350, 540, 270, 30]},
        {'text': other, 'rect': [1400, 619, 140, 30]},
    ])
    assert op.hold_anchor() == 'wait'
    op.ctx.controller.btn_press.assert_called_once_with(key, press_time=None)


@pytest.mark.parametrize('late_countdown', [False, True])
def test_hold_timeout_checks_for_late_activation_before_a_single_retry(monkeypatch, late_countdown):
    op = _extract_op()
    monkeypatch.setattr('zzz_od.application.bagel.operation.extract.time',
                        SimpleNamespace(monotonic=lambda: op.last_screenshot_time))
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    assert op.hold_anchor() == 'wait'
    op.last_screenshot_time += 4
    assert op.hold_anchor() == 'wait'
    op._release_interact.assert_called_once_with()
    op.last_screenshot_time += 0.5
    if late_countdown:
        _ocr_rows(op, [{'text': '撤离倒计时: 3', 'rect': [830, 190, 240, 30]}])
        assert op.hold_anchor().status == '倒计时已出现'
        op._press_interact_hold.assert_called_once_with()
        op._release_interact.assert_called_once_with()
    else:
        assert op.hold_anchor() == 'wait'
        op.last_screenshot_time += 4
        assert op.hold_anchor().status == op.STATUS_HOLD_TIMEOUT
        assert op._press_interact_hold.call_count == 2
        assert op._release_interact.call_count == 2
    assert op._hold_started is None


def test_failed_interaction_delivery_does_not_mark_hold_started():
    op = _extract_op()
    op._press_interact_hold.return_value = False
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    assert op.hold_anchor() == 'retry'
    assert op._hold_started is None
    assert op.hold_anchor().status == op.STATUS_FRAME_LOST
    op._press_interact_hold.assert_called_once_with()
    op._release_interact.assert_not_called()


@pytest.mark.parametrize('mode, key', [('xbox', 'xbox_a'), ('ds4', 'ds4_cross'), ('keyboard', 'g')])
@pytest.mark.parametrize('change', ['rebind', 'switch_device', 'rejected', 'stop'])
def test_release_uses_original_device_and_interact_binding(monkeypatch, mode, key, change):
    op = _extract_op()
    del op._press_interact_hold, op._release_interact
    controller = op.ctx.controller
    controller.background_mode = mode != 'keyboard'
    op.ctx.game_config.background_gamepad_type = mode
    controller.action_keys = {'interact': 'g'}
    device = controller.btn_controller
    controller.btn_press.return_value = change != 'rejected'
    _ocr_rows(op, [{'text': '撤离锚点·高塔', 'rect': [1400, 500, 180, 30]}])
    result = op.hold_anchor()
    controller.btn_press.assert_called_once_with(key, press_time=None)
    if change == 'rejected':
        assert result == 'retry'
        op.handle_pause()
        controller.btn_release.assert_not_called()
        device.release.assert_not_called()
        return
    assert result == 'wait'
    controller.action_keys['interact'] = 'z'
    op.ctx.game_config.background_gamepad_type = 'ds4' if mode == 'xbox' else 'xbox'
    if change == 'switch_device':
        controller.btn_controller = Mock()
        controller.background_mode = not controller.background_mode
    if change == 'stop':
        from zzz_od.application.bagel.operation.operation import BagelOperation
        monkeypatch.setattr(BagelOperation, 'after_operation_done', Mock())
        op.after_operation_done(op.op_fail('人工结束'))
    else:
        op.handle_pause()
    assert op._hold_started is None
    op.handle_pause()
    if change == 'switch_device':
        device.release.assert_called_once_with(key)
        controller.btn_release.assert_not_called()
        controller.btn_controller.release.assert_not_called()
    else:
        controller.btn_release.assert_called_once_with(key)


@pytest.mark.parametrize('node', ['hold_anchor', 'wait_countdown'])
@pytest.mark.parametrize('interruption', ['pause', 'stop'])
def test_interruption_during_result_ocr_disallows_success(node, interruption):
    op = _extract_op()
    if node == 'hold_anchor':
        op._hold_started = .5

    def read_result():
        if interruption == 'stop':
            op.ctx.run_context.is_context_stop = True
        else:
            op.handle_pause()
            op.handle_resume()
        return 'VICTORY'

    op.bagel_result.side_effect = read_result
    result = getattr(op, node)()
    if interruption == 'stop':
        assert result.is_fail and result.status == '人工结束'
    else:
        assert result == 'wait'
    assert op._release_interact.call_count == int(node == 'hold_anchor')
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('missing', [True, False])
def test_missing_or_replayed_frame_releases_anchor_hold(missing):
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    assert op.hold_anchor() == 'wait'
    if missing:
        op.last_screenshot = None
        op.last_screenshot_time += 0.1
    op.bagel_result.return_value = 'VICTORY'
    assert op.hold_anchor().status == op.STATUS_FRAME_LOST
    assert op.wait_countdown().status == op.STATUS_FRAME_LOST
    op._release_interact.assert_called_once_with()
    op._press_interact_hold.assert_called_once_with()


@pytest.mark.parametrize('stamp', [None, -1, 0, .5, float('inf'), float('nan'), '2', True])
def test_invalid_frame_cannot_start_hold_or_confirm_victory(stamp):
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    if stamp != .5:
        op.last_screenshot_time = stamp
        assert op.hold_anchor().status == op.STATUS_FRAME_LOST
        op._press_interact_hold.assert_not_called()
    op.last_screenshot_time = 1
    assert op.hold_anchor() == 'wait'
    op.last_screenshot_time = stamp
    op.bagel_result.return_value = 'VICTORY'
    assert op.hold_anchor().status == op.STATUS_FRAME_LOST
    assert op.wait_countdown().status == op.STATUS_FRAME_LOST
    op._release_interact.assert_called_once_with()


def test_cropped_frame_cannot_start_hold():
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])
    op.last_screenshot = op.last_screenshot[:800]
    assert op.hold_anchor().status == op.STATUS_FRAME_LOST
    op._press_interact_hold.assert_not_called()


@pytest.mark.parametrize('during_press', [True, False])
@pytest.mark.parametrize('interruption', ['stop', 'pause'])
def test_input_gated_by_runtime_even_before_pause_callback(interruption, during_press):
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1400, 500, 160, 30]}])

    def interrupt():
        setattr(op.ctx.run_context, 'is_context_' + interruption, True)
        return during_press or None

    if during_press:
        op._press_interact_hold.side_effect = interrupt
    else:
        op.bagel_result.side_effect = interrupt
    result = op.hold_anchor()
    if interruption == 'stop':
        assert result.is_fail and result.status == '人工结束'
    else:
        assert result == 'wait'
    assert op._press_interact_hold.call_count == int(during_press)
    assert op._release_interact.call_count == int(during_press)
    assert op._hold_started is None


@pytest.mark.parametrize('retried', [False, True])
def test_pause_releases_once_and_requires_fresh_prompt(retried):
    op = _extract_op()
    op._hold_started = 1.0
    op._hold_retried = retried
    op.handle_pause()
    op.handle_pause()
    op._release_interact.assert_called_once_with()
    assert op._hold_started is None
    op.handle_resume()
    _ocr_rows(op, [])
    assert op.hold_anchor() == 'retry'
    op._press_interact_hold.assert_not_called()
    op.last_screenshot_time += 0.5
    _ocr_rows(op, [{'text': '撤离锁点', 'rect': [1300, 500, 160, 40]}])
    assert op.hold_anchor() == 'wait'
    op._press_interact_hold.assert_called_once_with()
    assert op._hold_started is not None
    assert op._hold_retried is retried


def test_pause_during_press_does_not_restore_stale_hold():
    op = _extract_op()
    _ocr_rows(op, [{'text': '撤离锚点', 'rect': [1300, 500, 160, 40]}])

    def interrupted_press():
        op.handle_pause()
        op.handle_resume()
        return True

    op._press_interact_hold.side_effect = interrupted_press
    assert op.hold_anchor() == 'wait'
    op._release_interact.assert_called_once_with()
    assert op._hold_started is None


def test_hold_releases_only_for_anchor_countdown(monkeypatch):
    op = _extract_op()
    monkeypatch.setattr('zzz_od.application.bagel.operation.extract.time',
                        SimpleNamespace(monotonic=lambda: 11.0))
    op._hold_started = 10.0
    _ocr_rows(op, [{'text': '装置激活倒计时：3', 'rect': [830, 190, 240, 30]}])
    assert op.hold_anchor() == 'wait'
    op._release_interact.assert_not_called()
    op.last_screenshot_time += 0.3
    _ocr_rows(op, [{'text': '错点激活倒计时：3', 'rect': [830, 190, 240, 30]}])
    assert op.hold_anchor().status == '倒计时已出现'
    assert op._hold_started is None
    op.handle_pause()
    op._release_interact.assert_called_once_with()


def test_countdown_excludes_pause_without_resetting_elapsed_time(monkeypatch):
    op = _extract_op()
    clock = Mock(return_value=100.0)
    monkeypatch.setattr('onedragon.base.operation.operation.time', SimpleNamespace(time=clock))
    op.operation_start_time = 100.0
    op._current_node_start_time = 100.0
    op.round_fail = Mock(return_value='timeout')
    assert op.wait_countdown() == 'wait'
    clock.return_value = 107.0
    op.ctx.run_context.is_context_running = False
    op._on_pause()
    clock.return_value = 137.0
    op._on_pause()
    op.last_screenshot_time = 137.0
    assert op.wait_countdown() == 'wait'
    clock.return_value = 147.0
    op.ctx.run_context.is_context_running = True
    op._on_resume()
    clock.return_value = 159.9
    op.last_screenshot_time = 159.9
    assert op.wait_countdown() == 'wait'
    clock.return_value = 160.0
    op.last_screenshot_time = 160.0
    assert op.wait_countdown() == 'timeout'
    op.round_fail.assert_called_once_with(op.STATUS_COUNTDOWN_TIMEOUT)


def test_black_screen_only_routes_after_press_and_times_out_without_result(monkeypatch):
    op = _extract_op()
    _ocr_rows(op, [])
    assert op.hold_anchor() == 'retry'
    op.last_screenshot_time += .5
    _ocr_rows(op, [{'text': '撤离锚点·高塔', 'rect': [1400, 500, 180, 30]}])
    assert op.hold_anchor() == 'wait'
    _ocr_rows(op, [])
    op.last_screenshot_time += .5
    assert op.hold_anchor().status == op.STATUS_TRANSITION
    op._release_interact.assert_called_once_with()
    clock = Mock(return_value=100.)
    monkeypatch.setattr('onedragon.base.operation.operation.time', SimpleNamespace(time=clock))
    op.last_screenshot_time += .5
    assert op.wait_countdown() == 'wait'
    op.last_screenshot_time += 20
    clock.return_value += 20
    assert op.wait_countdown().status == op.STATUS_COUNTDOWN_TIMEOUT
    op._press_interact_hold.assert_called_once_with()


def test_extract_constants():
    assert BagelExtract.STATUS_HOLD_TIMEOUT == '撤离长按超时'
    assert BagelExtract.STATUS_COUNTDOWN_TIMEOUT == '撤离倒计时超时'

@pytest.mark.parametrize(('title', 'success'), [('VICTORY', True), ('DEFEAT', False)])
def test_hold_anchor_routes_existing_result_by_title(title, success):
    """结算按标题分流；长按仍在进行时，先释放交互键。"""
    op = _extract_op()
    op._hold_started = 1.0
    op._release_interact = Mock()
    op.bagel_result = Mock(return_value=title)
    op.round_success = Mock(return_value='success-result')
    op.round_fail = Mock(return_value='fail-result')

    result = BagelExtract.hold_anchor(op)

    op._release_interact.assert_called_once_with()
    assert op._hold_started is None
    if success:
        assert result == 'success-result'
        op.round_success.assert_called_once_with('已到贝果结算')
        op.round_fail.assert_not_called()
    else:
        assert result == 'fail-result'
        op.round_fail.assert_called_once_with(
            BagelExtract.STATUS_DEFEATED, data=f'撤离后出现 {title} 结算')
        op.round_success.assert_not_called()

@pytest.mark.parametrize(('title', 'success'), [('VICTORY', True), ('DEFEAT', False)])
def test_wait_countdown_routes_existing_result_by_title(title, success):
    op = _extract_op()
    op.bagel_result = Mock(return_value=title)
    op.round_success = Mock(return_value='success-result')
    op.round_fail = Mock(return_value='fail-result')

    result = BagelExtract.wait_countdown(op)

    if success:
        assert result == 'success-result'
        op.round_success.assert_called_once_with('撤离成功')
        op.round_fail.assert_not_called()
    else:
        assert result == 'fail-result'
        op.round_fail.assert_called_once_with(
            BagelExtract.STATUS_DEFEATED, data=f'撤离后出现 {title} 结算')
        op.round_success.assert_not_called()

# ── app 层预算构造 ────────────────────────────────────

def test_extraction_budget_only_in_loadout_modes():
    from zzz_od.application.bagel.bagel_app import BagelApp
    ctx = Mock()
    app = BagelApp.__new__(BagelApp)
    app.config = SimpleNamespace(uses_loadout=False)
    assert app._extraction_budget() is None
    app.config = SimpleNamespace(uses_loadout=True, run_difficulty='困难')
    budget = app._extraction_budget()
    assert budget is not None
    assert budget.threshold == 300 + 120
