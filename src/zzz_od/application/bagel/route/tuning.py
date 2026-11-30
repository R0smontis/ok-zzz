# -*- coding: utf-8 -*-
"""前台键鼠与后台手柄各自的转向死区和碎步时长。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..defs import pad_driven
from .input_worker import TURN_DEADBAND, TURN_DEADBAND_FAST

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


@dataclass(frozen=True)
class InputTuning:
    turn_deadband: float
    """停车转向的目标死区（度）。"""
    turn_deadband_fast: float
    """巡航修正与电梯对准的目标死区（度）。"""
    small_step_press: float
    """碎步单次按压时长（秒）。两次短按之间的停顿由 ``STEP_REST_SECONDS`` 管。"""


# 键鼠实测按 0.05、0.08 秒每步都约 0.4px，0.12 秒约 0.8px；0.10 秒落在两档之间，
# 尚未单独标定，按线性推算约 0.6px。
FOREGROUND = InputTuning(
    turn_deadband=TURN_DEADBAND, turn_deadband_fast=TURN_DEADBAND_FAST, small_step_press=0.10,
)

# 3024×1898 客户区、后台 Xbox 手柄、雅努斯常规一局内各 10 次的实测：
# 右摇杆 30 ms 脉冲平均转 3.1°（2.0–5.5°），更小的修正只会来回过冲，死区取它的 1.5 倍与 2.5 倍；
# 左摇杆 50/100/200/500 ms 平均位移 0.7/1.6/2.1/6.8 地图像素（定位精度 1px），
# 0.10 秒一步已接近 ``BOX_WAIT_RADIUS``，碎步改用 0.05 秒。
BACKGROUND = InputTuning(turn_deadband=7.9, turn_deadband_fast=4.7, small_step_press=0.05)


def tuning_for(ctx: ZContext) -> InputTuning:
    return BACKGROUND if pad_driven(ctx) else FOREGROUND
