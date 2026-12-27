"""锄大地 start teleports on the controller map (real frame of 职工社区旧址)."""
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.patrol import choose_patrol_point, teleport_icons
from zzz_od.operation.map_transport import MapTransport
from test_lost_void_background_menus import operation

BASE = Path(__file__).parent / 'fixtures/world_patrol'


def frame(name, cls=MapTransport):
    op = operation(cls)
    op.area_name, op.tp_name = '[空洞]职工社区旧址', '职工宿舍西区'
    screen = cv2.cvtColor(cv2.imread(str(BASE / f'{name}.png')), cv2.COLOR_BGR2RGB)
    payload = json.loads((BASE / f'{name}.json').read_text(encoding='utf-8'))
    rows = [SimpleNamespace(data=r['text'], confidence=1, center=Rect(r['rect'][0], r['rect'][1], r['rect'][0] + r['rect'][2],
                                                                      r['rect'][1] + r['rect'][3]).center)
            for r in payload['result']['ocr']]
    op.ctx.ocr_service = SimpleNamespace(get_ocr_result_list=lambda image, rect: [
        r for r in rows if rect.x1 <= r.center.x < rect.x2 and rect.y1 <= r.center.y < rect.y2])
    op.ctx.game_config.get_action_keys = lambda mode: {'move_' + a: 'xbox_ls_' + b for a, b in
                                                       [('a', 'left'), ('d', 'right'), ('w', 'up'), ('s', 'down')]}
    op.last_screenshot = screen
    return op, screen


def test_only_unlocked_fans_count_as_teleports():
    _, screen = frame('wp-map-emp')
    icons = teleport_icons(screen)
    assert len(icons) == 1 and abs(icons[0][0] - 362) < 3 and abs(icons[0][1] - 404) < 3


def test_search_starts_with_the_nearest_fan_and_bounds_itself():
    op, screen = frame('wp-map-emp')
    result = choose_patrol_point(op, screen)
    assert result.result == R.RETRY and op._patrol_aim['name'] is None
    assert op.ctx.controller.btn_press.call_args.args[0].startswith('xbox_ls_')
    op._patrol_steps = 40
    assert choose_patrol_point(op, screen).is_fail


def test_other_icon_detail_panel_is_a_map_and_the_search_moves_on():
    # Live 2026-10-17: the cursor stopped on a 「物资收集点」; its panel shows 已完成, not 前往/追踪.
    # Treating that as an unknown screen froze the search until the 180 s stall guard.
    from src.navigation.map import map_state
    op, screen = frame('wp-collection-detail')
    op.area_name, op.tp_name = '[空洞]中央制造区', '中央制造区入口'
    state = map_state(op, screen)
    assert state is not None and state['detail'] and not state['info'] and not state['can_go']
    assert state['point'] == '物资收集点' and state['title'] == '[空洞]中央制造区'
    result = choose_patrol_point(op, screen)
    assert result.result == R.RETRY and result.status != '未核验地图，暂停传送点搜索'
    assert op.ctx.controller.btn_press.call_args.args[0].startswith('xbox_ls_')
    assert all(k['name'] != '物资收集点' for k in op._patrol_known)


def test_area_info_panel_is_not_mistaken_for_an_icon_detail():
    from src.navigation.map import map_state
    op, screen = frame('central-map')
    state = map_state(op, screen)
    assert state['info'] and not state['detail']


def with_sub_area(op, name='大楼西侧'):
    names = ('物流仓储区', '顶楼', '大楼西侧', '大楼东侧')
    parent = SimpleNamespace(sub_area_list=[SimpleNamespace(area_name=n) for n in names])
    op.area_name = '[空洞]中央制造区'
    op.target_area = SimpleNamespace(area_name=name, parent_area=parent)
    return op


