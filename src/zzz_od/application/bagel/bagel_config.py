# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/config.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from onedragon.base.config.config_item import ConfigItem
from onedragon.base.operation.application.application_config import ApplicationConfig

from .bagel_const import APP_ID
from .defs import (
    CLEAN_MODE_CUSTOM,
    CLEAN_MODE_DEFAULT,
    CLEAN_OTHER_TYPES,
    CLEAN_QUALITIES,
    CLEAN_TYPES,
    DEFAULT_CLEAN_FILTER_GROUPS,
    DEFAULT_DIFFICULTY,
    DEFAULT_LOW_PRIORITY_ITEMS,
    DEFAULT_MODE,
    DEFAULT_RALLY_MAP_MODES,
    DEFAULT_SELL_ITEMS,
    DEFAULT_SELL_MODE,
    DIFFICULTIES,
    DIFFICULTY_HARD,
    DIFFICULTY_HAZARD,
    DIFFICULTY_NORMAL,
    ITEM_QUALITIES,
    KEYCARD_BUY_LIMIT_DEFAULT,
    KEYCARD_BUY_LIMIT_MAX,
    KEYCARD_DIFFICULTY,
    KEYCARD_KEEP_TYPES,
    LOADOUT_MODES,
    LOW_PRIORITY_BLUEPRINT,
    LOW_PRIORITY_QUALITIES,
    LOW_PRIORITY_TYPES,
    MAP_BLACKWATER,
    MAP_JANUS,
    MAP_OUTSKIRTS,
    MAP_RALLY,
    MAPS,
    MODE_COMBAT,
    MAX_RUN_HOURS,
    MIN_RUN_HOURS,
    MODE_DEFAULT_MAPS,
    MODE_DIFFICULTIES,
    MODE_EXTRACT,
    MODE_KEYCARD,
    MODE_RECORD,
    MODE_RED,
    MODE_RALLY,
    MODE_RUN,
    MODES,
    RALLY_ACTION_KEYCARD,
    RALLY_ACTION_RUN,
    RALLY_ACTIONS,
    RALLY_DIFFICULTY,
    SELL_MODE_SAFE,
    SELL_MODE_WAREHOUSE,
    SELL_MODES,
    SELL_TYPES,
    STOP_MODE_CLOCK,
    STOP_MODE_DURATION,
    STOP_MODE_OFF,
    STOP_MODES,
)
from .time_limit import format_clock, parse_clock

STRATEGY_DEFAULTS: dict[str, object] = {
    'max_consecutive_failures': 5,
    'blueprint_priority': True,
    'low_priority_items': {},
    'low_priority_mode': CLEAN_MODE_DEFAULT,
    'skip_low_yield': False,
    'auto_clean_warehouse': False,
    'sell_mode': DEFAULT_SELL_MODE,
    'sell_interval': 5,
    'clean_mode': CLEAN_MODE_DEFAULT,
    'auto_craft_disk': False,
}
"""折叠在设置页策略分组里的设置的默认值；键同时是配置键和 ``BagelConfig`` 的属性名。

设置页据此在分组标题行标「已修改」。读取时缺项也按这里的值。
"""


@dataclass(frozen=True)
class BagelCleanStep:
    """一次出售：类型和品质同时命中才卖。"""

    types: tuple[str, ...]
    qualities: tuple[str, ...]


def scope_groups(steps: list[BagelCleanStep]) -> list[BagelCleanStep]:
    """合并已填完整步骤的范围，不产生跨步骤的额外类型与品质组合。"""
    groups: dict[tuple[str, ...], list[str]] = {}
    for item_type in CLEAN_TYPES:
        qualities = tuple(
            quality
            for quality in ITEM_QUALITIES.get(item_type, CLEAN_QUALITIES)
            if any(
                item_type in step.types and quality in step.qualities for step in steps
            )
        )
        if qualities:
            groups.setdefault(qualities, []).append(item_type)
    return [
        BagelCleanStep(tuple(types), qualities) for qualities, types in groups.items()
    ]


def sell_items_from_steps(steps: list[BagelCleanStep]) -> dict[str, tuple[str, ...]]:
    """把仓库「其他」拆成独立类型，每种物品只保留支持的品质。"""
    result: dict[str, tuple[str, ...]] = {}
    for item_type in SELL_TYPES:
        warehouse_type = '其他' if item_type in CLEAN_OTHER_TYPES else item_type
        qualities = tuple(
            quality
            for quality in ITEM_QUALITIES[item_type]
            if any(warehouse_type in step.types and quality in step.qualities for step in steps)
        )
        if qualities:
            result[item_type] = qualities
    return result


class EmptySaleScopeError(ValueError):
    """自定义出售范围内没有可选品质。"""


