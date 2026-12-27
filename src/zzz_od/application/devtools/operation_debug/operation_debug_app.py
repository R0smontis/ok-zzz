# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/devtools/operation_debug/operation_debug_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.conditional_operation.atomic_op import AtomicOp
from onedragon.base.conditional_operation.loader import ConditionalOperatorLoader
from onedragon.base.conditional_operation.operation_def import OperationDef
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.log_utils import log
from zzz_od.application.battle_assistant.battle_assistant_input_mode import (
    apply_battle_assistant_input_mode,
)
from zzz_od.application.devtools.operation_debug import operation_debug_const
from zzz_od.application.devtools.operation_debug.operation_debug_config import (
    OperationDebugConfig,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext


class OperationDebugApp(ZApplication):

    """指令调试:开发工具,加载并执行指令序列用于调试。非玩法。"""

    def __init__(self, ctx: ZContext):
        """
        识别后进行闪避
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=operation_debug_const.APP_ID,
            op_name=operation_debug_const.APP_NAME,
        )

        self.ops: list[AtomicOp] = []
        self._held: set[AtomicOp] = set()
        self.op_idx: int = 0
        self.config: OperationDebugConfig | None = None

    def _get_config(self) -> OperationDebugConfig:
        if self.config is not None:
            return self.config
        self.config = self.ctx.run_context.get_config(
            app_id=operation_debug_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        return self.config

    @operation_node(name='手柄检测', is_start_node=True)
    def check_gamepad(self) -> OperationRoundResult:
        """
        检测手柄
        :return:
        """
        success, status = apply_battle_assistant_input_mode(self.ctx)
        return self.round_success(status=status) if success else self.round_fail(status=status)

    @node_from(from_name='手柄检测')
    @operation_node(name='加载动作指令')
    def load_op(self) -> OperationRoundResult:
        """
        加载战斗指令
        :return:
        """
        self.ops = []
        self.op_idx = 0
        template_name = self._get_config().operation_template

        try:
            # 直接加载操作模板文件
            template_data = ConditionalOperatorLoader.load_yaml_config(
                sub_dir=['auto_battle_operation'],
                template_name=template_name,
                read_from_merged=False
            )

            # 从模板数据中提取操作
            operations = template_data.get('operations', [])
            if len(operations) == 0:
                return self.round_fail('操作模板中没有找到可执行的操作')

            # 创建一个 ConditionalOperatorLoader 实例来处理模板展开
            loader = ConditionalOperatorLoader(
                sub_dir=['auto_battle_operation'],
                template_name=template_name,
                operation_template_sub_dir=['auto_battle_operation'],
                state_handler_template_sub_dir=['auto_battle_state_handler'],
                read_from_merged=False
            )

            ops = []
            for operation_data in operations:
                operation_def = OperationDef(operation_data)
                # 使用 load_template_for_operation 来递归展开所有模板引用
                expanded_operations = loader.load_template_for_operation(
                    operation_def, set()
                )
                for expanded_op in expanded_operations:
                    ops.append(self.ctx.auto_battle_context.atomic_op_factory.get_atomic_op(expanded_op))

            if not ops:
                return self.round_fail('指令模板展开后没有可执行的操作')
            self.ops = ops
            return self.round_success()
        except Exception:
            log.error('指令模板加载失败', exc_info=True)
            return self.round_fail(f'指令模板加载失败：{template_name}')

    @node_from(from_name='加载动作指令')
    @operation_node(name='执行指令')
    def run_operations(self) -> OperationRoundResult:
        """
        执行指令
        :return:
        """
        if not 0 <= self.op_idx < len(self.ops):
            return self.round_fail('指令列表为空或执行位置无效')
        op = self.ops[self.op_idx]
        # 旧按键指令有的没有返回值。以战斗上下文实际拒绝的次数为准。
        counts = self.ctx.auto_battle_context.action_counts
        skipped = counts.snapshot()['skipped']
        if op.async_op:
            self._held.add(op)
        try:
            sent = op.execute()
        except Exception:
            log.error('指令执行失败：%s', op.op_name, exc_info=True)
            return self.round_fail(f'指令执行失败：{op.op_name}')
        if sent is False or counts.snapshot()['skipped'] != skipped:
            return self.round_fail(f'指令未送达：{op.op_name}')
        self.op_idx += 1
        if self.op_idx == len(self.ops):
            if not self._get_config().repeat_enabled:
                return self.round_success()
            self.op_idx = 0
        return self.round_wait()

    def _release_held(self) -> None:
        while self._held:
            op = self._held.pop()
            try:
                op.stop()
            except Exception:
                log.error('指令按键释放失败：%s', op.op_name, exc_info=True)

    def handle_pause(self) -> None:
        self._release_held()

    def after_operation_done(self, result):
        self._release_held()
        super().after_operation_done(result)
