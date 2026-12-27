import cv2
import numpy as np
import pytest
from zzz_od.auto_battle.battle_presence import find_enemy_direction_arrow


def arrow_frame(color=(255,35,25), location=(220,540), outlined=True):
    screen=np.full((1080,1920,3),150,np.uint8)
    x,y=location
    shape=np.array([[x-15,y],[x+10,y-12],[x+10,y+12]],np.int32)
    if outlined:
        cv2.polylines(screen,[shape],True,(20,20,20),7)
    cv2.fillPoly(screen,[shape],color)
    return screen


def test_outlined_red_outward_arrow_is_a_candidate():
    assert find_enemy_direction_arrow(arrow_frame()) is not None

@pytest.mark.parametrize('right', [False, True])
def test_outward_arrows_touching_real_screen_edges_are_kept(right):
    screen = np.full((1080, 1920, 3), 150, np.uint8)
    x, y = (15, 540) if not right else (1905, 540)
    if right:
        shape = np.array([[x + 15, y], [x - 10, y - 12], [x - 10, y + 12]], np.int32)
    else:
        shape = np.array([[x - 15, y], [x + 10, y - 12], [x + 10, y + 12]], np.int32)
    cv2.polylines(screen, [shape], True, (20, 20, 20), 7)
    cv2.fillPoly(screen, [shape], (255, 35, 25))
    assert find_enemy_direction_arrow(screen) is not None


@pytest.mark.parametrize('color,location,outline', [
    ((255,160,0),(220,540),True), # Yellow objective arrows.
    ((255,35,25),(220,540),False), # Particle triangles without HUD outline.
    ((255,35,25),(960,540),True), # Central damage effects.
    ((255,35,25),(1750,220),True), # Mission UI.
])
def test_non_enemy_triangles_are_rejected(color,location,outline):
    assert find_enemy_direction_arrow(arrow_frame(color,location,outline)) is None


def test_triangle_pointing_toward_center_is_not_an_offscreen_indicator():
    screen=arrow_frame()
    screen[:,160:280]=150
    shape=np.array([[235,540],[210,528],[210,552]],np.int32)
    cv2.polylines(screen,[shape],True,(20,20,20),7)
    cv2.fillPoly(screen,[shape],(255,35,25))
    assert find_enemy_direction_arrow(screen) is None


def test_recorded_npc_crossed_swords_badge_is_not_an_enemy_arrow():
    from pathlib import Path
    screen=cv2.imread(str(Path(__file__).parent/'fixtures/lost_void/npc_route_badge_no_enemy.png'))
    assert screen is not None
    assert find_enemy_direction_arrow(cv2.cvtColor(screen,cv2.COLOR_BGR2RGB)) is None


@pytest.mark.parametrize('row,x,y,visible', [
    (0, 683, 774, True),   # 城郊坡道，左侧受击提示
    (1, 678, 814, True),
    (2, 1270, 733, True),  # 右侧提示
    (3, 774, 733, False),  # 伤害数字
    (4, 537, 707, False),  # 随便观屋檐
    (5, 678, 773, False),  # 灰色未激活
])
def test_flashing_arrow_from_gameplay(row, x, y, visible):
    from pathlib import Path

    fixture = Path(__file__).parent / 'fixtures/bagel/screens/wind_enemy_crops.png'
    crops = cv2.imdecode(np.fromfile(fixture, np.uint8), cv2.IMREAD_COLOR)
    tile = crops[row * 64:(row + 1) * 64]
    screen = np.zeros((1080, 1920, 3), np.uint8)
    screen[y - 16:y + 48, x - 18:x + 62] = cv2.cvtColor(tile, cv2.COLOR_BGR2RGB)
    found = find_enemy_direction_arrow(screen)
    if visible:
        assert found and found['rect'][:2] == [x, y]
        # 在原地把箭头反向，保留色彩和描边。
        screen[y - 16:y + 48, x - 18:x + 62] = cv2.cvtColor(tile[:, ::-1], cv2.COLOR_BGR2RGB)
        assert find_enemy_direction_arrow(screen) is None
    else:
        assert found is None
