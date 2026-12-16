"""离线验证 3.4 副本：真实数据/画面区域 → 计划名称解析 → OCR 卡片 → 输入与复核。

OCR 行和焦点像素由测试构造；不启动 OCR、游戏或真实控制器。
"""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from onedragon.base.geometry.point import Point
from onedragon.base.matcher.match_result import MatchResult, MatchResultList
from onedragon.base.operation.operation_base import OperationResult
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from onedragon.base.screen.screen_loader import ScreenContext
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanConfig, ChargePlanItem
from zzz_od.game_data.compendium import CompendiumService
from zzz_od.operation.compendium.compendium_choose_mission_type import CompendiumChooseMissionType
from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from test_charge_plan_empty_targets import operation


# canonical plan key, UI label, recognized names before/after story progress
TARGETS = (
    ('区域巡防', '扈从与私兵', '星之碑 赤翼夜曲', ('扈从与私兵',)),
    ('专业挑战室', '复写体·僭越者', '复写体·僭越者', ('复写体·僭越者', '复写体·特里薇亚')),
    ('恶名狩猎', '新生之结·无名容盏', '新生之结·无名容盏', ('新生之结·无名容盏', '新生之结')),
    ('恶名狩猎', '魇缚者·叶释渊', '魇缚者·叶释渊', ('魇缚者·叶释渊', '魇缚者')),
)
SELECTION_CASES = [
    (category, canonical, saved_name, ocr_name)
    for category, canonical, _, spellings in TARGETS
    for saved_name in spellings
    for ocr_name in spellings
]


@pytest.fixture(scope='module')
def compendium():
    service = CompendiumService()
    service._load_all_compendium()
    return service


@pytest.fixture(scope='module', params=[False, True], ids=['merged-screens', 'separate-screens'])
def screens(request):
    loader = ScreenContext()
    loader.reload(from_separated_files=request.param)
    return loader


def row(text, x, y, width=220):
    return MatchResult(1, x, y, width, 24, data=text)


def picker_context(compendium, screens, background, rows):
    frame = np.zeros((1080, 1920, 3), np.uint8)

    def visible(rect):
        return [r for r in rows if rect.x1 <= r.center.x < rect.x2
                and rect.y1 <= r.center.y < rect.y2]

    def crop_ocr(image, rect):
        result = {}
        for r in visible(rect):
            matches = result.setdefault(r.data, MatchResultList(only_best=False))
            matches.append(MatchResult(1, r.x - rect.x1, r.y - rect.y1, r.w, r.h))
        return result

    ctx = SimpleNamespace(
        compendium_service=compendium,
        screen_loader=screens,
        game_config=SimpleNamespace(background_gamepad_type='xbox'),
        controller=SimpleNamespace(background_mode=background, btn_press=Mock(),
                                   click=Mock(return_value=True), drag_to=Mock()),
        ocr=SimpleNamespace(crop_and_run_ocr=crop_ocr),
        ocr_service=SimpleNamespace(get_ocr_result_list=lambda image, rect: visible(rect)),
    )
    return ctx, frame


def focus_go(frame, y):
    frame[:, 1330:1610] = 0
    frame[y - 28:y + 28, 1330:1610] = (247, 219, 0)


def selector(ctx, frame, category, name):
    op = CompendiumChooseMissionType(ctx, ctx.compendium_service.get_mission_type_data('训练', category, name))
    op.last_screenshot = frame
    op._after_round_wait = lambda **_: None
    return op


@pytest.mark.parametrize('category,canonical,label,spellings', TARGETS)
def test_new_targets_are_offered_with_canonical_plan_keys(compendium, category, canonical, label, spellings):
    choices = {item.value: item.label for item in compendium.get_charge_plan_mission_type_list(category)}
    assert choices[canonical] == label
    for spelling in spellings:
        mission = compendium.get_mission_type_data('训练', category, spelling)
        assert mission.mission_type_name == canonical
        assert compendium.get_same_category_mission_type_list(spelling) is mission.category.mission_type_list
    if category == '恶名狩猎':
        weekly_choices = {item.value for item in compendium.get_notorious_hunt_plan_mission_type_list(category)}
        assert canonical in weekly_choices


