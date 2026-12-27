"""战线肃清实机回放：选卡恢复、交互提示短时出现。"""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import LostVoidRegionType
from zzz_od.application.hollow_zero.lost_void.mission_screen import common_choice, normalize_choice_title
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_choose_common import LostVoidChooseCommon
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_interact_target_const import LostVoidInteractTarget
from test_bagel_entry_navigation import real_ocr
from test_lost_void_background_menus import operation
from test_lost_void_entry_loop import room


@pytest.fixture
def selection():
    op = operation(LostVoidChooseCommon)
    path = Path(__file__).parent / 'fixtures/lost_void/resonium_selected.jpg'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    op.ctx.screen_loader = NS(get_area=lambda *_: NS(rect=Rect(760, 136, 1160, 204)))
    op.round_by_find_area = Mock(return_value=NS(is_success=False))
    return op


def test_selected_resonium_with_real_ocr(selection, real_ocr):
    op = selection
    op.ctx.ocr = real_ocr
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    assert common_choice(op.ctx, op.last_screenshot)
    op.check_choose_title(op.last_screenshot)
    assert op.to_choose_num == 1 and not op.to_choose_gear
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize(('text', 'want'), [
    ('请选择1枚吗徽', 1), ('请选择 2 枚吗徽', 2), ('请选择一枚吗徽', 1),
    ('请选择二枚鸣徽', 2), ('请选择两枚吗徽', 2), ('请选择3枚吗徽', 0),
    ('请选择吗徽', 0), ('请选择1枚吗徽道具', 0),
])
def test_resonium_ocr_correction_preserves_count(selection, text, want):
    op = selection
    op.ctx.ocr = NS(crop_and_run_ocr=Mock(return_value={text: None}))
    op.check_choose_title(op.last_screenshot)
    assert op.to_choose_num == want
    if not want:
        assert normalize_choice_title(text) == text


@pytest.mark.parametrize('missing', [None, 'confirm', 'focus', 'category', 'title', 'count', 'card'])
def test_resonium_resume_requires_same_card_and_action(selection, missing):
    op = selection
    words = dict(title=('请选择1枚吗徽', 960, 170), confirm=('确定', 970, 845),
                 category=('[终结]重播合成器', 551, 532), count=('同类持有', 484, 719))
    if missing == 'focus':
        op.last_screenshot[:] = 0
    if missing == 'card':
        words['count'] = ('同类持有', 891, 719)
    rows = [NS(data=t, center=NS(x=x, y=y)) for k, (t, x, y) in words.items() if k != missing]
    op.ctx.ocr_service = NS(get_ocr_result_list=Mock(return_value=rows))
    assert common_choice(op.ctx, op.last_screenshot) == (missing is None)


@pytest.fixture
def entrance(room):
    op, _ = room
    op.ctx.controller.background_mode = True
    op.region_type = LostVoidRegionType.COMBAT_RESONIUM
    op.interact_target = LostVoidInteractTarget('偶遇', '偶遇', is_entry=True)
    op.round_by_find_area = Mock(return_value=NS(is_success=True))
    op.screenshot = Mock()
    op.on_entry()
    return op


def test_entrance_uses_fresh_prompt_without_waiting_for_ocr(entrance):
    op = entrance
    assert op.try_interact().status == '交互'
    op.ctx.controller.interact.assert_called_once()
    op.screenshot.assert_not_called()
    op.round_by_find_area.return_value.is_success = False
    op.ctx.lost_void.in_normal_world.return_value = False
    assert op.try_interact().status == '交互成功'
    op.ctx.controller.move_s.assert_not_called()


def test_unchanged_door_is_bounded(entrance):
    for _ in range(3):
        assert entrance.try_interact().status == '交互'
    assert entrance.try_interact().is_fail
    assert entrance.ctx.controller.interact.call_count == 3


def test_unsent_interact_is_not_a_room_transition(entrance):
    entrance.ctx.controller.interact.return_value = False
    assert entrance.try_interact().result == R.RETRY
    assert not entrance.interact_attempted and not entrance._entry_requests


def test_one_small_step_then_check_again(entrance):
    op = entrance
    op.node_retry_times, op.node_max_retry_times = 0, 3
    op.round_by_find_area.side_effect = [NS(is_success=False), NS(is_success=True)]
    assert op.try_interact().result == R.RETRY
    op.ctx.controller.move_s.assert_called_once()
    op.ctx.controller.move_w.assert_not_called()
    assert op.try_interact().status == '交互'
    op.ctx.controller.interact.assert_called_once()


