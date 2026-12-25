# -*- coding: utf-8 -*-
"""一条龙总调度（ok-zzz 重建）。

对齐 GroupApplication + OneDragonApp 的语义（自 one_dragon 重建而非逐行移植）：
按组配置顺序执行启用的应用 → 跳过已完成的一次性日常、复查可新增奖励 → 全部完成后
切换下一个实例（游戏路径不同则先关游戏再切）→ 循环直到实例跑完。

与原版的差异：多实例循环节点图简化为单节点内的协作循环
（暂停/停止检查点仍由 Operation 主循环在轮间执行）。
"""
import time

from onedragon.base.config.game_account_config import GameAccountConfig
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils.log_utils import log
from src.runtime.game_launch import GAME_REQUIRED, task_allows_game_launch
from zzz_od.application.one_dragon_app import one_dragon_app_const
from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame
from zzz_od.application.zzz_application import ZApplication

STATUS_NEXT = 'next'
STATUS_ALL_DONE = 'all_done'
STATUS_INSTANCE_NEXT = 'instance_next'
STATUS_INSTANCE_ALL_DONE = 'instance_all_done'

# 这些奖励会在当天后续活动中继续产生；每次队列运行都检查实际页面。
RECHECK_REWARD_APPS = frozenset({'email', 'engagement_reward', 'city_fund', 'ridu_weekly'})


