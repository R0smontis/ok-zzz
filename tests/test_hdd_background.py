"""Current controller HDD pages: no blind A loop and no unverified battle entry."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.hdd import hdd_state, enter_hdd, choose_chapter, fairy_notice_step
from src.navigation.life_on_line import Cleanup, barrel_x, objective
from zzz_od.application.life_on_line.life_on_line_app import LifeOnLineApp
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.hdd.enter_hdd_mission import EnterHddMission
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/hdd'


def battle_op(*texts):
    op = operation(LifeOnLineApp)
    rows = [SimpleNamespace(data=t, center=SimpleNamespace(x=950)) for t in texts]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=Mock(return_value=rows))
    return op


@pytest.mark.parametrize('text', ['80/80', '您已清理81/80个侵蚀物资', '您已清理80/100个侵蚀物资'])
def test_unverified_battle_does_not_move_or_interact(text):
    op = battle_op(text)
    assert Cleanup().step(op, op.last_screenshot).result == R.RETRY
    op.round_by_find_area = Mock(return_value=op.round_fail())
    assert op.interact_after_mission().result == R.RETRY
    assert not op.ctx.controller.mock_calls


def test_cleanup_shows_only_the_current_verified_count_during_interruption():
    op = battle_op('您已清理32/80个侵蚀物资')
    op.ctx.controller.dodge.return_value = False
    cleanup = Cleanup()
    cleanup.step(op, op.last_screenshot)
    assert op._debug_counter == ('物资', 32, 80)
    op.ctx.ocr_service.get_ocr_result_list.return_value = []
    cleanup.step(op, op.last_screenshot)
    assert op._debug_counter is None


def test_cleanup_stalled_battle_requests_pause_and_does_not_count():
    op = battle_op('您已清理58/80个侵蚀物资')
    cleanup = Cleanup()
    cleanup.best, cleanup.stalled = 58, 17
    assert cleanup.step(op, op.last_screenshot).is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)


def test_cleanup_releases_movement_even_if_attack_fails():
    op = battle_op('您已清理0/80个侵蚀物资')
    op.ctx.controller.normal_attack.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        Cleanup().step(op, op.last_screenshot)
    op.ctx.controller.move_w.assert_called_with(release=True)


@pytest.mark.parametrize('action', ['move_w', 'dodge', 'normal_attack'])
def test_interrupted_cleanup_discards_the_rest_of_the_combo(action):
    op = battle_op('您已清理10/80个侵蚀物资')
    ctl = op.ctx.controller
    getattr(ctl, action).return_value = False
    cleanup = Cleanup()
    cleanup.step(op, op.last_screenshot)
    if action == 'move_w':
        ctl.dodge.assert_not_called()
    else:
        ctl.move_w.assert_called_with(release=True)
    assert cleanup.steps == int(action == 'normal_attack')
    assert ctl.normal_attack.call_count == int(action == 'normal_attack')


def test_interrupted_pause_and_scan_do_not_report_success():
    op = battle_op('您已清理32/80个侵蚀物资')
    ctl = op.ctx.controller
    ctl.btn_press.return_value = False
    cleanup = Cleanup()
    cleanup.best, cleanup.stalled = 32, 4
    assert cleanup.step(op, op.last_screenshot).result == R.RETRY
    assert cleanup.scans == 0 and cleanup.stalled == 4
    cleanup.steps = 80
    assert cleanup.step(op, op.last_screenshot).result == R.RETRY
    ctl.btn_press.return_value = True
    assert cleanup.step(op, op.last_screenshot).is_fail
    ctl.dodge.assert_not_called()


def test_interrupted_approach_does_not_claim_forward_motion_or_an_obstacle():
    op = battle_op('您已清理80/80个侵蚀物资', '17.6m')
    op.ctx.controller.move_w.return_value = False
    cleanup = Cleanup()
    for _ in range(2):
        assert cleanup.step(op, op.last_screenshot).result == R.RETRY
    assert cleanup.last_distance is None and cleanup.blocked == 0
    op.ctx.controller.normal_attack.assert_not_called()


def test_interrupted_move_only_resets_retry_when_the_next_frame_is_closer():
    op = battle_op('您已清理80/80个侵蚀物资', '36.6m')
    ctl = op.ctx.controller
    ctl.move_w.return_value = False
    cleanup = Cleanup()
    for distance, expected in [('36.6', R.RETRY), ('25.1', R.WAIT), ('25.1', R.RETRY),
                               ('25.0', R.RETRY), ('27.0', R.RETRY), ('25.1', R.RETRY),
                               ('13.6', R.WAIT), ('7.0', R.WAIT)]:
        op.ctx.ocr_service.get_ocr_result_list.return_value[1].data = distance + 'm'
        assert cleanup.step(op, op.last_screenshot).result == expected
        assert cleanup.last_distance is None and cleanup.blocked == 0
    ctl.normal_attack.assert_not_called()
    ctl.move_w.return_value = True
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    assert cleanup.last_distance == 7.0 and cleanup.interrupted_distance is None


def test_cleanup_continues_after_fifty_steps_when_progressing_and_reverses_if_stuck():
    op = battle_op('您已清理59/80个侵蚀物资')
    cleanup = Cleanup()
    cleanup.steps, cleanup.best = 50, 49
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    cleanup.stalled = 2
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.move_a.assert_called_with(release=True)
    cleanup.stalled = 5
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.move_s.assert_called_with(press=True, press_time=1.2)


def test_cleanup_finds_barrels_only_after_stalling_and_checks_direction_again():
    op = battle_op('您已清理75/80个侵蚀物资')
    screen = op.last_screenshot
    screen[420:510, 940:1140] = (68, 125, 188)  # 远处建筑
    screen[730:750, 810:840] = (68, 125, 188)
    screen[656:712, 686:821] = (61, 87, 124)  # 塔架阴影
    assert barrel_x(screen) is None
    screen[572:650, 1390:1470] = (68, 125, 188)
    assert barrel_x(screen) == 1430
    cleanup = Cleanup()
    assert cleanup.step(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
    cleanup.stalled = 2
    op.ctx.controller.reset_mock()
    assert cleanup.step(op, screen).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_rs_right',)
    op.ctx.controller.move_w.assert_called_with(release=True)
    assert op.ctx.controller.normal_attack.called
    op.ctx.controller.reset_mock()
    screen[572:650, 1390:1470] = 0
    screen[572:650, 910:990] = (68, 125, 188)
    assert cleanup.step(op, screen).result == R.WAIT
    op.ctx.controller.move_w.assert_called_with(release=True)


def test_cleanup_scans_after_wall_stall_without_attacking_blindly():
    op = battle_op('您已清理75/80个侵蚀物资')
    cleanup = Cleanup()
    cleanup.best, cleanup.stalled = 75, 6
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_rs_right', press_time=.48)
    op.ctx.controller.normal_attack.assert_not_called()
    for _ in range(4):
        assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    assert cleanup.stalled == 7 and cleanup.steps == 1
    assert op.ctx.controller.btn_press.call_count == 4
    assert op.ctx.controller.normal_attack.called


def test_cleanup_follows_only_one_distance_and_requires_npc():
    op = battle_op('您已清理80/80个侵蚀物资', '17.6m')
    cleanup = Cleanup()
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.move_w.assert_called_once_with(press=True, press_time=1.8)
    rows = op.ctx.ocr_service.get_ocr_result_list.return_value
    assert objective(rows * 2) is None
    rows[1].data = '高饭'
    assert cleanup.step(op, op.last_screenshot).is_success
    op.ctx.controller.normal_attack.assert_not_called()


def test_completion_requires_result_button_then_actual_return():
    op = battle_op('MISSION COMPLETE')
    op.run_record, op._finish_presses = Mock(), 0
    assert op.click_finished().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    rows = op.ctx.ocr_service.get_ocr_result_list.return_value
    rows.append(SimpleNamespace(data='完成'))
    for _ in range(2):
        assert op.click_finished().result == R.WAIT
    op.run_record.add_times.assert_not_called()
    op.ctx.ocr_service = fixture('mission-list').ctx.ocr_service
    assert op.click_finished().is_success and not op.is_over_night
    op.run_record.add_times.assert_called_once_with()


def test_sidestep_around_tower_is_followed_by_forward_movement():
    op = battle_op('您已清理80/80个侵蚀物资', '8.3m')
    cleanup = Cleanup()
    cleanup.last_distance = 8.3
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.move_a.assert_called_once()
    op.ctx.ocr_service.get_ocr_result_list.return_value[-1].data = '8.9m'
    assert cleanup.step(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.move_w.assert_called_once()


def test_small_marker_is_retried_on_another_crop_of_the_same_frame():
    op = battle_op('32.2m')
    read = op.ctx.ocr_service.get_ocr_result_list
    read.side_effect = [[], read.return_value]
    assert Cleanup().approach(op, op.last_screenshot).result == R.WAIT
    assert [c.kwargs['rect'].x1 for c in read.call_args_list] == [100, 320]
    op.ctx.controller.move_w.assert_called_once()


def test_offscreen_marker_requires_unique_direction():
    op = battle_op('37.4m')
    read = op.ctx.ocr_service.get_ocr_result_list
    read.return_value[0].center.x = 543
    read.side_effect = [[], [], read.return_value, read.return_value, [], [], read.return_value, []]
    cleanup = Cleanup()
    assert cleanup.approach(op, op.last_screenshot).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    assert cleanup.approach(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once()
    op.ctx.controller.move_w.assert_not_called()


def fixture(name, cls=EnterHddMission):
    op = operation(cls)
    op.chapter = '第二章间章'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    data = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], center=Rect(r['rect'][0], r['rect'][1],
            r['rect'][0]+r['rect'][2], r['rect'][1]+r['rect'][3]).center) for r in data['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=Mock(return_value=rows))
    return op


@pytest.mark.parametrize('name,page', [('chapter-hub','hub'), ('chapter-dropdown-latest','chapters'),
                         ('mission-list','missions'), ('deployment','deployment')])
def test_real_hdd_pages_do_not_require_legacy_street_label(name, page):
    op = fixture(name)
    assert hdd_state(op, op.last_screenshot)['page'] == page
    assert enter_hdd(op, op.last_screenshot).is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name', ['chapter-dialog', 'chapter-dialog-second', 'trial-mode-notice'])
def test_dialogs_are_not_mistaken_for_hdd_or_pressed(name):
    op = fixture(name, LifeOnLineApp)
    op.check_and_update_current_screen = Mock(return_value=None)
    assert hdd_state(op, op.last_screenshot) is None
    assert op.interact().result == R.RETRY
    op.ctx.controller.interact.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


def test_fairy_return_only_advances_once_per_distinct_page():
    op = fixture('chapter-dialog', BackToNormalWorld)
    assert op._back_by_gamepad().result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op.ctx.ocr_service.get_ocr_result_list.return_value[0].data += '错字'
    assert op._back_by_gamepad().result == R.RETRY
    assert op.ctx.controller.btn_press.call_count == 1
    new_page = fixture('chapter-dialog-second', BackToNormalWorld)
    op.last_screenshot = new_page.last_screenshot
    op.ctx.ocr_service = new_page.ctx.ocr_service
    assert op._back_by_gamepad().result == R.RETRY
    assert op.ctx.controller.btn_press.call_count == 2
    for _ in range(4):
        assert op._back_by_gamepad().result == R.RETRY
    assert op._back_by_gamepad().is_fail
    assert op.ctx.controller.btn_press.call_count == 2


@pytest.mark.parametrize('change', ['choice', 'no_a', 'other_text', 'no_text', 'no_story', 'limit'])
def test_fairy_return_requires_unambiguous_continue(change):
    op = fixture('chapter-dialog', BackToNormalWorld)
    rows = op.ctx.ocr_service.get_ocr_result_list.return_value
    if change == 'choice':
        op.last_screenshot[550:585, 1190:1490] = 230
    elif change == 'no_a':
        op.last_screenshot[945:1030, 1570:1655] = 0
    elif change == 'other_text':
        rows.append(SimpleNamespace(data='接受', center=SimpleNamespace(x=1420, y=710)))
    elif change == 'no_text':
        rows.clear()
    elif change == 'no_story':
        op.last_screenshot[105:810] = 0
    else:
        op._hdd_notice_count = 6
    result = fairy_notice_step(op, op.last_screenshot)
    if change == 'no_story':
        assert result is None
    elif change == 'limit':
        assert result.is_fail
    else:
        assert result.result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_fairy_return_blocked_press_does_not_consume_page():
    op = fixture('chapter-dialog', BackToNormalWorld)
    op.ctx.controller.btn_press.side_effect = [False, True]
    assert op._back_by_gamepad().result == R.RETRY
    assert getattr(op, '_hdd_notice_count', 0) == 0
    assert op._back_by_gamepad().result == R.RETRY
    assert op._hdd_notice_count == 1
    op.handle_init()
    assert op._hdd_notice_count == 0 and op._hdd_notice_glyphs is None


@pytest.mark.parametrize('name,finished,expected', [
    ('chapter-hub', True, LifeOnLineApp.STATUS_TIMES_FINISHED),
    ('deployment', True, LifeOnLineApp.STATUS_TIMES_FINISHED),
    ('chapter-hub', False, LifeOnLineApp.STATUS_HDD_READY),
    ('chapter-dropdown-fourth', False, LifeOnLineApp.STATUS_HDD_READY),
    ('chapter-dialog', True, LifeOnLineApp.STATUS_TIMES_FINISHED),
    ('trial-mode-notice', False, LifeOnLineApp.STATUS_CONTINUE),
    ('mission-list', False, LifeOnLineApp.STATUS_CONTINUE),
    ('deployment', False, LifeOnLineApp.STATUS_CONTINUE),
])
def test_daily_limit_precedes_travel_and_only_chapter_pages_resume(name, finished, expected):
    op = fixture(name, LifeOnLineApp)
    op.run_record = SimpleNamespace(is_finished_by_times=Mock(return_value=finished))
    result = op.check_daily_limit()
    assert result.is_success and result.status == expected
    if finished:
        op.ctx.ocr_service.get_ocr_result_list.assert_not_called()
    assert not op.ctx.controller.mock_calls


def test_hdd_notice_with_story_on_the_left_returns_to_verified_hub():
    op = fixture('chapter-dialog', LifeOnLineApp)
    op.run_record = SimpleNamespace(is_finished_by_times=lambda: False)
    op.last_screenshot[105:830] = op.last_screenshot[105:830, ::-1].copy()
    assert op.check_daily_limit().result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    hub = fixture('hdd-hub-2i', LifeOnLineApp)
    op.last_screenshot, op.ctx.ocr_service = hub.last_screenshot, hub.ctx.ocr_service
    assert op.check_daily_limit().status == LifeOnLineApp.STATUS_HDD_READY


def test_interact_already_in_hdd_generates_no_more_a_presses():
    for name in ('chapter-hub', 'mission-list', 'deployment'):
        op = fixture(name, LifeOnLineApp)
        op._hdd_interact_requests = 3
        assert op.interact().is_success
        assert op._hdd_interact_requests == 0
        op.ctx.controller.interact.assert_not_called()


def test_world_interaction_is_verified_and_bounded():
    op = fixture('chapter-dialog', LifeOnLineApp)
    op.check_and_update_current_screen = Mock(return_value='大世界-普通')
    for _ in range(3):
        assert op.interact().result == R.WAIT
    assert op.interact().is_fail
    assert op.ctx.controller.interact.call_count == 3


def test_chapter_hub_opens_dropdown_without_selecting_default_commission():
    op = fixture('chapter-hub')
    assert choose_chapter(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_l_thumb', press_time=.12)


@pytest.mark.parametrize('name,key', [('chapter-dropdown-latest','xbox_dpad_up'),
                                    ('chapter-dropdown-fourth','xbox_dpad_up'),
                                    ('chapter-dropdown-interlude','xbox_a')])
def test_dropdown_moves_and_selects_only_the_verified_target(name, key):
    op = fixture(name)
    assert choose_chapter(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with(key, press_time=.12)


def test_chapter_selection_is_not_success_until_header_is_verified():
    op = fixture('chapter-dropdown-interlude')
    assert choose_chapter(op, op.last_screenshot).result == R.WAIT
    dialog = fixture('chapter-dialog')
    op.ctx.ocr_service = dialog.ctx.ocr_service
    assert choose_chapter(op, dialog.last_screenshot).result == R.RETRY
    assert op.ctx.controller.btn_press.call_count == 1
    hub = fixture('chapter-hub')
    rows = hub.ctx.ocr_service.get_ocr_result_list.return_value
    rows = [r for r in rows if not (r.center.x > 1490 and r.center.y < 85)]
    rows.append(SimpleNamespace(data='第二章间章', center=Rect(1520, 40, 1700, 75).center))
    op.ctx.ocr_service.get_ocr_result_list.return_value = rows
    assert choose_chapter(op, hub.last_screenshot).is_success
    assert op.ctx.controller.btn_press.call_count == 1


def test_previous_mission_or_deployment_is_backed_out_before_chapter_choice():
    for name in ('mission-list', 'deployment'):
        op = fixture(name)
        assert choose_chapter(op, op.last_screenshot).result == R.WAIT
        op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)


def test_locked_combat_commission_fails_without_input():
    # Live 2026-10-13: 第二章间章 offers 剧情/探索 and a LOCKED card; 真·拿命验收 is out of reach.
    op = fixture('hdd-hub-2i')
    op.mission_type = '战斗委托'
    result = op.choose_mission_type()
    assert result.is_fail and '未解锁' in result.status
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name,focused', [('hdd-3-left', '探索委托'), ('hdd-3-left2', '剧情委托'),
                                          ('hdd-3-left3', '战斗委托')])
def test_commission_focus_is_read_from_the_chevron(name, focused):
    from src.navigation.hdd import COMMISSIONS, _card_focused, _text
    op = fixture(name)
    rows = op.ctx.ocr_service.get_ocr_result_list()
    cards = [r for r in rows if _text(r.data) in COMMISSIONS]
    assert [_text(r.data) for r in cards if _card_focused(op.last_screenshot, r)] == [focused]


def test_combat_commission_is_reached_and_opened():
    op = fixture('hdd-3-left2')
    op.mission_type = '战斗委托'
    assert op.choose_mission_type().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_left', press_time=.12)
    op = fixture('hdd-3-left3')
    op.mission_type = '战斗委托'
    assert op.choose_mission_type().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)


def test_mission_list_selection_moves_to_the_named_row():
    from src.navigation.hdd import mission_rows
    op = fixture('hdd-3-combat-list')
    rows = op.ctx.ocr_service.get_ocr_result_list()
    lines = mission_rows(op.last_screenshot, rows)
    assert [name for name, _, selected in lines if selected] == ['恶战开拓新道路']
    op.mission_name = '作战实力演技派'
    assert op.choose_mission().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)
    op = fixture('hdd-3-combat-list')
    op.mission_name = '恶战开拓新道路Ⅰ'
    op.mission_name = '[恶战]开拓新道路'
    assert op.choose_mission().is_success


def test_next_is_the_menu_button_until_deployment_shows():
    from src.navigation.hdd import press_next
    op = fixture('hdd-3-combat-list')
    op.mission_name = '恶战开拓新道路'
    assert press_next(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op = fixture('deployment')
    assert press_next(op, op.last_screenshot).is_success


@pytest.mark.parametrize('name', ['', '恶战开拓', '恶战开拓新道路Ⅰ', '作战实力演技派'])
def test_next_rejects_partial_or_changed_mission_selection(name):
    op = fixture('hdd-3-combat-list')
    op.mission_name = name
    assert op.click_next().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('screen,method,counter', [
    ('chapter-hub', 'choose_chapter', '_hdd_chapter_opens'),
    ('chapter-dropdown-fourth', 'choose_chapter', '_hdd_chapter_moves'),
    ('chapter-dropdown-interlude', 'choose_chapter', '_hdd_chapter_confirms'),
    ('mission-list', 'choose_chapter', '_hdd_backs'),
    ('hdd-3-left2', 'choose_mission_type', '_hdd_type_moves'),
    ('hdd-3-left3', 'choose_mission_type', '_hdd_type_opens'),
    ('hdd-3-combat-list', 'choose_mission', '_hdd_list_moves'),
    ('hdd-3-combat-list', 'click_next', '_hdd_next_presses'),
])
def test_hdd_rejected_input_does_not_consume_the_menu_limit(screen, method, counter):
    op = fixture(screen)
    op.mission_type = '战斗委托'
    op.mission_name = '作战实力演技派' if method == 'choose_mission' else '恶战开拓新道路'
    op.ctx.controller.btn_press.side_effect = [False, True]
    assert getattr(op, method)().result == R.RETRY
    assert not getattr(op, counter, 0) and not getattr(op, '_hdd_chapter_rounds', 0)
    assert getattr(op, method)().result == R.WAIT
    assert getattr(op, counter) == 1


def test_hdd_interaction_and_settlement_count_delivered_inputs_only():
    op = fixture('chapter-dialog', LifeOnLineApp)
    op.check_and_update_current_screen = Mock(return_value='大世界-普通')
    op.ctx.controller.interact.return_value = False
    assert op.interact().result == R.RETRY and not getattr(op, '_hdd_interact_requests', 0)
    op = battle_op('MISSION COMPLETE', '完成')
    op.ctx.controller.btn_press.return_value = False
    op._finish_presses = 0
    assert op.click_finished().result == R.RETRY and op._finish_presses == 0


def test_life_on_line_cyan_selection_and_split_ocr():
    op = fixture('hdd-3-combat-list')
    op.mission_name = '作战真拿命验收'
    def row(text, x, y):
        return SimpleNamespace(data=text, center=Rect(x, y, x + 40, y + 32).center)

    # 实机同一行的委托类型、名称和全搜集标记分开，下一步有时漏识别。
    op.ctx.ocr_service.get_ocr_result_list.return_value = [
        row('[恶战】指引：零号空洞的挑战', 992, 214), row('[作战】', 990, 828),
        row('真・拿命验收', 1082, 826), row('全搜集', 1502, 828),
        row('Fairy代行模式', 1210, 1014), row('委托详情', 1444, 1014)]
    screen = op.last_screenshot
    screen[180:880, 1180:1500] = 0
    screen[818:870, 1180:1450] = (0, 171, 230)
    assert op.choose_mission().is_success
    screen[205:254, 1180:1450] = (220, 50, 0)
    assert op.choose_mission().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
