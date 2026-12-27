"""第四赛季 1920×1080 实机菜单局部。仅连接模拟控制器，结束于备战。"""
from unittest.mock import call

import cv2
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation import bagel as nav
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from test_bagel_preset_replay import _frame
from zzz_od.application.bagel.defs import MAPS, MAP_JANUS, MAP_OUTSKIRTS


def _entry(matcher, target=MAP_JANUS, difficulty='困难', *, pad=True):
    op = _operation(difficulty)
    op.map_name = target
    op.other_map = MAP_OUTSKIRTS if target == MAP_JANUS else MAP_JANUS
    op.ctx.ocr_service = OcrService(matcher)
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.ctx.controller.background_mode = pad
    if not pad:
        op.ctx.screen_loader = ScreenContext()
        op.ctx.screen_loader.reload()
    return op


def _show(op, name):
    # 按原位置保留选图标题、等级、金额、按钮，以及中央通知或列表名称。
    image = cv2.imread(str(FIXTURES / 'season4' / f'map-{name}.png'))
    op.last_screenshot = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    op.last_screenshot_time += 1
    return op.last_screenshot


def test_station_unlock_and_reread_changed_difficulty_before_prepare(real_ocr):
    op = _entry(real_ocr)
    _show(op, 'keyboard')
    assert op.open_map().result == R.WAIT
    assert op.open_map().result == R.WAIT
    op.last_screenshot_time += 1
    assert op.open_map().result == R.RETRY
    _show(op, 'station')
    assert op.open_map().result == R.WAIT
    notice = _show(op, 'unlock')
    assert nav._map_header(op, notice) == (MAP_OUTSKIRTS, '困难')
    assert nav.map_selection(op, notice) is None
    assert op.open_map().result == R.WAIT
    assert op.open_map().result == R.WAIT
    op.last_screenshot_time += 1
    assert op.open_map().result == R.WAIT
    high = _show(op, 'outskirts-hazard')
    assert nav.map_selection(op, high) == (MAP_OUTSKIRTS, '高危')
    assert op.open_map().is_success
    assert op.choose_map().result == R.WAIT
    _show(op, 'janus-hard')
    assert op.choose_map().is_success
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT
    op.last_screenshot = _frame('prepare1')
    assert op.open_prepare().is_success
    assert op.verify_zero_loadout().is_fail
    op.allow_clear_loadout = True
    assert op.verify_zero_loadout().status == '需要清空启动战备'
    op.loadout_preset = '2'
    assert op.verify_zero_loadout().status == '选择预设'
    assert not op.zero_checked
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_dpad_right', press_time=.12), call('xbox_a', press_time=.12), call('xbox_a', press_time=.12),
        call('xbox_dpad_down', press_time=.12), call('xbox_a', press_time=.12),
    ]
    op.ctx.controller.click.assert_not_called()


def test_station_without_old_title_recognized_in_keyboard_mode(real_ocr):
    op = _entry(real_ocr, pad=False)
    _show(op, 'keyboard')
    assert op._at_main_page()
    op.ctx.controller.click.assert_not_called()


def test_outskirts_normal_retries_only_after_new_map_frame_and_reads_prepare(real_ocr):
    op = _entry(real_ocr, MAP_OUTSKIRTS, '常规')
    screen = _show(op, 'outskirts-normal')
    assert nav.map_selection(op, screen) == (MAP_OUTSKIRTS, '常规')
    assert nav._recommended_value(nav._words(op, screen, nav._MAP_VALUE), '推荐装备价值') == '12000'
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT
    assert op.open_prepare().result == R.WAIT
    op.last_screenshot_time -= 1
    assert op.open_prepare().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op.last_screenshot_time += 2
    assert op.open_prepare().result == R.WAIT
    screen = _show(op, 'outskirts-prepare')
    assert op.open_prepare().is_success
    assert nav.prepare_recommended_value(op, screen) == op.target_recommended_value == '12000'
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)] * 2
    op.handle_init()
    assert op._bagel_menu_input_frame is None


def test_return_to_map_requires_a_new_frame_before_retry_and_difficulty_switch(real_ocr):
    op = _entry(real_ocr, MAP_OUTSKIRTS, '困难')
    _show(op, 'outskirts-prepare')
    assert op.return_to_map().result == R.WAIT
    for stamp in (1, 0, float('nan'), float('inf')):
        op.last_screenshot_time = stamp
        assert op.return_to_map().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    op.last_screenshot_time = 2
    assert op.return_to_map().result == R.WAIT
    _show(op, 'outskirts-normal')
    assert op.return_to_map().is_success
    assert op.choose_difficulty().result == R.WAIT
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_b', press_time=.12), call('xbox_b', press_time=.12), call('xbox_rb', press_time=.12)]


