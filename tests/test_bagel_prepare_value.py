"""用实帧和替身控制器核对选图、备战的推荐价值，全程不连接游戏。"""
from time import time
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from src.navigation import bagel as nav
from test_bagel_entry_navigation import FIXTURES, _operation, _rows, real_ocr  # noqa: F401
from test_bagel_preset_replay import _frame as preset_frame


def _empty_carry(op):
    # 金额夹具仅有两个局部，携带状态单独用 12 月 9 日的备战截图验证。
    op._read_carry = Mock(return_value=({'背包数量': '0/15', '安全箱数量': '0/1'}, [False] * 10))


def _replay(op, matcher, name, source):
    op.ctx.ocr_service = OcrService(ocr_matcher=matcher)
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()
    op.ctx.controller.frame_geometry = {'source': source}
    path = FIXTURES / f'entry-{name}.png'
    image = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    if name.startswith('value-'):
        # 键鼠录像先按运行时缩放到 1920×1080，仅留两个局部，按上下顺序拼存，去掉 UID。
        screen = np.zeros((1080, 1920, 3), np.uint8)
        if name.startswith('value-map-'):
            screen[195:365, 615:1120] = image[:170, :505]
            screen[835:982, 1090:1750] = image[170:]
        else:
            screen[835:975, 995:1290] = image[:140, :295]
            screen[810:975, 1520:1850] = image[140:]
        image = screen
    op.last_screenshot = image
    return image


@pytest.mark.parametrize('name,source,location,tier', [
    ('map-normal', [3024, 1898], '雅努斯幻境', '常规'),
    ('value-map-a-hazard', [1280, 720], '城郊幻境', '高危'),  # A 00:00.0
    ('value-map-b-hard', [1152, 720], '城郊幻境', '困难'),  # B 01:40.0，城郑幻境、推荐等级LV.40
])
def test_real_map_value_and_level_agree(real_ocr, name, source, location, tier):
    op = _operation(tier)
    op.map_name = location
    screen = _replay(op, real_ocr, name, source)
    assert nav.map_selection(op, screen) == (location, tier)
    words = nav._words(op, screen, nav._menu(op, nav._MAP_VALUE))
    assert nav._recommended_value(words, '推荐装备价值') == op.target_recommended_value
    assert op.choose_map().is_success
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)

    # 金额应与当前页签一致。切换难度时，当前页签和目标页签不同属于正常情况。
    other = _operation('高危' if tier != '高危' else '困难')
    other.map_name = location
    other.ctx.ocr_service = op.ctx.ocr_service
    other.ctx.controller.frame_geometry = op.ctx.controller.frame_geometry
    other.last_screenshot = screen
    assert other.choose_difficulty().result == R.WAIT
    other.ctx.controller.btn_press.assert_called_once_with(
        'xbox_lb' if tier == '高危' else 'xbox_rb', press_time=.12)


@pytest.mark.parametrize('words', [
    ['推荐装备价值：😂', '12000'], ['推荐装备价值：', '@12000'],
    ['推荐装备价值：', '⚽', '12000'], ['推荐装备价值：⚽12000'],
])
def test_native_map_coin_may_share_either_box(words):
    assert nav._recommended_value(words, '推荐装备价值') == '12000'


@pytest.mark.parametrize('words', [
    ['推荐装备价值：12', '000'], ['推荐装备价值：', '12', '000'],
    ['推荐装备价值：😂', '@12000'], ['推荐装备价值：', '@12000K'],
    ['推荐装备价值：-12000'], ['推荐装备价值：😂', '12000', '12000'],
    ['推荐装备价值：', '1@2000'], ['推荐装备价值：', '额外', '12000'],
])
def test_native_map_coin_never_joins_partial_or_conflicting_digits(words):
    assert nav._recommended_value(words, '推荐装备价值') is None


