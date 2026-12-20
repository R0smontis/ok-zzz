# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/operation/wait_normal_world.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


def wait_world_round(op: ZOperation, *, check_once: bool = False) -> OperationRoundResult:
    """在调用节点的当前帧判断是否落地，加载中由该节点负责重试。"""
    world_screens = ['大世界-普通', '大世界-勘域']
    current = op.check_and_update_current_screen(op.last_screenshot, screen_name_list=world_screens)
    if current in world_screens:
        return op.round_success(status=current)

    result = op.round_by_find_area_binary(op.last_screenshot, '大世界', '信息')
    if result.is_success:
        return op.round_success(result.status)

    result = op.round_by_find_area(op.last_screenshot, '大世界', '星期')
    if result.is_success:
        return op.round_success(result.status)

    if check_once:
        return op.round_fail('未到达大世界')
    return op.round_retry('未到达大世界', wait=1)


class WaitNormalWorld(ZOperation):

    def __init__(self, ctx: ZContext, check_once: bool = False):
        """
        等待大世界画面的加载 有超时时间的设置
        :param ctx:
        :param check_once: 只检测一次，直接返回上级
        """
        self.check_once = check_once
        ZOperation.__init__(self, ctx,
                            op_name=gt('等待大世界画面')
                            )

    @operation_node(name='画面识别', is_start_node=True, node_max_retry_times=60)
    def check_screen(self) -> OperationRoundResult:
        return wait_world_round(self, check_once=self.check_once)
