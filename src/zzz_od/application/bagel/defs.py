# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/defs.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果计划的路径基准与业务常量。

应用元数据（``APP_ID``、``APP_NAME``、``PLUGIN_*``）在 ``bagel_const``。
"""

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
# 城郊高危取自录屏的备战页，城郊困难、常规按与雅努斯相同处理，尚未实机核对。
DIFFICULTY_RECOMMENDED_VALUES: dict[str, str] = {
    DIFFICULTY_NORMAL: '12000',
    DIFFICULTY_HARD: '72100',
    DIFFICULTY_HAZARD: '258000',
}

RECOMMENDED_VALUE: str = DIFFICULTY_RECOMMENDED_VALUES[DIFFICULTY_HAZARD]

# 电子保险箱界面显示的点按参考次数，只写进日志，不决定解锁是否完成（以进度条满为准）。
SAFE_UNLOCK_HITS: int = 4

# 仓库清理：default 按下面的两步出售；custom 按 clean_steps 顺序出售。
CLEAN_MODE_DEFAULT: str = 'default'
CLEAN_MODE_CUSTOM: str = 'custom'
CLEAN_TYPES: tuple[str, ...] = ('贵重物品', '战术棱镜', '其他', '装备', '战术道具', '门禁卡')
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

# 运行模式：跑刀零携带进雅努斯幻境；开房卡带 1 张门禁卡进城郊幻境高危，只搜一个房间；
# 撤离模式穿预设组合入场，走到撤离点长按锚点撤离（消耗武备耐久）；
# 战斗模式同样穿预设组合入场，遇敌交权给宿主自动战斗，清场后续走，路线走完撤离。
MODE_RUN: str = 'run'
MODE_KEYCARD: str = 'keycard'
MODE_RECORD: str = 'record'
MODE_EXTRACT: str = 'extract'
MODE_COMBAT: str = 'combat'
MODES: tuple[str, ...] = (MODE_RUN, MODE_KEYCARD, MODE_RECORD, MODE_EXTRACT, MODE_COMBAT)
DEFAULT_MODE: str = MODE_RUN
#: 穿预设组合入场、路线走完去撤离点长按锚点撤离的模式：撤离与战斗。
#: 入场跳过零携带核对改为预设选择、享受撤离时间预算、收尾走锚点撤离的模式集合。
LOADOUT_MODES: tuple[str, ...] = (MODE_EXTRACT, MODE_COMBAT)

MAP_JANUS: str = '雅努斯幻境'
MAP_OUTSKIRTS: str = '城郊幻境'
MAPS: tuple[str, ...] = (MAP_JANUS, MAP_OUTSKIRTS)
#: 开房卡模式固定的难度。
KEYCARD_DIFFICULTY: str = DIFFICULTY_HAZARD
#: 每种模式的默认地图：配置缺 ``map`` 时用。跑刀两张图都能选；开房卡的地图跟着房间走，
#: 只能选登记了房间的地图，由启动检查和设置页对照房间清单确认。
MODE_DEFAULT_MAPS: dict[str, str] = {
    MODE_RUN: MAP_JANUS, MODE_KEYCARD: MAP_OUTSKIRTS, MODE_RECORD: MAP_JANUS,
    MODE_EXTRACT: MAP_JANUS, MODE_COMBAT: MAP_JANUS,
}
#: 每种模式当前可选的难度。
MODE_DIFFICULTIES: dict[str, tuple[str, ...]] = {
    MODE_RUN: DIFFICULTIES, MODE_KEYCARD: (KEYCARD_DIFFICULTY,), MODE_RECORD: DIFFICULTIES,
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
#: 撤离锚点长按的最短时长（秒）：进度环时长没有实测帧，录像只见到提示出现时
#: 环已填充约 30%（1 fps 抽样）；机械保险箱的 5 秒已实证偏长，这里取保守的 4 秒，
#: 倒计时标题出现即提前松手，不依赖按满。
#: TODO(unverified): 撤离锚点长按时长与进度环行为没有实机帧核对，
#: 见 docs/bagel-handoff.md 已知问题「extract 缺的四类帧」。
EXTRACT_HOLD_SECONDS: float = 4.0