def test_ls_opens_sub_area_list_on_verified_parent_map():
    from src.navigation.patrol import open_sub_area
    op, screen = frame('central-map')
    with_sub_area(op)
    assert open_sub_area(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_l_thumb', press_time=.12)
    op, screen = frame('wp-map-emp')
    with_sub_area(op)
    assert open_sub_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_sub_area_list_moves_then_confirms_without_assuming_success():
    from src.navigation.patrol import choose_sub_area, open_sub_area, sub_area_state
    op, screen = frame('central-subareas')
    with_sub_area(op)
    state = sub_area_state(op, screen)
    assert state['current'] == '大楼东侧'
    assert [name for name, _ in state['choices']] == ['物流仓储区', '顶楼', '大楼西侧', '大楼东侧']
    assert [name for name, _ in state['focused']] == ['大楼东侧']
    assert open_sub_area(op, screen).is_success
    assert choose_sub_area(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_up', press_time=.12)
    op, screen = frame('central-west-focus')
    with_sub_area(op)
    assert choose_sub_area(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    op, screen = frame('central-west-arrived')
    with_sub_area(op)
    assert choose_sub_area(op, screen).is_success
    assert open_sub_area(op, screen).status == '无需选择'
    op.ctx.controller.btn_press.assert_not_called()


def test_sub_area_open_and_confirm_are_bounded():
    from src.navigation.patrol import choose_sub_area, open_sub_area
    for name, action in (('central-map', open_sub_area), ('central-west-focus', choose_sub_area)):
        op, screen = frame(name)
        with_sub_area(op)
        for _ in range(3):
            assert action(op, screen).result == R.WAIT
        assert action(op, screen).is_fail
        assert op.ctx.controller.btn_press.call_count == 3


def test_unknown_sub_area_or_missing_focus_sends_no_input():
    from src.navigation.patrol import choose_sub_area
    op, screen = frame('central-subareas')
    with_sub_area(op, '不存在的楼层')
    assert choose_sub_area(op, screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()
    with_sub_area(op)
    screen[600:975, 50:415] = 0
    assert choose_sub_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_teleport_confirm_rechecks_sub_area(monkeypatch):
    from unittest.mock import Mock
    import src.navigation.map as nav
    from zzz_od.application.world_patrol.operation.transport_by_3d_map import TransportBy3dMap
    confirm = Mock(return_value='verified')
    monkeypatch.setattr(nav, 'confirm_point', confirm)
    op, screen = frame('central-west-arrived', TransportBy3dMap)
    with_sub_area(op, '大楼东侧')
    assert op.click_go().is_fail
    confirm.assert_not_called()
    with_sub_area(op)
    assert op.click_go() == 'verified'
    confirm.assert_called_once_with(op, screen)


def test_region_search_uses_its_own_step_budget(monkeypatch):
    import src.navigation.map as nav
    from unittest.mock import Mock
    from zzz_od.application.world_patrol.operation.transport_by_3d_map import TransportBy3dMap
    op, screen = frame('wp-map-emp', TransportBy3dMap)
    def scroll(owner, _):
        owner._background_region_search = ('录像店', 0, 1)
        return owner.round_retry('手柄滚动区域', wait=.6)

    choose = Mock(side_effect=scroll)
    monkeypatch.setattr(nav, 'choose_area', choose)
    assert op.choose_area().result == R.WAIT
    choose.assert_called_once_with(op, screen)
    assert op.choose_area().result == R.RETRY


def test_sub_area_does_not_accept_selected_region_before_map_title_updates(monkeypatch):
    import src.navigation.patrol as nav
    from unittest.mock import Mock
    op, screen = frame('central-map')
    with_sub_area(op)
    monkeypatch.setattr(nav, 'map_state', Mock(return_value={
        'title': '[空洞]辉瓷加工基地', 'selected': op.area_name, 'info': True}))
    assert nav.open_sub_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_sub_area_check_does_not_reject_verified_teleport_transition():
    from zzz_od.application.world_patrol.operation.transport_by_3d_map import TransportBy3dMap
    op, screen = frame('central-west-arrived', TransportBy3dMap)
    with_sub_area(op)
    op._background_go_requests = 1
    op.last_screenshot = screen * 0  # Loading after a verified destination confirmation.
    op.ctx.ocr_service.get_ocr_result_list = lambda image, rect: []
    assert op.click_go().is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_missing_map_before_first_confirmation_sends_no_input():
    from zzz_od.application.world_patrol.operation.transport_by_3d_map import TransportBy3dMap
    op, screen = frame('central-map', TransportBy3dMap)
    with_sub_area(op)
    op.last_screenshot = None
    assert op.click_go().is_fail
    op.ctx.controller.btn_press.assert_not_called()


def _research_center_op():
    import yaml
    from onedragon.base.geometry.point import Point
    rows = yaml.safe_load((Path(__file__).parents[1] / 'assets/game_data/world_patrol/lemnian_hollow/'
                           'former_research_center/icon.yml').read_text(encoding='utf-8'))
    icons = [SimpleNamespace(icon_name=r['icon_name'], lm_pos=Point(*r['lm_pos'])) for r in rows]
    op = SimpleNamespace(large_map=SimpleNamespace(icon_list=icons))
    op.target_icon = next(i for i in icons if i.icon_name == '科研院东侧')
    return op


def test_large_map_positions_predict_the_target_from_identified_fans():
    from src.navigation.patrol import predict_target
    op = _research_center_op()
    # Live: 二楼平台 (0,0), 一楼广场 (224,-202), 科研院东侧 found at (284,-395).
    goal = predict_target(op, {'二楼平台': (0., 0.), '一楼广场': (224., -202.)})
    assert abs(goal[0] - 284) < 60 and abs(goal[1] + 395) < 120
    assert predict_target(op, {}) is None


class PatrolMap:
    """A simulated 3D map: fans at fixed map positions, pans follow the stick (imprecisely)."""

    def __init__(self, fans, offset=(0., 0.), gain=.85, bounds=((-2000, 2000), (-2000, 2000))):
        self.fans, self.offset, self.gain, self.bounds = fans, list(offset), gain, bounds

    def screen(self):
        return [(x + self.offset[0], y + self.offset[1], name) for name, (x, y) in self.fans.items()]

    def icons(self, _):
        return [(x, y) for x, y, _ in self.screen() if 120 < x < 1380 and 100 < y < 980]

    def state(self, op, _):
        under = next((n for x, y, n in self.screen() if abs(x - 695) < 25 and abs(y - 540) < 25), None)
        return dict(info=False, detail=under is not None, title=op.area_name, point=under or '',
                    can_go=True, selected=None, rows=[])

    def pan(self, op):
        expected = op._background_expected_point
        x, y = op._background_steered
        for axis, (low, high) in enumerate(self.bounds):
            moved = (expected[axis] - (x, y)[axis]) * self.gain
            self.offset[axis] = min(high, max(low, self.offset[axis] + moved))


def simulate(monkeypatch, sim, target, lm=None, rounds=40):
    from src.navigation import patrol
    real_steer = patrol.steer_to

    def steer(op, state, x, y):
        result = real_steer(op, state, x, y)
        op._background_steered = (x, y)
        sim.pan(op)
        return result

    monkeypatch.setattr(patrol, 'steer_to', steer)
    monkeypatch.setattr(patrol, 'teleport_icons', sim.icons)
    monkeypatch.setattr(patrol, '_dim_fans', lambda _: [])
    monkeypatch.setattr(patrol, 'map_state', sim.state)
    op, screen = frame('wp-map-emp')
    op.tp_name = target
    if lm is not None:
        from onedragon.base.geometry.point import Point
        icons = [SimpleNamespace(icon_name=n, lm_pos=Point(*pos)) for n, pos in lm.items()]
        op.large_map = SimpleNamespace(icon_list=icons)
        op.target_icon = next(i for i in icons if i.icon_name == target)
    for _ in range(rounds):
        result = choose_patrol_point(op, screen)
        if result.result != R.RETRY and result.result != R.WAIT:
            return op, result
    return op, result


def test_large_map_guidance_reaches_a_target_beyond_the_view(monkeypatch):
    # Map positions = large-map positions scaled like the live 3D map; the target is 1500 px away.
    lm = {'A': (0, 0), 'B': (200, -150), 'C': (700, -400), 'D': (1100, -700), '目标': (1400, -1000)}
    fans = {n: (695 + 1.13 * x, 540 + .75 * y) for n, (x, y) in lm.items()}
    op, result = simulate(monkeypatch, PatrolMap(fans), '目标', lm)
    assert result.is_success, result.status


def test_map_edge_does_not_drift_into_endless_rereads(monkeypatch):
    # Live: the map stopped at its edge and the same fan was read nine times, each 280 px "further".
    fans = {'物流通道': (695, 540), '远处': (695, -900)}
    sim = PatrolMap(fans, bounds=((-50, 50), (-60, 60)))
    op, result = simulate(monkeypatch, sim, '不存在')
    assert result.is_fail
    assert sum(1 for k in op._patrol_known if k['name'] == '物流通道') == 1


def test_foreshortened_map_still_converges_with_fitted_scale(monkeypatch):
    lm = {'A': (0, 0), 'B': (300, 200), 'C': (-250, 500), 'D': (400, 900), '目标': (600, 1300)}
    fans = {n: (695 + 1.1 * x, 540 + .58 * y) for n, (x, y) in lm.items()}
    _, result = simulate(monkeypatch, PatrolMap(fans, gain=1.1), '目标', lm)
    assert result.is_success, result.status


def test_without_large_map_visits_visible_fans_nearest_first(monkeypatch):
    fans = {'A': (700, 545), 'B': (900, 500), 'C': (300, 800), '目标': (1200, 300)}
    _, result = simulate(monkeypatch, PatrolMap(fans), '目标')
    assert result.is_success, result.status


def test_a_fan_that_never_opens_its_panel_is_dropped_with_its_duplicates(monkeypatch):
    # Live: a template match near the cursor never opened a panel; the search circled it 30 times.
    class Ghost(PatrolMap):
        def state(self, op, screen):
            result = super().state(op, screen)
            if result['point'] == '幽灵':
                result.update(detail=False, point='')
            return result

    fans = {'幽灵': (720, 560), '目标': (1100, 300)}
    _, result = simulate(monkeypatch, Ghost(fans), '目标')
    assert result.is_success, result.status


def test_visible_fan_measurement_wins_over_drifting_prediction(monkeypatch):
    from unittest.mock import Mock
    from src.navigation import patrol
    op, screen = frame('wp-map-emp')
    aim = dict(rel=(730., 580.), name=None, tries=0)
    op._patrol_aim = aim
    measured = (750., 550.)
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        info=False, detail=False, title=op.area_name, point='', can_go=False, selected=None))
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: [measured])
    monkeypatch.setattr(patrol, '_track', lambda *_: ((0., 0.), [aim]))
    steer = Mock(return_value=op.round_retry('steering'))
    monkeypatch.setattr(patrol, '_steer', steer)
    choose_patrol_point(op, screen)
    assert steer.call_args.args[2:] == measured


@pytest.mark.parametrize('prediction,observed,anchor', [
    ((703, 544), (517, 493), (248, 156)),
    ((682, 544), (536, 493), (266, 156)),
])
def test_south_dormitory_near_estimate_does_not_oscillate_on_empty_cursor(
        monkeypatch, prediction, observed, anchor):
    # 11:36:30–45 两次估算在准星左右交替，画面里的锁定风扇一直在左侧。
    from src.navigation import patrol
    op, screen = frame('wp-map-emp')
    op.tp_name = '职工宿舍南区'
    op.target_icon = object()
    op._patrol_known = [dict(rel=anchor, name='中央广场', tries=0)]
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        title=op.area_name, selected=None, detail=False, can_go=False, info=True, point=''))
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: [])
    monkeypatch.setattr(patrol, '_dim_fans', lambda _: [observed, anchor])
    monkeypatch.setattr(patrol, 'predict_target', lambda *_: prediction)
    assert choose_patrol_point(op, screen).result == R.RETRY
    assert op._background_map_motion[:2] == ('x', observed[0])
    assert op._patrol_aim['rel'] == observed


