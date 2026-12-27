# -*- coding: utf-8 -*-
# 由 tools/gen_app_tasks.py 生成：一条龙各应用的 ok-script 运行任务。
# 每个任务的细则选项与一条龙原版配置键一致，运行前写回应用配置。
# 重新生成: .venv/Scripts/python tools/gen_app_tasks.py

from src.tasks.app_task_base import AppTaskBase


class App_Bagel(AppTaskBase):
    app_id = 'bagel'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '贝果计划（实验性）'
        self.description = '运行一条龙应用：贝果计划（实验性）'
        self.default_config.update({
            'mode': 'run',
            'map': '雅努斯幻境',
            'difficulty': '高危',
            'rally_janus': 'run',
            'rally_outskirts': 'run',
            'rally_blackwater': 'run',
            'route_override': '',
            'run_combat': False,
            'extract_combat': False,
            'loadout_preset': '',
            'max_loadout_value': 0,
            'record_keys_text': '{"keys": {"beacon": "1", "box": "4", "door": "5", "electronic_safe": "2", "elevator": "6", "extract": "8", "keycard_door": "7", "mechanical_safe": "3"}, "save": "f8", "undo": "backspace"}',
            'record_overlay_show': True,
            'keycard_room': '',
            'keycard_reserve': 0,
            'auto_buy_keycard': False,
            'buy_keycard_count': 1,
            'buy_keycard_limit': 10,
            'container_scope': 'all',
            'skip_low_yield': False,
            'blueprint_priority': True,
            'min_profit': 0,
            'target_profit': 0,
            'stop_mode': '',
            'stop_at_time': '',
            'max_run_hours': 0.0,
            'max_success_rounds': 1,
            'max_consecutive_failures': 5,
            'auto_clean_warehouse': False,
            'sell_mode': 'safe',
            'sell_interval': 5,
            'clean_mode': 'default',
            'clean_steps': '[]',
            'claim_auction_coin': False,
            'auto_craft_disk': False,
        })
        self.config_type.update({
            'mode': {'type': 'drop_down', 'options': ['run', 'red', 'rally', 'keycard', 'record', 'extract', 'combat']},
            'map': {'type': 'drop_down', 'options': ['雅努斯幻境', '城郊幻境', '黑水基地']},
            'difficulty': {'type': 'drop_down', 'options': ['高危', '困难', '常规']},
            'record_keys_text': {'type': 'text_edit'},
            'sell_mode': {'type': 'drop_down', 'options': ['safe', 'warehouse']},
            'clean_mode': {'type': 'drop_down', 'options': ['default', 'custom']},
            'clean_steps': {'type': 'text_edit'},
        })
        self._option_keys = ['mode', 'map', 'difficulty', 'rally_janus', 'rally_outskirts', 'rally_blackwater', 'route_override', 'run_combat', 'extract_combat', 'loadout_preset', 'max_loadout_value', 'record_keys_text', 'record_overlay_show', 'keycard_room', 'keycard_reserve', 'auto_buy_keycard', 'buy_keycard_count', 'buy_keycard_limit', 'container_scope', 'skip_low_yield', 'blueprint_priority', 'min_profit', 'target_profit', 'stop_mode', 'stop_at_time', 'max_run_hours', 'max_success_rounds', 'max_consecutive_failures', 'auto_clean_warehouse', 'sell_mode', 'sell_interval', 'clean_mode', 'clean_steps', 'claim_auction_coin', 'auto_craft_disk']


class App_AutoBattle(AppTaskBase):
    app_id = 'auto_battle'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '自动战斗'
        self.description = '运行一条龙应用：自动战斗'
        self.default_config.update({
            'auto_battle_config': '全配队通用',
            'screenshot_interval': 0.02,
            'use_merged_file': True,
            'auto_ultimate_enabled': False,
        })
        self.config_type.update({
            'auto_battle_config': {'type': 'drop_down', 'options': ['全配队通用']},
        })
        self._option_keys = ['auto_battle_config', 'screenshot_interval', 'use_merged_file', 'auto_ultimate_enabled']


