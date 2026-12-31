# -*- coding: utf-8 -*-
"""应用任务基类：把任务配置写回一条龙应用配置并运行。

生成器（tools/gen_app_tasks.py）产出的每个应用任务继承本类；
细则选项与一条龙配置键一致，运行前经 run_context.get_config 写回，
保证 config/{实例}/{组}/{app_id}.yml 与原版格式互通。
"""
import json
import copy

from ok import BaseTask
from onedragon.base.operation import dry_run

from onedragon.base.operation.one_dragon_finalizer import execute_after_done
from src.tasks.zzz_base_task import ZzzBaseTask, after_done_request
from src.controls.application_input import application_inputs


_SKIP_OPTION_WRITE = object()
"""``_parse_option`` 返回值：该键由专用通路写配置，任务写回跳过。"""

class AppTaskBase(ZzzBaseTask, BaseTask):
    """单应用运行任务（app_id 由子类声明）。"""

    app_id: str = ''
    use_background_application = True

    # 成功结果里含有用户需要知道的说明（如电量不足未刷本）的应用
    SUCCESS_STATUS_APPS = frozenset({'charge_plan'})

    @property
    def report_success_status(self):
        return self.app_id in self.SUCCESS_STATUS_APPS

    def post_init(self):
        super().post_init()
        from src.tasks.app_option_ui import configure_app_options
        configure_app_options(self)

    def _parse_option(self, key, value):
        from zzz_od.application.app_options_data import APP_OPTIONS
        from src.tasks.app_option_ui import OPTION_LABELS, SUIBIAN_LIMITS
        label = OPTION_LABELS.get(key, key)
        if self.app_id == 'suibian_temple' and key in SUIBIAN_LIMITS:
            limits = SUIBIAN_LIMITS[key]
            if type(value) is not int or value < limits['min']:
                raise ValueError(f'{label}必须是非负整数')
            if 'max' in limits and value > limits['max']:
                raise ValueError(f'{label}最多为 {limits["max"]}')
        if self.app_id == 'shiyu_defense' and key in ('critical_team_1', 'critical_team_2', 'critical_team_3'):
            if type(value) is not int or not 1 <= value <= 20:
                raise ValueError('预备编队编号范围为 1 至 20')
        if self.app_id == 'charge_plan' and key == 'plan_list':
            from src.tasks.plan_model import parse_charge_plans
            return parse_charge_plans(value)
        if self.app_id == 'notorious_hunt' and key == 'plan_list':
            from src.tasks.plan_model import NOTORIOUS_HUNT, parse_charge_plans
            return parse_charge_plans(value, category=NOTORIOUS_HUNT)
        option = next((o for a in APP_OPTIONS if a.get('app_id') == self.app_id
                       for o in a.get('options', []) if o['key'] == key), None)
        if option and option['type'] == 'json':
            try:
                parsed = json.loads(value) if isinstance(value, str) else value
            except (ValueError, TypeError) as exc:
                raise ValueError(f'{label}：JSON 格式错误（{exc}）') from None
            expected = dict if option['default'].lstrip().startswith('{') else list
            if not isinstance(parsed, expected):
                raise ValueError(f'{label}：需要 JSON {"对象" if expected is dict else "数组"}')
            return parsed
        if self.app_id == 'bagel' and key in ('record_keys', 'record_overlay'):
            # 结构化配置由专用控件/悬浮窗直接写入应用配置；即使生成器曾把它们
            # 列入任务选项，也不能把界面上的 JSON 文本覆盖回字典键。
            return _SKIP_OPTION_WRITE
        return value


    def apply_options(self):
        """把任务配置写回应用配置（JSON 文本 → list/dict）。"""
        if not self._option_keys:
            return
        ctx = self.ctx
        app_config = ctx.run_context.get_config(
            self.app_id, instance_idx=ctx.current_instance_idx)
        # 先验证所有输入，再写回，避免配置错误后仍按旧配置操作游戏。
        updates = {}
        from src.tasks.app_option_ui import PLAN_LIST_APPS
        for key in self._option_keys:
            if key not in self.config:
                continue
            if key == 'plan_list' and self.app_id in PLAN_LIST_APPS and self.config.get(key) in ('', None):
                continue  # 尚未从引擎读取计划，保留引擎中的计划。
            parsed = self._parse_option(key, self.config.get(key))
            if parsed is _SKIP_OPTION_WRITE:
                continue
            if self.app_id == 'bagel' and key == 'record_keys_text':
                from zzz_od.application.bagel.bagel_config import BagelConfig
                updates['record_keys'] = BagelConfig.parse_record_keys(parsed)
            elif self.app_id == 'bagel' and key == 'record_overlay_show':
                if type(parsed) is not bool:
                    raise ValueError('录制悬浮窗开关无效')
                updates['record_overlay'] = {**app_config.data.get('record_overlay', {}), 'show': parsed}
            else:
                updates[key] = parsed
        # The fifth defense can also use two teams. Validate the third only on the three-room screen.
        if (self.app_id == 'shiyu_defense'
                and not any(team.for_critical for team in app_config.team_list)
                and updates.get('critical_team_1', 1) == updates.get('critical_team_2', 2)):
            raise ValueError('式舆需要选择两支不同的预备编队')
        if self.app_id == 'bagel':
            from zzz_od.application.bagel.defs import MAP_JANUS, MAP_OUTSKIRTS, MAP_BLACKWATER
            if 'keycard_room' in updates:
                selection = updates['keycard_room']
                updates['keycard_rooms'] = selection.split('|') if selection else []
            if 'rally_outskirts' in updates:
                actions = {}
                for key, area in [('rally_janus', MAP_JANUS), ('rally_outskirts', MAP_OUTSKIRTS),
                                  ('rally_blackwater', MAP_BLACKWATER)]:
                    value = updates.pop(key, 'run')
                    actions[area] = [] if value == 'skip' else value.split('|')
                updates['rally_map_modes'] = actions
            if 'clean_steps' in updates and updates['clean_steps'] != app_config.data.get('clean_steps', []):
                # 只有用户编辑过出售步骤，才由新步骤重新推导本局出售范围。
                updates['sell_items'] = None
        from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
        if self.app_id == 'charge_plan':
            from zzz_od.application.charge_plan.charge_plan_config import ChargePlanConfig
            for row in updates.get('plan_list', []):
                error = ChargePlanConfig.validate_item(ctx, ChargePlanItem.from_dict(row))
                if error:
                    raise ValueError(f'刷本计划：{error}')
        if self.app_id == 'notorious_hunt':
            from zzz_od.application.notorious_hunt.notorious_hunt_config import NotoriousHuntConfig
            for row in updates.get('plan_list', []):
                error = NotoriousHuntConfig.validate_item(ctx, ChargePlanItem.from_dict(row))
                if error:
                    raise ValueError(f'狩猎计划：{error}')
        if self.app_id in PLAN_LIST_APPS:
            # Counts belong to the engine's runtime, not to an old UI snapshot.
            existing = {item.plan_id: item for item in app_config.plan_list}
            for row in updates.get('plan_list', []):
                if row['plan_id'] in existing:
                    row['run_times'] = existing[row['plan_id']].run_times
                    prior = existing[row['plan_id']]
                    row['fallback_single_runs'] = (prior.fallback_single_runs
                        if row.get('double_fallback') == prior.double_fallback
                        and row.get('category_name') == prior.category_name
                        and row.get('double_times', 0) > prior.run_times else 0)
        if self.app_id == 'lost_void' and updates.get('mission_name') == '矩阵行动' \
                and updates.get('matrix_team_mode') == '自定义编队':
            from zzz_od.application.hollow_zero.lost_void.matrix_team import resolve_agent_ids
            resolve_agent_ids([updates.get(f'matrix_agent_{idx}') for idx in range(1, 4)])
        previous = copy.deepcopy(app_config.data)
        try:
            previous_plans = getattr(app_config, 'plan_list', None)
            for key, value in updates.items():
                if key == 'plan_list' and self.app_id in PLAN_LIST_APPS:
                    app_config.plan_list = [ChargePlanItem.from_dict(row) for row in value]
                else:
                    app_config.update(key, value, save=False)
            if self.app_id == 'bagel':
                from zzz_od.application.bagel.route.route_store import BagelRouteStore
                app_config.validate()
                if app_config.uses_keycard:
                    catalog = BagelRouteStore(ctx).load_catalog()
                    for room_id in app_config.keycard_rooms:
                        catalog.selected_room(room_id, MAP_OUTSKIRTS if app_config.is_rally else app_config.map)
                elif not app_config.is_record and not app_config.is_rally and app_config.route_override:
                    BagelRouteStore(ctx).load_catalog().selected_run(
                        app_config.route_override, app_config.map, require_extract=app_config.uses_loadout,
                    )
            app_config.save()
        except Exception:
            app_config.data = previous
            if self.app_id in PLAN_LIST_APPS:
                app_config.plan_list = previous_plans
            raise
        self.log_info(f'{self.name}：配置已应用')
        if self.app_id == 'lost_void':
            record = ctx.run_context.get_run_record(self.app_id, ctx.current_instance_idx)
            self.log_info(f'迷失之地计划：{app_config.extra_task}；'
                          f'今日 {record.daily_run_times}/{app_config.daily_plan_times} 次；'
                          f'本周 {record.weekly_run_times}/{app_config.weekly_plan_times} 次；'
                          f'悬赏已满额：{"是" if record.bounty_commission_complete else "否"}')

    @dry_run.task_scope
    def run(self):
        self.completion_notice = None
        try:
            if not dry_run.resuming_anchor() and not dry_run.patrol_route():
                self.apply_options()
        except Exception as exc:
            self.log_error(f'配置未能应用，任务已停止：{exc}', notify=True)
            raise
        self.stop_battle_triggers()
        with application_inputs(self):
            return self._run_application()

    def _run_application(self):
        ctx = self.ctx
        ctx.init_for_application()

        run_result = ctx.run_context.run_application(
            self.app_id, instance_idx=ctx.current_instance_idx)
        from src.tasks.app_option_ui import PLAN_LIST_APPS
        if self.app_id in PLAN_LIST_APPS:
            app_config = ctx.run_context.get_config(self.app_id, instance_idx=ctx.current_instance_idx)
            self.config['plan_list'] = json.dumps([item.to_dict() for item in app_config.plan_list], ensure_ascii=False)

        if not dry_run.resuming_anchor() and not dry_run.patrol_route():
            execute_after_done(ctx, run_result, after_done_request(self.config))
        self.report_run_result(run_result)

    def report_run_result(self, run_result):
        from onedragon.base.operation.application.application_run_context import RunFinishReason
        reason = run_result.finish_reason
        if reason == RunFinishReason.FAILED:
            result = self.ctx.run_context.last_application_result
            detail = getattr(result, 'status', None) or '未返回具体原因，请查看程序节点日志'
            self.info['执行结果'] = f'失败：{detail}'
            self.log_error(f'{self.name}运行失败：{detail}', notify=True)
        else:
            label = {RunFinishReason.COMPLETED: '已完成', RunFinishReason.STOPPED: '已停止',
                     RunFinishReason.NOT_STARTED: '未能启动'}.get(reason, str(reason))
            if reason == RunFinishReason.COMPLETED and self.report_success_status:
                # 成功也可能有需要用户知道的情况，例如体力刷本因电量不足未刷本。
                notice = getattr(self.ctx.run_context.last_application_result, 'status', None)
                if notice:
                    label = f'{label}：{notice}'
            self.info['执行结果'] = label
            self.log_info(f'{self.name}：{label}', notify=True)
            if reason == RunFinishReason.COMPLETED:
                self.completion_notice = f'任务已完成 · {self.name}'
