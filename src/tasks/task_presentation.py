"""Task behavior descriptions, shared by cards and the daily editor."""
from functools import wraps
import re

DEBUG_APPS = {'mouse_sensitivity_checker', 'predefined_team_checker',
              'operation_debug', 'screenshot_helper'}

TASK_DESCRIPTIONS = {
    'charge_plan': '按计划顺序刷取材料或驱动盘；每条计划可设置燃竭双倍和单倍次数，记录完成次数，体力不足时按恢复设置处理',
    'notorious_hunt': '挑战选定的恶名狩猎副本，按编队与战斗配置完成每周计划次数',
    'shiyu_defense': '逐个挑战式舆防卫战节点，使用预备编队并在设定的最大节点结束',
    'withered_domain': '按挑战配置探索枯萎之都，选择事件、商店与战斗，完成每日或每周计划',
    'lost_void': '进入选定的迷失之地任务，按挑战配置完成探索；矩阵行动可指定角色编队',
    'world_patrol': '按路线清单锄大地；卡住或界面消失时按重试策略处理',
    'bagel': '在迷宫诡域搜刮入箱、退出后入仓，或手动录制路线',
    'suibian_temple': '领取随便观收益，执行游历和经营，并按指定优先级兑换物品',
    'intel_board': '按情报板设置执行经验刷取，并可在完成后继续体力计划',
    'commission_assistant': '在委托中处理对话、剧情与战斗；按选项和点击间隔推进',
    'random_play': '选择推荐角色并完成录像店营业，领取经营收益',
    'life_on_line': '按配置完成真拿命验收挑战，使用指定战斗模板',
    'drive_disc_dismantle': '按弃置标记、等级和品质筛选驱动盘并拆解',
    'redemption_code': '逐个输入配置的兑换码，领取可用奖励',
    'email': '进入邮件页面，领取可领取的邮件附件',
    'coffee': '前往指定咖啡店，领取咖啡及体力奖励',
    'engagement_reward': '领取每日活跃度档位奖励',
    'city_fund': '领取丽都城募中已解锁的奖励',
    'ridu_weekly': '领取已完成的丽都周纪奖励',
    'daily_signin': '前往选定的每日签到地点完成签到',
    'notify': '发送当前任务运行结果通知',
    'mouse_sensitivity_checker': '测量游戏镜头转向与鼠标位移的关系，用于校准路线操作',
    'predefined_team_checker': '读取预备编队列表并检查角色识别结果',
    'operation_debug': '执行指定指令模板，检查条件匹配和按键释放',
    'screenshot_helper': '按快捷键或闪避事件保留截图，便于检查识别结果',
}

