"""回放录像 B 的两处城郊撤离站位、倒计时和结算。

原片为键鼠单行提示。仅复制 [120:248, 917:1044] 小地图和 [283:510, 768:999]
交互区至原生 1152×720 黑底，保留缩放插值边缘。倒计时和结算保留标准化后的
标题、地图及继续区域，不含 UID。文件名中的数字为录像秒数。
"""
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from src.navigation.bagel import result_continue_visible
from test_bagel_entry_navigation import FIXTURES, _operation, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.extract import BagelExtract, anchor_prompt_visible
from zzz_od.application.bagel.operation.exit import BagelExit
from zzz_od.application.bagel.operation.wait_warehouse import BagelWaitWarehouse
from zzz_od.application.bagel.route.anchor_return import AnchorReturn
from zzz_od.application.bagel.route.route_model import BEACON, EXTRACT, BagelRoute, BagelRoutePoint
from zzz_od.application.bagel.route.route_store import BagelRouteStore
from zzz_od.application.bagel.vision.map_locator import (
    CROSS_MAP_SCORE, MultiMapLocator, crop_minimap, load_map_locators,
)
from zzz_od.application.bagel.vision.prompt_list import prompt_highlights


@pytest.fixture(scope='module')
def anchor_assets():
    screens = ScreenContext()
    screens.reload()
    return screens, load_map_locators()


@pytest.mark.parametrize('second, layer_name, x, y', [
    (1264, '城郊幻境/Custom3', 205, 203),
    (2314, '城郊幻境/05_1_0', 935, 661),
])
def test_recovery_relocalizes_real_frame_and_rejects_far_endpoint(anchor_assets, second, layer_name, x, y):
    screens, layers = anchor_assets
    ctx = _operation('困难').ctx
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.screen_loader = screens
    screen = normalize_bgr(cv2.imread(str(FIXTURES / f'anchor-b-{second}.png')))

    def locate(offset):
        route = BagelRoute('test', '测试', 'north', points=[
            BagelRoutePoint(x, y, layer_name, BEACON), BagelRoutePoint(x + offset, y, layer_name, EXTRACT),
        ])
        return AnchorReturn.from_route(route, layers)._locate(ctx, screen)

    assert locate(5)[:2] == ((x, y), 5)
    assert locate(20) is None
    ctx.controller.btn_press.assert_not_called()


@pytest.mark.parametrize('frames', [(37950, 37953), (37950, 37954), (69412, 69414, 69417, 69431)])
def test_anchor_fade_keeps_the_same_hold_until_countdown(real_ocr, frames):
    # 录像 B 连续时段的实际提示与倒计时区域，按原帧号抽样。此时两者会短暂重叠。
    ctx = _operation('困难').ctx
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.ocr_service = OcrService(real_ocr)
    op = BagelExtract(ctx)
    op._after_round_wait = Mock()
    with np.load(FIXTURES / 'anchor-overlap-b.npz', allow_pickle=False) as samples:
        for n in frames:
            op.last_screenshot_time = n / 30
            frame = np.zeros((1080, 1920, 3), np.uint8)
            frame[430:760, 1285:1660] = samples[f'prompt_{n}']
            frame[150:300, 700:1220] = samples[f'title_{n}']
            op.last_screenshot = frame
            assert anchor_prompt_visible(ctx, frame)
            result = op.hold_anchor()
            if n != frames[-1]:
                assert op._hold_started is not None, result.status
                ctx.controller.btn_release.assert_not_called()
    assert result.status == '倒计时已出现'
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=None)
    ctx.controller.btn_release.assert_called_once_with('xbox_a')
    # 首次观察就已经激活时不能再开始一次长按。
    resumed = BagelExtract(ctx)
    resumed.last_screenshot_time, resumed.last_screenshot = n / 30, frame
    assert resumed.hold_anchor().status == '倒计时已出现'
    ctx.controller.btn_press.assert_called_once()
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('second, place, layer_name, position', [
    (1264, '风蚀公路', '城郊幻境/Custom3', (205, 203)),
    (2314, '巴哈姆特仓库', '城郊幻境/05_1_0', (935, 661)),
])
def test_anchor_position_and_prompt_on_same_frame(
    anchor_assets, real_ocr, second, place, layer_name, position,
):
    screens, layers = anchor_assets
    native = cv2.imread(str(FIXTURES / f'anchor-b-{second}.png'))
    assert native is not None and native.shape == (720, 1152, 3)
    screen = normalize_bgr(native)
    # 只借用后台模式的 16∶10 小地图补偿，无控制器和输入设备。
    geometry = FrameGeometry(native.shape[1], native.shape[0])
    ctx = SimpleNamespace(
        controller=SimpleNamespace(background_mode=True, frame_geometry=geometry.snapshot()),
        ocr_service=OcrService(ocr_matcher=real_ocr),
    )
    locator = MultiMapLocator(layers)
    locator.lock_map('城郊幻境')
    minimap = screens.get_area('贝果-局内', '定位小地图').pc_rect
    result = locator.locate(crop_minimap(ctx, screen, minimap))
    assert result is not None
    layer, score, center = result
    assert (layer.name, center) == (layer_name, position)
    assert score >= CROSS_MAP_SCORE

    assert prompt_highlights(screen, geometry.snapshot()) == ([589], True)
    assert anchor_prompt_visible(ctx, screen)
    prompt = screens.get_area('贝果-局内', '交互提示').pc_rect
    rows = ctx.ocr_service.get_ocr_result_list(image=screen, rect=prompt)
    assert any(place in row.data for row in rows), [row.data for row in rows]

    # 在同一站位去掉提示，单凭小地图不能触发撤离。
    without_prompt = screen.copy()
    without_prompt[prompt.y1:prompt.y2, prompt.x1:prompt.x2] = 0
    assert not anchor_prompt_visible(ctx, without_prompt)


