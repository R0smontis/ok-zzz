"""Serialize the existing option schemas, keeping the engine's IDs and validators."""
from functools import lru_cache

from src.tasks.app_option_ui import OPTION_LABELS, option_schema

LABELS = {
    **OPTION_LABELS, 'Game Hotkey Config': '游戏按键', 'Basic Options': '基本设置',
    'Auto Start Game When App Starts': '打开助手时启动游戏',
    'Minimize Window to System Tray when Closing': '关闭窗口时最小化到托盘',
    'Mute Game while in Background': '后台游戏静音', 'Auto Resize Game Window': '自动调整游戏窗口',
    'Exit App when Game Exits': '游戏退出后关闭助手', 'Use DirectML': 'DirectML 加速',
    'Trigger Interval': '常驻助手检测间隔（毫秒）', 'Start/Stop': '启动和暂停快捷键',
    'Launch with DX11': '使用 DX11 启动',
    'Dodge Key': '闪避', 'Normal Attack Key': '普通攻击', 'Special Attack Key': '特殊技',
    'Ultimate Key': '终结技', 'Switch Agent Key': '切换角色',
    'Yes': '启用', 'No': '禁用', 'Auto': '自动', 'None': '无',
}


def bagel_choices(config):
    result = {}
    for key in ('route_override', 'keycard_room', 'difficulty'):
        schema = option_schema('bagel', key, config=config)
        result[key] = [dict(value=x, label=schema['option_labels'].get(x, x)) for x in schema['options']]
    return result


def fields(owner, values):
    result = []
    for key, default in owner.default_config.items():
        if key.startswith('_') or key in ('Launcher', 'Kill Launcher After Start'):
            continue
        schema = (owner.config_type or {}).get(key) or {}
        if not isinstance(schema, dict):
            schema = {}
        if schema.get('hidden') and key not in ('执行顺序', '已移除应用'):
            continue
        options = schema.get('options') or []
        labels = schema.get('option_labels') or {}
        value = values.get(key, default)
        secret = isinstance(default, str) and any(s in key.lower() for s in ('token', 'webhook', 'secret', 'password'))
        item = dict(key=key, label=schema.get('label') or LABELS.get(key, key),
                    type=schema.get('type', ''), value='' if secret else value,
                    default='' if secret else default, secret=secret, configured=secret and bool(value),
                    choices=[{'value': x, 'label': str(labels.get(x) or LABELS.get(x, x))}
                             for x in options if isinstance(x, (str, int, float))],
                    conditions=[dict(value=x, keys=keys) for x, keys in (schema.get('sub_configs') or {}).items()])
        if type(default) is int:
            item.update({k: schema[k] for k in ('min', 'max') if type(schema.get(k)) is int})
        if item['type'] == 'bagel_clean_steps':
            from zzz_od.application.bagel.defs import CLEAN_TYPES, CLEAN_QUALITIES
            item.update(types=CLEAN_TYPES, qualities=CLEAN_QUALITIES)
        result.append(item)
    return result


def save(owner, values, changes, *, apply=False):
    if getattr(owner, 'running', False):
        raise ValueError('请先停止任务再保存')
    allowed = {item['key']: item for item in fields(owner, values)}
    if getattr(owner, 'app_id', '') == 'bagel':
        for key, choices in bagel_choices({**values, **changes}).items():
            if key in allowed:
                allowed[key]['choices'] = choices
                if (choices and ('map' in changes or 'mode' in changes) and key not in changes
                        and not any(option['value'] == values.get(key) for option in choices)):
                    changes[key] = choices[0]['value']
    for key, value in changes.items():
        field = allowed.get(key)
        if field is None:
            raise ValueError('未知设置项')
        expected = field['default']
        if expected is not None and type(value) is not type(expected):
            if isinstance(expected, float) and type(value) is int:
                changes[key] = float(value)
            else:
                raise ValueError(f"{field['label']} 的格式错误")
        if key in ('启用应用', '执行顺序', '已移除应用') and allowed.get('启用应用', {}).get('type') == 'daily_plan':
            options = [item['value'] for item in allowed['启用应用']['choices']]
            if any(name not in options for name in value) or len(set(value)) != len(value):
                raise ValueError('日常任务无效或重复')
        if field['choices'] and field['type'] == 'drop_down':
            if value not in [choice['value'] for choice in field['choices']]:
                raise ValueError(f"{field['label']} 的选项无效")
        if hasattr(values, 'validate') and not values.validate(key, value):
            raise ValueError(f"请检查 {field['label']}")
    if hasattr(owner, '_parse_option'):
        for k, v in changes.items():
            owner._parse_option(k, v)
    if apply:
        from src.tasks.plan_model import DraftConfig
        try:
            owner.config = DraftConfig({**values, **changes}, owner.default_config)
            owner.apply_options()
        finally:
            owner.config = values
    if hasattr(values, 'save_file'):
        values.update(changes)
        values.save_file()
    else:
        for k, v in changes.items():
            values[k] = v
            if values[k] != v:
                raise ValueError(f"无法保存 {allowed[k]['label']}")