class BagelConfig(ApplicationConfig):
    """贝果运行上限、入箱和仓库清理设置；按账号、应用组隔离。"""

    def __init__(self, instance_idx: int, group_id: str) -> None:
        """加载当前账号和应用组的配置。"""
        super().__init__(APP_ID, instance_idx, group_id)

    @property
    def mode(self) -> str:
        """默认跑刀，也可开房卡或手动录制路线。"""
        value = self.get('mode', DEFAULT_MODE)
        if value not in MODES:
            return DEFAULT_MODE
        return value

    @mode.setter
    def mode(self, value: str) -> None:
        """保存运行模式。"""
        if value not in MODES:
            raise ValueError(f'mode 只能是 {"、".join(MODES)}')
        self.update('mode', value)

    @property
    def is_keycard(self) -> bool:
        """当前是否为开房卡模式。"""
        return self.mode == MODE_KEYCARD

    @property
    def is_rally(self) -> bool:
        """当前是否为拉力模式。"""
        return self.mode == MODE_RALLY

    @property
    def rally_map_modes(self) -> dict[str, tuple[str, ...]]:
        """拉力模式每张地图的执行策略：含 ``run``／``keycard``，空元组表示跳过。"""
        raw = self.get('rally_map_modes', None)
        if raw is None:
            return {map_id: DEFAULT_RALLY_MAP_MODES[map_id] for map_id in MAPS}
        if type(raw) is not dict:
            return dict.fromkeys(MAPS, ())
        result: dict[str, tuple[str, ...]] = {}
        for map_id in MAPS:
            actions = raw.get(map_id, ())
            if type(actions) in (list, tuple):
                result[map_id] = tuple(action for action in RALLY_ACTIONS if action in actions)
            else:
                result[map_id] = ()
        return result

    @rally_map_modes.setter
    def rally_map_modes(self, value: dict[str, tuple[str, ...] | list[str]]) -> None:
        """保存拉力模式各图策略；允许每图同时开启跑刀与开房卡，空列表表示跳过。"""
        _check_rally_map_modes(value)
        self.update('rally_map_modes', {
            map_id: [action for action in RALLY_ACTIONS if action in value.get(map_id, ())]
            for map_id in MAPS
        })

    @property
    def rally_run_maps(self) -> tuple[str, ...]:
        """拉力模式下启用了跑刀的地图。"""
        modes = self.rally_map_modes
        return tuple(map_id for map_id in MAPS if RALLY_ACTION_RUN in modes[map_id])

    @property
    def rally_keycard_maps(self) -> tuple[str, ...]:
        """拉力模式下启用了开房卡的地图。"""
        modes = self.rally_map_modes
        return tuple(map_id for map_id in MAPS if RALLY_ACTION_KEYCARD in modes[map_id])

    @property
    def uses_keycard(self) -> bool:
        """当前配置是否会用到开房卡（开房卡模式，或拉力模式中至少一张图启用了开房卡）。"""
        return self.is_keycard or (self.is_rally and bool(self.rally_keycard_maps))

    @property
    def entry_map_name(self) -> str:
        """选图页要点击并核对的入口名称：拉力模式为「拉力调查模式」，其余为所选地图。"""
        return MAP_RALLY if self.is_rally else self.map

    @property
    def is_record(self) -> bool:
        return self.mode == MODE_RECORD

    @property
    def is_red_collection(self) -> bool:
        """零携带跑刀，仅把红色（Z）品质物品放入安全箱。"""
        return self.mode == MODE_RED

    @property
    def is_extract(self) -> bool:
        """当前是否为撤离模式（可零携带，走锚点撤离）。"""
        return self.mode == MODE_EXTRACT

    @property
    def is_combat(self) -> bool:
        """战斗模式：预设或常规助战物资入场，遇敌自动战斗，撤离点撤离。"""
        return self.mode == MODE_COMBAT

    @property
    def run_combat(self) -> bool:
        """跑刀开箱遇敌受阻时可交给自动战斗，保留零投资与普通退出流程。"""
        return self.get('run_combat', False)

    @run_combat.setter
    def run_combat(self, value: bool) -> None:
        if type(value) is not bool:
            raise ValueError('跑刀遇敌战斗必须是布尔值')
        self.update('run_combat', value)

    @property
    def extract_combat(self) -> bool:
        """撤离路线途中遇敌应战，保留当前战备和锚点撤离规则。"""
        return self.get('extract_combat', False)

    @extract_combat.setter
    def extract_combat(self, value: bool) -> None:
        if type(value) is not bool:
            raise ValueError('撤离途中遇敌应战必须是布尔值')
        self.update('extract_combat', value)

    @property
    def uses_loadout(self) -> bool:
        """使用撤离/战斗的备战与锚点流程；是否实际换装还取决于预设名称。"""
        return self.mode in LOADOUT_MODES

    @property
    def loadout_preset(self) -> str:
        """预设组合显示名。留空时撤离须零携带，常规战斗只接受游戏助战物资。"""
        value = self.get('loadout_preset', '')
        return value.strip() if type(value) is str else ''

    @loadout_preset.setter
    def loadout_preset(self, value: str) -> None:
        """保存预设组合名称。"""
        if type(value) is not str:
            raise ValueError('loadout_preset 必须是文本')
        self.update('loadout_preset', value.strip())

    @property
    def max_loadout_value(self) -> int:
        """预设装备总价上限，0 表示不限。"""
        return self.get('max_loadout_value', 0)

    @max_loadout_value.setter
    def max_loadout_value(self, value: int) -> None:
        self._check_loadout_limit(value)
        self.update('max_loadout_value', value)

    @staticmethod
    def _check_loadout_limit(value: int) -> None:
        if type(value) is not int or not 0 <= value <= 999999:
            raise ValueError('预设装备总价上限必须是 0 至 999999 的整数')

    @property
    def route_override(self) -> str:
        """可选的单条路线引用；留空使用各出生点的开启路线。"""
        return self.get('route_override', '')

    @route_override.setter
    def route_override(self, value: str) -> None:
        self.update('route_override', value.strip())

    @property
    def record_keys_text(self) -> str:
        """按账号从实际录制键位生成表单值，忽略过期的镜像。"""
        import json
        return json.dumps(self.record_keys, ensure_ascii=False, sort_keys=True)

    @record_keys_text.setter
    def record_keys_text(self, value: str) -> None:
        self.record_keys = self.parse_record_keys(value)

    @staticmethod
    def parse_record_keys(value: str) -> dict[str, object]:
        import json
        from .route.recorder_bindings import RecorderBindings
        if type(value) is not str:
            raise ValueError('录制按键绑定必须是文本')
        try:
            data = json.loads(value) if value.strip() else {}
        except ValueError:
            raise ValueError('录制按键绑定：JSON 格式错误') from None
        if not isinstance(data, dict) or not isinstance(data.get('keys', {}), dict):
            raise ValueError('录制按键绑定必须是对象')
        bindings = RecorderBindings.defaults()
        bindings.kind_keys.update(data.get('keys', {}))
        bindings.undo_key = data.get('undo', bindings.undo_key)
        bindings.save_key = data.get('save', bindings.save_key)
        problem = bindings.validate()
        if problem:
            raise ValueError(f'录制按键绑定：{problem}')
        return RecorderBindings.from_config(data).to_config()

    @property
    def record_overlay_show(self) -> bool:
        """录制悬浮窗是否显示；关闭时录制照常进行，只是不弹面板。"""
        return bool(self.record_overlay.get('show', True))

    @record_overlay_show.setter
    def record_overlay_show(self, value: bool) -> None:
        """保存悬浮窗显示开关，保留已记忆的位置尺寸。"""
        if type(value) is not bool:
            raise ValueError('record_overlay_show 必须是布尔值')
        overlay = self.record_overlay
        overlay['show'] = value
        self.record_overlay = overlay

    @property
    def map(self) -> str:
        """进入的地图。缺项或不认识时按模式取默认地图，旧配置的跑刀仍是雅努斯幻境。

        跑刀三张图都能选；开房卡要与所选房间同一张图，由启动检查对照房间清单确认。
        属性名与存储键一致：任务界面按属性名把选项写回配置。
        """
        value = self.get('map', None)
        if value not in MAPS:
            return MODE_DEFAULT_MAPS[self.mode]
        return value

    @map.setter
    def map(self, value: str) -> None:
        """保存地图。"""
        if value not in MAPS:
            raise ValueError(f'map 只能是 {"、".join(MAPS)}')
        self.update('map', value)

    @property
    def claim_auction_coin(self) -> bool:
        return self.get('claim_auction_coin', False) is True

    @claim_auction_coin.setter
    def claim_auction_coin(self, value: bool) -> None:
        if type(value) is not bool:
            raise ValueError('竞拍币领取开关无效')
        self.update('claim_auction_coin', value)

    @property
    def container_scope(self) -> str:
        return self.get('container_scope', 'all')

    @container_scope.setter
    def container_scope(self, value: str) -> None:
        if value not in ('all', 'safe', 'electronic', 'mechanical', 'box'):
            raise ValueError('容器类型无效')
        self.update('container_scope', value)

    def stored_mode_map_problem(self) -> str | None:
        """检查存下的 ``mode`` 与 ``map`` 原值；缺项按默认，不算问题。

        读取属性时不认识的值会按默认处理，界面据此显示；启动校验看原值，免得拼错的配置静默按默认运行。

        Returns:
            有不认识的值时返回原因，否则返回 None。
        """
        mode = self.get('mode', DEFAULT_MODE)
        if mode not in MODES:
            return f'mode「{mode}」无法识别，只能是 {"、".join(MODES)}'
        map_name = self.get('map', None)
        if map_name is not None and map_name not in MAPS:
            return f'map「{map_name}」无法识别，只能是 {"、".join(MAPS)}'
        return None

    @property
    def keycard_room(self) -> str:
        """开房卡模式的目标房间标识，对应 ``keycard_rooms.yml`` 的 ``id``；未选为空串。"""
        value = self.get('keycard_room', '')
        return value if type(value) is str else ''

    @property
    def keycard_template(self) -> str:
        """目标房间门禁卡的图标模板 id。"""
        return f'keycard_{self.keycard_room}'

    @keycard_room.setter
    def keycard_room(self, value: str) -> None:
        """保存目标房间；是否已登记由启动检查对照房间清单确认。"""
        if type(value) is not str:
            raise ValueError('keycard_room 必须是文本')
        self.update('keycard_room', value)

    @property
    def keycard_rooms(self) -> list[str]:
        """开房卡模式的目标房间标识，对应 ``keycard_rooms.yml`` 的 ``id``；顺序不影响运行。

        没有 ``keycard_rooms`` 时沿用旧的单房间 ``keycard_room``。非文本、空串和重复项跳过；未选为空列表。
        """
        value = self.get('keycard_rooms', None)
        if value is None:
            old = self.get('keycard_room', '')
            return [old] if type(old) is str and old else []
        if type(value) is not list:
            return []
        rooms: list[str] = []
        for item in value:
            if type(item) is str and item and item not in rooms:
                rooms.append(item)
        return rooms

    @keycard_rooms.setter
    def keycard_rooms(self, value: list[str]) -> None:
        """保存目标房间，并删除旧的单房间字段；是否已登记由启动检查对照房间清单确认。"""
        if type(value) is not list or any(type(item) is not str or not item for item in value):
            raise ValueError('keycard_rooms 必须是房间标识列表')
        if len(set(value)) != len(value):
            raise ValueError('keycard_rooms 不能重复')
        if isinstance(self.data, dict):
            self.data.pop('keycard_room', None)
        self.update('keycard_rooms', list(value))

    @property
    def keycard_reserve(self) -> int:
        """开房卡每个房间保留的张数：这些卡留着不用，卡包里本房间的卡不多于这个数就不再去；0 表示用到没卡为止。"""
        value = self.get('keycard_reserve', 0)
        return value if type(value) is int and 0 <= value <= 999 else 0

    @keycard_reserve.setter
    def keycard_reserve(self, value: int) -> None:
        """保存保留张数。"""
        if type(value) is not int or not 0 <= value <= 999:
            raise ValueError('keycard_reserve 必须是 0 至 999 的整数')
        self.update('keycard_reserve', value)

    @property
    def auto_buy_keycard(self) -> bool:
        """开房卡模式：某个房间的可用卡（多于保留张数的部分）用完时是否自动去商店买；关闭时用完就不再去该房间。"""
        value = self.get('auto_buy_keycard', False)
        return value if type(value) is bool else False

    @auto_buy_keycard.setter
    def auto_buy_keycard(self, value: bool) -> None:
        """保存是否自动购买房卡。"""
        if type(value) is not bool:
            raise ValueError('auto_buy_keycard 必须是布尔值')
        self.update('auto_buy_keycard', value)

    @property
    def buy_keycard_count(self) -> int:
        """自动购买房卡时的购买数量，上限 30 张；默认 1。"""
        value = self.get('buy_keycard_count', 1)
        return value if type(value) is int and 1 <= value <= 30 else 1

    @buy_keycard_count.setter
    def buy_keycard_count(self, value: int) -> None:
        """保存自动购买房卡数量。"""
        if type(value) is not int or not 1 <= value <= 30:
            raise ValueError('buy_keycard_count 必须是 1 至 30 的整数')
        self.update('buy_keycard_count', value)

    @property
    def buy_keycard_limit(self) -> int:
        """自动买卡时本次任务最多买的总张数；买够后不再买。旧配置的 ``buy_keycard_count`` 含义不同，不沿用。"""
        value = self.get('buy_keycard_limit', KEYCARD_BUY_LIMIT_DEFAULT)
        return value if type(value) is int and 1 <= value <= KEYCARD_BUY_LIMIT_MAX else KEYCARD_BUY_LIMIT_DEFAULT

    @buy_keycard_limit.setter
    def buy_keycard_limit(self, value: int) -> None:
        """保存本次最多买的张数。"""
        if type(value) is not int or not 1 <= value <= KEYCARD_BUY_LIMIT_MAX:
            raise ValueError(f'buy_keycard_limit 必须是 1 至 {KEYCARD_BUY_LIMIT_MAX} 的整数')
        self.update('buy_keycard_limit', value)

    @property
    def run_difficulty(self) -> str:
        """本次实际进入的难度：开房卡与拉力模式固定高危，跑刀按 ``difficulty``。"""
        if self.is_rally:
            return RALLY_DIFFICULTY
        return KEYCARD_DIFFICULTY if self.is_keycard else self.difficulty

    @property
    def map_difficulties(self) -> tuple[str, ...]:
        """当前地图支持的跑刀难度。"""
        if self.map == MAP_BLACKWATER:
            return (DIFFICULTY_HARD, DIFFICULTY_HAZARD)
        return DIFFICULTIES

    @property
    def difficulty(self) -> str:
        """未配置时跑刀默认高危，录制、撤离与战斗默认常规；开房卡固定高危。

        撤离/战斗模式读到的难度超出可选范围（比如沿用跑刀的高危）时回落到常规：
        撤离失败全损且消耗耐久，不能静默沿用更危险的难度。"""
        default = DIFFICULTY_NORMAL if self.is_record or self.uses_loadout else DEFAULT_DIFFICULTY
        value = self.get('difficulty', default)
        if self.uses_loadout and value not in MODE_DIFFICULTIES[self.mode]:
            return default
        return value if value in DIFFICULTIES else default

    @difficulty.setter
    def difficulty(self, value: str) -> None:
        """保存挑战难度。"""
        if value not in self.map_difficulties:
            raise ValueError(f'{self.map}难度只能是 {"、".join(self.map_difficulties)}')
        self.update('difficulty', value)

    @property
    def max_success_rounds(self) -> int:
        """成功多少局后结束；0 不限制成功局数。启用时间结束条件时这一项不参与判定。"""
        return self.get('max_success_rounds', 1)

    @max_success_rounds.setter
    def max_success_rounds(self, value: int) -> None:
        """保存成功局数上限。"""
        self.check_success_rounds(value)
        self.update('max_success_rounds', value)

    @staticmethod
    def check_success_rounds(value: object) -> None:
        """设置页加载、保存和正式启动使用同一局数范围。"""
        if type(value) is not int or not 0 <= value <= 1000:
            raise ValueError('max_success_rounds 必须是 0 至 1000 的整数')

    @property
    def stop_mode(self) -> str:
        """时间结束条件：``''`` 不启用、``clock`` 指定时刻、``duration`` 运行时长；缺项按不启用。

        两种条件互斥，单一取值就是唯一真源；两张卡都关时存 ``''``，旧配置缺项行为完全不变。
        """
        return self._text_mode('stop_mode', STOP_MODE_OFF)

    @stop_mode.setter
    def stop_mode(self, value: str) -> None:
        """保存时间结束条件，打开一张卡自动关另一张也走这里。"""
        if value not in STOP_MODES:
            raise ValueError(f'stop_mode 只能是不启用、{"、".join(STOP_MODES[1:])}')
        self.update('stop_mode', value)

    @property
    def stop_at_time(self) -> str:
        """指定时刻模式的 ``HH:mm``；不启用时也保存，方便切回卡片时恢复上次输入。"""
        return self._text_mode('stop_at_time', '')

    @stop_at_time.setter
    def stop_at_time(self, value: str) -> None:
        """只接受 ``HH:mm``，写入前归一化成两位时刻。"""
        clock = parse_clock(value)
        if clock is None:
            raise ValueError('stop_at_time 必须是 HH:mm')
        self.update('stop_at_time', format_clock(*clock))

    @property
    def max_run_hours(self) -> float:
        """运行时长模式的小时数；0 表示还没填过，启用时页面填 ``DEFAULT_MAX_RUN_HOURS``。"""
        value = self.get('max_run_hours', 0.0)
        if type(value) is bool or type(value) not in (int, float):
            raise ValueError('max_run_hours 必须是数字')
        return float(value)

    @max_run_hours.setter
    def max_run_hours(self, value: float) -> None:
        """保存运行时长，精确到分钟对应的两位小数。"""
        if type(value) is bool or not MIN_RUN_HOURS <= value <= MAX_RUN_HOURS:
            raise ValueError(f'max_run_hours 必须是 {MIN_RUN_HOURS:g} 至 {MAX_RUN_HOURS:g} 小时')
        self.update('max_run_hours', round(float(value), 2))

    @property
    def max_consecutive_failures(self) -> int:
        """连续失败达到多少局时停止，不分路线和出生点；成功后清零。"""
        return self.get('max_consecutive_failures', STRATEGY_DEFAULTS['max_consecutive_failures'])

    @max_consecutive_failures.setter
    def max_consecutive_failures(self, value: int) -> None:
        """保存连续失败上限，1 表示首次失败结算后停止。"""
        if type(value) is not int or not 1 <= value <= 10:
            raise ValueError('max_consecutive_failures 必须是 1 至 10 的整数')
        self.update('max_consecutive_failures', value)

    @property
    def min_profit(self) -> int:
        """安全箱带出物资价值达到该数才正常退出或撤离；0 表示不设下限。"""
        value = self.get('min_profit', 0)
        return value if type(value) is int and 0 <= value <= 99_999_999 else 0

    @min_profit.setter
    def min_profit(self, value: int) -> None:
        """保存最低收益；只填写整数，0 关闭。"""
        if type(value) is not int or not 0 <= value <= 99_999_999:
            raise ValueError('min_profit 必须是 0 至 99999999 的整数')
        self.update('min_profit', value)

    @property
    def target_profit(self) -> int:
        """本次任务累计已核实带出收益达到该数才正常结束；0 表示不设目标。"""
        value = self.get('target_profit', 0)
        return value if type(value) is int and 0 <= value <= 99_999_999 else 0

    @target_profit.setter
    def target_profit(self, value: int) -> None:
        """保存累计目标收益；只填写整数，0 关闭。"""
        if type(value) is not int or not 0 <= value <= 99_999_999:
            raise ValueError('target_profit 必须是 0 至 99999999 的整数')
        self.update('target_profit', value)

    @property
    def blueprint_priority(self) -> bool:
        """蓝图是否优先于全部非蓝图入箱；旧配置缺项也开启。"""
        return self.get('blueprint_priority', STRATEGY_DEFAULTS['blueprint_priority'])

    @blueprint_priority.setter
    def blueprint_priority(self, value: bool) -> None:
        """保存蓝图优先开关，不影响仓库出售。"""
        if type(value) is not bool:
            raise ValueError('blueprint_priority 必须是布尔值')
        self.update('blueprint_priority', value)

    @property
    def low_priority_items(self) -> dict[str, tuple[str, ...]]:
        """低优先级物品：类型 -> 选中的品质，按 C B A S Z 排序；缺项为空，即全部按优先级入箱。

        旧配置存的是品质上限（单个字母），读取时展开成该档及以下各档。
        手改成非对象时原样返回，启动校验会拦下。
        """
        value = self.get('low_priority_items', {})
        if type(value) is not dict:
            return value
        return {name: _low_priority_qualities(name, raw) for name, raw in value.items()}

    @low_priority_items.setter
    def low_priority_items(self, value: dict[str, tuple[str, ...]]) -> None:
        """保存低优先级物品；只接受已知类型和品质，品质为空的类型不保存。"""
        _check_low_priority_items(value)
        items = {}
        for name, qualities in value.items():
            valid = [quality for quality in ITEM_QUALITIES[name] if quality in qualities]
            if valid:
                items[name] = valid
        self.update('low_priority_items', items)

    @property
    def low_priority_mode(self) -> str:
        """低优先级物品方案：default 按 ``DEFAULT_LOW_PRIORITY_ITEMS``，custom 按 ``low_priority_items``。

        取值与出售方案相同。旧配置缺这一项时，名单非空按 custom，已设的名单继续生效；
        切回 default 不清空名单，再切回 custom 时恢复。
        """
        value = self.get('low_priority_mode', None)
        if value is None:
            stored = self.get('low_priority_items', {})
            return CLEAN_MODE_CUSTOM if type(stored) is dict and stored else CLEAN_MODE_DEFAULT
        return value

    @low_priority_mode.setter
    def low_priority_mode(self, value: str) -> None:
        """只接受默认或自定义。"""
        if value not in (CLEAN_MODE_DEFAULT, CLEAN_MODE_CUSTOM):
            raise ValueError('low_priority_mode 只能是 default 或 custom')
        self.update('low_priority_mode', value)

    @property
    def active_low_priority_items(self) -> dict[str, tuple[str, ...]]:
        """运行时实际使用的低优先级物品范围：默认方案为 ``DEFAULT_LOW_PRIORITY_ITEMS``，自定义方案为 ``low_priority_items``。

        蓝图优先开启时去掉蓝图，蓝图始终按最高优先级入箱。
        """
        if self.low_priority_mode == CLEAN_MODE_CUSTOM:
            items = self.low_priority_items
        else:
            items = dict(DEFAULT_LOW_PRIORITY_ITEMS)
        if self.blueprint_priority is True:
            items.pop(LOW_PRIORITY_BLUEPRINT, None)
        return items

    @property
    def skip_low_yield(self) -> bool:
        """是否跳过低出货容器：机械保险箱和数据机箱不超过 3 格、公文包不超过 1 格；缺项关闭。"""
        return self.get('skip_low_yield', STRATEGY_DEFAULTS['skip_low_yield'])

    @skip_low_yield.setter
    def skip_low_yield(self, value: bool) -> None:
        """保存低出货跳过开关。"""
        if type(value) is not bool:
            raise ValueError('skip_low_yield 必须是布尔值')
        self.update('skip_low_yield', value)

    @property
    def auto_clean_warehouse(self) -> bool:
        """是否按当前出售方案清理仓库。"""
        return self.get('auto_clean_warehouse', False)

    @auto_clean_warehouse.setter
    def auto_clean_warehouse(self, value: bool) -> None:
        """保存仓库清理开关。"""
        if type(value) is not bool:
            raise ValueError('auto_clean_warehouse 必须是布尔值')
        self.update('auto_clean_warehouse', value)

    @property
    def sell_mode(self) -> str:
        """出售模式：safe 仅卖本局安全箱物品和撤离奖励，warehouse 保留旧版批量出售。"""
        return self._text_mode('sell_mode', str(STRATEGY_DEFAULTS['sell_mode']))

    @sell_mode.setter
    def sell_mode(self, value: str) -> None:
        """保存出售模式。"""
        if value not in SELL_MODES:
            raise ValueError(f'sell_mode 只能是 {" 或 ".join(SELL_MODES)}')
        self.update('sell_mode', value)

    @property
    def is_warehouse_sell(self) -> bool:
        """当前是否使用「批量出售」。"""
        return self.sell_mode == SELL_MODE_WAREHOUSE

    @property
    def sell_interval(self) -> int:
        """批量出售模式：每入仓多少次批量出售一次；仅 sell_mode == warehouse 时生效。"""
        return self.get('sell_interval', STRATEGY_DEFAULTS['sell_interval'])

    @sell_interval.setter
    def sell_interval(self, value: int) -> None:
        """保存出售间隔，至少 1 局。"""
        if type(value) is not int or value < 1 or value > 999:
            raise ValueError('sell_interval 必须是 1 至 999 的整数')
        self.update('sell_interval', value)

    @property
    def record_keys(self) -> dict[str, object]:
        """录制打点/撤销/保存的按键绑定；默认与插件原版一致，见 ``recorder_bindings``。

        只返回字典；读取时不校验，无效项由录制器按默认键位回落，
        语义冲突（重复绑定）由启动校验拒绝。
        """
        from .route.recorder_bindings import RecorderBindings
        value = self.get('record_keys', None)
        if type(value) is not dict:
            return RecorderBindings.defaults().to_config()
        return value

    @record_keys.setter
    def record_keys(self, value: dict[str, object]) -> None:
        """保存录制按键绑定；写入前校验键名有效且互不重复。"""
        from .route.recorder_bindings import RecorderBindings
        if type(value) is not dict:
            raise ValueError('record_keys 必须是对象')
        bindings = RecorderBindings.from_config(value)
        problem = bindings.validate()
        if problem is not None:
            raise ValueError(problem)
        self.update('record_keys', bindings.to_config())

    @property
    def record_overlay(self) -> dict[str, object]:
        """录制悬浮窗设置：show 是否显示、x/y 位置、w/h 尺寸。

        读取时逐项回落：show 默认开（悬浮窗是可选辅助，关掉也能正常录制），
        位置尺寸默认空（由界面取默认值）；无效项按缺项处理。
        """
        raw = self.get('record_overlay', None)
        raw = raw if type(raw) is dict else {}
        result: dict[str, object] = {'show': True, 'x': None, 'y': None, 'w': None, 'h': None}
        show = raw.get('show')
        if type(show) is bool:
            result['show'] = show
        for key in ('x', 'y', 'w', 'h'):
            value = raw.get(key)
            if type(value) is int and value >= 0:
                result[key] = value
        return result

    @record_overlay.setter
    def record_overlay(self, value: dict[str, object]) -> None:
        """保存录制悬浮窗设置；只接受 show 布尔与 x/y/w/h 非负整数。"""
        if type(value) is not dict:
            raise ValueError('record_overlay 必须是对象')
        show = value.get('show')
        if type(show) is not bool:
            raise ValueError('record_overlay.show 必须是布尔值')
        stored: dict[str, object] = {'show': show}
        for key in ('x', 'y', 'w', 'h'):
            item = value.get(key)
            if item is None:
                continue
            if type(item) is not int or item < 0:
                raise ValueError(f'record_overlay.{key} 必须是非负整数')
            stored[key] = item
        self.update('record_overlay', stored)

    def update_record_overlay_geometry(self, x: int, y: int, w: int, h: int) -> None:
        """只更新悬浮窗位置尺寸，保留 show 设置；供面板拖拽/缩放结束时回写。"""
        overlay = self.record_overlay
        overlay.update({'x': x, 'y': y, 'w': w, 'h': h})
        self.record_overlay = overlay

    @property
    def auto_craft_disk(self) -> bool:
        """是否自动合成高速迷宫存盘：本次运行累计带出并入仓满 3 张数据存盘后一键合成；旧配置缺项默认关闭。"""
        return self.get('auto_craft_disk', STRATEGY_DEFAULTS['auto_craft_disk'])

    @auto_craft_disk.setter
    def auto_craft_disk(self, value: bool) -> None:
        """保存自动合成高速迷宫存盘开关。"""
        if type(value) is not bool:
            raise ValueError('auto_craft_disk 必须是布尔值')
        self.update('auto_craft_disk', value)

    @property
    def clean_mode(self) -> str:
        """default 用当前出售模式的默认范围；custom 按当前模式的自定义范围出售。"""
        return self._text_mode('clean_mode', str(STRATEGY_DEFAULTS['clean_mode']))

    @clean_mode.setter
    def clean_mode(self, value: str) -> None:
        """只接受默认或自定义。"""
        if value not in (CLEAN_MODE_DEFAULT, CLEAN_MODE_CUSTOM):
            raise ValueError('clean_mode 只能是 default 或 custom')
        self.update('clean_mode', value)

    @property
    def sell_items(self) -> dict[str, tuple[str, ...]]:
        """自定义出售范围：类型 -> 选中的品质，按 C B A S Z 排序；只卖本局带出物品。

        未保存 ``sell_items`` 时沿用旧 ``clean_steps`` 中各类型已选的品质。
        手改成非对象时原样返回，启动校验会拦下。
        """
        raw = self.get('sell_items', None)
        if raw is None:
            try:
                return sell_items_from_steps(self.clean_steps)
            except ValueError:
                return {}
        if type(raw) is not dict:
            return raw
        return {name: _item_qualities(name, raw_q) for name, raw_q in raw.items()}

    @sell_items.setter
    def sell_items(self, value: dict[str, tuple[str, ...]]) -> None:
        """按类型校验并保存本局出售范围，品质为空的类型不保存。"""
        _check_sell_items(value)
        self.update('sell_items', {
            name: [quality for quality in ITEM_QUALITIES[name] if quality in qualities]
            for name, qualities in value.items() if qualities
        })

    @property
    def active_sell_items(self) -> dict[str, tuple[str, ...]]:
        """运行时实际使用的本局出售范围：默认方案为 ``DEFAULT_SELL_ITEMS``，自定义方案为 ``sell_items``。

        用到开房卡的模式去掉 ``KEYCARD_KEEP_TYPES``（门禁卡），防止卖掉要用的卡。
        """
        if self.clean_mode == CLEAN_MODE_CUSTOM:
            raw = self.sell_items
            items = dict(raw) if type(raw) is dict else {}
        else:
            items = dict(DEFAULT_SELL_ITEMS)
        if self.uses_keycard:
            for name in KEYCARD_KEEP_TYPES:
                items.pop(name, None)
        if self.is_red_collection:
            items = {name: tuple(q for q in qualities if q != 'Z') for name, qualities in items.items()}
        return items

    @property
    def clean_steps(self) -> list[BagelCleanStep]:
        """自定义时按列表顺序各出售一次。没有配置就是还没有步骤。"""
        raw = self.get('clean_steps', [])
        if type(raw) is not list:
            raise ValueError('clean_steps 必须是列表')
        return [self._parse_step(item) for item in raw]

    @clean_steps.setter
    def clean_steps(self, value: list[BagelCleanStep]) -> None:
        """保存出售步骤。"""
        if type(value) is not list:
            raise ValueError('clean_steps 必须是列表')
        self.update('clean_steps', [self._step_dict(step) for step in value])

    def clean_filter_groups(self) -> tuple[tuple[str, ...], ...]:
        """每步快速选择要点中的区域名，默认与自定义都保留步骤边界。

        开房卡模式去掉 ``KEYCARD_KEEP_TYPES`` 里的类型；去掉后一步不剩任何类型时整步跳过，
        不能只留品质，否则会卖掉该品质的全部类型。
        """
        if self.clean_mode != CLEAN_MODE_CUSTOM:
            return DEFAULT_CLEAN_FILTER_GROUPS
        steps = self.clean_steps
        if self.uses_keycard:
            steps = [
                BagelCleanStep(tuple(name for name in step.types if name not in KEYCARD_KEEP_TYPES), step.qualities)
                for step in steps
                if not step.types or any(name not in KEYCARD_KEEP_TYPES for name in step.types)
            ]
        return tuple(
            tuple(f'筛选-{name}' for name in (*step.types, *step.qualities))
            for step in steps
        )

    def keycard_skipped_steps(self) -> list[int]:
        """开房卡模式下因只含门禁卡而整步跳过的自定义步骤序号（从 1 起）。"""
        if not self.uses_keycard or self.clean_mode != CLEAN_MODE_CUSTOM:
            return []
        return [
            index for index, step in enumerate(self.clean_steps, start=1)
            if step.types and all(name in KEYCARD_KEEP_TYPES for name in step.types)
        ]

    def _parse_step(self, value: object) -> BagelCleanStep:
        """读取一步；名单外或重复的名字留给启动校验拒绝。"""
        if type(value) is not dict:
            raise ValueError('清理步骤必须是对象')
        return BagelCleanStep(tuple(self._stored_names(value.get('types'))), tuple(self._stored_names(value.get('qualities'))))

    def _step_dict(self, step: BagelCleanStep) -> dict[str, list[str]]:
        """写入前校验类型和品质。"""
        types = list(step.types)
        qualities = list(step.qualities)
        self._set_names_checked(types, CLEAN_TYPES, '清理类型')
        self._set_names_checked(qualities, CLEAN_QUALITIES, '清理品质')
        return {'types': types, 'qualities': qualities}

    def _stored_names(self, value: object) -> list[str]:
        """读取一步里的名字列表。"""
        if type(value) is not list or any(type(item) is not str for item in value):
            raise ValueError('清理步骤的类型和品质必须是字符串列表')
        return list(value)

    def _text_mode(self, name: str, default: str) -> str:
        """读取文本配置；手改成非文本时交给启动校验拒绝。"""
        value = self.get(name, default)
        if type(value) is not str:
            raise ValueError(f'{name} 必须是文本')
        return value

    def _set_names_checked(self, value: list[str], allowed: tuple[str, ...], label: str) -> None:
        """拒绝非列表、重复和名单外的名字。"""
        if any(item not in allowed for item in value):
            raise ValueError(f'{label}只能从规定名单里选择')
        if len(set(value)) != len(value):
            raise ValueError(f'{label}不能重复')

    def validate(self) -> None:
        """启动前校验配置。房间是否已登记、房间与地图是否一致、是否开启了路线由启动检查对照路线配置确认。"""
        if self.container_scope not in ('all', 'safe', 'electronic', 'mechanical', 'box'):
            raise ValueError('容器类型无效')
        problem = self.stored_mode_map_problem()
        if problem is not None:
            raise ValueError(f'{problem}；打开设置页会改回默认值，确认后再运行')
        if self.is_rally:
            stored_rally = self.get('rally_map_modes', None)
            if stored_rally is not None:
                _check_rally_map_modes(stored_rally)
            if not self.rally_run_maps and not self.rally_keycard_maps:
                raise ValueError('拉力模式至少要为一张地图开启跑刀或开房卡')
        if self.uses_keycard:
            stored = self.get('keycard_rooms', None)
            if stored is not None and (
                type(stored) is not list or any(type(item) is not str or not item for item in stored)
            ):
                raise ValueError('keycard_rooms 必须是房间标识列表')
            if stored is not None and len(set(stored)) != len(stored):
                raise ValueError('keycard_rooms 不能重复')
            if not self.keycard_rooms:
                raise ValueError('开房卡模式还没有选择房间' if self.is_keycard else '拉力模式开启了开房卡，但还没有选择房间')
        if not (self.is_keycard or self.is_record) and not isinstance(self.route_override, str):
            raise ValueError('指定路线无效，请重新选择')
        if self.uses_loadout:
            label = '战斗' if self.is_combat else '撤离'
            if not isinstance(self.get('loadout_preset', ''), str):
                raise ValueError('预设组合名称必须是文本')
            self._check_loadout_limit(self.max_loadout_value)
            if self.is_combat and self.difficulty == DIFFICULTY_HARD and not self.loadout_preset:
                raise ValueError('困难战斗必须填写预设组合名称；助战物资仅限常规战斗')
            if self.get('difficulty', self.difficulty) not in MODE_DIFFICULTIES[self.mode]:
                raise ValueError(
                    f'{label}模式难度只能是 {"、".join(MODE_DIFFICULTIES[self.mode])}，不上高危'
                )
        reserve = self.get('keycard_reserve', 0)
        if type(reserve) is not int or not 0 <= reserve <= 999:
            raise ValueError('keycard_reserve 必须是 0 至 999 的整数')
        if type(self.auto_buy_keycard) is not bool:
            raise ValueError('auto_buy_keycard 必须是布尔值')
        if type(self.run_combat) is not bool:
            raise ValueError('跑刀遇敌战斗必须是布尔值')
        if type(self.extract_combat) is not bool:
            raise ValueError('撤离途中遇敌应战必须是布尔值')
        if not self.is_rally and self.run_difficulty not in self.map_difficulties:
            raise ValueError(f'{self.map}难度只能是 {"、".join(self.map_difficulties)}')
        if self.uses_loadout and self.map == MAP_BLACKWATER:
            raise ValueError('黑水基地未验证带装备撤离')
        limit = self.get('buy_keycard_limit', KEYCARD_BUY_LIMIT_DEFAULT)
        if type(limit) is not int or not 1 <= limit <= KEYCARD_BUY_LIMIT_MAX:
            raise ValueError('本次房卡购买上限无效')
        buy_count = self.get('buy_keycard_count', 1)
        if type(buy_count) is not int or not 1 <= buy_count <= 30:
            raise ValueError('buy_keycard_count 必须是 1 至 30 的整数')
        if self.get('difficulty', self.difficulty) not in DIFFICULTIES:
            raise ValueError(f'difficulty 只能是 {"、".join(DIFFICULTIES)}')
        self.check_success_rounds(self.max_success_rounds)
        failures = self.max_consecutive_failures
        if type(failures) is not int or not 1 <= failures <= 10:
            raise ValueError('max_consecutive_failures 必须是 1 至 10 的整数')
        if type(self.blueprint_priority) is not bool:
            raise ValueError('blueprint_priority 必须是布尔值')
        _check_low_priority_items(self.get('low_priority_items', {}))
        if self.low_priority_mode not in (CLEAN_MODE_DEFAULT, CLEAN_MODE_CUSTOM):
            raise ValueError('low_priority_mode 只能是 default 或 custom')
        if type(self.skip_low_yield) is not bool:
            raise ValueError('skip_low_yield 必须是布尔值')
        minimum = self.get('min_profit', 0)
        if type(minimum) is not int or not 0 <= minimum <= 99_999_999:
            raise ValueError('min_profit 必须是 0 至 99999999 的整数')
        target = self.get('target_profit', 0)
        if type(target) is not int or not 0 <= target <= 99_999_999:
            raise ValueError('target_profit 必须是 0 至 99999999 的整数')
        self.validate_clean_steps()
        stored_keys = self.get('record_keys', None)
        if stored_keys is not None:
            if type(stored_keys) is not dict:
                raise ValueError('record_keys 必须是对象；请删掉该配置项或改正后重试')
            from .route.recorder_bindings import RecorderBindings
            key_problem = RecorderBindings.from_config(stored_keys).validate()
            if key_problem is not None:
                raise ValueError(f'录制按键绑定：{key_problem}')
        overlay = self.get('record_overlay', None)
        if overlay is not None:
            if type(overlay) is not dict or type(overlay.get('show', True)) is not bool:
                raise ValueError('record_overlay.show 必须是布尔值')
            for key in ('x', 'y', 'w', 'h'):
                item = overlay.get(key)
                if item is not None and (type(item) is not int or item < 0):
                    raise ValueError(f'record_overlay.{key} 必须是非负整数')

    def validate_clean_steps(self) -> None:
        if type(self.auto_clean_warehouse) is not bool:
            raise ValueError('auto_clean_warehouse 必须是布尔值')
        if type(self.auto_craft_disk) is not bool:
            raise ValueError('auto_craft_disk 必须是布尔值')
        if self.sell_mode not in SELL_MODES:
            raise ValueError(f'sell_mode 只能是 {" 或 ".join(SELL_MODES)}')
        if self.clean_mode not in (CLEAN_MODE_DEFAULT, CLEAN_MODE_CUSTOM):
            raise ValueError('clean_mode 只能是 default 或 custom')
        if self.is_red_collection and self.auto_clean_warehouse and self.is_warehouse_sell:
            if any('筛选-Z' in group for group in self.clean_filter_groups()):
                raise ValueError('红色品质收集不能批量出售 Z 品质物品')
        if self.is_warehouse_sell and (type(self.sell_interval) is not int or not 1 <= self.sell_interval <= 999):
            raise ValueError('sell_interval 必须是 1 至 999 的整数')
        self._validate_stop_condition()
        if self.auto_clean_warehouse and self.clean_mode == CLEAN_MODE_CUSTOM:
            self.validate_sale_scope(warehouse=self.is_warehouse_sell)

    def validate_sale_scope(self, *, warehouse: bool) -> None:
        """仅在从旧步骤推导本局范围时校验旧格式，独立保存后两个范围互不影响。"""
        if warehouse or (self.get('sell_items', None) is None and self.get('clean_steps', None) is not None):
            steps = self.clean_steps
            if not steps or any(not step.types or not step.qualities for step in steps):
                raise ValueError('自定义出售每一步都要同时选择类型和品质')
            for step in steps:
                self._step_dict(step)
            scope = scope_groups(steps) if warehouse else self.sell_items
            if not scope:
                raise EmptySaleScopeError('自定义出售还没选要卖的品质')
        else:
            _check_sell_items(self.get('sell_items', {}), allow_legacy_keycard=True)
            if not any(self.sell_items.values()):
                raise EmptySaleScopeError('自定义出售还没选要卖的品质')

    def _validate_stop_condition(self) -> None:
        """结束条件只校验当前选中的那一种；未选中模式下保留的输入不参与校验。"""
        mode = self.get('stop_mode', STOP_MODE_OFF)
        if type(mode) is not str or mode not in STOP_MODES:
            raise ValueError('stop_mode 只能是不启用、clock、duration')
        if mode == STOP_MODE_CLOCK:
            stored = self.get('stop_at_time', '')
            if type(stored) is not str or parse_clock(stored) is None:
                raise ValueError('指定时刻结束要填 HH:mm 的停止时刻，例如 22:00')
        elif mode == STOP_MODE_DURATION:
            stored = self.get('max_run_hours', 0.0)
            if (
                type(stored) is bool or type(stored) not in (int, float)
                or not MIN_RUN_HOURS <= stored <= MAX_RUN_HOURS
            ):
                raise ValueError(f'运行时长结束要填 {MIN_RUN_HOURS:g} 至 {MAX_RUN_HOURS:g} 小时')


