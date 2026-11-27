"""Replay the captured gamepad entry sequence without entering a game."""
import json
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from onedragon.base.operation import dry_run
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.bagel.operation.deposit import BagelDeposit
from zzz_od.application.bagel.operation.exit import BagelExit
from zzz_od.application.bagel.operation.go_back import BagelReturn
from zzz_od.application.bagel.vision.template import has_template, input_template_id
from zzz_od.application.bagel.vision.map_locator import MultiMapLocator, crop_minimap, load_map_locators
from zzz_od.application.bagel.operation.enter import BagelEnter
from zzz_od.application.bagel.operation import enter


FIXTURES = Path(__file__).parent / 'fixtures/bagel'


def _rows(op, ocr):
    """Feed recorded OCR rows through the area filter the game code applies."""
    rows = [(row['text'], Rect(x, y, x + w, y + h))
            for row in ocr for x, y, w, h in [row['rect']]]

    def read_rows(image, rect, **_):
        return [SimpleNamespace(data=text, center=box.center, x=box.center.x, y=box.center.y) for text, box in rows
                if rect.x1 <= box.x1 and box.x2 <= rect.x2 and rect.y1 <= box.y1 and box.y2 <= rect.y2]

    op.ctx.ocr_service.get_ocr_result_list = read_rows

    def convert_rows(items):
        result = {}
        for item in items:
            result.setdefault(item.data, []).append(item)
        return result

    op.ctx.ocr_service.convert_list_to_map = convert_rows
    areas = {'计时': Rect(1590, 46, 1775, 110), '提示': Rect(420, 455, 1500, 590)}
    op.ctx.screen_loader.get_area.side_effect = lambda _, name: (
        SimpleNamespace(pc_rect=areas[name], color_range=None) if name in areas else None
    )


def _show(op, name):
    prefix = '' if name.startswith(('p1-', 'p3-', 'p8-', 'p9-', 'p12-')) else 'entry-'
    path = FIXTURES / f'{prefix}{name}.png'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    result = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    _rows(op, result.get('result', result)['ocr'])


def _operation(difficulty):
    ctx = Mock()
    ctx.controller.background_mode = True
    ctx.controller.frame_geometry = {'source': [3024, 1898]}  # the client the fixtures were captured from
    ctx.game_config.background_gamepad_type = 'xbox'
    op = BagelEnter(ctx, difficulty=difficulty)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    return op


def test_hub_focus_and_map_selection_required_before_preparation():
    op = _operation('常规')
    _show(op, 'hub')
    assert op.open_map().result == R.WAIT
    _show(op, 'map-outskirts')
    assert op.open_map().is_success
    assert op.choose_map().result == R.WAIT
    _show(op, 'map-normal')
    assert op.choose_map().is_success
    assert op.choose_difficulty().is_success
    assert op.open_prepare().result == R.WAIT
    _show(op, 'prepare')
    assert op.open_prepare().is_success
    assert op.ctx.controller.btn_press.call_args_list == [
        call('xbox_a', press_time=.12), call('xbox_dpad_down', press_time=.12), call('xbox_a', press_time=.12),
    ]


def test_high_risk_lock_reports_game_message_without_confirming():
    op = _operation('高危')
    _show(op, 'map-normal')
    assert op.choose_difficulty().result == R.WAIT
    _show(op, 'map-locked')
    result = op.choose_difficulty()
    assert result.is_fail and result.status == '雅努斯幻境·高危未解锁：推进后续[首要委托]解锁'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_rb', press_time=.12)


