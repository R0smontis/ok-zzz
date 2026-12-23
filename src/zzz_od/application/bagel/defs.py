# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/defs.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from onedragon.utils import os_utils

from .bagel_const import APP_ID

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

RESOURCE_ROOT: Path = Path(os_utils.get_work_dir())
"""自带资源的根目录（工作目录）；模板、出生点、地图底图都在其下的 ``assets/``。"""


def pad_driven(ctx: ZContext) -> bool:
    """ok-zzz 后台模式：按键走虚拟手柄，点击与拖拽走窗口消息，不动前台窗口和系统光标。

    只认控制器上真正的 True：缺这个属性的控制器按前台处理。
    """
    return getattr(ctx.controller, 'background_mode', False) is True


def get_plugin_data_dir(ctx: ZContext) -> Path:
    """插件运行期数据目录，存放自定义路线、开启选择、路线记录与现场截图。

    放在插件目录之外，插件更新替换整个目录时用户数据不会被删掉。
    路径由主程序按 ``APP_ID`` 分配（当前是 ``plugin_data/<APP_ID>``），插件不自己拼，
    主程序改了目录规则，插件跟着走。

    主程序 v2.6.1 才提供 ``get_plugin_data_dir``。更早的版本没有这个接口，
    这时按同一规则自己拼 ``plugin_data/<APP_ID>``，路径与新版一致，数据不会分家。

    Args:
        ctx: 运行上下文，用它提供的接口取目录。

    Returns:
        主程序分配的插件数据目录；旧版主程序下为工作目录里的 ``plugin_data/<APP_ID>``。
    """
    getter = getattr(ctx, 'get_plugin_data_dir', None)
    if callable(getter):
        return Path(getter(APP_ID))
    return Path(os_utils.get_path_under_work_dir('plugin_data', APP_ID))

DIFFICULTY_NORMAL: str = '常规'
DIFFICULTY_HARD: str = '困难'
DIFFICULTY_HAZARD: str = '高危'
DIFFICULTIES: tuple[str, ...] = (DIFFICULTY_NORMAL, DIFFICULTY_HARD, DIFFICULTY_HAZARD)
DEFAULT_DIFFICULTY: str = DIFFICULTY_HAZARD

# 各难度推荐装备价值：常规 12000，困难 72100，高危 258000。雅努斯幻境与城郊幻境共用；
# 两图三个难度的选图页均已实机核对，城郊常规备战页也显示 12000。
DIFFICULTY_RECOMMENDED_VALUES: dict[str, str] = {
    DIFFICULTY_NORMAL: '12000',
    DIFFICULTY_HARD: '72100',
    DIFFICULTY_HAZARD: '258000',
}

RECOMMENDED_VALUE: str = DIFFICULTY_RECOMMENDED_VALUES[DIFFICULTY_HAZARD]

# 电子保险箱界面显示的点按参考次数，只写进日志，不决定解锁是否完成（以进度条满为准）。
SAFE_UNLOCK_HITS: int = 4

# 仓库清理：default 按默认方案出售；custom 按自定义范围出售。
CLEAN_MODE_DEFAULT: str = 'default'
CLEAN_MODE_CUSTOM: str = 'custom'
# 出售模式：safe 仅卖本局安全箱物品和撤离奖励，warehouse 保留旧版批量出售（按间隔清整个仓库）。
SELL_MODE_SAFE: str = 'safe'
SELL_MODE_WAREHOUSE: str = 'warehouse'
SELL_MODES: tuple[str, ...] = (SELL_MODE_SAFE, SELL_MODE_WAREHOUSE)
DEFAULT_SELL_MODE: str = SELL_MODE_SAFE
# 类型名与游戏仓库「快速选择」的类型筛选一致；顺序与 LOW_PRIORITY_TYPES 的同名类型对齐。
CLEAN_TYPES: tuple[str, ...] = ('贵重物品', '战术棱镜', '装备', '战术道具', '门禁卡', '其他')
SELL_DISK: str = '数据存盘'
CLEAN_OTHER_TYPES: tuple[str, ...] = ('材料', '蓝图', SELL_DISK)
"""仓库「其他」合并筛选的物品类型。"""
CLEAN_TYPE_NOTES: dict[str, str] = {'其他': '、'.join(CLEAN_OTHER_TYPES)}
CLEAN_QUALITIES: tuple[str, ...] = ('C', 'B', 'A', 'S', 'Z')
# 每步分别保存类型和品质，不能合并成一组，否则会卖掉 S 品质其他物品。
DEFAULT_CLEAN_STEPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (('贵重物品', '战术棱镜'), ('C', 'B', 'A', 'S')),
    (('其他',), ('C', 'B', 'A')),
)
DEFAULT_CLEAN_FILTER_GROUPS: tuple[tuple[str, ...], ...] = tuple(
    tuple(f'筛选-{name}' for name in (*types, *qualities))
    for types, qualities in DEFAULT_CLEAN_STEPS
)