@pytest.mark.parametrize('background', [False, True], ids=['mouse', 'background-pad'])
@pytest.mark.parametrize('category,canonical,saved_name,ocr_name', SELECTION_CASES)
def test_saved_key_transport_selects_the_actual_named_card(
        monkeypatch, compendium, screens, background, category, canonical, saved_name, ocr_name):
    rows = [row('三倍', 1090, 340, 60), row('「活动」每日掉落三倍 2/2', 1000, 350),
            row(ocr_name, 510, 490), row('前往', 1420, 568, 70)]
    ctx, frame = picker_context(compendium, screens, background, rows)
    focus_go(frame, 580)
    picked = []

    # Only replace the executor's real-time loop. The transport lookup and both
    # input-mode selectors (including their OCR geometry/focus checks) are real.
    def execute_one_round(op):
        op.last_screenshot = frame
        op._after_round_wait = lambda **_: None
        result = op.choose_mission_type()
        picked.append(op.mission_type.mission_type_name)
        return OperationResult(result.is_success, result.status, result.data)

    monkeypatch.setattr(CompendiumChooseMissionType, 'execute', execute_one_round)
    transport = TransportByCompendium(ctx, '训练', category, saved_name)
    result = transport.choose_mission_type()
    assert result.is_success and picked == [canonical]
    if background:
        ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
        ctx.controller.click.assert_not_called()
    else:
        ctx.controller.btn_press.assert_not_called()
        ctx.controller.click.assert_called_once()
        assert ctx.controller.click.call_args.args[0].tuple() == (1455, 580)
    ctx.controller.drag_to.assert_not_called()


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('category,canonical,neighbor', [
    ('区域巡防', '扈从与私兵', '迅脊与裂爪'),
    ('专业挑战室', '复写体·僭越者', '空域戒戍者'),
    ('恶名狩猎', '新生之结·无名容盏', '库萨里库'),
    ('恶名狩猎', '魇缚者·叶释渊', '猎血清道夫'),
])
def test_missing_target_never_enters_a_visible_neighbor(compendium, screens, background, category, canonical, neighbor):
    rows = [row(neighbor, 510, 490), row('前往', 1420, 568, 70)]
    ctx, frame = picker_context(compendium, screens, background, rows)
    focus_go(frame, 580)
    op = selector(ctx, frame, category, canonical)
    result = op.choose_mission_type()
    assert result.result == (R.WAIT if background else R.RETRY)
    ctx.controller.click.assert_not_called()
    if background:
        ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)
        assert not getattr(op, '_pad_go_sent', False)
    else:
        ctx.controller.drag_to.assert_called_once()


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('bonus', ['双倍', '二倍', '三倍', '多倍'])
def test_bonus_banner_is_not_a_target_even_when_it_contains_a_mission_name(compendium, screens, background, bonus):
    rows = [row('代理人技能' + bonus + '掉落', 510, 340),
            row(bonus, 1090, 340, 60), row('基础材料', 510, 490), row('前往', 1420, 568, 70)]
    ctx, frame = picker_context(compendium, screens, background, rows)
    focus_go(frame, 580)
    op = selector(ctx, frame, '实战模拟室', '代理人技能')
    assert not op.choose_mission_type().is_success
    ctx.controller.click.assert_not_called()
    assert not getattr(op, '_pad_go_sent', False)
    if background:
        assert all(call.args[0] != 'xbox_a' for call in ctx.controller.btn_press.call_args_list)


def test_background_alias_requires_target_focus_then_real_screen_change(compendium, screens):
    rows = [row('复写体·特里薇亚', 510, 490), row('前往', 1420, 568, 70),
            row('空域戒戍者', 510, 700), row('前往', 1420, 778, 70)]
    ctx, frame = picker_context(compendium, screens, True, rows)
    focus_go(frame, 790)
    op = selector(ctx, frame, '专业挑战室', '复写体·僭越者')
    assert op.choose_mission_type().result == R.WAIT
    assert not getattr(op, '_pad_go_sent', False)
    assert [call.args[0] for call in ctx.controller.btn_press.call_args_list] == ['xbox_dpad_up']
    # The next frame moves focus to the requested alias card; only now may A be sent.
    focus_go(frame, 580)
    assert op.choose_mission_type().is_success
    assert op.confirm().result == R.RETRY  # Delivered A is not proof of teleportation.
    rows[:] = [row('传送至目标', 700, 490), row('确认', 1100, 610, 70)]
    assert op.confirm().result == R.RETRY
    rows.clear()
    assert op.confirm().is_success
    assert [call.args[0] for call in ctx.controller.btn_press.call_args_list] == ['xbox_dpad_up'] + ['xbox_a'] * 2


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('name,success', [(None, True), ('', True), ('不存在的副本', False), ('基础材料', False)])
def test_category_only_request_is_distinct_from_invalid_named_target(compendium, screens, background, name, success):
    ctx, _ = picker_context(compendium, screens, background, [])
    transport = TransportByCompendium(ctx, '训练', '专业挑战室', name)
    result = transport.choose_mission_type()
    assert result.is_success == success
    assert result.status == ('无需选择副本' if success else f'非法的副本分类 {name}')
    ctx.controller.btn_press.assert_not_called()
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('saved_name,title', [
    ('新生之结·无名容盏', '新生之结'), ('新生之结', '新生之结·无名容盏'),
    ('魇缚者·叶释渊', '魇缚者'), ('魇缚者', '魇缚者·叶释渊'),
])
def test_hunt_entry_rechecks_short_and_full_titles_without_spending(compendium, screens, background, saved_name, title):
    op = operation(NotoriousHunt)
    op.plan = ChargePlanItem(category_name='恶名狩猎', mission_type_name=saved_name)
    rect = screens.get_area('恶名狩猎', '标题-副本名称').rect
    rows = [row(title, rect.x1 + 5, rect.y1 + 5)]
    op.ctx, op.last_screenshot = picker_context(compendium, screens, background, rows)
    op.round_by_click_area = Mock(return_value=op.round_retry('返回'))
    assert op.check_mission().is_success
    op.round_by_click_area.assert_not_called()
    rows[0].data = '库萨里库'
    assert not op.check_mission().is_success
    op.round_by_click_area.assert_called_once_with('菜单', '返回', success_wait=1)
    assert op.plan.run_times == 0
    op.ctx.controller.click.assert_not_called()
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('left,right', [(1458, 1537), (1504, 1591)], ids=['next', 'deploy'])
def test_patrol_charge_crop_keeps_all_digits(screens, left, right):
    # 手柄实录归一到 1920×1080 后，240/60 在下一步和出战页的位置不同。
    # 只包含文本中心仍会把出战页的 240/60 裁成可解析的 40/60。
    rect = screens.get_area('区域巡防', '电量').rect
    assert rect.x1 <= left and rect.x2 >= right
    assert rect.y1 <= 1016 and rect.y2 >= 1042


