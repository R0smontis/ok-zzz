# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/usage.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""正式贝果任务的使用提示；不参与操作、计数或状态流转。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from onedragon.utils.log_utils import log

from .defs import (
    CLEAN_MODE_CUSTOM,
    CLEAN_QUALITIES,
    CLEAN_TYPES,
    DIFFICULTY_HAZARD,
)

if TYPE_CHECKING:
    from .bagel_config import BagelConfig


ROLE_HINT: str = (
    '尽量不用有特殊移动方式的角色，如星见雅、叶瞬光。这类移动可能影响导航和定位。'
)
LOADOUT_TITLE: str = '入场与携带'
LOADOUT_HINT: str = (
    '首次备战可能转存携带物并卸装。撤离和战斗请先清空普通背包和安全箱。'
)
INCOMPLETE_SALE_HINT: str = (
    '某一步的类型或品质未选择，任务无法启动。请补全，或删掉这一步。'
)
FEEDBACK_HINT: str = '反馈时，请提供停止原因、发生时间、所用角色、次数设置、清理开关、出售方案和相关日志。如果程序保存了现场截图，请一并提供。'

# 每条说明由短标题和正文组成；启动检查用有序列表，其余按需展开。
HELP_SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        '开始前',
        (
            (
                '解锁入口',
                '解锁贝果计划快捷手册入口及「录像店－房间」传送点。'
                '首次入场时，程序先传送到该地点，再从快捷手册进入贝果。',
            ),
            ('预留空位', '给贝果仓库预留空位。'),
            ('选择角色', ROLE_HINT),
            (
                '核对设置',
                '设置只用于当前账号和应用组。切换后，请核对模式、地图、难度、次数、蓝图优先、自动出售和出售范围。',
            ),
            (
                '挑战难度',
                '跑刀默认高危。撤离和战斗限常规、困难。开房卡固定高危。'
                '常规的推荐装备价值是 12000，困难是 72100，高危是 258000。',
            ),
            (
                '选择路线',
                '按当前地图和难度选择路线。撤离和战斗需要后台手柄，指定路线或各出生点的开启路线都须以撤离点收尾。'
                '预设留空时，撤离须零携带，常规战斗须预先开启游戏助战物资。困难战斗须填唯一的预设名。',
            ),
        ),
    ),
    (
        '何时结束',
        (
            (
                '成功次数：0–1000',
                '填 0 表示不限。成功入仓且结算检查通过后计数；失败局和空箱局不计。'
                '达到上限后，程序完成结算和返回，再结束任务。',
            ),
            (
                '连续失败次数：1–10',
                '完成失败结算后，全局或同一路线连续失败达到上限则停止，否则重开。'
                '撤离和战斗仅在确认 DEFEAT 后按失败结算。'
                '填 1 表示首次失败结算后停止。',
            ),
            (
                '计数方式',
                '成功次数按本次任务累计。成功入仓后，全局和这条路线的连续失败清零，其他路线的计数保留。'
                '空箱局和非支持出生点既不增加也不清零；暂停恢复不清零；新任务重新计数。',
            ),
            ('提前停止', '未达到次数上限时，程序也可能停止。条件见「满仓或异常」。'),
        ),
    ),
    (
        '蓝图优先',
        (
            ('默认开启', '蓝图优先于非蓝图。多张蓝图按 Z、S、A、B、C、未知的顺序选择，同品质不对换。'),
            ('满箱对换', '蓝图先换出最低优先级非蓝图，不受品质限制。箱内全是蓝图时，只用更高品质蓝图对换。'),
            ('叠放与件数', '材料和战术道具先叠到箱内同一种上，不占新格。箱满且优先级相同时，件数更多的一格才换入。'),
            ('特殊奖励', '特殊奖励指菲林、零号业绩。同品质时高于贵重物品，但不跨品质优先；开启本开关时仍低于蓝图。'),
            ('关闭开关', '先比非材料，再比品质和类型。同品质时，特殊奖励 > 贵重物品 > 蓝图 > 门禁卡 > 战术棱镜 > 装备 > 战术道具 > 其他。'),
            ('识别限制', '只看物品格角标，不按名称或解锁状态判断。角标未识别时按其他处理，无法保证蓝图优先。'),
            ('仅影响局内入箱', '不改变收集范围，不因获得蓝图停止。仓库是否出售取决于自动出售开关和出售方案。'),
        ),
    ),
    (
        '出售哪些物品',
        (
            ('出售风险', '范围包含已有库存。安全箱内符合条件的物品也可能被出售。'),
            (
                '默认方案',
                '先出售贵重物品、战术棱镜的 C/B/A/S 品质，再出售其他物品的 C/B/A 品质。'
                'S 品质其他物品保留，包括金色蓝图和材料；同时保留全部 Z 品质、装备、战术道具和门禁卡。',
            ),
            (
                '自定义方案',
                '每步至少选一种类型和一种品质。物品同时符合两项才出售。'
                '选择 Z 品质或装备时，也按此规则出售。步骤按从上到下的顺序执行。'
                '选择其他类型和 S 品质时，金色蓝图和 S 品质材料也会出售。切换方案不清空自定义步骤。',
            ),
            (
                '选项不完整',
                '开启自动出售时，自定义方案没有步骤或有步骤未选全，任务无法启动。',
            ),
            ('关闭自动出售', '只入仓，不出售。首次备战仍会核对携带物。'),
        ),
    ),
    (
        '何时出售',
        (
            (
                '出售间隔：1–999',
                '只计有物品且全部入仓的次数，失败局也计入。空箱和出生点重选不计。'
                '暂停或失败重开不清零；新任务重新计数。',
            ),
            ('出售完成', '用于出售间隔的入仓次数归零。筛选到 0 件并正常取消，也归零。'),
            (
                '达到成功上限',
                '最后一个有物品的结算未到间隔，也会出售。'
                '手动或异常结束不追加出售；失败局仍按间隔处理。',
            ),
            (
                '出售上限',
                '同一结算最多出售一轮。一轮包含方案的全部步骤，步骤之间不再入仓。',
            ),
        ),
    ),
    (
        LOADOUT_TITLE,
        (
            (
                '首次备战',
                LOADOUT_HINT + '每次任务仅首次入场前允许自动清空。仓库画面或携带数量无法核实时停止。',
            ),
            (
                '每次入场前',
                '跑刀和无预设撤离须零携带，开房卡只允许安全箱带一张门禁卡。套用预设后须有装备，两个容器均为空。'
                '高危需连续两次在新画面读到零投资。常规或困难出现投资页时停止。',
            ),
            ('从局内启动', '只接续已结算的对局。检测到对局进行中、暂停菜单或投资页时停止。'),
            (
                '启动时转存',
                '遗留物品不计成功次数、失败次数或出售间隔。后台手柄从结算仓库启动只入仓。键鼠开启自动出售时，满仓或部分入仓可能触发出售。',
            ),
        ),
    ),
    (
        '满仓或异常',
        (
            (
                '满仓或物品未存完',
                '开启自动出售时，程序可按方案提前出售一轮。还有物品未存入仓库时，再入仓一次。'
                '重试后仍有物品未存完，或状态不明时停止。',
            ),
            (
                '是否继续',
                '普通背包和安全箱均为空且仓库容量可读时，即使满仓也可继续。关闭自动出售时，仍有物品或状态不明则停止。',
            ),
            ('空箱', '背包和安全箱均空时跳过出售，仍核对仓库容量。连续 3 次空箱结算后停止重开。'),
            ('出生点重选', '跑刀和开房卡未命中路线不计失败。连续 4 局未命中后返回入口并停止重开。'),
            ('人工接管', '带预设未命中路线、撤离时间不足或撤离未确认时停止输入。游戏倒计时可能继续，请及时接管。'),
            (
                '操作失败',
                '退出、入仓、出售或返回失败时，程序立即停止，不再重开。请先查看日志中的停止原因。',
            ),
        ),
    ),
)