# 低优先级物品：类型 -> 选中的品质，该类型选中品质的物品中途不拖进安全箱，搜完随「全部拾取」进背包。
# 名称与物品识别的类型角标一致；金币本来就不入箱，「其他」未认出角标、本来就不拖。
# 特殊奖励（菲林、零号业绩）不可选，始终按原优先级入箱。
LOW_PRIORITY_BLUEPRINT: str = '蓝图'
"""蓝图优先开启时，这一类不参与低优先级物品。"""
LOW_PRIORITY_QUALITIES: tuple[str, ...] = ('C', 'B', 'A', 'S', 'Z')
DEFAULT_LOW_PRIORITY_ITEMS: dict[str, tuple[str, ...]] = {
    '装备': ('C', 'B', 'A'),
    '战术道具': ('C', 'B', 'A'),
    '材料': ('C', 'B', 'A'),
}
"""低优先级物品的默认方案：A 及以下的装备、战术道具和材料。首次切到自定义时也从这里开始。"""

ITEM_QUALITIES: dict[str, tuple[str, ...]] = {
    '贵重物品': CLEAN_QUALITIES,
    '战术棱镜': CLEAN_QUALITIES,
    '装备': CLEAN_QUALITIES,
    '战术道具': CLEAN_QUALITIES,
    '材料': CLEAN_QUALITIES,
    LOW_PRIORITY_BLUEPRINT: CLEAN_QUALITIES,
    '门禁卡': ('S', 'Z'),
    SELL_DISK: ('S', 'Z'),
}
"""游戏物品实际存在的品质。仓库「其他」是合并筛选项，不是单独的物品类型。"""
SELL_TYPES: tuple[str, ...] = tuple(ITEM_QUALITIES)
"""仅卖本局允许按类型选择的物品。"""
LOW_PRIORITY_TYPES: tuple[str, ...] = tuple(name for name in SELL_TYPES if name != SELL_DISK)
"""低优先级物品与仅卖本局共用显示顺序，末尾的数据存盘仅在出售范围中显示。"""
DEFAULT_SELL_ITEMS: dict[str, tuple[str, ...]] = {
    '贵重物品': ('C', 'B', 'A', 'S'),
    '战术棱镜': ('C', 'B', 'A', 'S'),
    '材料': ('C', 'B', 'A', 'S'),
}
"""仅卖本局默认出售 C 至 S 级贵重物品、战术棱镜和材料。"""

# 低出货跳过：路线点类型 -> 出货格数上限，不超过上限就直接关面板，不搬运也不全部拾取。
LOW_YIELD_SKIP_MAX: dict[str, int] = {
    'mechanical_safe': 3,
    'mechanical_safe_optional': 3,
    'data_chassis': 3,
    'briefcase': 1,
}
# 额外低出货跳过：路线点类型 -> (出货格数, 第 1 格品质, 第 1 格类型)。
# 出货恰好等于该格数、第 1 格确认是该品质该类型时直接关面板；类型与 item_vision 的类型名一致。
LOW_YIELD_FIRST_ITEM_SKIP: dict[str, tuple[int, str, str]] = {
    'briefcase': (2, 'A', '材料'),
}
# 按第 1 格判断时，从数清格数起最多等这么久让第 1 格确认；超时就放弃这条规则照常搜查。
LOW_YIELD_FIRST_ITEM_WAIT_SECONDS: float = 3.0