class App_DodgeAssistant(AppTaskBase):
    app_id = 'dodge_assistant'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '闪避助手'
        self.description = '运行一条龙应用：闪避助手'
        self.default_config.update({
            'dodge_assistant_config': '闪避',
            'screenshot_interval': 0.02,
        })
        self.config_type.update({
            'dodge_assistant_config': {'type': 'drop_down', 'options': ['闪避', '智能格挡', '本-格挡', '闪A切下一个', '闪A切强攻', '切换角色-下一个']},
        })
        self._option_keys = ['dodge_assistant_config', 'screenshot_interval']


class App_ChargePlan(AppTaskBase):
    app_id = 'charge_plan'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '体力刷本'
        self.description = '运行一条龙应用：体力刷本'
        self.default_config.update({
            'daily_reset_plan_times': False,
            'loop': False,
            'reset_plan_times_each_run': True,
            'restore_charge': '不使用',
            'plan_list': '',
        })
        self.config_type.update({
            'restore_charge': {'type': 'drop_down', 'options': ['不使用', '使用储蓄电量', '使用以太电池', '同时使用储蓄电量和以太电池']},
        })
        self._option_keys = ['daily_reset_plan_times', 'loop', 'reset_plan_times_each_run', 'restore_charge']


class App_CityFund(AppTaskBase):
    app_id = 'city_fund'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '丽都城募'
        self.description = '运行一条龙应用：丽都城募'
        self._option_keys = []


class App_Coffee(AppTaskBase):
    app_id = 'coffee'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '咖啡店'
        self.description = '运行一条龙应用：咖啡店'
        self.default_config.update({
            'run_charge_plan_afterwards': False,
            'transport_point': '六分街 - 咖啡店',
        })
        self.config_type.update({
            'transport_point': {'type': 'drop_down', 'options': ['六分街 - 咖啡店', '澄辉坪 - 汀曼咖啡', '布亚斯特城区 - 片刻闲']},
        })
        self._option_keys = ['run_charge_plan_afterwards', 'transport_point']


class App_CommissionAssistant(AppTaskBase):
    app_id = 'commission_assistant'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '委托助手'
        self.description = '运行一条龙应用：委托助手'
        self.default_config.update({
            'auto_battle': '全配队通用',
            'auto_battle_switch': '6',
            'dialog_click_interval': 0.5,
            'dialog_gamepad_only': False,
            'dialog_option': '最后一个',
            'dodge_config': '闪避',
            'dodge_switch': '5',
            'sleep_after_empty_screen': 0.5,
            'story_mode': '自动点击',
        })
        self.config_type.update({
            'dialog_option': {'type': 'drop_down', 'options': ['第一个', '最后一个']},
            'story_mode': {'type': 'drop_down', 'options': ['自动点击', '等待剧情自动播放', '跳过剧情']},
        })
        self._option_keys = ['auto_battle', 'auto_battle_switch', 'dialog_click_interval', 'dialog_gamepad_only', 'dialog_option', 'dodge_config', 'dodge_switch', 'sleep_after_empty_screen', 'story_mode']


class App_DailySignin(AppTaskBase):
    app_id = 'daily_signin'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '每日签到'
        self.description = '运行一条龙应用：每日签到'
        self.default_config.update({
            'selected_sign': 'hou_hou_bakery',
        })
        self._option_keys = ['selected_sign']


class App_OperationDebug(AppTaskBase):
    app_id = 'operation_debug'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '指令调试'
        self.description = '运行一条龙应用：指令调试'
        self.default_config.update({
            'operation_template': '安比-3A特殊攻击',
            'repeat_enabled': True,
        })
        self._option_keys = ['operation_template', 'repeat_enabled']


class App_ScreenshotHelper(AppTaskBase):
    app_id = 'screenshot_helper'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '闪避截图'
        self.description = '运行一条龙应用：闪避截图'
        self.default_config.update({
            'dodge_detect': True,
            'frequency_second': 0.1,
            'key_save': '1',
            'length_second': 1,
            'mini_map_angle_detect': False,
            'screenshot_before_key': True,
        })
        self._option_keys = ['dodge_detect', 'frequency_second', 'key_save', 'length_second', 'mini_map_angle_detect', 'screenshot_before_key']


