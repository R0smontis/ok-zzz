"""运行中应用的只读参数摘要。调试客户端也能独立校验时间线。"""

# 只允许有限的菜单项、开关和计数。自定义队名、路径、预设内容均不进入记录。
_FIELDS = {
    'coffee': {
        'transport_point': ('六分街 - 咖啡店', '澄辉坪 - 汀曼咖啡', '布亚斯特城区 - 片刻闲'),
        'run_charge_plan_afterwards': bool,
    },
    'charge_plan': {
        'restore_charge': ('不使用', '使用储蓄电量', '使用以太电池', '同时使用储蓄电量和以太电池'),
        'loop': bool, 'plan_count': int, 'daily_reset_plan_times': bool, 'reset_plan_times_each_run': bool,
    },
    'notorious_hunt': {'loop': bool, 'plan_count': int, 'weekly_challenge_start_weekday': int},
    'drive_disc_dismantle': {'dismantle_level': ('B', 'A及以下', 'S及以下'), 'dismantle_abandon': bool},
    'lost_void': {'daily_plan_times': int, 'weekly_plan_times': int},
    'life_on_line': {'daily_plan_times': int, 'predefined_team_idx': int},
    'withered_domain': {'daily_plan_times': int, 'weekly_plan_times': int},
    'suibian_temple': {
        'auto_manage_enabled': bool, 'yum_cha_submit_enabled': bool, 'yum_cha_sin': bool,
        'yum_cha_sin_period_refresh': bool,
        'adventure_dispatch_enabled': bool,
        'adventure_duration': ('MIN_3', 'MIN_15', 'HOUR_1', 'HOUR_2', 'HOUR_6', 'HOUR_12', 'HOUR_20'),
        'craft_quantity_limit': int, 'sales_restock_enabled': bool,
        'good_goods_purchase_enabled': bool, 'good_goods_quantity_limit': int,
        'boo_box_purchase_enabled': bool, 'boo_box_refresh_limit': int,
        'pawnshop_purchase_enabled': bool, 'pawnshop_crest_unlimited_denny_enabled': bool,
    },
    'shiyu_defense': {
        'critical_max_node_idx': int, 'critical_team_1': int, 'critical_team_2': int, 'critical_team_3': int,
    },
    'bagel': {
        'mode': ('run', 'red', 'keycard', 'rally', 'record', 'extract', 'combat'),
        'map': ('雅努斯幻境', '城郊幻境', '黑水基地', '拉力调查模式'),
        'run_difficulty': ('常规', '困难', '高危'), 'has_loadout_preset': bool,
        'run_combat': bool, 'extract_combat': bool,
        'max_success_rounds': int, 'max_consecutive_failures': int,
        'auto_clean_warehouse': bool, 'auto_buy_keycard': bool,
        'auto_craft_disk': bool, 'claim_auction_coin': bool,
    },
}


def saved_settings(app_id, options):
    """Reject invalid spending options instead of treating them as disabled."""
    result = run_settings(app_id, options)
    if any(key in options and key not in result for key in _FIELDS.get(app_id, {})):
        raise ValueError('运行选项格式无效')
    if app_id == 'suibian_temple':
        from src.tasks.daily_plan import SUIBIAN_LIMITS
        for field, limit in SUIBIAN_LIMITS.items():
            if field in result and (result[field] < limit['min']
                                    or 'max' in limit and result[field] > limit['max']):
                raise ValueError('购买或制造上限无效')
    return result


def run_settings(app_id, config):
    """接受应用已加载的配置或已序列化的摘要。未读到的参数留缺。"""
    result = {}
    if not isinstance(app_id, str) or config is None:
        return result
    for key, allowed in _FIELDS.get(app_id, {}).items():
        try:
            if isinstance(config, dict):
                value = config.get(key)
            elif key == 'plan_count':
                value = len(config.plan_list)
            elif key == 'has_loadout_preset':
                value = bool(config.loadout_preset)
            else:
                value = getattr(config, key, None)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if ((allowed is bool and type(value) is bool)
                or (allowed is int and type(value) is int and -1 <= value <= 100000)
                or (isinstance(allowed, tuple) and type(value) is str and value in allowed)):
            result[key] = value
    return result
