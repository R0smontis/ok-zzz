# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/operation/operation.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import difflib
import inspect
import time
from collections.abc import Callable
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np
from cv2.typing import MatLike
from src.runtime.frozen_capture import CaptureUnavailable
from src.runtime.stage_watchdog import monitored_operation
from onedragon.base.controller.pc_button.gamepad_focus import GamepadFocus

from onedragon.base.debug.debug_trace_bus import (
    DebugTraceBus,
    DecisionTraceItem,
    PerfTraceItem,
    TimelineTraceItem,
)
from onedragon.base.geometry.point import Point
from onedragon.base.matcher.match_result import MatchResultList
from onedragon.base.matcher.ocr import ocr_utils
from onedragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEventEnum,
)
from onedragon.base.operation.operation_base import OperationBase, OperationResult
from onedragon.base.operation.operation_edge import OperationEdge, OperationEdgeDesc
from onedragon.base.operation.operation_node import OperationNode
from onedragon.base.operation.operation_notify import send_node_notify
from onedragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from onedragon.base.screen import screen_utils
from onedragon.base.screen.screen_area import ScreenArea
from onedragon.base.screen.screen_utils import FindAreaResultEnum, OcrClickResultEnum
from onedragon.utils import debug_utils, str_utils
from onedragon.utils.i18_utils import coalesce_gt, gt
from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from onedragon.base.operation.one_dragon_context import OneDragonContext


class NodeStateProxy:
    """
    一个代理类，用于安全、便捷地访问节点的静态信息和动态执行结果。
    """

    def __init__(self, node: OperationNode | None, result: OperationRoundResult | None = None):
        self.node = node
        self.result = result

    @property
    def name(self) -> str | None:
        """
        节点的名称
        """
        return self.node.cn if self.node is not None else None

    @property
    def status(self) -> str | None:
        """
        节点的返回状态
        """
        return self.result.status if self.result is not None else None

    @property
    def data(self) -> Any | None:
        """
        节点的返回数据
        """
        return self.result.data if self.result is not None else None

    @property
    def is_success(self) -> bool:
        """
        节点是否成功
        """
        return self.result.is_success if self.result is not None else False

    @property
    def is_fail(self) -> bool:
        """
        节点是否失败
        """
        return self.result.is_fail if self.result is not None else False