@pytest.mark.parametrize('after_ocr', [False, True])
def test_entry_room_rechecks_prompt_before_and_after_reading_npc(entrance, after_ocr):
    op = entrance
    op.region_type = LostVoidRegionType.ENTRY
    op.ctx.screen_loader = NS(get_area=lambda *_: NS(rect=None))
    op.ctx.ocr = NS(crop_and_run_ocr=Mock(return_value={}))
    op.round_by_find_area.side_effect = [NS(is_success=True)] * (2 if after_ocr else 1) + [NS(is_success=False)]
    assert op.try_interact().result == R.RETRY
    assert op.ctx.ocr.crop_and_run_ocr.call_count == int(after_ocr)
    op.ctx.controller.interact.assert_not_called()


def test_card_effect_is_not_a_name_even_when_it_starts_with_brackets(selection, real_ocr):
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext
    ctx = selection.ctx
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    ctx.screen_loader = NS(get_area=lambda *_: NS(rect=Rect(80, 411, 1911, 593)))
    lv = object.__new__(LostVoidContext)
    lv.ctx = ctx
    cards = lv._build_artifact_candidates_from_name_ocr(selection.last_screenshot, '迷失之地-通用选择')
    assert [item.artifact.category for item in cards] == ['终结', '携游', '携游']
    assert cards[0].artifact.name == '重播合成器'
    assert all(item.rect.center.y < 550 for item in cards)


def test_resonium_default_highlight_does_not_override_priority(selection):
    op = selection
    op._pad_target, op._pad_confirm_requests = None, 0
    op._resonium_choice = True
    op.check_and_update_current_screen = Mock(return_value='迷失之地-通用选择')

    def item(x, name, selected):
        return NS(rect=Rect(x-65, 510, x+65, 546), can_choose=not selected, chosen=selected,
                  is_new=False, artifact=NS(display_name=name, level='?'), is_primary_name=True)

    first, second = item(550, '重播合成器', True), item(960, '充气泳圈', False)
    op.get_artifact_pos = Mock(return_value=([second], [first]))
    op.ctx.lost_void.get_artifact_by_priority.return_value = [second, first]
    assert op._choose_with_pad().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    assert not op._pad_confirm_requests


def test_post_boss_reward_can_arrive_after_hud(room, real_ocr):
    op, _ = room
    path = Path(__file__).parent / 'fixtures/lost_void/post_fight_reward.jpg'
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    op.ctx.controller.background_mode = True
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.ctx.lost_void.in_normal_world.return_value = False
    op._confirm_challenge_popup = Mock(return_value=op.round_retry())
    op.nothing_times = 0
    assert op.non_battle_check().status == '识别正在交互'
    assert op.nothing_times == 0
    assert op.interact_target.after_battle
    op.ctx.controller.btn_press.assert_not_called()
    assert any(edge.node_from_name == '非战斗画面识别' and edge.status == '识别正在交互'
               for edge in op.handle_interact.operation_edge_annotation)


@pytest.mark.parametrize('key', ['感叹号:未知', '战斗后:战斗后'])
def test_resume_reward_does_not_register_a_named_npc(room, key):
    op, _ = room
    op.ctx.controller.background_mode = True
    op.ctx.screen_loader = NS(get_area=lambda *_: NS(rect=None))
    op.ctx.ocr = NS(crop_and_run_ocr=Mock(return_value={}))
    op.interacted_target_key_list = [key]
    op._steer_towards_other_interact_icon = Mock()
    op.screenshot = Mock()
    op.round_by_find_area = Mock(return_value=NS(is_success=True))
    assert op.try_interact().status == '交互'
    op._steer_towards_other_interact_icon.assert_not_called()
    op.ctx.controller.interact.assert_called_once()


