# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/auto_battle/atomic_op/btn_quick_assist.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from onedragon.base.conditional_operation.operation_def import OperationDef
from zzz_od.auto_battle.atomic_op.btn_common import TimedButton

if TYPE_CHECKING:
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext


class AtomicBtnQuickAssist(TimedButton):

    OP_NAME: ClassVar[str] = '按键-快速支援'

    def __init__(self, ctx: AutoBattleContext, op_def: OperationDef):
        super().__init__(ctx, op_def, self.OP_NAME, needs_reserve=True)

    def _invoke(self) -> bool | None:
        return self.ctx.quick_assist()
