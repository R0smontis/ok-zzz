# -*- coding: utf-8 -*-
"""应用选项元数据提取器（离线运行，不需要游戏与 ok-script 运行时）。

扫描一条龙移植代码中的应用工厂/配置类：
1. 读取 *_const.py 的应用元数据（APP_ID/APP_NAME/PRIORITY/DEFAULT_GROUP）
2. 从工厂源码中解析 create_config 返回的配置类
3. 实例化配置类并内省全部 @property 选项（名称/默认值/类型/枚举可选值）

输出 options 数据供任务类生成器（gen_app_tasks.py）使用。
"""
import dataclasses
import enum
import inspect
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

OPT_OUT_PROPS = {
    'plan_id', 'last_daily_reset_dt', 'skip_plan',  # charge_plan 运行态字段
    'pause_in_background',  # 由首页的前台/后台模式统一决定
    'record_keys', 'record_overlay',  # 贝果录制的结构化配置；绑定由专用控件编辑，几何由悬浮窗回写
}
SKIP_VALUES = (type(None),)


def find_config_class(factory_module_name: str):
    """从工厂模块源码解析 create_config 返回的配置类 (module_name, class_name)。"""
    import importlib
    mod = importlib.import_module(factory_module_name)
    src = inspect.getsource(mod)
    m = re.search(r'def create_config\(.*?return\s+(\w+)\(', src, re.S)
    if m is None:
        return None
    cls_name = m.group(1)
    cls = getattr(mod, cls_name, None)
    if cls is not None:
        return cls
    # 类在别的模块：全包搜索
    pkg = factory_module_name.rsplit('.', 1)[0]
    pkg_mod = importlib.import_module(pkg)
    import pkgutil
    for m2 in pkgutil.walk_packages(pkg_mod.__path__, prefix=pkg + '.'):
        try:
            sub = importlib.import_module(m2.name)
        except Exception:
            continue
        if hasattr(sub, cls_name):
            return getattr(sub, cls_name)
    return None


def instantiate_config(cls):
    """按常见构造签名尝试实例化配置类。

    使用未占用的实例编号：读 0 号实例会把本机已保存的配置当成默认值，
    生成结果随本地 config/ 状态漂移，`--check` 也就失去意义。
    """
    attempts = [
        dict(instance_idx=99, group_id='one_dragon'),
        dict(instance_idx=99),
        dict(),
    ]
    for kwargs in attempts:
        try:
            sig = inspect.signature(cls.__init__)
            if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                pass  # 有 **kwargs 时多余键可忽略
            filtered = {k: v for k, v in kwargs.items()
                        if k in sig.parameters or any(
                            p.kind == inspect.Parameter.VAR_KEYWORD
                            for p in sig.parameters.values())}
            return cls(**filtered)
        except Exception:
            continue
    return None


def find_enum_choices(config_module, default_value):
    """在配置类所在模块中查找包含 default_value 的枚举，返回可选值列表。"""
    if not isinstance(default_value, str):
        return None
    for name, obj in vars(config_module).items():
        if (isinstance(obj, type) and issubclass(obj, enum.Enum)
                and obj is not enum.Enum):
            try:
                values = [m.value.value if hasattr(m.value, 'value') else m.value
                          for m in obj]
            except Exception:
                continue
            if default_value in values:
                return [v for v in values if isinstance(v, str)]
            # StrEnum 配置经常存成员名（如 HOUR_20），而显示值是中文。
            names = [member.name for member in obj]
            if default_value in names:
                return names
    return None


def extract_options(config_cls):
    """内省配置类属性 → 选项字典列表。"""
    config = instantiate_config(config_cls)
    if config is None:
        return None, '无法实例化'
    config_module = inspect.getmodule(config_cls)
    options = []
    for name, member in inspect.getmembers(type(config)):
        if name.startswith('_') or name in OPT_OUT_PROPS:
            continue
        if not isinstance(member, property) or member.fget is None:
            continue
        if member.fset is None:
            continue  # 只读属性不是选项
        try:
            value = getattr(config, name)
        except Exception:
            continue  # 需要数据文件/服务的属性跳过
        if value is None or isinstance(value, SKIP_VALUES):
            continue
        # 兼容早期选项桥把 JSON 文本直接存入 list/dict 配置的情况。
        annotation = str(member.fget.__annotations__.get('return', ''))
        if isinstance(value, str) and annotation.startswith(('list[', 'dict[')):
            try:
                value = json.loads(value.replace('\\n', '\n'))
            except ValueError:
                continue
        if isinstance(value, bool):
            options.append({'key': name, 'type': 'bool', 'default': value})
        elif isinstance(value, int):
            options.append({'key': name, 'type': 'int', 'default': value})
        elif isinstance(value, float):
            options.append({'key': name, 'type': 'float', 'default': value})
        elif isinstance(value, (list, dict)):
            # dataclass 计划项等复杂结构 → JSON 文本域
            options.append({'key': name, 'type': 'json',
                            'default': json.dumps(value, ensure_ascii=False, indent=1)})
        elif isinstance(value, str):
            choices = find_enum_choices(config_module, value)
            if choices:
                options.append({'key': name, 'type': 'enum',
                                'default': value, 'choices': choices})
            elif '\n' in value or len(value) > 60:
                options.append({'key': name, 'type': 'text', 'default': value})
            else:
                options.append({'key': name, 'type': 'str', 'default': value})
        elif dataclasses.is_dataclass(value):
            options.append({'key': name, 'type': 'json',
                            'default': json.dumps(dataclasses.asdict(value),
                                                  ensure_ascii=False, indent=1)})
    return options, None