def test_preparation_capacity_zero_does_not_override_occupied_equipment():
    op = _operation('常规')
    _show(op, 'prepare')
    result = op.verify_zero_loadout()
    assert result.is_fail and '无法确认零携带' in result.status
    assert '0/15' in result.status and '0/1' in result.status
    assert not op.zero_checked
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('stop_before_entry', [True, False])
def test_only_entry_confirmation_node_can_send_first_input(monkeypatch, stop_before_entry):
    op = _operation('常规')
    _show(op, 'prepare')
    monkeypatch.setattr(enter, 'carried_slot_state', lambda *_: False)
    op.ctx.run_context.is_context_stop = False
    op.ctx.run_context.is_context_pause = False
    op.ctx.dismiss_info_popup = None
    op.screenshot = lambda: None
    op.after_operation_done = Mock()
    init = op._init_network

    def start_on_preparation():
        init()
        op._current_node = op._node_map['核对零携带']

    op._init_network = start_on_preparation
    actions = []

    def press(key, **_):
        actions.append((op._current_node.cn, key))
        return True

    op.ctx.controller.btn_press.side_effect = press
    op.last_screenshot_time = time()
    op.is_bagel_result = lambda: bool(actions)
    node = '确认入场并等待加载'
    dry_run.set_stop_before([node] if stop_before_entry else [])
    try:
        result = op.execute()
        hits = dry_run.hits()
    finally:
        dry_run.set_stop_before(())
    assert result.success is not stop_before_entry
    assert actions == ([] if stop_before_entry else [(node, 'xbox_start')])
    assert [hit['node'] for hit in hits] == ([node] if stop_before_entry else [])


def test_nonzero_preparation_warning_is_not_auto_confirmed():
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    _show(op, 'p9-entry-start')
    result = op.confirm_entry()
    assert result.is_fail and '未核对常规零战备价值' in result.status
    op.ctx.controller.btn_press.assert_not_called()


def test_regular_entry_confirms_sampled_warning_once():
    op = _operation('常规')
    op.operation_start_time = time() - 2
    op.pause_total_time = 0
    op.zero_checked = True
    op._entry_clicked_at = 1
    _show(op, 'p9-entry-after-weapon')
    assert op.confirm_entry().result == R.WAIT
    assert op.confirm_entry().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    _show(op, 'p1-run-hud')
    assert op.confirm_entry().status == '已进入雅努斯幻境常规'
    op.ctx.controller.click.assert_not_called()


def test_exit_opens_the_menu_when_ocr_cannot_read_the_countdown():
    """Live 16:9 run: OCR returned no countdown row, the run was left to time out."""
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [2560, 1440]}
    exit_op = BagelExit(ctx)
    exit_op._after_round_wait = Mock()
    exit_op.round_by_find_area = Mock(return_value=exit_op.round_retry())
    _show(exit_op, 'p1-run-hud-169')
    assert exit_op.in_run_hud()
    assert exit_op.open_menu().result == R.WAIT
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == ['xbox_start']


def test_exit_requires_observed_transition_before_next_button():
    ctx = _operation('常规').ctx
    exit_op = BagelExit(ctx)
    exit_op._after_round_wait = Mock()
    exit_op.node_clicked = False
    exit_op.round_by_find_area = Mock(return_value=exit_op.round_retry())
    _show(exit_op, 'p1-run-hud')
    assert exit_op.open_menu().result == R.WAIT
    _show(exit_op, 'p8-run-pause')
    assert not exit_op.in_run_hud()
    assert exit_op.open_menu().status == '已到暂停菜单'
    assert exit_op.click_exit().result == R.WAIT
    assert exit_op.click_exit().result == R.WAIT
    _show(exit_op, 'p8-run-exit-confirm')
    assert exit_op.click_exit().status == '已到退出确认'
    assert exit_op.confirm_exit().result == R.WAIT
    assert exit_op.confirm_exit().result == R.WAIT
    _show(exit_op, 'p9-run-result')
    assert exit_op.confirm_exit().status == '已到贝果结算'
    assert exit_op.wait_result().result == R.WAIT
    assert exit_op.wait_result().result == R.WAIT
    _show(exit_op, 'p9-run-warehouse')
    assert exit_op.wait_result().is_success
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == [
        'xbox_start', 'xbox_y', 'xbox_a', 'xbox_a',
    ]
    ctx.controller.click.assert_not_called()


def test_minimap_restores_live_geometry_without_changing_foreground_crop():
    op = _operation('常规')
    _show(op, 'p1-run-hud')
    op.ctx.controller.frame_geometry = {'source': [3024, 1898]}
    rect = Rect(1533, 206, 1734, 407)
    locator = MultiMapLocator(load_map_locators())
    locator.lock_map('雅努斯幻境')
    op.ctx.controller.background_mode = False
    assert locator.locate(crop_minimap(op.ctx, op.last_screenshot, rect)) is None
    op.ctx.controller.background_mode = True
    result = locator.locate(crop_minimap(op.ctx, op.last_screenshot, rect))
    assert result is not None and result[0].name == '雅努斯幻境/Custom'
    assert abs(result[2][0] - 602) <= 3 and abs(result[2][1] - 18) <= 3


