# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/auto_battle/auto_battle_context.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import threading
import time
from functools import wraps
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike
from src.desktop.preview_matches import match_session, record_match
from src.diagnostics.recorder import record_battle_start, record_event

from onedragon.base.conditional_operation.state_recorder import StateRecord
from onedragon.base.controller.input_guard import execution_input_allowed, execution_action
from onedragon.base.debug.debug_trace_bus import TimelineTraceItem
from onedragon.base.matcher.match_result import MatchResult
from onedragon.base.screen import screen_utils
from onedragon.base.screen.screen_area import ScreenArea
from onedragon.base.screen.screen_utils import FindAreaResultEnum
from onedragon.utils import cal_utils, cv2_utils, str_utils, thread_utils
from onedragon.utils.log_utils import log
from zzz_od.auto_battle.atomic_op.atomic_op_factory import AtomicOpFactory
from zzz_od.auto_battle.auto_battle_agent_context import AutoBattleAgentContext
from zzz_od.auto_battle.auto_battle_custom_context import AutoBattleCustomContext
from zzz_od.auto_battle.auto_battle_dodge_context import AutoBattleDodgeContext
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.auto_battle.auto_battle_state import BattleStateEnum
from zzz_od.auto_battle.auto_battle_state_record_service import (
    AutoBattleStateRecordService,
)
from zzz_od.auto_battle.auto_battle_target_context import AutoBattleTargetContext
from zzz_od.auto_battle.battle_presence import both_teammates_defeated
from zzz_od.auto_battle.portrait_search import PortraitSearch
from zzz_od.game_data.agent import Agent, AgentEnum

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


_battle_state_check_executor = ThreadPoolExecutor(thread_name_prefix='od_battle_state_check', max_workers=8)
_battle_warning_executor = ThreadPoolExecutor(thread_name_prefix='od_battle_warning', max_workers=2)
_TEAM_STATE_GROUPS = frozenset({'前台', '后台'} | {agent.value.agent_name for agent in AgentEnum})


class BattleActionCounts:
    """仅记录战斗方法的名字和次数，调用方在每轮战斗更换此对象。"""

    def __init__(self, index=0):
        self.index = index
        self._lock = threading.Lock()
        self._sent = {}
        self._skipped = {}

    def add(self, action, sent):
        totals = self._sent if sent else self._skipped
        with self._lock:
            totals[action] = totals.get(action, 0) + 1

    def snapshot(self):
        with self._lock:
            return dict(index=self.index, sent=self._sent.copy(), skipped=self._skipped.copy())


def guarded_battle_action(method):
    """Blocked input must not publish an action or predict a character switch."""
    rotates_team = method.__name__ in ('switch_next', 'switch_prev', 'switch_by_name', 'quick_assist')

    @wraps(method)
    def guarded(self, *args, **kwargs):
        release = kwargs.get('release', args[2] if len(args) >= 3 else False)
        release_only = release and not kwargs.get('press', args[0] if args else False)
        counts = getattr(self, 'action_counts', None) if not release_only else None
        if rotates_team and self.reserves_defeated and not release_only:
            if counts is not None:
                counts.add(method.__name__, False)
            record_event('battle_action_blocked', action=method.__name__, reason='后场角色均已阵亡')
            return False
        guard = getattr(self.ctx.controller, 'battle_input_guard', None)
        action_guard = getattr(self.ctx.controller, 'battle_action_guard', None)
        if not release and (not execution_input_allowed() or (guard is not None and not guard())
                            or (action_guard is not None and not action_guard(method.__name__))):
            if counts is not None:
                counts.add(method.__name__, False)
            record_event('battle_action_blocked', action=method.__name__)
            return False
        token = execution_action.set(method.__name__)
        try:
            result = method(self, *args, **kwargs)
            if counts is not None:
                counts.add(method.__name__, result is not False)
            return result
        finally:
            execution_action.reset(token)
    return guarded