def test_east_side_pans_use_observed_fans_instead_of_duplicate_predictions(monkeypatch):
    # 2026-12-26 13:41:08–12: three fans after two short pans in 中央制造区.
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]中央制造区', '大楼东侧'
    frames = [
        [(533.5, 163.), (920., 208.5), (1008.5, 508.)],
        [(431.5, 163.), (814., 208.5), (882.5, 508.)],
        [(376.5, 163.), (757., 208.5), (814.5, 508.)],
    ]
    for icons in frames:
        monkeypatch.setattr(patrol, 'teleport_icons', lambda _, icons=icons: icons)
        result = choose_patrol_point(op, screen)
        assert result.result == R.RETRY
        assert op._background_map_motion[1] == icons[-1][0]
        assert len(op._patrol_known) == 3
        assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_right'


def test_manufacturing_platform_stays_selected_during_panel_zoom(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]中央制造区', '制造平台'
    # 17:04:03–08 物流通道详情合上后，图标先退回 50 px，再多出下方的传送点。
    frames = [
        [(314, 217), (660, 261)],
        [(256, 166), (632, 212)],
        [(208, 304), (609, 360), (640, 716)],
        [(277, 304), (681, 358), (728, 716)],
    ]
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        title=op.area_name, selected=None, detail=False, can_go=False, info=False, point=''))
    for icons in frames:
        monkeypatch.setattr(patrol, 'teleport_icons', lambda _, icons=icons: icons)
        assert choose_patrol_point(op, screen).result == R.RETRY
        assert op._background_map_motion[:2] == ('y', icons[1][1])
    assert len(op._patrol_known) == 3


