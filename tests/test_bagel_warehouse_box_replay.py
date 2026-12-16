"""录像 B 的交互区原始裁剪，帧号从 0 开始。仅借用后台 16:10 的画面几何。"""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.screen.screen_loader import ScreenContext
from src.runtime.frame_geometry import FrameGeometry, normalize_bgr
from test_bagel_entry_navigation import FIXTURES, real_ocr  # noqa: F401
from zzz_od.application.bagel.operation.extract import anchor_prompt_visible
from zzz_od.application.bagel.operation.store import BagelStoreSafe
from zzz_od.application.bagel.vision.prompt_list import PromptFrame, PromptRow, PromptSelection
from zzz_od.application.bagel.vision.slots import locate_result_centers


_FRAMES = (55600, 55605, 63371, 63372, 63447, 63759, 64113, 64119)


def _screen(index):
    parts = cv2.imread(str(FIXTURES / 'warehouse-box-b.png'))
    native = np.zeros((720, 1152, 3), np.uint8)
    native[351:436, 780:984] = np.split(parts, len(_FRAMES))[_FRAMES.index(index)]
    return normalize_bgr(native)


@pytest.fixture
def ctx(real_ocr):
    return SimpleNamespace(
        controller=SimpleNamespace(background_mode=True, frame_geometry=FrameGeometry(1152, 720).snapshot()),
        ocr_service=OcrService(real_ocr),
    )


def test_two_distinct_frames_identify_an_ordinary_box(ctx):
    selection = PromptSelection()
    for index in (64113, 64119):
        frame = PromptFrame(ctx, _screen(index), index / 30)
        assert frame.selected == PromptRow(589, 'box', '古怪卜卜箱')
        assert frame.step_toward('box') == 0
        assert selection.observe(frame) == (index == 64119)


def test_echo_container_before_during_and_after_search(ctx):
    # 第 24030、24036 帧是未搜查提示。第 25110、25200 帧是后续搜查面板与完成提示。
    with np.load(FIXTURES / 'echo-b.npz') as data:
        selection = PromptSelection()
        for stamp, crop in zip((24030, 24036, 25200), data['prompts'], strict=True):
            native = np.zeros((720, 1152, 3), np.uint8)
            native[351:436, 780:984] = crop
            frame = PromptFrame(ctx, normalize_bgr(native), stamp / 30)
            searched = stamp == 25200
            assert frame.selected == PromptRow(589, 'searched' if searched else 'box', '残响容器')
            assert frame.step_toward('box') == (None if searched else 0)
            assert selection.observe(frame) == (stamp == 24036)
        native = np.zeros((720, 1152, 3), np.uint8)
        native[70:380, 746:1110] = data['panel']
        native[530:658, 105:440] = data['slots']
    ctx.screen_loader = ScreenContext()
    ctx.screen_loader.reload()
    op = BagelStoreSafe(ctx)
    op.last_screenshot = normalize_bgr(native)
    assert op._has('搜查容器标题')
    assert op._search_ready() and op._result_rows() == 2
    assert len(locate_result_centers(op.last_screenshot, 2)) == 10


def test_single_paper_box_highlight_and_searched_box_are_not_a_stable_target(ctx):
    selection = PromptSelection()
    for index, row in ((63371, PromptRow(589, 'box', '纸箱')), (63372, None),
                       (63447, PromptRow(589, 'searched', '纸箱')), (63759, None)):
        frame = PromptFrame(ctx, _screen(index), index / 30)
        assert frame.selected == row
        assert not selection.observe(frame)
        if index != 63371:
            assert frame.step_toward('box') is None
        if index == 63759:
            assert frame.text_at(590) == '文件柜'


@pytest.mark.parametrize('index', [55600, 55605])
def test_rift_shares_the_box_icon_but_is_not_interactable(ctx, index):
    frame = PromptFrame(ctx, _screen(index), index / 30)
    assert frame.icon_near('interact_icon', 590)
    assert frame.text_at(590) == '裂隙·通往风蚀公路'
    if index == 55600:
        assert frame.selected == PromptRow(589, 'unknown', '裂隙·通往风蚀公路')
    else:
        assert frame.selected is None
    for kind in ('door', 'box', 'pickup'):
        assert frame.step_toward(kind) is None


@pytest.mark.parametrize('stamp', [1264, 2314])
def test_anchor_remains_exclusive_to_extract(ctx, stamp):
    screen = normalize_bgr(cv2.imread(str(FIXTURES / f'anchor-b-{stamp}.png')))
    assert anchor_prompt_visible(ctx, screen)
    frame = PromptFrame(ctx, screen, stamp)
    assert frame.selected.kind == 'unknown'
    assert frame.step_toward('pickup') is frame.step_toward('box') is None


def test_tall_original_pad_layout_still_recognizes_support_supplies(ctx):
    ctx.controller.frame_geometry = FrameGeometry(3024, 1898).snapshot()
    screen = normalize_bgr(cv2.imread(str(FIXTURES / 'p3-run-prompt.png')))
    assert PromptFrame(ctx, screen, 1).selected == PromptRow(589, 'unknown', '助战物资')


def test_disagreeing_pad_and_shifted_highlights_do_not_select_a_row(ctx):
    screen = _screen(64119)
    pad = normalize_bgr(cv2.imread(str(FIXTURES / 'p3-run-prompt.png')))
    screen[445:535, 1300:1640] = pad[545:635, 1300:1640]
    frame = PromptFrame(ctx, screen, 1)
    assert frame.center is None and frame.rows == []


def test_missing_icon_in_shifted_layout_never_becomes_loot(ctx):
    frame = PromptFrame(ctx, _screen(64119), 1)
    frame.icon_near = lambda *_: False
    frame.text_at = lambda _: '纳米纤维×3'
    assert frame.selected.kind == 'unknown'


@pytest.mark.parametrize('background,source', [(True, [1920, 1080]), (False, [1152, 720])])
def test_shifted_layout_limited_to_background_tall_frame(ctx, background, source):
    ctx.controller.background_mode = background
    ctx.controller.frame_geometry = {'source': source}
    assert PromptFrame(ctx, _screen(64119), 1).selected is None
