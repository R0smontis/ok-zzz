"""快捷导航 teleports by point name; every press follows a focus verified on a real frame."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from src.navigation.map import QUICK_NAV_REGIONS, quick_nav, quick_nav_state
from onedragon.base.geometry.point import Point
from src.runtime.frame_geometry import FrameGeometry
from zzz_od.operation.transport import Transport
from test_background_map_navigation import fixture


def pressed(op):
    return [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]


def test_real_quick_nav_page_reads_focused_region_and_its_points():
    op, screen = fixture('map-quick-nav', '澄辉坪', '随便观')
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['tiles'] if lit] == ['布亚斯特城区']
    assert len(state['tiles']) == 9 and not any(lit for _, _, lit in state['points'])
    op, screen = fixture('map-quick-nav-region', '澄辉坪', '随便观')
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['tiles'] if lit] == ['澄辉坪']
    assert [name for name, _, lit in state['points'] if lit] == ['随便观']
    assert [name for name, _, _ in state['points']][-1] == '随便观外庭'


def test_real_letterboxed_quick_nav_reads_bottom_strip_and_moves_to_target_region():
    op, screen = fixture('qn-letterboxed', '录像店', '房间')
    geometry = FrameGeometry(3024, 1898)
    op.ctx.controller.frame_geometry = geometry.snapshot()
    ocr = op.ctx.ocr_service.get_ocr_result_list
    _, sy = geometry.ui_scale

    def read_aligned_rows(image, rect):
        # Replay the live full-client OCR in the coordinate space of the crop.
        from onedragon.base.geometry.rectangle import Rect
        offset = round(540 * (1 - sy))
        scale = (1080 - 2 * offset) / 1080
        source_rect = Rect(rect.x1, int(offset + rect.y1 * scale),
                           rect.x2, int(offset + rect.y2 * scale))
        return [SimpleNamespace(data=row.data, center=Point(row.center.x, (row.center.y - offset) / scale))
                for row in ocr(screen, source_rect)]

    op.ctx.ocr_service.get_ocr_result_list = read_aligned_rows
    state = quick_nav_state(op, screen)
    assert '吼吼饼铺' in [name for name, _, _ in state['points']]
    assert [name for name, _, focused in state['tiles'] if focused] == ['布亚斯特城区']
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_down']


def test_region_focus_moves_toward_target_then_selects_it():
    op, screen = fixture('map-quick-nav', '澄辉坪', '随便观')
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']
    op, screen = fixture('map-quick-nav', '录像店', '录像店营业点')
    quick_nav(op, screen)
    assert pressed(op) == ['xbox_dpad_down']
    op, screen = fixture('map-quick-nav', '布亚斯特城区', '片刻闲')
    quick_nav(op, screen)
    assert pressed(op) == ['xbox_a']


def test_point_strip_presses_only_the_verified_target_point():
    op, screen = fixture('map-quick-nav-region', '澄辉坪', '随便观')
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_a'] and op._quick_nav_chosen == '随便观'
    op, screen = fixture('map-quick-nav-region', '澄辉坪', '饮茶仙')
    quick_nav(op, screen)
    assert pressed(op) == ['xbox_dpad_right'] and op._quick_nav_chosen is None


def test_points_of_another_region_return_to_region_choice():
    op, screen = fixture('map-quick-nav-region', '六分街', '随便观')
    quick_nav(op, screen)
    assert pressed(op) == ['xbox_b']


def test_missing_point_sweeps_both_ways_then_fails_without_choosing():
    op, screen = fixture('map-quick-nav-region', '澄辉坪', '不存在的点')
    results = [quick_nav(op, screen) for _ in range(13)]
    assert results[-1].is_fail and all(r.result == R.WAIT for r in results[:-1])
    assert set(pressed(op)) == {'xbox_dpad_right', 'xbox_dpad_left'} and 'xbox_a' not in pressed(op)


def test_bakery_loop_uses_map_after_two_passes_despite_ocr_changes(monkeypatch):
    source, screen = fixture('map-quick-nav-region', '布亚斯特城区', '吼吼饼铺')
    op = Transport.__new__(Transport)
    op.ctx, op.area_name, op.tp_name = source.ctx, source.area_name, source.tp_name
    op.ctx.controller.background_mode = True
    op._after_round_wait = lambda **_: None
    op.last_screenshot = screen
    grid = dict(dialog=False, tiles=[('布亚斯特城区', Point(100, 200), True)])
    monkeypatch.setattr('src.navigation.map.quick_nav_state', lambda *args, **kwargs: grid)
    for frame in range(6):
        names = ['片刻闲', '贝克箱德街' if frame < 3 else '贝克福德街', '奥蕾莉亚学院']
        grid['points'] = [(name, Point(600 + 300 * i, 1030), i == frame % 3) for i, name in enumerate(names)]
        result = op.do_transport()
        assert result.result == R.WAIT
        assert getattr(op, '_icon_fallback', False) == (frame == 5)
    assert '改用地图图标' in result.status
    assert pressed(op) == ['xbox_dpad_right'] * 5


def test_unknown_region_fails_without_input():
    op, screen = fixture('map-quick-nav', '不存在的区域', '随便观')
    assert quick_nav(op, screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_teleport_dialog_is_confirmed_only_after_the_verified_point_press():
    op, screen = fixture('map-quick-nav-point', '澄辉坪', '随便观')
    assert quick_nav_state(op, screen) == {'dialog': True, 'confirm_focused': True}
    quick_nav(op, screen)
    assert pressed(op) == ['xbox_b']
    op, screen = fixture('map-quick-nav-point', '澄辉坪', '随便观')
    op._quick_nav_chosen = '随便观'
    for _ in range(3):
        assert quick_nav(op, screen).result == R.WAIT
    assert quick_nav(op, screen).is_fail
    assert pressed(op) == ['xbox_a'] * 3


def test_arrival_is_success_only_after_a_confirm():
    op, screen = fixture('suibian-arrived', '澄辉坪', '随便观')
    assert quick_nav(op, screen).result == R.WAIT
    op._quick_nav_confirms = 1
    assert quick_nav(op, screen).is_success
    op.ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('stage', ['area', 'point', 'confirm'])
def test_refused_quick_nav_input_never_arms_next_confirmation(stage):
    name = {'area': 'map-quick-nav', 'point': 'map-quick-nav-region', 'confirm': 'map-quick-nav-point'}[stage]
    op, screen = fixture(name, '布亚斯特城区' if stage == 'area' else '澄辉坪', '随便观')
    if stage == 'confirm':
        op._quick_nav_chosen = op.tp_name
    op.ctx.controller.btn_press.return_value = False
    result = quick_nav(op, screen)
    assert result.is_fail and '未送达' in result.status
    assert not getattr(op, '_quick_nav_chosen', None)
    assert not getattr(op, '_quick_nav_confirms', 0)
    if stage == 'area':
        assert not getattr(op, '_quick_nav_pending_area', None)
    op.ctx.ocr_service.get_ocr_result_list = lambda **_: []
    assert not quick_nav(op, screen).is_success
    assert pressed(op) == ['xbox_a']


def test_return_to_grid_invalidates_previous_confirm_without_selecting_again():
    op, screen = fixture('map-quick-nav-region', '澄辉坪', '随便观')
    op._quick_nav_confirms = 1
    op._quick_nav_chosen = op.tp_name
    assert quick_nav(op, screen).is_fail
    assert not getattr(op, '_quick_nav_confirms', 0)
    assert op._quick_nav_chosen is None
    op.ctx.controller.btn_press.assert_not_called()


def test_map_rereads_after_interrupted_quick_nav_without_arming_teleport(monkeypatch):
    op, screen = fixture('map-counter-region', '澄辉坪', '随便观')
    monkeypatch.setattr(type(op), 'gamepad_interrupted', True, raising=False)
    op.ctx.controller.btn_press.return_value = False
    assert quick_nav(op, screen).result == R.WAIT
    assert not getattr(op, '_quick_nav_opens', 0)
    assert not getattr(op, '_quick_nav_confirms', 0)
    assert pressed(op) == ['xbox_start']


def test_map_opens_quick_nav_with_menu_button_and_is_bounded():
    op, screen = fixture('map-counter-region', '澄辉坪', '随便观')
    for _ in range(3):
        assert quick_nav(op, screen).result == R.WAIT
    assert quick_nav(op, screen).is_fail
    assert pressed(op) == ['xbox_start'] * 3
    op, screen = fixture('map-counter-region', '澄辉坪', '随便观')
    op.ctx.game_config.background_gamepad_type = 'ds4'
    quick_nav(op, screen)
    assert pressed(op) == ['ds4_options']


def _transport(monkeypatch, point, quick_result):
    import src.navigation.map as nav
    import zzz_od.operation.transport as module
    op, screen = fixture('map-quick-nav', '布亚斯特城区', point)
    transport = Transport.__new__(Transport)
    transport.ctx, transport.area_name, transport.tp_name, transport.last_screenshot = op.ctx, '布亚斯特城区', point, screen
    transport._after_round_wait = lambda **_: None
    transport.ctx.controller.background_mode = True
    monkeypatch.setattr(nav, 'quick_nav', Mock(return_value=quick_result))
    monkeypatch.setattr(module, 'MapTransport', Mock(return_value=SimpleNamespace(execute=Mock(return_value='map'))))
    transport.round_by_op_result = lambda result: result
    return transport, op


@pytest.mark.parametrize('point', ['随便观', '阿朔', '柜台', '吼吼饼铺', '咖啡店'])
def test_transport_reaches_every_point_by_name(monkeypatch, point):
    quick = SimpleNamespace(is_fail=False, status='ok')
    transport, _ = _transport(monkeypatch, point, quick)
    assert transport.do_transport() is quick


def test_point_missing_from_quick_nav_falls_back_to_the_map_icon(monkeypatch):
    missing = SimpleNamespace(is_fail=True, status='布亚斯特城区 中没有传送点 吼吼饼铺：未来邦布研究室')
    transport, op = _transport(monkeypatch, '吼吼饼铺', missing)
    assert transport.do_transport().result == R.WAIT and transport._icon_fallback
    # The fixture still shows 快捷导航: B out of it before searching the map.
    assert transport.do_transport().result == R.WAIT and pressed(op) == ['xbox_b']
    transport.last_screenshot = None
    assert transport.do_transport() == 'map'


def test_points_without_icon_report_the_quick_nav_failure(monkeypatch):
    missing = SimpleNamespace(is_fail=True, status='澄辉坪 中没有传送点 某处')
    transport, _ = _transport(monkeypatch, '某处', missing)
    assert transport.do_transport() is missing


def test_video_store_english_hdd_is_a_named_destination_not_a_region():
    op, screen = fixture('quick-nav-video-store', '录像店', 'HDD')
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['points'] if lit] == ['HDD']
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_a'] and op._quick_nav_chosen == 'HDD'
    op, screen = fixture('quick-nav-video-store', '录像店', '房间')
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right'] and op._quick_nav_chosen is None


def test_sixth_street_lists_coffee_and_newsstand_by_name():
    # Live 2026-10-12: 咖啡店 and 报刊亭 (刮刮卡) are named destinations of 六分街.
    op, screen = fixture('qn-sixth', '六分街', '报刊亭')
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['tiles'] if lit] == ['六分街']
    assert [name for name, _, _ in state['points']][:3] == ['喵吉长官', '咖啡店', '报刊亭']
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']  # 喵吉长官 → 咖啡店 → 报刊亭


def test_bakery_is_a_named_destination_of_buyasite():
    op, screen = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    state = quick_nav_state(op, screen)
    assert '吼吼饼铺' in [name for name, _, _ in state['points']]
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_a']  # The focused tile is already the target region.


def test_region_outside_the_visible_columns_is_scrolled_into_view():
    op, screen = fixture('qn-open', '斯科特哨站', '某点')
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']
    op, screen = fixture('wp-qn-right', '斯科特哨站', '某点')
    state = quick_nav_state(op, screen)
    assert '斯科特哨站' in [name for name, _, _ in state['tiles']]


def test_known_region_reverses_at_each_edge_before_failing():
    op, screen = fixture('map-quick-nav', '斯科特哨站', '某点')  # A frame where it never appears.
    for _ in range(6):
        assert quick_nav(op, screen).result == R.WAIT
    assert quick_nav(op, screen).is_fail
    assert pressed(op) == ['xbox_dpad_right'] * 3 + ['xbox_dpad_left'] * 3


@pytest.mark.parametrize('start, target, opens_on_point', [
    ((0, 0), (6, 2), False),
    ((4, 0), (0, 1), False),
    ((6, 2), (0, 0), True),
    ((3, 2), (2, 1), True),
])
def test_quick_nav_teleports_from_different_starts_across_seven_columns(start, target, opens_on_point):
    assert len(set(QUICK_NAV_REGIONS)) == 21
    op, screen = fixture('map-quick-nav', QUICK_NAV_REGIONS[3 * target[0] + target[1]], '传送点')
    col, row = start
    left = min(col, 4)
    point_focused = opens_on_point
    state = None

    for _ in range(28):
        if state is None:
            tiles = [(QUICK_NAV_REGIONS[3 * c + r], Point(520 + 636 * (c - left), 312 + 279 * r),
                      (c, r) == (col, row)) for c in range(left, left + 3) for r in range(3)]
            points = [('传送点', Point(280, 1040), point_focused)]
            grid = dict(dialog=False, tiles=tiles, points=points)
        else:
            grid = state

        result = quick_nav(op, screen, grid=grid)
        if state and op._quick_nav_confirms:
            break
        assert result.result == R.WAIT
        button = pressed(op)[-1]
        if button == 'xbox_b':
            assert point_focused and (col, row) != target
            point_focused = False
        elif button == 'xbox_a':
            assert (col, row) == target
            if point_focused:
                state = dict(dialog=True, confirm_focused=True)
            else:
                point_focused = True
        else:
            assert not point_focused
            col = min(6, max(0, col + (button == 'xbox_dpad_right') - (button == 'xbox_dpad_left')))
            row = min(2, max(0, row + (button == 'xbox_dpad_down') - (button == 'xbox_dpad_up')))
            left = min(col, max(left, col - 2))

    assert op._quick_nav_confirms == 1


def test_tracked_region_artwork_does_not_create_a_second_focused_tile():
    op, screen = fixture('qn-tracked-hand', '布亚斯特城区', '吼吼饼铺')
    state = quick_nav_state(op, screen)
    assert len(state['tiles']) == 9
    assert [name for name, _, lit in state['tiles'] if lit] == ['HAND总部']
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_dpad_right']


def test_region_search_reverses_at_the_right_edge_and_reaches_left_target():
    op, screen = fixture('qn-tracked-hand', '布亚斯特城区', '吼吼饼铺')
    for _ in range(4):
        assert quick_nav(op, screen).result == R.WAIT
    assert 'xbox_dpad_left' in pressed(op)
    op.ctx.controller.btn_press.reset_mock()
    _, destination = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    target_op, _ = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    grid = quick_nav_state(target_op, destination)
    assert quick_nav(op, destination, grid=grid).result == R.WAIT
    assert pressed(op) == ['xbox_a']
    assert op._quick_nav_pending_area == '布亚斯特城区'


def test_offscreen_region_returns_from_points_before_searching():
    op, screen = fixture('map-quick-nav-region', '斯科特哨站', '某点')
    assert quick_nav(op, screen).result == R.WAIT
    assert pressed(op) == ['xbox_b']


def test_ambiguous_focus_waits_without_premature_missing_region_failure():
    op, screen = fixture('qn-tracked-hand', '布亚斯特城区', '吼吼饼铺')
    grid = quick_nav_state(op, screen)
    grid['tiles'] = [(name, center, False) for name, center, _ in grid['tiles']]
    assert quick_nav(op, screen, grid=grid).result == R.WAIT
    op.ctx.controller.btn_press.assert_not_called()