class BagelMode(Enum):
    """运行模式。"""

    RUN = ConfigItem('跑刀', MODE_RUN, '零携带、零投资入场')
    RED = ConfigItem('红色品质收集', MODE_RED, '零携带跑刀，只把红色（Z）品质物品放入安全箱')
    RALLY = ConfigItem('拉力调查', MODE_RALLY, '三图随机，高危零携带')
    KEYCARD = ConfigItem('开房卡', MODE_KEYCARD, '从邦邦卡包核对门禁卡')
    RECORD = ConfigItem('录制路线', MODE_RECORD, '手动打点，打完保存成路线')
    EXTRACT = ConfigItem('撤离', MODE_EXTRACT, '零携带或预设组合入场，撤离点撤离')
    COMBAT = ConfigItem('战斗', MODE_COMBAT, '预设或常规助战物资入场，遇敌自动战斗，撤离点撤离')


class BagelMap(Enum):
    """地图。"""

    JANUS = ConfigItem('雅努斯幻境', MAP_JANUS)
    OUTSKIRTS = ConfigItem('城郊幻境', MAP_OUTSKIRTS)
    BLACKWATER = ConfigItem('黑水基地', MAP_BLACKWATER)


class BagelDifficulty(Enum):
    """挑战难度。"""

    HAZARD = ConfigItem('高危', DIFFICULTY_HAZARD)
    HARD = ConfigItem('困难', DIFFICULTY_HARD)
    NORMAL = ConfigItem('常规', DIFFICULTY_NORMAL)