@pytest.mark.parametrize('wide,narrow', [
    (['④推荐价值：12000'], ['推荐价值：72100']),
    (['④推荐价值：12000'], []),
    (['④推荐价值：12000'], ['推荐价值：12000', '72100']),
    (['④推荐价值：1200'], ['推荐价值：12000']),
    (['④推荐价值：12000', '72100'], ['推荐价值：12000']),
    (['4推荐价值：12000'], ['推荐价值：12000']),
])
def test_prepare_icon_reread_rejects_incomplete_or_conflicting_values(monkeypatch, wide, narrow):
    op = _operation('常规')
    reads = iter([wide, narrow])
    monkeypatch.setattr(nav, '_words', lambda *_: next(reads))
    assert nav.prepare_recommended_value(op, None) is None


def test_preset_start_never_unloads_nonempty_container(real_ocr, monkeypatch):
    op = _entry(real_ocr)
    op.allow_clear_loadout = True
    op.loadout_preset = '2'
    op.last_screenshot = _frame('prepare1')
    monkeypatch.setattr(nav, 'prepare_containers', lambda *_: {'背包数量': '1/35', '安全箱数量': '0/2'})
    result = op.verify_zero_loadout()
    assert result.is_fail and '背包和安全箱为空' in result.status
    assert not op.clear_attempted and not op.zero_checked
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('pad', [True, False])
def test_unlock_at_start_blocks_stale_frame_and_resets_on_init(real_ocr, pad):
    op = _entry(real_ocr, pad=pad)
    _show(op, 'unlock')
    assert op.open_hub().result == R.WAIT
    assert op.open_hub().result == R.WAIT
    _show(op, 'outskirts-hazard')
    op.last_screenshot_time -= 1
    assert op.open_map().result == R.WAIT
    assert op.ctx.controller.btn_press.call_count == int(pad)
    assert op.ctx.controller.click.call_count == int(not pad)
    op.handle_init()
    assert op._bagel_unlock_frame is None


@pytest.mark.parametrize('area', [
    (826, 449, 1094, 530), (1280, 526, 1451, 597), (830, 622, 1090, 673),
    (875, 698, 1045, 763), (670, 622, 800, 673), (1120, 622, 1250, 673),
])
def test_incomplete_or_ambiguous_unlock_never_sends_input(real_ocr, area):
    op = _entry(real_ocr, MAP_OUTSKIRTS)
    screen = _show(op, 'unlock')
    left, top, right, bottom = area
    screen[top:bottom, left:right] = (255, 220, 0) if left in (670, 1120) else 0
    assert op.open_map().result == R.WAIT
    assert not op.choose_map().is_success
    assert not op.choose_difficulty().is_success
    assert not op.open_prepare().is_success
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('target,steps', [(MAP_JANUS, 1), (MAP_OUTSKIRTS, 2)])
def test_blackwater_can_be_left_in_both_input_modes(real_ocr, target, steps):
    op = _entry(real_ocr, target)
    assert nav.map_selection(op, _show(op, 'blackwater')) == ('黑水基地', '困难')
    assert op.open_map().is_success
    assert op.choose_map().result == R.WAIT
    _show(op, 'janus-hard')
    if steps == 2:
        assert op.choose_map().result == R.WAIT
        _show(op, 'outskirts-hard')
    assert op.choose_map().is_success
    assert op.choose_difficulty().is_success
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_dpad_up', press_time=.12)] * steps

    keyboard = _entry(real_ocr, target, pad=False)
    _show(keyboard, 'blackwater')
    assert keyboard.choose_map().result == R.WAIT
    assert keyboard.choose_map().result == R.WAIT
    keyboard.ctx.controller.click.assert_called_once()
    point = keyboard.ctx.controller.click.call_args.args[0]
    assert (point.x, point.y) == (360, 528 if steps == 1 else 318)
    _show(keyboard, 'janus-hard' if steps == 1 else 'outskirts-hard')
    assert keyboard.choose_map().is_success
    assert keyboard.choose_difficulty().is_success