OPTION_DESCRIPTIONS = {
    'auto_battle': '选择战斗动作模板，决定普攻、技能、切人及连携的执行顺序',
    'auto_battle_config': '选择战斗动作模板，决定普攻、技能、切人及连携的执行顺序',
    'dodge_config': '选择预警触发后的闪避、反击或支援动作模板',
    'dodge_assistant_config': '选择预警触发后的闪避、反击或支援动作模板',
    'screenshot_interval': '两次战斗画面识别之间的间隔；越小响应越快，资源占用越高',
    'use_merged_file': '使用合并后的指令模板，减少运行时模板解析',
    'auto_ultimate_enabled': '能量满足模板条件时允许释放终结技',
    'challenge_config': '决定探索中的事件、商店、装备选择和战斗策略',
    'daily_plan_times': '当天计划完成次数；已完成次数由运行记录保存',
    'weekly_plan_times': '本周计划完成次数；每周重置后重新计数',
    'mission_name': '选择进入的任务或副本；矩阵行动可启用自定义编队',
    'extra_task': '常规计划完成后继续执行的额外探索目标',
    'extra_exit': '额外探索达到指定条件时离开副本',
    'predefined_team_idx': '选择游戏内已保存的预备编队；不指定时沿用当前队伍',
    'loop': '全部计划完成后重置计划计数并继续，直到电量不足；未启用时完成一轮即结束',
    'reset_plan_times_each_run': '每次执行时从头走完整个计划（各计划完成次数清零）；开启时不再按每日刷新重置',
    'daily_reset_plan_times': '跨过游戏每日刷新时间后重置体力计划完成次数',
    'restore_charge': '体力不足时按选项使用储蓄电量或以太电池；不使用时结束刷本',
    'transport_point': '选择前往咖啡店等日常地点时使用的传送点',
    'run_charge_plan_afterwards': '当前任务结束后继续执行保存的体力刷本计划',
    'dialog_click_interval': '限制连续推进对话的点击频率；无可点击事件时不操作',
    'dialog_option': '遇到多个对话选项时优先选择的选项策略',
    'sleep_after_empty_screen': '画面为空或过渡时等待指定秒数再继续识别',
    'story_mode': '决定剧情和对话采用跳过还是等待的处理方式',
    'agent_name_1': '优先使用该角色作为录像店推荐角色；随机时由程序选择',
    'agent_name_2': '优先使用该角色作为第二名录像店推荐角色',
    'dismantle_abandon': '允许拆解游戏内已标记弃置的驱动盘',
    'dismantle_level': '仅拆解符合该等级条件的驱动盘',
    'critical_max_node_idx': '式舆防卫战运行到该节点后停止继续挑战',
    'exp_grind_mode': '决定情报板任务的经验刷取方式',
    'daily_loop_count': '当天重复执行锄大地路线的轮数',
    'loop_interval_seconds': '两轮路线执行之间等待的秒数',
    'route_list': '按列出的路线依次执行；保留路线配置中的顺序',
    'route_retry_action': '路线重试后仍卡住时，选择跳过或再次重试',
    'route_retry_times': '同一路线卡住后允许重试的次数',
    'ui_disappear_action': '游戏界面长时间消失时，停止或重启后跳过、重试当前路线',
    'ui_disappear_seconds': '界面连续消失达到该秒数后才执行恢复策略',
    'weekly_challenge_start_weekday': '从该星期开始允许执行每周挑战计划',
    'selected_sign': '选择一条龙每日签到所前往的地点',
    'operation_template': '选择用于指令调试的动作模板',
    'repeat_enabled': '指令模板执行完毕后再次执行，直到手动停止',
    'mode': '跑刀：零携带搜刮；红色品质收集：零携带且只把红色（Z）品质物品放入安全箱；开房卡：携门禁卡搜指定房间；录制路线：手动打点，按键可在下方自定义',
    'max_success_rounds': '成功入仓达到该局数后结束；0 表示不限',
    'max_consecutive_failures': '全局或同一路线连续失败达到该局数后结束；成功入仓后清零',
    'blueprint_priority': '蓝图先于全部非蓝图物品放入安全箱',
    'max_loadout_value': '预设装备总价超过上限时停止换装，0 表示不限',
    'min_profit': '安全箱带出物资价值达到该数值才正常退出或撤离；0 表示不限制，未达标时停止并保留局内现场',
    'target_profit': '成功入仓的已核实带出价值累计达到该金币数后任务才结束；0 表示不设目标，设置后忽略成功局数上限',
    'auto_clean_warehouse': '按出售规则清理仓库；关闭时只入仓不出售',
    'sell_interval': '每累计该局数的非空入仓后出售一次',
    'keycard_room': '开房卡模式要搜的房间，须与所选地图一致',
    'keycard_reserve': '仓库里该房间的卡不多于此数时结束任务；0 表示用到没卡为止',
    'auto_buy_keycard': '开房卡模式下仓库没有可用门禁卡时到商店购买',
    'buy_keycard_count': '自动购买房卡时每次购买的张数，上限 30',
}

# 每项只在标题下显示一个当前设置。使用控件已翻译的选项，避免暴露内部枚举或自由输入。
SUMMARY_KEYS = {
    'charge_plan': 'restore_charge', 'notorious_hunt': 'weekly_challenge_start_weekday',
    'shiyu_defense': 'critical_max_node_idx', 'withered_domain': 'mission_name',
    'lost_void': 'challenge_config', 'world_patrol': 'daily_loop_count', 'bagel': 'mode',
    'suibian_temple': 'adventure_duration', 'intel_board': 'auto_battle_config',
    'commission_assistant': 'dialog_option', 'random_play': 'transport_point',
    'life_on_line': 'daily_plan_times', 'drive_disc_dismantle': 'dismantle_level',
    'AutoCombatTask': '战斗配置', 'DodgeAssistantTriggerTask': '闪避配置',
    'AutoDialogueTriggerTask': '剧情模式',
}


_OLD_TASK_ICON = re.compile(r'^[\u25b6\u2600-\u27bf\U0001f300-\U0001faff]\ufe0f?\s+(?=\w)')


def install_task_name_compat():
    """旧快捷命令可按原名查找。系统计划只清理显示文字，保留原始路径和任务键。"""
    from ok import App, OK, og
    lookup = OK.find_task_by_name
    if getattr(lookup, "_zzz_task_names", False):
        return
    translate = App.tr

    @wraps(lookup)
    def find_task(self, tasks, task):
        result = lookup(self, tasks, task)
        if result is None and _OLD_TASK_ICON.match(task):
            return lookup(self, tasks, _OLD_TASK_ICON.sub('', task))
        return result

    @wraps(translate)
    def display(self, key):
        text = translate(self, key)
        if isinstance(text, str) and _OLD_TASK_ICON.match(text):
            name = _OLD_TASK_ICON.sub('', text)
            for task in getattr(og.executor, 'onetime_tasks', ()):
                if type(task).__module__.startswith('src.tasks.') and task.name == name:
                    return name
        return text

    find_task._zzz_task_names = True
    OK.find_task_by_name = find_task
    App.tr = display
