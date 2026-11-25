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