class AutoBattleContext:

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx
        self.agent_context: AutoBattleAgentContext = AutoBattleAgentContext(self.ctx)
        self.dodge_context: AutoBattleDodgeContext = AutoBattleDodgeContext(self.ctx)
        self.custom_context: AutoBattleCustomContext = AutoBattleCustomContext(self.ctx)
        self.target_context: AutoBattleTargetContext = AutoBattleTargetContext(self.ctx)
        self.atomic_op_factory: AtomicOpFactory = AtomicOpFactory(self)
        self.state_record_service: AutoBattleStateRecordService = AutoBattleStateRecordService()

        self.auto_op: AutoBattleOperator | None = None
        self._op_cache: dict[str, AutoBattleOperator] = {}  # 缓存自动战斗配置
        from src.runtime.recognition_queue import SingleFlightChecks
        self.recognition_checks = SingleFlightChecks()
        self._blocked_buttons: set[str] = set()
        self.action_counts = BattleActionCounts()
        self._reset_reserves()

        # 识别区域
        self._check_distance_area: ScreenArea | None = None

        # 识别锁 保证每种类型只有1实例在进行识别
        self._check_chain_lock = threading.Lock()
        self._chain_since: float | None = None
        self._chain_last_seen = 0.0
        self._chain_choice: tuple[int, float] | None = None
        self._chain_retried = False
        self._check_quick_lock = threading.Lock()
        self._check_switch_backup_lock = threading.Lock()
        self._check_end_lock = threading.Lock()
        self._check_distance_lock = threading.Lock()

        # 识别间隔
        self._check_chain_interval: float | list[float] = 0
        self._check_quick_interval: float | list[float] = 0
        self._check_switch_backup_interval: float | list[float] = 1
        self._check_end_interval: float | list[float] = 5
        self._check_distance_interval: float | list[float] = 5

        # 上一次识别的时间
        self._last_check_chain_time: float = 0
        self._last_check_quick_time: float = 0
        self._last_check_switch_backup_time: float = 0
        self._last_check_end_time: float = 0
        self._last_check_distance_time: float = 0
        self._last_chain_front_correction_time: float = 0  # 上一次连携前台角色修正的时间

        # 识别结果
        self.last_check_in_battle: bool = False  # 是否在战斗画面
        self.last_battle_frame_time: float | None = None
        self.last_check_end_result: str | None = None  # 最后一次识别的结束结果
        self.last_check_distance: float = -1  # 最后一次识别的距离
        self.without_distance_times: int = 0  # 没有显示距离的次数
        self.with_distance_times: int = 0  # 有显示距离的次数

        # 自动释放终结技开关
        self.auto_ultimate_enabled: bool = True  # 是否在终结技可用时自动释放
        self.directional_ultimate = None
        # Shared by resident assistants and scripted dungeon battles.
        self.realtime_dodge_enabled_provider = None

    def init_auto_op(
        self,
        op_name: str,
        sub_dir: str = 'auto_battle'
    ) -> None:
        """
        加载自动战斗指令

        Args:
            sub_dir: 子文件夹
            op_name: 模板名称
        """
        # 先在局部变量初始化，避免中途失败时把未就绪对象留在 self.auto_op 或漏掉旧操作器清理。
        previous = self.auto_op
        self.auto_op = None

        key = f'{sub_dir}-{op_name}'
        # 只有是从合并文件读取 才使用缓存
        read_from_merged = self.ctx.battle_assistant_config.use_merged_file
        new_op: AutoBattleOperator | None = None
        try:
            if read_from_merged and key in self._op_cache:
                new_op = self._op_cache[key]
            else:
                candidate = AutoBattleOperator(
                    ctx=self,
                    sub_dir=sub_dir,
                    template_name=op_name,
                    read_from_merged=read_from_merged,
                )
                try:
                    success, msg = candidate.init_before_running()
                except Exception:
                    candidate.dispose()
                    raise
                if not success:
                    candidate.dispose()
                    raise Exception(msg)
                new_op = candidate
        except Exception:
            if previous is not None:
                if any(previous is cached for cached in self._op_cache.values()):
                    previous.stop_running()
                else:
                    previous.dispose()
            raise

        self.auto_op = new_op
        if previous is not None and previous is not self.auto_op:
            # 换成别的操作器：先停掉旧的，未进入缓存的旧操作器还要销毁，
            # 否则它会留在状态记录服务里继续接收状态并抢占共享执行线程。
            if any(previous is cached for cached in self._op_cache.values()):
                previous.stop_running()
            else:
                previous.dispose()

        if read_from_merged and key not in self._op_cache:
            self._op_cache[key] = self.auto_op

        # 识别间隔
        self._check_chain_interval = self.auto_op.check_chain_interval
        self._check_quick_interval = self.auto_op.check_quick_interval
        self._check_switch_backup_interval = 1
        self._check_end_interval = self.auto_op.check_end_interval
        self._check_distance_interval = 5

        # 初始化其它相关内容
        self.agent_context.init_auto_op(auto_op=self.auto_op)
        self.dodge_context.init_auto_op(auto_op=self.auto_op)
        self.target_context.init_auto_op(auto_op=self.auto_op)

    def start_auto_battle(self, auto_ultimate_enabled: bool = True) -> None:
        """
        开始自动战斗
        """
        if self.auto_op is not None:
            # 清空之前检测到的状态
            record_battle_start('start_auto_battle', self)
            self.auto_ultimate_enabled = auto_ultimate_enabled

            self.init_battle_context()
            self.clear_all_states()
            self.start_context_async()
            self.auto_op.start_running_async()

    def resume_auto_battle(self) -> None:
        """
        恢复自动战斗
        """
        if self.auto_op is not None:
            # 清空之前检测到的状态
            record_battle_start('resume_auto_battle', self)

            self.clear_all_states()
            self.start_context_async()
            self.auto_op.start_running_async()

    def clear_all_states(self, *, preserve_team: bool = False) -> None:
        """
        清空所有之前检测到的状态
        """
        self._blocked_buttons.clear()
        if not preserve_team:
            self._reset_reserves()
        # 获取当前策略实际使用的状态ID，而不是所有可能的状态
        if self.auto_op is None:
            return
        usage_states = self.auto_op.usage_states

        # 遍历所有当前策略使用的状态，并将其重置为初始状态
        log.info(f"正在清空 {len(usage_states)} 个状态...")
        now = time.time()
        for state_id in usage_states:
            recorder = self.state_record_service.get_state_recorder(state_id)
            if recorder is not None:
                # 常驻助手在每个预警前重置动作。保留本轮已确认的角色，供强攻/击破选位。
                if (preserve_team and self.auto_op.event_only and state_id.partition('-')[0] in _TEAM_STATE_GROUPS
                        and 0 <= now - recorder.last_record_time <= .5):
                    continue
                recorder.reset_to_initial()
        log.info("所有状态已重置为初始值。")

    def stop_auto_battle(self) -> None:
        """
        停止自动战斗
        Returns:
            None
        """
        record_event('battle_stop')
        if self.auto_op is not None:
            self.auto_op.stop_running()
        self.stop_context()

    def init_battle_context(
            self,
    ) -> None:
        """
        初始化自动战斗上下文 在进入一个新的战斗时调用
        """
        self.agent_context.init_battle_agent_context()
        self.action_counts = BattleActionCounts(self.action_counts.index + 1)
        self._reset_reserves()
        self.dodge_context.init_battle_dodge_context()
        self._chain_since = None
        self._chain_choice = None

        # 上一次识别的时间
        self._last_check_chain_time: float = 0
        self._last_check_quick_time: float = 0
        self._last_check_switch_backup_time: float = 0
        self._last_check_end_time: float = 0
        self._last_check_distance_time: float = 0
        self._last_chain_front_correction_time: float = 0  # 上一次连携前台角色修正的时间

        # 识别结果
        self.last_check_end_result: str | None = None  # 识别战斗结束的结果
        self.without_distance_times: int = 0  # 没有显示距离的次数
        self.with_distance_times: int = 0  # 有显示距离的次数
        self.last_check_distance = -1

    def init_screen_area(self) -> None:
        """
        初始化识别区域 不要每次用的时候再读取
        """
        self._check_distance_area = self.ctx.screen_loader.get_area('战斗画面', '距离显示区域')

        self.area_btn_normal: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-普通攻击')
        self.area_btn_special: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-特殊攻击')
        self.area_btn_ultimate: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-终结技')
        self.area_btn_switch: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换角色')
        self.area_btn_switch_backup_mark: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换后援标记')
        self.area_btn_switch_backup_gray: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换后援灰度区域')

        self.area_chain_1: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '连携技-1')
        self.area_chain_2: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '连携技-2')

        self.agent_context.init_screen_area()

    def after_app_shutdown(self) -> None:
        """
        App关闭后进行的操作 关闭一切可能资源操作
        """
        self.stop_auto_battle()
        _battle_warning_executor.shutdown(wait=False, cancel_futures=True)
        _battle_state_check_executor.shutdown(wait=False, cancel_futures=True)

        self.agent_context.after_app_shutdown()
        self.dodge_context.after_app_shutdown()
        self.target_context.after_app_shutdown()

    @guarded_battle_action
    def dodge(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_DODGE.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_DODGE.value + '-松开'
        else:
            e = BattleStateEnum.BTN_DODGE.value

        if self.ctx.controller.dodge(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        if not release:
            # A reaction flag is consumed by its first actual dodge. Keeping
            # it for one second caused repeated dodges from a single warning.
            self.state_record_service.update_state(StateRecord('自定义-红光闪避', is_clear=True))
        self._emit_debug_action(e)

    @guarded_battle_action
    def switch_next(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value
            update_agent = True

        # 切换角色前先松开所有按键，避免按键冲突（系统只能同时按下3个按键）
        if update_agent and not release:
            self._release_keys()

        start_time = time.time()
        if self.ctx.controller.switch_next(press=press, press_time=press_time, release=release) is False:
            return False

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            agent_records = self.agent_context.switch_next_agent(start_time, False, check_agent=True)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    @guarded_battle_action
    def switch_prev(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_SWITCH_PREV.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_SWITCH_PREV.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_PREV.value
            update_agent = True

        # 切换角色前先松开所有按键，避免按键冲突（系统只能同时按下3个按键）
        if update_agent and not release:
            self._release_keys()

        start_time = time.time()
        if self.ctx.controller.switch_prev(press=press, press_time=press_time, release=release) is False:
            return False

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            agent_records = self.agent_context.switch_prev_agent(start_time, False, check_agent=True)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    @guarded_battle_action
    def switch_backup(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value

        if self.ctx.controller.switch_backup(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    @guarded_battle_action
    def normal_attack(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value

        if self.ctx.controller.normal_attack(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    @guarded_battle_action
    def special_attack(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value

        if self.ctx.controller.special_attack(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    @guarded_battle_action
    def ultimate(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if not release and not self.auto_ultimate_enabled:
            return False
        if press:
            e = BattleStateEnum.BTN_ULTIMATE.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_ULTIMATE.value + '-松开'
        else:
            e = BattleStateEnum.BTN_ULTIMATE.value

        if self.ctx.controller.ultimate(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    @guarded_battle_action
    def chain_left(self, press: bool = False, press_time: float | None = None, release: bool = False,
                   *, retry: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value
            update_agent = True

        start_time = time.time()
        if self.ctx.controller.chain_left(press=press, press_time=press_time, release=release) is False:
            return False

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent and not retry:
            self._chain_choice = (0, finish_time)
            # 切换角色的状态时间应该是按键开始时间
            # 使用正确的连携技逻辑，而不是简单的切换到上一个角色
            agent_records = self.agent_context.chain_left(start_time, False)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    @guarded_battle_action
    def chain_right(self, press: bool = False, press_time: float | None = None, release: bool = False,
                    *, retry: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value
            update_agent = True

        start_time = time.time()
        if self.ctx.controller.chain_right(press=press, press_time=press_time, release=release) is False:
            return False

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent and not retry:
            self._chain_choice = (1, finish_time)
            # 切换角色的状态时间应该是按键开始时间
            # 使用正确的连携技逻辑，而不是简单的切换到下一个角色
            agent_records = self.agent_context.chain_right(start_time, False)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    def _emit_debug_action(self, action_name: str) -> None:
        record_event('battle_action', action=action_name)
        bus = self.ctx.debug_trace_bus
        if not bus.enabled:
            return
        bus.add_timeline(
            TimelineTraceItem(
                category="action",
                title="auto_battle",
                detail=str(action_name),
                level="INFO",
            )
        )

    @guarded_battle_action
    def move_w(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_W.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_W.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_W.value

        if self.ctx.controller.move_w(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    @guarded_battle_action
    def move_s(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_S.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_S.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_S.value

        if self.ctx.controller.move_s(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    @guarded_battle_action
    def move_a(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_A.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_A.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_A.value

        if self.ctx.controller.move_a(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    @guarded_battle_action
    def move_d(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_D.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_D.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_D.value

        if self.ctx.controller.move_d(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    @guarded_battle_action
    def lock(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_LOCK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_LOCK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_LOCK.value

        if self.ctx.controller.lock(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    @guarded_battle_action
    def chain_cancel(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value

        if self.ctx.controller.chain_cancel(press=press, press_time=press_time, release=release) is False:
            return False
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def _send_switch(self, position: int) -> bool:
        switch = self.ctx.controller.switch_next if position == 2 else self.ctx.controller.switch_prev
        return switch() is not False

    def _publish_switch(self, pos: int, state_records: list[StateRecord]) -> bool:
        if pos not in (2, 3):
            return False
        button = BattleStateEnum.BTN_SWITCH_NEXT if pos == 2 else BattleStateEnum.BTN_SWITCH_PREV
        state_records.append(StateRecord(button.value, time.time()))
        self.state_record_service.batch_update_states(state_records)
        return True

    @guarded_battle_action
    def quick_assist(self):
        return self._publish_switch(*self.agent_context.switch_quick_assist(
            time.time(), update_state=False, send=self._send_switch))

    @guarded_battle_action
    def switch_by_name(self, agent_name: str) -> bool:
        return self._publish_switch(*self.agent_context.switch_by_agent_name(
            agent_name, update_time=time.time(), update_state=False, send=self._send_switch))

    def _reset_reserves(self):
        self.reserves_defeated = False
        self._defeat_seen_at = None

    def _check_reserves(self, screen, screenshot_time):
        if not both_teammates_defeated(screen):
            self._reset_reserves()
            return
        prior = self._defeat_seen_at
        if prior is not None and screenshot_time <= prior:
            return
        self.reserves_defeated = prior is not None and screenshot_time - prior <= .5
        self._defeat_seen_at = screenshot_time

    def check_battle_state(
        self,
        screen: MatLike,
        screenshot_time: float,
        check_battle_end_normal_result: bool = False,
        check_battle_end_hollow_result: bool = False,
        check_battle_end_defense_result: bool = False,
        check_distance: bool = False,
        sync: bool = False,
        passive: bool = False,
        attack_hud_visible: bool | None = None,
        chain_ui_visible: bool | None = None,
        hud_screen: MatLike | None = None,
        blocked_buttons: tuple[bool, bool] | None = None,
        frame_paced_warnings: bool = False,
        check_detail: bool = True,
    ) -> bool:
        """
        识别战斗状态的总入口
        :return: 当前是否在战斗画面
        """
        if hud_screen is None:
            hud_screen = screen
        normal_attack = (self.is_normal_attack_btn_available(hud_screen) if attack_hud_visible is None
                         else attack_hud_visible)
        if passive or self.auto_op is None:
            blocked_buttons = (False, False)
        elif blocked_buttons is None:
            blocked_buttons = self.match_boss_blocked_buttons(hud_screen, screenshot_time)
        self._update_blocked_button_states(blocked_buttons, screenshot_time)
        in_battle = normal_attack or blocked_buttons[0]
        self._check_reserves(hud_screen if in_battle else None, screenshot_time)
        self.last_check_in_battle = in_battle
        self.last_battle_frame_time = screenshot_time
        if in_battle or passive:
            self._chain_since = None
        pending = self.directional_ultimate
        if pending is not None:
            geometry = getattr(self.ctx.controller, 'frame_geometry', None)
            pending.observe(screen, screenshot_time, normal_attack,
                            geometry['source'] if geometry else (1920, 1080))
        # Dedicated role handlers must skip the entire ultimate branch when
        # disabled, including its animation wait and attempt cooldown.
        self.state_record_service.update_state(StateRecord(
            '自定义-自动终结技启用', screenshot_time,
            is_clear=not (normal_attack and self.auto_ultimate_enabled)))
        record_event('battle_state', captured_at=screenshot_time, attack_hud_visible=normal_attack,
                     passive=passive, operator_running=bool(getattr(self.auto_op, 'is_running', False)))
        if normal_attack:
            self.state_record_service.update_state(
                StateRecord(BattleStateEnum.STATUS_NORMAL_ATTACK_READY.value, screenshot_time))
        else:
            # 离开战斗(普攻按钮消失):立即清状态,不依赖默认时间窗口在战后自然失效,
            # 避免战后残留的"按键可用"让 速切模板-通用 兜底继续发普攻(#2157)
            self.state_record_service.batch_update_states([
                StateRecord(state.value, is_clear=True) for state in (
                    BattleStateEnum.STATUS_NORMAL_ATTACK_READY, BattleStateEnum.STATUS_SPECIAL_READY,
                    BattleStateEnum.STATUS_ULTIMATE_READY, BattleStateEnum.STATUS_QUICK_ASSIST_READY,
                    BattleStateEnum.STATUS_SWITCH_BACKUP_READY)])

        future_list: list[Future] = []

        def submit_check(name, executor, function, *args):
            future = self.recognition_checks.submit(name, executor, function, *args, sync=sync)
            if future is not None:
                future_list.append(future)
            return future

        # 统一提交检测任务
        if in_battle:
            warning_executor = _battle_warning_executor if frame_paced_warnings else _battle_state_check_executor
            frame_pacing = (True,) if frame_paced_warnings else ()
            audio_future = submit_check('audio', warning_executor, self.dodge_context.check_dodge_audio,
                                        screenshot_time, *frame_pacing)
            # Separate workers let visual warnings and audio share a frame without
            # waiting in the queue behind role templates or target OCR.
            submit_check('flash', warning_executor, self.dodge_context.check_dodge_flash,
                         screen, screenshot_time, audio_future, *frame_pacing)

            if check_detail:
                # 闪避助手也需要角色、切人冷却和格挡状态。
                submit_check('agent', _battle_state_check_executor, self.agent_context.check_agent_related,
                             hud_screen, screenshot_time)
                if not passive:
                    submit_check('target', _battle_state_check_executor, self.target_context.run_all_checks,
                                 hud_screen, screenshot_time)

            if not passive:
                # 快速支援
                submit_check('quick_assist', _battle_state_check_executor, self.check_quick_assist, hud_screen, screenshot_time)
                submit_check('switch_backup', _battle_state_check_executor, self.check_switch_backup, hud_screen, screenshot_time)
            # 距离
            if check_distance:
                submit_check('distance', _battle_state_check_executor, self._check_distance_with_lock, screen, screenshot_time)
        else:
            # 连携
            # Only the resident assistant confirms both timer and portrait
            # every frame. Keep the slower dungeon polling path independent.
            confirmed_slots = chain_ui_visible is not None
            if chain_ui_visible is None:
                from zzz_od.auto_battle.battle_presence import has_chain_timer
                chain_ui_visible = has_chain_timer(screen)
            if not chain_ui_visible:
                self._chain_since = None
            elif not passive and (not confirmed_slots or self._chain_ready(screen, screenshot_time)):
                submit_check('chain', _battle_state_check_executor, self.check_chain_attack, screen, screenshot_time)

            # 战斗结束
            check_battle_end = check_battle_end_normal_result or check_battle_end_hollow_result or check_battle_end_defense_result
            if check_battle_end:
                submit_check('battle_end', _battle_state_check_executor,
                    self._check_battle_end,
                    screen, screenshot_time,
                    check_battle_end_normal_result, check_battle_end_hollow_result, check_battle_end_defense_result
                )

        # 统一处理结果
        for future in future_list:
            future.add_done_callback(thread_utils.handle_future_result)

        if sync:
            for future in future_list:
                future.result()

        return in_battle

    def _chain_ready(self, screen: MatLike, screenshot_time: float) -> bool:
        """Let the template choose, then watch for an ignored selection."""
        if self._chain_since is None or screenshot_time - self._chain_last_seen > .35:
            self._chain_since = screenshot_time
            self._chain_choice = None
            self._chain_retried = False
        self._chain_last_seen = screenshot_time
        if self._chain_choice is None:
            return True

        # An ignored tap leaves the same selectable slot and timer on screen.
        # Repeat the mapped button once without predicting a second switch.
        side, pressed_at = self._chain_choice
        if (not self._chain_retried and .4 <= screenshot_time - pressed_at <= .85
                and screenshot_time - self._chain_since < 1.85):
            from zzz_od.auto_battle.battle_presence import has_chain_portrait_slot, has_chain_timer
            area = self.area_chain_1 if side == 0 else self.area_chain_2
            if has_chain_timer(screen) and has_chain_portrait_slot(cv2_utils.crop_image_only(screen, area.rect)):
                self._chain_retried = True
                select = self.chain_left if side == 0 else self.chain_right
                select(retry=True)
                record_event('chain_retry', side=side, captured_at=screenshot_time)
        return False

    def check_chain_attack(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别连携技
        """
        if not self._check_chain_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_chain_time < cal_utils.random_in_range(self._check_chain_interval):
                # 还没有达到识别间隔
                return
            self._last_check_chain_time = screenshot_time

            self._check_chain_attack_in_parallel(screen, screenshot_time)
        except Exception:
            log.error('识别连携技出错', exc_info=True)
        finally:
            self._check_chain_lock.release()

    def _check_chain_attack_in_parallel(self, screen: MatLike, screenshot_time: float):
        """
        并行识别连携技角色
        """
        from zzz_od.auto_battle.battle_presence import has_chain_portrait_slot

        if not self._check_chain_bar(screen, screenshot_time):
            self.state_record_service.batch_update_states([
                StateRecord(f'连携技-{slot}-不可用', screenshot_time) for slot in (1, 2)
            ] + [StateRecord(BattleStateEnum.STATUS_CHAIN_READY.value, is_clear=True),
                 StateRecord('连携技-准备', is_clear=True)])
            return
        c1 = cv2_utils.crop_image_only(screen, self.area_chain_1.rect)
        c2 = cv2_utils.crop_image_only(screen, self.area_chain_2.rect)

        possible_agents = self.agent_context.get_possible_agent_list()

        # 连携技角色识别
        result_agent_list: list[Agent | None] = []
        future_list: list[Future] = []
        future_list.append(_battle_state_check_executor.submit(self._match_chain_agent_in, c1, possible_agents))
        future_list.append(_battle_state_check_executor.submit(self._match_chain_agent_in, c2, possible_agents))


        for future in future_list:
            try:
                future.add_done_callback(thread_utils.handle_future_result)
                result = future.result()
                result_agent_list.append(result)
            except Exception:
                log.error('识别连携技角色头像失败', exc_info=True)
                result_agent_list.append(None)

        state_records: list[StateRecord] = []
        chain_agent_names: set[str] = set()  # 连携技上的角色名称列表
        selectable = False
        for i, (agent, portrait) in enumerate(zip(result_agent_list, (c1, c2)), 1):
            if agent is not None:
                state_records.append(StateRecord(f'连携技-{i}-{agent.agent_name}', screenshot_time))
                state_records.append(StateRecord(f'连携技-{i}-{agent.agent_type.value}', screenshot_time))
                chain_agent_names.add(agent.agent_name)
                selectable = True
            else:
                visible = has_chain_portrait_slot(portrait)
                state = '未识别' if visible else '不可用'
                state_records.append(StateRecord(f'连携技-{i}-{state}', screenshot_time))
                selectable = selectable or visible

        state_records.append(StateRecord(BattleStateEnum.STATUS_CHAIN_READY.value, screenshot_time,
                                         is_clear=not selectable))
        self.state_record_service.batch_update_states(state_records)

        # An unrecognized slot may be a new agent, not a Bangboo. Do not infer
        # which teammate is currently active from an incomplete chain roster.
        if all(agent is not None for agent in result_agent_list):

            # 检查连携前台角色修正冷却（避免切人过程中重复检测导致误判）
            if screenshot_time - self._last_chain_front_correction_time < 1.0:
                return

            # 记录本次检测时间，无论是否需要切换都进入冷却
            self._last_chain_front_correction_time = screenshot_time

            # 从状态记录系统获取当前前台角色（与UI显示保持一致）
            front_agent_name = None
            for agent_enum in AgentEnum:
                agent_name = agent_enum.value.agent_name
                state_name = f'前台-{agent_name}'
                recorder = self.state_record_service.get_state_recorder(state_name)
                if recorder is not None and recorder.last_record_time > 0:
                    front_agent_name = agent_name
                    break

            # 检查前台角色是否在连携技列表中
            if front_agent_name and front_agent_name in chain_agent_names:
                # 前台角色在连携技列表中，找到第一个不在连携技列表中的后台角色
                team_info = self.agent_context.team_info
                if team_info.agent_list and len(team_info.agent_list) > 0:
                    for i in range(1, len(team_info.agent_list)):
                        back_agent = team_info.agent_list[i].agent
                        if back_agent and back_agent.agent_name not in chain_agent_names:
                            # 切换到这个后台角色
                            log.info(f'前台角色 {front_agent_name} 在连携技中，切换到 {back_agent.agent_name}')
                            self.switch_by_name(back_agent.agent_name)
                            break

    def _match_chain_agent_in(self, img: MatLike, possible_agents: list[tuple[Agent, str | None]] | None) -> Agent | None:
        """
        在候选列表重匹配角色
        :return:
        """
        return self._match_assist_agent(img, 'avatar_chain_', possible_agents)

    def _check_chain_bar(self, screen: MatLike, screenshot_time: float) -> bool:
        """
        检测连携条的轮廓
        :return: 是否检测到轮廓
        """
        try:
            from zzz_od.auto_battle.battle_presence import has_chain_timer
            if has_chain_timer(screen):
                self.state_record_service.update_state(StateRecord('连携技-准备', screenshot_time))
                return True
            # 运行连携条的CV流水线
            cv_result = self.ctx.cv_service.run_pipeline(
                '战斗-连携条',
                screen,
                debug_mode=False,
                start_time=screenshot_time,
                timeout=1.0
            )

            # 检查是否有轮廓
            if cv_result is not None and cv_result.is_success and len(cv_result.contours) > 0:
                # 更新状态"连携技-准备"
                self.state_record_service.update_state(
                    StateRecord('连携技-准备', screenshot_time)
                )
                return True
            else:
                # 没有检测到轮廓，不更新状态
                return False
        except Exception:
            log.error('检测连携条轮廓失败', exc_info=True)
            return False

    def check_quick_assist(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别快速支援
        """
        if not self._check_quick_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_quick_time < cal_utils.random_in_range(self._check_quick_interval):
                # 还没有达到识别间隔
                return
            self._last_check_quick_time = screenshot_time

            part = cv2_utils.crop_image_only(screen, self.area_btn_switch.rect)

            possible_agents = self.agent_context.get_possible_agent_list()

            agent = self._match_quick_assist_agent_in(part, possible_agents)

            if agent is not None:
                state_records: list[StateRecord] = [
                    StateRecord(f'快速支援-{agent.agent_name}', screenshot_time),
                    StateRecord(f'快速支援-{agent.agent_type.value}', screenshot_time),
                    StateRecord(BattleStateEnum.STATUS_QUICK_ASSIST_READY.value, screenshot_time),
                ]
                self.state_record_service.batch_update_states(state_records)
        except Exception:
            log.error('识别快速支援失败', exc_info=True)
        finally:
            self._check_quick_lock.release()

    def check_switch_backup(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别切换后援按键是否可用
        """
        if not self._check_switch_backup_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_switch_backup_time < cal_utils.random_in_range(self._check_switch_backup_interval):
                # 还没有达到识别间隔
                return
            self._last_check_switch_backup_time = screenshot_time

            if self._is_switch_backup_ready(screen):
                self.state_record_service.update_state(
                    StateRecord(BattleStateEnum.STATUS_SWITCH_BACKUP_READY.value, screenshot_time)
                )
        except Exception:
            log.error('识别切换后援失败', exc_info=True)
        finally:
            self._check_switch_backup_lock.release()

    def _is_switch_backup_ready(self, screen: MatLike) -> bool:
        """
        通过后援按钮标记与灰度区域的颜色特征，判断当前是否可切换后援。
        """
        mark_part = cv2_utils.crop_image_only(screen, self.area_btn_switch_backup_mark.rect)
        gray_part = cv2_utils.crop_image_only(screen, self.area_btn_switch_backup_gray.rect)

        return self._is_switch_backup_mark_black(mark_part) and self._is_switch_backup_gray_area_colorful(gray_part)

    @staticmethod
    def _is_switch_backup_mark_black(part: MatLike) -> bool:
        """
        判断后援标记内部是否基本全黑。
        """
        if part is None or part.size == 0:
            return False

        hsv = cv2.cvtColor(part, cv2.COLOR_RGB2HSV)
        saturation = hsv[:, :, 1]
        value = hsv[:, :, 2]

        black_mask = (saturation <= 10) & (value <= 20)
        black_ratio = float(np.mean(black_mask))
        return black_ratio >= 0.9

    @staticmethod
    def _is_switch_backup_gray_area_colorful(part: MatLike) -> bool:
        """
        判断后援按钮灰度区域是否已经明显变成彩色。
        """
        if part is None or part.size == 0:
            return False

        hsv = cv2.cvtColor(part, cv2.COLOR_RGB2HSV)
        saturation = hsv[:, :, 1]
        value = hsv[:, :, 2]

        colorful_mask = (saturation >= 40) & (value >= 90)
        gray_mask = (saturation <= 10) & (np.abs(value.astype(np.int16) - 150) <= 20)

        colorful_ratio = float(np.mean(colorful_mask))
        gray_ratio = float(np.mean(gray_mask))

        if colorful_ratio < 0.5:
            return False

        return gray_ratio <= 0.2

    def _match_quick_assist_agent_in(self, img: MatLike, possible_agents: list[tuple[Agent, str | None]] | None) -> Agent | None:
        """
        在候选列表重匹配角色
        :return:
        """
        return self._match_assist_agent(img, 'avatar_quick_', possible_agents)

    def _match_assist_agent(self, img, prefix, possible_agents):
        search = PortraitSearch(self.ctx, img, len(possible_agents), shared_mask=prefix == 'avatar_quick_')
        for agent, known_skin in possible_agents:
            # A HUD skin can be missing from this prompt's catalogue.
            if known_skin and search.match(prefix + known_skin) is not None:
                return agent
            for skin in agent.template_id_list:
                if skin != known_skin and search.match(prefix + skin) is not None:
                    return agent

        return None

    def _check_battle_end(self, screen: MatLike, screenshot_time: float,
                          check_battle_end_normal_result: bool,
                          check_battle_end_hollow_result: bool,
                          check_battle_end_defense_result: bool = False,) -> None:
        if not self._check_end_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_end_time < cal_utils.random_in_range(self._check_end_interval):
                # 还没有达到识别间隔
                return
            self._last_check_end_time = screenshot_time

            if check_battle_end_hollow_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='挑战结果')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-挑战结果'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-事件', area_name='背包')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-背包'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='鸣徽-确定')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '鸣徽-确定'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='结算周期上限-确认')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-结算周期上限'
                    return

            if check_battle_end_defense_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='式舆防卫战', area_name='战斗结束-退出')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '战斗结束-退出'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='式舆防卫战', area_name='战斗结束-撤退')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '战斗结束-撤退'
                    return

            if check_battle_end_normal_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='战斗画面', area_name='战斗结果-完成')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '普通战斗-完成'
                    return
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='战斗画面', area_name='战斗结果-撤退')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '普通战斗-撤退'
                    return

            self.last_check_end_result = None
        except Exception:
            log.error('识别战斗结束失败', exc_info=True)
        finally:
            self._check_end_lock.release()

    def _check_distance_with_lock(self, screen: MatLike, screenshot_time: float) -> None:
        if not self._check_distance_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_distance_time < cal_utils.random_in_range(self._check_distance_interval):
                # 还没有达到识别间隔
                return

            self._last_check_distance_time = screenshot_time

            self.check_battle_distance(screen)
        except Exception:
            log.error('识别距离失败', exc_info=True)
        finally:
            self._check_distance_lock.release()

    def check_battle_distance(self, screen: MatLike, last_distance: float | None = None) -> MatchResult:
        """
        识别画面上显示的距离
        :param screen:
        :param last_distance: 上一次使用的距离 极少数情况会出现多个距离 这个时候转动画面保持向特定的距离转动
        :return:
        """
        area = self._check_distance_area
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
        )

        distance: float | None = None
        mr: MatchResult | None = None
        for ocr_result in ocr_result_list:
            ocr_word = ocr_result.data
            last_idx = ocr_word.rfind('m')
            if last_idx == -1:
                continue
            pre_str = ocr_word[:last_idx]
            distance = str_utils.get_positive_float(pre_str, None)
            if distance is None:
                continue

            tmp_mr = MatchResult(
                ocr_result.confidence,
                ocr_result.x,
                ocr_result.y,
                ocr_result.w,
                ocr_result.h,
                data=distance
            )

            # 极少数情况下会出现多个距离
            mid_x = self.ctx.project_config.screen_standard_width // 2
            if mr is None:
                mr = tmp_mr
            elif last_distance is not None:
                # 有上一次记录时 需要继续使用上一次的
                if abs(tmp_mr.data - last_distance) < abs(mr.data - last_distance):
                    mr = tmp_mr
            elif abs(tmp_mr.center.x - mid_x) < abs(mr.center.x - mid_x):
                # 选离中间最近的
                mr = tmp_mr

        if mr is not None:
            self.without_distance_times = 0
            self.with_distance_times += 1
            self.last_check_distance = mr.data
            self._check_distance_interval = 1  # 识别到距离的话 减少识别间隔
        else:
            self.without_distance_times += 1
            self.with_distance_times = 0
            self.last_check_distance = -1
            self._check_distance_interval = 5

        return mr

    def is_normal_attack_btn_available(self, screen: MatLike) -> bool:
        """
        识别普通攻击按钮是否存在 用了粗略判断是否在战斗画面 2~3ms
        :param screen:
        :return:
        """
        session = match_session()
        part = cv2_utils.crop_image_only(screen, self.area_btn_normal.rect)
        mrl = self.ctx.tm.match_template(part, 'battle', 'btn_normal_attack',
                                         threshold=0.9)
        record_match(session, self.ctx, screen, mrl.max, self.area_btn_normal.rect, '普通攻击',
                     anchor=(1919, 1079))
        return mrl.max is not None

    def match_boss_blocked_buttons(self, screen: MatLike, screenshot_time: float) -> tuple[bool, bool]:
        """Match normal/ultimate locks only on a recently verified boss HUD."""
        if self.auto_op is None:
            return False, False
        usage = self.auto_op.usage_states
        normal = BattleStateEnum.STATUS_NORMAL_ATTACK_BAN.value in usage
        ultimate = BattleStateEnum.STATUS_ULTIMATE_BAN.value in usage
        if not (normal or ultimate):
            return False, False
        stamps = (self.state_record_service.get_state_recorder(state).last_record_time
                  for state in self.target_context.boss_states)
        if not any(stamp > 0 and 0 <= screenshot_time - stamp < 6 for stamp in stamps):
            return False, False
        return (normal and self._match_blocked_button(screen, self.area_btn_normal, 'btn_ban_normal_attack'),
                ultimate and self._match_blocked_button(screen, self.area_btn_ultimate, 'btn_ban_ultimate'))

    def _match_blocked_button(self, screen: MatLike, area: ScreenArea, template: str) -> bool:
        part = cv2_utils.crop_image_only(screen, area.rect)
        gray = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY)
        return self.ctx.tm.match_template(gray, 'battle', template, template_type='gray', threshold=.9).max is not None

    def _update_blocked_button_states(self, buttons: tuple[bool, bool], screenshot_time: float) -> None:
        if not any(buttons) and not self._blocked_buttons:
            return
        records = []
        for state, blocked in zip((BattleStateEnum.STATUS_NORMAL_ATTACK_BAN, BattleStateEnum.STATUS_ULTIMATE_BAN),
                                  buttons, strict=True):
            name = state.value
            if blocked and name not in self._blocked_buttons:
                self._blocked_buttons.add(name)
                records.append(StateRecord(name, screenshot_time))
            elif not blocked and name in self._blocked_buttons:
                self._blocked_buttons.remove(name)
                records.append(StateRecord(name, is_clear=True))
        if records:
            self.state_record_service.batch_update_states(records)

    def start_context_async(self) -> None:
        """
        启动上下文
        :return:
        """
        self.dodge_context.start_context_async()

    def stop_context(self) -> None:
        """
        暂停上下文
        :return:
        """
        self._reset_reserves()
        self.dodge_context.stop_context()

        # Live read-only recognition can initialize areas without any input
        # controller. Still stop recognition/audio and allow later cleanup.
        if self.ctx.controller is None:
            return

        log.debug('松开所有按键')
        self._release_keys()
        self.switch_next(release=True)
        self.switch_prev(release=True)
        self.switch_backup(release=True)
        self.lock(release=True)
        self.ultimate(release=True)
        self.chain_cancel(release=True)
        self.chain_left(release=True)
        self.chain_right(release=True)

    def _release_keys(self) -> None:
        """
        松开可能影响下一个角色的按键，避免按键冲突（系统只能同时按下3个按键）
        :return:
        """
        self.dodge(release=True)
        self.normal_attack(release=True)
        self.special_attack(release=True)
        self.move_w(release=True)
        self.move_s(release=True)
        self.move_a(release=True)
        self.move_d(release=True)