class App_DriveDiscDismantle(AppTaskBase):
    app_id = 'drive_disc_dismantle'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '驱动盘拆解'
        self.description = '运行一条龙应用：驱动盘拆解'
        self.default_config.update({
            'dismantle_abandon': False,
            'dismantle_level': 'A及以下',
        })
        self.config_type.update({
            'dismantle_level': {'type': 'drop_down', 'options': ['B', 'A及以下', 'S及以下']},
        })
        self._option_keys = ['dismantle_abandon', 'dismantle_level']


class App_Email(AppTaskBase):
    app_id = 'email'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '邮件'
        self.description = '运行一条龙应用：邮件'
        self._option_keys = []


class App_EngagementReward(AppTaskBase):
    app_id = 'engagement_reward'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '活跃度奖励'
        self.description = '运行一条龙应用：活跃度奖励'
        self._option_keys = []


class App_MouseSensitivityChecker(AppTaskBase):
    app_id = 'mouse_sensitivity_checker'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '鼠标灵敏度检测'
        self.description = '运行一条龙应用：鼠标灵敏度检测'
        self._option_keys = []


class App_PredefinedTeamChecker(AppTaskBase):
    app_id = 'predefined_team_checker'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '预备编队角色识别'
        self.description = '运行一条龙应用：预备编队角色识别'
        self._option_keys = []


class App_LostVoid(AppTaskBase):
    app_id = 'lost_void'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '迷失之地'
        self.description = '运行一条龙应用：迷失之地'
        self.default_config.update({
            'challenge_config': '默认-成就模式',
            'daily_plan_times': 5,
            'extra_task': '完成悬赏委托',
            'matrix_agent_1': 'unknown',
            'matrix_agent_2': 'unknown',
            'matrix_agent_3': 'unknown',
            'matrix_team_mode': '沿用挑战配置',
            'mission_name': '战线肃清',
            'weekly_plan_times': 2,
        })
        self.config_type.update({
            'extra_task': {'type': 'drop_down', 'options': ['完成悬赏委托', '刷满业绩点', '刷满周期奖励', '完成周计划次数']},
            'matrix_team_mode': {'type': 'drop_down', 'options': ['沿用挑战配置', '自定义编队']},
        })
        self._option_keys = ['challenge_config', 'daily_plan_times', 'extra_task', 'matrix_agent_1', 'matrix_agent_2', 'matrix_agent_3', 'matrix_team_mode', 'mission_name', 'weekly_plan_times']


class App_WitheredDomain(AppTaskBase):
    app_id = 'withered_domain'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '枯萎之都'
        self.description = '运行一条龙应用：枯萎之都'
        self.default_config.update({
            'challenge_config': '默认-专属空洞-艾莲',
            'daily_plan_times': 99,
            'extra_exit': '通关',
            'extra_task': '刷满周期奖励',
            'mission_name': '旧都列车-内部',
            'weekly_plan_times': 2,
        })
        self.config_type.update({
            'extra_exit': {'type': 'drop_down', 'options': ['通关', '2层业绩后退出', '3层业绩后退出']},
            'extra_task': {'type': 'drop_down', 'options': ['不进行', '刷满业绩点', '刷满周期奖励']},
        })
        self._option_keys = ['challenge_config', 'daily_plan_times', 'extra_exit', 'extra_task', 'mission_name', 'weekly_plan_times']


class App_HouHouBakery(AppTaskBase):
    app_id = 'hou_hou_bakery'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '吼吼饼铺'
        self.description = '运行一条龙应用：吼吼饼铺'
        self._option_keys = []


