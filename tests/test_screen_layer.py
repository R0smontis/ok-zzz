# -*- coding: utf-8 -*-
"""画面/模板识别层移植验证。"""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from onedragon.base.screen import screen_utils
from onedragon.base.screen.screen_area import ScreenArea
from onedragon.base.screen.screen_loader import ScreenContext


def test_screen_mark_template_filters_before_ocr_without_changing_config(monkeypatch):
    text = ScreenArea(text='快捷导航', id_mark=True)
    icon = ScreenArea(template_id='back', id_mark=True)
    info = SimpleNamespace(area_list=[text, icon])
    result = screen_utils.FindAreaResultEnum
    match = Mock(side_effect=[result.FALSE, result.TRUE, result.FALSE, result.TRUE, result.TRUE])
    monkeypatch.setattr(screen_utils, 'find_area_in_screen', match)
    assert not screen_utils.is_target_screen(None, None, screen_info=info)
    match.assert_called_once_with(None, None, icon, True)
    assert not screen_utils.is_target_screen(None, None, screen_info=info)
    assert screen_utils.is_target_screen(None, None, screen_info=info)
    assert info.area_list == [text, icon]
    info.area_list = [ScreenArea(id_mark=True), ScreenArea(text='详情')]
    assert not screen_utils.is_target_screen(None, None, screen_info=info)


def test_same_current_and_previous_screen_checked_only_once(monkeypatch):
    loader = ScreenContext()
    loader.screen_info_map['菜单'] = SimpleNamespace(area_list=[])
    loader.current_screen_name = loader.last_screen_name = '菜单'
    match = Mock(return_value=False)
    monkeypatch.setattr(screen_utils, 'is_target_screen', match)
    assert screen_utils.get_match_screen_name(SimpleNamespace(screen_loader=loader), None) is None
    match.assert_called_once()


def test_stale_history_and_inactive_neighbors_do_not_block_active_screen(monkeypatch):
    loader = ScreenContext()
    loader.current_screen_name, loader.last_screen_name = '已移除', '起点'
    for name, targets in [('起点', ['中间页']), ('中间页', ['起点', '终点']), ('终点', [])]:
        info = SimpleNamespace(screen_name=name, app_id='本应用' if name == '终点' else '其他',
                               area_list=[ScreenArea(goto_list=targets)])
        loader.screen_info_map[name] = info
        loader.screen_info_list.append(info)
    loader._global_screen_names = {'全局'}
    loader.enter_scope('本应用')
    match = Mock(return_value=True)
    monkeypatch.setattr(screen_utils, 'is_target_screen', match)
    assert screen_utils.get_match_screen_name(SimpleNamespace(screen_loader=loader), None) == '终点'
    match.assert_called_once()
    assert match.call_args.kwargs['screen_info'].screen_name == '终点'



def test_screen_data_loaded(ctx):
    """一条龙 80 个画面 YAML 应全部加载。"""
    assert len(ctx.screen_loader.screen_info_list) >= 79


def test_get_battle_area(ctx):
    """战斗画面按键区域应可解析（1920x1080 坐标系）。"""
    area = ctx.screen_loader.get_area('战斗画面', '按键-普通攻击')
    assert area is not None
    assert area.rect.width > 0 and area.rect.height > 0


def test_template_closed_loop_match(ctx):
    """把真实模板贴进合成帧，模板匹配应找回其位置。"""
    sub_dir, template_id = 'battle', 'btn_dodge'
    info = ctx.template_loader.load_template(sub_dir, template_id)
    assert info is not None, 'btn_dodge 模板应存在'
    tpl = info.get_image('raw')
    assert tpl is not None and tpl.size > 0

    frame = np.full((1080, 1920, 3), 40, dtype=np.uint8)
    expect_x, expect_y = 960, 800
    h, w = tpl.shape[:2]
    frame[expect_y:expect_y + h, expect_x:expect_x + w] = tpl

    result = ctx.tm.match_template(frame, sub_dir, template_id, threshold=0.8)
    assert result.max is not None, '应匹配到贴图位置'
    best = result.max
    assert abs(best.x - expect_x) <= 3
    assert abs(best.y - expect_y) <= 3
