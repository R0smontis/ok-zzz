"""Resolve the saved daily selection without opening the engine or writing settings."""

SUIBIAN_LIMITS = {
    'craft_quantity_limit': {'min': 0},
    'good_goods_quantity_limit': {'min': 0, 'max': 300},
    'boo_box_refresh_limit': {'min': 0, 'max': 20},
}


def daily_apps():
    from zzz_od.application.app_options_data import APP_OPTIONS
    apps = [a for a in APP_OPTIONS if a.get('default_group')
            and a.get('app_id') not in (None, 'one_dragon', 'notify')]
    apps.sort(key=lambda a: (a.get('priority') is None, a.get('priority') or 0, a['app_id']))
    return apps


def selected_names(config, choices, mode=None, name=None):
    visible = set(choices).difference(config.get('已移除应用') or [])
    order = dict.fromkeys([*(config.get('执行顺序') or []), *choices])
    names = [item for item in order if item in visible]
    if mode is not None or name is not None:
        if mode not in ('single', 'from') or name not in names:
            raise ValueError('任务不存在或已移除')
        if mode == 'single':
            return [name]
        names = names[names.index(name):]
    enabled = set(config.get('启用应用') or [])
    return [item for item in names if item in enabled]
