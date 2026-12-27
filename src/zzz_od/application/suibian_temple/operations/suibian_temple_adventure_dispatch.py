# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_adventure_dispatch.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from enum import StrEnum

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from src.navigation.common import in_rect, norm_text, ocr_rows
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTempleAdventureDispatchDuration(StrEnum):

    MIN_3 = '3分钟'
    MIN_15 = '15分钟'
    HOUR_1 = '1小时'
    HOUR_2 = '2小时'
    HOUR_6 = '6小时'
    HOUR_12 = '12小时'
    HOUR_20 = '20小时'


class SuibianTempleAdventureDispatch(ZOperation):

    """
    随便观-游历派遣
    已经选择了副本之后使用

    1. 选择时间
    2. 自动选择邦布
    3. 派遣

    """

    STATUS_CANT_DISPATCH: str = '无法完成派遣'

    def __init__(self, ctx: ZContext, duration: SuibianTempleAdventureDispatchDuration, level: int | None = None):
        ZOperation.__init__(self, ctx, op_name=gt('随便观-游历派遣', 'game'))

        self.duration: SuibianTempleAdventureDispatchDuration = duration
        self.level = level
        self.chosen_duration: bool = False

    @operation_node(name='检查画面', is_start_node=True)
    def check_screen(self) -> OperationRoundResult:
        screen = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=['随便观-游历'])
        if screen is None:
            return self.round_retry(status='未识别当前画面', wait=1)
        else:
            return self.round_success()

    @node_from(from_name='检查画面')
    @operation_node(name='选择游历时间', timeout_seconds=20)
    def choose_period(self) -> OperationRoundResult:
        from src.navigation.suibian import choose_trip_time, duration_tiles
        rows = ocr_rows(self, self.last_screenshot)
        labels = {norm_text(r.data) for r in rows}
        if '游历时间选择' in labels:
            target = choose_trip_time(duration_tiles(self.last_screenshot, rows), str(self.duration))
            if not target:
                return self.round_retry('未找到配置范围内的游历时间', wait=.6)
            if not self.chosen_duration:
                if self.ctx.controller.click(target[1]) is False:
                    return self.round_fail('选择游历时间未送达')
                self.chosen_duration = True
                self._selected_duration = target[0]
                if self._selected_duration != str(self.duration):
                    log.info('随便观：%s未开放，使用%s', self.duration, self._selected_duration)
                return self.round_wait(status=f'选择游历时间 {target[0]}', wait=.6)
            buttons = [r for r in rows if norm_text(r.data) == '确认'
                       and in_rect(r.center, Rect(735, 750, 1185, 860))]
            if len(buttons) != 1 or target[0] != self._selected_duration:
                return self.round_retry('未核验游历选时确认按钮', wait=.6)
            if self.ctx.controller.click(buttons[0].center) is False:
                return self.round_fail('游历选时确认未送达')
            return self.round_success(status='确认', wait=1)
        if '提前收获' in labels:
            return self.round_success(status='提前收获')
        if self.chosen_duration and '探索进程' in labels:
            return self.round_success(status='确认')
        if '探索进程' in labels and '派遣' in labels:
            self.round_by_click_area('随便观-游历', '按钮-选择时间')
        return self.round_retry(status='等待游历时间选择', wait=1)

    @node_from(from_name='选择游历时间', status='确认')
    @operation_node(name='游历时间弹窗确认', node_max_retry_times=4, timeout_seconds=10)
    def choose_period_confirm_dialog(self) -> OperationRoundResult:
        from src.navigation.suibian import duration_warning_buttons
        rows = ocr_rows(self, self.last_screenshot)
        previous = self.__dict__.pop('_warning_checked', False)
        buttons = duration_warning_buttons(rows)
        if buttons and not getattr(self, '_warning_accepted', False):
            if not previous:
                self._warning_checked = True
                return self.round_wait(status='核对游历时间提示', wait=.5)
            if self.ctx.controller.click(buttons[0]) is False:
                return self.round_fail('保留游历时间未送达')
            self._warning_accepted = True
            return self.round_wait(status='保留所选游历时间，等待重新配队', wait=1)
        if any(norm_text(r.data) == '探索进程' for r in rows):
            self._duration_chosen = getattr(self, '_selected_duration', str(self.duration))
            return self.round_success()
        return self.round_retry('等待游历详情', wait=.5)

    @node_from(from_name='游历时间弹窗确认')
    @operation_node(name='点击自动选择邦布')
    def click_auto_choose(self) -> OperationRoundResult:
        # 邦布电量不足 会不显示自动选择邦布 因此直接点击图标 issue 1179
        return self.round_by_click_area(screen_name='随便观-游历', area_name='按钮-自动选择邦布',
                                        success_wait=1, retry_wait=1)

    @node_from(from_name='点击自动选择邦布')
    @operation_node(name="点击派遣", node_max_retry_times=4, timeout_seconds=12)
    def click_dispatch(self) -> OperationRoundResult:
        from src.navigation.suibian import _adventure_levels, _dispatch_quote, _squads
        rows = ocr_rows(self, self.last_screenshot)
        buttons = [r for r in rows if norm_text(r.data) == '派遣'
                   and in_rect(r.center, Rect(1380, 860, 1775, 982))]
        previous = self.__dict__.pop('_dispatch_reading', None)
        squads = _squads(rows)
        if (not squads or squads[0] >= squads[1] or len(buttons) != 1
                or not getattr(self, '_duration_chosen', None)
                or any(norm_text(r.data) in ('提前收获', '可收获') for r in rows)):
            return self.round_retry('未核验游历详情或空闲队伍', wait=.5)
        if getattr(self, 'level', None) and _adventure_levels(self.last_screenshot)[1] != self.level:
            return self.round_retry('游历子区域未核验', wait=.5)
        quote = _dispatch_quote(self, self.last_screenshot, rows)
        if quote is None:
            return self.round_success(status='邦布电量不足')
        if previous != (squads, quote):
            self._dispatch_reading = squads, quote
            return self.round_wait(status=f'核对游历{self._duration_chosen}，邦布合计用电 '
                                          f'{sum(cost for _, cost in quote[1])}', wait=.5)
        if dry_run.checkpoint(self, '随便观-派遣'):
            return self.round_fail('调试演练停止')
        if self.ctx.controller.click(buttons[0].center) is False:
            return self.round_fail('派遣确认未送达')
        self._expected_squads = squads[0] + 1, squads[1]
        return self.round_success(status='派遣', wait=1.2)

    @node_from(from_name='点击派遣', status='派遣')
    @operation_node(name='核对派遣结果', node_max_retry_times=5)
    def verify_dispatch(self) -> OperationRoundResult:
        from src.navigation.suibian import _squads
        rows = ocr_rows(self, self.last_screenshot)
        if _squads(rows) == self._expected_squads:
            return self.round_success(status='派遣成功')
        return self.round_retry('未核对到派遣后小队数量变化', wait=.5)

    @node_from(from_name='选择游历时间', status='提前收获')
    @operation_node(name='已派遣')
    def already_dispatch(self) -> OperationRoundResult:
        return self.round_success(status='已派遣')

    @node_from(from_name='点击派遣', status='邦布电量不足')
    @operation_node(name='无法派遣')
    def cant_dispatch(self) -> OperationRoundResult:
        return self.round_success(status=SuibianTempleAdventureDispatch.STATUS_CANT_DISPATCH)


def __debug() -> None:
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    ctx.run_context.start_running()

    op = SuibianTempleAdventureDispatch(ctx, SuibianTempleAdventureDispatchDuration.HOUR_20)
    op.execute()
    ctx.run_context.stop_running()
    ctx.after_app_shutdown()


if __name__ == '__main__':
    __debug()
