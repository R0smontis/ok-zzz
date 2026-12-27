# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/enter.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import re
import time
from math import isfinite
from typing import TYPE_CHECKING

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils import str_utils
from onedragon.utils.log_utils import log
from src.controls.gamepad import pad_key
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport

from ..defs import (
    DEFAULT_CLEAN_FILTER_GROUPS,
    DEFAULT_DIFFICULTY,
    DIFFICULTY_HAZARD,
    DIFFICULTY_NORMAL,
    DIFFICULTY_RECOMMENDED_VALUES,
    SELECT_PAGE_MAPS,
    MAP_JANUS,
    MAP_OUTSKIRTS,
    RECOMMENDED_VALUE,
    pad_driven,
)
from ..red_collection import STATUS_RED_DONE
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
from ..vision.slots import safe_occupied_indices
from .clear_loadout import LOADOUT_CENTERS, BagelClearLoadout
from .exit import BagelExit
from .go_back import BagelReturn
from .open_compendium import BagelOpenCompendium
from .operation import BagelOperation, execute_foreign_operation
from .pick_keycard import BagelPickKeycard
from .settle import BagelSettleWarehouse
from .store_carried import read_carried_backpack
from .transfer import carried_slot_state

if TYPE_CHECKING:
    from ..red_collection import RedCollectionTracker
    from .loadout import BagelChooseLoadout
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

#: 入场点击后的补点时机；慢机弹窗出现或关闭可能晚于该时间，补点只做一次。
_ENTRY_RECLICK_SECONDS: float = 3
# 零战备连出数个弹窗，刚切换的一帧可能只读到标题。
_ENTRY_DIALOG_TRANSITION_SECONDS = 1.0
#: 同一入场提示点击后仍未消失、零投资点击后投资页仍未消失的等待上限。
_ENTRY_DIALOG_TIMEOUT_SECONDS: float = 15
# 覆盖普通确认、单按钮提示和助战物资引导的按钮行，避开备战页底部的「取消出战」。
_ENTRY_DIALOG_BUTTONS = Rect(675, 585, 1265, 870)
_RESOURCE_ACTIONS = ('消耗', '购买', '扣除', '扣款', '支付', '花费', '出售', '付费', '收费', '兑换', '使用道具',
                     '修理', '维修', '耐久', '不足')
_RESOURCE_WORDS = _RESOURCE_ACTIONS + ('修复', '投资')
_DIALOG_WORDS = ('取消', '确认', '确定', '是否')
_VALUE_PUNCTUATION = re.compile(r'[\s，,。.．、？?：:；;]')


def _parse_value_warning(text: str) -> tuple[str, str] | None:
    """解析低装备价值提示的两个金额；固定句允许一处 OCR 多字或形近误读。"""
    tokens = re.findall(
        r'(?<![0-9A-Za-z])[0-9]+(?:[.．][0-9]+)?[A-Za-z]*',
        re.sub(r'\s+', '', text),
    )
    if len(tokens) != 2 or not all(token.isdecimal() for token in tokens):
        return None
    value, recommended = tokens
    # 实机常规/困难弹窗会写「将会面临挑战」，旧帧写「将会面临极大挑战」；
    # 两处只是同一固定提示的可选强调词，去掉后再做单字符容错比对。
    compact = _VALUE_PUNCTUATION.sub('', text).replace('极大', '')
    template = f'当前装备价值为{value}未达到推荐价值{recommended}将会面临挑战是否继续前往'
    if str_utils.levenshtein_distance(compact, template) > 1:
        return None
    return value, recommended