def test_single_new_icon_cannot_establish_two_correspondences():
    from src.navigation.patrol import _observed_shift
    expected = (0, 170)
    assert _observed_shift([(200, 190), (240, 195)], [(219, 316), (960, 515)], expected) == expected


def test_non_teleport_detail_cannot_relabel_a_known_fan(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]中央制造区', '大楼东侧'
    op._patrol_known = [dict(rel=(695, 540), name=None, tries=0)]
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: [(388.5, 296.), (759.5, 346.)])
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        title=op.area_name, info=False, selected=None, detail=True, point='渔人蟹', can_go=False))
    assert choose_patrol_point(op, screen).result == R.RETRY
    assert not any(k['name'] == '渔人蟹' for k in op._patrol_known)
    assert op._background_map_motion[:2] == ('y', 346.)


def test_reacquire_visible_fan_after_a_pan_loses_the_previous_target(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]中央制造区', '大楼东侧'
    # 13:42:12 旧预测在准星旁，实帧中该位置没有传送点。
    stale = dict(rel=(702., 523.), name=None, tries=0)
    op._patrol_aim, op._patrol_known = stale, [stale]
    icons = [(509., 365.5), (936., 425.5), (1040., 810.5)]
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: icons)
    assert choose_patrol_point(op, screen).result == R.RETRY
    assert op._patrol_aim['rel'] in icons
    assert op._background_map_motion[:2] == ('x', 936.)


