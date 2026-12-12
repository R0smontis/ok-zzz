# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/enter.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport

from ..defs import (
    DEFAULT_CLEAN_FILTER_GROUPS,
    DEFAULT_DIFFICULTY,
    DIFFICULTY_HAZARD,
    DIFFICULTY_NORMAL,
    DIFFICULTY_RECOMMENDED_VALUES,
    MAP_JANUS,
    MAP_OUTSKIRTS,
    RECOMMENDED_VALUE,
    pad_driven,
)
from ..vision.screen import (
    complete_containers,
    empty_capacity,
    entry_warning,
    parse_capacity_pair,
    read_area,
    read_coin_value,
    read_containers,
    read_entry_warning_text,
    warehouse_sale_state,
    zero_containers,
)
from .clear_loadout import LOADOUT_CENTERS, BagelClearLoadout
from .exit import BagelExit
from .go_back import BagelReturn
from .open_compendium import BagelOpenCompendium
from .operation import BagelOperation, execute_foreign_operation, press_back
from .pick_keycard import BagelPickKeycard
from .settle import BagelSettleWarehouse
from .store_carried import read_carried_backpack
from .transfer import carried_slot_state

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

#: 入场点击后的补点时机；慢机弹窗出现或关闭可能晚于该时间，补点只做一次。
_ENTRY_RECLICK_SECONDS: float = 3
#: 同一入场提示点击后仍未消失、零投资点击后投资页仍未消失的等待上限。
_ENTRY_DIALOG_TIMEOUT_SECONDS: float = 15


