"""World recovery must verify the destination and the exit confirmation focus."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from test_lost_void_background_menus import operation
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.application.coffee.coffee_app import CoffeeApp
from zzz_od.application.scratch_card.scratch_card_app import ScratchCardApp
from zzz_od.operation.wait_normal_world import WaitNormalWorld


def recovery(background=True, ensure=True):
    op = operation(BackToNormalWorld)
    op.handle_init()
    op.ensure_normal_world = ensure
    op.allow_battle = False
    op.ctx.controller.background_mode = background
    op.check_and_update_current_screen = Mock(return_value=None)
    op.round_by_find_area = Mock(return_value=op.round_retry())
    op.round_by_find_and_click_area = Mock(return_value=op.round_retry())
    op.round_by_click_area = Mock(return_value=op.round_success())
    op.round_by_goto_screen = Mock(return_value=op.round_fail())
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=Mock(return_value=[]))
    op.ctx.screen_loader = SimpleNamespace(current_screen_name=None)
    op.ctx.world_patrol_service = SimpleNamespace(cut_mini_map=lambda _: SimpleNamespace(play_mask_found=True))
    return op


@pytest.mark.parametrize('app', [ScratchCardApp, CoffeeApp])
def test_transport_loading_retries_on_the_parent_frame(app, monkeypatch):
    op = operation(app)
    op.round_by_find_area = Mock(return_value=op.round_retry())
    op.round_by_find_area_binary = Mock(return_value=op.round_retry())
    op.check_and_update_current_screen = Mock(side_effect=[None, '大世界-普通'])
    monkeypatch.setattr(WaitNormalWorld, 'execute', Mock(side_effect=AssertionError))
    assert op.wait_world().result == R.RETRY
    assert op.wait_world().status == '大世界-普通'
    op.round_by_find_area.return_value = op.round_success('店铺')
    assert op.wait_world().status == '店铺'
    assert op.check_and_update_current_screen.call_count == 2


def agent_encounter():
    op = recovery()
    rows = []
    def add(text, x, y):
        rows.append(SimpleNamespace(data=text, center=SimpleNamespace(x=x, y=y)))
    add('妮可', 959, 815)
    add('哎呀，是你？真巧~', 958, 927)
    op.ctx.ocr_service.get_ocr_result_list = lambda image, rect, **_: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2]
    return op, add


def test_agent_encounter_after_newsstand_advances_only_with_continue_hint():
    op, add = agent_encounter()
    add('界鼻鼻鼻', 1629, 745)  # OCR of a sign behind the speaker.
    op.last_screenshot[690:800, 1430:1840] = (90, 120, 230)
    assert op.check_screen_and_run().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot[985:1000, 1475:1490] = (0, 180, 95)
    assert op.check_screen_and_run().result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op._agent_dialog_steps = 20
    assert op.check_screen_and_run().is_fail
    op.check_and_update_current_screen.return_value = '大世界-普通'
    assert op.check_screen_and_run().is_success
    assert op.ctx.controller.btn_press.call_count == 1


def test_encounter_narration_requires_prior_speaker_dark_screen_and_single_green_prompt():
    op, add = agent_encounter()
    add('偶遇妮可，闲聊了一会儿', 960, 510)
    screen = op.last_screenshot
    screen[605:620, 953:969] = (0, 160, 85)
    # A title and a green A in isolation are not sufficient.
    assert op.agent_dialog_by_gamepad(screen) is not None
    op.ctx.controller.btn_press.assert_not_called()
    screen[985:1000, 1475:1490] = (0, 180, 95)
    assert op.agent_dialog_by_gamepad(screen).result == R.RETRY
    assert op.ctx.controller.btn_press.call_count == 1
    screen[:] = 0
    assert op.agent_dialog_by_gamepad(screen).status == '等待偶遇旁白结束'
    assert op.ctx.controller.btn_press.call_count == 1
    screen[605:620, 953:969] = (0, 160, 85)
    for _ in range(3):
        assert op.agent_dialog_by_gamepad(screen).result == R.RETRY
    assert [c.args[0] for c in op.ctx.controller.btn_press.call_args_list] == ['xbox_a', 'xbox_a']


@pytest.mark.parametrize('text, dark, blocked', [
    ('偶遇安比', True, False), ('偶遇妮可', False, False), ('偶遇妮可，确认消耗', True, True),
])
def test_encounter_narration_rejects_unrelated_or_sensitive_prompts(text, dark, blocked):
    op = recovery()
    op._agent_speaker = '妮可'
    if not dark:
        op.last_screenshot[:] = (25, 100, 180)
    op.last_screenshot[605:620, 953:969] = (0, 160, 85)
    row = SimpleNamespace(data=text, center=Rect(600, 480, 1320, 540).center)
    op.ctx.ocr_service.get_ocr_result_list.return_value = [row]
    result = op.agent_dialog_by_gamepad(op.last_screenshot)
    if blocked:
        assert result.is_fail
    else:
        assert result is None
    op.ctx.controller.btn_press.assert_not_called()


def test_agent_encounter_waits_for_unique_focus_and_rejects_sensitive_options():
    op, add = agent_encounter()
    add('听说了', 1515, 588)
    add('没听说', 1523, 665)
    assert op.check_screen_and_run().result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)
    op.last_screenshot[560:615, 1430:1840] = (142, 184, 5)
    assert op.check_screen_and_run().result == R.RETRY
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_a',)
    op.last_screenshot[640:690, 1430:1840] = (255, 220, 0)
    assert op.check_screen_and_run().result == R.RETRY
    add('购买', 1580, 745)
    assert op.check_screen_and_run().is_fail
    assert op.ctx.controller.btn_press.call_count == 2
    op.ctx.controller.click.assert_not_called()


def test_still_exploring_after_transport_waits_for_verified_normal_destination():
    op = recovery()
    op._previous_node = SimpleNamespace(cn='画面识别')
    op._previous_round_result = op.round_success()
    op.check_and_update_current_screen.return_value = '大世界-勘域'
    assert op.check_screen_and_run().status == '传送到录像店'
    op._previous_node = SimpleNamespace(cn='执行传送')
    for _ in range(6):
        assert op.check_screen_and_run().result == R.WAIT
    assert op.check_screen_and_run().is_fail
    op._normal_arrival_waits = 0
    op.check_and_update_current_screen.return_value = '大世界-普通'
    assert op.check_screen_and_run().status == '大世界-普通'


@pytest.mark.parametrize('background', [False, True])
def test_battle_hud_precedes_minimap_and_generic_navigation(background):
    op = recovery(background)
    op.round_by_find_area.return_value = op.round_success('普通攻击')
    result = op.check_screen_and_run()
    assert not result.is_success
    if background:
        # The menu icon ignores window messages: START opens the main menu for 更多 → 脱离卡死.
        op.round_by_click_area.assert_not_called()
        assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_start' and op._escaping
        op._escaping = False
    else:
        op.round_by_click_area.assert_called_once_with('战斗画面', '菜单')
    op.round_by_goto_screen.assert_not_called()
    op.allow_battle = True
    assert op.check_screen_and_run().status == '大世界-战斗'


def test_exploration_minimap_routes_transport_instead_of_world_success():
    op = recovery()
    assert op.check_screen_and_run().status == '传送到录像店'
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('current', [None, '菜单-更多功能'])
def test_recovery_identifies_frame_once_and_preserves_previous_screen(monkeypatch, current):
    from onedragon.base.screen import screen_utils
    from onedragon.base.screen.screen_loader import ScreenContext

    op = recovery(background=False)
    del op.check_and_update_current_screen, op.round_by_goto_screen
    op._goto_screen_debounce_source = None
    loader = op.ctx.screen_loader = ScreenContext()
    loader.update_current_screen_name('菜单')
    identify = Mock(return_value=current)
    monkeypatch.setattr(screen_utils, 'get_match_screen_name', identify)
    route = SimpleNamespace(can_go=True, node_list=[SimpleNamespace(from_area='返回', to_screen='菜单')])
    loader.get_screen_route = Mock(return_value=route)
    op._handle_battle_exit = Mock(return_value=None)
    op.round_by_find_and_click_area.return_value = op.round_success('返回')

    result = op.check_screen_and_run()
    identify.assert_called_once()
    if current is None:
        assert result.status == '传送到录像店'
        loader.get_screen_route.assert_not_called()
        assert loader.current_screen_name is None and loader.last_screen_name == '菜单'
    else:
        assert result.result == R.WAIT
        loader.get_screen_route.assert_called_once_with(current, '大世界-普通')
        op.round_by_find_and_click_area.assert_called_once_with(op.last_screenshot, current, '返回')
        assert loader.current_screen_name == '菜单' and loader.last_screen_name == current


def test_exit_confirmation_requires_text_and_focus_then_waits_for_closure():
    op = recovery()
    op.click_exit_battle = True
    assert not op.check_screen_and_run().is_success
    op.ctx.controller.btn_press.assert_not_called()
    confirm = SimpleNamespace(data='确认', center=Rect(1000, 600, 1260, 656).center)
    cancel = SimpleNamespace(data='取消', center=Rect(660, 600, 920, 656).center)
    op.ctx.ocr_service.get_ocr_result_list.return_value = [confirm, cancel]
    op.last_screenshot[600:656,660:920] = (255,230,0)
    op.check_screen_and_run()
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    op.last_screenshot[:] = 0
    op.last_screenshot[600:656,980:1280] = (255,230,0)
    op.check_screen_and_run()
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_a',)
    count = op.ctx.controller.btn_press.call_count
    op.check_screen_and_run()
    assert op.ctx.controller.btn_press.call_count == count
    op.check_and_update_current_screen.return_value = '大世界-普通'
    assert op.check_screen_and_run().status == '大世界-普通'


def test_main_menu_returns_to_observe_world_before_deciding_transport(monkeypatch):
    op = recovery()
    from src.navigation import map as map_navigation
    monkeypatch.setattr(map_navigation, 'map_state', lambda *args: None)
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        SimpleNamespace(data=label) for label in ('设置', '公告', '成就', '绳网', '仓库')]
    assert op.check_screen_and_run().result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    op.check_and_update_current_screen.return_value = '大世界-普通'
    assert op.check_screen_and_run().status == '大世界-普通'
    assert op.ctx.controller.btn_press.call_count == 1


def _frame(name):
    import json
    from pathlib import Path
    import cv2
    from onedragon.base.matcher.match_result import MatchResult
    base = Path(__file__).parent / 'fixtures/withered'
    image = cv2.cvtColor(cv2.imread(str(base / f'{name}.png')), cv2.COLOR_BGR2RGB)
    rows = [MatchResult(1, *r['rect'], data=r['text'])
            for r in json.loads((base / f'{name}.json').read_text(encoding='utf-8'))['result']['ocr']]
    return image, rows


@pytest.mark.parametrize('name,button', [('menu-more-focus', 'xbox_a'), ('more-escape-focus', 'xbox_a')])
def test_escape_path_opens_more_then_presses_escape_stuck(name, button):
    from src.navigation.menus import escape_stuck
    op = recovery()
    image, rows = _frame(name)
    op.last_screenshot = image
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect, **_: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    result = escape_stuck(op, image)
    assert result.result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.args[0] == button