class StickMap(PatrolMap):
    """Pans by the real press: distance = press time × stick speed (live: slow ≈ 210 / 180 px/s)."""

    SPEED = {'x': 2800., 'y': 1400., 'x_slow': 210., 'y_slow': 180.}
    SIGN = {'left': (1, 'x'), 'right': (-1, 'x'), 'up': (1, 'y'), 'down': (-1, 'y')}

    def pan(self, op):
        call = op.ctx.controller.btn_press.call_args
        key, seconds = call.args[0], call.kwargs['press_time']
        sign, axis = self.SIGN[key.rsplit('_', 1)[1]]
        speed = self.SPEED[axis + ('_slow' if '_slow_' in key else '')]
        index = 0 if axis == 'x' else 1
        self.offset[index] += sign * speed * seconds


def test_weak_slow_stick_still_brings_a_near_fan_under_the_cursor(monkeypatch):
    # Live 2026-10-17: fans stalled ~35 px from the cursor because slow presses were sized for a
    # stick five times faster; each fan was dropped after six steers and no panel ever opened.
    fans = {'目标': (775, 610)}
    op, result = simulate(monkeypatch, StickMap(fans), '目标')
    assert result.is_success, result.status
    assert op._background_map_velocity['x_slow'] < 260 and op._background_map_velocity['y_slow'] < 220


class AreaInfoMap(PatrolMap):
    def state(self, op, screen):
        state = super().state(op, screen)
        state['info'] = not state['detail']
        return state


def test_pan_from_occluded_departure_until_first_visible_fan(monkeypatch):
    op, result = simulate(monkeypatch, AreaInfoMap({'旧商业楼': (960, 1100)}), '旧商业楼')
    assert result.is_success
    assert 1 <= op._patrol_discovery <= 4


