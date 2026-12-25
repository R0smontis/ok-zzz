# -*- coding: utf-8 -*-
"""序列任务（ok-ww DailyTask 式组织）。

按用户编排的顺序将勾选项写回应用组配置，交给一条龙队列执行。
启动游戏和关闭游戏只在整个队列的首尾各执行一次。已完成的一次性日常跳过，
邮件、活跃度、城募和周纪每次复查新奖励，支持多账号实例循环（instance_run 配置）。

与原版共用 config/{实例}/one_dragon/_group.yml。
"""
from src.tasks.zzz_base_task import ZzzBaseTask
from ok import BaseTask
from src.controls.application_input import application_inputs


class OneDragonDailyTask(ZzzBaseTask, BaseTask):

    use_background_application = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "序列任务"
        from qfluentwidgets import FluentIcon
        self.group_name = '序列任务'
        self.group_icon = FluentIcon.CALENDAR
        self.default_expanded = True
        self._pending_run = None
        self.description = '按下方编排顺序执行已勾选应用；可编辑各应用设置，已完成日常自动跳过，领奖项目每次检查'
        self.default_config = {
            '启用应用': ['邮件', '每日签到', '录像店营业', '咖啡店',
                       '体力刷本', '活跃度奖励', '丽都城募', '丽都周纪 (领奖励)'],
            '启动游戏': True,
            '关闭游戏': False,
            '结束后': '无',  # Keep this hidden key until post_init can migrate older profiles.
            '执行顺序': self._all_app_names(),
            '已移除应用': [],
        }
        self.config_type.update({
            '启用应用': {
                'type': 'daily_plan',
                'options': self._all_app_names(),
            },
            '执行顺序': {'hidden': True},
            '已移除应用': {'hidden': True},
            '结束后': {'hidden': True},
        })

    def post_init(self):
        super().post_init()
        # Keep valid selections in older profiles even when a task was retired.
        choices = self._all_app_names()
        for key in ('启用应用', '执行顺序', '已移除应用'):
            names = self.config.get(key)
            if isinstance(names, list):
                valid = list(dict.fromkeys(item for item in names if item in choices))
                if valid != names:
                    self.config[key] = valid
        if self.config.get('结束后') == '关闭游戏':
            self.config['关闭游戏'] = True
        if self.config.get('结束后') != '无':
            self.config['结束后'] = '无'

    @property
    def allow_game_launch(self):
        return self.live_application is not None or self.config.get('启动游戏', True) is True

    @property
    def close_after_daily(self):
        return self.config.get('关闭游戏') is True

    @staticmethod
    def _all_app_names() -> list[str]:
        """默认组全部应用中文名（按 PRIORITY 排序）。"""
        from zzz_od.application.app_options_data import APP_OPTIONS
        apps = [a for a in APP_OPTIONS
                if a.get('default_group') and 'app_id' in a and a['app_id'] not in ('one_dragon', 'notify')]
        apps.sort(key=lambda a: (a.get('priority') is None,
                                 a.get('priority') or 0, a['app_id']))
        return [a['app_name'] for a in apps]

    def selected_names(self, mode=None, name=None):
        """Resolve a one-off request from the saved order, never a client-supplied queue."""
        choices = self._all_app_names()
        visible = set(choices).difference(self.config.get('已移除应用') or [])
        order = dict.fromkeys([*(self.config.get('执行顺序') or []), *choices])
        names = [item for item in order if item in visible]
        if mode is not None or name is not None:
            if mode not in ('single', 'from') or name not in names:
                raise ValueError('任务不存在或已移除')
            if mode == 'single':
                return [name]
            names = names[names.index(name):]
        enabled = set(self.config.get('启用应用') or [])
        return [item for item in names if item in enabled]

    def prepare_run(self, mode=None, name=None):
        self._pending_run = None
        names = self.selected_names(mode, name)
        if not names:
            raise ValueError('请先勾选要执行的任务')
        if mode:
            self._pending_run = mode, names

    def cancel_pending_run(self):
        self._pending_run = None

    def disable(self):
        self.cancel_pending_run()
        super().disable()

    def _sync_group_config(self, instance_idx=None) -> int:
        """把 UI 勾选写回应用组配置（app_id↔中文名映射）。"""
        from zzz_od.application.app_options_data import APP_OPTIONS
        id2name = {a['app_id']: a['app_name'] for a in APP_OPTIONS if 'app_id' in a}
        enabled_names = set(self.selected_names())
        ordered_names = list(dict.fromkeys([*(self.config.get('执行顺序') or []), *self._all_app_names()]))
        if instance_idx is None:
            instance_idx = self.ctx.current_instance_idx
        group = self.ctx.run_context.get_group_config(instance_idx=instance_idx)
        apps = list(self.ctx.run_context.get_group_app_ids(instance_idx=instance_idx))
        for app_id, _enabled in apps:
            name = id2name.get(app_id, app_id)
            group.set_app_enable(app_id, name in enabled_names, save=False)
        name2id = {name: app_id for app_id, name in id2name.items()}
        group.set_app_order([name2id[name] for name in ordered_names if name in name2id])
        sequence = [name for name in ordered_names if name in enabled_names]
        self.info[f'账号 {instance_idx:02d} 执行计划'] = ' → '.join(sequence)
        self.log_info(f'账号 {instance_idx:02d} 一条龙执行顺序：'+' → '.join(sequence))

        return sum(id2name.get(app_id, app_id) in enabled_names for app_id, _ in apps)

    queue_total = queue_completed = 0
    live_application = None
    """Set by live debug for one run: run this application id instead of the 一条龙 queue."""

    def run_single_application(self, app_id):
        from onedragon.base.operation.application.application_run_context import RunFinishReason
        ctx = self.ctx
        names = ctx.run_context.get_application_name_map()
        if app_id not in names:
            raise ValueError(f'未知应用：{app_id}')
        name = names[app_id]
        self.queue_total = 1
        self.log_info(f'单独运行 {name}')
        with application_inputs(self):
            ctx.init_for_application()
            run_result = ctx.run_context.run_application(app_id, instance_idx=ctx.current_instance_idx)
        result = ctx.run_context.last_application_result
        reason = run_result.finish_reason
        if reason == RunFinishReason.STOPPED:
            self.info['执行结果'] = f'{name}：已停止'
            return
        if reason != RunFinishReason.COMPLETED:
            detail = '未能启动' if reason == RunFinishReason.NOT_STARTED else getattr(result, 'status', None) or '执行失败'
            self.info['执行结果'] = f'失败：{name} · {detail}'
            raise RuntimeError(f'{name}：{detail}')
        self.queue_completed = 1
        self.info['执行结果'] = f'{name}：{getattr(result, "status", None) or "已完成"}'
        self.log_info(self.info['执行结果'])

    def run(self):
        request, self._pending_run = self._pending_run, None
        self.queue_total = self.queue_completed = 0
        ctx = self.ctx
        self.stop_battle_triggers()
        if self.live_application is not None:
            try:
                return self.run_single_application(self.live_application)
            finally:
                self.live_application = None
        from zzz_od.application.app_options_data import APP_OPTIONS
        mode, names = request if request else (None, self.selected_names())
        ids = {app['app_name']: app['app_id'] for app in APP_OPTIONS if app.get('app_id')}
        enabled = tuple(ids[name] for name in names)
        if not enabled:
            self.info['执行结果'] = '未启用任何日常应用'
            self.log_error('一条龙未启动：请先勾选要执行的任务', notify=True)
            raise ValueError('未启用任何日常应用')
        for task in self.get_tasks():
            if task is not self and getattr(task, 'app_id', None) in enabled:
                task.apply_options()
        if mode == 'single':
            return self.run_single_application(enabled[0])
        from onedragon.base.config.one_dragon_config import InstanceRun
        if ctx.one_dragon_config.instance_run == InstanceRun.CURRENT.value.value:
            instances = [ctx.one_dragon_config.current_active_instance]
        else:
            instances = ctx.instance_list_in_od
        if not instances or any(instance is None for instance in instances):
            self.info['执行结果'] = '未选择运行账号'
            raise ValueError('一条龙未启动：未选择运行账号')
        if mode == 'from':
            self.queue_total = len(enabled) * len(instances)
            for instance in instances:
                self.log_info(f'账号 {instance.idx:02d} 一条龙执行顺序：' + ' → '.join(names))
        else:
            self.queue_total = sum(self._sync_group_config(instance.idx) for instance in instances)
        self.queue_total += int(self.allow_game_launch) + int(self.close_after_daily)
        # The start controller has already connected or launched the selected game.
        if self.allow_game_launch:
            self.queue_completed = 1
            self.log_info('启动游戏 · 游戏已连接')
        with application_inputs(self):
            # Partial runs must not overwrite the saved group for any account.
            ctx.run_context.daily_app_ids = enabled if mode == 'from' else None
            try:
                return self._run_application()
            finally:
                ctx.run_context.daily_app_ids = None

    def _run_application(self):
        ctx = self.ctx
        ctx.init_for_application()

        # 节点轮次已经由引擎写入日志，进度监听只在每项结算时计数。
        def progress(key, value):
            self.info[key] = value
            # One settlement per enabled item, including skips, after any retries.
            if key == '进度':
                self.queue_completed += 1

        ctx.run_context.progress_listener = progress
        # 先占位实时行，使它们固定在计划之后、各应用结果之前，不随首次写入时机跳动。
        for key in ('当前账号', '当前应用', '当前步骤', '步骤状态', '进度', '失败画面'):
            self.info.setdefault(key, '')
        try:
            run_result = ctx.run_context.run_application(
                'one_dragon', instance_idx=ctx.current_instance_idx)
        finally:
            ctx.run_context.progress_listener = None
            for key in ('当前应用', '当前步骤', '步骤状态'):
                self.info.pop(key, None)
            for key in [key for key, value in self.info.items() if value == '']:
                del self.info[key]

        from onedragon.base.operation.application.application_run_context import RunFinishReason
        result = ctx.run_context.last_application_result
        detail = getattr(result, 'status', None) or str(run_result.finish_reason)
        if run_result.finish_reason == RunFinishReason.STOPPED:
            self.info['执行结果'] = '已停止，尚未完成一条龙'
            self.log_info('一条龙已停止，尚未完成')
            return
        self.info['执行结果'] = detail
        if run_result.finish_reason in (RunFinishReason.FAILED, RunFinishReason.NOT_STARTED):
            self.log_error(f'一条龙运行失败：{detail}', notify=True)
            raise RuntimeError(f'一条龙运行失败：{detail}')

        if run_result.finish_reason == RunFinishReason.COMPLETED and self.close_after_daily:
            self._close_game()
            self.queue_completed += 1
        self.log_info(f'一条龙运行结束：{detail}', notify=True)

    def _close_game(self):
        controller = self.ctx.controller
        hwnd = controller.game_win.get_hwnd() if controller is not None else None
        if not hwnd:
            self.log_info('游戏窗口已关闭')
            return
        controller.close_game()
        self.log_info('已请求关闭游戏')