@pytest.mark.parametrize(('name', 'count'), [('resonium_pair.jpg', 0), ('resonium_pair_one.jpg', 1)])
def test_four_card_resume_recognizes_outermost_card_and_count(selection, real_ocr, name, count):
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext
    op = selection
    path = Path(__file__).parent / 'fixtures/lost_void' / name
    op.last_screenshot = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    areas = {'区域-标题': Rect(760, 146, 1156, 220), '区域-藏品名称': Rect(80, 411, 1911, 593),
             '按钮-确定': Rect(800, 800, 1120, 901)}
    op.ctx.screen_loader = NS(get_area=lambda _, key: NS(rect=areas[key]))
    op.ctx.ocr = real_ocr
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    assert common_choice(op.ctx, op.last_screenshot)
    op.check_choose_title(op.last_screenshot)
    assert op.to_choose_num == 2
    assert op._get_chosen_count_from_confirm_button(op.last_screenshot, 2) == count
    lv = object.__new__(LostVoidContext)
    lv.ctx = op.ctx
    cards = lv._build_artifact_candidates_from_name_ocr(op.last_screenshot, '迷失之地-通用选择')
    assert len(cards) == 4
    assert cards[2].artifact.name == '旋转木马'
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('button', ['确定', '确定（1/3）', '确定（3/2）', '确定（2/1）'])
def test_two_resoniums_rejects_conflicting_count(selection, button):
    words = [('请选择2枚吗徽', 960, 170), (button, 970, 845),
             ('[终结]重播合成器', 551, 532), ('同类持有', 484, 719)]
    rows = [NS(data=t, center=NS(x=x, y=y)) for t, x, y in words]
    selection.ctx.ocr_service = NS(get_ocr_result_list=Mock(return_value=rows))
    assert not common_choice(selection.ctx, selection.last_screenshot)


def test_friendly_resume_checks_both_markers_time_and_mission():
    from zzz_od.application.hollow_zero.lost_void.mission_screen import interaction_pair, same_friendly_room

    def marker(x, y, height):
        return NS(x1=x, y1=y, height=height, detect_class=NS(class_name='0000-感叹号'))

    detector = NS(CLASS_INTERACT='0000-感叹号', run=Mock())
    pair = interaction_pair(detector, NS(results=[marker(1175, 308, 51), marker(760, 303, 50)]))
    saved = dict(pair=pair, mission='战线肃清', at=100)
    assert pair == [415, 5, 50, 51]
    detector.run.return_value = NS(results=[marker(710, 163, 49), marker(1242, 167, 51)])
    assert same_friendly_room(saved, '战线肃清', detector, None, 225)
    assert not same_friendly_room(saved, '矩阵行动', detector, None, 225)
    assert not same_friendly_room(saved, '战线肃清', detector, None, 1001)
    assert not same_friendly_room(saved, '战线肃清', detector, None, 99)
    for wrong in [[], [marker(700, 155, 50)], [marker(700, 155, 50), marker(1350, 165, 50)],
                  [marker(700, 155, 50), marker(1100, 165, 72)]]:
        detector.run.return_value = NS(results=wrong)
        assert not same_friendly_room(saved, '战线肃清', detector, None, 225)


def test_interrupted_room_saves_last_joint_detection_and_consumes_once(monkeypatch):
    from zzz_od.application.hollow_zero.lost_void import lost_void_app as app

    op = operation(app.LostVoidApp)
    op.next_region_type = LostVoidRegionType.FRIENDLY_TALK
    op.config = NS(mission_name='战线肃清')
    data = {}
    op.run_record = NS(get=data.get, update=lambda key, value: data.update({key: value}))
    op.round_by_op_result = lambda x: x
    cls = NS(class_name='0000-感叹号')
    a, b = [NS(x1=x, y1=300, height=51, detect_class=cls) for x in (720, 1140)]
    op.ctx.lost_void.detector = NS(CLASS_INTERACT=cls.class_name,
                                    run_result_history=[NS(results=[a, b]), NS(results=[a])])
    level = NS(room_inited_times=2, execute=lambda: NS(success=False))
    monkeypatch.setattr(app, 'LostVoidRunLevel', Mock(return_value=level))
    op.run_level()
    assert data['interrupted_friendly_room']['pair'] == [420, 0, 51, 51]
    op._resume_friendly = True
    level.room_inited_times = 0
    op.run_level()
    assert level.resume_friendly and not op._resume_friendly
    assert data['interrupted_friendly_room'] is None


@pytest.mark.parametrize(('idx', 'expected'), [(0, False), (1, True), (2, True), (3, True),
                                              (4, False), (5, True), (6, True)])