# 入场前能读到提示片段就要拦截。请求入场后，只有完整的出战问句才能授权按确认。
_DEPLOY_WARNING = re.compile(
    r'(?:(?:当前)?(?:代理人)?队伍未满编|存在未装备武备的代理人|未装备武备|'
    # 实机 OCR 曾把「刃」读成「刀」（2 字框 1290 宽的真实弹窗），两者都放行。
    r'未穿戴队伍装备(?:[（(][異异昇]体[刃刀]、抗蚀器[）)])?|'
    # 同一实机弹窗的左右括号会分别被 OCR 读成半角或全角，括号内只接受已核实的说明。
    r'未装备[\[【［（(]?抗蚀器[\]】］)）]?(?:[（(]抗蚀器可以提高代理人的生存能力[）)])?)[，,]?是否直接出战[？?]?'
)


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
        loadout_preset: str | None = None, card_in_safe: bool = False, support_only: bool = False,
        red_tracker: 'RedCollectionTracker | None' = None,
        max_loadout_value: int = 0,
        card_rooms: tuple[tuple[str, str], ...] = (), card_map: str = MAP_OUTSKIRTS,
        buy_pending: dict[str, int] | None = None, claim_auction: bool = False,
    ) -> None:
        """正式应用首次入场允许清空并重建快捷手册入口；独立工具默认复用现有贝果页。

        Args:
            map_name: 进入的地图，雅努斯幻境或城郊幻境。
            carry_card: 开房卡模式：安全箱必须正好有 1 件物品（门禁卡），背包与装备槽为空，
                不自动清空战备。安全箱为空时从备战进仓库挑 1 张卡。
            card_room_name: 开房卡房间显示名称，挑卡时与门禁卡浮窗标题比对。
            card_template: 该房间门禁卡的图标模板，挑卡时给候选格排序。
            card_reserve: 保留张数，挑卡前清点仓库，不多于这个数就不挑。
            card_in_safe: 上局已留卡或已在仓库挑卡，允许带一格物资离开结算页。
            loadout_preset: 撤离模式：要应用的预设组合显示名；非 None 时跳过零携带核对，
                改为在备战页选择预设。用户必须先把预设改成唯一名字。
            support_only: 常规战斗只允许游戏预置的六格助战物资，不卸装也不自动改变助战设置。
            max_loadout_value: 应用预设前核对的装备总价上限，0 表示不限。
            red_tracker: 红品收集模式；给定且尚未扫描时，在打开选图前扫描图鉴。
        """
        timeout = 660 if allow_clear_loadout else 240
        super().__init__(ctx, op_name='贝果-入场', timeout_seconds=timeout + (300 if carry_card or card_rooms else 0) + (90 if claim_auction else 0) + (120 if loadout_preset else 0) + (300 if red_tracker else 0))
        self.red_tracker: 'RedCollectionTracker | None' = red_tracker
        self._red_scanned: bool = False
        self.card_rooms = card_rooms
        self.allow_cardless_run = False
        self.card_map = card_map
        self.buy_pending = buy_pending
        self.stock_checked = False
        self.stock = None
        self.claim_auction = claim_auction
        self.claimed_auction = False
        self.card_room_name: str | None = card_room_name
        self.card_template: str | None = card_template
        self.card_reserve: int = card_reserve
        self.card_picked: bool = False
        """本次入场是否已经挑过卡；只挑一次，挑完仍不对就停止。"""
        self.difficulty: str = difficulty
        self.map_name: str = map_name
        self.other_map: str = MAP_OUTSKIRTS if map_name == MAP_JANUS else MAP_JANUS
        self.carry_card: bool = carry_card
        self.card_in_safe = carry_card and card_in_safe
        self.target_recommended_value: str = DIFFICULTY_RECOMMENDED_VALUES.get(difficulty, RECOMMENDED_VALUE)
        """目标难度的推荐价值；两张地图共用同一张表。"""
        self.loadout_preset: str | None = loadout_preset
        self.max_loadout_value = max_loadout_value
        """撤离模式要应用的预设名；None 表示零携带核对（跑刀/开房卡）。"""
        self.support_only = support_only
        self._loadout: BagelChooseLoadout | None = None
        """撤离模式的预设选择推进器（BagelChooseLoadout）；进场核对时创建。"""
        self._loadout_done: bool = False
        """撤离模式预设是否已应用并核验。"""
        self._preset_frame_time: float | None = None
        self._preset_slot_states: tuple[bool, ...] = ()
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
        self._investment_frame_time: float | None = None
        self._zero_investment_at: float | None = None
        self._investment_tutorial_steps: int = 0
        self._gameplay_guide_frame_time: float | None = None
        self._gameplay_guide_presses: int = 0
        self._entry_clicked_at: float | None = None
        self._entry_use_pad: bool | None = None
        self._entry_frame_time: float | None = None
        self._entry_reclicked: bool = False
        self._opening_map_seen: bool = False
        self._opening_map_frame_time: float | None = None
        self._opening_map_clicked: bool = False
        self._pending_warning: str | None = None
        self._warning_started_at: float = 0
        self._warning_reclicked: bool = False
        self._resume_check: bool = False

    @property
    def entry_requested(self) -> bool:
        """已发送入场操作时即使尚未读到局内画面也须保留未完成统计。"""
        return self._entry_clicked_at is not None

    def handle_init(self) -> None:
        """重复运行时清除上一局的确认状态。"""
        super().handle_init()
        self.world_recovery_attempted = False
        self._red_scanned = False
        self.zero_checked = False
        self.confirmed_warnings.clear()
        self.investment_confirmed = False
        self.investment_retries = 0
        self._investment_clicked_at = 0
        self._investment_frame_time = None
        self._zero_investment_at = None
        self._investment_tutorial_steps = 0
        self._gameplay_guide_frame_time = None
        self._gameplay_guide_presses = 0
        self._entry_clicked_at = None
        self._entry_use_pad = None
        self._entry_frame_time = None
        self._entry_reclicked = False
        self._opening_map_seen = False
        self._opening_map_frame_time = None
        self._opening_map_clicked = False
        self.clear_attempted = False
        self.loadout_misses = 0
        self._pending_warning = None
        self._warning_started_at = 0
        self._warning_reclicked = False
        self._resume_check = False
        self.card_picked = False
        self.stock_checked = False
        self.stock = None
        self.claimed_auction = False
        self._bagel_hub_go = 0
        self._bagel_hub_pad_frame = None
        self._bagel_menu_input_frame = None
        self._bagel_guide_started = False
        self._bagel_intro_presses = 0
        self._bagel_intro_pressed_at = -100
        self._bagel_unlock_frame = None
        self._bagel_map_steps = 0
        self._bagel_difficulty_steps = 0
        self._bagel_prepare_steps = 0
        self._bagel_prepare_back = 0
        self._bagel_prepare_guide_actions: set[str] = set()
        self._bagel_preset_steps = 0
        self._bagel_preset_focus_steps = 0
        self._preset_frame_time = None
        self._preset_slot_states = ()
        self._loadout = None
        self._loadout_done = False

    def _map_state(self) -> str:
        """读选图页：``ok`` 地图与难度都对，``wrong`` 明确选错，``unknown`` 读数不明。"""
        selected = read_area(self.ctx, self.last_screenshot, '贝果-选图', '选中地图')
        value = read_coin_value(self.ctx, self.last_screenshot, '贝果-选图', '推荐价值')
        expected = self.target_recommended_value
        if selected == self.map_name and value == expected:
            return 'ok'
        if selected in SELECT_PAGE_MAPS and selected != self.map_name:
            return 'wrong'
        if selected == self.map_name and value.isdecimal() and value != expected:
            return 'wrong'
        return 'unknown'

    def handle_pause(self) -> None:
        """暂停后撤销入场资格，不能信任用户可能已改变的携带与选择。"""
        super().handle_pause()
        self._resume_check = True
        self.zero_checked = False
        self._zero_investment_at = None

    def _fresh_frame(self, previous: float | None) -> bool:
        """仅用完整、时间有效且晚于上次核验或操作的画面。"""
        stamp = self.last_screenshot_time
        return (getattr(self.last_screenshot, 'shape', None) == (1080, 1920, 3)
                and type(stamp) in (float, int) and isfinite(stamp)
                and stamp > 0 and (previous is None or stamp > previous))

    def _input_active(self, use_pad: bool | None) -> bool:
        return (not self._resume_check and self.ctx.run_context.is_context_running
                and pad_driven(self.ctx) == use_pad)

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
        """仅恢复已经结算的遗留局，无法核对来源和携带的进行中对局交给用户。"""
        from src.navigation.bagel import run_map_visible

        if not self.allow_clear_loadout:
            return self.round_success()
        if self.is_bagel_result() or self._has_settlement_notice():
            result = BagelExit(self.ctx, settlement_only=True).execute()
            self.screenshot()
            return self.round_by_op_result(result)
        if pad_driven(self.ctx):
            from src.navigation.bagel import exit_prompt_visible, pause_visible
            at_menu = exit_prompt_visible(self, self.last_screenshot) or pause_visible(self, self.last_screenshot)
        else:
            at_menu = self._has('按钮-退出战斗', '战斗-菜单')
        searching = self._has('搜查安全箱') and any(
            self._has(name) for name in ('搜查容器标题', '电子保险箱标题', '全部拾取_单行', '全部拾取_双行')
        )
        if (at_menu or self._has('提示', '贝果-退出确认') or self._has('大地图图例')
                or run_map_visible(self, self.last_screenshot) or searching or self.in_run_hud()):
            return self.round_fail('当前对局尚未结算，请手动处理后重新启动')
        if self._has('投资标题', '贝果-入场确认'):
            return self.round_fail('启动时已在投资页，请先返回选图')
        return self.round_success()

    @node_from(from_name='恢复启动贝果局')
    @operation_node(name='处理启动仓库')
    def handle_starting_warehouse(self) -> OperationRoundResult:
        """首次启动恢复仓库遗留物，包括上次清空途中停下的备战仓库。"""
        sale_state = warehouse_sale_state(self.ctx, self.last_screenshot)
        if sale_state is not None:
            return self.round_fail(f'检测到仓库出售状态（{sale_state}），停止并保留现场')
        if pad_driven(self.ctx):
            from src.navigation.bagel import warehouse_visible
            if warehouse_visible(self, self.last_screenshot):
                # 交给下一节点用手柄处理，避免误走备战仓库清空流程。
                return self.round_success()
        if not self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success:
            return self.round_success()
        settlement = self.round_by_find_area(self.last_screenshot, '贝果-仓库', '返回研究站').is_success
        if not self.allow_clear_loadout:
            if settlement and not pad_driven(self.ctx):
                # 后续入场只在下一节点按新画面核验背包和留卡，不再自动清空。
                return self.round_success()
            return self.round_fail('本次入场不允许清空仓库遗留物资')
        if (read_carried_backpack(self.ctx, self.last_screenshot) is None
                or parse_capacity_pair(read_area(self.ctx, self.last_screenshot, '贝果-仓库', '仓库数量')) is None):
            return self.round_retry('无法核对启动仓库数量', wait=0.5)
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
                difficulty_lock_status, handle_entry_overlay, handle_prepare_guide, map_card_locked, map_selection,
                prepare_visible, warehouse_visible,
            )
            overlay = handle_prepare_guide(self, self.last_screenshot)
            if overlay is None:
                overlay = handle_entry_overlay(self, self.last_screenshot)
            if overlay is not None:
                return overlay
            at_prepare = prepare_visible(self, self.last_screenshot)
            selection = map_selection(self, self.last_screenshot)
            at_map = selection is not None
            if at_map and self.prepare_shortcut_entry:
                if selection[0] != self.map_name and map_card_locked(self, self.last_screenshot):
                    return self.round_fail(f'{self.map_name}未解锁')
                locked = difficulty_lock_status(self, self.last_screenshot, selection)
                if locked:
                    return self.round_fail(locked)
            at_warehouse = warehouse_visible(self, self.last_screenshot)
        else:
            from src.navigation.bagel import handle_map_unlock
            overlay = handle_map_unlock(self, self.last_screenshot)
            if overlay is not None:
                return overlay
            at_prepare = self._has('预设组合', '贝果-备战')
            at_map = self._has('前往备战', '贝果-选图')
            at_warehouse = self._has('放入仓库', '贝果-仓库')
            if at_warehouse != self._has('返回研究站', '贝果-仓库'):
                return self.round_retry('结算仓库按钮识别不全，等待重新核对', wait=0.5)
        if at_warehouse:
            if warehouse_sale_state(self.ctx, self.last_screenshot) is not None:
                return self.round_fail('仓库正在出售，停止并保留现场')
            occupied = safe_occupied_indices(self.last_screenshot)
            if occupied is None:
                return self.round_retry('无法核对结算仓库安全箱', wait=0.5)
            backpack = read_carried_backpack(self.ctx, self.last_screenshot)
            if backpack is None:
                return self.round_retry('无法核对结算仓库背包', wait=0.5)
            if pad_driven(self.ctx) and (occupied or backpack[0]) and self.allow_clear_loadout:
                # 手柄结算页只支持长按入库，不能走备战仓库的鼠标转存或出售。
                stored = BagelSettleWarehouse(self.ctx, auto_clean=False, sell_due=False).execute()
                if not stored.success:
                    return self.round_by_op_result(stored)
                returned = BagelReturn(self.ctx).execute()
                if not returned.success:
                    return self.round_by_op_result(returned)
                return self.round_wait('已完成启动入仓，重新核对入口', wait=0.5)
            if backpack[0]:
                return self.round_fail('结算仓库背包仍有物资，禁止开始新局')
            if len(occupied) > int(self.card_in_safe):
                return self.round_fail('结算仓库安全箱仍有物资，禁止开始新局')
            if pad_driven(self.ctx):
                from src.navigation.bagel import return_from_warehouse
                return return_from_warehouse(self, self.last_screenshot)
            return self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-仓库', '返回研究站', success_wait=1)
        # 有入场保护的选图演练不会进入关卡。正式任务仍须从已知出发位置重建入口。
        if (at_map and not at_prepare and pad_driven(self.ctx)
                and self.prepare_shortcut_entry and self.red_tracker is None and not self.claim_auction
                and dry_run.previewing() and '贝果-确认入场' in dry_run.stop_before()):
            return self.round_success()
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
    @operation_node(name='扫描红色图鉴', timeout_seconds=300, screenshot_before_round=False)
    def scan_red_compendium(self) -> OperationRoundResult:
        """红品模式首次入场前扫描图鉴；其他模式直接进入打开选图节点。"""
        if self.claim_auction and not self.claimed_auction:
            from .claim_auction_coin import BagelClaimAuctionCoin
            result = BagelClaimAuctionCoin(self.ctx).execute()
            if not result.success:
                return self.round_by_op_result(result)
            self.claimed_auction = result.status in (
                BagelClaimAuctionCoin.STATUS_CLAIMED, BagelClaimAuctionCoin.STATUS_ALREADY_CLAIMED,
            )
        if self.red_tracker is None or self._red_scanned:
            return self.round_success('无需扫描图鉴')
        self._red_scanned = True
        from .scan_compendium import BagelScanCompendium
        operation = BagelScanCompendium(self.ctx, self.red_tracker)
        result = operation.execute()
        if operation.last_screenshot is not None:
            self.last_screenshot = operation.last_screenshot
            self.last_screenshot_time = operation.last_screenshot_time
        if not result.success:
            return self.round_fail(
                f'红色图鉴扫描未完成：{result.status}'
                + (f'；{result.data}' if result.data else ''),
            )
        if self.red_tracker.complete:
            log.info('贝果红色图鉴：%s，任务结束', self.red_tracker.summary_text())
            return self.round_success(STATUS_RED_DONE, data=self.red_tracker.summary_text())
        time.sleep(0.2)
        self.screenshot()
        return self.round_success('红品图鉴扫描完成', data=self.red_tracker.summary_text())

    @node_from(from_name='扫描红色图鉴')
    @operation_node(name='打开贝果选图', timeout_seconds=20)
    def open_map(self) -> OperationRoundResult:
        """只接受主页面或选图页，不从未知备战直接进局。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import open_map
            return open_map(self, self.last_screenshot)
        from src.navigation.bagel import handle_map_unlock
        overlay = handle_map_unlock(self, self.last_screenshot)
        if overlay is not None:
            return overlay
        if self.round_by_find_area(self.last_screenshot, '贝果-选图', '前往备战').is_success:
            return self.round_success()
        if not self._at_main_page():
            return self.round_retry('请从贝果计划-主页面开始', wait=1)
        return self.round_by_find_and_click_area(
            self.last_screenshot, '贝果计划-主页面', '前往空洞',
            until_find_all=[('贝果-选图', '前往备战')], success_wait=1, retry_wait=1,
        )

    @node_from(from_name='扫描红色图鉴', status=STATUS_RED_DONE)
    @operation_node(name='红色图鉴已齐', screenshot_before_round=False)
    def red_collection_finished(self) -> OperationRoundResult:
        """扫描确认当前可收集红品已全部拥有：不进场，直接结束任务并从主页面返回。"""
        summary = self.red_tracker.summary_text() if self.red_tracker is not None else ''
        return self.round_success(STATUS_RED_DONE, data=summary)

    @node_from(from_name='打开贝果主页面', status='已在备战')
    @node_from(from_name='核对零携带', status='重新核对选图')
    @node_from(from_name='打开备战', status='重新核对选图')
    @operation_node(name='备战返回选图', timeout_seconds=15)
    def return_to_map(self) -> OperationRoundResult:
        """直接从备战启动时先返回选图，不能沿用未经核对的地图和难度。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import return_to_map
            return return_to_map(self, self.last_screenshot)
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
        if self.map_name not in SELECT_PAGE_MAPS:
            return self.round_fail(f'不支持选择地图 {self.map_name}')
        if pad_driven(self.ctx):
            from src.navigation.bagel import choose_map
            return choose_map(self, self.last_screenshot)
        from src.navigation.bagel import map_card_center, map_card_locked, map_obscured
        if map_obscured(self, self.last_screenshot):
            return self.round_wait('等待选图提示关闭', wait=.4)
        selected = read_area(self.ctx, self.last_screenshot, '贝果-选图', '选中地图')
        if selected == self.map_name:
            return self.round_success(f'已核对{self.map_name}')
        if self.node_clicked or selected not in SELECT_PAGE_MAPS:
            return self.round_wait('等待核对选中地图', wait=0.25)
        if map_card_locked(self, self.last_screenshot):
            return self.round_fail(f'{self.map_name}未解锁')
        card = map_card_center(self, self.last_screenshot)
        if card is not None:
            if not self.ctx.controller.click(card):
                return self.round_retry('地图选择未送达', wait=.4)
            self.node_clicked = True
            return self.round_wait(f'等待{self.map_name}选择生效', wait=.4)
        if selected == '黑水基地' or self.map_name not in (MAP_JANUS, MAP_OUTSKIRTS):
            return self.round_wait('等待核对地图列表', wait=.4)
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
        from src.navigation.bagel import map_obscured
        if map_obscured(self, self.last_screenshot):
            return self.round_wait('等待选图提示关闭', wait=.4)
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
        if self._resume_check:
            return self.round_success('重新核对选图')
        if pad_driven(self.ctx):
            from src.navigation.bagel import handle_prepare_guide, open_prepare, prepare_visible
            guide = handle_prepare_guide(self, self.last_screenshot)
            if guide is not None:
                return guide
            if prepare_visible(self, self.last_screenshot):
                return self.round_success()
            return open_prepare(self, self.last_screenshot)
        if self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
            return self.round_success()
        from src.navigation.bagel import map_obscured
        if map_obscured(self, self.last_screenshot):
            return self.round_wait('等待选图提示关闭', wait=.4)
        state = self._map_state()
        if state == 'wrong':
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
    @node_from(from_name='核对邦邦卡包')
    @operation_node(name='核对零携带', timeout_seconds=15)
    def verify_zero_loadout(self) -> OperationRoundResult:
        """未知先重读；首次非零转入清空，其余入场继续拒绝残留。"""
        self.zero_checked = False
        if self._resume_check:
            return self.round_success('重新核对选图')
        use_pad = pad_driven(self.ctx)
        if use_pad:
            from src.navigation.bagel import handle_prepare_guide, prepare_visible
            guide = handle_prepare_guide(self, self.last_screenshot)
            if guide is not None:
                return guide
            if not prepare_visible(self, self.last_screenshot):
                return self.round_retry('未识别备战页', wait=1)
        elif not self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success:
            return self.round_retry('未识别备战页', wait=1)
        values, states = self._read_carry(use_pad)
        if not self._input_active(use_pad):
            return self.round_fail('携带核对中断，请重新核对选图与携带')
        if not complete_containers(values) or None in states:
            self.loadout_misses += 1
            if self.loadout_misses < 5:
                return self.round_wait(f'携带识别不完整，重新核对 {values}，槽位 {states}', wait=0.5)
            return self.round_fail(f'无法完整识别携带，停止并保留现场 {values}，槽位 {states}')
        self.loadout_misses = 0
        carrying = not zero_containers(values) or any(states)
        if self.support_only:
            if not self._support_verified(use_pad, values, states):
                return self.round_fail('常规战斗仅接受完整助战物资，请开启助战预使用并清空自有物资')
            log.info('贝果战斗：六格助战物资已锁定，装备价值 700，背包和安全箱为空')
        elif (carrying and self.loadout_preset is None and self.allow_clear_loadout
                and not self.clear_attempted and not self.card_picked):
            # 只为跑刀和开房卡卸装。预设直接换装，容器有物资时留在备战页。
            # 挑过卡后安全箱里的就是挑中的卡，不能再清空，否则会清空、挑卡循环。
            return self.round_success('需要清空启动战备')
        elif self.carry_card:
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
            return self.round_success('选择预设')
        elif carrying:
            return self.round_fail(f'无法确认零携带，请先清空武备、装备、道具、背包和安全箱；容器 {values}，槽位 {states}')
        if self.card_rooms and not self.stock_checked:
            return self.round_success('需要核对卡包')
        if not self._fresh_frame(None):
            return self.round_wait('等待备战新画面', wait=0.25)
        self._entry_frame_time = self.last_screenshot_time
        self._entry_use_pad = use_pad
        self.zero_checked = True
        return self.round_success()

    def _support_verified(self, use_pad: bool, values: dict[str, str], states: list[bool | None]) -> bool:
        from src.navigation.bagel import support_loadout_visible
        return (use_pad and self.difficulty == DIFFICULTY_NORMAL and not self.carry_card
                and self.loadout_preset is None and zero_containers(values)
                and states == [True, True, True, True, False, False, True, True, False, False]
                and support_loadout_visible(self, self.last_screenshot))

    def _read_carry(self, use_pad: bool) -> tuple[dict[str, str], list[bool | None]]:
        from src.navigation.bagel import prepare_containers
        values = (prepare_containers(self, self.last_screenshot) if use_pad
                  else read_containers(self.ctx, self.last_screenshot))
        return values, [carried_slot_state(self.last_screenshot, center) for center in LOADOUT_CENTERS]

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
        返回备战页后需在新画面复核装备图标、道具数量与总价。
        """
        from .loadout import BagelChooseLoadout
        self.zero_checked = False
        if not self._input_active(True):
            return self.round_fail('预设选择中断，请重新核对选图与携带')
        if self.loadout_preset is None:
            return self.round_fail('撤离模式未配置预设组合名称')
        if self._loadout_done:
            return self.round_success()
        if not self._fresh_frame(self._preset_frame_time):
            return self.round_wait('等待预设新画面', wait=0.4)
        self._preset_frame_time = self.last_screenshot_time
        if self._loadout is None:
            self._loadout = BagelChooseLoadout(self.ctx, self.loadout_preset, max_value=self.max_loadout_value)
        outcome = self._loadout.step(self, self.last_screenshot)
        if not self._input_active(True):
            return self.round_fail('预设选择中断，请重新核对选图与携带')
        if outcome is None:
            return self.round_wait('预设选择进行中', wait=0.4)
        if outcome == 'done':
            self._loadout_done = True
            log.info('贝果撤离：已返回备战页，待核实预设「%s」', self.loadout_preset)
            return self.round_success()
        return self.round_fail(f'预设选择失败：{outcome}')

    @node_from(from_name='选择预设组合')
    @operation_node(name='核对预设携带', timeout_seconds=15)
    def verify_preset_loadout(self) -> OperationRoundResult:
        """应用后逐格核对预设，背包与安全箱仍须为空。

        预设卡不显示耐久，备战页能读到时比较换装后与出发前两次读数。
        """
        self.zero_checked = False
        return self._verify_preset_frame()

    def _verify_preset_frame(self) -> OperationRoundResult:
        """换装完成后和实际发出入场请求前，各自核验一张独立的备战画面。"""
        from src.navigation.bagel import prepare_visible, preset_dialog_visible

        if not self._input_active(True) or not self._loadout_done or self._loadout is None:
            return self.round_fail('预设应用未核实，请重新核对选图与携带')
        if self._preset_frame_time is None or not self._fresh_frame(self._preset_frame_time):
            return self.round_wait('等待换装后的新画面', wait=0.4)
        self._preset_frame_time = self.last_screenshot_time
        if preset_dialog_visible(self, self.last_screenshot):
            return self.round_fail('换装后出现操作提示，停止并保留现场')
        if not prepare_visible(self, self.last_screenshot):
            return self.round_retry('未识别备战页', wait=1)
        values, states = self._read_carry(True)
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
        if not self._loadout.matches_equipment(self.last_screenshot, states):
            return self.round_fail('换装后槽位或图标与目标预设不符，停止并保留现场')
        if not self._loadout.matches_readings(self, self.last_screenshot):
            if getattr(self._loadout, 'durability_mismatch', False) is True:
                return self.round_fail('装备耐久为零或换装后发生变化，请核对战备')
            return self.round_fail('换装后无法核实目标预设的道具数量或装备总价，停止并保留现场')
        if not self._input_active(True):
            return self.round_fail('预设核对中断，请重新核对选图与携带')
        self._preset_slot_states = tuple(states)
        self.zero_checked = True
        log.info('贝果撤离：预设携带核对通过，装备槽占用 %s，容器 %s', states, values)
        return self.round_success()

    @node_from(from_name='核对零携带', status='需要核对卡包', ignore_status=False)
    @operation_node(name='核对邦邦卡包', screenshot_before_round=False)
    def check_stock(self) -> OperationRoundResult:
        from .check_keycard import BagelCheckKeycard
        result = BagelCheckKeycard(
            self.ctx, self.card_map, self.card_rooms, from_prepare=True,
            reserve=self.card_reserve, buy_pending=self.buy_pending,
        ).execute()
        self.stock = result.data
        if not result.success:
            if not (self.allow_cardless_run and result.status == BagelCheckKeycard.STATUS_NONE_AVAILABLE):
                return self.round_by_op_result(result)
        elif self.stock is None or (not self.allow_cardless_run and not any(
                count is not None and count > self.card_reserve for count in self.stock.counts.values())):
            return self.round_fail('没有核实到可用房卡，未进入调查')
        self.stock_checked = True
        return self.round_success('已核对卡包', wait=0.5)

    @node_from(from_name='核对零携带', status=STATUS_NEED_CARD, ignore_status=False)
    @operation_node(name='挑选门禁卡', screenshot_before_round=False)
    def pick_card(self) -> OperationRoundResult:
        """安全箱为空时从备战进仓库挑 1 张目标房间的卡，回到备战后重新核对携带。"""
        if self._resume_check:
            return self.round_fail('挑卡前已暂停，请重新核对选图与携带')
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
        if self._resume_check:
            return self.round_fail('清空战备前已暂停，请重新核对选图与携带')
        if self.loadout_preset is not None or self.support_only:
            return self.round_fail('预设或助战模式禁止清空启动战备')
        if not self.allow_clear_loadout or self.clear_attempted:
            return self.round_fail('本次入场不允许再次清空战备')
        self.clear_attempted = True
        result = BagelClearLoadout(self.ctx).execute()
        self.screenshot()
        return self.round_by_op_result(result)

    @node_from(from_name='核对零携带')
    @node_from(from_name='核对预设携带')
    @operation_node(name='确认入场并等待加载', timeout_seconds=150, node_max_retry_times=3)
    def confirm_entry(self) -> OperationRoundResult:
        """零携带核验后处理装备与未满编提示，未知弹窗保留现场。"""
        from src.navigation.bagel import opening_map_back, run_map_visible

        if self._resume_check:
            return self.round_fail('入场暂停后需重新核对选图与携带，请从入口重新运行')
        if not self.zero_checked:
            return self.round_fail('尚未核对携带，禁止确认入场')
        if self.last_screenshot is None:
            self._zero_investment_at = None
            return self.round_retry('未取得入场画面，等待重新核对', wait=0.5)
        if self._entry_use_pad is None:
            self._entry_use_pad = pad_driven(self.ctx)
        use_pad = self._entry_use_pad
        if (self.loadout_preset is not None and not use_pad) or not self._input_active(use_pad):
            return self.round_fail('入场控制模式已改变或操作中断，请重新核对选图与携带')
        if self._entry_clicked_at is None:
            result = self._request_entry(use_pad)
            if not result.is_success:
                return result
            self._entry_clicked_at = self.operation_usage_time
            self._entry_frame_time = self.last_screenshot_time
            return self.round_wait('等待入场提示', wait=1)
        if self.is_bagel_result():
            # 入场加载期间已经死亡也属于本局，让正式任务的出生检查进入失败结算。
            return self._complete_entry()
        if run_map_visible(self, self.last_screenshot) or self._has('大地图图例'):
            if self.need_investment and (not self.investment_confirmed or self._investment_frame_time is None):
                return self.round_fail(f'未核对{self.difficulty}零投资，停止并保留现场')
            previous = self._investment_frame_time if self.need_investment else self._entry_frame_time
            if not self._fresh_frame(self._opening_map_frame_time or previous):
                return self.round_wait('等待大地图新画面', wait=.5)
            # 地图过渡可能漏读图例。出现地图后只能等局内 HUD 或结算，禁止再补点入场。
            self._opening_map_seen = True
            self._opening_map_frame_time = self.last_screenshot_time
            # 手柄实帧未露出返回键提示，保留倒计时自动关图，避免混入鼠标输入。
            if not use_pad and not self._opening_map_clicked:
                back = opening_map_back(self, self.last_screenshot)
                if back is not None:
                    if (self._has('确认', '贝果-入场确认') or self._has_entry_dialog()
                            or not self.zero_checked or not self._input_active(False)):
                        return self.round_fail('开局大地图状态已改变，停止并保留现场')
                    self._opening_map_clicked = True
                    if self.ctx.controller.click(back):
                        return self.round_wait('关闭开局大地图', wait=1)
            return self.round_wait('等待大地图关闭', wait=1)
        if self.in_run_hud():
            return self._complete_entry()
        if self._opening_map_seen:
            return self.round_wait('等待进入局内', wait=.5)
        guide = self._gameplay_guide_state()
        if guide is not None:
            page, total = guide
            if page < 1 or total < 1 or page > total or total > 9:
                return self.round_fail(f'玩法引导页数无法核验（{page}/{total}），停止并保留现场')
            if self._entry_use_pad is not True or not self._input_active(True):
                return self.round_fail('玩法引导需要后台手柄操作，停止并保留现场')
            previous = (self._gameplay_guide_frame_time if self._gameplay_guide_frame_time is not None
                        else self._investment_frame_time if self._investment_frame_time is not None
                        else self._entry_frame_time)
            if not self._fresh_frame(previous):
                return self.round_wait('等待玩法引导新画面', wait=.25)
            if self._gameplay_guide_presses >= 10:
                return self.round_fail('玩法引导未关闭，停止并保留现场')
            self._gameplay_guide_frame_time = self.last_screenshot_time
            self._gameplay_guide_presses += 1
            if page < total:
                if self.ctx.controller.btn_press(pad_key(self.ctx, 'dpad_right'), press_time=.12):
                    return self.round_wait('翻页玩法引导', wait=.4)
                return self.round_retry('玩法引导翻页未送达，重新核对', wait=.5)
            if self.ctx.controller.btn_press(pad_key(self.ctx, 'b'), press_time=.12):
                return self.round_wait('关闭玩法引导', wait=.5)
            return self.round_retry('玩法引导关闭按键未送达，重新核对', wait=.5)
        if self.need_investment and self._investment_tutorial_visible():
            # 第四赛季首次进入高危投资页会先显示教学浮层，此时底部按钮尚未可用。
            # 每张新画面只按一次 A；教学结束后再从新的实战画面验证零金额与按钮。
            if self._entry_use_pad is not True or not self._input_active(True):
                return self.round_fail('投资引导状态或控制方式已改变，停止并保留现场')
            previous = (self._investment_frame_time if self._investment_frame_time is not None
                        else self._entry_frame_time)
            if not self._fresh_frame(previous):
                return self.round_wait('等待投资引导新画面', wait=.25)
            if self._investment_tutorial_steps >= 5:
                return self.round_fail('高危投资引导未结束，停止并保留现场')
            self._investment_frame_time = self.last_screenshot_time
            self._zero_investment_at = None
            self._investment_tutorial_steps += 1
            if self.ctx.controller.btn_press(pad_key(self.ctx, 'a'), press_time=.12):
                return self.round_wait('推进高危投资引导', wait=.4)
            return self.round_retry('投资引导按键未送达，重新核对', wait=.5)
        text = self._entry_warning_text(use_pad)
        if any(word in text for word in _RESOURCE_WORDS):
            return self.round_fail('入场提示涉及资源操作，停止并保留现场')
        if self.round_by_find_area(self.last_screenshot, '贝果-入场确认', '投资标题').is_success:
            if not self.need_investment:
                return self.round_fail('当前难度不应出现投资页，停止并保留现场')
            if any(word in text for word in _DIALOG_WORDS) or self._has('确认', '贝果-入场确认'):
                return self.round_fail('投资页存在其他确认提示，停止并保留现场')
            self._pending_warning = None
            return self._confirm_zero_investment()
        self._zero_investment_at = None
        if self._investment_frame_time is not None:
            # 暂时漏读投资标题不能回到备战补点，也不能接受新的确认弹窗。
            if self._has('确认', '贝果-入场确认'):
                return self.round_fail('投资后出现未知确认，停止并保留现场')
            return self.round_wait('等待核对投资或入场结果', wait=0.5)
        warning = entry_warning(text, self.target_recommended_value)
        if warning == '零装备价值' or '装备价值' in text or '推荐价值' in text:
            match = _parse_value_warning(text)
            recommended = self.target_recommended_value
            if self.support_only:
                if match != ('700', recommended) or self.difficulty != DIFFICULTY_NORMAL:
                    return self.round_fail('入场装备价值与助战物资不符，停止入场')
                warning = '助战物资低于推荐价值'
            elif self.loadout_preset is not None:
                value = self._loadout.applied_value if self._loadout_done and self._loadout else ''
                if (match != (value, recommended)
                        or not 0 < int(value) < int(recommended)):
                    return self.round_fail('入场装备价值与预设或推荐价值不符，停止并保留现场')
                warning = '预设低于推荐价值'
            elif self.carry_card:
                if match is None or match[1] != recommended or int(match[0]) >= int(recommended):
                    return self.round_fail('入场推荐价值与目标难度不符，停止并保留现场')
                warning = '门禁卡低于推荐价值'
            elif match != ('0', recommended):
                return self.round_fail(f'未核对{self.difficulty}零战备价值，停止并保留现场')
            else:
                warning = '零装备价值'
        elif warning is not None and not _DEPLOY_WARNING.fullmatch(text):
            if (use_pad and self._pending_warning is not None
                    and self.operation_usage_time - self._warning_started_at < _ENTRY_DIALOG_TRANSITION_SECONDS):
                # 拒绝在这帧操作。后续仍须核对完整问句、焦点和截图时间。
                if self._fresh_frame(self._entry_frame_time):
                    self._entry_frame_time = self.last_screenshot_time
                return self.round_wait('等待出战提示切换完成', wait=.25)
            return self.round_fail('未核对完整出战提示，停止并保留现场')
        if self.support_only and warning in ('未装备武备', '未穿戴队伍装备', '代理人队伍未满编'):
            return self.round_fail(f'出战提示「{warning}」与助战物资不符，停止入场')
        if self.loadout_preset is not None and warning in ('未装备武备', '未穿戴队伍装备', '未装备抗蚀器'):
            # 前三格为代理人武备，队伍装备提示只涉及第 4、5 格，不含背包。
            states = self._preset_slot_states
            if warning == '未装备抗蚀器':
                relevant = states[4:5]
                mismatch = not relevant or relevant[0] is not False
            else:
                relevant = states[:3] if warning == '未装备武备' else states[3:5]
                mismatch = all(relevant)
            if not self._loadout_done or len(states) != len(LOADOUT_CENTERS) or mismatch:
                self.zero_checked = False
                return self.round_fail(f'出战提示「{warning}」与预设核对结果不符，已停止入场')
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
            # 动画可能吃掉首次确认。补按和处理下一个提示都先等上次输入后的新画面。
            if self._entry_frame_time is not None and not self._fresh_frame(self._entry_frame_time):
                return self.round_wait('等待入场提示新画面', wait=0.25)
            if self._has_entry_dialog(allow_confirm=True):
                return self.round_fail('入场提示含其他操作，停止并保留现场')
            if not self._input_active(use_pad) or not self.zero_checked:
                return self.round_fail('入场暂停后需重新核对选图与携带，请从入口重新运行')
            if dry_run.checkpoint(self, '贝果-确认入场提示'):
                return self.round_fail('调试演练停止')
            if use_pad:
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
                self._entry_frame_time = self.last_screenshot_time
                return self.round_wait(warning, wait=0.25)
            return result
        if self._has('确认', '贝果-入场确认'):
            return self.round_fail('未知入场确认，停止并保留现场')
        if self._pending_warning is not None:
            # 慢机下一个弹窗可能出现得晚，只等待，由节点超时兜底。
            # 无投资弹窗时，若已确认过提示且等待超过1秒，弹窗已关闭，直接转入等待加载
            if (not self.need_investment
                    and self.operation_usage_time - self._warning_started_at >= _ENTRY_DIALOG_TRANSITION_SECONDS):
                self._pending_warning = None
                return self.round_wait('等待贝果加载完成', wait=1)
            return self.round_wait('等待入场提示切换', wait=0.25)
        if (not use_pad and not self.confirmed_warnings and not self._entry_reclicked
                and self.operation_usage_time - self._entry_clicked_at >= _ENTRY_RECLICK_SECONDS
                and self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success):
            # 「前往空洞」点击后一直没有弹窗、仍停在备战页时，补点一次；之后只等待。
            if self._entry_frame_time is not None and not self._fresh_frame(self._entry_frame_time):
                return self.round_wait('等待备战新画面', wait=0.5)
            result = self._request_entry(use_pad, text)
            if not result.is_success:
                return result
            self._entry_reclicked = True
            self._entry_frame_time = self.last_screenshot_time
            return self.round_wait('补点前往空洞', wait=1)
        return self.round_wait('等待贝果加载完成', wait=1)

    def _complete_entry(self) -> OperationRoundResult:
        """局内 HUD 和结算页都要核对入场资格，不能把投资页当作加载结果。"""
        if not self.zero_checked or not self._input_active(self._entry_use_pad):
            return self.round_fail('入场核对中断，请重新核对选图与携带')
        if self.need_investment and (not self.investment_confirmed or self._investment_frame_time is None):
            return self.round_fail(f'未核对{self.difficulty}零投资，停止并保留现场')
        previous = self._opening_map_frame_time or self._investment_frame_time or self._entry_frame_time
        if previous is not None and not self._fresh_frame(previous):
            return self.round_wait('等待局内新画面', wait=.5)
        return self.round_success(f'已进入{self.map_name}{self.difficulty}')

    def _has_entry_dialog(self, *, allow_confirm: bool = False) -> bool:
        """中央按钮行避开备战页脚。已核对问句后也只允许一组普通取消和确认。"""
        from src.navigation.common import ocr_rows
        rows = ocr_rows(self, self.last_screenshot, _ENTRY_DIALOG_BUTTONS)
        words = [re.sub(r'\s', '', str(row.data)) for row in rows]
        if allow_confirm:
            for button in ('取消', '确认'):
                if button in words:
                    words.remove(button)
        text = ''.join(words)
        return any(word in text for word in _DIALOG_WORDS + _RESOURCE_ACTIONS)

    def _investment_tutorial_visible(self) -> bool:
        from src.navigation.bagel import investment_tutorial_visible
        return investment_tutorial_visible(self, self.last_screenshot)

    def _gameplay_guide_state(self) -> tuple[int, int] | None:
        from src.navigation.bagel import gameplay_guide_state
        return gameplay_guide_state(self, self.last_screenshot)

    def _confirm_zero_investment(self) -> OperationRoundResult:
        """只接受两次独立读到的零金额。滑块位置不代表实际扣费数值。"""
        from src.navigation.bagel import investment_controls

        if self.investment_confirmed:
            if self.operation_usage_time - self._investment_clicked_at >= _ENTRY_DIALOG_TIMEOUT_SECONDS:
                return self.round_fail('零投资入场未生效，停止并保留现场')
            return self.round_wait('等待零投资入场', wait=0.5)
        stamp = self.last_screenshot_time
        previous = self._investment_frame_time if self._investment_frame_time is not None else self._entry_frame_time
        if not self._fresh_frame(previous):
            self._zero_investment_at = None
            return self.round_wait('等待投资页新画面', wait=0.5)
        self._investment_frame_time = stamp
        if self._has_entry_dialog():
            return self.round_fail('投资页存在其他确认提示，停止并保留现场')
        controls = investment_controls(self, self.last_screenshot)
        if controls is None:
            self._zero_investment_at = None
            return self.round_retry('未核验投资金额、MIN 和前往空洞，未操作', wait=.5)
        amount = read_coin_value(self.ctx, self.last_screenshot, '贝果-入场确认', '投资金额')
        if not self._input_active(self._entry_use_pad) or not self.zero_checked:
            return self.round_fail('入场暂停后需重新核对选图与携带，请从入口重新运行')
        if amount != '0':
            self._zero_investment_at = None
            if self.investment_retries >= 3:
                return self.round_fail('无法确认零投资，停止并保留现场')
            self.investment_retries += 1
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?[KM]|[0-9]+', amount) or not re.search('[1-9]', amount):
                return self.round_retry('投资金额识别不明，重新核对', wait=1)
            if self.ctx.controller.click(controls['投资最小值']):
                return self.round_wait('已点击 MIN，等待重新核对投资金额', wait=1)
            return self.round_retry('MIN 点击未送达', wait=1)
        if self._zero_investment_at is None or stamp - self._zero_investment_at > 3:
            self._zero_investment_at = stamp
            return self.round_wait('等待复核零投资', wait=0.6)
        if stamp - self._zero_investment_at < 0.5:
            return self.round_wait('等待复核零投资', wait=0.5)
        if dry_run.checkpoint(self, '贝果-零投资入场'):
            return self.round_fail('调试演练停止')
        self._zero_investment_at = None
        # 投资页右下「前往空洞」在后台手柄页脚是菜单键（≡）；窗口消息点击此页不生效。
        if self._entry_use_pad is True:
            sent = self.ctx.controller.btn_press(pad_key(self.ctx, 'start'), press_time=.12)
        else:
            sent = self.ctx.controller.click(controls['零投资前往空洞'])
        if sent:
            self.investment_confirmed = True
            self._investment_clicked_at = self.operation_usage_time
            return self.round_wait('等待零投资入场', wait=1)
        return self.round_retry('零投资入场输入未送达', wait=1)

    def _entry_warning_text(self, use_pad: bool) -> str:
        text = re.sub(r'\s', '', read_entry_warning_text(self.ctx, self.last_screenshot))
        # 选图后的首张提示实帧会把「装备」读成「裝备」，仍要求整句与已知提示吻合。
        text = text.replace('裝', '装').replace('備', '备')
        if not use_pad or '修复' not in text:
            return text
        from src.navigation.bagel import without_prepare_shelf
        from src.navigation.common import ocr_rows
        area = self.ctx.screen_loader.get_area('贝果-入场确认', '提示')
        rows = ocr_rows(self, self.last_screenshot, area.pc_rect, crop_first=True, color_range=area.color_range)
        return without_prepare_shelf(self, self.last_screenshot, rows, text)

    def _request_entry(self, use_pad: bool, text: str | None = None) -> OperationRoundResult:
        if self.loadout_preset is not None:
            result = self._verify_preset_frame()
            if not result.is_success:
                if result.is_fail:
                    self.zero_checked = False
                return result
        # 弹窗下的备战按钮和金额仍可能可读。首次请求时任何已有提示都不属于本次请求，
        # 补点时也要拦下只读到「取消」或按钮偏离常规确认区域的弹窗。
        if text is None:
            if self._has('确认', '贝果-入场确认') or self._has('投资标题', '贝果-入场确认'):
                return self.round_fail('入场前已有确认提示或投资页，停止并保留现场')
            text = self._entry_warning_text(use_pad)
        if any(word in text for word in _RESOURCE_WORDS):
            return self.round_fail('入场提示涉及资源操作，停止并保留现场')
        if (any(word in text for word in _DIALOG_WORDS) or entry_warning(text, self.target_recommended_value) is not None
                or self._has_entry_dialog()):
            return self.round_fail('入场前已有确认提示，停止并保留现场')
        if self.loadout_preset is None:
            # 核对节点与出发之间可能换装。补点也只复核，不能再进入卸装或挑选流程。
            if not self._fresh_frame(self._entry_frame_time):
                return self.round_wait('等待备战新画面', wait=0.25)
            self._entry_frame_time = self.last_screenshot_time
            values, states = self._read_carry(use_pad)
            if not complete_containers(values) or None in states:
                return self.round_retry('出发前携带识别不完整，重新核对', wait=0.5)
            if self.support_only:
                changed = not self._support_verified(use_pad, values, states)
            elif self.carry_card:
                changed = self._card_loadout_problem(values, states) is not None
            else:
                changed = any(states) or not zero_containers(values)
            if changed:
                self.zero_checked = False
                return self.round_fail('出发前携带已变化，请重新核对')
        if not self._input_active(use_pad) or not self.zero_checked:
            return self.round_fail('入场核对中断，请重新核对选图与携带')
        if use_pad:
            from src.navigation.bagel import start_from_prepare
            if dry_run.checkpoint(self, '贝果-确认入场'):
                return self.round_fail('调试演练停止')
            return start_from_prepare(self, self.last_screenshot)
        from src.navigation.bagel import prepare_recommended_value
        value = prepare_recommended_value(self, self.last_screenshot)
        if value is None or not self._has('预设组合', '贝果-备战'):
            return self.round_retry('未核验备战页和推荐价值，未操作', wait=0.5)
        if value != self.target_recommended_value:
            return self.round_fail(f'备战推荐价值 {value} 与{self.difficulty}的 {self.target_recommended_value} 不符，停止入场')
        if not self._input_active(False) or not self.zero_checked:
            return self.round_fail('入场核对中断，请重新核对选图与携带')
        if dry_run.checkpoint(self, '贝果-确认入场'):
            return self.round_fail('调试演练停止')
        return self.round_by_find_and_click_area(self.last_screenshot, '贝果-备战', '前往空洞', pre_delay=0)
