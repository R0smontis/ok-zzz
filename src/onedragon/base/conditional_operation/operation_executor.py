# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/conditional_operation/operation_executor.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from threading import Lock

from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.controller.input_guard import execution_input_guard
from onedragon.utils import thread_utils
from onedragon.utils.log_utils import log

# _run 与 _execute_op 必须使用独立线程池，避免父任务在 _run 中同步等待子任务时占满同一池造成自饿死死锁。
_od_op_runner_executor = ThreadPoolExecutor(thread_name_prefix='_od_op_runner_executor', max_workers=4)
_od_op_task_executor = ThreadPoolExecutor(thread_name_prefix='_od_op_task_executor', max_workers=4)


class OperationExecutor:

    def __init__(
        self,
        op_list: list[AtomicOp],
        trigger_time: float,
        input_guard=None,
    ):
        """
        指令执行器 用于管理如何执行/终止一串指令
        """
        self.op_list: list[AtomicOp] = op_list
        self.trigger_time: float = trigger_time  # 触发时间
        self.input_guard = input_guard

        self.running: bool = False
        self._generation = 0
        self._current_op: AtomicOp | None = None  # 已经开始执行的指令
        self._async_ops: list[AtomicOp] = []  # 已执行完但仍需在停止时释放的操作
        self._op_lock: Lock = Lock()

    def run_async(self) -> Future:
        """
        异步执行
        :return:
        """
        with self._op_lock:
            if self.running:
                raise RuntimeError('指令执行器已在运行')
            self._generation += 1
            generation = self._generation
            self.running = True

        def not_started():
            # 提交失败或排队时取消，不会进入 _run 的 finally。
            with self._op_lock:
                if generation == self._generation:
                    self.running = False

        try:
            future = _od_op_runner_executor.submit(self._run, generation)
        except RuntimeError:
            not_started()
            raise

        def on_done(done):
            if done.cancelled():
                not_started()
            else:
                thread_utils.handle_future_result(done)

        future.add_done_callback(on_done)
        return future

    def _run(self, generation=None) -> bool:
        """只有本轮指令全部正常执行才返回 True。"""
        if generation is None:
            generation = self._generation

        def active():
            return self.running and generation == self._generation

        def allowed():
            if not active():
                return False
            return self.input_guard is None or (self.input_guard() and active())

        completed = False
        try:
            for op in self.op_list:
                if not allowed():
                    return False
                future = _od_op_task_executor.submit(self._execute_op, op, active, allowed)
                # 不能因指令阻塞而占住调度线程。即使提交时已完成，也必须读取结果。
                while not future.done():
                    if not active():
                        return False
                    try:
                        future.exception(timeout=0.05)
                    except TimeoutError:
                        continue
                if not future.result():
                    return False

                with self._op_lock:
                    if not active():
                        return False
                    self._current_op = None
                    if op.async_op:
                        self._async_ops.append(op)
            completed = True
        finally:
            with self._op_lock:
                if not active():
                    completed = False
                else:
                    self.running = False
                    if not completed:
                        self._stop_ops()
        return completed

    def _execute_op(self, op, active, allowed) -> bool:
        if not allowed():
            return False
        token = execution_input_guard.set(allowed)
        try:
            with self._op_lock:
                if not active():
                    return False
                self._current_op = op
            op.execute()
            return True
        finally:
            execution_input_guard.reset(token)

    def _stop_ops(self) -> None:
        """调用方持有 _op_lock。单个指令清理失败不能阻止其它长按释放。"""
        if self._current_op is not None:
            self._stop_op(self._current_op)
            self._current_op = None
        for op in self._async_ops:
            self._stop_op(op)
        self._async_ops.clear()

    @staticmethod
    def _stop_op(op: AtomicOp) -> None:
        try:
            op.stop()
        except Exception:
            log.error('停止指令 %s 失败', op.op_name, exc_info=True)

    def stop(self) -> bool:
        """
        停止运行
        :return: 停止前是否已经完成所有指令了
        """
        with self._op_lock:
            finished = not self.running
            self.running = False
            self._stop_ops()
            return finished

    @staticmethod
    def after_app_shutdown() -> None:
        """
        整个脚本运行结束后的清理
        """
        _od_op_runner_executor.shutdown(wait=False, cancel_futures=True)
        _od_op_task_executor.shutdown(wait=False, cancel_futures=True)