def test_lei_requires_name_and_both_arrows_under_one_nearby_mark(idx, expected):
    from onedragon.base.screen.template_loader import TemplateLoader
    from zzz_od.application.hollow_zero.lost_void.mission_screen import entry_lei_label
    from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import LostVoidRunLevel

    op = operation(LostVoidRunLevel)
    path = Path(__file__).parent / 'fixtures/lost_void/entry_lei_labels.png'
    labels = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    mark = NS(x1=102, x2=182, y2=320, width=80, height=80, detect_class=NS(class_name='感叹号'))
    frame = NS(results=[mark])
    op.ctx.lost_void.detector = NS(CLASS_INTERACT='感叹号', run=Mock(return_value=frame))
    op.ctx.template_loader = TemplateLoader()
    screen = op.last_screenshot
    screen[340:385, 84:200] = labels[45*idx:45*(idx+1)]
    assert entry_lei_label(op.ctx, screen) == (142 if expected else None)
    if expected:
        mark.height = 49
        assert entry_lei_label(op.ctx, screen) is None
        mark.height = 80
        frame.results *= 2
        assert entry_lei_label(op.ctx, screen) is None
        frame.results = [mark]
        screen[340:385, 84:129] = 0
        assert entry_lei_label(op.ctx, screen) is None


def _lv_with_card_text(selection, rows):
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext
    lv = object.__new__(LostVoidContext)
    lv.ctx = selection.ctx

    def result(*args, **kwargs):
        if not kwargs.get('crop_first'):
            return {}
        by_text = {}
        for text, x, y in rows:
            by_text.setdefault(text, []).append(NS(rect=Rect(x-70, y-13, x+70, y+13)))
        return by_text

    lv.ctx.ocr_service = NS(get_ocr_result_map=result)
    lv.ctx.lost_void = lv
    return lv


@pytest.mark.parametrize('title, count', [('请选择1枚鸣徽', 3), ('请选择两枚吗徽', 3), ('请选择1张卡牌', 4)])
def test_only_resonium_titles_filter_text_below_card_names(selection, title, count):
    # 第三张卡的“代理人”与标题中心差 98px，超过常规的同列合并距离。
    _lv_with_card_text(selection, [('[异常]捕网发射器', 551, 531), ('[支援]速热火锅', 957, 531),
                                  ('[通用]名刀图册', 1366, 531), ('代理人', 1268, 582)])
    selection.ctx.ocr = NS(crop_and_run_ocr=lambda *_: {title: None})
    available, chosen = selection.get_artifact_pos(selection.last_screenshot)
    assert len(available) == count and not chosen
    assert ('代理人' in [item.artifact.name for item in available]) == (count == 4)


@pytest.mark.parametrize('second_name', [False, True])
def test_missing_prism_name_cannot_move_both_branch_icons_to_first_card(selection, second_name):
    from onedragon.base.screen.template_loader import TemplateLoader
    path = Path(__file__).parent / 'fixtures/lost_void/prism_pair.png'
    screen = selection.last_screenshot.copy()
    screen[:] = 0
    screen[410:494, 602:1318] = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    rows = [('[克拉蕾]裂铸强袭', 732, 444)]
    if second_name:
        rows.append(('[克拉蕾]裂铸强袭', 1122, 444))
    lv = _lv_with_card_text(selection, rows)
    lv.ctx.template_loader = TemplateLoader()
    cards = lv.get_artifact_pos(screen, to_choose_gear_branch=True)
    assert [i.artifact.name for i in cards] == ['裂铸强袭-a', '裂铸强袭-b'][:len(rows)]


def test_prism_prioritizes_configured_branch_over_default_count(selection):
    op = selection
    op._pad_target, op._pad_confirm_requests = None, 0
    op.to_choose_gear_branch = True
    op._get_chosen_count_from_confirm_button = Mock(return_value=1)
    op.check_and_update_current_screen = Mock(return_value='迷失之地-通用选择')
    cards = [NS(rect=Rect(x-70, 430, x+70, 458), can_choose=True, chosen=False, is_new=False,
                artifact=NS(display_name='[克拉蕾]裂铸强袭-' + branch, level='?'), is_primary_name=True)
             for x, branch in [(732, 'a'), (1122, 'b')]]
    op.get_artifact_pos = Mock(return_value=(cards, []))
    op.ctx.lost_void.get_artifact_by_priority.return_value = cards[::-1]
    assert op._choose_with_pad().result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    assert not op._pad_confirm_requests