@pytest.mark.parametrize('target', ['困难', '高危'])
@pytest.mark.parametrize('value', ['258000', '72', '72100K'])
def test_map_inconsistent_or_incomplete_value_blocks_confirm_and_switch(target, value):
    op = _operation(target)
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    _rows(op, [
        {'text': '雅努斯幻境', 'rect': [650, 210, 140, 30]},
        {'text': '推荐等级：LV.40', 'rect': [650, 290, 180, 30]},
        {'text': '推荐装备价值：', 'rect': [1118, 899, 174, 28]},
        {'text': value, 'rect': [1336, 899, 88, 28]},
        {'text': '前往备战', 'rect': [1500, 900, 160, 30]},
    ])
    assert op.choose_difficulty().result == R.RETRY
    assert op.open_prepare().result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('name,source,tier,value', [
    ('prepare', [3024, 1898], '常规', '12000'),
    ('prepare-169', [1920, 1080], '常规', '12000'),
    ('value-prepare-a-hazard', [1280, 720], '高危', '258000'),  # A 00:02.0
    ('value-prepare-b-hard', [1152, 720], '困难', '72100'),  # B 00:48.0
    ('value-prepare-b-hazard', [1152, 720], '高危', '258000'),  # B 01:32.0，红底
])
def test_real_prepare_value_checked_before_start(real_ocr, name, source, tier, value):
    op = _operation(tier)
    screen = _replay(op, real_ocr, name, source)
    assert nav.prepare_recommended_value(op, screen) == value
    result = nav.start_from_prepare(op, screen)
    if name.startswith('value-'):
        # A、B 两段键鼠录像均能读到金额，但「前往空洞」没有手柄按键。
        assert result.result == R.RETRY and '手柄出发按键' in result.status
        op.ctx.controller.btn_press.assert_not_called()
    else:
        assert result.is_success
        op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)

    other = _operation('高危' if tier != '高危' else '困难')
    other.ctx.ocr_service = op.ctx.ocr_service
    other.ctx.screen_loader = op.ctx.screen_loader
    other.ctx.controller.frame_geometry = op.ctx.controller.frame_geometry
    other.last_screenshot = screen
    other.zero_checked = True
    _empty_carry(other)
    other.last_screenshot_time = 10
    result = other.confirm_entry()
    assert result.is_fail and value in result.status and other.target_recommended_value in result.status
    assert other._entry_clicked_at is None
    other.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('target,allowed', [('困难', True), ('高危', False)])
def test_keyboard_entry_checks_same_prepare_value(real_ocr, target, allowed):
    op = _operation(target)
    _empty_carry(op)
    op.last_screenshot_time = 10
    op.ctx.controller.background_mode = False
    op.operation_start_time = time()
    op.pause_total_time = 0
    op.zero_checked = True
    op._has = lambda area, page: (area, page) == ('预设组合', '贝果-备战')
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    _replay(op, real_ocr, 'value-prepare-b-fade', [1152, 720])
    assert op.confirm_entry().result == R.RETRY
    op.round_by_find_and_click_area.assert_not_called()
    op.last_screenshot_time += 1
    screen = _replay(op, real_ocr, 'value-prepare-b-hard', [1152, 720])
    result = op.confirm_entry()
    if allowed:
        assert result.result == R.WAIT
        op.round_by_find_and_click_area.assert_called_once_with(screen, '贝果-备战', '前往空洞', pre_delay=0)
    else:
        assert result.is_fail and '72100' in result.status
        op.round_by_find_and_click_area.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


def test_keyboard_fade_in_never_triggers_pad_start(real_ocr):
    op = _operation('困难')
    _empty_carry(op)
    op.last_screenshot_time = 10
    op.operation_start_time = time()
    op.pause_total_time = 0
    op.zero_checked = True
    screen = _replay(op, real_ocr, 'value-prepare-b-fade', [1152, 720])  # B 02:40.0
    assert nav.prepare_visible(op, screen)
    assert op.confirm_entry().result == R.RETRY
    assert op._entry_clicked_at is None
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot_time += 1
    _replay(op, real_ocr, 'value-prepare-b-hard', [1152, 720])
    assert op.confirm_entry().result == R.RETRY
    assert op._entry_clicked_at is None
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('words', [[], ['72100'], ['当前价值：72100'], ['推荐价值：7210'],
                                  ['推荐价值：72', '100'], ['推荐价值：72100', '258000']])