class App_IntelBoard(AppTaskBase):
    app_id = 'intel_board'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '情报板'
        self.description = '运行一条龙应用：情报板'
        self.default_config.update({
            'auto_battle_config': '全配队通用',
            'exp_grind_mode': False,
            'predefined_team_idx': -1,
        })
        self._option_keys = ['auto_battle_config', 'exp_grind_mode', 'predefined_team_idx']


class App_LifeOnLine(AppTaskBase):
    app_id = 'life_on_line'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '真·拿命验收'
        self.description = '运行一条龙应用：真·拿命验收'
        self.default_config.update({
            'daily_plan_times': 20,
            'predefined_team_idx': -1,
        })
        self._option_keys = ['daily_plan_times', 'predefined_team_idx']


class App_Notify(AppTaskBase):
    app_id = 'notify'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '通知'
        self.description = '运行一条龙应用：通知'
        self._option_keys = []


class App_NotoriousHunt(AppTaskBase):
    app_id = 'notorious_hunt'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '恶名狩猎'
        self.description = '运行一条龙应用：恶名狩猎'
        self.default_config.update({
            'loop': True,
            'weekly_challenge_start_weekday': 1,
            'plan_list': '',
        })
        self._option_keys = ['loop', 'weekly_challenge_start_weekday']


class App_RandomPlay(AppTaskBase):
    app_id = 'random_play'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '录像店营业'
        self.description = '运行一条龙应用：录像店营业'
        self.default_config.update({
            'agent_name_1': '随机',
            'agent_name_2': '随机',
            'transport_point': '录像店 - 柜台',
        })
        self.config_type.update({
            'transport_point': {'type': 'drop_down', 'options': ['录像店 - 柜台', '澄辉坪 - 录像店营业点', '布亚斯特城区 - 录像店营业点']},
        })
        self._option_keys = ['agent_name_1', 'agent_name_2', 'transport_point']


class App_RiduWeekly(AppTaskBase):
    app_id = 'ridu_weekly'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '丽都周纪 (领奖励)'
        self.description = '运行一条龙应用：丽都周纪 (领奖励)'
        self._option_keys = []


class App_ScratchCard(AppTaskBase):
    app_id = 'scratch_card'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '刮刮卡'
        self.description = '运行一条龙应用：刮刮卡'
        self._option_keys = []


class App_ShiyuDefense(AppTaskBase):
    app_id = 'shiyu_defense'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '式舆防卫战'
        self.description = '运行一条龙应用：式舆防卫战'
        self.default_config.update({
            'critical_max_node_idx': 7,
            'critical_team_1': 1,
            'critical_team_2': 2,
            'critical_team_3': 3,
        })
        self._option_keys = ['critical_max_node_idx', 'critical_team_1', 'critical_team_2', 'critical_team_3']