@pytest.mark.parametrize('kind', ['special', 'missing', 'regular'])
def test_special_store_uses_title_instead_of_dodge_description(selection, real_ocr, kind):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext
    screen = np.zeros_like(selection.last_screenshot)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/store_titles.npz') as panels:
        if kind != 'regular':
            screen[110:158, 145:275] = panels['badge']
            if kind == 'special':
                screen[350:412, 185:457] = panels['title']
        screen[480:530, 90:910] = panels['regular' if kind == 'regular' else 'special']
    selection.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    selection.ctx.screen_loader = NS(get_area=lambda *_: NS(rect=Rect(90, 480, 1800, 530)))
    lv = LostVoidContext(selection.ctx)
    items = lv._build_artifact_candidates_from_name_ocr(screen, '迷失之地-邦布商店')
    if kind == 'regular':
        assert any(item.artifact.name == '持之以恒' for item in items)
        return
    assert all('极限闪避' not in item.ocr_text for item in items)
    assert any('混沌' in item.ocr_text for item in items)
    featured = [item for item in items if item.rect.center.x < 480]
    if kind == 'special':
        assert len(featured) == 1 and featured[0].artifact.category == '携游'
        assert 370 < featured[0].rect.center.y < 405
    else:
        assert featured == []


@pytest.mark.parametrize('panel,positions,expected', [
    ('current', [314, 686, 1076, 1468], [1600, 1600, 1600, 1000]),
    ('sale', [314, 686, 1079, 1466], [960, 960, 600, 360]),
    ('disabled', [421, 812, 1199, 1590], [None, None, None, 600]),
])
def test_pad_store_binds_discounted_white_price_to_each_slot(real_ocr, panel, positions, expected):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_bangboo_store import LostVoidBangbooStore
    op = operation(LostVoidBangbooStore)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/slot_prices.npz') as panels:
        op.last_screenshot[738:779] = panels[panel]
    op.ctx.ocr = real_ocr
    assert [op._gold_price(op.last_screenshot, x) for x in positions] == expected
    assert op._gold_price(op.last_screenshot, 1789) is None
    op.ctx.ocr = NS(run_ocr_single_line=lambda _: '1')
    assert op._gold_price(op.last_screenshot, positions[0]) is None


def test_lucia_sense_requires_real_prompt_icon_and_confirmed_boss(real_ocr):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
        LostVoidRegionType, LostVoidRunLevel,
    )
    op = operation(LostVoidRunLevel)
    op.ctx.ocr = real_ocr
    op.last_screenshot_time = 100
    op.region_type = LostVoidRegionType.BOSS
    op.boss_pre_battle = False
    with np.load(Path(__file__).parent / 'fixtures/lost_void/lucia_sense.npz') as panels:
        op.last_screenshot[193:249, 571:1365] = panels['prompt']
        for state in ('inactive', 'cooldown'):
            op.last_screenshot[770:895, 1600:1740] = panels[state]
            assert op._lucia_sense() is None
        op.last_screenshot[770:895, 1600:1740] = panels['available']
        op.region_type = LostVoidRegionType.ENTRY
        assert op._lucia_sense() is None
        op.region_type = LostVoidRegionType.BOSS
        op.last_screenshot[193:249, 571:1365] = 0
        assert op._lucia_sense() is None
        op.last_screenshot[193:249, 571:1365] = panels['prompt']
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.controller.btn_press.side_effect = [False, True]
    assert op._lucia_sense().result == R.RETRY
    assert op._lucia_sense().result == R.WAIT
    assert op._lucia_sense() is None
    assert [c.args[0] for c in op.ctx.controller.btn_press.call_args_list] == ['xbox_b', 'xbox_b']


def test_pad_store_reads_gear_refresh_on_real_shop(real_ocr):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_bangboo_store import LostVoidBangbooStore
    op = operation(LostVoidBangbooStore)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/gear_refresh.npz') as panels:
        op.last_screenshot[981:1065, 1450:1880] = panels['button']
        op.last_screenshot[10:90, 1560:1890] = panels['balance']
        op.last_screenshot[465:656, 585:1320] = panels['purchase']
    op.ctx.ocr = real_ocr
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.round_by_find_area = Mock(return_value=op.round_success())
    assert op._gold_balance() == 2920
    assert op._confirm_focused('购买')
    assert not op._confirm_focused('刷新')
    op.last_screenshot[600:654, 680:1230] = op.last_screenshot[600:654, 680:1230][:, ::-1].copy()
    assert not op._confirm_focused('购买')
    assert op._refresh_price() == 50
    op.last_screenshot[990:1055, 1615:1682] = 0
    assert op._refresh_price() is None
    op.round_by_find_area.return_value = op.round_retry()
    assert op._refresh_price() is None


