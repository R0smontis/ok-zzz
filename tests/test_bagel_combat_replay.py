"""用录像 B 的 03:36 血条与普攻、19:31.3 连携，混合回放手柄菜单及局内实帧。

录像只保留 1152×720 黑底的 [285:365,575:685]、[604:684,835:918] 和
[535:640,270:880] 区域。帧序列和时间为测试构造，战斗引擎及输入均为替身。
"""
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.cv_process.cv_service import CvService
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.matcher.template_matcher import TemplateMatcher
from onedragon.base.screen.screen_loader import ScreenContext
from onedragon.base.screen.template_loader import TemplateLoader
from src.navigation.bagel import result_title
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.combat import BagelCombatGuard
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext


@pytest.fixture(scope='module')
def recognition():
    screens = ScreenContext()
    screens.reload()
    loader = TemplateLoader()
    ctx = SimpleNamespace(screen_loader=screens, template_loader=loader, tm=TemplateMatcher(loader),
                          debug_trace_bus=SimpleNamespace(enabled=False), ocr=None)
    ctx.cv_service = CvService(ctx)
    return ctx


@pytest.fixture
def replay(recognition):
    battle = Mock(ctx=recognition, directional_ultimate=None)
    battle.init_screen_area.side_effect = lambda: AutoBattleContext.init_screen_area(battle)
    battle.is_normal_attack_btn_available.side_effect = lambda frame: (
        AutoBattleContext.is_normal_attack_btn_available(battle, frame))
    battle.match_boss_blocked_buttons.return_value = (False, False)
    # 未知队伍时，连携还必须命中真实的圆形头像槽。
    battle._match_chain_agent_in.return_value = None
    ctx = SimpleNamespace(auto_battle_context=battle, controller=SimpleNamespace(battle_action_guard=None),
                          run_context=SimpleNamespace(is_context_stop=False, is_context_running=True))
    guard = BagelCombatGuard(ctx, '全配队通用')
    op = SimpleNamespace(ctx=ctx, last_screenshot_time=1.0, bagel_result=lambda: None)

    def show(name, stamp):
        raw = cv2.imread(str(FIXTURES / f'{name}.png'))
        assert raw is not None
        size = (3024, 1898) if name in ('p1-run-hud', 'p8-run-pause') else raw.shape[1::-1]
        ctx.controller.frame_geometry = FrameGeometry(*size).snapshot()
        op.last_screenshot_time, op.last_screenshot = stamp, normalize_bgr(raw)

    return guard, op, show


@pytest.mark.parametrize('menu', ['p8-run-pause', 'p8-run-exit-confirm-169', 'p13-search-panel-live',
                                  'p16-btn-focus-backpack', 'p22-esafe-nonequippable-btnfocus',
                                  'p23-late-panel-occludes-nav'])
def test_menu_stops_active_automation_until_fresh_chain_evidence(replay, menu):
    guard, op, show = replay
    show('combat-b-216', 0.8)
    assert not guard.seen(op.last_screenshot, 0.8)
    assert guard.seen(op.last_screenshot.copy(), 1.0)
    frames = iter([('combat-b-216', 1.1), (menu, 1.2), ('p1-run-hud', 2.0),
                   ('combat-chain-b-1171', 2.1), ('p1-run-hud-169', 3.0),
                   ('p1-run-hud-169', 4.5), ('p1-run-hud-169', 6.0)])
    op.screenshot = lambda: show(*next(frames))
    assert guard.fight(op, lambda: True) == 'cleared'
    assert op.last_screenshot_time == 6.0
    assert guard.battle.start_auto_battle.call_count == guard.battle.stop_auto_battle.call_count == 2
    checks = guard.battle.check_battle_state.call_args_list
    assert [(c.args[1], c.kwargs['attack_hud_visible'], c.kwargs['chain_ui_visible']) for c in checks] == [
        (1.1, True, False), (2.1, False, True), (3.0, True, False), (4.5, True, False)]


def test_real_defeat_frame_stops_before_result_ocr(replay, real_ocr):
    guard, op, show = replay
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    frames = iter([('combat-b-216', 1.1), ('p13-run-result-defeat-live', 1.2)])
    op.screenshot = lambda: show(*next(frames))

    def result():
        if op.last_screenshot_time == 1.2:
            guard.battle.stop_auto_battle.assert_called_once()
        return result_title(op, op.last_screenshot)

    op.bagel_result = result
    assert guard.fight(op, lambda: True) == 'defeated'
    guard.battle.check_battle_state.assert_called_once()