MANUAL_OPTIONS = {
    'auto_battle': [
        {'key': 'auto_battle_config', 'type': 'enum', 'default': '全配队通用'},
        {'key': 'screenshot_interval', 'type': 'float', 'default': 0.02},
        {'key': 'use_merged_file', 'type': 'bool', 'default': True},
        {'key': 'auto_ultimate_enabled', 'type': 'bool', 'default': False},
    ],
    'dodge_assistant': [
        {'key': 'dodge_assistant_config', 'type': 'enum', 'default': '闪避'},
        {'key': 'screenshot_interval', 'type': 'float', 'default': 0.02},
    ],
}
# 枚举可选值：战斗配置= config/auto_battle 下模板名（运行时扫描，这里给常用项）
MANUAL_CHOICES = {
    'auto_battle_config': ['全配队通用'],
    'dodge_assistant_config': ['闪避', '智能格挡', '本-格挡',
                               '闪A切下一个', '闪A切强攻', '切换角色-下一个'],
}


def collect_apps():
    """扫描全部应用：元数据 + 工厂 + 配置选项。"""
    import importlib
    apps = []
    const_mods = []
    base = os.path.join(ROOT, 'src', 'zzz_od', 'application')
    for dirpath, _dirs, files in os.walk(base):
        for f in files:
            if f.endswith('_const.py'):
                rel = os.path.relpath(os.path.join(dirpath, f[:-3]),
                                      os.path.join(ROOT, 'src')).replace('\\', '/')
                const_mods.append(rel.replace('/', '.'))
    for const_name in sorted(const_mods):
        try:
            const = importlib.import_module(const_name)
            app_id = getattr(const, 'APP_ID', None)
            if app_id is None:
                continue  # 非应用级 const（操作/交互目标等）
            pkg_name = const_name.rsplit('.', 1)[0]
            factory_name = None
            pkg_mod = importlib.import_module(pkg_name)
            for fname in os.listdir(os.path.dirname(pkg_mod.__file__)):
                if fname.endswith('_factory.py'):
                    factory_name = f'{pkg_name}.{fname[:-3]}'
                    break
            config_cls = None
            if factory_name:
                config_cls = find_config_class(factory_name)
            options, err = (None, '无配置')
            if config_cls is not None:
                options, err = extract_options(config_cls)
                if app_id == 'bagel' and options:
                    # 房间、逐图策略和出售范围由专用控件写入，避免把 JSON 暴露为普通文本。
                    nested = {'keycard_rooms', 'rally_map_modes', 'sell_items', 'low_priority_items', 'low_priority_mode'}
                    options = [o for o in options if o['key'] not in nested]
                    options.extend({'key': key, 'type': 'str', 'default': 'run'} for key in
                                   ('rally_janus', 'rally_outskirts', 'rally_blackwater'))
                    order = (
                        'mode', 'map', 'difficulty', 'rally_janus', 'rally_outskirts', 'rally_blackwater',
                        'route_override', 'run_combat', 'extract_combat', 'loadout_preset', 'max_loadout_value',
                        'record_keys_text',
                        'record_overlay_show', 'keycard_room', 'keycard_reserve', 'auto_buy_keycard',
                        'buy_keycard_count', 'buy_keycard_limit', 'container_scope', 'skip_low_yield',
                        'blueprint_priority', 'min_profit', 'target_profit', 'stop_mode', 'stop_at_time',
                        'max_run_hours', 'max_success_rounds', 'max_consecutive_failures',
                        'auto_clean_warehouse', 'sell_mode', 'sell_interval', 'clean_mode', 'clean_steps',
                        'claim_auction_coin', 'auto_craft_disk',
                    )
                    rank = {key: i for i, key in enumerate(order)}
                    options.sort(key=lambda o: rank.get(o['key'], len(rank)))
            if app_id in MANUAL_OPTIONS:
                opts = []
                for o in MANUAL_OPTIONS[app_id]:
                    o = dict(o)
                    if o['type'] == 'enum' and o['key'] in MANUAL_CHOICES:
                        o['choices'] = MANUAL_CHOICES[o['key']]
                    opts.append(o)
                options, err = opts, None
            apps.append({
                'app_id': app_id,
                'app_name': const.APP_NAME,
                'default_group': const.DEFAULT_GROUP,
                'priority': getattr(const, 'PRIORITY', None),
                'const_module': const_name,
                'factory_module': factory_name,
                'config_class': config_cls.__name__ if config_cls else None,
                'options': options or [],
                'options_error': err,
            })
        except Exception as e:
            apps.append({'app_id': const_name, 'error': str(e)[:100]})
    return apps