def test_route_legend_and_location_card_are_not_npc_dialogue(selection, real_ocr):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.mission_screen import dialogue_visible
    from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_route_change import LostVoidRouteChange
    op = operation(LostVoidRouteChange)
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.round_by_find_area = Mock(return_value=op.round_success())
    op.last_screenshot = np.zeros_like(selection.last_screenshot)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/route_dialogue.npz') as panels:
        op.last_screenshot[790:1050, 390:1540] = panels['menu']
        assert not dialogue_visible(op.ctx, op.last_screenshot)
        op.ctx.controller.btn_press.return_value = False
        assert op.back_to_world().result == R.RETRY
        assert not getattr(op, '_back_requested', False)
        op.ctx.controller.btn_press.return_value = True
        assert op.back_to_world().result == R.WAIT
        assert op.back_to_world().result == R.WAIT
        assert op.ctx.controller.btn_press.call_count == 2
        op.last_screenshot = np.zeros_like(selection.last_screenshot)
        op.last_screenshot[790:1050, 390:1540] = panels['dialogue']
        assert dialogue_visible(op.ctx, op.last_screenshot)
        # 即使对话文字已经出现，菜单仍在就继续等。
        assert op.back_to_world().result == R.WAIT
        op.round_by_find_area.return_value = op.round_retry()
        assert op.back_to_world().is_success
        assert op.ctx.controller.btn_press.call_count == 2



def test_store_refresh_confirms_only_the_price_on_the_dialog(real_ocr):
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_bangboo_store import LostVoidBangbooStore

    op = operation(LostVoidBangbooStore)
    with np.load(Path(__file__).parent / 'fixtures/lost_void/shop_dialog.npz') as panels:
        op.last_screenshot[981:1065, 1450:1880] = panels['button']
        op.last_screenshot[10:90, 1560:1890] = panels['balance']
        op.last_screenshot[465:656, 585:1320] = panels['quote']
    op.ctx.ocr = real_ocr
    op.ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op.round_by_find_area = Mock(return_value=op.round_success())
    assert op._gold_balance() == 810
    assert op._refresh_price() == 100
    assert not op._confirm_focused('购买')
    assert not op._confirm_focused('刷新')
    op._pad_purchase = {'price': 100, 'refresh': True}
    assert not op._confirm_focused('刷新')
    op._pad_purchase['price'] = 50
    assert op._confirm_focused('刷新')


def test_only_store_navigation_uses_obscured_exclamation():
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import LostVoidDetector
    from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import LostVoidMoveByDet

    op = operation(LostVoidMoveByDet)
    op.target_type = LostVoidDetector.CLASS_INTERACT
    op.current_region = LostVoidRegionType.BANGBOO_STORE
    op.choose_by_max_x = False
    op.ctx.lost_void.detector = NS(get_result_by_x=Mock(return_value=None))
    with np.load(Path(__file__).parent / 'fixtures/lost_void/shop_dialog.npz') as panels:
        samples = panels['dialog']
    for x, sample in zip([603, 862, 1541, 950], samples):
        op.last_screenshot.fill(0)
        op.last_screenshot[270:414, x-108:x+108] = sample
        target = op.get_move_target(None)
        assert target is not None and abs(target.entire_rect.center.x - x) < 4
    op.current_region = LostVoidRegionType.ENTRY
    assert op.get_move_target(None) is None
    op.current_region = LostVoidRegionType.BANGBOO_STORE
    op.ctx.controller.background_mode = False
    assert op.get_move_target(None) is None
    op.ctx.controller.background_mode = True
    op.last_screenshot[270:414, 350:566] = samples[0]
    assert op.get_move_target(None) is None
    op.last_screenshot.fill(0)
    op.last_screenshot[270:414, 350:566] = samples[-1]
    assert op.get_move_target(None) is None