@pytest.mark.parametrize('pad', [True, False])
def test_new_account_closed_map_cards_stop_before_input(real_ocr, pad):
    from zzz_od.application.bagel.defs import MAP_BLACKWATER, MAP_RALLY

    scene = cv2.imread(str(FIXTURES / 'season4/map-locked-outskirts.jpg'))
    frame = cv2.cvtColor(scene, cv2.COLOR_BGR2RGB)
    for target in (MAP_BLACKWATER, MAP_RALLY):
        op = _entry(real_ocr, target, '常规', pad=pad)
        op.last_screenshot = frame
        assert nav.map_selection(op, frame) == (MAP_OUTSKIRTS, '常规')
        result = op.choose_map()
        assert result.is_fail and result.status == f'{target}未解锁'
        if pad:
            op.prepare_shortcut_entry = True
            result = op.open_hub()
            assert result.is_fail and result.status == f'{target}未解锁'
        op.ctx.controller.btn_press.assert_not_called()
        op.ctx.controller.click.assert_not_called()
    op = _entry(real_ocr, MAP_JANUS, '常规', pad=pad)
    op.last_screenshot = frame
    assert not nav.map_card_locked(op, frame)


def test_only_guarded_map_preview_skips_first_transport(real_ocr, monkeypatch):
    from onedragon.base.operation import dry_run

    op = _entry(real_ocr, MAP_OUTSKIRTS, '常规')
    op.prepare_shortcut_entry = True
    op.last_screenshot = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'season4/map-locked-outskirts.jpg')), cv2.COLOR_BGR2RGB)
    op._at_main_page = lambda: False
    op._has = lambda *a: False
    monkeypatch.setattr(dry_run, 'previewing', lambda: True)
    monkeypatch.setattr(dry_run, 'stop_before', lambda: {'贝果-确认入场'})
    result = op.open_hub()
    assert result.is_success and result.status is None
    op.claim_auction = True
    assert op.open_hub().status == '需要快捷手册入口'
    op.claim_auction = False
    op.red_tracker = object()
    assert op.open_hub().status == '需要快捷手册入口'
    op.red_tracker = None
    monkeypatch.setattr(dry_run, 'stop_before', lambda: {'不相关断点'})
    assert op.open_hub().status == '需要快捷手册入口'
    monkeypatch.setattr(dry_run, 'stop_before', lambda: {'贝果-确认入场'})
    monkeypatch.setattr(dry_run, 'previewing', lambda: False)
    assert op.open_hub().status == '需要快捷手册入口'
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


def test_blackwater_is_a_runnable_target(real_ocr):
    assert '黑水基地' in MAPS
    op = _entry(real_ocr, '黑水基地')
    _show(op, 'blackwater')
    assert op.choose_map().is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name,target', [('janus', MAP_JANUS), ('outskirts', MAP_OUTSKIRTS)])
def test_real_hard_to_hazard_and_back(real_ocr, name, target):
    op = _entry(real_ocr, target, '高危')
    _show(op, name + '-hard')
    assert op.choose_difficulty().result == R.WAIT
    _show(op, name + '-hazard')
    assert op.choose_difficulty().is_success
    op.difficulty = '困难'
    assert op.choose_difficulty().result == R.WAIT
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_rb', press_time=.12), call('xbox_lb', press_time=.12)]


@pytest.mark.parametrize('amount', ['⚽7210', '72⚽100', '⚽72100K', '⚽⚽72100', '消耗72100', '⚽72100元'])
def test_coin_ocr_fix_rejects_partial_or_unrelated_text(amount):
    assert nav._recommended_value(['推荐装备价值：' + amount], '推荐装备价值') is None
    assert nav._recommended_value(['推荐价值：⚽72100'], '推荐价值') is None


@pytest.mark.parametrize('pad', [True, False])
def test_real_blackwater_high_risk_and_locked_rally(real_ocr, pad):
    from zzz_od.application.bagel.defs import MAP_BLACKWATER, MAP_RALLY
    frame = cv2.cvtColor(cv2.imread(str(FIXTURES / 'screens/map_blackwater_high_risk.webp')), cv2.COLOR_BGR2RGB)
    op = _entry(real_ocr, MAP_BLACKWATER, '高危', pad=pad)
    op.last_screenshot = frame
    assert nav.map_selection(op, frame) == (MAP_BLACKWATER, '高危')
    assert op.choose_map().is_success
    op.map_name = MAP_RALLY
    outcome = op.choose_map()
    assert outcome.is_fail and '未解锁' in outcome.status
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()
