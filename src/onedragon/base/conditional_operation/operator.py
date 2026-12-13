# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/conditional_operation/operator.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
from abc import abstractmethod
from concurrent.futures import Future, ThreadPoolExecutor
from functools import cached_property
from threading import Condition, Lock

from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.conditional_operation.execution_info import ExecutionInfo
from onedragon.base.conditional_operation.loader import ConditionalOperatorLoader
from onedragon.base.conditional_operation.operation_def import OperationDef
from onedragon.base.conditional_operation.operation_executor import (
    OperationExecutor,
)
from onedragon.base.conditional_operation.scene import Scene
from onedragon.base.conditional_operation.state_record_service import (
    StateRecordService,
    state_update_generation,
)
from onedragon.base.conditional_operation.state_recorder import StateRecord
from onedragon.base.debug.debug_trace_bus import (
    DebugTraceBus,
    DecisionTraceItem,
    TimelineTraceItem,
)
from onedragon.thread.atomic_int import AtomicInt
from onedragon.utils import thread_utils
from onedragon.utils.log_utils import log

# 当前运行的场景一个 打断的新场景一个 处理事件更新状态一个
_od_conditional_op_executor = ThreadPoolExecutor(thread_name_prefix='od_conditional_op', max_workers=4)


class ConditionalOperator(ConditionalOperatorLoader):

    def __init__(
        self,
        sub_dir: list[str],
        template_name: str,
        operation_template_sub_dir: list[str],
        state_handler_template_sub_dir: list[str],
        state_record_service: StateRecordService,
        read_from_merged: bool = True,
    ):
        ConditionalOperatorLoader.__init__(
            self,
            sub_dir=sub_dir,
            template_name=template_name,
            operation_template_sub_dir=operation_template_sub_dir,
            state_handler_template_sub_dir=state_handler_template_sub_dir,
            read_from_merged=read_from_merged,
        )
        self.state_record_service: StateRecordService = state_record_service

        self.trigger_2_scene: dict[str, Scene] = {}  # 需要状态触发的场景处理
        self.normal_scene: Scene | None = None  # 不需要状态触发的场景处理
        self.last_trigger_time: dict[int, float] = {}  # 各场景最后一次的触发时间

        self.is_running: bool = False  # 整体是否正在运行
        self.current_execution_info: ExecutionInfo | None = None  # 当前的执行信息
        self.running_executor: OperationExecutor | None = None  # 正在运行的任务
        self.running_executor_cnt: AtomicInt = AtomicInt()  # 当前任务占用主循环时为 1

        self._inited: bool = False
        self._task_lock: Lock = Lock()
        self._run_generation = 0

    def init(self) -> None:
        """
        完整的初始化流程 可重复调用
        """
        self.dispose()
        self.scenes.clear()
        self.load()
        self.build()
        self.state_record_service.register_operator(self)

        self._inited = True

    def build(self) -> None:
        """
        根据配置数据 构建操作器
        需要先调用  self.load() 加载配置文件
        """
        self.dispose()  # 先把旧的清除掉
        self.__dict__.pop('usage_states', None)
        self.trigger_2_scene = {}
        self.normal_scene = None
        self.last_trigger_time = {}

        for scene in self.scenes:
            scene.build(
                state_recorder_getter=self.state_record_service.get_state_recorder,
                op_getter=self.get_atomic_op,
            )
            if len(scene.triggers) > 0:
                for trigger in scene.triggers:
                    self.trigger_2_scene[trigger] = scene
            else:
                self.normal_scene = scene

    def dispose(self) -> None:
        """
        销毁操作器
        """
        self._inited = False
        self.stop_running()
        self.state_record_service.unregister_operator(self)

    @abstractmethod
    def get_atomic_op(self, op_def: OperationDef) -> AtomicOp:
        """
        获取原子操作 由具体子类实现
        """
        pass

    def start_running_async(self) -> bool:
        """
        异步开始运行
        :return:
        """
        with self._task_lock:
            if not self._inited:
                log.error('未完成初始化 无法运行')
                return False
            if self.is_running:
                return False

            self._run_generation += 1
            generation = self._run_generation
            self.last_trigger_time.clear()
            self.is_running = True

            if self.normal_scene is None:
                return True
            try:
                future = _od_conditional_op_executor.submit(self._normal_scene_loop, generation)
            except RuntimeError:
                self.is_running = False
                raise

        # 已完成的 Future 会同步执行回调，必须在锁外注册。
        future.add_done_callback(lambda done: self._on_normal_scene_done(done, generation))
        return True

    def _on_normal_scene_done(self, future: Future, generation: int) -> None:
        with self._task_lock:
            # 正常停止已切换轮次。异常退出或取消时也必须允许再次启动。
            if generation == self._run_generation:
                self.is_running = False
                self._stop_running_task()
        if not future.cancelled():
            thread_utils.handle_future_result(future)

    @cached_property
    def _cooldown(self) -> Condition:
        return Condition(self._task_lock)

    def _normal_scene_loop(self, generation) -> None:
        """
        主循环
        :return:
        """
        normal_scene_id = id(self.normal_scene)
        while self.is_running and generation == self._run_generation:
            permission = getattr(self, 'execution_allowed', None)
            if permission is not None and not permission():
                time.sleep(0.02)
                continue
            if self.running_executor_cnt.get() > 0:
                # 有其它场景在运行 等待
                time.sleep(0.02)
                continue

            future: Future | None = None

            # 上锁后确保运行状态不会被篡改
            with self._task_lock:
                if not self.is_running or generation != self._run_generation:
                    # 已经被stop_running中断了 不继续
                    break
                if self.running_executor_cnt.get() > 0:
                    continue

                trigger_time = time.time()
                last_trigger_time = self.last_trigger_time.get(normal_scene_id, 0)
                past_time = trigger_time - last_trigger_time
                if past_time < self.normal_scene.interval_seconds:
                    # wait 释放 _task_lock，停止时唤醒，避免旧循环占住实时事件线程池。
                    self._cooldown.wait(self.normal_scene.interval_seconds - past_time)
                    continue

                new_execution_info = self.normal_scene.match_execution(trigger_time)
                if new_execution_info is not None:
                    log.debug(f'当前场景 主循环 当前条件 {new_execution_info.expr_display}')
                    new_execution_info.priority = self.normal_scene.priority
                    self._emit_debug_decision(
                        trigger="主循环",
                        expression=new_execution_info.expr_display,
                        status="MATCHED",
                        execution_info=new_execution_info,
                    )

                    executor, future = self._start_task(new_execution_info, trigger_time, normal_scene_id)

            if future is not None:
                # 已经完成的 Future 会同步调用回调，回调需要获取 _task_lock。
                future.add_done_callback(lambda done, task=executor: self._on_task_done(done, generation, task))

            time.sleep(0.02)

    def _trigger_scene(self, state_name: str, generation=None) -> None:
        """
        触发对应的场景
        :param state_name: 触发的状态
        :return:
        """
        # 上锁后确保运行状态不会被篡改
        with self._task_lock:
            if not self.is_running or (generation is not None and generation != self._run_generation):
                # 已经被stop_running中断了 不继续
                return
            scene = self.trigger_2_scene.get(state_name)
            if scene is None:
                return
            trigger_scene_id = id(scene)

            permission = getattr(self, 'execution_allowed', None)
            if permission is not None and not permission():
                return

            trigger_time: float = time.time()  # 这里不应该使用事件发生时间 而是应该使用当前的实际操作时间
            last_trigger_time = self.last_trigger_time.get(trigger_scene_id, 0)
            if trigger_time - last_trigger_time < scene.interval_seconds:  # 冷却时间没过 不触发
                return

            new_execution_info = scene.match_execution(trigger_time)
            # 若new_execution_info为空，即无匹配state，则不打断当前运行
            if new_execution_info is None:
                return
            new_execution_info.priority = scene.priority

            if self.running_executor is not None and self.running_executor.running:
                old_priority = self.current_execution_info.priority
                new_priority = new_execution_info.priority
                if old_priority is not None and (new_priority is None or new_priority <= old_priority):
                    return

            log.debug(f'当前场景 {state_name} 当前条件 {new_execution_info.expr_display}')
            self._emit_debug_decision(
                trigger=state_name,
                expression=new_execution_info.expr_display,
                status="TRIGGERED",
                execution_info=new_execution_info,
            )

            new_execution_info.trigger = state_name
            generation = self._run_generation
            executor, future = self._start_task(new_execution_info, trigger_time, trigger_scene_id)

        future.add_done_callback(lambda done: self._on_task_done(done, generation, executor))

    def _start_task(self, info: ExecutionInfo, trigger_time: float, scene_id: int) -> tuple[OperationExecutor, Future]:
        """持有 _task_lock 替换任务。上一个任务即使已完成，也可能仍有长按。"""
        self._stop_running_task()
        executor = OperationExecutor(info.op_list, trigger_time, input_guard=self._make_input_guard())
        future = executor.run_async()
        self.current_execution_info = info
        self.running_executor = executor
        self.running_executor_cnt.set(1)
        self.last_trigger_time[scene_id] = trigger_time
        return executor, future

    def stop_running(self) -> None:
        """
        停止执行
        :return:
        """
        # 上锁后停止 上锁后确保运行状态不会被篡改
        with self._task_lock:
            self.is_running = False
            self._run_generation += 1
            self._cooldown.notify_all()
            self._stop_running_task()

    def _make_input_guard(self):
        generation = self._run_generation
        factory = getattr(self, 'execution_guard_factory', None)
        guard = factory() if factory is not None else None
        return lambda: self.is_running and generation == self._run_generation and (guard is None or guard())

    def _stop_running_task(self) -> None:
        """
        停止正在运行的任务
        调用这个函数的地方都使用了 self._task_lock 锁
        :return:
        """
        if self.running_executor is not None:
            executor = self.running_executor
            self.running_executor = None
            self.current_execution_info = None
            self.running_executor_cnt.set(0)
            executor.stop()

    def _on_task_done(self, future: Future, generation=None, executor: OperationExecutor | None = None) -> None:
        """成功、失败或取消都释放调度位，已被替换的任务不能释放新任务的调度位。"""
        with self._task_lock:
            if generation is not None and generation != self._run_generation:
                return
            if executor is not None and executor is not self.running_executor:
                return
            self.running_executor_cnt.set(0)

    @cached_property
    def usage_states(self) -> set[str]:
        """
        获取使用的状态 需要init之后使用
        Returns:
            set[str]: 当前操作器所用到的全部状态
        """
        states: set[str] = set()
        if self.normal_scene is not None:
            states = states.union(self.normal_scene.usage_states)
        if self.trigger_2_scene is not None:
            for event_id, scene in self.trigger_2_scene.items():
                states.add(event_id)
                states = states.union(scene.usage_states)
        return states

    def batch_update_states(self, state_records: list[StateRecord]) -> None:
        """
        批量更新多个状态后的回调
        然后看是否需要触发对应的场景 清除状态的不进行触发
        只触发优先级最高的一个
        多个相同优先级时 随机触发一个
        没有场景需要触发时 判断是否符合当前运行指令的打断 如果符合 则打断
        :param state_records: 状态记录列表
        :return:
        """
        generation = state_update_generation.get(self._run_generation)
        if not self.is_running or generation != self._run_generation:
            return

        top_priority_scene: Scene | None = None
        top_priority_state: str | None = None

        for state_record in state_records:
            state_name = state_record.state_name
            state_recorder = self.state_record_service.get_state_recorder(state_name)
            if state_recorder is None:
                continue
            if state_record.is_clear:
                continue

            # 找优先级最高的场景
            scene = self.trigger_2_scene.get(state_name)
            if scene is None:
                continue

            replace = False
            if top_priority_scene is None or top_priority_scene.priority is None:
                replace = True
            elif scene.priority is None:  # 可随意打断
                pass
            elif scene.priority > top_priority_scene.priority:  # 新触发场景优先级更高
                replace = True

            if replace:
                top_priority_scene = scene
                top_priority_state = state_name

        # 触发具体的场景 由自己的线程处理
        if top_priority_state is not None:
            future: Future = _od_conditional_op_executor.submit(self._trigger_scene, top_priority_state, generation)
            future.add_done_callback(thread_utils.handle_future_result)
        else:
            # 没有场景需要触发 看是否需要打断当前操作
            with self._task_lock:
                if not self.is_running or generation != self._run_generation:
                    return
                interrupt: bool = False
                if (self.running_executor is not None and self.running_executor.running
                        and self.current_execution_info.interrupt_cal_tree is not None):
                    now = time.time()
                    if self.current_execution_info.interrupt_cal_tree.in_time_range(now):
                        interrupt = True
                        log.debug('复合中断条件满足，执行中断')
                if interrupt:
                    self._stop_running_task()
                    self._emit_debug_timeline(
                        category="decision",
                        title="触发中断",
                        detail="复合中断条件满足",
                        level="WARNING",
                    )

    def _emit_debug_decision(
        self,
        trigger: str,
        expression: str,
        status: str,
        execution_info: ExecutionInfo,
    ) -> None:
        from src.diagnostics.recorder import recorder, record_event
        if recorder.active:
            record_event('battle_decision', trigger=trigger, expression=expression, status=status,
                         operations=self._op_list_summary(execution_info))
        bus = self._get_debug_trace_bus()
        if bus is None or not bus.enabled:
            return

        op_name = self._op_list_summary(execution_info)
        bus.add_decision(
            DecisionTraceItem(
                source=self.__class__.__name__,
                trigger=trigger,
                expression=expression,
                operation=op_name,
                status=status,
            )
        )
        bus.add_timeline(
            TimelineTraceItem(
                category="decision",
                title=trigger,
                detail=f"{expression} -> {op_name} [{status}]",
                level="INFO",
            )
        )

    def _emit_debug_timeline(
        self,
        category: str,
        title: str,
        detail: str,
        level: str,
    ) -> None:
        bus = self._get_debug_trace_bus()
        if bus is None or not bus.enabled:
            return
        bus.add_timeline(
            TimelineTraceItem(
                category=category,
                title=title,
                detail=detail,
                level=level,
            )
        )

    @staticmethod
    def _op_list_summary(execution_info: ExecutionInfo) -> str:
        names = [getattr(op, "op_name", "-") for op in execution_info.op_list[:3]]
        if len(execution_info.op_list) > 3:
            names.append("...")
        return " | ".join(str(i) for i in names) if names else "-"

    def _get_debug_trace_bus(self) -> DebugTraceBus | None:
        """从当前或嵌套上下文获取调试 trace 总线。"""
        owner = getattr(self, "ctx", None)
        if owner is not None:
            if hasattr(owner, "debug_trace_bus"):
                return owner.debug_trace_bus
            nested = getattr(owner, "ctx", None)
            if nested is not None and hasattr(nested, "debug_trace_bus"):
                return nested.debug_trace_bus
        return None

    @staticmethod
    def after_app_shutdown() -> None:
        """
        整个脚本运行结束后的清理
        """
        _od_conditional_op_executor.shutdown(wait=False, cancel_futures=True)
