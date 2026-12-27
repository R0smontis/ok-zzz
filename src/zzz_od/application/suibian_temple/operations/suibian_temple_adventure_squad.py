# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_adventure_squad.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.geometry.point import Point
from onedragon.base.operation.application import application_const
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from src.navigation.common import bump, norm_text, ocr_rows
from zzz_od.application.suibian_temple.operations.suibian_temple_adventure_dispatch import (
    SuibianTempleAdventureDispatch,
    SuibianTempleAdventureDispatchDuration,
)
from zzz_od.application.suibian_temple.suibian_temple_config import (
    SuibianTempleAdventureMission,
    SuibianTempleConfig,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTempleAdventureSquad(ZOperation):

    def __init__(
        self,
        ctx: ZContext,
        claim: bool = True,
        dispatch: bool = True,
    ):
        """
        随便观 - 游历

        需要在随便观主界面时候调用，完成后返回随便观主界面

        操作步骤
        0. 前往游历画面
        1. 如果进行收获，则点击游历小队；否则跳到4
        2. 点击游历完成，如果有的话
            2.1. 点击 可收获 -> 确认
            2.2. 返回第1步。收获地点与配置的派遣地点可能不同。
        3. 没有游历完成了，返回到游历的主界面
        4. 如果进行派遣 则进入5；否则进入6
        5. 点击 可派遣小队，如果有的话
            5.1. 执行派遣op
        6. 返回随便观
        Args:
            ctx: 上下文
        """
        ZOperation.__init__(
            self, ctx, op_name=f"{gt('随便观', 'game')} {gt('游历', 'game')}"
        )

        self.claim: bool = claim  # 是否收获
        self.config: SuibianTempleConfig = self.ctx.run_context.get_config(
            app_id='suibian_temple',
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.dispatch = dispatch and self.config.adventure_dispatch_enabled
        self.duration = None
        self.missions: dict[str, int] = {}
        if self.dispatch:
            self.duration = SuibianTempleAdventureDispatchDuration.__members__.get(str(self.config.adventure_duration))
            for key in (self.config.adventure_mission_1, self.config.adventure_mission_2,
                        self.config.adventure_mission_3, self.config.adventure_mission_4):
                mission = SuibianTempleAdventureMission.__members__.get(str(key))
                if mission:
                    location, level = mission.value.rsplit('-', 1)
                    self.missions.setdefault(location, int(level))
        self.current_mission_idx = -1

    def execute(self):
        if self.dispatch and (not self.missions or self.duration is None):
            return self.op_fail('未配置有效的游历地点或时长')
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow, adventure_step
            return SuibianPadFlow(self.ctx, self.op_name, adventure_step, claim=self.claim,
                                  dispatch=self.dispatch, duration=str(self.duration), missions=self.missions).execute()
        return ZOperation.execute(self)

    @operation_node(name='前往游历', is_start_node=True)
    def goto_adventure(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(
            self.last_screenshot, '随便观-入口', '按钮-游历',
            success_wait=1, retry_wait=1,
            until_not_find_all=[('随便观-入口', '按钮-游历')]
        )

    @node_from(from_name='前往游历')
    @node_from(from_name='点击确认', status='确认')
    @operation_node(name='点击游历小队')
    def click_squad_team(self) -> OperationRoundResult:
        if not self.claim:
            return self.round_success(status='跳过收获')
        if bump(self, '_claim_attempts', 6):
            return self.round_fail('游历收获未生效')

        target_cn_list: list[str] = [
            '游历小队',
        ]
        return self.round_by_ocr_and_click_by_priority(target_cn_list, success_wait=1, retry_wait=1)

    @node_from(from_name='点击游历小队', status='游历小队')
    @operation_node(name='点击游历完成')
    def click_finish(self) -> OperationRoundResult:
        target_cn_list: list[str] = [
            '游历完成',
            '游历小队',
        ]
        return self.round_by_ocr_and_click_by_priority(target_cn_list, success_wait=1, retry_wait=1)

    @node_from(from_name='点击游历完成', status='游历完成')
    @operation_node(name='点击可收获')
    def click_claim(self) -> OperationRoundResult:
        rows = ocr_rows(self, self.last_screenshot)
        buttons = [r for r in rows if norm_text(r.data) == '可收获' and r.center.x > 1360 and r.center.y > 850]
        if len(buttons) != 1 or any('提前收获' in norm_text(r.data) for r in rows):
            return self.round_retry('等待游历完成', wait=.6)
        if self.ctx.controller.click(buttons[0].center) is False:
            return self.round_fail('游历收获未送达')
        return self.round_success(status='可收获', wait=1)

    @node_from(from_name='点击可收获', status='可收获')
    @operation_node(name='点击确认')
    def click_confirm(self) -> OperationRoundResult:
        rows = ocr_rows(self, self.last_screenshot)
        buttons = [r for r in rows if norm_text(r.data) == '确认']
        if len(buttons) != 1 or not any(norm_text(r.data) == '游历完成' for r in rows):
            return self.round_retry('等待游历完成弹窗', wait=.6)
        if self.ctx.controller.click(buttons[0].center) is False:
            return self.round_fail('游历收获确认未送达')
        return self.round_success(status='确认', wait=1)

    @node_from(from_name='点击游历小队', status='跳过收获')
    @node_from(from_name='点击游历完成', success=False)
    @node_from(from_name='点击游历完成', status='游历小队')
    @node_from(from_name='选择新派遣', status='派遣成功')
    @node_from(from_name='选择新派遣', status='已派遣')
    @node_from(from_name='选择副本', status='地点未开放')
    @operation_node(name='准备选择副本')
    def prepare_to_choose_mission(self) -> OperationRoundResult:
        if not self.dispatch:
            return self.round_success(status='跳过派遣')

        self.current_mission_idx += 1
        if self.current_mission_idx >= len(self.missions):
            return self.round_success(status='已完成所有副本选择')
        self.location = list(self.missions)[self.current_mission_idx]

        return self.round_success()

    @node_from(from_name='准备选择副本')
    @operation_node(name='选择副本', node_max_retry_times=4)
    def choose_mission(self) -> OperationRoundResult:
        from src.navigation.suibian import _squads, adventure_locations
        rows = ocr_rows(self, self.last_screenshot)
        squads = _squads(rows)
        if not squads:
            return self.round_retry('等待游历小队数量', wait=.6)
        if squads[0] == squads[1]:
            return self.round_success(status='小队已满')
        labels = [loc for loc in adventure_locations(self.last_screenshot, rows) if loc[0] == self.location]
        if len(labels) == 1 and labels[0][2]:
            point = labels[0][1]
            if self.ctx.controller.click(Point(point.x, point.y - 85)) is False:
                return self.round_fail('选择游历地点未送达')
            return self.round_success(status=self.location, wait=1)
        if labels or self.node_retry_times >= 2:
            log.info('随便观：%s未解锁或标记未核验，跳过派遣', self.location)
            return self.round_success(status='地点未开放')

        start_point = self.ctx.controller.center_point
        if self.node_retry_times % 2 == 0:
            end_point = start_point + Point(-800, 0)
        else:
            end_point = start_point + Point(800, 0)
        self.ctx.controller.drag_to(start=start_point, end=end_point)

        return self.round_retry(status='未识别到副本', wait=1)

    @node_from(from_name='选择副本')
    @operation_node(name='选择子副本')
    def choose_sub_mission(self) -> OperationRoundResult:
        from src.navigation.suibian import _adventure_levels
        available, selected = _adventure_levels(self.last_screenshot)
        requested = self.missions[self.location]
        self.level = max((level for level in available if level <= requested), default=None)
        if not self.level or not selected:
            return self.round_retry('未核验游历子区域', wait=.6)
        if self.level != requested:
            log.info('随便观：%s第%d区未解锁，使用第%d区', self.location, requested, self.level)
        if self.level == selected:
            return self.round_success()
        return self.round_by_click_area(
            '随便观-游历',
            f'标题-子副本-{self.level}',
            success_wait=1,
            retry_wait=1,
        )

    @node_from(from_name='选择子副本')
    @operation_node(name='选择新派遣')
    def execute_dispatch_2(self) -> OperationRoundResult:
        op = SuibianTempleAdventureDispatch(self.ctx, self.duration, level=self.level)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='选择副本', status='小队已满')
    @node_from(from_name='选择新派遣')
    @node_from(from_name='准备选择副本', status='跳过派遣')
    @node_from(from_name='准备选择副本', status='已完成所有副本选择')
    @node_from(from_name='准备选择副本', success=False)
    @operation_node(name='返回随便观', timeout_seconds=25)
    def back_to_entry(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-入口'])
        if current_screen_name is not None:
            return self.round_success()

        result = self.round_by_find_and_click_area(self.last_screenshot, '菜单', '返回')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)
        else:
            return self.round_retry(status=result.status, wait=1)


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()
    ctx.run_context.current_instance_idx = ctx.current_instance_idx
    ctx.run_context.current_app_id = 'suibian_temple'
    ctx.run_context.current_group_id = 'one_dragon'
    op = SuibianTempleAdventureSquad(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