def test_sampled_controller_interact_glyph_is_distinct_from_plain_hud():
    op = _operation('常规')
    rect = Rect(1267, 430, 1323, 750)
    template = input_template_id(op.ctx, 'interact_key_f')
    _show(op, 'p3-run-prompt')
    assert has_template(op.last_screenshot, rect, template, .85)
    _show(op, 'p1-run-hud')
    assert not has_template(op.last_screenshot, rect, template, .85)


def test_empty_warehouse_returns_without_deposit_or_sale():
    ctx = _operation('常规').ctx
    deposit = BagelDeposit(ctx)
    deposit._after_round_wait = Mock()
    deposit.round_by_find_area = Mock(return_value=deposit.round_retry())
    _show(deposit, 'p9-run-warehouse')
    result = deposit.prepare_and_click()
    assert result.is_success and result.status == deposit.STATUS_EMPTY
    assert deposit.warehouse_before == 26
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()
    back = BagelReturn(ctx)
    back._after_round_wait = Mock()
    back.round_by_find_area = Mock(return_value=back.round_retry())
    _show(back, 'p9-run-warehouse')
    assert back.return_station().is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)
    _show(back, 'p9-warehouse-return')
    assert back.wait_entry().status == '已返回贝果入口'


def test_presets_open_by_held_x_only_outside_agent_focus():
    from src.navigation.bagel import open_presets
    op = _operation('常规')
    _show(op, 'prepare')
    assert open_presets(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    op.ctx.controller.btn_press.reset_mock()
    _show(op, 'p12-prepare-item-focus')
    assert open_presets(op, op.last_screenshot).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_x', press_time=1.0)
    op.ctx.controller.btn_press.reset_mock()
    _show(op, 'p12-preset-panel')
    assert open_presets(op, op.last_screenshot).is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_preset_panel_page_and_card_headers_from_the_fixture_rows():
    """p12 回放：面板页数解析 (2/5)；卡头读出 0/6600、价值 29500、未命名方案 三条。

    录制行里卡 1 的序号 `1` 本来就没被整帧 OCR 读出（真后端在裁带里也不稳定读单数字），
    名称字段允许为空——预设按名选择以用户改名后的中文名为前提，序号行不参与。
    """
    from src.navigation.bagel import preset_cards, preset_page, preset_panel_visible
    op = _operation('常规')
    _show(op, 'p12-preset-panel')
    assert preset_panel_visible(op, op.last_screenshot)
    assert preset_page(op, op.last_screenshot) == (2, 5)
    assert preset_cards(op, op.last_screenshot) == [('0', '6600'), ('', '29500'), ('未命名方案', '')]


def test_preset_cards_through_the_real_ocr(real_ocr):
    """真后端真裁带：键帽行被滤掉，价值与默认名仍在；单数字序号允许读不出。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import preset_cards
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p12-preset-panel.png')), cv2.COLOR_BGR2RGB)
    cards = preset_cards(op, screen)
    by_value = {value: name for name, value in cards}
    assert by_value['6600'] != '详情'  # 噪声行不能进名称
    assert '29500' in by_value
    assert any(name == '未命名方案' for name, _value in cards)


def test_match_preset_card_threshold_uniqueness_and_normalization():
    """LCS ≥ 0.8 才收，双命中与零命中都拒；OCR 空格误读归一后仍能命中。"""
    from src.navigation.bagel import match_preset_card, preset_name_ratio
    cards = [('未命名方案', '6600'), ('跑刀一队', '29500')]
    # 阈值边界：lcs 4/max 5 = 0.8 收；lcs 3/5 = 0.6 拒
    assert preset_name_ratio('未命名方案', '未命名方') == 0.8
    assert match_preset_card(cards, '未命名方') == 0
    assert preset_name_ratio('未命名方案', '未命名') == 0.6
    assert match_preset_card(cards, '未命名') is None
    # 精确命中唯一一张
    assert match_preset_card(cards, '跑刀一队') == 1
    # 零命中拒绝
    assert match_preset_card(cards, '不存在的队') is None
    # 双命中拒绝：目标同时与两张卡都过阈值（两张卡只差中间一个数字）
    twins = [('雅努斯跑刀一号', ''), ('雅努斯跑刀二号', '')]
    assert preset_name_ratio('雅努斯跑刀一号', '雅努斯跑刀号') == pytest.approx(6 / 7)
    assert match_preset_card(twins, '雅努斯跑刀号') is None
    # OCR 带空格归一：去掉空格后命中
    assert match_preset_card([('跑刀 一队', '')], '跑刀一队') == 0
    # 空名卡不参与匹配
    assert match_preset_card([('', '6600')], '跑刀一队') is None


def test_pad_unloads_only_the_focused_occupied_slot_with_x():
    from zzz_od.application.bagel.operation.clear_loadout import BagelClearLoadout
    ctx = _operation('常规').ctx
    op = BagelClearLoadout(ctx)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    op.handle_init()
    press = ctx.controller.btn_press

    def rounds(name, node, count):
        _show(op, name)
        return [node() for _ in range(count)][-1]

    assert rounds('p12-prepare-item-focus', op.inspect_loadout, 2).status == '背包安全箱已空'
    assert rounds('p12-prepare-item-focus', op.unload_next, 2).result == R.WAIT
    press.assert_called_once_with('xbox_dpad_up', press_time=.12)
    assert not op.pending
    press.reset_mock()
    assert rounds('p12-tactical-focus', op.unload_next, 2).result == R.WAIT
    press.assert_called_once_with('xbox_x', press_time=.12)
    assert op.pending
    press.reset_mock()
    result = rounds('p12-tactical-unloaded', op.unload_next, 2)
    assert result.is_success and result.data == {'moved': 1}
    press.assert_not_called()
    ctx.controller.click.assert_not_called()


def _exit(ctx):
    op = BagelExit(ctx)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    return op


def test_169_exit_continues_the_result_page_once_then_reaches_the_warehouse():
    """Live 2560x1440 exit: the result page and its 继续 button sit lower than on 16:10."""
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = {'source': [2560, 1440]}
    op = _exit(ctx)
    _show(op, 'p9-run-result-169')
    assert op.open_menu().status == '已到贝果结算'
    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]
    _show(op, 'p9-run-warehouse-169')
    assert op.wait_result().is_success


def test_continue_result_needs_the_result_title_and_the_continue_button():
    from src.navigation.bagel import continue_result, result_title
    op = _exit(_operation('常规').ctx)
    _show(op, 'p9-run-result')
    assert result_title(op, op.last_screenshot) == 'DEFEAT'
    assert continue_result(op, op.last_screenshot).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]
    _show(op, 'hub')  # 继续 alone is not enough; the result title must be there too
    assert result_title(op, op.last_screenshot) is None
    assert continue_result(op, op.last_screenshot).result == R.RETRY
    assert len(op.ctx.controller.btn_press.call_args_list) == 1


def test_169_preparation_page_reads_its_containers_and_buttons():
    from src.navigation.bagel import prepare_containers, prepare_visible, preset_panel_visible
    op = _operation('常规')
    op.ctx.controller.frame_geometry = {'source': [2560, 1440]}
    _show(op, 'prepare-169')
    assert prepare_visible(op, op.last_screenshot)
    assert prepare_containers(op, op.last_screenshot) == {'背包数量': '0/15', '安全箱数量': '0/1'}
    assert not preset_panel_visible(op, op.last_screenshot)


def _victory_rows():
    data = json.loads((FIXTURES / 'result-victory-pad.json').read_text(encoding='utf-8'))
    return data['ocr']


@pytest.mark.parametrize('frame', ['p9-run-result', 'p9-run-result-169'])
def test_result_title_reads_both_live_defeat_frames(frame):
    from src.navigation.bagel import result_title
    op = _operation('常规')
    _show(op, frame)
    assert result_title(op, op.last_screenshot) == 'DEFEAT'


def test_result_title_reads_the_victory_rows_and_rejects_ambiguous_pages():
    from src.navigation.bagel import result_title
    op = _operation('常规')
    victory = _victory_rows()
    _rows(op, victory)
    assert result_title(op, op.last_screenshot) == 'VICTORY'
    # 撤离点 is misread on some captures (微离点); the page anchor must not depend on it.
    _rows(op, [{'text': '微离点', 'rect': row['rect']} if row['text'] == '撤离点' else row for row in victory])
    assert result_title(op, op.last_screenshot) == 'VICTORY'
    _rows(op, victory + [{'text': 'DEFEAT', 'rect': [860, 150, 234, 46]}])
    assert result_title(op, op.last_screenshot) is None  # both titles visible
    _rows(op, [row for row in victory if 'VICTORY' not in row['text']])
    assert result_title(op, op.last_screenshot) is None  # neither title visible
    _rows(op, [row for row in victory if row['text'] != '地图'])
    assert result_title(op, op.last_screenshot) is None  # title alone is not a result page


@pytest.mark.parametrize('frame', ['hub', 'prepare', 'p8-run-pause', 'p1-run-hud', 'p9-run-warehouse'])
def test_result_title_is_none_off_the_result_pages(frame):
    from src.navigation.bagel import result_title
    op = _operation('常规')
    _show(op, frame)
    assert result_title(op, op.last_screenshot) is None


def test_exit_continues_a_victory_page_with_one_a_press():
    ctx = _operation('常规').ctx
    op = _exit(ctx)
    _rows(op, _victory_rows())
    assert op.open_menu().status == '已到贝果结算'
    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]


def test_in_run_operation_reports_extraction_and_defeat_differently():
    from zzz_od.application.bagel.operation.close_search import BagelCloseSearch
    from zzz_od.application.bagel.operation.operation import BagelOperation
    ctx = _operation('常规').ctx
    op = BagelCloseSearch(ctx)
    _rows(op, _victory_rows())
    result = op.close_panel()
    assert result.is_fail and result.status == BagelOperation.STATUS_EXTRACTED
    _show(op, 'p9-run-result')
    result = op.close_panel()
    assert result.is_fail and result.status == BagelOperation.STATUS_DEFEATED


def test_extraction_routes_to_the_success_exit_and_keeps_the_failure_counters(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation.operation import BagelOperation
    ctx = _operation('常规').ctx
    app = bagel_app.BagelApp(ctx, SimpleNamespace(is_record=False, blueprint_priority=True), None)
    app._after_round_wait = Mock()
    app.consecutive_failures = 2
    app.route_failures = {'custom:a': 1}
    app._round_needs_organize = True  # a live run with unsorted pickups would open the backpack here
    app._round_pickup_presses = 4
    app._previous_round_result = OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_EXTRACTED)
    organised = Mock()
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organised)
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    result = app.exit_after_success()
    assert result.is_success
    exit_game.assert_called_once_with(ctx)
    exit_game.return_value.execute.assert_called_once()
    organised.assert_not_called()
    assert app.consecutive_failures == 2 and app.route_failures == {'custom:a': 1}
    app._init_network()
    app._current_node = app._node_map['执行局内流程']
    next_node = app._get_next_node(OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_EXTRACTED))
    assert next_node.cn == '正常局退出'
    next_node = app._get_next_node(OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_DEFEATED))
    assert next_node.cn == '失败局退出'


@pytest.fixture(scope='module')
def real_ocr():
    """The OCR backend main.py builds, for tests that must not stub the crop path."""
    from ok.task.TaskExecutor import TaskExecutor
    from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
    from src.runtime.gpu_ocr import install_gpu_ocr
    try:
        install_gpu_ocr()
        executor = TaskExecutor.__new__(TaskExecutor)
        executor.config = {'ocr': {'default': {'lib': 'onnxocr', 'params': {}}}}
        lib = executor._create_ocr_lib('default')
        matcher = OkOcrMatcher(lambda: lib)
        matcher.ocr(np.zeros((64, 64, 3), np.uint8))  # models load here, not mid-assertion
    except Exception as error:  # noqa: BLE001 - any backend failure means "cannot run here"
        pytest.skip(f'仓库 OCR 后端不可用：{error!r}')
    return matcher


def test_pad_pause_exit_reads_the_exit_row_through_the_real_ocr(real_ocr):
    """Real backend, real crop path: the Y keycap is unreadable there, the 退出 label is not.

    The stored-rows replay cannot cover this: it feeds the rows a whole-frame read produced,
    while the live gate crops the band first (0 of 52 edge-swept crops of this frame read Y).
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import _PAUSE_EXIT, _menu, _words, exit_from_pause
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p8-run-pause.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    band = _menu(op, _PAUSE_EXIT)
    words = _words(op, screen, band)
    assert '退出' in words and '脱离卡死' not in words
    assert exit_from_pause(op, screen).result == R.WAIT
    ctx.controller.btn_press.assert_called_once_with('xbox_y', press_time=.12)
    run_hud = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p1-run-hud.png')), cv2.COLOR_BGR2RGB)
    assert exit_from_pause(op, run_hud).result == R.RETRY
    ctx.controller.btn_press.assert_called_once_with('xbox_y', press_time=.12)


def test_pad_exit_confirm_presses_a_on_a_native_16_9_client_through_the_real_ocr(real_ocr):
    """The `A 选择` footer sits lower on a 16:9 client; the 16:10 band clipped it.

    2026-11-25 19:03 live exit at 1920x1080: Start -> pause -> Y -> dialog shown, confirm
    already highlighted (focus 0.66, cancel 0.00), yet three retries of
    「未核验安全箱退出提示」 because the footer crop read nothing and A was never sent.
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import _ENTRY_FOOTER, _words, confirm_focused_dialog
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = _exit(ctx)
    screen = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p8-run-exit-confirm-169.png')), cv2.COLOR_BGR2RGB)
    op.last_screenshot = screen
    assert '选择' in _words(op, screen, _ENTRY_FOOTER)
    result = confirm_focused_dialog(op, screen, '已确认贝果退出')
    assert result.is_success and result.status == '已确认贝果退出'
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    # The 16:10 sample and the entry dialog keep reading through the same band.
    for name in ('p8-run-exit-confirm', 'p9-entry-after-weapon'):
        older = cv2.cvtColor(cv2.imread(str(FIXTURES / f'{name}.png')), cv2.COLOR_BGR2RGB)
        assert '选择' in _words(op, older, _ENTRY_FOOTER), name


def test_live_incident_frames_pass_their_gates_through_the_real_ocr(real_ocr):
    """2026-11-27 probe 真帧：DEFEAT 页能读出标题与「继续」、仓库页能过 warehouse_visible。

    这两张是退出超时现场的实机帧（1920×1080 原生）。退出失败的根因是点按被入场动画
    吃掉后不重按，不是识别门本身——这里用真 OCR 后端核对识别门在真帧上确实能过，
    防止「修错地方」。
    """
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from src.navigation.bagel import result_continue_visible, result_title, warehouse_visible
    ctx = _operation('常规').ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.controller.frame_geometry = {'source': [1920, 1080]}
    op = _exit(ctx)

    defeat = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p13-run-result-defeat-live.png')), cv2.COLOR_BGR2RGB)
    assert result_title(op, defeat) == 'DEFEAT'
    assert result_continue_visible(op, defeat)

    warehouse = cv2.cvtColor(cv2.imread(str(FIXTURES / 'p13-warehouse-live.png')), cv2.COLOR_BGR2RGB)
    assert warehouse_visible(op, warehouse)
    assert result_title(op, warehouse) is None  # 仓库页不再补按 A


def test_open_hub_leaves_the_settlement_warehouse_the_startup_recovery_stopped_at():
    """2026-11-25 19:14 live: after the leftover run was exited, the hub step pressed B 60 times.

    The startup recovery ends on the Bagel warehouse page. An empty safe box skips the
    deposit, so 打开贝果主页面 must recognise that page itself and press Start
    (返回研究站): the page has no B action, so the generic world recovery only timed out.
    """
    op = _operation('常规')
    _show(op, 'p9-run-warehouse-169')
    result = op.open_hub()
    assert result.is_success and result.status == '已请求返回研究站'
    op.ctx.controller.btn_press.assert_called_once_with('xbox_start', press_time=.12)


def test_open_map_waits_for_the_hub_instead_of_burning_the_three_retries():
    """2026-11-25 19:21 live: the warehouse Start fades through a black screen for ~8 s.

    The node keeps three retries, so returning RETRY for the unknown screen ended the entry
    before the hub ever appeared. Waiting keeps the node's own timeout in charge.
    """
    op = _operation('常规')
    _show(op, 'p1-run-hud-169')
    for _ in range(4):
        assert op.open_map().result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()


def test_time_low_routes_to_the_success_exit_without_organising_or_counting_a_failure(monkeypatch):
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.application.bagel import bagel_app
    from zzz_od.application.bagel.operation.operation import BagelOperation
    from zzz_od.application.bagel.route.route_walker import BagelRouteWalker
    ctx = _operation('常规').ctx
    app = bagel_app.BagelApp(ctx, SimpleNamespace(is_record=False, blueprint_priority=True), None)
    app._after_round_wait = Mock()
    app.consecutive_failures = 2
    app.route_failures = {'custom:a': 1}
    app._round_needs_organize = True  # a hurried exit would otherwise open the backpack first
    app._round_pickup_presses = 4
    app._previous_round_result = OperationRoundResult(R.FAIL, status=BagelRouteWalker.STATUS_TIME_LOW)
    organised = Mock()
    monkeypatch.setattr(bagel_app, 'BagelOrganizeBackpack', organised)
    exit_game = Mock()
    exit_game.return_value.execute.return_value = OperationResult(True, '已继续结算')
    monkeypatch.setattr(bagel_app, 'BagelExit', exit_game)
    monkeypatch.setattr(bagel_app, 'release_flow_inputs', Mock())
    result = app.exit_after_success()
    assert result.is_success
    exit_game.assert_called_once_with(ctx)
    exit_game.return_value.execute.assert_called_once()
    organised.assert_not_called()
    assert app.consecutive_failures == 2 and app.route_failures == {'custom:a': 1}
    app._init_network()
    app._current_node = app._node_map['执行局内流程']
    assert app._get_next_node(
        OperationRoundResult(R.FAIL, status=BagelRouteWalker.STATUS_TIME_LOW)).cn == '正常局退出'
    assert app._get_next_node(
        OperationRoundResult(R.FAIL, status=BagelOperation.STATUS_DEFEATED)).cn == '失败局退出'


def test_continue_result_represses_while_the_result_page_stays(monkeypatch):
    """2026-11-27 实机：结算页入场动画吃掉第一次点按，单次点按空等 40 秒超时。
    页面仍在就按 2 秒间隔补按，上限 5 次；进入仓库后不再点按。"""
    import src.navigation.bagel as nav
    ctx = _operation('常规').ctx
    op = _exit(ctx)
    clock = Mock()
    clock.monotonic.return_value = 1000.0
    monkeypatch.setattr(nav, 'time', clock)
    _show(op, 'p9-run-result')

    assert op.wait_result().result == R.WAIT
    assert ctx.controller.btn_press.call_args_list == [call('xbox_a', press_time=.12)]

    # 同一页 1 秒后：间隔未到，不补按
    clock.monotonic.return_value = 1001.0
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 1

    # 同一页 2 秒后：补按第二次
    clock.monotonic.return_value = 1002.1
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 2

    # 按满上限后不再点按，空等节点超时
    for stamp in (1004.2, 1006.3, 1008.4):
        clock.monotonic.return_value = stamp
        op.wait_result()
    assert len(ctx.controller.btn_press.call_args_list) == 5
    clock.monotonic.return_value = 1010.5
    assert op.wait_result().result == R.WAIT
    assert len(ctx.controller.btn_press.call_args_list) == 5

    # 仓库页出现后：立刻成功，不再点按
    _show(op, 'p9-run-warehouse')
    assert op.wait_result().is_success
    assert len(ctx.controller.btn_press.call_args_list) == 5


def test_store_background_fill_clicks_the_store_button(monkeypatch):
    """2026-11-27 三次实机：后台拖拽与双击都搬不动；详情面板「放入安全箱」无键帽，
    只能点击。后台填空=点源格选中+OCR 定位按钮后点按钮；读不到按钮回退拖拽；
    对换/叠放与强制拖拽不走按钮；前台仍直接拖拽。"""
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    from zzz_od.application.bagel.vision.item_vision import ACTION_FILL, ACTION_SWAP
    from onedragon.base.geometry.point import Point
    from onedragon.base.geometry.rectangle import Rect
    ctx = Mock()
    ctx.controller.background_mode = True
    button_row = Mock()
    button_row.data = '放入安全箱'
    button_row.rect = Rect(812, 765, 923, 793)
    ctx.ocr_service.get_ocr_result_list.return_value = [button_row]
    ctx.controller.screenshot.return_value = (100.0, np.zeros((1080, 1920, 3), np.uint8))
    op = BagelStoreSafe(ctx)
    op._after_round_wait = Mock()
    monkeypatch.setattr('zzz_od.application.bagel.operation.store.time.sleep', lambda *_: None)

    source, destination = Point(1353, 245), Point(259, 898)
    op._drag_item(source, destination, kind=ACTION_FILL)
    # 两次点击：源格选中 + 按钮文字中心；不拖拽
    clicks = ctx.controller.click.call_args_list
    assert len(clicks) == 2
    assert clicks[0] == call(source, press_time=0.08)
    assert clicks[1].args[0].x == 867 and clicks[1].args[0].y == 779
    ctx.controller.drag_to.assert_not_called()
    # OCR 检索窗只罩详情面板左列
    ocr_rect = ctx.ocr_service.get_ocr_result_list.call_args.kwargs['rect']
    assert ocr_rect.x2 <= 990 and ocr_rect.y1 >= 700

    # 重试同样走按钮链路（后台拖拽已证实无效，没有回退价值）
    ctx.controller.click.reset_mock()
    op._drag_repeated = 1
    op._drag_item(source, destination, kind=ACTION_FILL)
    assert len(ctx.controller.click.call_args_list) == 2
    ctx.controller.drag_to.assert_not_called()

    # OCR 读不到按钮：不盲点，回退拖拽
    ctx.ocr_service.get_ocr_result_list.return_value = []
    ctx.controller.click.reset_mock()
    op._drag_item(source, destination, kind=ACTION_FILL)
    assert len(ctx.controller.click.call_args_list) == 1  # 只点源格
    assert ctx.controller.drag_to.call_count == 1

    # 对换不走按钮（按钮语义未证实），强制拖拽也不走
    ctx.ocr_service.get_ocr_result_list.return_value = [button_row]
    ctx.controller.click.reset_mock()
    ctx.controller.drag_to.reset_mock()
    op._drag_item(source, destination, kind=ACTION_SWAP)
    ctx.controller.click.assert_not_called()
    assert ctx.controller.drag_to.call_count == 1
    ctx.controller.drag_to.reset_mock()
    op._drag_item(destination, source, kind=ACTION_FILL, force_drag=True)
    ctx.controller.click.assert_not_called()
    assert ctx.controller.drag_to.call_count == 1

    # 前台键鼠：直接拖拽
    ctx2 = Mock()
    ctx2.controller.background_mode = False
    op2 = BagelStoreSafe(ctx2)
    op2._drag_item(source, destination, kind=ACTION_FILL)
    ctx2.controller.click.assert_not_called()
    assert ctx2.controller.drag_to.call_count == 1


def test_store_button_ocr_reads_the_incident_frame(real_ocr):
    """真后端真裁窗：事故帧详情面板读出「放入安全箱」，位置与标定一致。"""
    from onedragon.base.matcher.ocr.ocr_service import OcrService
    from zzz_od.application.bagel.operation.store import BagelStoreSafe
    ctx = Mock()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    screen = cv2.cvtColor(
        cv2.imread(str(FIXTURES / 'p14-store-detail-live.png')),
        cv2.COLOR_BGR2RGB,
    )
    x1, y1, x2, y2 = BagelStoreSafe._STORE_BUTTON_REGION
    rows = ctx.ocr_service.get_ocr_result_list(image=screen, rect=Rect(x1, y1, x2, y2))
    hits = [row for row in rows if str(row.data).replace(' ', '') == '放入安全箱']
    assert len(hits) == 1
    center = hits[0].rect.center
    # 与事故帧实测中心 (867,779) 对齐，容差几个像素
    assert abs(center.x - 867) <= 8 and abs(center.y - 779) <= 8
    # 右列的 X 放入背包 / Y 丢弃不能被检索窗罩进来
    assert all('丢弃' not in str(row.data) and '背包' not in str(row.data) for row in rows)