def test_pan_with_no_visible_fans_is_bounded_and_never_confirms(monkeypatch):
    op, result = simulate(monkeypatch, AreaInfoMap({}), '旧商业楼')
    assert result.is_fail and op._patrol_steps < 18
    assert all(c.args[0].startswith('xbox_ls_') for c in op.ctx.controller.btn_press.call_args_list)


def test_warehouse_keeps_northern_fan_while_cart_panel_collapses(monkeypatch):
    # 17:20:33–36 小卡格车详情关闭时，准星下方出现另一个传送点。
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]科研院旧址', '科研院仓库'
    for panel, icons in [(True, [(1175, 150), (647, 309)]),
                         (False, [(1181, 209), (639, 375), (684, 624)])]:
        state = dict(title=op.area_name, selected=None, detail=panel, can_go=False,
                     info=not panel, point='小卡格车' if panel else '')
        monkeypatch.setattr(patrol, 'map_state', lambda *_: state)
        monkeypatch.setattr(patrol, 'teleport_icons', lambda _: icons)
        assert choose_patrol_point(op, screen).result == R.RETRY
        assert op._background_map_motion[:2] == ('y', icons[1][1])
        assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_up'


def test_map_moves_towards_offscreen_manufacturing_platform(monkeypatch):
    from src.navigation import patrol
    from onedragon.base.geometry.point import Point
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]中央制造区', '制造平台'
    op.target_icon = SimpleNamespace(icon_name='制造平台', lm_pos=Point(819, 862))
    entrance = SimpleNamespace(icon_name='中央制造区入口', lm_pos=Point(636, 2073))
    op.large_map = SimpleNamespace(icon_list=[entrance, op.target_icon])
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: [(695, 540), (1006, 262)])
    monkeypatch.setattr(patrol, '_dim_fans', lambda _: [])
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        title=op.area_name, selected=None, detail=True, can_go=True, point=entrance.icon_name, info=False))
    assert choose_patrol_point(op, screen).result == R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_up'