def log_start(config: BagelConfig, room_name: str | None = None) -> None:
    """仅在配置和资源校验通过后说明本次将执行的动作。

    Args:
        config: 本次任务的配置。
        room_name: 开房卡模式的房间显示名称；跑刀为 None。
    """
    limit = str(config.max_success_rounds) if config.max_success_rounds else '不限'
    if getattr(config, 'is_rally', False) is True:
        log.info('拉力调查 · 高危 · 各地图策略 %s · 房间 %s', config.rally_map_modes, room_name or '无')
    elif config.is_keycard:
        log.info(
            '开房卡模式：即将进入%s·%s，开「%s」。成功次数上限：%s。连续失败上限：%s。'
            '成功指刷开房卡门且有物资入仓。',
            config.map, config.run_difficulty, room_name or config.keycard_room, limit, config.max_consecutive_failures,
        )
        if config.auto_buy_keycard:
            log.info('自动购买房卡：开启，缺卡时自动前往常驻商店购买 %s 张（上限 30 张）。', config.buy_keycard_count)
        else:
            log.info('仓库没有该房间的卡（不自动购买）或刷卡处显示没有该卡时任务结束。')
        if config.keycard_reserve > 0:
            log.info(
                '保留张数：%s。入场前读取邦邦卡包，刷卡前再次确认，剩余不多于 %s 张时不刷卡。',
                config.keycard_reserve, config.keycard_reserve,
            )
    else:
        log.info(
            '即将进入%s·%s。成功次数上限：%s。连续失败上限：%s。',
            config.map, config.run_difficulty,
            limit,
            config.max_consecutive_failures,
        )
        if config.is_red_collection:
            log.info(
                '红色品质收集模式：只把红色（Z）品质物品放入安全箱；其他品质跳过，随全部拾取进背包并在退出时丢失。'
            )
    log.info(
        '蓝图优先：%s。仅影响局内入箱，仓库出售按当前方案执行。',
        '开启' if config.blueprint_priority else '关闭',
    )
    minimum = getattr(config, 'min_profit', 0) or 0
    if minimum > 0:
        log.info(
            '最低收益：%s。安全箱带出物资价值达到该值才正常退出或撤离；未达标或价值未核实时停止并保留局内现场。',
            f'{minimum:,}',
        )
    target = getattr(config, 'target_profit', 0) or 0
    if target > 0:
        log.info(
            '目标收益：%s 金币。仅累计成功入仓局的安全箱已核实带出价值，达到后任务才正常结束；'
            '未核实价值不计入，设置后不再按成功局数上限结束。',
            f'{target:,}',
        )
    if config.auto_clean_warehouse and getattr(config, 'sell_mode', None) == 'safe':
        log.info('仅卖本局：入仓前核对安全箱与撤离奖励，旧库存不参与。范围 %s', config.active_sell_items)
    elif config.auto_clean_warehouse:
        log.info(
            '出售间隔：%s 次非空入仓；正常达到成功上限时补卖。计数不跨任务。',
            config.sell_interval,
        )
        log.info(
            '满仓或入仓后残留时，最多出售一轮，一轮包含方案的全部步骤；有残留再入仓一次，仍残留或状态不明则停止。安全箱物品也在筛选范围内。'
        )
        groups = config.clean_filter_groups()
        custom = config.clean_mode == CLEAN_MODE_CUSTOM
        log.info('自动出售已开启，使用%s方案，共 %s 步：', '自定义' if custom else '默认', len(groups))
        for index, areas in enumerate(groups, start=1):
            types = '、'.join(name for name in CLEAN_TYPES if f'筛选-{name}' in areas)
            qualities = '/'.join(name for name in CLEAN_QUALITIES if f'筛选-{name}' in areas)
            log.info('第 %s 步：类型「%s」；品质「%s」。', index, types, qualities)
        skipped = config.keycard_skipped_steps()
        if skipped:
            log.info('开房卡模式不出售门禁卡：自定义第 %s 步只含门禁卡，整步跳过。', '、'.join(map(str, skipped)))
        elif config.is_keycard and custom:
            log.info('开房卡模式不出售门禁卡：自定义步骤里的「门禁卡」已去掉。')
        if not custom:
            log.info('默认保留 S 品质其他物品，包括金色蓝图和材料；同时保留全部 Z 品质、装备、战术道具和门禁卡。')
        elif any('筛选-其他' in areas and '筛选-S' in areas for areas in groups):
            log.info('当前自定义方案包含 S 品质其他物品，金色蓝图和 S 品质材料也会出售。')
        log.info('同一步内类型和品质须同时符合。已有库存也会出售。')
    else:
        log.info('清理仓库已关闭。程序只入仓，不出售物品。')
    log.info(
        '普通背包和安全箱均空时跳过出售，核对仓库容量后可继续。'
    )
    log.info(
        '首次入场时，程序先传送到「录像店－房间」，再从快捷手册进入贝果。'
        '后续各局正常返回主页面时，不重复传送。'
    )
    log.info('%s启动时若有未结算对局，请先手动处理。', LOADOUT_HINT)
    if config.uses_loadout:
        if config.loadout_preset:
            log.info('%s模式使用预设「%s」。未命中撤离路线、时间不足或撤离未确认时，请及时接管，游戏可能继续计时。',
                     '战斗' if config.is_combat else '撤离', config.loadout_preset)
            if not config.is_combat:
                log.info('预设撤离仅在通往撤离点的最后一段和锚点处自动应战。')
        elif config.is_combat:
            log.info('常规战斗只使用游戏助战物资；发现自有装备、未启用助战或容器非空时停止。')
        else:
            log.info('撤离模式零携带入场。未命中路线时退出重选，时间不足或撤离未确认时停止输入。')
        return
    if getattr(config, 'uses_keycard', False) is True:
        log.info('入场前核对零携带，刷卡使用邦邦卡包内的门禁卡。')
    elif config.is_red_collection:
        log.info('红色品质收集模式须核对零携带。')
    else:
        log.info('跑刀模式须核对零携带。')
    if config.run_difficulty == DIFFICULTY_HAZARD:
        log.info('高危入场前须在两张新画面上核对投资金额均为零。')
    log.info(
        '出生点重选规则：只收集已在路线编辑器中开启路线（开房卡为入口段）的出生点；其他出生点退出重开，'
        '不计成功、不清理仓库、不计入连续失败；连续 4 局未命中已开启路线后，安全返回入口并停止重开。'
    )


