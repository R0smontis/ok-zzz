# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/notify/notify_app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from datetime import datetime, timedelta

from onedragon.base.operation.application_run_record import AppRunRecord
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.notify import notify_const
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext


class NotifyApp(ZApplication):

    """通知服务:应用运行结果通知发送(非玩法,无消耗)。"""

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx,
            notify_const.APP_ID,
            op_name=notify_const.APP_NAME,
            need_check_game_win=True,
        )

    @operation_node(name='发送通知', is_start_node=True)
    def notify(self) -> OperationRoundResult:
        """
        发送通知
        :return:
        """
        if not self.ctx.notify_config.enable_notify:
            return self.round_success('通知已关闭')
        message = self.format_message()
        if not message:
            return self.round_success('近三小时没有已结束的日常任务')
        service = self.ctx.push_service
        if service is None:
            return self.round_fail('通知服务未启动')
        try:
            sent, error = service.push(
                title=self.ctx.notify_config.title,
                content=message,
                image=self.last_screenshot,
            )
        except Exception as exc:
            # 渠道可能已接收消息。返回终态，避免操作框架自动重发或泄露请求地址。
            return self.round_fail(f'通知渠道异常（{type(exc).__name__}）')
        if not sent:
            return self.round_fail('通知发送失败，请检查推送渠道')
        if self.exist_failure:
            return self.round_fail('通知已发送，部分日常任务失败')
        return self.round_success('部分渠道发送成功' if error else '通知已发送')

    def format_message(self) -> str:
        """只汇总当前账号启用的日常任务，跳过未开始、运行中和过期记录。"""
        success = []
        failure = []
        charge_power_text = None
        self.exist_failure = False
        run = self.ctx.run_context
        instance = self.ctx.current_instance_idx
        names = run.get_application_name_map()
        for app_id, enabled in run.get_group_app_ids(instance_idx=instance):
            if not enabled or app_id == notify_const.APP_ID or app_id not in names:
                continue
            record = run.get_run_record(app_id=app_id, instance_idx=instance)
            if record is None or not self.is_within_time(record.run_time):
                continue
            status = record.run_status_under_now
            if status == AppRunRecord.STATUS_SUCCESS:
                success.append(names[app_id])
            elif status == AppRunRecord.STATUS_FAIL:
                failure.append(names[app_id])
            else:
                continue
            if isinstance(record, ChargePlanRunRecord):
                power = record.get_estimated_charge_power()
                if power >= 0:
                    charge_power_text = f'预计体力 {power}/{ChargePlanRunRecord.MAX_CHARGE_POWER}'

        if not success and not failure:
            return ''
        self.exist_failure = bool(failure)
        parts = ['一条龙运行完成']
        if failure:
            parts.append('失败任务  ' + '、'.join(failure))
        if success:
            parts.append('成功任务  ' + '、'.join(success))
        if charge_power_text is not None:
            parts.append(charge_power_text)
        return '\n'.join(parts)

    @staticmethod
    def is_within_time(time_str: str) -> bool:
        end_time = datetime.now()
        candidates = []
        for year in (end_time.year, end_time.year - 1):
            try:
                # 直接使用候选年份解析，避免默认年份 1900 无法解析 2 月 29 日。
                candidates.append(datetime.strptime(f'{year}-{time_str}', '%Y-%m-%d %H:%M'))
            except ValueError:
                continue

        start_time = end_time - timedelta(hours=3)
        # 检查候选时间是否在最近三小时内且不超过当前时间
        return any(start_time <= candidate <= end_time for candidate in candidates)


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    app = NotifyApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