def test_ambiguous_prepare_value_never_sends_start(words):
    op = _operation('困难')
    screen = np.zeros((1080, 1920, 3), np.uint8)
    _rows(op, [
        {'text': '预设组合', 'rect': [1086, 866, 114, 35]},
        {'text': '前往空洞', 'rect': [1636, 868, 118, 33]},
        *[{'text': word, 'rect': [1560 + 140 * i, 826, 115, 26]} for i, word in enumerate(words)],
    ])
    assert nav.start_from_prepare(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def _entry_over_prepare(pad, *extra, value='12000'):
    op = _operation('常规')
    _empty_carry(op)
    op.operation_start_time = time() - 10
    op.pause_total_time = 0
    op.zero_checked = True
    op.ctx.controller.background_mode = pad
    op.last_screenshot_time = 10
    op.last_screenshot = np.zeros((1080, 1920, 3), np.uint8)
    if pad:
        recorded = cv2.imread(str(FIXTURES / 'entry-prepare.png'))
        op.last_screenshot[865:900, 1560:1620] = recorded[865:900, 1560:1620, ::-1]
    op.in_run_hud = Mock(return_value=False)
    op.is_bagel_result = Mock(return_value=False)
    op.round_by_find_and_click_area = Mock(return_value=op.round_success())
    op.round_by_find_area = lambda _, page, area: (
        op.round_success() if (page, area) == ('贝果-备战', '预设组合') else op.round_retry())
    _rows(op, [
        {'text': '预设组合', 'rect': [1086, 866, 114, 35]},
        {'text': '前往空洞', 'rect': [1636, 868, 118, 33]},
        {'text': f'推荐价值：{value}', 'rect': [1566, 826, 238, 26]},
        *[{'text': word, 'rect': [x, y, 80, 26]} for word, x, y in extra],
    ])
    return op


@pytest.mark.parametrize('pad,reclick', [(True, False), (False, False), (False, True)])
@pytest.mark.parametrize('overlay', [
    ('确 认', 1102, 621), ('取消', 798, 604), ('确认', 938, 673), ('确认', 1060, 810),
    ('确 定', 990, 620), ('确认购买', 1020, 621), ('取消操作', 780, 620), ('扣 款500', 830, 480),
    ('需要支 付物资', 750, 482), ('是否继续前往？', 850, 510),
])
def test_central_overlay_blocks_first_entry_and_keyboard_reclick(pad, reclick, overlay):
    op = _entry_over_prepare(pad, overlay)
    if reclick:
        op._entry_clicked_at = 1
    assert op.confirm_entry().is_fail
    assert op._entry_clicked_at == (1 if reclick else None)
    assert not op._entry_reclicked
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


def test_real_ocr_blocks_dialog_buttons_over_readable_prepare(real_ocr):
    op = _operation('常规')
    op.zero_checked = True
    screen = _replay(op, real_ocr, 'prepare', [3024, 1898])
    # 将手柄弹窗的按钮行叠到实帧，模拟正文漏读、备战信息仍然清晰的情况。
    dialog = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p9-entry-start.png')), cv2.COLOR_BGR2RGB)
    screen[585:730] = dialog[585:730]
    assert nav.prepare_visible(op, screen)
    assert nav.prepare_recommended_value(op, screen) == '12000'
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('pad', [True, False])
@pytest.mark.parametrize('area', ['投资标题', '确认'])
def test_preexisting_dialog_area_blocks_first_request(area, pad):
    op = _entry_over_prepare(pad)
    op._has = lambda name, page: (page, name) in [('贝果-入场确认', area), ('贝果-备战', '预设组合')]
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


def test_keyboard_reclick_propagates_value_conflict():
    op = _entry_over_prepare(False, value='72100')
    op._entry_clicked_at = 1
    result = op.confirm_entry()
    assert result.is_fail and '72100' in result.status
    op.round_by_find_and_click_area.assert_not_called()


def test_keyboard_reclick_requires_fresh_prepare_and_ignores_unrelated_footer():
    op = _entry_over_prepare(False, ('取消出战', 1518, 977), ('确认', 1610, 975))
    assert op.confirm_entry().result == R.WAIT
    op.operation_start_time -= 4
    assert op.confirm_entry().result == R.WAIT
    assert op.round_by_find_and_click_area.call_count == 1
    op.last_screenshot_time += 4
    assert op.confirm_entry().status == '补点前往空洞'
    op.last_screenshot_time += 4
    assert op.confirm_entry().result == R.WAIT
    assert op.round_by_find_and_click_area.call_count == 2
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('pad', [True, False])
@pytest.mark.parametrize('change', ['stop', 'pause', 'controller'])
def test_entry_rechecks_state_after_reading_value(monkeypatch, pad, change):
    op = _entry_over_prepare(pad)
    op.ctx.controller.game_config.get_action_keys.return_value = {'move_w': 'w', 'interact': 'f'}

    def interrupt(*_):
        if change == 'stop':
            op.ctx.run_context.is_context_running = False
        elif change == 'pause':
            op.handle_pause()
        else:
            op.ctx.controller.background_mode = not pad
        return op.target_recommended_value

    monkeypatch.setattr(nav, 'prepare_recommended_value', interrupt)
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_not_called()
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('error', [False, True])
def test_entry_executor_stops_start_without_automatic_retry(error):
    op = _entry_over_prepare(True)
    op.ctx.run_context.is_context_stop = op.ctx.run_context.is_context_pause = False
    op.ctx.dismiss_info_popup = None
    op.screenshot = Mock()
    op._log_failure_screen = Mock()
    op.after_operation_done = Mock()
    init = op._init_before_execute

    def start_on_entry():
        init()
        op._current_node = op._node_map['确认入场并等待加载']
        op.zero_checked = True

    op._init_before_execute = start_on_entry
    if error:
        op.ctx.controller.btn_press.side_effect = OSError('delivery unknown')
    op.ctx.controller.btn_press.return_value = False
    result = op.execute()
    assert not result.success
    assert ('异常' if error else '无法确认手柄入场请求是否生效，保留现场') in result.status
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)