# 运行模式：跑刀零携带进单图；开房卡刷仓库门禁卡；拉力模式三图随机高危，按各图策略执行跑刀、开房卡或跳过。
MODE_RUN: str = 'run'
MODE_RED: str = 'red'
MODE_KEYCARD: str = 'keycard'
MODE_RALLY: str = 'rally'
MODE_RECORD: str = 'record'
MODE_EXTRACT: str = 'extract'
MODE_COMBAT: str = 'combat'
MODES: tuple[str, ...] = (MODE_RUN, MODE_RED, MODE_KEYCARD, MODE_RECORD, MODE_EXTRACT, MODE_COMBAT, MODE_RALLY)
DEFAULT_MODE: str = MODE_RUN
#: 支持选择预设、使用撤离时间预算且必须走锚点的模式。撤离允许不带预设。
LOADOUT_MODES: tuple[str, ...] = (MODE_EXTRACT, MODE_COMBAT)

MAP_JANUS: str = '雅努斯幻境'
MAP_OUTSKIRTS: str = '城郊幻境'
MAP_BLACKWATER: str = '黑水基地'
MAP_RALLY: str = '拉力调查模式'
"""选图页最下方的拉力调查模式入口名称；实际局内会随机进入三张地图之一。"""
MAPS: tuple[str, ...] = (MAP_JANUS, MAP_OUTSKIRTS, MAP_BLACKWATER)
SELECT_PAGE_MAPS: tuple[str, ...] = (MAP_OUTSKIRTS, MAP_JANUS, MAP_BLACKWATER, MAP_RALLY)
"""选图页左栏的地图与模式入口，按页面从上到下排列，每项在 ``贝果-选图`` 有同名区域。"""
#: 开房卡与拉力模式固定的难度。
KEYCARD_DIFFICULTY: str = DIFFICULTY_HAZARD
RALLY_DIFFICULTY: str = DIFFICULTY_HAZARD
#: 拉力模式单张地图可选的执行方式；空元组表示跳过，同时开启跑刀与开房卡时同出生点优先跑刀。
RALLY_ACTION_RUN: str = 'run'
RALLY_ACTION_KEYCARD: str = 'keycard'
RALLY_ACTIONS: tuple[str, ...] = (RALLY_ACTION_RUN, RALLY_ACTION_KEYCARD)
DEFAULT_RALLY_MAP_MODES: dict[str, tuple[str, ...]] = {
    MAP_JANUS: (RALLY_ACTION_RUN,),
    MAP_OUTSKIRTS: (RALLY_ACTION_RUN,),
    MAP_BLACKWATER: (RALLY_ACTION_RUN,),
}
#: 每种模式的默认地图：配置缺 ``map`` 时用。跑刀可选全部地图；开房卡的地图跟着房间走，
#: 只能选登记了房间的地图，由启动检查和设置页对照房间清单确认。
MODE_DEFAULT_MAPS: dict[str, str] = {
    MODE_RALLY: MAP_JANUS, MODE_RUN: MAP_JANUS, MODE_RED: MAP_JANUS, MODE_KEYCARD: MAP_OUTSKIRTS, MODE_RECORD: MAP_JANUS,
    MODE_EXTRACT: MAP_JANUS, MODE_COMBAT: MAP_JANUS,
}
#: 每种模式当前可选的难度。
MODE_DIFFICULTIES: dict[str, tuple[str, ...]] = {
    MODE_RALLY: (RALLY_DIFFICULTY,), MODE_RUN: DIFFICULTIES, MODE_RED: DIFFICULTIES, MODE_KEYCARD: (KEYCARD_DIFFICULTY,),
    MODE_RECORD: DIFFICULTIES,
    # 撤离/战斗不上高危：失败全损且消耗武备耐久（方案第 3 节）。
    MODE_EXTRACT: (DIFFICULTY_NORMAL, DIFFICULTY_HARD),
    MODE_COMBAT: (DIFFICULTY_NORMAL, DIFFICULTY_HARD),
}
#: 点按交互键 F 的按住时长（秒）：拾取、普通箱、门、全部拾取、电子保险箱都用它。
#: 2026-11-27 四次实机：0.05 秒的点按在提示可见时屡屡不开面板，而导航层
#: 全程验证过的手柄点按是 0.12 秒（含结算页手动补按当场生效的同一枚 A）。
#: 交互是离散触发，扫描窗口未必吃得下 50ms；统一按 0.12 秒。
INTERACT_TAP_SECONDS: float = 0.12
#: 手柄模式拾取与「全部拾取」的按住时长（秒）：手柄 UI 里这两处都是**长按**——
#: 录像实证进度环绕 A 填充约 0.7 秒才生效（V2 89.5-90.2s），键帽上方带白色 ▼
#: 长按标记；V1 玩家口播「长按a拾取」。开箱与 QTE 是点按、不受此影响。
#: 键盘模式拾取仍是点按 F，故该时长只在后台手柄模式使用。
INTERACT_HOLD_SECONDS: float = 0.9
#: 开房卡模式出售时一律跳过的类型，防止卖掉要用的卡。
KEYCARD_KEEP_TYPES: tuple[str, ...] = ('门禁卡',)