class Operation(OperationBase):

    STATUS_TIMEOUT: ClassVar[str] = '执行超时'
    STATUS_SCREEN_UNKNOWN: ClassVar[str] = '未能识别当前画面'
    LOGIN_REQUIRED_STATUSES: ClassVar[frozenset[str]] = frozenset()

    def __init__(
            self,
            ctx: OneDragonContext,
            node_max_retry_times: int = 3,
            op_name: str = '',
            timeout_seconds: float = -1,
            op_callback: Callable[[OperationResult], None] | None = None,
            need_check_game_win: bool = True,
            op_to_enter_game: OperationBase | None = None
    ):
        """初始化操作实例。

        Args:
            ctx: 用于管理操作状态的OneDragonContext实例。
            node_max_retry_times: 每个节点的最大重试次数。默认为3。
            op_name: 操作名称。默认为''。
            timeout_seconds: 操作超时时间（秒）。默认为-1（无超时）。
            op_callback: 操作完成后执行的回调函数。默认为None。
            need_check_game_win: 是否检查游戏窗口。默认为True。
            op_to_enter_game: 用于进入游戏的操作实例。默认为None。
        """
        OperationBase.__init__(self)

        # 指令自身属性
        self.ctx: OneDragonContext = ctx
        """上下文"""

        self.op_name: str = op_name
        """指令名称"""

        self.node_max_retry_times: int = node_max_retry_times
        """每个节点可以重试的次数"""

        self.timeout_seconds: float = timeout_seconds
        """指令超时时间"""

        self.op_callback: Callable[[OperationResult], None] | None = op_callback
        """指令结束后的回调"""

        self.need_check_game_win: bool = need_check_game_win
        """是否检测游戏窗口"""

        self.op_to_enter_game: OperationBase | None = op_to_enter_game
        """用于打开游戏的指令"""

        # 指令节点网络相关属性
        self._node_map: dict[str, OperationNode] = {}
        """节点集合 key=节点名称 value=节点"""

        self._node_edges_map: dict[str, list[OperationEdge]] = {}
        """节点的边集合 key=节点名称 value=从该节点出发的边列表"""

        self._start_node: OperationNode | None = None
        """起始节点 初始化后才会有"""

        # 指令运行时相关属性
        self.operation_start_time: float = 0
        """指令开始执行的时间"""

        self.pause_start_time: float = 0
        """本次暂停开始的时间 on_pause时填入"""

        self.current_pause_time: float = 0
        """本次暂停的总时间 on_resume时填入"""

        self.pause_total_time: float = 0
        """暂停的总时间"""

        self.round_start_time: float = 0
        """本轮指令的开始时间"""

        self._current_node_start_time: float | None = None
        """当前节点的开始运行时间"""

        self._current_node: OperationNode | None = None
        """当前执行的节点"""

        self._previous_node: OperationNode | None = None
        """上一个执行的节点"""

        self._previous_round_result: OperationRoundResult | None = None
        """上一个执行节点的结果"""

        self.node_clicked: bool = False
        """本节点是否已经完成了点击"""

        self._goto_screen_debounce_source: str | None = None
        """画面跳转防抖期间记录的来源画面"""

        self._goto_screen_debounce_start_time: float = 0
        """画面跳转防抖开始时间"""

        self._goto_screen_loading: bool = False
        """来源画面消失后是否正在等待下一个画面"""

        self._goto_screen_loading_start_time: float = 0
        """画面跳转加载宽限期开始时间"""

        self.node_retry_times: int = 0
        """当前节点的重试次数"""

        self.last_screenshot: np.ndarray | None = None
        """上一次的截图 用于出错时保存"""

        self.last_screenshot_time: float = 0
        """上一次截图的时间"""

        self.node_status: dict[str, NodeStateProxy] = {}
        """已保存节点状态的字典"""

    def _init_before_execute(self):
        """在操作开始前初始化执行状态。

        此方法重置执行相关的属性并设置事件监听器。
        应在每次操作执行前调用。
        """
        now = time.time()

        # 初始化节点网络
        self._init_network()

        # 初始化相关属性
        self.operation_start_time: float = now
        self._gamepad_clock = None
        self._gamepad_waiting = False
        self._last_round_log = None
        self.pause_start_time: float = now
        self.current_pause_time: float = 0
        self.pause_total_time: float = 0
        self.round_start_time: float = 0

        # 重置节点状态
        self.node_retry_times = 0
        self.node_clicked = False
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0
        self._current_node_start_time = now
        self._current_node_entered_at = now
        self._wait_stall = None
        self._previous_round_result = None
        self.node_status.clear()

        # 监听事件
        self.ctx.run_context.event_bus.unlisten_all_event(self)
        self.ctx.run_context.event_bus.listen_event(ApplicationRunContextStateEventEnum.PAUSE, self._on_pause)
        self.ctx.run_context.event_bus.listen_event(ApplicationRunContextStateEventEnum.RESUME, self._on_resume)

        self.handle_init()

    def _analyse_node_annotations(self) -> tuple[OperationNode, list[OperationNode], list[OperationEdge]]:
        """
        扫描类方法的操作节点和边注解
        Returns:
            tuple[OperationNode, list[OperationNode], list[OperationEdge]]: 起始节点 节点列表 边列表
        """
        start_node: OperationNode | None = None
        node_list: list[OperationNode] = []
        edge_list: list[OperationEdge] = []

        node_name_map: dict[str, OperationNode] = {}
        edge_desc_list: list[OperationEdgeDesc] = []

        for _name, method in inspect.getmembers(self, predicate=inspect.ismethod):
            # 从方法对象上直接获取 @operation_node 附加的节点信息
            node: OperationNode = getattr(method, 'operation_node_annotation', None)
            if node is None:
                # 如果方法没有被 @operation_node 装饰，则不是节点，直接跳过
                continue

            node_name_map[node.cn] = node
            node_list.append(node)
            if node.is_start_node:
                if start_node is not None and start_node.cn != node.cn:
                    raise ValueError(f'存在多个起始节点 {start_node.cn} {node.cn}')
                start_node = node

            # 从方法对象上直接获取 @node_from 附加的节点信息
            edges: list[OperationEdgeDesc] = getattr(method, 'operation_edge_annotation', None)
            if edges is None:
                continue
            for edge in edges:
                edge.node_to_name = node.cn
                edge_desc_list.append(edge)

        for edge_desc in edge_desc_list:
            node_from = node_name_map.get(edge_desc.node_from_name, None)
            if node_from is None:
                raise ValueError(f'找不到节点 {edge_desc.node_from_name}')
            node_to = node_name_map.get(edge_desc.node_to_name, None)
            if node_to is None:
                raise ValueError(f'找不到节点 {edge_desc.node_to_name}')

            new_node = OperationEdge(
                node_from,
                node_to,
                success=edge_desc.success,
                status=edge_desc.status,
                ignore_status=edge_desc.ignore_status
            )
            edge_list.append(new_node)

        return start_node, node_list, edge_list

    def _init_network(self) -> None:
        """初始化操作节点网络。

        此方法通过以下步骤构建操作图：
        1. 从注解添加节点和边
        2. 从子类实现添加节点和边
        3. 构建用于图遍历的内部数据结构
        4. 确定起始节点
        """
        # 初始化节点和边集合
        self._node_edges_map.clear()
        self._node_map.clear()

        start_node, node_list, edge_list = self._analyse_node_annotations()

        # 添加节点
        for node in node_list:
            self._add_node(node)

        # 添加边
        op_in_map: dict[str, int] = {}  # 入度
        for edge in edge_list:
            from_id = edge.node_from.cn
            if from_id not in self._node_edges_map:
                self._node_edges_map[from_id] = []
            self._node_edges_map[from_id].append(edge)

            to_id = edge.node_to.cn
            if to_id not in op_in_map:
                op_in_map[to_id] = 0
            op_in_map[to_id] = op_in_map[to_id] + 1

        if start_node is None:  # 没有指定开始节点时 自动判断
            # 找出入度为0的开始点
            for node in node_list:
                if op_in_map.get(node.cn, 0) == 0:
                    if start_node is not None and start_node.cn != node.cn:
                        raise ValueError(f'存在多个起始节点 {start_node.cn} {node.cn}')
                    start_node = node

        if start_node is None:
            raise ValueError('找不到起始节点')

        start_node = self._add_check_game_node(start_node)
        # 初始化开始节点
        self._start_node = start_node
        self._current_node = start_node
        self._previous_node = None
        self._previous_round_result = None

    def _add_check_game_node(self, start_node: OperationNode) -> OperationNode:
        """
        在起始节点前 增加游戏窗口检查节点
        Args:
            start_node: 当前的起始节点

        Returns:
            OperationNode: 新的起始节点

        """
        if self.need_check_game_win and start_node is not None:
            check_game_window = OperationNode('检测游戏窗口', lambda _: self.check_game_window(), screenshot_before_round=False)
            self._add_node(check_game_window)

            open_and_enter_game = OperationNode('打开并进入游戏', lambda _: self.open_and_enter_game(), screenshot_before_round=False)
            self._add_node(open_and_enter_game)

            no_game_edge = OperationEdge(check_game_window, open_and_enter_game, success=False)
            with_game_edge = OperationEdge(check_game_window, start_node)
            enter_game_edge = OperationEdge(open_and_enter_game, start_node)

            self._node_edges_map[check_game_window.cn] = [no_game_edge, with_game_edge]
            self._node_edges_map[open_and_enter_game.cn] = [enter_game_edge]

            start_node = check_game_window

        return start_node

    def _add_node(self, node: OperationNode):
        """
        增加一个节点
        Args:
            node: 节点
        """
        if node.cn in self._node_map:
            raise ValueError(f'存在重复的节点 {node.cn}')
        self._node_map[node.cn] = node

    def check_game_window(self) -> OperationRoundResult:
        """检查游戏窗口是否准备就绪。

        Returns:
            OperationRoundResult: 如果游戏窗口准备就绪则成功，否则失败。
        """
        if self.ctx.is_game_window_ready:
            return self.round_success()
        else:
            return self.round_fail(f'未打开游戏窗口 {self.ctx.controller.game_win.win_title}')

    def open_and_enter_game(self) -> OperationRoundResult:
        """打开并进入游戏。

        Returns:
            OperationRoundResult: 基于游戏进入操作的结果。
        """
        if self.op_to_enter_game is None:
            return self.round_fail('未提供打开游戏方式')
        else:
            return self.round_by_op_result(self.op_to_enter_game.execute())

    def handle_init(self):
        """处理执行前的初始化。

        此方法应由子类实现以进行自定义初始化。
        注意：初始化应该全面，以便操作可以重复使用。
        """
        pass

    @monitored_operation
    def execute(self) -> OperationResult:
        """循环执行操作直到完成。

        Returns:
            OperationResult: 操作执行的最终结果。
        """
        try:
            self._init_before_execute()
        except Exception:
            log.error('初始化失败', exc_info=True)
            op_result = self.op_fail('初始化失败')
            # 初始化失败也要走完成流程，否则应用状态/运行记录/通知都收不到结束
            self.after_operation_done(op_result)
            return op_result

        op_result: OperationResult | None = None
        from onedragon.base.operation import dry_run
        while True:
            if self.ctx.run_context.is_context_stop:
                op_result = self.op_fail('人工结束')
                break
            elif self.ctx.run_context.is_context_pause:
                self._gamepad_clock = None
                time.sleep(1)
                continue
            if self._wait_for_gamepad():
                time.sleep(.08)
                continue
            self.round_start_time = time.time()
            if self.timeout_seconds != -1 and self.operation_usage_time >= self.timeout_seconds:
                op_result = self.op_fail(Operation.STATUS_TIMEOUT)
                break

            if dry_run.stop_before() and self._current_node is not None and dry_run.checkpoint(self, self._current_node.cn):
                log.info('%s 调试演练停止于 %s 之前', self.display_name, self._current_node.cn)
                op_result = self.op_fail(f'调试演练停止于：{self._current_node.cn}')
                break

            try:
                round_result: OperationRoundResult = self._execute_one_round()
                # 子指令已经等完取帧超时并释放输入，恢复节点也无法使用旧画面。
                if (round_result is not None and not round_result.is_success
                        and round_result.status == CaptureUnavailable.status):
                    op_result = self.op_fail(round_result.status)
                    break
                if round_result is not None and round_result.is_fail and self.is_intentional_stop(round_result.status):
                    # 动作断点和节点断点一样直接结束，避免触发失败截图、通知或下一条恢复路径。
                    reason = round_result.status
                    if reason == '调试演练停止':
                        hits = dry_run.hits()
                        if hits and hits[-1]['operation'] == self.op_name:
                            reason = f"调试演练停止于：{hits[-1]['node']}"
                    op_result = self.op_fail(reason, round_result.data)
                    break
                if self._current_node is None or not self._current_node.mute:
                    node_name = 'none' if self._current_node is None else self._current_node.cn
                    from_node_name = 'none' if self._previous_node is None else self._previous_node.cn
                    round_result_status = 'none' if round_result is None else coalesce_gt(round_result.status, round_result.status_display, model='ui')
                    arrow = f"{from_node_name} -> {node_name}" if self._previous_node is not None else node_name
                    self._log_round(arrow, round_result_status, round_result)
                    self._report_round_progress(node_name, round_result_status, round_result)
                    self._emit_debug_round_trace(
                        from_node_name=from_node_name,
                        node_name=node_name,
                        status_text=round_result_status,
                    )
                if self.ctx.run_context.is_context_pause:  # 有可能触发暂停的时候仍在执行指令 执行完成后 再次触发暂停回调 保证操作的暂停回调真正生效
                    self._on_pause()
            except CaptureUnavailable as error:
                log.error('%s 中止：%s', self.display_name, error)
                self._emit_debug_timeline(category="node", title=self.display_name,
                                          detail=str(error), level="ERROR")
                op_result = self.op_fail(str(error))
                break
            except Exception as e:
                from src.diagnostics.incident import sensitive_capture
                from src.navigation.popups import GameDataUpdatedInterrupt
                if isinstance(e, GameDataUpdatedInterrupt):
                    log.warning('%s 中止：%s', self.display_name, e)
                    self._emit_debug_timeline(category="node", title=self.display_name,
                                              detail=f"需要重新登录: {e}", level="ERROR")
                    op_result = self.op_fail(str(e))
                    break
                round_result: OperationRoundResult = self.round_retry('异常')
                if self.last_screenshot is not None and sensitive_capture.allows(self.last_screenshot):
                    file_name = self.save_screenshot()
                    log.error('%s 执行出错 相关截图保存至 %s', self.display_name, file_name, exc_info=True)
                else:
                    log.error('%s 执行出错', self.display_name, exc_info=True)
                self._emit_debug_timeline(
                    category="node",
                    title=self.display_name,
                    detail=f"异常: {type(e).__name__}",
                    level="ERROR",
                )
            self._emit_debug_round_perf((time.time() - self.round_start_time) * 1000.0)

            # 重试或者等待的
            if round_result.result == OperationRoundResultEnum.RETRY:
                self.node_retry_times += 1
                if self.node_retry_times <= self.node_max_retry_times:
                    continue
                else:
                    round_result.result = OperationRoundResultEnum.FAIL
            else:
                self.node_retry_times = 0

            if round_result.result == OperationRoundResultEnum.WAIT:
                if not self._background_wait_stalled(round_result):
                    continue
                # ok-zzz: 后台输入被游戏忽略时 等待永远不会结束
                log.warning('%s 后台等待 %d 秒画面未变化，判定操作未生效：%s',
                            self.display_name, Operation.BACKGROUND_STALL_SECONDS, round_result.status)
                round_result = self.round_fail(f'后台操作未生效，画面长时间未变化：{round_result.status}')

            if round_result.is_fail and not self._is_login_transition(round_result):
                self._log_failure_screen()

            # 成功或者失败的 找下一个节点
            next_node = self._get_next_node(round_result)

            # 结束后发送节点通知
            send_node_notify(self, round_result, self._current_node, next_node)

            if next_node is None:  # 没有下一个节点了 当前返回什么就是什么
                if round_result.result == OperationRoundResultEnum.SUCCESS:
                    op_result = self.op_success(round_result.status, round_result.data)
                    break
                elif round_result.result == OperationRoundResultEnum.FAIL:
                    op_result = self.op_fail(round_result.status, round_result.data)
                    break
                else:
                    log.error('%s 执行返回结果错误 %s', self.display_name, op_result)
                    op_result = self.op_fail(round_result.status)
                    break
            else:  # 继续下一个节点
                self._previous_round_result = round_result
                self._previous_node = self._current_node
                self._current_node = next_node
                self._reset_status_for_new_node()  # 重置状态
                continue

        self.after_operation_done(op_result)
        return op_result

    @property
    def gamepad_interrupted(self) -> bool:
        """仅供能安全重读画面的导航节点判断本轮输入是否受阻。"""
        previous = getattr(self, '_gamepad_clock', None)
        if previous is None:
            return False
        guard, total, _ = previous
        return not guard.closed and (guard.blocked or guard.blocked_time > total)

    def _wait_for_gamepad(self) -> bool:
        """系统界面使用手柄时等待，恢复后按原节点取新帧，不重放被打断的输入。"""
        pad = getattr(getattr(self.ctx, 'controller', None), 'btn_controller', None)
        guard = getattr(pad, 'focus_guard', None)
        if not isinstance(guard, GamepadFocus) or guard.closed:
            self._gamepad_clock = None
            self._gamepad_waiting = False
            return False
        waiting = guard.blocked or not guard.permit()
        total = guard.blocked_time
        previous = self._gamepad_clock
        self._gamepad_clock = (guard, total, self._current_node)
        if previous is not None and previous[0] is guard:
            # 子操作等待期间，父操作也应扣除同一段时间。
            elapsed = max(0., total - previous[1])
            self.pause_total_time += elapsed
            if previous[2] is self._current_node and self._current_node_start_time is not None:
                self._current_node_start_time += elapsed
        if waiting != self._gamepad_waiting:
            self._gamepad_waiting = waiting
            self._report_round_progress(getattr(self._current_node, 'cn', ''),
                                        '等待系统界面释放手柄' if waiting else '手柄已恢复', None)
        return waiting

    def _execute_one_round(self) -> OperationRoundResult:
        """执行当前操作节点的一轮。

        Returns:
            OperationRoundResult: 执行当前节点的结果。
        """
        if self._current_node is None:
            return self.round_fail('当前节点为空')

        if self._current_node.timeout_seconds is not None \
                and self._current_node_start_time is not None \
                and time.time() - self._current_node_start_time > self._current_node.timeout_seconds:
            return self.round_fail(Operation.STATUS_TIMEOUT)

        self.node_max_retry_times = self._current_node.node_max_retry_times

        if self._current_node.op_method is not None:
            if self._current_node.screenshot_before_round:
                self.screenshot()
                # ok-zzz: notices (e.g. 「迷失之地」内容更新) can cover any screen; close them before
                # the node acts so no task needs its own handling for each new popup.
                dismiss = getattr(self.ctx, 'dismiss_info_popup', None)
                popup_result = dismiss(self) if callable(dismiss) else None
                if popup_result is not None:
                    return popup_result
            current_round_result: OperationRoundResult = self._current_node.op_method(self)
        elif self._current_node.op is not None:
            op_result = self._current_node.op.execute()
            current_round_result = self.round_by_op_result(op_result,
                                                           retry_on_fail=self._current_node.retry_on_op_fail,
                                                           wait=self._current_node.wait_after_op)
        else:
            return self.round_fail('节点处理函数和指令都没有设置')

        # 自动保存启用了 save_status 的节点状态
        if self._current_node.save_status and current_round_result.result in (
            OperationRoundResultEnum.SUCCESS, OperationRoundResultEnum.FAIL
        ):
            self.node_status[self._current_node.cn] = NodeStateProxy(self._current_node, current_round_result)

        return current_round_result

    def _get_next_node(self, current_round_result: OperationRoundResult):
        """根据当前轮结果找到下一个节点。

        Args:
            current_round_result: 当前轮执行的结果。

        Returns:
            OperationNode or None: 要执行的下一个节点，如果没有下一个节点则为None。
        """
        if self._current_node is None:
            return None
        edges = self._node_edges_map.get(self._current_node.cn)
        if edges is None or len(edges) == 0:  # 没有下一个节点了
            return None

        next_node_id: str | None = None
        final_next_node_id: str | None = None  # 兜底指令
        for edge in edges:
            if edge.success != (current_round_result.result == OperationRoundResultEnum.SUCCESS):
                continue

            if edge.ignore_status:
                final_next_node_id = edge.node_to.cn

            if edge.status is None and current_round_result.status is None:
                next_node_id = edge.node_to.cn
                break
            elif edge.status is None or current_round_result.status is None:
                continue
            elif edge.status == current_round_result.status:
                next_node_id = edge.node_to.cn
                break

        if next_node_id is not None:
            return self._node_map[next_node_id]
        elif final_next_node_id is not None:
            return self._node_map[final_next_node_id]
        else:
            return None

    BACKGROUND_STALL_SECONDS: ClassVar[float] = 180
    """ok-zzz: how long a background WAIT may repeat on an unchanged frame before the node fails."""

    def _background_wait_stalled(self, round_result: OperationRoundResult) -> bool:
        """Whether this WAIT repeats the same status on the same picture for too long in background mode.

        Upstream nodes often click and return WAIT until the screen changes. The game ignores
        most window-message clicks, so in the background such a loop would never end.
        """
        if not getattr(getattr(self.ctx, 'controller', None), 'background_mode', False):
            return False
        screen = self.last_screenshot
        if not isinstance(screen, np.ndarray) or screen.ndim < 2 or screen.size == 0:
            self._wait_stall = None
            return False
        small = screen[::20, ::20].astype(np.int16)
        key = (self._current_node.cn if self._current_node is not None else None, round_result.status)
        stall = getattr(self, '_wait_stall', None)
        # 归零期间不计时。恢复后要与上一张有效画面比较，频繁拦截不应重置超时。
        now = time.time() - getattr(self, 'pause_total_time', 0.)
        if (stall is None or stall[0] != key or stall[1].shape != small.shape
                or float(np.mean(np.abs(small - stall[1]))) > 4):
            self._wait_stall = (key, small, now)
            return False
        return now - stall[2] >= Operation.BACKGROUND_STALL_SECONDS

    def _is_login_transition(self, result: OperationRoundResult) -> bool:
        # 检测节点借用失败分支进入登录流程，实际登录失败仍需记录画面。
        return (result.status in self.LOGIN_REQUIRED_STATUSES and self._current_node is not None
                and self._current_node.cn == '检测游戏窗口' and self.op_to_enter_game is not None)

    def _log_round(self, arrow, status, result):
        """Keep transitions, periodic progress and final attempts at normal verbosity."""
        kind = result.result if result is not None else None
        retry = kind == OperationRoundResultEnum.RETRY
        key = (arrow, status, kind)
        write = log.info
        previous = getattr(self, '_last_round_log', None)
        self._last_round_log = None
        if retry and self.node_retry_times >= self.node_max_retry_times:
            write = log.warning
        elif retry or kind == OperationRoundResultEnum.WAIT:
            now = time.monotonic()
            if (previous and key == previous[0] and now - previous[1] < 10
                    and not (retry and (self.node_retry_times + 1) % 10 == 0)):
                write = log.debug
                self._last_round_log = previous
            else:
                self._last_round_log = (key, now)
        write('%s 节点 %s 返回状态 %s%s', self.display_name, arrow, status, self._round_kind_text(result))

    def _round_kind_text(self, round_result: OperationRoundResult | None) -> str:
        """ok-zzz: 日志里标明本轮是重试、等待还是失败，以及重试到第几次。"""
        if round_result is None:
            return ''
        if round_result.result == OperationRoundResultEnum.RETRY:
            if self.node_retry_times >= self.node_max_retry_times:
                return '（重试次数用尽）'
            return f'（重试 {self.node_retry_times + 1}/{self.node_max_retry_times}）'
        if round_result.result == OperationRoundResultEnum.WAIT:
            return '（等待）'
        if round_result.result == OperationRoundResultEnum.FAIL:
            return '（等待）' if self._is_login_transition(round_result) else '（失败）'
        return ''

    def _report_round_progress(self, node_name: str, status: str, round_result: OperationRoundResult | None) -> None:
        """ok-zzz: 运行中的任务信息表显示最内层指令、节点和本轮状态，不必打开日志文件。"""
        run_context = getattr(self.ctx, 'run_context', None)
        if run_context is None or not hasattr(run_context, 'report_progress'):
            return
        detail = f'{status}{self._round_kind_text(round_result)}'
        run_context.report_progress('当前步骤', f'{self.op_name} · {node_name}')
        run_context.report_progress('步骤状态', detail)

    def _log_failure_screen(self) -> None:
        """ok-zzz: 节点失败时记下画面上识别到的文字（不含 UID），别人机器上的失败也能从日志判断当时的画面。"""
        captured = getattr(self, 'last_screenshot_time', 0)
        run_context = getattr(self.ctx, 'run_context', None)
        previous = getattr(run_context, 'last_failure_screen_time', 0)
        if captured and isinstance(previous, (int, float)) and captured <= previous:
            # 子指令可能已运行多分钟，父指令的旧画面不能覆盖最近的失败现场。
            log.debug('%s 跳过过期的失败画面', self.display_name)
            return
        screen = self.last_screenshot
        ocr_service = getattr(self.ctx, 'ocr_service', None)
        if not isinstance(screen, np.ndarray) or screen.ndim < 2 or ocr_service is None:
            return
        try:
            rows = ocr_service.get_ocr_result_list(image=screen) or []
            height, width = screen.shape[:2]
            uid_x, uid_y = width * 1814 / 1920, height * 1059 / 1080
            rows = [r for r in rows if str(r.data).strip() and 'UID' not in str(r.data).upper()
                    and not (r.center.x >= uid_x and r.center.y >= uid_y)]
            rows.sort(key=lambda r: (int(r.center.y * 1080 / height) // 20, r.center.x))
            words = ' | '.join(str(r.data).strip() for r in rows)
        except Exception:
            log.debug('失败画面文字识别出错', exc_info=True)
            return
        if len(words) > 800:
            words = words[:800] + '…'
        log.info('%s 失败时画面文字：%s', self.display_name, words or '（未识别到文字）')
        if run_context is not None and hasattr(run_context, 'report_progress'):
            if captured and hasattr(run_context, 'last_failure_screen_time'):
                run_context.last_failure_screen_time = captured
            shown = words if len(words) <= 160 else words[:160] + '…'
            run_context.report_progress('失败画面', f'{self.op_name}：{shown or "（未识别到文字）"}')

    def _reset_status_for_new_node(self) -> None:
        """进入新节点时重置状态。

        此方法为下一个节点执行初始化节点特定状态。
        """
        self.node_retry_times = 0  # 每个节点都可以重试
        self._current_node_start_time = time.time()  # 每个节点单独计算耗时
        self._current_node_entered_at = self._current_node_start_time
        self._wait_stall = None
        self.node_clicked = False  # 重置节点点击
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0

    def _on_pause(self, e=None):
        """操作暂停时触发的回调。

        注意：由于暂停触发时操作可能仍在执行，
        _execute_one_round会检查暂停状态并再次触发on_pause
        以确保暂停回调正确生效。
        子类应确保多次触发不会造成问题。

        Args:
            e: 事件参数（可选）。
        """
        if self.ctx.run_context.is_context_running:
            return
        self.current_pause_time = 0
        self.pause_start_time = time.time()
        self.handle_pause()

    def handle_pause(self) -> None:
        """处理暂停处理。

        此方法应由子类实现以进行自定义暂停处理。
        """
        pass

    def _on_resume(self, e=None):
        """操作恢复时触发的回调。

        Args:
            e: 事件参数（可选）。
        """
        if not self.ctx.run_context.is_context_running:
            return
        self.current_pause_time = time.time() - self.pause_start_time
        self.pause_total_time += self.current_pause_time
        self._current_node_start_time += self.current_pause_time
        self.handle_resume()

    def handle_resume(self) -> None:
        """处理恢复处理。

        此方法应由子类实现以进行自定义恢复处理。
        """
        pass

    @property
    def operation_usage_time(self) -> float:
        """获取操作执行时间（不包括暂停时间）。

        Returns:
            float: 实际执行时间（秒）。
        """
        return time.time() - self.operation_start_time - self.pause_total_time

    def screenshot(self):
        """截图并保存在内存中。

        此方法包装截图功能并将最后一张截图保存在内存中
        以用于错误处理。

        Returns:
            np.ndarray: 截图图像。
        """
        from src.diagnostics.incident import sensitive_capture
        token = sensitive_capture.capture_token()
        self.last_screenshot_time, self.last_screenshot = self.ctx.controller.screenshot()
        sensitive_capture.allows(self.last_screenshot, token)
        return self.last_screenshot

    def save_screenshot(self, prefix: str | None = None) -> str:
        """保存最后一张截图并对UID进行遮罩。

        Args:
            prefix: 文件名的可选前缀。默认为类名。

        Returns:
            str: 保存截图的文件路径。
        """
        from src.diagnostics.incident import sensitive_capture
        if self.last_screenshot is None or not sensitive_capture.allows(self.last_screenshot):
            return ''
        if prefix is None:
            prefix = self.__class__.__name__
        return debug_utils.save_debug_image(self.last_screenshot, prefix=prefix)

    @cached_property
    def display_name(self) -> str:
        """获取此操作的显示名称。

        Returns:
            str: 格式化的显示名称。
        """
        return f'指令[ {self.op_name} ]'

    @staticmethod
    def is_intentional_stop(status: str | None) -> bool:
        return status in ('人工结束', '调试演练停止') or str(status).startswith('调试演练停止于')

    def after_operation_done(self, result: OperationResult):
        """处理操作完成后的处理。

        Args:
            result: 最终操作结果。
        """
        # 注销必须发生在注册时使用的总线上，否则每个执行过的指令都会被永久持有（连同截图）
        self.ctx.run_context.event_bus.unlisten_all_event(self)
        self.ctx.unlisten_all_event(self)
        stopped = self.is_intentional_stop(result.status)
        if result.success:
            log.info('%s 执行成功 返回状态 %s', self.display_name, coalesce_gt(result.status, '成功', model='ui'))
        elif stopped:
            log.info('%s 已停止：%s', self.display_name, result.status)
        else:
            log.error('%s 执行失败 返回状态 %s', self.display_name, coalesce_gt(result.status, '失败', model='ui'))
        self._emit_debug_timeline(
            category="operation",
            title=self.display_name,
            detail=f"完成: {coalesce_gt(result.status, '成功' if result.success else '失败', model='ui')}",
            level="INFO" if result.success or stopped else "ERROR",
        )

        if self.op_callback is not None:
            self.op_callback(result)

    def _emit_debug_round_trace(self, from_node_name: str, node_name: str, status_text: str) -> None:
        from src.diagnostics.recorder import record_event
        record_event('operation_node', operation=self.op_name, previous=from_node_name,
                     node=node_name, status=status_text, throttle=f'node:{self.op_name}')
        arrow = f"{from_node_name} -> {node_name}" if from_node_name != "none" else node_name
        self._emit_debug_timeline(
            category="node",
            title=self.display_name,
            detail=f"{arrow} => {status_text}",
            level="INFO",
        )
        self._emit_debug_decision(
            source="operation",
            trigger=from_node_name,
            expression=node_name,
            operation=self.op_name,
            status=status_text,
        )

    def _get_enabled_debug_bus(self) -> DebugTraceBus | None:
        """获取已启用的调试总线，不存在或未启用时返回 None。"""
        bus = getattr(self.ctx, "debug_trace_bus", None)
        if bus is None or not bus.enabled:
            return None
        return bus

    def _emit_debug_decision(
        self,
        source: str,
        trigger: str,
        expression: str,
        operation: str,
        status: str,
    ) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_decision(
            DecisionTraceItem(
                source=source,
                trigger=str(trigger or "-"),
                expression=str(expression or "-"),
                operation=str(operation or "-"),
                status=str(status or "-"),
            )
        )

    def _emit_debug_timeline(
        self,
        category: str,
        title: str,
        detail: str,
        level: str,
    ) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_timeline(
            TimelineTraceItem(
                category=category,
                title=str(title or "-"),
                detail=str(detail or "-"),
                level=level,
            )
        )

    def _emit_debug_round_perf(self, elapsed_ms: float) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_perf(
            PerfTraceItem(
                metric="operation_round_ms",
                value=float(elapsed_ms),
                unit="ms",
                meta={"operation": self.op_name},
            )
        )

    def round_success(self, status: str | None = None, data: Any = None,
                      wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建成功的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的成功结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.SUCCESS, status=status, data=data)

    def round_wait(self, status: str | None = None, data: Any = None,
                   wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建等待的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的等待结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.WAIT, status=status, data=data)

    def round_retry(self, status: str | None = None, data: Any = None,
                    wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建重试的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的重试结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.RETRY, status=status, data=data)

    def round_fail(self, status: str | None = None, data: Any = None,
                   wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建失败的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的失败结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.FAIL, status=status, data=data)

    def _after_round_wait(self, wait: float | None = None, wait_round_time: float | None = None):
        """每轮操作后的等待。

        Args:
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。
        """
        if wait is not None and wait > 0:
            time.sleep(wait)
        elif wait_round_time is not None and wait_round_time > 0:
            to_wait = wait_round_time - (time.time() - self.round_start_time)
            if to_wait > 0:
                time.sleep(to_wait)

    def round_by_op_result(self, op_result: OperationResult, status: str | None = None, retry_on_fail: bool = False,
                           wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """根据操作结果获取当前轮次结果。

        Args:
            op_result: 要转换的操作结果。
            status: 可选的状态覆盖值。如果提供，则优先使用此值代替 op_result.status。默认为None。
            retry_on_fail: 失败时是否重试。默认为False。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 转换后的轮次结果。
        """
        # 使用提供的 status 覆盖 op_result.status
        status = status if status is not None else op_result.status

        if op_result.success:
            return self.round_success(status=status, data=op_result.data, wait=wait,
                                      wait_round_time=wait_round_time)
        elif retry_on_fail:
            return self.round_retry(status=status, data=op_result.data, wait=wait,
                                    wait_round_time=wait_round_time)
        else:
            return self.round_fail(status=status, data=op_result.data, wait=wait,
                                   wait_round_time=wait_round_time)

    def round_by_find_and_click_area(
        self,
        screen: MatLike | None = None,
        screen_name: str | None = None,
        area_name: str | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        until_find_all: list[tuple[str, str]] = None,
        until_not_find_all: list[tuple[str, str]] = None,
        crop_first: bool = True,
        center_x: bool = False,
    ) -> OperationRoundResult:
        """在屏幕上查找并点击目标区域。

        Args:
            screen: 截图图像。默认为None（将截取新截图）。
            screen_name: 屏幕名称。默认为None。
            area_name: 区域名称。默认为None。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            until_find_all: 点击直到找到所有目标 [(屏幕, 区域)]。默认为None。
            until_not_find_all: 点击直到未找到所有目标 [(屏幕, 区域)]。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            center_x: 模板区域点击时是否固定使用游戏中心点的 x 坐标

        Returns:
            OperationRoundResult: 点击结果。
        """
        if screen is None:
            screen = self.last_screenshot

        if screen_name is None or area_name is None:
            return self.round_fail('未指定画面区域')

        if until_find_all is not None and self.node_clicked:
            all_found: bool = True
            for (until_screen_name, until_area_name) in until_find_all:
                result = screen_utils.find_area(
                    ctx=self.ctx,
                    screen=screen,
                    screen_name=until_screen_name,
                    area_name=until_area_name,
                    crop_first=crop_first,
                )
                if result != FindAreaResultEnum.TRUE:
                    all_found = False
                    break

            if all_found:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)

        if until_not_find_all is not None and self.node_clicked:
            any_found: bool = False
            for (until_screen_name, until_area_name) in until_not_find_all:
                result = screen_utils.find_area(
                    ctx=self.ctx,
                    screen=screen,
                    screen_name=until_screen_name,
                    area_name=until_area_name,
                    crop_first=crop_first,
                )
                if result == FindAreaResultEnum.TRUE:
                    any_found = True
                    break

            if not any_found:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)

        time.sleep(pre_delay)
        click = screen_utils.find_and_click_area(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            crop_first=crop_first,
            center_x=center_x,
        )
        if click == OcrClickResultEnum.OCR_CLICK_SUCCESS:
            self.node_clicked = True
            self.update_screen_after_operation(screen_name, area_name)
            if until_find_all is None and until_not_find_all is None:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
            else:
                return self.round_wait(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        elif click == OcrClickResultEnum.OCR_CLICK_NOT_FOUND:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)
        elif click == OcrClickResultEnum.OCR_CLICK_FAIL:
            return self.round_retry(status=f'点击失败 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)
        elif click == OcrClickResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        else:
            return self.round_retry(status='未知状态', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_find_area(
        self,
        screen: MatLike,
        screen_name: str,
        area_name: str,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """
        检查是否能在屏幕上找到目标区域。

        Args:
            screen: 截图图像。
            screen_name: 屏幕名称。
            area_name: 区域名称。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别

        Returns:
            OperationRoundResult: 匹配结果。
        """
        result = screen_utils.find_area(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            crop_first=crop_first,
        )
        if result == FindAreaResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        elif result == FindAreaResultEnum.TRUE:
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_find_area_binary(
        self,
        screen: MatLike,
        screen_name: str,
        area_name: str,
        binary_threshold: int = 127,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """
        使用二值化图像检查是否能在屏幕上找到目标区域。

        Args:
            screen: 截图图像。
            screen_name: 屏幕名称。
            area_name: 区域名称。
            binary_threshold: 二值化阈值，默认为127。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行识别

        Returns:
            OperationRoundResult: 匹配结果。
        """
        result = screen_utils.find_area_binary(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            binary_threshold=binary_threshold,
            crop_first=crop_first,
        )
        if result == FindAreaResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        elif result == FindAreaResultEnum.TRUE:
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def scroll_area(
            self,
            screen_name: str | None = None,
            area_name: str | None = None,
            direction: str = 'down',
            start_ratio: float = 0.9,
            end_ratio: float = 0.1,
    ) -> None:
        """在指定区域内滚动屏幕。

        Args:
            screen_name: 屏幕名称。默认为None。
            area_name: 区域名称。默认为None。
            direction: 滚动方向，'down' 表示往下滚（从下往上滑），'up' 表示往上滚（从上往下滑）
            start_ratio: 起始位置比例（距顶部的比例）。默认0.9，即区域底部10%处
            end_ratio: 结束位置比例（距顶部的比例）。默认0.1，即区域顶部10%处
        """
        if screen_name is None or area_name is None:
            return

        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area is None:
            return

        screen_utils.scroll_area(self.ctx, area, direction, start_ratio, end_ratio)

    def round_by_click_area(
            self, screen_name: str, area_name: str, click_left_top: bool = False,
            pre_delay: float = 0.0,
            success_wait: float | None = None, success_wait_round: float | None = None,
            retry_wait: float | None = None, retry_wait_round: float | None = None
    ) -> OperationRoundResult:
        """点击特定区域。

        Args:
            screen_name: 屏幕名称。
            area_name: 区域名称。
            click_left_top: 是否点击左上角。默认为False。
            pre_delay: 点击前等待时间（秒）。默认为0.0秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 点击结果。
        """
        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area is None:
            return self.round_fail(status=f'区域未配置 {area_name}')

        to_click = area.left_top if click_left_top else area.center
        time.sleep(pre_delay)
        click = self.ctx.controller.click(pos=to_click, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key)
        if click:
            self.update_screen_after_operation(screen_name, area_name)
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'点击失败 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click(
        self,
        screen: np.ndarray,
        target_cn: str,
        area: ScreenArea | None = None,
        lcs_percent: float = 0.5,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
        remove_whitespace: bool = False,
    ) -> OperationRoundResult:
        """使用OCR在区域内查找目标文本并点击。

        Args:
            screen: 游戏截图。
            target_cn: 要查找的目标文本。
            area: 要搜索的目标区域。默认为None（搜索整个屏幕）。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            lcs_percent: 文本匹配阈值。默认为0.5。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。
            remove_whitespace: 文本匹配前是否清洗空白字符。默认为False。

        Returns:
            OperationRoundResult: 点击结果。
        """
        if color_range is None and area is not None:
            color_range = area.color_range
        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )
        if remove_whitespace:
            # 移除空白字符，提升文本匹配兼容性
            target_cn = str_utils.remove_whitespace(target_cn)
            # 清理OCR结果字典的键：移除所有键中的空白字符
            # 若清理后出现重复键，后遍历到的键值对会覆盖先遍历到的
            ocr_result_map = {
                str_utils.remove_whitespace(key): val
                for key, val in ocr_result_map.items()
            }

        to_click: Point | None = None
        ocr_result_list: list[str] = []
        mrl_list: list[MatchResultList] = []

        for ocr_result, mrl in ocr_result_map.items():
            if mrl.max is None:
                continue
            ocr_result_list.append(ocr_result)
            mrl_list.append(mrl)

        results = difflib.get_close_matches(gt(target_cn, 'game'), ocr_result_list, n=1)
        if results is None or len(results) == 0:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

        for result in results:
            idx: int = ocr_result_list.index(result)
            ocr_result = ocr_result_list[idx]
            mrl = mrl_list[idx]
            if str_utils.find_by_lcs(gt(target_cn, 'game'), ocr_result, percent=lcs_percent):
                to_click = mrl.max.center
                break

        if to_click is None:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

        if offset is not None:
            to_click = to_click + offset

        time.sleep(pre_delay)
        click = self.ctx.controller.click(to_click)
        if click:
            return self.round_success(target_cn, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(f'点击 {target_cn} 失败', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click_by_priority(
        self,
        target_cn_list: list[str],
        screen: MatLike | None = None,
        ignore_cn_list: list[str] | None = None,
        area: ScreenArea | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """使用OCR按优先级在区域内查找文本并点击。

        Args:
            screen: 游戏截图。
            target_cn_list: 按优先级排序的目标文本列表。
            ignore_cn_list: 要忽略的文本列表。目标列表中的某些元素仅用于防止匹配错误，例如["领取", "已领取"]可以防止"已领取*1"匹配到"领取"，而"已领取"不需要实际匹配。默认为None。
            area: 要搜索的目标区域。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。

        Returns:
            OperationRoundResult: 点击结果。
        """
        if screen is None:
            screen = self.last_screenshot

        if color_range is None and area is not None:
            color_range = area.color_range
        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )

        match_word, match_word_mrl = ocr_utils.match_word_list_by_priority(
            ocr_result_map,
            target_cn_list,
            ignore_list=ignore_cn_list
        )
        if match_word is not None and match_word_mrl is not None and match_word_mrl.max is not None:
            to_click = match_word_mrl.max.center

            if offset is not None:
                to_click = to_click + offset

            time.sleep(pre_delay)
            self.ctx.controller.click(to_click)
            return self.round_success(status=match_word, wait=success_wait, wait_round_time=success_wait_round)

        return self.round_retry(status='未匹配到目标文本', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click_with_action(
        self,
        target_action_list: list[tuple[str, OperationRoundResultEnum]],
        screen: MatLike | None = None,
        area: ScreenArea | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        wait_wait: float | None = None,
        wait_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """使用OCR按优先级查找文本并点击，支持为不同目标指定不同的返回动作。

        Args:
            target_action_list: 目标文本和动作的元组列表。列表顺序决定优先级。
                每个元组为 (目标文本, OperationRoundResultEnum)。
                支持的动作: SUCCESS（进入下一节点）、WAIT（继续当前节点）、RETRY（重试）。
                示例: [('出战', OperationRoundResultEnum.SUCCESS), ('下一步', OperationRoundResultEnum.WAIT)]
            screen: 游戏截图。默认为None（使用 last_screenshot）。
            area: 要搜索的目标区域。默认为None（搜索整个屏幕）。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别。默认为True。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 匹配到 SUCCESS 动作后等待时间（秒）。默认为None。
            success_wait_round: 匹配到 SUCCESS 动作后等待直到轮次时间达到此值。默认为None。
            wait_wait: 匹配到 WAIT 动作后等待时间（秒）。默认为None。
            wait_wait_round: 匹配到 WAIT 动作后等待直到轮次时间达到此值。默认为None。
            retry_wait: 未匹配到任何目标时等待时间（秒）。默认为None。
            retry_wait_round: 未匹配到任何目标时等待直到轮次时间达到此值。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。

        Returns:
            OperationRoundResult: 根据匹配目标返回对应的结果类型。
        """
        if screen is None:
            screen = self.last_screenshot

        if color_range is None and area is not None:
            color_range = area.color_range

        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )

        # 从元组列表构建目标列表和动作映射
        target_cn_list = [target for target, _ in target_action_list]
        action_map = dict(target_action_list)

        match_word, match_word_mrl = ocr_utils.match_word_list_by_priority(
            ocr_result_map,
            target_cn_list,
        )

        if match_word is not None and match_word_mrl is not None and match_word_mrl.max is not None:
            to_click = match_word_mrl.max.center
            if offset is not None:
                to_click = to_click + offset

            time.sleep(pre_delay)
            self.ctx.controller.click(to_click)

            action = action_map.get(match_word, OperationRoundResultEnum.SUCCESS)
            if action == OperationRoundResultEnum.WAIT:
                return self.round_wait(status=match_word, wait=wait_wait, wait_round_time=wait_wait_round)
            elif action == OperationRoundResultEnum.RETRY:
                return self.round_retry(status=match_word, wait=retry_wait, wait_round_time=retry_wait_round)
            else:  # SUCCESS
                return self.round_success(status=match_word, wait=success_wait, wait_round_time=success_wait_round)

        return self.round_retry(status='未匹配到目标文本', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr(
        self,
        screen: np.ndarray,
        target_cn: str,
        area: ScreenArea | None = None,
        lcs_percent: float = 0.5,
        success_wait: float | None = None, success_wait_round: float | None = None,
        retry_wait: float | None = None, retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
    ) -> OperationRoundResult:
        """使用OCR在区域内查找目标文本。

        Args:
            screen: 游戏截图。
            target_cn: 要查找的目标文本。
            area: 要搜索的目标区域。默认为None。
            lcs_percent: 文本匹配阈值。默认为0.5。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。

        Returns:
            OperationRoundResult: 匹配结果。
        """
        if screen_utils.find_by_ocr(self.ctx, screen, target_cn,
                                    lcs_percent=lcs_percent,
                                    area=area, color_range=color_range):
            return self.round_success(target_cn, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_goto_screen(self, screen: np.ndarray | None = None, screen_name: str | None = None,
                             success_wait: float | None = None, success_wait_round: float | None = None,
                             retry_wait: float | None = 1, retry_wait_round: float | None = None,
                             screen_switch_debounce: float = 0, *,
                             current_screen_name: str | None = None) -> OperationRoundResult:
        """从当前屏幕导航到目标屏幕。

        Args:
            screen: 游戏截图。默认为None（将截取新截图）。
            screen_name: 目标屏幕名称。默认为None。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待时间减去当前轮执行时间。默认为None。
            retry_wait: 不成功时等待时间（秒）。默认为1。
            retry_wait_round: 不成功时等待时间减去当前轮执行时间。默认为None。
            screen_switch_debounce: 点击切换按钮后的防抖时间（秒）。默认为0。
            current_screen_name: 已由 check_and_update_current_screen 核验并记录的同帧画面，省略时重新识别。

        Returns:
            OperationRoundResult: 导航结果。
        """
        if screen is None:
            screen = self.last_screenshot

        debounce_source = self._goto_screen_debounce_source
        if screen_switch_debounce <= 0:
            self._goto_screen_debounce_source = None
            self._goto_screen_debounce_start_time = 0
            self._goto_screen_loading = False
            self._goto_screen_loading_start_time = 0
        elif debounce_source is not None and not self._goto_screen_loading:
            source_screen_visible = screen_utils.is_target_screen(
                self.ctx,
                screen,
                screen_name=debounce_source,
            )
            now = time.time()
            in_debounce = now - self._goto_screen_debounce_start_time < screen_switch_debounce
            if in_debounce and source_screen_visible:
                return self.round_wait('等待画面切换', wait=retry_wait, wait_round_time=retry_wait_round)
            if source_screen_visible:
                self._goto_screen_debounce_source = None
                self._goto_screen_debounce_start_time = 0
            else:
                self._goto_screen_loading = True
                self._goto_screen_loading_start_time = now

        if current_screen_name is None:
            current_screen_name = self.check_and_update_current_screen(screen)
        if current_screen_name is None:
            if self._goto_screen_loading:
                loading_time = time.time() - self._goto_screen_loading_start_time
                if loading_time < screen_switch_debounce:
                    return self.round_wait(Operation.STATUS_SCREEN_UNKNOWN, wait=retry_wait,
                                           wait_round_time=retry_wait_round)
                self._goto_screen_debounce_source = None
                self._goto_screen_debounce_start_time = 0
                self._goto_screen_loading = False
                self._goto_screen_loading_start_time = 0
            # 手柄选中标签为黑字黄底，旧版黄字模板可能无法识别过渡经过的训练页。
            # 仅在手册导航中交给完整页签和唯一焦点检查，未知页面不能直接发按键。
            navigate = getattr(self.ctx, 'navigate_background_screen', None)
            if (screen_name.startswith('快捷手册-') and callable(navigate)
                    and getattr(getattr(self.ctx, 'controller', None), 'background_mode', False)):
                result = navigate(self, screen, screen_name, current=None)
                if result is not None:
                    return result
            return self.round_retry(Operation.STATUS_SCREEN_UNKNOWN, wait=retry_wait, wait_round_time=retry_wait_round)
        if self._goto_screen_loading:
            in_debounce = time.time() - self._goto_screen_debounce_start_time < screen_switch_debounce
            if current_screen_name == self._goto_screen_debounce_source and in_debounce:
                self._goto_screen_loading = False
                self._goto_screen_loading_start_time = 0
                return self.round_wait('等待画面切换', wait=retry_wait, wait_round_time=retry_wait_round)
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0
        log.debug(f'当前识别画面 {current_screen_name}')
        navigate = getattr(self.ctx, 'navigate_background_screen', None)
        if (getattr(getattr(self.ctx, 'controller', None), 'background_mode', False) and callable(navigate)
                and (current_screen_name.startswith(('快捷手册', '仓库-')) or current_screen_name == '菜单')):
            result = navigate(self, screen, screen_name, current=current_screen_name)
            if result is not None:
                return result
        if current_screen_name == screen_name:
            return self.round_success(current_screen_name, wait=success_wait, wait_round_time=success_wait_round)

        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        if route is None or not route.can_go:
            return self.round_fail(f'无法从 {current_screen_name} 前往 {screen_name}')

        from_area = route.node_list[0].from_area
        if (getattr(getattr(self.ctx, 'controller', None), 'background_mode', False)
                and from_area in ('按钮-返回', '返回')):
            # Unity menus may accept window-message clicks without changing screen. A
            # verified route back action must use the controller in background mode.
            from src.controls.gamepad import press as pad
            if not pad(self.ctx, 'b'):
                return self.round_retry('手柄返回未送达，等待重试', wait=retry_wait,
                                         wait_round_time=retry_wait_round)
            return self.round_wait(f'{current_screen_name} 手柄返回，等待{route.node_list[0].to_screen}',
                                   wait=retry_wait, wait_round_time=retry_wait_round)

        result = self.round_by_find_and_click_area(screen, current_screen_name, from_area)
        if result.is_success:
            if screen_switch_debounce > 0:
                self._goto_screen_debounce_source = current_screen_name
                self._goto_screen_debounce_start_time = time.time()
            self.ctx.screen_loader.update_current_screen_name(route.node_list[0].to_screen)
            return self.round_wait(result.status, wait=retry_wait, wait_round_time=retry_wait_round)
        else:
            return self.round_retry(result.status, wait=retry_wait, wait_round_time=retry_wait_round)

    def update_screen_after_operation(self, screen_name: str, area_name: str) -> None:
        """点击某个区域后尝试更新当前画面。

        Args:
            screen_name: 屏幕名称。
            area_name: 区域名称。
        """
        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area.goto_list is not None and len(area.goto_list) > 0:
            self.ctx.screen_loader.update_current_screen_name(area.goto_list[0])

    def check_and_update_current_screen(
        self,
        screen: np.ndarray | None = None,
        screen_name_list: list[str] | None = None,
        crop_first: bool = True,
    ) -> str | None:
        """
        识别当前画面的名称并保存起来。

        Args:
            screen: 游戏截图。默认为None。
            screen_name_list: 传入时只判断这里的画面。默认为None。
            crop_first: 是否先裁剪再进行文本识别

        Returns:
            str: 画面名称。
        """
        if screen is None:
            screen = self.last_screenshot
        current_screen_name = screen_utils.get_match_screen_name(
            self.ctx,
            screen,
            screen_name_list=screen_name_list,
            crop_first=crop_first,
        )
        self.ctx.screen_loader.update_current_screen_name(current_screen_name)
        return current_screen_name

    def check_screen_with_can_go(self, screen: np.ndarray, screen_name: str) -> tuple[str, bool]:
        """识别当前画面的名称并判断能否前往目标画面。

        Args:
            screen: 游戏截图。
            screen_name: 目标画面名称。

        Returns:
            tuple[str, bool]: 当前画面名称和能否前往目标画面。
        """
        current_screen_name = self.check_and_update_current_screen(screen)
        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        can_go = current_screen_name == screen_name or (route is not None and route.can_go)
        return current_screen_name, can_go

    def check_current_can_go(self, screen_name: str) -> bool:
        """判断当前画面能否前往目标画面（需要已识别当前画面）。

        Args:
            screen_name: 目标画面名称。

        Returns:
            bool: 能否前往目标画面。
        """
        current_screen_name = self.ctx.screen_loader.current_screen_name
        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        return route is not None and route.can_go

    @property
    def previous_node(self) -> NodeStateProxy:
        """
        获取一个代理对象，用于安全地访问上一个节点的执行状态和结果。

        在节点的执行函数中，可以通过 `self.previous_node` 来获取前一个节点的信息，
        这对于根据上一步的结果来决定当前步骤的行为非常有用。

        Returns:
            NodeStateProxy: 一个包含上一个节点状态和结果的代理对象。

        Example:
            @operation_node(name='处理节点')
            def process_node(self) -> OperationRoundResult:
                # 检查上一个节点是否成功，并且状态是'前置完成'
                if self.previous_node.is_success and self.previous_node.status == '前置完成':
                    print(f'来自节点: {self.previous_node.name}')
                    # 使用上一个节点返回的数据
                    prev_data = self.previous_node.data
                    # ... 进行处理 ...
                return self.round_success()
        """
        return NodeStateProxy(self._previous_node, self._previous_round_result)

    @property
    def current_node(self) -> NodeStateProxy:
        """获取当前执行的节点的代理对象。

        Returns:
            NodeStateProxy: 一个包含当前节点的代理对象。
        """
        return NodeStateProxy(self._current_node)