def test_dim_landmarks_never_authorize_teleport(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('wp-map-emp')
    assert len(teleport_icons(screen)) == 1
    dim = patrol._dim_fans(screen)
    for spot in [(1325, 425), (972, 542)]:
        assert any(patrol._near(candidate, spot, 4) for candidate in dim)
    monkeypatch.setattr(patrol, 'map_state', lambda *_: dict(
        title=op.area_name, selected=None, detail=True, point=op.tp_name, can_go=False, info=False, locked=True))
    result = choose_patrol_point(op, screen)
    assert result.is_fail and '尚未解锁' in result.status
    assert result.data == {'locked_teleport': op.tp_name}
    op.ctx.controller.btn_press.assert_not_called()


def test_area_prefix_ocr_does_not_change_the_location_name():
    from src.navigation.map import _area_match, _text
    for title in ('【空洞1科研院旧址', '空洞1科研院旧址', '[空洞]科研院旧址', '【空洞】科研院旧址'):
        state = dict(info=False, selected=None, title=title)
        assert _area_match(state, '[空洞]科研院旧址')
        assert not _area_match(state, '[空洞]职工社区旧址')
    assert _text('空洞1斯卡莫空洞') == '[空洞]斯卡莫空洞'
    assert _text('空洞12') == '空洞12'


def test_unseen_patrol_region_uses_actual_group_order_for_first_step_only(monkeypatch):
    from src.navigation import map as maps
    from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
    op, screen = frame('central-map')
    op.ctx.world_patrol_service = WorldPatrolService(op.ctx)
    op.ctx.world_patrol_service.load_area()
    op.area_name = '[空洞]职工社区旧址'
    state = dict(info=True, selected='澄辉坪', title='', detail=False, rows=[])
    moves = []
    monkeypatch.setattr(maps, 'map_state', lambda *_: state)
    monkeypatch.setattr(maps, '_press', lambda _, key: moves.append(key) or True)
    assert maps.choose_area(op, screen).result == R.RETRY
    state['selected'] = '[空洞]中央制造区'
    assert maps.choose_area(op, screen).result == R.RETRY
    state['selected'] = op.area_name
    assert maps.choose_area(op, screen).is_success
    assert moves == ['dpad_down', 'dpad_down']

    # 列表尽头反向之后，不应被数据顺序带回原方向。
    state['selected'] = '澄辉坪'
    op._background_region_search = ('澄辉坪', 2, 5)
    assert maps.choose_area(op, screen).result == R.RETRY
    assert moves[-1] == 'dpad_up'
    state['selected'] = '[管制区]能源区'
    assert maps.choose_area(op, screen).result == R.RETRY
    assert moves[-1] == 'dpad_up'


def test_missing_area_requires_complete_search_not_just_exhausted_inputs(monkeypatch):
    from src.navigation import map as maps
    op, screen = frame('central-map')
    op.area_name = '[空洞]粗加工中心'
    state = dict(info=True, selected='布亚斯特城区', title='', detail=False, rows=[])
    monkeypatch.setattr(maps, 'map_state', lambda *_: state)
    monkeypatch.setattr(maps, '_press', lambda *_: True)
    op._background_region_search = (state['selected'], 2, 39)
    assert maps.choose_area(op, screen).result == R.RETRY
    assert op._background_region_search[-1] == 1
    for i in range(12):
        state['selected'] = f'区域{i}'
        assert maps.choose_area(op, screen).result == R.RETRY
    for _ in range(2):
        assert maps.choose_area(op, screen).result == R.RETRY
    end = maps.choose_area(op, screen)
    assert end.is_fail and end.data == {'area_list_exhausted': op.area_name}
    op._background_region_search = (state['selected'], 0, 45)
    end = maps.choose_area(op, screen)
    assert end.is_fail and not end.data


def test_overlapping_cart_requires_new_teleport_evidence(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('central-map')
    op.area_name, op.tp_name = '[空洞]科研院旧址', '科研院西侧'
    aim = dict(rel=(676, 553), name=None, tries=1, steers=6)
    op._patrol_aim, op._patrol_known = aim, [aim]
    state = dict(title='【空洞1科研院旧址', selected=None, detail=True,
                 can_go=False, info=False, point='小卡格车')
    monkeypatch.setattr(patrol, 'map_state', lambda *_: state)
    monkeypatch.setattr(patrol, 'teleport_icons', lambda _: [(647, 309), (1175, 150)])
    assert choose_patrol_point(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_ls_down', press_time=.035)
    assert aim['uncover'] == 1
    state.update(point='科研院西侧', can_go=True)
    assert choose_patrol_point(op, screen).is_success
    assert op.ctx.controller.btn_press.call_count == 1


def test_dim_fan_at_left_edge_of_west_building():
    import numpy as np
    from src.navigation import patrol
    screen = np.zeros((1080, 1920, 3), np.uint8)
    screen[638:810, :135] = cv2.imread(str(BASE / 'west-edge.png'))[:, :, ::-1]
    assert any(patrol._near(v, (26, 724), 4) for v in patrol._dim_fans(screen))


def test_single_landmark_tracks_only_consistent_pans():
    from src.navigation.patrol import _observed_shift
    assert _observed_shift([(957, 485)], [(855, 485)], (-200, 0)) == (-102, 0)
    assert _observed_shift([(957, 485)], [(1052, 485)], (-200, 0)) == (-200, 0)
    assert _observed_shift([(957, 485)], [(855, 635)], (-200, 0)) == (-200, 0)
    assert _observed_shift([(957, 485)], [(100, 485)], (-200, 0)) == (-200, 0)


def test_unreadable_teleport_state_keeps_node_retry_limit(monkeypatch):
    from src.navigation import patrol
    op, screen = frame('central-map')
    state = dict(title=op.area_name, selected=None, detail=True, point=op.tp_name,
                 can_go=False, info=False, locked=False)
    monkeypatch.setattr(patrol, 'map_state', lambda *_: state)
    for _ in range(3):
        result = patrol.as_wait(op, choose_patrol_point(op, screen))
        assert result.result == R.RETRY and '尚未解锁' not in result.status
    monkeypatch.setattr(patrol, 'map_state', lambda *_: None)
    assert patrol.as_wait(op, choose_patrol_point(op, screen)).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    op._patrol_steps = 1
    assert patrol.as_wait(op, op.round_retry('平移')).result == R.WAIT
    assert patrol.as_wait(op, op.round_retry('未读到画面')).result == R.RETRY
