# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/suibian_temple/operations/suibian_temple_auto_manage.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.i18_utils import gt
from src.navigation.common import bump, norm_text, ocr_rows
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class SuibianTempleAutoManage(ZOperation):

    def __init__(self, ctx: ZContext):
        """
        随便观 - 自动托管

        需要在随便观主界面 或者 打开了自动托管界面时候调用，完成后返回随便观主界面

        Args:
            ctx: 上下文
        """
        ZOperation.__init__(self, ctx,
                            op_name=f'{gt("随便观", "game")} {gt("自动托管", "game")}')

    def execute(self):
        if getattr(self.ctx.controller, 'background_mode', False):
            from src.navigation.suibian import SuibianPadFlow, auto_manage_step
            return SuibianPadFlow(self.ctx, self.op_name, auto_manage_step).execute()
        return ZOperation.execute(self)

    @operation_node(name='检查自动托管', is_start_node=True, timeout_seconds=25)
    def check_hosting(self) -> OperationRoundResult:
        from src.navigation.suibian import _hosting_active, hosting_reward, is_entry
        rows = ocr_rows(self, self.last_screenshot)
        labels = {norm_text(r.data) for r in rows}
        reward = hosting_reward(self, rows)
        if reward:
            if self.ctx.controller.click(reward.center) is False:
                return self.round_fail('托管收益点击未送达')
            self._hosting_received = norm_text(reward.data) == '领取收益'
            return self.round_wait(status='领取托管收益', wait=1)
        if is_entry(rows):
            if _hosting_active(rows) or getattr(self, '_hosting', False):
                return self.round_success(status='自动托管中')
            if getattr(self, '_manage_read', False):
                return self.round_success(status='未开启自动托管')
            buttons = [r for r in rows if norm_text(r.data) == '经营方针']
            if len(buttons) != 1 or bump(self, '_manage_opens', 3):
                return self.round_retry(status='未核验经营方针', wait=.6)
            if self.ctx.controller.click(buttons[0].center) is False:
                return self.round_fail(status='经营方针未打开')
            return self.round_wait(status='打开经营方针', wait=1)
        confirm = [r for r in rows if norm_text(r.data) == '确认']
        if '未满足解锁条件' in labels and any('随便观复兴等级' in s for s in labels):
            if len(confirm) != 1 or bump(self, '_manage_unlock', 2):
                return self.round_retry('未核验托管解锁提示', wait=.5)
            self._manage_read = True
            self.ctx.controller.click(confirm[0].center)
            return self.round_wait(status='关闭托管解锁提示', wait=1)
        if '经营日志' in labels or '开始托管' in labels or '停止托管' in labels:
            self._manage_read = True
            self._hosting = 'LOCKED' not in labels and _hosting_active(rows)
            result = self.round_by_find_and_click_area(self.last_screenshot, '菜单', '返回')
            if result.is_success:
                return self.round_wait(status='已读取托管状态，返回随便观', wait=1)
        return self.round_retry(status='等待经营方针', wait=.6)


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    ctx.run_context.current_instance_idx = ctx.current_instance_idx
    ctx.run_context.current_app_id = 'suibian_temple'
    ctx.run_context.current_group_id = 'one_dragon'

    op = SuibianTempleAutoManage(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