PLAN_LIST_APPS = ('charge_plan', 'notorious_hunt')
"""计划清单键：运行时由 app_option_ui 首次打开时从引擎读取（空串表示尚未读取），生成器写出该默认值。"""


def build_tasks_text(apps):
    """生成 src/tasks/app_tasks.py 的文本：每个应用一个 ok-script 任务类。"""
    lines = [
        '# -*- coding: utf-8 -*-',
        '# 由 tools/gen_app_tasks.py 生成：一条龙各应用的 ok-script 运行任务。',
        '# 每个任务的细则选项与一条龙原版配置键一致，运行前写回应用配置。',
        '# 重新生成: .venv/Scripts/python tools/gen_app_tasks.py',
        '',
        'from src.tasks.app_task_base import AppTaskBase',
        '',
        '',
    ]
    n = 0
    for app in apps:
        if 'error' in app or app.get('app_id') in ('one_dragon',):
            continue
        app_id = app['app_id']
        cls_name = 'App_' + ''.join(
            w.capitalize() for w in app_id.replace('-', '_').split('_'))
        lines.append(f'class {cls_name}(AppTaskBase):')
        lines.append(f"    app_id = {app_id!r}")
        lines.append('')
        lines.append('    def __init__(self, *args, **kwargs):')
        lines.append('        super().__init__(*args, **kwargs)')
        lines.append(f"        self.name = {app['app_name']!r}")
        lines.append(f"        self.description = {f'运行一条龙应用：{app["app_name"]}'!r}")
        if app.get('options'):
            lines.append('        self.default_config.update({')
            for o in app['options']:
                lines.append(f"            {o['key']!r}: {o['default']!r},")
            if app_id in PLAN_LIST_APPS:
                lines.append("            'plan_list': '',")
            lines.append('        })')
            type_lines = []
            for o in app['options']:
                if o['type'] == 'enum':
                    choices = o.get('choices') or []
                    type_lines.append(
                        f"            {o['key']!r}: {{'type': 'drop_down', "
                        f"'options': {choices!r}}},")
                elif o['type'] in ('json', 'text'):
                    type_lines.append(f"            {o['key']!r}: {{'type': 'text_edit'}},")
            if type_lines:
                lines.append('        self.config_type.update({')
                lines.extend(type_lines)
                lines.append('        })')
            lines.append('        self._option_keys = ['
                         + ', '.join(repr(o['key']) for o in app['options']) + ']')
        else:
            lines.append("        self._option_keys = []")
        lines.append('')
        lines.append('')
        n += 1
    return '\n'.join(lines).rstrip('\n') + '\n'


def build_options_text(apps):
    """生成 src/zzz_od/application/app_options_data.py 的文本。"""
    import textwrap
    payload = json.dumps(apps, ensure_ascii=False, indent=1)
    return ('# -*- coding: utf-8 -*-\n'
            '# 由 tools/gen_app_tasks.py 生成：各应用的细则选项元数据。\n'
            '# 重新生成: .venv/Scripts/python tools/gen_app_tasks.py\n\n'
            'import json\n\n'
            'APP_OPTIONS = json.loads(\n'
            + textwrap.indent(repr(payload) + '\n', ' ' * 4)
            + ')\n')


TARGETS = (('src/zzz_od/application/app_options_data.py', build_options_text),
           ('src/tasks/app_tasks.py', build_tasks_text))


def main(check=False):
    apps = collect_apps()
    failed = [a for a in apps if 'error' in a]
    if failed:
        # 元数据读取失败的应用会被静默跳过，生成的文本不完整：先中止，不写文件
        print('以下应用元数据读取失败，未生成文件：')
        for app in failed:
            print(f"  {app['app_id']}: {app['error']}")
        return 1
    drift = []
    for relative, build in TARGETS:
        text = build(apps)
        path = os.path.join(ROOT, *relative.split('/'))
        current = open(path, encoding='utf-8').read() if os.path.exists(path) else None
        if check:
            if current is None or current.replace('\r\n', '\n') != text:
                drift.append(relative)
            continue
        with open(path, 'w', encoding='utf-8', newline='\n') as fp:
            fp.write(text)
    if check:
        if drift:
            print('生成文件与生成器不一致：' + '、'.join(drift))
            return 1
        print('生成文件与生成器一致')
        return 0
    n_tasks = sum(1 for a in apps if 'error' not in a and a.get('app_id') != 'one_dragon')
    ok = [a for a in apps if a.get('options')]
    print(f'共 {len(apps)} 个应用，{len(ok)} 个提取到选项，生成 {n_tasks} 个任务类')
    for a in apps:
        n = len(a.get('options') or [])
        print(f"  {a['app_id']:<28} {a.get('app_name',''):<10} 选项数={n}"
              + (f"  [{a['options_error']}]" if a.get('options_error') and n == 0 else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(check='--check' in sys.argv))
