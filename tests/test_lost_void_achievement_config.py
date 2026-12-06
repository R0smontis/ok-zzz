"""成就模式样例必须优先推进战略、武备和藏品收集。"""
from pathlib import Path
from types import SimpleNamespace

import yaml

from onedragon.base.geometry.rectangle import Rect
from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext


CONFIG_PATH = Path(__file__).parents[1] / 'config' / 'lost_void_challenge' / '默认-成就模式.sample.yml'
STRATEGY_PATH = Path(__file__).parents[1] / 'assets' / 'game_data' / 'hollow_zero' / 'lost_void' / 'lost_void_investigation_strategy.yml'

def load_achievement_config():
    return yaml.safe_load(CONFIG_PATH.read_text(encoding='utf-8'))

def load_strategy_names():
    return {item['strategy_name'] for item in yaml.safe_load(STRATEGY_PATH.read_text(encoding='utf-8'))}


def test_achievement_strategy_is_known_to_runtime_catalog():
    config = load_achievement_config()
    assert config['investigation_strategy'] in load_strategy_names()


def test_achievement_sample_prioritizes_progression_and_safe_resources():
    config = load_achievement_config()

    assert config['region_type_priority'][:6] == [
        '战斗-武备', '战斗-鸣徽', '挑战-无伤', '挚交会谈', '邦布商店', '战斗-硬币',
    ]
    assert config['chase_new_mode'] is True
    assert config['artifact_priority_new'] is True
    assert config['store_blood'] is False


def test_route_selection_uses_progression_priority_before_rightmost_fallback():
    context = object.__new__(LostVoidContext)
    context.challenge_config = SimpleNamespace(
        region_type_priority=load_achievement_config()['region_type_priority'])
    context.had_interacted_ophelia_on_current_level = False

    gear_left = SimpleNamespace(target_name_list=['战斗-武备'], entire_rect=Rect(100, 0, 200, 100))
    gear_right = SimpleNamespace(target_name_list=['战斗-武备'], entire_rect=Rect(300, 0, 400, 100))
    resonium = SimpleNamespace(target_name_list=['战斗-鸣徽'], entire_rect=Rect(500, 0, 600, 100))

    assert context.get_entry_by_priority([resonium, gear_left, gear_right]) is gear_right


def test_route_selection_falls_back_to_rightmost_unknown_target():
    context = object.__new__(LostVoidContext)
    context.challenge_config = SimpleNamespace(region_type_priority=[])
    context.had_interacted_ophelia_on_current_level = False

    left = SimpleNamespace(target_name_list=['未知'], entire_rect=Rect(100, 0, 200, 100))
    right = SimpleNamespace(target_name_list=['未知'], entire_rect=Rect(300, 0, 400, 100))

    assert context.get_entry_by_priority([left, right]) is right