class ZOneDragonApp(ZApplication):

    def __init__(self, ctx, op_name: str = '一条龙'):
        ZApplication.__init__(
            self, ctx=ctx, app_id=one_dragon_app_const.APP_ID, op_name=op_name)
        self._reset_queue()

    def handle_init(self) -> None:
        self._reset_queue()
        super().handle_init()

    def _reset_queue(self) -> None:
        self.current_instance_idx: int = -1  # 当前实例在实例列表中的下标
        self.current_app_idx: int = -1  # 当前应用在组列表中的下标
        self._fail_app_list: list[str] = []
        self._fail_details: list[str] = []  # 「账号 01 体力刷本：原因」，用于结果展示
        self._notices: list[str] = []  # 成功但需要用户注意的应用说明
        self._executed_app_count = 0
        self._success_app_count = 0
        self._skipped_done_count = 0
        self._skipped_empty_count = 0
        self._recovered_app_idx: set[int] = set()

    def _progress(self, key: str, value: str) -> None:
        self.ctx.run_context.report_progress(key, value)

    def _record_result(self, app_name: str, outcome: str) -> None:
        # 每个应用一行（键为「账号 01 邮件」），不必翻日志就能看到前面每项的结果。
        self._progress(f'账号 {self.ctx.current_instance_idx:02d} {app_name}', outcome)
        self._progress('进度', f'执行 {self._executed_app_count}，成功 {self._success_app_count}，'
                             f'跳过 {self._skipped_done_count + self._skipped_empty_count}，失败 {len(self._fail_app_list)}')

    def _instance_list(self):
        """本轮需要运行的实例列表（一条龙配置决定全部/当前）。"""
        from onedragon.base.config.one_dragon_config import InstanceRun
        one_dragon_config = self.ctx.one_dragon_config
        if one_dragon_config.instance_run == InstanceRun.CURRENT.value.value:
            current = one_dragon_config.current_active_instance
            return [current] if current is not None else []
        return self.ctx.instance_list_in_od

    def _group_app_list(self):
        """[(app_id, enabled)] 按组配置顺序。"""
        if self.ctx.run_context.daily_app_ids is not None:
            return [(app_id, True) for app_id in self.ctx.run_context.daily_app_ids]
        return self.ctx.run_context.get_group_app_ids(
            instance_idx=self.ctx.current_instance_idx)

    @node_from(from_name='执行应用', status=STATUS_ALL_DONE)
    @operation_node(name='切换到下一个实例', is_start_node=True, screenshot_before_round=False)
    def switch_instance(self) -> OperationRoundResult:
        instance_list = self._instance_list()
        if not instance_list:
            return self.round_fail('一条龙未选择运行账号')
        self.current_instance_idx += 1
        if self.current_instance_idx >= len(instance_list):
            return self.round_success(status=STATUS_INSTANCE_ALL_DONE)
        instance = instance_list[self.current_instance_idx]

        # 游戏路径不同则先关闭游戏再切（沿用原版语义）
        if self.current_instance_idx > 0:
            if GameAccountConfig.is_different_game_path(
                    self.ctx.current_instance_idx, instance.idx):
                if not task_allows_game_launch():
                    return self.round_fail(GAME_REQUIRED)
                self.ctx.controller.close_game()

        self.ctx.switch_instance(instance.idx)
        self.current_app_idx = -1
        self._recovered_app_idx.clear()
        queue = [app_id for app_id, enabled in self._group_app_list() if enabled]
        log.info('一条龙账号 %02d 执行队列：%s', instance.idx, ' → '.join(queue) or '未启用任何应用')
        self._progress('当前账号', f'{instance.idx:02d}（第 {self.current_instance_idx + 1}/{len(instance_list)} 个）')
        return self.round_success(status=STATUS_INSTANCE_NEXT)

    @node_from(from_name='切换到下一个实例', status=STATUS_INSTANCE_NEXT)
    @node_from(from_name='执行应用', status=STATUS_NEXT)
    @operation_node(name='执行应用', screenshot_before_round=False)
    def run_app(self) -> OperationRoundResult:
        app_list = self._group_app_list()
        self.current_app_idx += 1
        if self.current_app_idx >= len(app_list):
            return self.round_success(status=STATUS_ALL_DONE)
        app_id, enabled = app_list[self.current_app_idx]
        if not enabled:
            return self.round_success(status=STATUS_NEXT)
        app_name = app_id
        try:
            app = self.ctx.run_context.get_application(
                app_id, instance_idx=self.ctx.current_instance_idx)
            app_name = app.op_name
            if app_id == 'charge_plan' and not app.config.plan_list and not getattr(app.config, '_load_failed', False):
                reason = '未配置体力计划，已跳过。请在「体力刷本」中添加计划'
                self._skipped_empty_count += 1
                self._notices.append(f'账号 {self.ctx.current_instance_idx:02d} {app_name}：{reason}')
                log.info('一条龙应用跳过 %s：%s', app_name, reason)
                self._record_result(app_name, reason)
                return self.round_success(status=STATUS_NEXT)
            run_record = self.ctx.run_context.get_run_record(
                app_id, instance_idx=self.ctx.current_instance_idx)
            if run_record is not None:
                run_record.check_and_update_status()
                if run_record.is_done and app_id not in RECHECK_REWARD_APPS:
                    self._skipped_done_count += 1
                    log.info(f'跳过已完成应用 {app_name}')
                    self._record_result(app_name, '今日已完成，跳过')
                    return self.round_success(status=STATUS_NEXT)
        except Exception as exc:
            self._executed_app_count += 1
            label = f'账号 {self.ctx.current_instance_idx:02d} {app_name}'
            self._fail_app_list.append(label)
            self._fail_details.append(f'{label}：初始化失败：{exc}')
            log.error('一条龙应用初始化失败 %s：%s', app_id, exc, exc_info=True)
            self._record_result(app_name, f'初始化失败：{exc}')
            return self.round_success(status=STATUS_NEXT)

        log.info('一条龙开始执行 %s（账号 %02d）', app_name, self.ctx.current_instance_idx)
        position = sum(1 for _, on in app_list[:self.current_app_idx + 1] if on)
        total = sum(1 for _, on in app_list if on)
        self._progress('当前应用', f'{app_name}（第 {position}/{total} 项）')
        failure_screen_before = self.ctx.run_context.progress_value('失败画面')
        started = time.monotonic()
        try:
            app_result = app.execute()
            success = getattr(app_result, 'success', False)
            detail = getattr(app_result, 'status', None)
        except Exception as exc:
            success, detail = False, str(exc)
            log.error('一条龙应用运行异常 %s', app_name, exc_info=True)
        if success:
            setattr(self.ctx, 'game_data_updated', False)
        elif getattr(self.ctx, 'game_data_updated', False):
            setattr(self.ctx, 'game_data_updated', False)
            if self.current_app_idx not in self._recovered_app_idx:
                self._recovered_app_idx.add(self.current_app_idx)
                log.warning('游戏数据已更新，重新登录后重试 %s', app_name)
                try:
                    entered = OpenAndEnterGame(self.ctx).execute()
                except Exception as exc:
                    log.exception('游戏数据更新后重新登录异常')
                    detail = f'游戏数据更新后重新登录失败：{exc}'
                else:
                    if entered.success:
                        self._progress('失败画面', failure_screen_before)
                        self.current_app_idx -= 1
                        return self.round_success(status=STATUS_NEXT, wait=2)
                    detail = f'游戏数据更新后重新登录失败：{entered.status or "未进入游戏"}'
                finally:
                    self.ctx.game_data_updated = False
            else:
                detail = '游戏数据更新后重新登录仍未恢复，已停止该应用'
        # 中断后重试仍是同一个队列项，只在结果确定时结算。
        self._executed_app_count += 1
        label = f'账号 {self.ctx.current_instance_idx:02d} {app_name}'
        if success:
            self._success_app_count += 1
            notice = getattr(app, 'result_notice', None)
            if notice:
                self._notices.append(f'{label}：{notice}')
        else:
            self._fail_app_list.append(label)
            self._fail_details.append(f'{label}：{detail or "未返回具体原因"}')
        (log.info if success else log.error)('一条龙应用结束 %s：%s；%s', app_name, '成功' if success else '失败', detail or '')
        elapsed = int(time.monotonic() - started)
        outcome = '成功' if success else f'失败：{detail or "未返回具体原因"}'
        self._record_result(app_name, f'{outcome}（{elapsed // 60} 分 {elapsed % 60} 秒）')
        if success:
            # 成功应用中途节点重试失败留下的画面不代表最终问题，恢复为此前失败应用的画面。
            self._progress('失败画面', failure_screen_before)
        return self.round_success(status=STATUS_NEXT)

    @node_from(from_name='切换到下一个实例', status=STATUS_INSTANCE_ALL_DONE)
    @operation_node(name='一条龙结束', screenshot_before_round=False)
    def finish(self) -> OperationRoundResult:
        skipped = (f'跳过 {self._skipped_done_count + self._skipped_empty_count} 项' if self._skipped_empty_count
                   else f'已完成跳过 {self._skipped_done_count} 项')
        summary = (f'执行 {self._executed_app_count} 项，成功 {self._success_app_count} 项，'
                   f'{skipped}，失败 {len(self._fail_app_list)} 项')
        if len(self._fail_app_list) > 0:
            return self.round_fail('；'.join([summary, *self._fail_details, *self._notices]))
        if not self._executed_app_count and not self._skipped_empty_count:
            if not self._skipped_done_count:
                return self.round_fail('未启用任何日常应用，请先勾选要执行的项目')
            return self.round_success(f'所选 {self._skipped_done_count} 项均已完成，本次无需执行')
        return self.round_success('；'.join([summary, *self._notices]))


def __debug():
    ctx = None  # 与其他应用一致的无 GUI 调试入口（真实运行走 ok-script 任务）
    print(ctx)
    time.sleep(0)


if __name__ == '__main__':
    __debug()