@pytest.mark.parametrize('background', [True, False])
@pytest.mark.parametrize('conflict', ['different_row', 'both_layouts', 'two_shifted_rows'])
def test_anchor_rejects_conflicting_highlights_with_only_one_ocr_row(anchor_assets, real_ocr, background, conflict):
    """保留原帧的 OCR 识别结果，另行构造选中其他行或多行高亮的冲突。"""
    screens, _ = anchor_assets
    screen = normalize_bgr(cv2.imread(str(FIXTURES / 'anchor-b-2314.png')))
    prompt = screens.get_area('贝果-局内', '交互提示').pc_rect
    rows = OcrService(real_ocr).get_ocr_result_list(image=screen, rect=prompt)
    assert len(rows) == 1 and '巴哈姆特仓库' in rows[0].data
    geometry = FrameGeometry(1152, 720).snapshot()
    ctx = SimpleNamespace(
        controller=SimpleNamespace(background_mode=background, frame_geometry=geometry),
        ocr_service=SimpleNamespace(get_ocr_result_list=Mock(return_value=rows)),
    )
    assert anchor_prompt_visible(ctx, screen)
    if conflict == 'both_layouts':
        # 标准列的高亮对准锚点，再添一行偏移高亮。
        screen[445:535] = screen[545:635]
        pad = normalize_bgr(cv2.imread(str(FIXTURES / 'p3-run-prompt.png')))
        screen[545:635] = pad[545:635]
    else:
        screen[445:535] = screen[545:635]
        if conflict == 'different_row':
            screen[545:635] = 0
    centers, shifted = prompt_highlights(screen, geometry)
    assert shifted and len(centers) == (1 if conflict == 'different_row' else 2)
    assert not anchor_prompt_visible(ctx, screen)


