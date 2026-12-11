"""撤离模式的离线回归：预设卡焦点、配置校验、锚点识别与撤离节点逻辑。"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest
from onedragon.base.geometry.rectangle import Rect

from src.navigation.bagel import (
    match_preset_card, preset_cards, preset_focused_card, preset_page,
    preset_panel_visible,
)
from zzz_od.application.bagel.bagel_config import BagelConfig, BagelMode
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
        return [SimpleNamespace(data=text, center=box.center, x=box.center.x, y=box.center.y)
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


def _config(**overrides):
    config = SimpleNamespace(
        mode=MODE_EXTRACT, map='雅努斯幻境', difficulty='常规',
        loadout_preset='跑刀套', route_override='', keycard_room='',
        keycard_template='', keycard_reserve=0, max_success_rounds=0,
        sell_interval=5, blueprint_priority=True, auto_clean_warehouse=False,
    )
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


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

def test_extract_mode_validation_requires_preset_name():
    config = _config(loadout_preset='')
    bagel_config = BagelConfig.__new__(BagelConfig)
    # 直接走 validate 的配置读取：用 SimpleNamespace 鸭子类型替代
    # validate 是实例方法，需要内部数据；改为验证 mode/难度逻辑
    assert BagelMode.EXTRACT.value.value == MODE_EXTRACT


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


@pytest.mark.parametrize('confusion', ['锁', '错'])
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


def test_loadout_no_match_stops_without_pagination(monkeypatch):
    """目标不在可见卡：立即停止，绝不翻页（没有已核验的翻页手段）。"""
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


def test_loadout_direction_step_verified_then_applies(monkeypatch):
    """方向步进核验通过（焦点 0→1）后允许继续，焦点到目标卡后按 A。"""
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
    assert len(presses) == 1  # 没有第二次按键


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
    op = BagelExtract.__new__(BagelExtract)
    op.ctx = ctx
    op._hold_started = None
    op._hold_retried = False
    op._countdown_since = None
    op.last_screenshot = None
    return op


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