class BagelSellMode(Enum):
    """自动出售方式：默认仅卖本局，同时保留旧版批量出售模式。"""

    SAFE = ConfigItem('仅卖本局', SELL_MODE_SAFE, '入仓前只卖本局安全箱物品和撤离奖励')
    WAREHOUSE = ConfigItem('批量出售', SELL_MODE_WAREHOUSE, '入仓后按间隔出售仓库中符合条件的物品')


class BagelCleanMode(Enum):
    """出售范围方案。"""

    DEFAULT = ConfigItem('默认', CLEAN_MODE_DEFAULT, '按当前出售方式的默认范围出售')
    CUSTOM = ConfigItem('自定义', CLEAN_MODE_CUSTOM, '按每种类型点选的品质出售')


def _check_rally_map_modes(value: object) -> None:
    """拉力模式各图配置必须是「已知地图 -> 已知执行方式列表」的对象。"""
    if type(value) is not dict:
        raise ValueError('rally_map_modes 必须是对象')
    for map_id, actions in value.items():
        if map_id not in MAPS:
            raise ValueError(f'拉力模式包含未知地图：{map_id}')
        if type(actions) not in (list, tuple) or any(action not in RALLY_ACTIONS for action in actions):
            raise ValueError(f'拉力模式 {map_id} 的策略只能包含 {"、".join(RALLY_ACTIONS)}')
        if len(set(actions)) != len(actions):
            raise ValueError(f'拉力模式 {map_id} 的策略不能重复')