class App_SuibianTemple(AppTaskBase):
    app_id = 'suibian_temple'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '随便观'
        self.description = '运行一条龙应用：随便观'
        self.default_config.update({
            'adventure_dispatch_enabled': True,
            'adventure_duration': 'HOUR_20',
            'adventure_mission_1': 'RESEARCH_3_4',
            'adventure_mission_2': 'RESEARCH_2_4',
            'adventure_mission_3': 'RESEARCH_1_4',
            'adventure_mission_4': 'COMMUNITY_3_4',
            'auto_manage_enabled': True,
            'boo_box_adventure_price': 'S4',
            'boo_box_craft_price': 'S4',
            'boo_box_purchase_enabled': False,
            'boo_box_refresh_limit': 0,
            'boo_box_sell_price': 'S4',
            'craft_drag_times': 10,
            'craft_quantity_limit': 1,
            'good_goods_purchase_enabled': False,
            'good_goods_quantity_limit': 1,
            'pawnshop_crest_enabled': True,
            'pawnshop_crest_priority': '[\n "BANGBOO_SYSTEM_WIDGET",\n "DENNY"\n]',
            'pawnshop_crest_unlimited_denny_enabled': False,
            'pawnshop_omnicoin_enabled': True,
            'pawnshop_omnicoin_priority': '[\n "HIFI_MASTER_COPY",\n "SENIOR_INVESTIGATOR_LOG",\n "W_ENGINE_ENERGY_MODULE",\n "ETHER_PLATING_AGENT",\n "PREPAID_POWER_CARD"\n]',
            'pawnshop_purchase_enabled': False,
            'sales_restock_enabled': False,
            'yum_cha_sin': True,
            'yum_cha_sin_period_refresh': True,
            'yum_cha_submit_enabled': False,
        })
        self.config_type.update({
            'adventure_duration': {'type': 'drop_down', 'options': ['MIN_3', 'MIN_15', 'HOUR_1', 'HOUR_2', 'HOUR_6', 'HOUR_12', 'HOUR_20']},
            'adventure_mission_1': {'type': 'drop_down', 'options': ['CRAFT_1_1', 'CRAFT_1_2', 'CRAFT_1_3', 'CRAFT_1_4', 'CRAFT_2_1', 'CRAFT_2_2', 'CRAFT_2_3', 'CRAFT_2_4', 'CRAFT_3_1', 'CRAFT_3_2', 'CRAFT_3_3', 'CRAFT_3_4', 'COMMUNITY_1_1', 'COMMUNITY_1_2', 'COMMUNITY_1_3', 'COMMUNITY_1_4', 'COMMUNITY_2_1', 'COMMUNITY_2_2', 'COMMUNITY_2_3', 'COMMUNITY_2_4', 'COMMUNITY_3_1', 'COMMUNITY_3_2', 'COMMUNITY_3_3', 'COMMUNITY_3_4', 'RESEARCH_1_1', 'RESEARCH_1_2', 'RESEARCH_1_3', 'RESEARCH_1_4', 'RESEARCH_2_1', 'RESEARCH_2_2', 'RESEARCH_2_3', 'RESEARCH_2_4', 'RESEARCH_3_1', 'RESEARCH_3_2', 'RESEARCH_3_3', 'RESEARCH_3_4']},
            'adventure_mission_2': {'type': 'drop_down', 'options': ['CRAFT_1_1', 'CRAFT_1_2', 'CRAFT_1_3', 'CRAFT_1_4', 'CRAFT_2_1', 'CRAFT_2_2', 'CRAFT_2_3', 'CRAFT_2_4', 'CRAFT_3_1', 'CRAFT_3_2', 'CRAFT_3_3', 'CRAFT_3_4', 'COMMUNITY_1_1', 'COMMUNITY_1_2', 'COMMUNITY_1_3', 'COMMUNITY_1_4', 'COMMUNITY_2_1', 'COMMUNITY_2_2', 'COMMUNITY_2_3', 'COMMUNITY_2_4', 'COMMUNITY_3_1', 'COMMUNITY_3_2', 'COMMUNITY_3_3', 'COMMUNITY_3_4', 'RESEARCH_1_1', 'RESEARCH_1_2', 'RESEARCH_1_3', 'RESEARCH_1_4', 'RESEARCH_2_1', 'RESEARCH_2_2', 'RESEARCH_2_3', 'RESEARCH_2_4', 'RESEARCH_3_1', 'RESEARCH_3_2', 'RESEARCH_3_3', 'RESEARCH_3_4']},
            'adventure_mission_3': {'type': 'drop_down', 'options': ['CRAFT_1_1', 'CRAFT_1_2', 'CRAFT_1_3', 'CRAFT_1_4', 'CRAFT_2_1', 'CRAFT_2_2', 'CRAFT_2_3', 'CRAFT_2_4', 'CRAFT_3_1', 'CRAFT_3_2', 'CRAFT_3_3', 'CRAFT_3_4', 'COMMUNITY_1_1', 'COMMUNITY_1_2', 'COMMUNITY_1_3', 'COMMUNITY_1_4', 'COMMUNITY_2_1', 'COMMUNITY_2_2', 'COMMUNITY_2_3', 'COMMUNITY_2_4', 'COMMUNITY_3_1', 'COMMUNITY_3_2', 'COMMUNITY_3_3', 'COMMUNITY_3_4', 'RESEARCH_1_1', 'RESEARCH_1_2', 'RESEARCH_1_3', 'RESEARCH_1_4', 'RESEARCH_2_1', 'RESEARCH_2_2', 'RESEARCH_2_3', 'RESEARCH_2_4', 'RESEARCH_3_1', 'RESEARCH_3_2', 'RESEARCH_3_3', 'RESEARCH_3_4']},
            'adventure_mission_4': {'type': 'drop_down', 'options': ['CRAFT_1_1', 'CRAFT_1_2', 'CRAFT_1_3', 'CRAFT_1_4', 'CRAFT_2_1', 'CRAFT_2_2', 'CRAFT_2_3', 'CRAFT_2_4', 'CRAFT_3_1', 'CRAFT_3_2', 'CRAFT_3_3', 'CRAFT_3_4', 'COMMUNITY_1_1', 'COMMUNITY_1_2', 'COMMUNITY_1_3', 'COMMUNITY_1_4', 'COMMUNITY_2_1', 'COMMUNITY_2_2', 'COMMUNITY_2_3', 'COMMUNITY_2_4', 'COMMUNITY_3_1', 'COMMUNITY_3_2', 'COMMUNITY_3_3', 'COMMUNITY_3_4', 'RESEARCH_1_1', 'RESEARCH_1_2', 'RESEARCH_1_3', 'RESEARCH_1_4', 'RESEARCH_2_1', 'RESEARCH_2_2', 'RESEARCH_2_3', 'RESEARCH_2_4', 'RESEARCH_3_1', 'RESEARCH_3_2', 'RESEARCH_3_3', 'RESEARCH_3_4']},
            'boo_box_adventure_price': {'type': 'drop_down', 'options': ['S1', 'S2', 'S3', 'S4', 'NONE']},
            'boo_box_craft_price': {'type': 'drop_down', 'options': ['S1', 'S2', 'S3', 'S4', 'NONE']},
            'boo_box_sell_price': {'type': 'drop_down', 'options': ['S1', 'S2', 'S3', 'S4', 'NONE']},
            'pawnshop_crest_priority': {'type': 'text_edit'},
            'pawnshop_omnicoin_priority': {'type': 'text_edit'},
        })
        self._option_keys = ['adventure_dispatch_enabled', 'adventure_duration', 'adventure_mission_1', 'adventure_mission_2', 'adventure_mission_3', 'adventure_mission_4', 'auto_manage_enabled', 'boo_box_adventure_price', 'boo_box_craft_price', 'boo_box_purchase_enabled', 'boo_box_refresh_limit', 'boo_box_sell_price', 'craft_drag_times', 'craft_quantity_limit', 'good_goods_purchase_enabled', 'good_goods_quantity_limit', 'pawnshop_crest_enabled', 'pawnshop_crest_priority', 'pawnshop_crest_unlimited_denny_enabled', 'pawnshop_omnicoin_enabled', 'pawnshop_omnicoin_priority', 'pawnshop_purchase_enabled', 'sales_restock_enabled', 'yum_cha_sin', 'yum_cha_sin_period_refresh', 'yum_cha_submit_enabled']


class App_TrigramsCollection(AppTaskBase):
    app_id = 'trigrams_collection'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '卦象集录'
        self.description = '运行一条龙应用：卦象集录'
        self._option_keys = []


class App_WorldPatrol(AppTaskBase):
    app_id = 'world_patrol'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '锄大地'
        self.description = '运行一条龙应用：锄大地'
        self.default_config.update({
            'auto_battle': '全配队通用',
            'daily_loop_count': 1,
            'loop_interval_seconds': 1800,
            'route_list': '',
            'route_retry_action': 'skip_on_stuck_again',
            'route_retry_times': 1,
            'ui_disappear_action': 'silent_fail',
            'ui_disappear_seconds': 10,
        })
        self._option_keys = ['auto_battle', 'daily_loop_count', 'loop_interval_seconds', 'route_list', 'route_retry_action', 'route_retry_times', 'ui_disappear_action', 'ui_disappear_seconds']