@lru_cache(maxsize=1)
def compendium():
    from zzz_od.game_data.compendium import CompendiumService
    data = CompendiumService()
    data._load_all_compendium()
    return data


def plan(hunt, row, changed=None):
    from src.tasks.plan_model import new_notorious_hunt_plan, NOTORIOUS_HUNT
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem, CardNumEnum
    from zzz_od.application.notorious_hunt.notorious_hunt_config import NotoriousHuntLevelEnum
    from src.tasks.auto_combat_task import list_battle_templates
    data = compendium()
    if not row:
        row = new_notorious_hunt_plan(data) if hunt else ChargePlanItem().to_dict()
    if changed == 'category_name':
        row.update(single_times=None, fallback_single_runs=0, plan_times=max(1, row['plan_times']))
    item = ChargePlanItem.from_dict(row)
    row = item.to_dict()
    category = row['category_name']
    targets = (data.get_notorious_hunt_plan_mission_type_list(NOTORIOUS_HUNT) if hunt
               else data.get_charge_plan_mission_type_list(category))
    if changed == 'category_name':
        row['mission_type_name'] = targets[0].value if targets else ''
    missions = [] if hunt else data.get_charge_plan_mission_list(category, row['mission_type_name'])
    if changed in ('category_name', 'mission_type_name'):
        row['mission_name'] = missions[0].value if missions else None
    def choices(items):
        return [dict(label=str(x.label), value=x.value) for x in items]
    options = dict(category_name=choices(data.get_charge_plan_category_list()),
                   mission_type_name=choices(targets), mission_name=choices(missions),
                   card_num=choices([x.value for x in CardNumEnum]),
                   auto_battle_config=[dict(label=x, value=x) for x in list_battle_templates('auto_battle')],
                   double_fallback=[dict(label=x, value=x) for x in ('停止', '等体力单倍', '等次数单倍')],
                   predefined_team_idx=[dict(label='沿用当前队伍', value=-1)] +
                       [dict(label=f'预备编队 {i+1}', value=i) for i in range(20)])
    if category == NOTORIOUS_HUNT:
        options['level'] = choices([x.value for x in NotoriousHuntLevelEnum])
    elif changed == 'category_name':
        row['level'] = '默认等级'
    return dict(row=row, choices=options, double=item.supports_double_reward)


class RouteEditor:
    def __init__(self, context, map_id, mode):
        from zzz_od.application.bagel.defs import LOADOUT_MODES
        from zzz_od.application.bagel.route.route_model import check_route_start, check_run_points
        from zzz_od.application.bagel.route.route_store import BagelRouteStore
        self.store = BagelRouteStore(context)
        self.map_id = map_id
        self.require_extract = mode in LOADOUT_MODES
        self.previous = {}
        self.refs = {}
        self.fields = []
        catalog = self.store.load_catalog()
        for spawn in catalog.spawns:
            if spawn.map_id != map_id or spawn.rally_only:
                continue
            key = spawn.spawn_id
            ref = self.previous[key] = catalog.active_ref(key)
            refs = self.refs[key] = {'': None}
            options = [dict(label='关闭', value='')]
            for route in catalog.routes:
                if (route.spawn_id == key and route.keycard is None and not check_route_start(route, spawn)
                        and not check_run_points(route, require_extract=self.require_extract)):
                    refs[str(route.ref)] = route.ref
                    options.append(dict(label=route.name, value=str(route.ref)))
            self.fields.append(dict(key=key, label=spawn.name, value=str(ref) if ref else '',
                                    default='', choices=options))
        if not self.fields:
            raise ValueError('该地图没有登记的出生点')

    def save(self, changes):
        chosen = {k: str(v) if v else '' for k, v in self.previous.items()}
        chosen.update(changes)
        if any(v not in self.refs.get(k, {}) for k, v in chosen.items()):
            raise ValueError('请重新选择不可用的路线或关闭对应出生点')
        selected = {k: self.refs[k][v] for k, v in chosen.items()}
        self.store.save_map_routes(self.map_id, selected, previous=self.previous, require_extract=self.require_extract)
        self.previous = selected