def test_generic_bonus_regions_survive_both_screen_loading_modes(screens):
    banner = screens.get_area('快捷手册', '多倍活动存在特征区')
    count = screens.get_area('快捷手册', '多倍活动剩余次数区')
    assert (banner.rect.x1, banner.rect.y1, banner.rect.x2, banner.rect.y2) == (1000, 346, 1400, 386)
    assert (count.rect.x1, count.rect.y1, count.rect.x2, count.rect.y2) == (1270, 346, 1380, 386)
    assert not banner.text and not count.text  # No hardcoded old event wording.


def test_multi_bonus_badges_preserve_existing_controller_category_focus():
    from src.navigation.menus import compendium_category
    from test_daily_menu_results import fixture, store

    for bonus in ('双倍', '二倍', '三倍'):
        op = store()
        rows = fixture(op, 'compendium-double-badge')
        for r in rows:
            if r.data == '双倍':
                r.data = bonus
        assert compendium_category(op, op.last_screenshot, '实战模拟室').is_success
        op.ctx.controller.btn_press.assert_not_called()
        assert compendium_category(op, op.last_screenshot, '区域巡防').result == R.WAIT
        op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)


def test_old_patrol_plan_migrates_and_persists_without_resetting_user_settings(tmp_path, compendium):
    config = ChargePlanConfig(98, tmp_path.name)
    old = ChargePlanItem(category_name='区域巡防', mission_type_name='迅雷与裂爪',
                         mission_name=None, plan_id='existing-patrol', plan_times=7, run_times=3,
                         predefined_team_idx=2, auto_battle_config='用户配队', card_num='3')
    config.plan_list = [old]
    config.save()
    restored = ChargePlanConfig(98, tmp_path.name)
    expected = old.to_dict()
    expected['mission_type_name'] = '迅脊与裂爪'
    assert restored.plan_list[0].to_dict() == expected
    assert restored.data['plan_list'][0] == expected
    assert ChargePlanConfig(98, tmp_path.name).plan_list[0].to_dict() == expected
    assert compendium.get_mission_type_data('训练', '区域巡防', expected['mission_type_name']) is not None


@pytest.mark.parametrize('category,canonical,cost', [
    ('区域巡防', '扈从与私兵', 60), ('专业挑战室', '复写体·僭越者', 40),
    ('恶名狩猎', '新生之结·无名容盏', 60),
])
def test_new_target_plans_keep_normal_run_and_cost_defaults(category, canonical, cost):
    plan = ChargePlanItem(category_name=category, mission_type_name=canonical)
    assert (plan.plan_times, plan.single_times, plan.double_times, plan.run_times) == (1, 1, 0, 0)
    assert plan.estimated_charge_power == cost and not plan.use_double_reward
    if category == '专业挑战室':
        burnout = ChargePlanItem(category_name=category, mission_type_name=canonical, double_times=1, single_times=0)
        assert burnout.use_double_reward and burnout.estimated_charge_power == 80