def _check_low_priority_items(value: object) -> None:
    """低优先级物品配置必须是「已知类型 -> 已知品质列表」的对象；旧配置的单个品质上限也接受。"""
    if type(value) is not dict:
        raise ValueError('low_priority_items 必须是对象')
    for item_type, qualities in value.items():
        if item_type not in LOW_PRIORITY_TYPES:
            raise ValueError(f'低优先级物品类型不在可选范围：{item_type}')
        if type(qualities) is str:
            qualities = (qualities,)
        if type(qualities) not in (list, tuple) or any(quality not in LOW_PRIORITY_QUALITIES for quality in qualities):
            raise ValueError(f'低优先级物品品质不在可选范围：{qualities}')


def _low_priority_qualities(item_type: str, raw: object) -> tuple[str, ...]:
    """把一种类型存下的品质读成有序元组：旧配置的单个上限展开成该档及以下，列表按 C B A S Z 排序。

    不认识的值读成空，启动校验看原值会拦下。
    """
    if type(raw) is str:
        if raw not in LOW_PRIORITY_QUALITIES:
            return ()
        raw = LOW_PRIORITY_QUALITIES[:LOW_PRIORITY_QUALITIES.index(raw) + 1]
    return _item_qualities(item_type, raw)


def _check_sell_items(value: object, *, allow_legacy_keycard: bool = False) -> None:
    """出售范围配置必须是「已知类型 -> 已知品质列表」的对象。"""
    if type(value) is not dict:
        raise ValueError('sell_items 必须是对象')
    for item_type, qualities in value.items():
        if item_type not in SELL_TYPES:
            raise ValueError(f'出售物品类型不在可选范围：{item_type}')
        # 旧设置可能保存门禁卡 C/B/A。读取时只取有效交集，不因过时选项阻断其他有效类型。
        allowed = CLEAN_QUALITIES if allow_legacy_keycard and item_type == '门禁卡' else ITEM_QUALITIES[item_type]
        if type(qualities) not in (list, tuple) or any(quality not in allowed for quality in qualities):
            raise ValueError(f'{item_type}出售品质不在可选范围：{qualities}')


def _item_qualities(item_type: str, raw: object) -> tuple[str, ...]:
    """低优先级与本局出售都只读取该物品实际存在的品质，不把旧配置的低品质升档。"""
    if type(raw) in (list, tuple):
        return tuple(quality for quality in ITEM_QUALITIES.get(item_type, ()) if quality in raw)
    return ()
