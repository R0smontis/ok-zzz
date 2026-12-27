"""Inspect saved daily selections and spending options without starting an engine."""
import json
from pathlib import Path
import sys
import zipfile

import yaml

from src.live.guards import profiles
from src.live.run_settings import saved_settings
from src.tasks.daily_plan import daily_apps, selected_names

_TASKS = {info['app']: task for task, info in profiles().items()}
_PLANS = ('charge_plan', 'notorious_hunt')


def _read(path, *, required=False):
    try:
        with path.open('rb') as file:
            raw = file.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError
        text = raw.decode('utf-8-sig')
        data = json.loads(text) if path.suffix == '.json' else yaml.safe_load(text)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        if not required:
            return {}
        raise ValueError(f'未找到 {path.name}') from None
    except (ValueError, OSError, yaml.YAMLError, RecursionError):
        raise ValueError(f'无法读取 {path.name}') from None


def _catalog():
    # Only display names from this build. Never echo free text from an account or a preset.
    name = 'assets/game_data/compendium_data.yml'
    if getattr(sys, 'frozen', False):
        with zipfile.ZipFile(Path(sys.executable).with_name('resources.zip')) as package:
            raw = package.read(name)
    else:
        raw = (Path(__file__).resolve().parents[2] / name).read_bytes()
    catalog = set()
    for tab in yaml.safe_load(raw):
        for category in tab.get('category_list') or ():
            for kind in category.get('mission_type_list') or ():
                pair = category['category_name'], kind['mission_type_name']
                catalog.add((*pair, None))
                for mission in kind.get('mission_list') or ():
                    catalog.add((*pair, mission['mission_name']))
    return catalog


def _plans(raw, app):
    from src.tasks.plan_model import NOTORIOUS_HUNT, parse_charge_plans
    try:
        rows = parse_charge_plans(raw, category=NOTORIOUS_HUNT if app == 'notorious_hunt' else None)
        catalog = _catalog()
        for row in rows:
            key = (row['category_name'], row.get('mission_type_name'), row.get('mission_name') or None)
            if key not in catalog:
                raise ValueError
        return [{k: row[k] for k in ('category_name', 'mission_type_name', 'mission_name', 'card_num',
                                     'plan_times', 'single_times', 'double_times', 'double_fallback')
                 if k in row} for row in rows]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise ValueError('计划格式或关卡名称无效') from None


def _resources(app, settings):
    if app == 'charge_plan':
        restore = settings.get('restore_charge', '')
        return ['现有体力'] + [item for item in ('储蓄电量', '以太电池') if item in restore]
    if app == 'drive_disc_dismantle':
        includes_s = settings.get('dismantle_abandon') or settings.get('dismantle_level') == 'S及以下'
        return ['驱动盘', 'S 级驱动盘'] if includes_s else ['驱动盘']
    if app == 'suibian_temple':
        costs = []
        for key, label in (
            ('adventure_dispatch_enabled', '游历邦布电量'), ('craft_quantity_limit', '制造材料'),
            ('sales_restock_enabled', '售卖库存'), ('yum_cha_submit_enabled', '采办货物'),
            ('good_goods_purchase_enabled', '好物铺兑换'), ('boo_box_purchase_enabled', '邦巢聘用'),
            ('pawnshop_purchase_enabled', '德丰兑换'),
        ):
            if settings.get(key):
                costs.append(label)
        if settings.get('boo_box_purchase_enabled') and settings.get('boo_box_refresh_limit'):
            costs.append('邦巢付费刷新')
        return costs
    return {
        'coffee': ['咖啡点单'], 'notorious_hunt': ['周次数或体力'],
        'lost_void': ['局内硬币'], 'withered_domain': ['局内商店'],
        'intel_board': ['委托接取或刷新'],
    }.get(app, [])


def daily_plan(root):
    """Describe the saved queue before completion checks or any one-off overrides."""
    root = Path(root)
    configs = root / 'configs'
    daily = _read(configs / 'OneDragonDailyTask.json', required=True)
    for key in ('启用应用', '执行顺序', '已移除应用'):
        items = daily.get(key, [])
        if not isinstance(items, list) or not all(isinstance(n, str) for n in items):
            raise ValueError(f'序列任务的{key}格式无效')
    apps = {row['app_name']: row for row in daily_apps()}
    names = selected_names(daily, apps)
    issues = [] if names else ['未勾选可执行的日常应用']
    group = _read(root / 'config/one_dragon.yml')
    accounts = group.get('instance_list', [])
    if not isinstance(accounts, list) or not all(isinstance(a, dict) for a in accounts):
        raise ValueError('账号配置格式无效')
    active = [a.get('idx') for a in accounts if a.get('active') is True]
    current = active[0] if len(active) == 1 else None
    if accounts:
        flag = 'active' if group.get('instance_run') == '仅运行当前' else 'active_in_od'
        selected = [a.get('idx') for a in accounts if a.get(flag) is True]
        if not selected:
            issues.append('未选择运行账号')
        elif selected != active or len(active) != 1:
            issues.append('运行账号与当前账号不一致，请分别核对各账号设置')

    def describe(meta):
        app = meta['app_id']
        row = dict(app=app, name=meta['app_name'], resources=[])
        if app not in _TASKS:
            return row
        try:
            saved = _read(configs / (_TASKS[app] + '.json'))
            options = {o['key']: o.get('default') for o in meta.get('options', [])}
            options.update(saved)
            settings = saved_settings(app, options)
            row.update(settings=settings, resources=_resources(app, settings))
            if app in _PLANS:
                raw = saved.get('plan_list')
                row['plan_source'] = 'desktop'
                # An explicitly empty list is a saved selection. Only an unset entry
                # is populated from the active account when the editor initializes.
                if raw in ('', None):
                    if type(current) is not int or not 0 <= current <= 9999:
                        raise ValueError('无法确定计划所属账号')
                    data = _read(root / 'config' / f'{current:02d}' / 'one_dragon' / (app + '.yml'))
                    raw = data.get('plan_list', [])
                    row['plan_source'] = 'account'
                row['plan'] = _plans(raw, app)
                settings['plan_count'] = len(row['plan'])
                if not row['plan']:
                    raise ValueError('计划为空')
            if app == 'coffee' and settings.get('run_charge_plan_afterwards'):
                row['afterwards'] = describe(next(a for a in apps.values() if a['app_id'] == 'charge_plan'))
        except ValueError as error:
            issues.append(f'{row["name"]}，{error}')
        return row

    queue = [describe(apps[name]) for name in names]
    return dict(valid=not issues, issues=list(dict.fromkeys(issues)), items=queue,
                launch_game=daily.get('启动游戏', True) is True,
                close_game=daily.get('关闭游戏') is True or daily.get('结束后') == '关闭游戏')
