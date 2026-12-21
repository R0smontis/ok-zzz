"""Real map fixtures verify destination identity before any controller confirm."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import cv2
import numpy as np
import pytest
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation_round_result import OperationRoundResultEnum as R
from zzz_od.game_data.map_area import MapAreaService
from zzz_od.operation.map_transport import MapTransport
from src.navigation.map import map_state, choose_area, choose_point, confirm_point, point_candidates, return_from_map
from src.navigation.map import _coffee_occlusion_candidates
from test_lost_void_background_menus import operation

BASE=Path(__file__).parent/'fixtures/daily_map'

def fixture(name, area, point):
    op=operation(MapTransport)
    op.area_name,op.tp_name=area,point
    screen=cv2.cvtColor(cv2.imread(str(BASE/f'{name}.png')),cv2.COLOR_BGR2RGB)
    payload=json.loads((BASE/f'{name}.json').read_text(encoding='utf-8'))
    rows=[SimpleNamespace(data=r['text'],confidence=r['confidence'],center=Rect(r['rect'][0],r['rect'][1],r['rect'][0]+r['rect'][2],r['rect'][1]+r['rect'][3]).center) for r in payload['result']['ocr']]
    def ocr(image,rect):
        if name=='map-counter-hover-real' and rect.x1==1480:
            return [SimpleNamespace(data='柜台',confidence=.9991,center=Rect(1480,132,1540,166).center)]
        return [r for r in rows if rect.x1<=r.center.x<rect.x2 and rect.y1<=r.center.y<rect.y2]
    op.ctx.ocr_service=SimpleNamespace(get_ocr_result_list=ocr)
    op.ctx.map_service=MapAreaService()
    op.ctx.map_service.reload()
    op.ctx.game_config.get_action_keys=lambda mode:{'move_'+a:('ds4_' if mode=='ds4' else 'xbox_')+'ls_'+b for a,b in [('a','left'),('d','right'),('w','up'),('s','down')]}
    return op,screen


def test_real_new_map_reads_selected_region_without_bottom_point_list():
    op,screen=fixture('map-counter-region','录像店','柜台')
    state=map_state(op,screen)
    assert state['selected']=='录像店'
    assert choose_area(op,screen).is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_real_visible_region_target_uses_dpad_and_verifies_next_frame():
    op,screen=fixture('bakery-region-target','澄辉坪','咖啡店')
    assert choose_area(op,screen).result==R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down',press_time=.12)
    for _ in range(2):assert not choose_area(op,screen).is_success
    assert choose_area(op,screen).is_fail
    assert op.ctx.controller.btn_press.call_count==3


@pytest.mark.parametrize('name,area,point',[('bakery-final-hover','布亚斯特城区','吼吼饼铺'),('map-counter-hover-real','录像店','柜台')])
def test_exact_point_name_and_visible_go_button_are_required(name,area,point):
    op,screen=fixture(name,area,point)
    assert choose_point(op,screen).is_success
    assert confirm_point(op,screen).result==R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a',press_time=.12)
    assert not confirm_point(op,screen).is_success
    assert not confirm_point(op,screen).is_success
    assert confirm_point(op,screen).is_fail


def test_wrong_point_never_receives_confirm():
    op,screen=fixture('bakery-final-hover','布亚斯特城区','柜台')
    assert confirm_point(op,screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_loading_only_advances_after_verified_destination_confirm():
    op,screen=fixture('map-counter-confirm','录像店','柜台')
    assert confirm_point(op,screen).is_fail
    op._background_go_requests=1
    assert confirm_point(op,screen).is_success
    op.ctx.controller.btn_press.assert_not_called()


def test_refused_confirmation_cannot_turn_a_missing_frame_into_arrival():
    op, screen = fixture('bakery-final-hover', '布亚斯特城区', '吼吼饼铺')
    op.ctx.controller.btn_press.return_value = False
    result = confirm_point(op, screen)
    assert result.is_fail and '未送达' in result.status
    assert not getattr(op, '_background_go_requests', 0)
    op.ctx.ocr_service.get_ocr_result_list = lambda **_: []
    assert confirm_point(op, np.zeros_like(screen)).is_fail
    assert op.ctx.controller.btn_press.call_count == 1


def test_refused_map_pan_drops_previous_motion_and_prediction():
    from src.navigation.map import steer_to
    op, _ = fixture('bakery-clear-icon', '布亚斯特城区', '吼吼饼铺')
    op.ctx.controller.btn_press.side_effect = [True, False]
    assert steer_to(op, {'point': ''}, 772, 550).result == R.RETRY
    assert op._background_expected_point and op._background_map_motion
    assert steer_to(op, {'point': ''}, 724, 550).is_fail
    assert not getattr(op, '_background_expected_point', None)
    assert not getattr(op, '_background_map_motion', None)


def test_legacy_map_requires_back_icon_before_full_screen_ocr():
    from zzz_od.operation.transport import Transport
    op, screen = fixture('map-counter-region', '录像店', '柜台')
    op.ctx.controller.background_mode = False
    op.ctx.ocr = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())
    assert not Transport.is_map_screen(op, screen)
    op.ctx.ocr.run_ocr.assert_not_called()
    op.round_by_find_area.return_value = op.round_success()
    op.ctx.ocr.run_ocr.return_value = {'录像店': [], '六分街': [], '澄辉坪': []}
    assert not Transport.is_map_screen(op, screen)
    op.ctx.ocr.run_ocr.return_value = {'录像店': [], '六分街': [], '六分街区': [], '柜台': []}
    assert not Transport.is_map_screen(op, screen)
    op.ctx.ocr.run_ocr.return_value['澄辉坪'] = []
    assert Transport.is_map_screen(op, screen)


def test_new_transport_drops_pending_focus_and_previous_point_prediction():
    op, _ = fixture('map-quick-nav', '录像店', '房间')
    op._quick_nav_pending_area = '录像店'
    op._quick_nav_refocuses = 3
    op._background_partner_seen = True
    op._background_expected_point = (1100, 220)
    op._background_map_stalls = 2
    op.handle_init()
    assert not any(k.startswith(('_background_', '_quick_nav_')) for k in vars(op))
    assert (op.area_name, op.tp_name) == ('录像店', '房间')


@pytest.mark.parametrize('channels', [3, 4])
def test_focus_mask_retains_strict_color_limits_on_strided_and_empty_inputs(channels):
    from src.navigation.common import focus_mask
    image = np.zeros((12, 18, channels), np.uint8)
    image[:, ::2, :3] = [(r, g, b) for r in (120, 121, 255)
                          for g, b in ((151, 99), (150, 99), (255, 100))]
    for part in (image, image[:, ::2], image[:0]):
        actual = focus_mask(part)
        expected = (part[..., 0] > 120) & (part[..., 1] > 150) & (part[..., 2] < 100)
        assert actual.dtype == np.bool_
        np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize('name', ['daily_coffee', 'daily_bakery', '3d_map_tp_icon_1'])
def test_map_icon_distances_match_masked_opencv_on_offset_crop(name):
    from src.navigation.map import _icon_distances, _template
    raw, mask = _template(name)
    height, width = raw.shape[:2]
    image = np.random.default_rng(42).integers(0, 256, (height + 28, width + 43, 3), dtype=np.uint8)
    image[-height:, -width:] = raw
    roi = image[6:, 7:]
    energy = np.square(roi, dtype=np.float32).sum(axis=2)
    actual = _icon_distances(roi, energy, raw, mask)
    expected = cv2.matchTemplate(roi, raw, cv2.TM_SQDIFF_NORMED, mask=mask)
    np.testing.assert_allclose(actual, expected, atol=2e-6)
    assert cv2.minMaxLoc(actual)[2] == (36, 22)
    assert _icon_distances(roi, energy, raw, np.zeros_like(mask)) is None
    assert _icon_distances(roi, energy, np.zeros_like(raw), mask) is None
    assert _icon_distances(roi[:4], energy[:4], raw, mask) is None


def test_no_valid_map_or_no_target_template_sends_no_move():
    op,screen=fixture('map-counter-region','录像店','未支持的传送点')
    assert choose_point(op,screen).result==R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.ocr_service.get_ocr_result_list=lambda **_:[]
    assert map_state(op,screen) is None
    assert choose_area(op,screen).result==R.RETRY
    assert choose_point(op,screen).result==R.RETRY
    assert confirm_point(op,screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_real_bakery_and_coffee_icons_match_correct_map_only():
    op,bakery=fixture('bakery-region-target','布亚斯特城区','吼吼饼铺')
    _,clear_bakery=fixture('bakery-clear-icon','布亚斯特城区','吼吼饼铺')
    _,street=fixture('map-counter-final','六分街','咖啡店')
    found=point_candidates(bakery,'吼吼饼铺')
    assert found and abs(found[0][0]-323)<10 and abs(found[0][1]-256)<10
    found=point_candidates(clear_bakery,'吼吼饼铺')
    assert found and abs(found[0][0]-772)<15 and abs(found[0][1]-550)<15
    assert not point_candidates(street,'吼吼饼铺')
    found=point_candidates(street,'咖啡店')
    assert found and abs(found[0][0]-943)<20 and abs(found[0][1]-453)<20
    assert not point_candidates(bakery,'咖啡店')
    assert not point_candidates(np.zeros_like(street),'咖啡店')


def test_portrait_with_speech_bubble_over_cafe_moves_cursor_but_never_confirms():
    op,screen=fixture('coffee-idle-map','六分街','咖啡店')
    # The sage barrel is not a cafe icon; the cup is hidden by a portrait whose
    # speech bubble is a second, overlapping circle (the live 2026-10-08 failure).
    assert not point_candidates(screen,'咖啡店')
    found=_coffee_occlusion_candidates(screen)
    assert len(found)==1 and abs(found[0][0]-520)<10 and abs(found[0][1]-460)<10
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0]=='xbox_ls_left'
    op.ctx.controller.btn_press.reset_mock()
    assert confirm_point(op,screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_portrait_occluded_cafe_uses_ramen_landmark_but_never_confirms():
    op, screen = fixture('coffee-map-fresh08', '六分街', '咖啡店')
    assert not point_candidates(screen, '咖啡店')
    assert choose_point(op, screen).result == R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_left'
    op.ctx.controller.btn_press.reset_mock()
    assert confirm_point(op, screen).is_fail
    op.ctx.controller.btn_press.assert_not_called()


def test_map_movement_leaves_slow_stick_when_fresh_frames_show_no_motion():
    op, screen = fixture('bakery-clear-icon', '布亚斯特城区', '吼吼饼铺')
    assert choose_point(op, screen).result == R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_slow_right'
    assert choose_point(op, screen).result == R.RETRY
    assert choose_point(op, screen).result == R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] == 'xbox_ls_right'
    assert op.ctx.controller.btn_press.call_args.kwargs['press_time'] >= .10
    op.ctx.controller.click.assert_not_called()


def test_real_zoomed_cafe_covers_both_occluded_and_visible_cup():
    occluded = cv2.cvtColor(cv2.imread(str(BASE/'coffee-occluded-zoom.png')), cv2.COLOR_BGR2RGB)
    visible = cv2.cvtColor(cv2.imread(str(BASE/'coffee-visible-zoom.png')), cv2.COLOR_BGR2RGB)
    candidates = _coffee_occlusion_candidates(occluded, focused_ramen=True)
    assert len(candidates) == 1
    assert abs(candidates[0][0]-428) < 5 and abs(candidates[0][1]-485) < 5
    candidates = point_candidates(visible, '咖啡店')
    assert candidates and abs(candidates[0][0]-285) < 10
    assert not _coffee_occlusion_candidates(np.zeros_like(occluded), focused_ramen=True)


def test_real_icon_search_moves_without_confirming_any_other_point():
    op,screen=fixture('bakery-clear-icon','布亚斯特城区','吼吼饼铺')
    result=choose_point(op,screen)
    assert result.result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0]=='xbox_ls_slow_right'
    assert .025<=op.ctx.controller.btn_press.call_args.kwargs['press_time']<=.24
    op.ctx.controller.click.assert_not_called()


def test_occluded_icon_uses_verified_map_zoom_with_bounded_attempts():
    op,screen=fixture('bakery-region-target','布亚斯特城区','吼吼饼铺')
    screen[80:955,40:1370]=0  # Simulate target symbols occluded while verified map UI remains.
    for _ in range(3):assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_count==3
    assert all(c.args==('xbox_rt',) for c in op.ctx.controller.btn_press.call_args_list)
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_count==3


def test_verified_map_return_is_bounded_and_uses_ds4_when_configured():
    op,screen=fixture('map-counter-hover-real','录像店','柜台')
    op.ctx.game_config.background_gamepad_type='ds4'
    for _ in range(4):assert return_from_map(op,screen).result==R.RETRY
    assert return_from_map(op,screen).is_fail
    assert op.ctx.controller.btn_press.call_count==4
    assert all(c.args==('ds4_circle',) for c in op.ctx.controller.btn_press.call_args_list)


def test_focused_neighbour_covering_target_keeps_steering_instead_of_zooming(monkeypatch):
    import src.navigation.map as navigation
    op,screen=fixture('bakery-clear-icon','布亚斯特城区','吼吼饼铺')
    state={'info':False,'detail':True,'title':'布亚斯特城区','point':'吼吼饼铺','can_go':False,'selected':None,'rows':[]}
    monkeypatch.setattr(navigation,'map_state',lambda op,screen: dict(state))
    found=[[(507.,220.,.9)]]
    monkeypatch.setattr(navigation,'point_candidates',lambda screen,point: found[0])
    assert choose_point(op,screen).result==R.RETRY  # Moves toward the icon (y axis: 320 px away).
    first=op.ctx.controller.btn_press.call_args.args[0]
    assert first=='xbox_ls_up'
    found[0]=[]
    state['point']='算枢广场'  # Cursor now rests on the neighbour; its focus marker hides the bakery.
    for _ in range(4):
        assert choose_point(op,screen).result==R.RETRY
    pressed=[c.args[0] for c in op.ctx.controller.btn_press.call_args_list[1:]]
    assert 'xbox_rt' not in pressed and pressed  # Steered toward the expected spot, did not zoom.
    assert pressed[0] in ('xbox_ls_left','xbox_ls_slow_left','xbox_ls_up','xbox_ls_slow_up')
    assert choose_point(op,screen).result==R.RETRY  # Dead reckoning is bounded; then the old zoom fallback.
    op.ctx.controller.click.assert_not_called()


def test_counter_room_pair_steers_to_the_targets_side_once_partner_is_named(monkeypatch):
    import src.navigation.map as navigation
    op,screen=fixture('bakery-clear-icon','录像店','房间')
    state={'info':False,'detail':True,'title':'录像店','point':'','can_go':False,'selected':None,'rows':[]}
    monkeypatch.setattr(navigation,'map_state',lambda op,screen: dict(state))
    found=[[(697.,683.,.9)]]  # Only the counter icon is visible; the room is cut off at the top.
    monkeypatch.setattr(navigation,'point_candidates',lambda screen,point: found[0])
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] in ('xbox_ls_down','xbox_ls_slow_down')  # Toward it at first.
    state['point']='柜台';found[0]=[]  # Focused counter no longer matches the template.
    for _ in range(3):
        assert choose_point(op,screen).result==R.RETRY
        assert op.ctx.controller.btn_press.call_args.args[0] in ('xbox_ls_up','xbox_ls_slow_up')
    state['point']='';found[0]=[(697.,700.,.9),(700.,180.,.8)]  # Counter below and room above both visible.
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] in ('xbox_ls_up','xbox_ls_slow_up')
    assert 'xbox_rt' not in [c.args[0] for c in op.ctx.controller.btn_press.call_args_list]
    found[0]=[(700.,560.,.8)]  # The room now sits just below centre: still tracked, not filtered away.
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] in ('xbox_ls_down','xbox_ls_slow_down','xbox_ls_left','xbox_ls_slow_left','xbox_ls_right','xbox_ls_slow_right')


def test_player_cone_over_the_target_icon_becomes_a_candidate(monkeypatch):
    import src.navigation.map as navigation
    op,screen=fixture('map-room-player-marker','录像店','房间')
    assert not point_candidates(screen,'房间')  # The room icon is covered by the player cone.
    marks=navigation._player_marker_candidates(screen)
    assert len(marks)==1 and abs(marks[0][0]-1095)<12 and abs(marks[0][1]-728)<12
    state={'info':False,'detail':False,'title':'录像店','point':'','can_go':False,'selected':None,'rows':[]}
    monkeypatch.setattr(navigation,'map_state',lambda op,screen: dict(state))
    assert choose_point(op,screen).result==R.RETRY
    assert op.ctx.controller.btn_press.call_args.args[0] in ('xbox_ls_right','xbox_ls_slow_right')  # Toward x≈1095.


def test_region_grid_selects_store_and_waits_for_verified_point_list():
    op, screen = fixture('map-quick-nav', '录像店', '房间')
    assert map_state(op, screen)['selected'] == '布亚斯特城区'
    assert choose_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_down', press_time=.12)
    # The next frame must show the new focus before another directional press.
    # Move only the controller outline on the real grid; retain its real OCR.
    from src.navigation.menus import focus_mask
    def focused_grid(col, row):
        frame = screen.copy()
        frame[focus_mask(frame)] = 0
        x0, x1, y0, y1 = 12 + 636 * col, 636 + 636 * col, 102 + 279 * row, 368 + 279 * row
        frame[y0:y1, x0-2:x0+10] = (170, 205, 45)
        frame[y0:y1, x1-10:x1+2] = (170, 205, 45)
        return frame
    for col, row, button in [(0, 1, 'xbox_dpad_down'), (0, 2, 'xbox_dpad_right'), (1, 2, 'xbox_a')]:
        assert choose_area(op, focused_grid(col, row)).result == R.RETRY
        assert op.ctx.controller.btn_press.call_args.args == (button,)
    # Highlighting the target card alone never completes area selection.
    assert op.ctx.controller.btn_press.call_count == 4
    selected_op, selected = fixture('quick-nav-video-store', '录像店', '房间')
    op.ctx.ocr_service = selected_op.ctx.ocr_service
    assert choose_area(op, selected).is_success
    assert op.ctx.controller.btn_press.call_count == 4
    assert choose_point(op, selected).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_dpad_right',)


def test_region_grid_without_unique_focus_or_target_never_sends_input():
    op, screen = fixture('map-quick-nav', '录像店', '房间')
    from src.navigation.menus import focus_mask
    screen[focus_mask(screen)] = 0
    assert choose_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()
    op.ctx.ocr_service.get_ocr_result_list = lambda **_: []
    assert choose_area(op, screen).result == R.RETRY
    assert return_from_map(op, screen) is None
    op.ctx.controller.btn_press.assert_not_called()


def test_verified_region_grid_can_return_without_selecting_destination():
    op, screen = fixture('map-quick-nav', '录像店', '房间')
    assert return_from_map(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)


def test_unchanged_region_grid_focus_stops_without_blind_search():
    op, screen = fixture('map-quick-nav', '录像店', '房间')
    for _ in range(3):
        assert choose_area(op, screen).result == R.RETRY
    assert choose_area(op, screen).is_fail
    assert op.ctx.controller.btn_press.call_count == 3


def test_region_grid_target_outline_does_not_accept_another_regions_points():
    op, screen = fixture('quick-nav-video-store', '录像店', '房间')
    original = op.ctx.ocr_service.get_ocr_result_list
    def stale_points(image, rect):
        return [SimpleNamespace(data='吼吼饼铺' if row.data == '房间' else row.data,
                                confidence=row.confidence, center=row.center)
                for row in original(image, rect)]
    op.ctx.ocr_service.get_ocr_result_list = stale_points
    assert choose_area(op, screen).result == R.RETRY
    op.ctx.controller.btn_press.assert_not_called()


def test_sixth_street_point_focus_survives_missing_bottom_edge():
    from src.navigation.map import quick_nav_state, quick_nav
    op, screen = fixture('qn-sixth', '六分街', '咖啡店')
    # The real rounded card has only five lit rows in the old eleven-row probe.
    # Losing its bottom edge must not turn point focus into another area confirm.
    screen[1060:1075] = 0
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['tiles'] if lit] == ['六分街']
    assert [name for name, _, lit in state['points'] if lit] == ['喵吉长官']
    assert choose_area(op, screen).is_success
    assert quick_nav(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_right', press_time=.12)
    assert op._quick_nav_chosen is None


def test_sixth_street_coffee_requires_new_point_focus_before_confirm():
    from src.navigation.map import quick_nav_state, quick_nav
    from src.navigation.common import focus_mask
    op, screen = fixture('qn-sixth', '六分街', '咖啡店')
    assert quick_nav(op, screen).result == R.WAIT
    # Move the real rounded outline, not the OCR label or the selected area tile.
    outline = focus_mask(screen)[938:1068, 70:361].copy()
    screen[938:1068, 70:361][outline] = 0
    screen[938:1068, 370:661][outline] = (170, 205, 45)
    assert [name for name, _, lit in quick_nav_state(op, screen)['points'] if lit] == ['咖啡店']
    assert quick_nav(op, screen).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_a',)
    assert op._quick_nav_chosen == '咖啡店'
    dialog_op, dialog = fixture('map-quick-nav-point', '六分街', '咖啡店')
    op.ctx.ocr_service = dialog_op.ctx.ocr_service
    assert quick_nav(op, dialog).result == R.WAIT
    assert op._quick_nav_confirms == 1


def test_area_confirmation_is_not_repeated_when_point_focus_is_unreadable():
    from src.navigation.map import quick_nav
    from src.navigation.common import focus_mask
    op, screen = fixture('qn-sixth', '六分街', '咖啡店')
    strip = screen[925:1075]
    strip[focus_mask(strip)] = 0
    assert quick_nav(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    assert quick_nav(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=.12)
    dialog_op, dialog = fixture('map-quick-nav-point', '六分街', '咖啡店')
    op.ctx.ocr_service = dialog_op.ctx.ocr_service
    assert quick_nav(op, dialog).result == R.WAIT
    assert op.ctx.controller.btn_press.call_args.args == ('xbox_b',)
    assert not getattr(op, '_quick_nav_confirms', 0)


def test_yellow_point_artwork_without_outline_never_becomes_point_focus():
    from src.navigation.map import quick_nav_state
    op, screen = fixture('qn-open', '六分街', '咖啡店')
    state = quick_nav_state(op, screen)
    assert [name for name, _, lit in state['tiles'] if lit] == ['布亚斯特城区']
    assert not any(lit for _, _, lit in state['points'])


def test_trust_marker_interrupting_point_outline_still_moves_to_coffee():
    from src.navigation.map import quick_nav_state, quick_nav
    op, screen = fixture('qn-trust-marker', '六分街', '咖啡店')
    assert [name for name, _, focused in quick_nav_state(op, screen)['points'] if focused] == ['拉面店']
    assert quick_nav(op, screen).result == R.WAIT
    op.ctx.controller.btn_press.assert_called_once_with('xbox_dpad_left', press_time=.12)
    assert op._quick_nav_chosen is None


def test_ignored_region_confirm_recovers_only_after_a_fresh_focus_change():
    from src.navigation.common import focus_mask
    from src.navigation.map import quick_nav
    op, screen = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    assert quick_nav(op, screen).result == R.WAIT
    for _ in range(3):
        assert quick_nav(op, screen).result == R.WAIT
    assert [call.args[0] for call in op.ctx.controller.btn_press.call_args_list] == [
        'xbox_a', 'xbox_dpad_right']

    # A fresh frame proves the directional press reached the neighbouring region.
    other = screen.copy()
    mask = focus_mask(other)
    other[:925][mask[:925]] = 0
    other[102:368, 646:658] = (170, 205, 45)
    other[102:368, 1262:1274] = (170, 205, 45)
    assert quick_nav(op, other).result == R.WAIT
    assert quick_nav(op, screen).result == R.WAIT
    assert [call.args[0] for call in op.ctx.controller.btn_press.call_args_list] == [
        'xbox_a', 'xbox_dpad_right', 'xbox_dpad_left', 'xbox_a']
    assert op._quick_nav_chosen is None


@pytest.mark.parametrize('name', ['weekly-detail-real', 'weekly-claim-focus', 'weekly-grid-green-focus',
                                'weekly-keyboard-mode'])
def test_weekly_reward_grid_is_not_classified_as_map_or_quick_navigation(name):
    from src.navigation.map import quick_nav_state
    from zzz_od.operation.transport import Transport

    op, screen = fixture(name, '澄辉坪', '随便观')
    op.ctx.ocr = SimpleNamespace(run_ocr=lambda _: {})
    op.round_by_find_area = lambda *args, **kwargs: SimpleNamespace(is_success=False)

    assert quick_nav_state(op, screen) is None
    assert map_state(op, screen) is None
    assert not Transport.is_map_screen(op, screen)

    nav_op, quick_nav = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    assert quick_nav_state(nav_op, quick_nav) is not None


def test_unreadable_point_focus_is_bounded_without_reconfirming_a_point():
    from src.navigation.map import quick_nav
    op, screen = fixture('qn-open', '布亚斯特城区', '吼吼饼铺')
    for _ in range(16):
        result = quick_nav(op, screen)
        if result.is_fail:
            break
    assert result.is_fail
    presses = [call.args[0] for call in op.ctx.controller.btn_press.call_args_list]
    assert presses.count('xbox_a') == 1
    assert presses.count('xbox_dpad_right') == 3
    assert op._quick_nav_chosen is None


@pytest.mark.parametrize('kind', ['gray', 'alpha', 'uint16'])
def test_unicode_map_template_preserves_imread_color_semantics(tmp_path, kind):
    from src.navigation.map import _read_color_template

    if kind == 'gray':
        image = np.array([[0, 64], [127, 255]], np.uint8)
    elif kind == 'alpha':
        image = np.array([[[10, 30, 80, 0], [40, 60, 200, 255]]], np.uint8)
    else:
        image = np.array([[[256, 32768, 65535], [1024, 4096, 16384]]], np.uint16)
    encoded = cv2.imencode('.png', image)[1]
    ascii_path = tmp_path / 'reference.png'
    unicode_path = tmp_path / '地图模板.png'
    ascii_path.write_bytes(encoded.tobytes())
    unicode_path.write_bytes(encoded.tobytes())
    expected = cv2.cvtColor(cv2.imread(str(ascii_path)), cv2.COLOR_BGR2RGB)
    actual = _read_color_template(unicode_path)
    np.testing.assert_array_equal(actual, expected)
    assert actual.dtype == np.uint8 and actual.shape[2] == 3


@pytest.mark.parametrize('contents', [None, b'', b'not an image'])
def test_missing_or_invalid_map_templates_are_not_candidates(tmp_path, contents):
    from src.navigation.map import _read_color_template

    path = tmp_path / '不可用.png'
    if contents is not None:
        path.write_bytes(contents)
    assert _read_color_template(path) is None


@pytest.mark.parametrize('prefetch', ['mock', 'tuple_mock', 'short', 'long', 'other_frame'])
def test_quick_nav_ignores_non_frame_bound_prefetch(monkeypatch, prefetch):
    import src.navigation.map as navigation

    screen = np.zeros((1, 1, 3), np.uint8)
    stale = {'dialog': False}
    values = {
        'mock': Mock(), 'tuple_mock': Mock(spec=tuple), 'short': (screen,),
        'long': (screen, stale, None), 'other_frame': (screen.copy(), stale),
    }
    op = Mock()
    if prefetch != 'mock':
        op._prefetched_quick_nav = values[prefetch]
    read = Mock(return_value=None)
    monkeypatch.setattr(navigation, 'quick_nav_state', read)
    assert navigation._get_quick_nav_state(op, screen) is None
    read.assert_called_once_with(op, screen)


@pytest.mark.parametrize('grid', [None, {'dialog': True, 'confirm_focused': True}])
def test_quick_nav_reuses_only_the_same_frames_real_tuple(monkeypatch, grid):
    import src.navigation.map as navigation

    screen = np.zeros((1, 1, 3), np.uint8)
    op = SimpleNamespace(_prefetched_quick_nav=(screen, grid))
    read = Mock(side_effect=AssertionError('同一帧不应重复快捷导航 OCR'))
    monkeypatch.setattr(navigation, 'quick_nav_state', read)
    assert navigation._get_quick_nav_state(op, screen) is grid
    assert navigation._get_quick_nav_state(op, screen, grid=None) is None
    read.assert_not_called()


@pytest.mark.parametrize('route', ['direct', 'choose_point'])
@pytest.mark.parametrize('name,area,point,button', [
    ('qn-sixth', '六分街', '咖啡店', 'xbox_dpad_right'),
    ('map-quick-nav-point', '澄辉坪', '随便观', 'xbox_a'),
    ('map-counter-region', '录像店', '柜台', 'xbox_start'),
    ('suibian-arrived', '澄辉坪', '随便观', None),
])
def test_quick_navigation_reads_each_frame_once_and_uses_its_own_state(
        monkeypatch, route, name, area, point, button):
    import src.navigation.map as navigation

    op, screen = fixture(name, area, point)
    if name == 'map-quick-nav-point':
        op._quick_nav_chosen = point
    if name == 'suibian-arrived' or (route == 'choose_point' and name == 'map-counter-region'):
        op._quick_nav_steps = 1
    read = Mock(wraps=navigation.quick_nav_state)
    monkeypatch.setattr(navigation, 'quick_nav_state', read)
    result = (navigation.quick_nav if route == 'direct' else navigation.choose_point)(op, screen)
    assert result.result == R.WAIT
    read.assert_called_once_with(op, screen)
    if button is None:
        op.ctx.controller.btn_press.assert_not_called()
    else:
        op.ctx.controller.btn_press.assert_called_once_with(button, press_time=.12)


def test_point_selection_on_a_normal_map_keeps_the_verified_target(monkeypatch):
    import src.navigation.map as navigation

    op, screen = fixture('bakery-final-hover', '布亚斯特城区', '吼吼饼铺')
    read = Mock(wraps=navigation.quick_nav_state)
    monkeypatch.setattr(navigation, 'quick_nav_state', read)
    assert navigation.choose_point(op, screen).is_success
    read.assert_called_once_with(op, screen)
    op.ctx.controller.btn_press.assert_not_called()


def test_map_template_permission_error_is_a_missing_candidate(tmp_path, monkeypatch):
    from pathlib import Path
    import src.navigation.map as navigation

    name = 'permission-denied-template'
    directory = tmp_path / 'assets' / 'template' / 'map' / name
    directory.mkdir(parents=True)
    raw = cv2.imencode('.png', np.full((3, 3, 3), 127, np.uint8))[1]
    (directory / 'raw.png').write_bytes(raw.tobytes())
    monkeypatch.setattr(navigation.os_utils, 'get_work_dir', lambda: str(tmp_path))
    original_exists = Path.exists

    def denied_for_mask(path):
        if path == directory / 'mask.png':
            raise PermissionError('access denied')
        return original_exists(path)

    monkeypatch.setattr(Path, 'exists', denied_for_mask)
    navigation._template.cache_clear()
    try:
        assert navigation._template(name) is None
    finally:
        navigation._template.cache_clear()

def test_choose_point_does_not_read_quick_nav_twice_when_grid_is_absent(monkeypatch):
    import src.navigation.map as navigation

    op, screen = fixture('bakery-final-hover', '布亚斯特城区', '吼吼饼铺')
    quick_read = Mock(return_value=None)
    map_read = Mock(return_value={
        'info': False, 'detail': True, 'title': '布亚斯特城区', 'point': '吼吼饼铺',
        'can_go': False, 'selected': None, 'rows': [],
    })
    monkeypatch.setattr(navigation, '_get_quick_nav_state', quick_read)
    monkeypatch.setattr(navigation, 'map_state', map_read)
    assert navigation.choose_point(op, screen).is_success is False
    quick_read.assert_called_once_with(op, screen)
    map_read.assert_called_once_with(op, screen)
