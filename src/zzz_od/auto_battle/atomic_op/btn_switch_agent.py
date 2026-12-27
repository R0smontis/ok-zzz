# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/auto_battle/atomic_op/btn_switch_agent.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from onedragon.base.conditional_operation.operation_def import OperationDef
from zzz_od.auto_battle.atomic_op.btn_common import TimedButton

if TYPE_CHECKING:
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext


class AtomicBtnSwitchAgent(TimedButton):

    OP_NAME: ClassVar[str] = '按键-切换角色'

    def __init__(self, ctx: AutoBattleContext, op_def: OperationDef):
        self.agent_name: str = op_def.original_data.get('agent_name')
        if self.agent_name is None:
            raise ValueError('未指定代理人名称 agent_name为空')

        super().__init__(ctx, op_def, f'{self.OP_NAME} {self.agent_name}', needs_reserve=True)

    def _invoke(self) -> bool | None:
        return self.ctx.switch_by_name(self.agent_name)
