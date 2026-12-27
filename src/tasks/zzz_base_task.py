# -*- coding: utf-8 -*-
"""ok-zzz 任务基类。"""
from ok import BaseTask, TriggerTask, og


AFTER_DONE_OPTIONS = ('无', '关闭游戏', '关机', '休眠', '睡眠')


def after_done_request(config):
    """任务的「结束后」选项 → 一条龙的 AfterDoneRequest。"""
    from onedragon.base.operation.one_dragon_finalizer import AfterDoneRequest
    after_done = str(config.get('结束后', '无'))
    return AfterDoneRequest(
        close_game=after_done == '关闭游戏',
        shutdown_seconds=int(config.get('关机延迟秒', 60)) if after_done == '关机' else None,
        hibernate=after_done == '休眠',
        sleep=after_done == '睡眠',
    )


class ZzzBaseTask(BaseTask):
    """提供 ZzzContext 访问与游戏窗口激活等公共能力。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 每个任务都有的收尾选项由基类提供；生成器不再逐个应用重复这两项。
        self.default_config.update({'结束后': '无', '关机延迟秒': 60})
        self.config_type['结束后'] = {
            'type': 'drop_down', 'options': list(AFTER_DONE_OPTIONS),
            'sub_configs': {'关机': ['关机延迟秒']},
        }
        if isinstance(self, TriggerTask):
            # 常驻任务停止时不会执行收尾操作，保留旧配置但不在表单中提供。
            self.config_type['结束后']['hidden'] = True
            self.config_type['关机延迟秒'] = {'hidden': True}
        self.config_description.update({
            '结束后': '仅任务成功完成后执行；失败或手动停止时不执行',
            '关机延迟秒': '选择关机时生效，单位为秒',
        })

    def validate_config(self, key, value):
        if key == '关机延迟秒' and (
                not isinstance(value, int) or isinstance(value, bool) or value < 0):
            return '关机延迟秒必须是非负整数'

    def enable(self):
        from src.controls.interaction import background_mode_selected
        # 后台模式不运行框架的 on_run（它会把游戏切到前台）。
        if getattr(self, 'use_background_application', False) and background_mode_selected():
            from ok.core.events import communicate
            if not self._enabled:
                self.ensure_capture()
                self._enabled = True
                self.info_clear()
                self.executor.enqueue_onetime_task(self)
            communicate.task.emit(self)
            return
        super().enable()

    def enable_passive_trigger(self):
        """Resident detectors do not invoke the framework's focus-stealing on_run."""
        from ok.core.events import communicate
        if not self._enabled:
            self.ensure_capture()
            self._enabled = True
            self.info_clear()
            self.executor.enqueue_onetime_task(self)
        self.config['_enabled'] = True
        communicate.task.emit(self)

    def stop_battle_triggers(self):
        """独立应用接管输入前停用常驻助手，避免两套逻辑同时操作游戏。"""
        from src.tasks.auto_combat_task import BattleTriggerTask
        for task in self.get_tasks():
            if isinstance(task, BattleTriggerTask) and task is not self and task.enabled:
                task.disable()

    def _sync_application_state(self, *, stopped=False):
        if not self.running or isinstance(self, TriggerTask):
            return
        ctx = self.ctx
        run_context = ctx.run_context
        try:
            if stopped:
                run_context.stop_running()
                # A screenshot can still be blocked; its finally block is not an immediate stop path.
                battle = vars(ctx).get('_auto_battle_context')
                if battle is not None:
                    battle.stop_auto_battle()
            elif not run_context.is_context_stop and run_context.is_context_pause != self.paused:
                run_context.switch_context_pause_and_run()
        finally:
            if stopped or self.paused:
                cancel = getattr(ctx.controller, 'cancel_inputs', None)
                if cancel is not None:
                    cancel()

    def pause(self):
        super().pause()
        self._sync_application_state()

    def unpause(self):
        super().unpause()
        self._sync_application_state()

    def disable(self):
        from onedragon.base.operation import dry_run
        dry_run.end_run(owner=type(self).__name__, pending_only=True)
        try:
            self._sync_application_state(stopped=True)
        finally:
            super().disable()

    @property
    def ctx(self):
        """ZzzContext（惰性创建，首次访问时完成 ok-script 设备桥接）。"""
        return og.my_app.context