@pytest.mark.parametrize('start,countdown,result', [(1264, 1266, 1271), (2314, 2315, 2319)])
def test_replay_anchor_through_victory(real_ocr, start, countdown, result):
    ctx = _operation('困难').ctx
    ctx.controller.background_mode = False
    ctx.controller.action_keys = {'interact': 'f'}
    ctx.controller.frame_geometry = FrameGeometry(1152, 720).snapshot()
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = BagelExtract(ctx)
    op._after_round_wait = Mock()
    op.round_by_find_area = Mock(return_value=op.round_retry())

    def show(stamp):
        op.last_screenshot_time = stamp
        op.last_screenshot = normalize_bgr(cv2.imread(str(FIXTURES / f'anchor-b-{stamp}.png')))

    show(start)
    assert op.hold_anchor().status == '已按住撤离锚点，等待倒计时'
    show(countdown)
    assert op.hold_anchor().status == '倒计时已出现'
    show(result)
    assert op.wait_countdown().status == '撤离成功'
    assert result_continue_visible(op, op.last_screenshot)
    ctx.controller.btn_press.assert_called_once_with('f', press_time=None)
    ctx.controller.btn_release.assert_called_once_with('f')
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('point, position, ready', [
    ('away', (933, 677), False), ('edge', (930, 676), True), ('anchor', (926, 675), True),
])
def test_live_warehouse_stairs_endpoint_and_interaction_zone(
    real_ocr, anchor_assets, tmp_path, point, position, ready,
):
    screens, layers = anchor_assets
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.ocr_service = OcrService(real_ocr)
    frame = np.zeros((1080, 1920, 3), np.uint8)
    with np.load(FIXTURES / 'warehouse-stairs-live.npz', allow_pickle=False) as data:
        frame[190:425, 1510:1760] = data[point + '_mini']
        frame[430:760, 1150:1700] = data[point + '_prompt']
    rect = screens.get_area('贝果-局内', '定位小地图').pc_rect
    loc = MultiMapLocator(layers)
    loc.lock_map('城郊幻境')
    layer, _, center = loc.locate(crop_minimap(ctx, frame, rect))
    assert layer.name == '城郊幻境/05_1_0' and center == position
    assert anchor_prompt_visible(ctx, frame) is ready
    if point == 'anchor':
        routes, _ = BagelRouteStore(None, data_dir=tmp_path).load_routes()
        stairs = [r for r in routes if r.route_id.endswith('楼梯撤离') and r.source == 'default']
        assert len(stairs) >= 5
        for route in stairs:
            end = route.points[-1]
            assert end.kind == EXTRACT and end.layer == layer.name and (end.x, end.y) == center


def test_live_warehouse_pad_anchor_and_victory(real_ocr, anchor_assets):
    screens, layers = anchor_assets
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.ocr_service = OcrService(real_ocr)
    op = BagelExtract(ctx)
    op._after_round_wait = Mock()
    with np.load(FIXTURES / 'warehouse-pad-live.npz') as data:
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[190:425, 1510:1760] = data['mini']
        frame[430:760, 1150:1700] = data['prompt']
        rect = screens.get_area('贝果-局内', '定位小地图').pc_rect
        loc = MultiMapLocator(layers)
        loc.lock_map('城郊幻境')
        layer, _, center = loc.locate(crop_minimap(ctx, frame, rect))
        # 另一局在提示区边缘也能长按。楼梯路线以新实测的提示区内部为终点。
        assert layer.name == '城郊幻境/05_1_0' and center == (931, 678)
        op.last_screenshot, op.last_screenshot_time = frame, 1
        assert op.hold_anchor().status == '已按住撤离锚点，等待倒计时'
        # OcrService 按图像对象缓存。不同帧不能在同一张已识别的数组上改像素。
        frame = np.zeros_like(frame)
        frame[150:300, 700:1220] = data['timer']
        op.last_screenshot = frame
        op.last_screenshot_time = 3
        assert op.hold_anchor().status == '倒计时已出现'
        ctx.controller.btn_release.assert_called_once_with('xbox_a')
        frame = np.zeros_like(frame)
        op.last_screenshot = frame
        frame[80:255, 690:1220] = data['title']
        frame[635:815, 500:1020] = data['area']
        frame[883:1000, 815:1100] = data['go']
        op.last_screenshot_time = 8
        assert op.wait_countdown().status == '撤离成功'
        assert result_continue_visible(op, frame)


