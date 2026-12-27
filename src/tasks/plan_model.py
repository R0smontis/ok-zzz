"""Task configuration shared by the Flutter desktop, CLI and legacy dialogs."""
import copy
import json
from pathlib import Path

NOTORIOUS_HUNT = '恶名狩猎'


def new_notorious_hunt_plan(compendium):
    """恶名狩猎计划固定在训练页，按狩猎目标区分，不选择具体副本。"""
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
    targets = compendium.get_notorious_hunt_plan_mission_type_list(NOTORIOUS_HUNT)
    return ChargePlanItem(tab_name='训练', category_name=NOTORIOUS_HUNT,
                          mission_type_name=targets[0].value if targets else '', mission_name=None).to_dict()


def parse_charge_plans(value, *, single=False, category=None):
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem, CardNumEnum
    from dataclasses import fields
    data = json.loads(value) if isinstance(value, str) else copy.deepcopy(value)
    if not isinstance(data, dict if single else list):
        raise ValueError('双倍奖励计划应为一项计划，普通刷本计划应为计划列表')
    rows = [data] if single else data
    allowed = {field.name for field in fields(ChargePlanItem) if field.metadata.get('persist', True)}
    result = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row)-allowed-{'skipped', 'double_reward_enabled'}:
            raise ValueError(f'计划 {number} 含未知字段或格式错误')
        if not isinstance(row.get('double_reward_enabled', True), bool):
            raise ValueError(f'计划 {number} 的双倍开关格式错误')
        item = ChargePlanItem.from_dict({key: val for key, val in row.items() if key != 'skipped'})
        if category is not None and item.category_name != category:
            raise ValueError(f'计划 {number} 的副本类别应为{category}')
        for key in ('category_name', 'mission_type_name', 'mission_name', 'level', 'auto_battle_config'):
            val = getattr(item, key)
            if val is not None and not isinstance(val, str):
                raise ValueError(f'计划 {number} 的文本字段格式错误')
        if not item.category_name or not item.auto_battle_config:
            raise ValueError(f'计划 {number} 的副本类别和战斗模板不能为空')
        if item.double_fallback not in ('停止', '等体力单倍', '等次数单倍'):
            raise ValueError(f'计划 {number} 的无双倍时策略应为停止、等体力单倍或等次数单倍')
        if item.supports_double_reward and item.plan_times == 0:
            raise ValueError(f'计划 {number} 的双倍次数和单倍次数不能都为 0')
        for key, low, high in (('plan_times', 1, 99999), ('run_times', 0, 99999),
                ('predefined_team_idx', -1, 19), ('notorious_hunt_buff_num', 1, 3),
                ('double_times', 0, 99999), ('single_times', 0, 99999),
                ('fallback_single_runs', 0, 1)):
            val = getattr(item, key)
            if isinstance(val, bool) or not isinstance(val, int) or not low <= val <= high:
                raise ValueError(f'计划 {number} 的 {key} 超出允许范围')
        if item.card_num not in {member.value.value for member in CardNumEnum}:
            raise ValueError(f'计划 {number} 的卡片数量应为默认数量或1至5')
        result.append(item.to_dict())
    ids = [row['plan_id'] for row in result]
    if len(set(ids)) != len(ids):
        raise ValueError('不同刷本计划不能使用相同计划编号')
    return result[0] if single else result


class DraftConfig(dict):
    def __init__(self, values, defaults):
        super().__init__(copy.deepcopy(dict(values)))
        self.default = copy.deepcopy(defaults)

    def has_user_config(self):
        return True

    def get_default(self, key):
        return self.default.get(key)

    def reset_to_default(self):
        self.clear()
        self.update(copy.deepcopy(self.default))


def app_has_settings(app_id):
    """Whether the daily's 编辑 dialog can change anything for this app.

    Saving there only writes the app's options (and plan lists) back to the engine; apps without
    any, such as 邮件 or 丽都城募, would open a dialog with nothing that affects the daily.
    """
    from zzz_od.application.app_options_data import APP_OPTIONS
    from src.tasks.app_option_ui import PLAN_LIST_APPS
    if app_id in PLAN_LIST_APPS:
        return True
    return any(a.get('app_id') == app_id and a.get('options') for a in APP_OPTIONS)


def app_task_for_editor(app_id, owner):
    from ok import og
    from src.tasks import app_tasks
    from ok.util.config import Config
    cls = next(value for value in vars(app_tasks).values()
        if isinstance(value, type) and getattr(value, 'app_id', None) == app_id)
    existing = next((task for task in owner.get_tasks() if getattr(task, 'app_id', None) == app_id), None)
    if existing:
        return existing
    task = cls(executor=owner.executor, app=og.app)
    task.config = Config(cls.__name__, task.default_config,
        folder=str(Path(owner.config.config_file).parent), validator=task.validate)
    task.post_init()
    engine = owner.ctx.run_context.get_config(app_id, instance_idx=owner.ctx.current_instance_idx)
    for key in task._option_keys:
        if app_id == 'bagel' and key in ('record_keys_text', 'record_overlay_show'):
            continue  # post_init 已从账号的结构化配置读取，旧镜像可能过期。
        if key in engine.data:
            val = engine.data[key]
            if isinstance(task.default_config.get(key), str) and isinstance(val, (dict, list)):
                val = json.dumps(val, ensure_ascii=False)
            task.config[key] = val
    return task