def test_pad_entry_never_falls_back_to_keyboard_reclick():
    op = _entry_over_prepare(True)
    assert op.confirm_entry().status == '等待入场提示'
    op.last_screenshot_time += 4
    op.operation_start_time -= 4
    op.ctx.controller.background_mode = False
    assert op.confirm_entry().is_fail
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    op.round_by_find_and_click_area.assert_not_called()


@pytest.mark.parametrize('change', ['empty', 'equipped', 'obscured', 'controller'])
def test_last_empty_loadout_check_with_recorded_prepare(real_ocr, change):
    op = _operation('常规')
    del op.round_by_find_area
    op.ctx.ocr_service = OcrService(real_ocr)
    op.ctx.screen_loader = ScreenContext()
    op.ctx.screen_loader.reload()
    op.ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op.operation_start_time = time()
    op.pause_total_time = 0
    frame = np.zeros((1080, 1920, 3), np.uint8)
    crop = cv2.imread(str(FIXTURES / 'season4/empty-prepare.png'))
    frame[214:975, 995:1850] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    op.last_screenshot, op.last_screenshot_time = frame, 10
    assert op.verify_zero_loadout().is_success and op.zero_checked
    for stamp in (10, 9, float('nan')):
        op.last_screenshot_time = stamp
        assert op.confirm_entry().status == '等待备战新画面'
    op.ctx.controller.btn_press.assert_not_called()
    op.last_screenshot, op.last_screenshot_time = frame.copy(), 11
    if change == 'equipped':
        # 只替换一个已装备格，其他九格与容器读数都不变。
        op.last_screenshot[260:340, 1480:1560] = preset_frame('prepare2')[260:340, 1480:1560]
    elif change == 'obscured':
        op.last_screenshot[260:340, 1480:1560] = 0
    elif change == 'controller':
        op.ctx.controller.background_mode = False
    result = op.confirm_entry()
    if change == 'empty':
        assert result.status == '等待入场提示'
        op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    else:
        assert result.result == (R.RETRY if change == 'obscured' else R.FAIL)
        assert op._entry_clicked_at is None
        op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('card,backpack,stored', [
    (False, '1/15', '0/1'), (False, '0/15', '1/1'), (True, '0/15', '0/1'), (True, '0/15', '2/2'),
])
def test_keyboard_reclick_requires_unchanged_carry(card, backpack, stored):
    op = _entry_over_prepare(False)
    op.carry_card = card
    op._read_carry.return_value = ({'背包数量': '0/15', '安全箱数量': '1/1' if card else '0/1'}, [False] * 10)
    assert op.confirm_entry().status == '等待入场提示'
    op.operation_start_time -= 4
    op.last_screenshot_time += 4
    op._read_carry.return_value = ({'背包数量': backpack, '安全箱数量': stored}, [False] * 10)
    assert op.confirm_entry().is_fail and not op.zero_checked
    assert not op._entry_reclicked and not op.clear_attempted
    op.round_by_find_and_click_area.assert_called_once()