def stop_guidance(status: str | None) -> str:
    """依据已返回的原因补充处理建议，不改变成功与失败判定。"""
    reason = status or ''
    if '视为爆仓' in reason or '自动清理关闭' in reason:
        return '携带物尚未清空，程序已停止。本局不计成功。请核对背包、安全箱和仓库中的物品，再人工腾出空位。'
    if '仅部分入仓' in reason and '安全箱' in reason:
        return (
            '部分物品已入仓，安全箱尚未清空。程序已停止重复点击「放入仓库」。'
            '本局不计成功，也不会继续清理仓库或开始下一局。'
            '请核对安全箱中的剩余物品，再检查仓库中已收到的物品。'
        )
    if '仅部分入仓' in reason:
        return (
            '部分物品已入仓，携带物尚未清空。程序已停止重复点击「放入仓库」。'
            '本局不计成功，也不会继续清理仓库或开始下一局。'
            '请核对安全箱和背包中的剩余物品，再检查仓库中已收到的物品。'
        )
    if '仓库已满且安全箱仍有物资' in reason:
        return (
            '仓库已满，安全箱仍有物品。程序已停止入仓。本局不计成功。'
            '程序不会出售物品腾出空位，也不会开始下一局。'
            '请先核对安全箱和仓库中的物品，再人工腾出仓库空位。'
        )
    if '连续 3 局背包和安全箱均为空' in reason:
        return '连续 3 次空箱结算，未计成功。程序已完成返回流程，停止重开。'
    if '接管' in reason:
        return '自动操作已停止，游戏可能继续计时，请立即接管当前对局。'
    if '已完成仓库结算，停止自动重开' in reason:
        return (
            '连续失败达到上限，失败局已完成结算，不再重开。本局不计成功。当前停在结算仓库。'
            '请查看日志和现场截图，检查失败原因，再决定是否重新启动任务。'
        )
    if '自定义清理每一步都要同时选择类型和品质' in reason:
        return INCOMPLETE_SALE_HINT
    if reason == '人工结束':
        return '任务已按停止操作结束。请核对当前画面和携带物，再决定是否重新启动。'
    return '程序已停止，请检查现场。请先处理上述原因，再决定是否重新启动任务。'


def log_screenshot(path: Path | None) -> None:
    """只展示确实保存下来的现场截图路径。"""
    try:
        if path is not None and path.is_file() and path.stat().st_size > 0:
            log.info('现场截图：%s', path.resolve())
            return
    except OSError:
        log.warning('无法核对现场截图文件。', exc_info=True)
    log.warning('本次未确认保存现场截图。请查看相关日志。')


def log_feedback() -> None:
    """从实际日志处理器读取路径，兼容自定义日志位置。"""
    log.info(FEEDBACK_HINT)
    paths = {
        str(handler.baseFilename)
        for handler in log.handlers
        if hasattr(handler, 'baseFilename')
    }
    if paths:
        log.info('当前日志：%s', '、'.join(sorted(paths)))
    else:
        log.info('日志默认在程序运行目录的 .log/；如已配置其他路径，请以该路径为准。')