class BagelEnter(BagelOperation):
    """从已知安全画面进入贝果，核实地图、难度、携带和零投资。

    跑刀要求零携带；开房卡（``carry_card``）要求只在安全箱放 1 件物品，即门禁卡。
    """

    STATUS_NEED_CARD: str = '需要挑选门禁卡'

    def __init__(
        self, ctx: ZContext, *, allow_clear_loadout: bool = False,
        allow_world_recovery: bool = False, prepare_shortcut_entry: bool = False,
        recovery_auto_clean: bool = False,
        recovery_filter_groups: tuple[tuple[str, ...], ...] | None = None,
        difficulty: str = DEFAULT_DIFFICULTY, map_name: str = MAP_JANUS, carry_card: bool = False,
        card_room_name: str | None = None, card_template: str | None = None, card_reserve: int = 0,
        loadout_preset: str | None = None,
    ) -> None:
        """正式应用首次入场允许清空并重建快捷手册入口；独立工具默认复用现有贝果页。

        Args:
            map_name: 进入的地图，雅努斯幻境或城郊幻境。
            carry_card: 开房卡模式：安全箱必须正好有 1 件物品（门禁卡），背包与装备槽为空，
                不自动清空战备。安全箱为空时从备战进仓库挑 1 张卡。
            card_room_name: 开房卡房间显示名称，挑卡时与门禁卡浮窗标题比对。
            card_template: 该房间门禁卡的图标模板，挑卡时给候选格排序。
            card_reserve: 保留张数，挑卡前清点仓库，不多于这个数就不挑。
            loadout_preset: 撤离模式：要应用的预设组合显示名；非 None 时跳过零携带核对，
                改为在备战页选择预设。用户必须先把预设改成唯一名字。
        """
        timeout = 660 if allow_clear_loadout else 240
        super().__init__(ctx, op_name='贝果-入场', timeout_seconds=timeout + (300 if carry_card else 0) + (120 if loadout_preset else 0))
        self.card_room_name: str | None = card_room_name
        self.card_template: str | None = card_template
        self.card_reserve: int = card_reserve
        self.card_picked: bool = False
        """本次入场是否已经挑过卡；只挑一次，挑完仍不对就停止。"""
        self.difficulty: str = difficulty
        self.map_name: str = map_name
        self.other_map: str = MAP_OUTSKIRTS if map_name == MAP_JANUS else MAP_JANUS
        self.carry_card: bool = carry_card
        self.target_recommended_value: str = DIFFICULTY_RECOMMENDED_VALUES.get(difficulty, RECOMMENDED_VALUE)
        """目标难度的推荐价值；两张地图共用同一张表。"""
        self.loadout_preset: str | None = loadout_preset
        """撤离模式要应用的预设名；None 表示零携带核对（跑刀/开房卡）。"""
        self._loadout: object | None = None
        """撤离模式的预设选择推进器（BagelChooseLoadout）；进场核对时创建。"""
        self._loadout_done: bool = False
        """撤离模式预设是否已应用并核验。"""
        self.need_investment: bool = (self.difficulty == DIFFICULTY_HAZARD)
        self.recovery_auto_clean: bool = recovery_auto_clean
        self.recovery_filter_groups: tuple[tuple[str, ...], ...] = (
            recovery_filter_groups if recovery_filter_groups is not None else DEFAULT_CLEAN_FILTER_GROUPS
        )
        self.allow_clear_loadout: bool = allow_clear_loadout
        self.allow_world_recovery: bool = allow_world_recovery
        self.prepare_shortcut_entry: bool = prepare_shortcut_entry
        self.world_recovery_attempted: bool = False
        self.clear_attempted: bool = False
        self.loadout_misses: int = 0
        self.zero_checked: bool = False
        self.confirmed_warnings: set[str] = set()
        self.investment_confirmed: bool = False
        self.investment_retries: int = 0
        self._investment_clicked_at: float = 0
        self._entry_clicked_at: float | None = None
        self._entry_reclicked: bool = False
        self._pending_warning: str | None = None
        self._warning_started_at: float = 0
        self._warning_reclicked: bool = False
        self._resume_check: bool = False

    def handle_init(self) -> None:
        """重复运行时清除上一局的确认状态。"""
        super().handle_init()
        self.world_recovery_attempted = False
        self.zero_checked = False
        self.confirmed_warnings.clear()
        self.investment_confirmed = False
        self.investment_retries = 0
        self._investment_clicked_at = 0
        self._entry_clicked_at = None
        self._entry_reclicked = False
        self.clear_attempted = False
        self.loadout_misses = 0
        self._pending_warning = None
        self._warning_started_at = 0
        self._warning_reclicked = False
        self._resume_check = False
        self.card_picked = False
        self._bagel_hub_go = 0
        self._bagel_guide_started = False
        self._bagel_intro_presses = 0
        self._bagel_intro_pressed_at = -100
        self._bagel_map_steps = 0
        self._bagel_difficulty_steps = 0
        self._bagel_prepare_steps = 0
        self._bagel_prepare_back = 0
        self._bagel_prepare_guide_actions: set[str] = set()
        self._loadout = None
        self._loadout_done = False

    def _map_state(self) -> str:
        """读选图页：``ok`` 地图与难度都对，``wrong`` 明确选错，``unknown`` 读数不明。"""
        selected = read_area(self.ctx, self.last_screenshot, '贝果-选图', '选中地图')
        value = read_coin_value(self.ctx, self.last_screenshot, '贝果-选图', '推荐价值')
        expected = self.target_recommended_value
        if selected == self.map_name and value == expected:
            return 'ok'
        if selected == self.other_map:
            return 'wrong'
        if selected == self.map_name and value.isdecimal() and value != expected:
            return 'wrong'
        return 'unknown'

    def handle_pause(self) -> None:
        """暂停后撤销入场资格，不能信任用户可能已改变的携带与选择。"""
        super().handle_pause()
        self._resume_check = True
        self.zero_checked = False

    def _ordinary_warehouse(self) -> str | None:
        """普通仓库是其他应用的局部画面，按标题限定识别。"""
        for screen_name, area_name in (
            ('仓库-材料道具', '标题-材料道具'),
            ('仓库-音擎仓库', '标题-音擎仓库'),
            ('仓库-驱动仓库', '标题-驱动仓库'),
        ):
            area = self.ctx.screen_loader.get_area(screen_name, area_name)
            if area is None:
                continue
            title = read_area(self.ctx, self.last_screenshot, screen_name, area_name)
            if area.text in title:
                return screen_name
        return None

    @operation_node(name='恢复启动贝果局', is_start_node=True, timeout_seconds=150)
    def recover_start(self) -> OperationRoundResult:
        """只在首次入场恢复遗留局，按当前画面正常退出。"""
        if not self.allow_clear_loadout:
            return self.round_success()
        if (self.is_bagel_result() or self._has('提示', '贝果-退出确认')
                or self._has('标题', '贝果-拟态单质提示')):
            return self._exit_starting_game()
        if self._has('大地图图例'):
            result = self.round_by_click_area('贝果-局内', '大地图返回')
            if not result.is_success:
                return result
            return self.round_wait('等待关闭大地图后恢复局内画面', wait=0.5)
        if self._has('搜查安全箱') and any(self._has(name) for name in ('搜查容器标题', '电子保险箱标题')):
            press_back(self.ctx)
            return self.round_retry('关闭贝果搜查面板，等待恢复局内画面', wait=0.5)
        if self.in_run_hud():
            if pad_driven(self.ctx):
                return self._exit_starting_game()
            timer = read_area(self.ctx, self.last_screenshot, '贝果-局内', '计时')
            # 七段数字截图中冒号可被 OCR 读成 1；与普通攻击共同识别局内画面。
            if re.fullmatch(r'\d{1,2}[:：1]\d{2}(?:[.:：]\d{1,2})?', timer.replace(' ', '')) is None:
                return self.round_fail(f'当前战斗画面不能确认为贝果（计时：{timer}），停止并保留现场')
            return self._exit_starting_game()
        return self.round_success()

    def _exit_starting_game(self) -> OperationRoundResult:
        """复用正常退出，子操作结束后的新截图交给下一节点处理仓库。"""
        log.info('贝果启动恢复：正常退出遗留局，仅保留安全箱，不续原路线')
        result = BagelExit(self.ctx).execute()
        self.screenshot()
        if not result.success:
            return self.round_by_op_result(result)
        log.info('贝果启动恢复：已到结算仓库，转存不计成功、出售间隔或失败重试')
        return self.round_success()

    @node_from(from_name='恢复启动贝果局')
    @operation_node(name='处理启动仓库')
    def handle_starting_warehouse(self) -> OperationRoundResult:
        """首次启动恢复仓库遗留物，包括上次清空途中停下的备战仓库。"""
        sale_state = warehouse_sale_state(self.ctx, self.last_screenshot)
        if sale_state is not None:
            return self.round_fail(f'检测到仓库出售状态（{sale_state}），停止并保留现场')
        if not self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success:
            return self.round_success()
        if not self.allow_clear_loadout:
            return self.round_fail('本次入场不允许清空仓库遗留物资')
        if (read_carried_backpack(self.ctx, self.last_screenshot) is None
                or parse_capacity_pair(read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')) is None):
            return self.round_retry('无法核对启动仓库数量', wait=0.5)
        settlement = self.round_by_find_area(self.last_screenshot, '贝果-仓库', '返回研究站').is_success
        stored = BagelSettleWarehouse(
            self.ctx, self.recovery_auto_clean,
            filter_groups=self.recovery_filter_groups,
            sell_due=False, starting=True,
        ).execute()
        self.screenshot()
        if not stored.success:
            return self.round_by_op_result(stored)
        if not settlement:
            return self.round_success('启动仓库返回')
        result = BagelReturn(self.ctx).execute()
        self.screenshot()
        return self.round_by_op_result(result)

    @node_from(from_name='处理启动仓库', status='启动仓库返回')
    @operation_node(name='返回启动仓库上一页', timeout_seconds=20)
    def leave_starting_warehouse(self) -> OperationRoundResult:
        """已转存的非结算仓库回上一页，重新识别后再执行选图核验。"""
        sale_state = warehouse_sale_state(self.ctx, self.last_screenshot)
        if sale_state is not None:
            return self.round_fail(f'检测到仓库出售状态（{sale_state}），停止并保留现场')
        if self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
            return self.round_success()
        if self._at_main_page():
            return self.round_success()
        if self.node_clicked:
            return self.round_retry('等待仓库返回备战或主页面', wait=0.5)
        if not self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success:
            return self.round_retry('未识别可返回的启动仓库', wait=0.5)
        result = self.round_by_click_area('菜单', '返回')
        if result.is_success:
            self.node_clicked = True
            return self.round_wait('已点击启动仓库返回', wait=0.5)
        return result

    @node_from(from_name='处理启动仓库')
    @node_from(from_name='返回启动仓库上一页')
    @operation_node(name='打开贝果主页面', timeout_seconds=120)
    def open_hub(self) -> OperationRoundResult:
        """首次重建快捷手册入口；后续各局复用已打开的贝果页面。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import (
                handle_entry_overlay, handle_prepare_guide, map_selection, prepare_visible, warehouse_visible,
            )
            overlay = handle_prepare_guide(self, self.last_screenshot)
            if overlay is None:
                overlay = handle_entry_overlay(self, self.last_screenshot)
            if overlay is not None:
                return overlay
            at_prepare = prepare_visible(self, self.last_screenshot)
            at_map = map_selection(self, self.last_screenshot) is not None
            at_warehouse = warehouse_visible(self, self.last_screenshot)
        else:
            at_prepare = self._has('预设组合', '贝果-备战')
            at_map = self._has('前往备战', '贝果-选图')
            at_warehouse = all(self._has(area, '贝果-仓库') for area in ('放入仓库', '返回研究站'))
        if at_warehouse:
            # 启动恢复把遗留局退到了结算仓库；空安全箱不转存，这里自己按 Start 返回入口，
            # 不能交给通用返回大世界：那张页面没有 B 动作，只会连按 B 直到超时。
            if pad_driven(self.ctx):
                from src.navigation.bagel import return_from_warehouse
                return return_from_warehouse(self, self.last_screenshot)
            return self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-仓库', '返回研究站', success_wait=1)
        at_main = self._at_main_page()
        if not self.prepare_shortcut_entry:
            if at_prepare:
                return self.round_success('已在备战')
            if at_map or at_main:
                return self.round_success()
        at_dialog = all(self._has(name, '贝果计划-主页面') for name in ('对话人', '出发对话'))
        # 首次启动要重新传送，停在贝果页面时不再点「前往空洞」，由传送前的通用返回退出。
        if at_prepare or at_map or at_main:
            return self.round_success('需要快捷手册入口')
        if self._has('标题', '贝果计划-主页面') and not self._has('投资风险提示', '贝果-入场确认'):
            # 主页面标题已出、「前往空洞」还没出来，是加载中，不能当成不支持的画面。
            return self.round_wait('等待主页面加载完整', wait=0.5)
        current = self.check_and_update_current_screen(self.last_screenshot)
        if current is None:
            current = self._ordinary_warehouse()
        # 现有贝果页面无法确定入场前位置，因此首次启动必须重新传送。
        allowed = at_dialog or current in {
            '大世界-普通', '大世界-勘域',
            '菜单', '菜单-更多功能', '快捷手册', '仓库-材料道具',
            '仓库-驱动仓库', '仓库-音擎仓库', '地图',
        } or (current is not None and current.startswith('快捷手册-'))
        if not allowed:
            if (
                self.allow_world_recovery and not self.world_recovery_attempted
                and current is None
                and not self.in_run_hud()
            ):
                self.world_recovery_attempted = True
                operation = BackToNormalWorld(self.ctx)
                operation.timeout_seconds = min(30, max(0, self.timeout_seconds - self.operation_usage_time))
                result = execute_foreign_operation(operation)
                if not result.success:
                    return self.round_by_op_result(result)
                return self.round_wait('已返回大世界，重新检查贝果入场', wait=0.5)
            return self.round_fail(f'当前画面 {current or "未知"} 不支持自动进入贝果，已留现场')
        if current in {'仓库-材料道具', '仓库-音擎仓库', '仓库-驱动仓库'}:
            self.ctx.screen_loader.update_current_screen_name(current)
        return self.round_success('需要快捷手册入口')

    @node_from(from_name='打开贝果主页面', status='需要快捷手册入口')
    @operation_node(name='传送录像店', screenshot_before_round=False)
    def transport_for_shortcut(self) -> OperationRoundResult:
        """传送到「录像店－房间」，下一节点再打开快捷手册。"""
        operation = Transport(self.ctx, '录像店', '房间')
        operation.timeout_seconds = min(120, max(0, self.timeout_seconds - self.operation_usage_time))
        return self.round_by_op_result(execute_foreign_operation(operation))

    @node_from(from_name='传送录像店')
    @operation_node(name='从快捷手册进入贝果', screenshot_before_round=False)
    def enter_by_compendium(self) -> OperationRoundResult:
        """传送成功后才打开快捷手册，完整识别主页面后继续。"""
        operation = BagelOpenCompendium(self.ctx)
        operation.timeout_seconds = min(150, max(0, self.timeout_seconds - self.operation_usage_time))
        return self.round_by_op_result(operation.execute())

    @node_from(from_name='从快捷手册进入贝果')
    @node_from(from_name='打开贝果主页面')
    @operation_node(name='打开贝果选图', timeout_seconds=20)
    def open_map(self) -> OperationRoundResult:
        """只接受主页面或选图页，不从未知备战直接进局。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import open_map
            return open_map(self, self.last_screenshot)
        if self.round_by_find_area(self.last_screenshot, '贝果-选图', '前往备战').is_success:
            return self.round_success()
        if not self._at_main_page():
            return self.round_retry('请从贝果计划-主页面开始', wait=1)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果计划-主页面', '前往空洞',
            until_find_all=[('贝果-选图', '前往备战')], success_wait=1, retry_wait=1,
        )

    @node_from(from_name='打开贝果主页面', status='已在备战')
    @node_from(from_name='核对零携带', status='重新核对选图')
    @node_from(from_name='打开备战', status='重新核对选图')
    @operation_node(name='备战返回选图', timeout_seconds=15)
    def return_to_map(self) -> OperationRoundResult:
        """直接从备战启动时先返回选图，不能沿用未经核对的地图和难度。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import map_selection, prepare_visible
            from src.navigation.common import bump
            if map_selection(self, self.last_screenshot) is not None:
                return self.round_success()
            if not prepare_visible(self, self.last_screenshot):
                return self.round_retry('等待备战返回选图', wait=0.5)
            if bump(self, '_bagel_prepare_back', 3):
                return self.round_fail('手柄从备战返回选图未生效')
            press_back(self.ctx)
            return self.round_wait('手柄返回选图，等待实际画面', wait=0.6)
        if self.round_by_find_area(self.last_screenshot, '贝果-选图', '前往备战').is_success:
            return self.round_success()
        if not self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
            return self.round_retry('等待备战返回选图', wait=0.5)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '菜单', '返回',
            until_find_all=[('贝果-选图', '前往备战')], success_wait=1, retry_wait=0.5,
        )

    @node_from(from_name='备战返回选图')
    @node_from(from_name='打开贝果选图')
    @operation_node(name='选择地图', timeout_seconds=15)
    def choose_map(self) -> OperationRoundResult:
        """每局读取实际选中地图；已正确则免点击，读数不明不操作。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import choose_map
            return choose_map(self, self.last_screenshot)
        selected = read_area(self.ctx, self.last_screenshot, '贝果-选图', '选中地图')
        if selected == self.map_name:
            return self.round_success(f'已核对{self.map_name}')
        if self.node_clicked or selected != self.other_map:
            return self.round_wait('等待核对选中地图', wait=0.25)
        result = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-选图', '雅努斯' if self.map_name == MAP_JANUS else MAP_OUTSKIRTS,
            pre_delay=0.15, retry_wait=0.25,
        )
        if result.is_success:
            return self.round_wait(f'等待{self.map_name}选择生效', wait=0.25)
        return result

    @node_from(from_name='选择地图')
    @operation_node(name='选择难度', timeout_seconds=15)
    def choose_difficulty(self) -> OperationRoundResult:
        """选中后用对应推荐价值与地图名复核，不能只检测页签文字存在。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import choose_difficulty
            result = choose_difficulty(self, self.last_screenshot)
            if result.is_success:
                self._resume_check = False
            return result
        if self._map_state() == 'ok':
            self._resume_check = False
            return self.round_success()
        selected = read_area(self.ctx, self.last_screenshot, '贝果-选图', '选中地图')
        value = read_coin_value(self.ctx, self.last_screenshot, '贝果-选图', '推荐价值')
        if self.node_clicked or selected != self.map_name or not value.isdecimal():
            return self.round_wait(f'等待核对{self.map_name}难度', wait=0.25)
        result = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-选图', self.difficulty, pre_delay=0.15, retry_wait=0.25,
        )
        if result.is_success:
            return self.round_wait(f'等待{self.difficulty}选择生效', wait=0.25)
        return result

    @node_from(from_name='选择难度')
    @operation_node(name='打开备战', timeout_seconds=20)
    def open_prepare(self) -> OperationRoundResult:
        """地图和难度确认之后才打开备战。"""
        if self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
            return self.round_success()
        if pad_driven(self.ctx):
            from src.navigation.bagel import handle_prepare_guide, open_prepare, prepare_visible
            guide = handle_prepare_guide(self, self.last_screenshot)
            if guide is not None:
                return guide
            if prepare_visible(self, self.last_screenshot):
                return self.round_success()
            return open_prepare(self, self.last_screenshot)
        state = self._map_state()
        if self._resume_check or state == 'wrong':
            return self.round_success('重新核对选图')
        if state != 'ok':
            return self.round_wait('等待重新核对地图和难度', wait=0.25)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-选图', '前往备战',
            until_find_all=[('贝果-备战', '预设组合')], success_wait=1, retry_wait=1,
        )

    @node_from(from_name='打开备战')
    @node_from(from_name='清空启动战备')
    @node_from(from_name='挑选门禁卡')
    @operation_node(name='核对零携带', timeout_seconds=15)
    def verify_zero_loadout(self) -> OperationRoundResult:
        """未知先重读；首次非零转入清空，其余入场继续拒绝残留。"""
        if self._resume_check:
            return self.round_success('重新核对选图')
        if pad_driven(self.ctx):
            from src.navigation.bagel import handle_prepare_guide, prepare_containers, prepare_visible
            guide = handle_prepare_guide(self, self.last_screenshot)
            if guide is not None:
                return guide
            if not prepare_visible(self, self.last_screenshot):
                return self.round_retry('未识别备战页', wait=1)
            values = prepare_containers(self, self.last_screenshot)
        else:
            if not self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
                return self.round_retry('未识别备战页', wait=1)
            values = read_containers(self.ctx, self.last_screenshot)
        states = [carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS]
        if not complete_containers(values) or None in states:
            self.loadout_misses += 1
            if self.loadout_misses < 5:
                return self.round_wait(f'携带识别不完整，重新核对 {values}，槽位 {states}', wait=0.5)
            return self.round_fail(f'无法完整识别携带，停止并保留现场 {values}，槽位 {states}')
        self.loadout_misses = 0
        carrying = not zero_containers(values) or any(states)
        if carrying and self.allow_clear_loadout and not self.clear_attempted and not self.card_picked:
            # 首次入场两种模式一样：先清空全部携带。开房卡随后安全箱为空，再挑卡。
            # 挑过卡后安全箱里的就是挑中的卡，不能再清空，否则会清空、挑卡循环。
            return self.round_success('需要清空启动战备')
        if self.carry_card:
            problem = self._card_loadout_problem(values, states)
            if problem == self.STATUS_NEED_CARD:
                return self.round_success(self.STATUS_NEED_CARD)
            if problem is not None:
                return self.round_fail(problem)
        elif self.loadout_preset is not None:
            # 撤离模式：携带读数只需要完整可读（上面已核验），内容不限——
            # 应用预设会整体换装。背包或安全箱有物资时仍需警告：
            # 预设只换装备，不动容器，里面的物资会带进局内。
            if not zero_containers(values):
                return self.round_fail(
                    f'撤离模式要求背包和安全箱为空（预设不换容器内容物），'
                    f'请先清空；容器 {values}'
                )
            self.zero_checked = True
            return self.round_success('选择预设')
        elif carrying:
            return self.round_fail(f'无法确认零携带，请先清空武备、装备、道具、背包和安全箱；容器 {values}，槽位 {states}')
        self.zero_checked = True
        return self.round_success()

    def _card_loadout_problem(self, values: dict[str, str], states: list[bool | None]) -> str | None:
        """开房卡携带核对：背包与装备槽为空，安全箱正好 1 件。不满足时返回停止原因。

        只核对件数，不认卡的种类；带错卡由刷卡处的持卡计数发现。
        """
        if any(states) or not empty_capacity(values.get('背包数量', '')):
            return f'开房卡只允许在安全箱放 1 张门禁卡，请清空武备、装备、道具和背包；容器 {values}，槽位 {states}'
        pair = parse_capacity_pair(values.get('安全箱数量', ''))
        if pair is None:
            return f'安全箱数量不明，停止并保留现场；容器 {values}'
        if pair[0] == 0:
            if self.card_picked or self.card_room_name is None:
                return '挑卡后安全箱仍为空，停止并保留现场'
            return self.STATUS_NEED_CARD
        if pair[0] != 1:
            return f'开房卡只允许在安全箱放 1 张门禁卡，当前安全箱 {values.get("安全箱数量")}'
        log.info('贝果开房卡：安全箱 %s，背包 %s，按带 1 张门禁卡入场', values.get('安全箱数量'), values.get('背包数量'))
        return None

    @node_from(from_name='核对零携带', status='选择预设')
    @operation_node(name='选择预设组合', timeout_seconds=120)
    def choose_loadout(self) -> OperationRoundResult:
        """撤离模式：在备战页打开预设面板，按名称唯一命中并按 A 应用。

        逐帧驱动 ``BagelChooseLoadout.step``；每一步输入前都重新核验当前画面。
        应用成功（面板关闭）后重新核对携带：装备槽应该被预设占上。
        """
        if self.loadout_preset is None:
            return self.round_fail('撤离模式未配置预设组合名称')
        if self._loadout_done:
            return self.round_success()
        if self._loadout is None:
            from .loadout import BagelChooseLoadout
            self._loadout = BagelChooseLoadout(self.ctx, self.loadout_preset)
        outcome = self._loadout.step(self, self.last_screenshot)
        if outcome is None:
            return self.round_wait('预设选择进行中', wait=0.4)
        if outcome == 'done':
            self._loadout_done = True
            log.info('贝果撤离：预设「%s」已应用', self.loadout_preset)
            return self.round_success()
        return self.round_fail(f'预设选择失败：{outcome}')

    @node_from(from_name='选择预设组合')
    @operation_node(name='核对预设携带', timeout_seconds=15)
    def verify_preset_loadout(self) -> OperationRoundResult:
        """应用预设后核对：至少一个装备槽被占上，背包与安全箱仍为空。

        耐久数值没有可靠的 OCR 区域（备战页不显示耐久条），不在这里核对；
        耐久不足的入场提示由确认入场的弹窗链处理（未知弹窗一律停止保留现场）。
        """
        if pad_driven(self.ctx):
            from src.navigation.bagel import prepare_containers, prepare_visible
            if not prepare_visible(self, self.last_screenshot):
                return self.round_retry('未识别备战页', wait=1)
            values = prepare_containers(self, self.last_screenshot)
        else:
            if not self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
                return self.round_retry('未识别备战页', wait=1)
            values = read_containers(self.ctx, self.last_screenshot)
        states = [carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS]
        if not complete_containers(values) or None in states:
            self.loadout_misses += 1
            if self.loadout_misses < 5:
                return self.round_wait(f'预设携带识别不完整，重新核对 {values}，槽位 {states}', wait=0.5)
            return self.round_fail(f'无法完整识别预设携带，停止并保留现场 {values}，槽位 {states}')
        self.loadout_misses = 0
        if not zero_containers(values):
            return self.round_fail(f'应用预设后背包或安全箱出现物资，停止并保留现场；容器 {values}')
        if not any(states):
            return self.round_fail('应用预设后装备槽仍全空，预设可能未生效，停止并保留现场')
        log.info('贝果撤离：预设携带核对通过，装备槽占用 %s，容器 %s', states, values)
        return self.round_success()

    @node_from(from_name='核对零携带', status=STATUS_NEED_CARD, ignore_status=False)
    @operation_node(name='挑选门禁卡', screenshot_before_round=False)
    def pick_card(self) -> OperationRoundResult:
        """安全箱为空时从备战进仓库挑 1 张目标房间的卡，回到备战后重新核对携带。"""
        self.card_picked = True
        operation = BagelPickKeycard(
            self.ctx, self.card_room_name or '', self.card_template, from_prepare=True,
            reserve=self.card_reserve,
        )
        result = operation.execute()
        self.screenshot()
        if not result.success:
            return self.round_fail(result.status, data=result.data)
        return self.round_success(wait=0.5)

    @node_from(from_name='核对零携带', status='需要清空启动战备')
    @operation_node(name='清空启动战备', screenshot_before_round=False)
    def clear_starting_loadout(self) -> OperationRoundResult:
        """清空成功后重新截图核对携带，不能直接设置已核验或跳过投资。"""
        if not self.allow_clear_loadout or self.clear_attempted:
            return self.round_fail('本次入场不允许再次清空战备')
        self.clear_attempted = True
        result = BagelClearLoadout(self.ctx).execute()
        self.screenshot()
        return self.round_by_op_result(result)

    @node_from(from_name='核对零携带')
    @node_from(from_name='核对预设携带')
    @operation_node(name='确认入场并等待加载', timeout_seconds=90, node_max_retry_times=3)
    def confirm_entry(self) -> OperationRoundResult:
        """零携带核验后处理装备与未满编提示，未知弹窗保留现场。"""
        if self._resume_check:
            return self.round_fail('入场暂停后需重新核对选图与携带，请从入口重新运行')
        if not self.zero_checked:
            return self.round_fail('尚未核对携带，禁止确认入场')
        pad_regular = pad_driven(self.ctx) and self.difficulty == DIFFICULTY_NORMAL
        if self._entry_clicked_at is None:
            result = self._request_entry(pad_regular)
            if not result.is_success:
                return result
            self._entry_clicked_at = self.operation_usage_time
            return self.round_wait('等待入场提示', wait=1)
        if (not self.need_investment or self.investment_confirmed) and self.is_bagel_result():
            # 入场加载期间已经死亡也属于本局，让正式任务的出生检查进入失败结算。
            return self.round_success(f'已进入{self.map_name}{self.difficulty}')
        # 开局会自动弹出局内大地图；识别后主动关闭，不空等约 30 秒自动关掉。
        if self.round_by_find_area(self.last_screenshot, '贝果-局内', '大地图图例').is_success:
            result = self.round_by_click_area('贝果-局内', '大地图返回')
            if result.is_success:
                return self.round_wait('关闭开局大地图', wait=1)
            return self.round_retry('已识别开局大地图但未能关闭', wait=1)
        if self.in_run_hud():
            if self.need_investment and not self.investment_confirmed:
                return self.round_fail(f'未核对{self.difficulty}零投资，停止并保留现场')
            return self.round_success(f'已进入{self.map_name}{self.difficulty}')
        if self.round_by_find_area(self.last_screenshot, '贝果-入场确认', '投资标题').is_success:
            self._pending_warning = None
            if self.investment_confirmed:
                # 慢机开始加载时画面可能停住，投资页残留不代表点击无效；只等待，不重复点击。
                if self.operation_usage_time - self._investment_clicked_at >= _ENTRY_DIALOG_TIMEOUT_SECONDS:
                    return self.round_fail('零投资入场未生效，停止并保留现场')
                return self.round_wait('等待零投资入场', wait=0.5)
            amount = read_coin_value(self.ctx, self.last_screenshot, '贝果-入场确认', '投资金额')
            if amount != '0':
                # WAIT 会重置框架重试次数，单独限次以防 MIN 无效时反复点击。
                if self.investment_retries >= 3:
                    return self.round_fail('无法确认零投资，停止并保留现场')
                self.investment_retries += 1
                valid_amount = re.fullmatch(r'[0-9]+(?:\.[0-9]+)?[KM]|[0-9]+', amount) is not None
                if not valid_amount or float(amount.rstrip('KM')) <= 0:
                    return self.round_retry('投资金额识别不明，重新核对', wait=1)
                result = self.round_by_find_and_click_area(
                    self.last_screenshot, '贝果-入场确认', '投资最小值', retry_wait=1,
                )
                if result.is_success:
                    return self.round_wait('已点击 MIN，等待重新核对投资金额', wait=1)
                return result
            result = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-入场确认', '零投资前往空洞',
            )
            if result.is_success:
                self.investment_confirmed = True
                self._investment_clicked_at = self.operation_usage_time
                return self.round_wait('等待零投资入场', wait=1)
            return result
        text = read_entry_warning_text(self.ctx, self.last_screenshot)
        warning = entry_warning(text, self.target_recommended_value)
        if pad_regular and warning == '零装备价值':
            compact = re.sub(r'\s', '', text)
            if (re.search(r'当前装备价值为0(?![0-9])', compact) is None
                    or re.search(r'未达到推荐价值12000(?![0-9])', compact) is None):
                return self.round_fail('未核对常规零战备价值，停止并保留现场')
        if warning is not None:
            if warning == self._pending_warning:
                elapsed = self.operation_usage_time - self._warning_started_at
                if elapsed >= _ENTRY_DIALOG_TIMEOUT_SECONDS:
                    return self.round_fail('入场确认持续未消失，停止并保留现场')
                # 手柄模式同样允许补确认：弹窗弹出动画期间输入会被吃掉，第一次按 A
                # 常常落在死窗里（2026-11-27 probe 6 实证——唯一一次按 A 没生效，
                # 之后手柄分支短路成永远等待，15 秒超时失败）。confirm_focused_dialog
                # 自身核验焦点在「确认」才按 A，补按不会落到「取消」。
                if elapsed < _ENTRY_RECLICK_SECONDS or self._warning_reclicked:
                    return self.round_wait('等待入场确认切换', wait=0.25)
            elif warning in self.confirmed_warnings:
                return self.round_fail('已处理的入场提示再次出现，停止并保留现场')
            if pad_regular:
                from src.navigation.bagel import confirm_focused_dialog
                result = confirm_focused_dialog(self, self.last_screenshot, warning)
            else:
                result = self.round_by_find_and_click_area(
                    self.last_screenshot, '贝果-入场确认', '确认',
                    pre_delay=0.15, retry_wait=0.25,
                )
            if result.is_success:
                if warning == self._pending_warning:
                    self._warning_reclicked = True
                else:
                    self._pending_warning = warning
                    self._warning_started_at = self.operation_usage_time
                    self._warning_reclicked = False
                self.confirmed_warnings.add(warning)
                return self.round_wait(warning, wait=0.25)
            return result
        if text and self.round_by_find_area(self.last_screenshot, '贝果-入场确认', '确认').is_success:
            return self.round_fail('未知入场确认，停止并保留现场')
        if self._pending_warning is not None:
            # 慢机下一个弹窗可能出现得晚，只等待，由节点超时兜底。
            # 无投资弹窗时，若已确认过提示且等待超过1秒，弹窗已关闭，直接转入等待加载
            if not self.need_investment and self.operation_usage_time - self._warning_started_at >= 1.0:
                self._pending_warning = None
                return self.round_wait('等待贝果加载完成', wait=1)
            return self.round_wait('等待入场提示切换', wait=0.25)
        if (not pad_regular and not self.confirmed_warnings and not self._entry_reclicked
                and self.operation_usage_time - self._entry_clicked_at >= _ENTRY_RECLICK_SECONDS
                and self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success):
            # 「前往空洞」点击后一直没有弹窗、仍停在备战页时，补点一次；之后只等待。
            result = self.round_by_find_and_click_area(self.last_screenshot, '贝果-备战', '前往空洞')
            if result.is_success:
                self._entry_reclicked = True
                return self.round_wait('补点前往空洞', wait=1)
        return self.round_wait('等待贝果加载完成', wait=1)

    def _request_entry(self, pad_regular: bool) -> OperationRoundResult:
        if pad_regular:
            from src.navigation.bagel import start_from_prepare
            return start_from_prepare(self, self.last_screenshot)
        return self.round_by_find_and_click_area(self.last_screenshot, '贝果-备战', '前往空洞')