#: 撤离模式的撤离点关闭时间（剩余秒数）：困难剩 5 分钟、常规没有观察到关闭——
#: 按方案「困难剩 5 分钟、高危剩 10 分钟时普通和付费撤离点关闭」登记；
#: 常规没有实测证据，取与困难相同的保守值，宁可早撤也不拖到关闭。
#: 注意本表只含撤离可选的两个难度；高危不出现在撤离模式。
EXTRACTION_CLOSES_AT: dict[str, int] = {
    DIFFICULTY_NORMAL: 300,
    DIFFICULTY_HARD: 300,
}
#: 撤离安全余量（秒）：到达撤离点、长按激活（倒计时约 3 秒）都要时间，
#: 加上定位漂移与战斗耽搁的缓冲。预算线 = 关闭时间 + 余量。
EXTRACTION_MARGIN_SECONDS: int = 120
#: 单次长按上限。录像 B 的两处锚点进度环在倒计时出现时消失，识别到倒计时即松开。
#: 手柄实际按压时长尚未在本账号核实。
EXTRACT_HOLD_SECONDS: float = 4.0
#: 自动买卡每次把房间补到「保留张数 + 这么多张」，即补到这么多张可用的卡。
KEYCARD_TOPUP: int = 3
#: 自动买卡「本次最多买」的默认张数与上限。
KEYCARD_BUY_LIMIT_DEFAULT: int = 10
KEYCARD_BUY_LIMIT_MAX: int = 999
#: 自动合成「高速迷宫存盘」的触发门槛：累计带出实际入仓的数据存盘达到此张数后触发合成。
CRAFT_DISK_TRIGGER_COUNT: int = 3

# 结束条件：空串表示按局数（默认）、clock 指定时刻、duration 运行时长，三选一互斥。
STOP_MODE_OFF: str = ''
STOP_MODE_CLOCK: str = 'clock'
STOP_MODE_DURATION: str = 'duration'
STOP_MODES: tuple[str, ...] = (STOP_MODE_OFF, STOP_MODE_CLOCK, STOP_MODE_DURATION)
#: 预计运行超过 12 小时提醒确认（不拒绝启动，兼容通宵与跨日挂机）。
LONG_RUN_WARN_SECONDS: int = 12 * 60 * 60
#: 指定时刻距启动不足 5 分钟时提醒可能只跑 1 局就结束。
SOON_STOP_WARN_SECONDS: int = 5 * 60
#: 运行时长默认小时数与允许范围（0.1 小时 = 6 分钟，上限 24 小时与指定时刻窗口对齐）。
DEFAULT_MAX_RUN_HOURS: float = 2.0
MIN_RUN_HOURS: float = 0.1
MAX_RUN_HOURS: float = 24.0