def test_damaged_sale_cancel_requires_live_title_and_buttons_then_waits_for_warehouse(real_ocr, anchor_assets):
    ctx = _operation('常规').ctx
    ctx.controller.frame_geometry = FrameGeometry(1920, 1080).snapshot()
    ctx.screen_loader = anchor_assets[0]
    ctx.ocr_service = OcrService(real_ocr)
    ctx.run_context.is_context_running = True
    op = BagelWaitWarehouse(ctx)
    op._after_round_wait = Mock()
    frame = np.zeros((1080, 1920, 3), np.uint8)
    with np.load(FIXTURES / 'warehouse-pad-live.npz') as data:
        frame[286:364, 654:1256] = data['damaged']
        op.last_screenshot, op.last_screenshot_time = frame, 1
        assert not op.wait_warehouse().is_success
        ctx.controller.btn_press.assert_not_called()
        buttons_only = np.zeros_like(frame)
        buttons_only[778:872, 640:1270] = data['buttons']
        op.last_screenshot, op.last_screenshot_time = buttons_only, 2
        assert not op.wait_warehouse().is_success
        ctx.controller.btn_press.assert_not_called()
        op.last_screenshot = frame = np.zeros_like(buttons_only)
        frame[286:364, 654:1256] = data['damaged']
        frame[778:872, 640:1270] = data['buttons']
    exit_op = BagelExit(ctx, settlement_only=True)
    exit_op.last_screenshot = frame
    assert exit_op.open_menu().status == '已到结算提示'
    assert exit_op.wait_result().is_success
    for stamp in (3, 3, 4):
        op.last_screenshot_time = stamp
        assert not op.wait_warehouse().is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    with np.load(FIXTURES / 'warehouse-pad-live.npz') as data:
        credit = np.zeros_like(frame)
        credit[402:805, 520:1385] = data['credit']
        reward = np.zeros_like(frame)
        reward[402:486, 770:1150] = data['reward_title']
        reward[681:849, 806:1115] = data['reward_footer']
    for stamp, region in [(5, np.s_[479:530]), (6, np.s_[668:711])]:
        partial = credit.copy()
        partial[region] = 0
        op.last_screenshot, op.last_screenshot_time = partial, stamp
        assert not op.wait_warehouse().is_success
    ctx.controller.btn_press.assert_called_once_with('xbox_b', press_time=.12)
    op.last_screenshot = credit
    for stamp in (7, 8):
        op.last_screenshot_time = stamp
        assert not op.wait_warehouse().is_success
    op.last_screenshot = reward
    for stamp in (9, 10):
        op.last_screenshot_time = stamp
        assert not op.wait_warehouse().is_success
    op.last_screenshot = normalize_bgr(cv2.imread(str(FIXTURES / 'p9-run-warehouse-169.png')))
    for stamp in (11, 11.5, 12):
        op.last_screenshot_time = stamp
        assert op.wait_warehouse().is_success == (stamp == 12)
    assert [c.args[0] for c in ctx.controller.btn_press.call_args_list] == ['xbox_b', 'xbox_a', 'xbox_a']
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('phase', ['countdown', 'blackout'])
def test_anchor_transition_only_waits_for_a_new_result(real_ocr, phase):
    """键鼠录像局部配模拟 Xbox 控制器，过渡黑屏和目标再次可见由测试构造。"""
    ctx = _operation('困难').ctx
    ctx.run_context.is_context_stop = ctx.run_context.is_context_pause = False
    ctx.dismiss_info_popup = None
    ctx.ocr_service = OcrService(ocr_matcher=real_ocr)
    op = BagelExtract(ctx)
    op.need_check_game_win = False
    op._after_round_wait = Mock()
    op.after_operation_done = Mock()

    def frame(second):
        return normalize_bgr(cv2.imread(str(FIXTURES / f'anchor-b-{second}.png')))

    prompt = frame(1264)
    transition = np.zeros_like(prompt) if phase == 'blackout' else frame(1266)
    if phase == 'countdown':
        # 2314.5 秒出现过右侧锚点提示和顶部倒计时重叠，这里用另一站的局部复现。
        transition[440:740, 1285:1660] = prompt[440:740, 1285:1660]
        assert anchor_prompt_visible(ctx, transition)
    ctx.controller.screenshot.side_effect = [
        (1, prompt), (2, transition), (3, prompt.copy()), (4, frame(1271)),
    ]
    result = op.execute()
    assert result.success and result.status == '撤离成功'
    assert ctx.controller.screenshot.call_count == 4
    ctx.controller.btn_press.assert_called_once_with('xbox_a', press_time=None)
    ctx.controller.btn_release.assert_called_once_with('xbox_a')
    ctx.controller.interact.assert_not_called()
    ctx.controller.click.assert_not_called()
