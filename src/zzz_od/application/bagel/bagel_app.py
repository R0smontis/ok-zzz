# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/app.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import gc
import time
from datetime import datetime
from typing import TYPE_CHECKING

from onedragon.base.config.notify_config import NotifyDetailMode
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from zzz_od.application.zzz_application import ZApplication

from . import bagel_const as const, screenshot, stats, usage
from .defs import MODE_EXTRACT, MODE_RUN, pad_driven

from .defs import MAP_OUTSKIRTS, SELL_MODE_SAFE, CRAFT_DISK_TRIGGER_COUNT
from .operation.check_keycard import BagelCheckKeycard, KeycardStock
from .operation.buy_keycard import BagelBuyKeycard, plan_keycard_orders, valid_keycard_orders
from .time_limit import plan_stop
from .operation.deposit import BagelDeposit
from .operation.enter import BagelEnter
from .operation.exit import BagelExit
from .operation.go_back import BagelReturn
from .operation.operation import (
    BagelOperation,
    BagelRecoverableFailure,
    bagel_result_status,
    bagel_run_events,
    execute_bagel_round,
    in_run_hud,
    release_flow_inputs,
)
from .operation.organize_backpack import BagelOrganizeBackpack
from .operation.pick_keycard import BagelPickKeycard
from .operation.settle import BagelSettleWarehouse
from .operation.store_carried import read_carried_backpack
from .red_collection import RedCollectionError, RedCollectionTracker, STATUS_RED_DONE
from .route import route_stats
from .route.input_worker import TurnRatioMemory
from .route.route_model import BagelRoute, BagelRouteRef, now_iso
from .route.route_recorder import BagelPointRecorder
from .route.route_stats import (
    BagelRouteRecord,
    BagelRouteRecorder,
)
from .route.route_store import (
    BagelRouteCatalog,
    BagelRouteConfigError,
    BagelRouteStore,
)
from .route.route_walker import BagelRouteWalker
from .route.spawn import SPAWN_HIT, fresh_spawn_frame, match_spawn
from .stats import BagelRunStats, BagelSafeLedger
from .status import publish_status
from .vision import screen
from .vision.map_locator import MapLocator, MultiMapLocator, crop_minimap, load_map_locators
from .vision.slots import safe_occupied_indices
from .operation.craft_disk import MIN_DISKS_TO_CRAFT, BagelCraftDisk

if TYPE_CHECKING:
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

    from .bagel_config import BagelConfig
    from .route.route_model import BagelSpawnPoint
    from .bagel_run_record import BagelRunRecord
    from .vision.timer import ExtractionBudget
    from .stats import BagelRound


def _warehouse_clean_plan(config: BagelConfig) -> tuple[bool, tuple[tuple[str, ...], ...]]:
    if getattr(config, 'sell_mode', None) == SELL_MODE_SAFE:
        return config.auto_clean_warehouse, ()
    groups = config.clean_filter_groups()
    enabled = config.auto_clean_warehouse
    if enabled and not groups:
        # 原始空配置仍交给结算拒绝，只有完整步骤全部受保护时才只入仓。
        steps = config.clean_steps
        if (steps and len(config.keycard_skipped_steps()) == len(steps)
                and all(step.qualities for step in steps)):
            log.info('贝果结算：所有清理步骤仅含受保护的门禁卡，本次只入仓')
            enabled = False
    return enabled, groups


def collect_round_garbage() -> None:
    """局间做一次完整垃圾回收，释放上一局留在循环引用里的截图和操作。

    框架的操作对象普遍自引用（如「检测游戏窗口」节点的闭包），引用计数归不了零，
    只能等完整垃圾回收。完整回收按对象数量触发，不看内存，长时间运行时
    每个操作留下的 1080p 截图会持续累积。这里放在局与局之间，不在路线执行循环内。
    """
    started = time.perf_counter()
    collected = gc.collect()
    log.info('贝果局间垃圾回收：回收 %s 个对象，用时 %.0f ms', collected, (time.perf_counter() - started) * 1000)


class BagelApp(ZApplication):
    """支持出生点收集并按成功入仓局数循环。"""

    MAX_UNSUPPORTED_SPAWN_ROUNDS: int = 4
    """同一任务连续未命中已开启路线的局数上限；避免无限进退空跑。"""
    STATUS_ANCHOR_SKIP: str = BagelRouteWalker.STATUS_ANCHOR_MISS
    STATUS_A: str = '已进入局内，开始识别出生点'
    STATUS_RECORD = '开始录制路线'
    STATUS_RECORD_END = '录制已结束'
    STATUS_KEYCARD_MISSING: str = '刷卡处显示没有该房间的门禁卡'
    STATUS_CARD_KEPT: str = '安全箱只剩门禁卡，留到下一局'
    STATUS_CARDS_OUT: str = '仓库没有可用的该房间门禁卡'
    """仓库已没有该房间的卡，或只剩保留张数。"""
    STATUS_MIN_PROFIT: str = '安全箱收益未达到最低要求'

    def __init__(
        self, ctx: ZContext, config: BagelConfig, record: BagelRunRecord,
    ) -> None:
        """注入工厂对应账号、分组的配置。"""
        super().__init__(
            ctx,
            app_id=const.APP_ID,
            op_name=const.APP_NAME,
            need_check_game_win=True,
            run_record=record,
        )
        self.config: BagelConfig = config
        self.attempts: int = 0
        self._unsupported_spawn_rounds: int = 0
        """连续没有命中已开启路线的局数；命中支持路线后清零。"""
        self.success_rounds: int = 0
        self.earned_profit: int = 0
        """本次任务成功入仓局的已核实安全箱带出价值累计；只计正常入仓局。"""
        self._round_profit_credited: bool = False
        """本局收益是否已计入累计，防止同一局结算节点重复进入时重复累计。"""
        self._no_profit_rounds = 0
        self.rounds_since_sell: int = 0
        self.empty_rounds: int = 0
        self.defeat_rounds: int = 0
        self.consecutive_failures: int = 0
        """全局连续失败局数；任一局成功入仓后清零。"""
        self.route_failures: dict[str, int] = {}
        """各路线的连续失败局数，键为路线引用；只有该路线成功入仓才清零。"""
        self.failure_retry_pending: bool = False
        self.failure_reason: str | None = None
        self.failure_history: list[dict[str, object]] = []
        self._spawn_hud_misses: int = 0
        self.initial_clear_pending: bool = True
        self.last_return_status: str | None = None
        self._stats: BagelRunStats = BagelRunStats()
        """每局收益、红色物品与用时统计；写日志，任务结束推送摘要。"""
        self._round_ledger: BagelSafeLedger | None = None
        """本局路线执行器的安全箱账本；本局没跑路线时为 None。"""
        self._turn_memory: TurnRatioMemory = TurnRatioMemory()
        """跨局转向校准记忆：上一局学到的校准值作下一局起步值，只放内存，不写 turn_dx。"""
        self._round_survey: int | None = None
        """本局调查收益的最后一次有效读数，未知的局不计入收益合计。"""
        self._map_layers: list[MapLocator] | None = None
        """本次运行共用的只读地图层；首次执行路线时加载，运行结束时释放。"""
        self._route_recorder: BagelRouteRecorder = BagelRouteRecorder(self.ctx)
        """路线数据记录：每局写一行，任务结束输出按出生点的汇总表。"""
        self._selected_route: BagelRouteRef | None = None
        self._round_map_id: str | None = None
        self._round_spawn: BagelSpawnPoint | None = None
        self._round_route: BagelRoute | None = None
        """本局的地图、出生点和执行的路线；没定位或没跑路线时为 None。"""
        self._round_combat = None
        self._round_budget: ExtractionBudget | None = None
        """战斗或带预设撤离时，路线和锚点共用本局战斗守卫。"""
        self._route_rounds: int = 0
        """本次任务写入的路线数据记录局数；为 0 时不输出汇总表。"""
        self._route_reported: bool = False
        self._card_in_safe: bool = False
        """开房卡模式：安全箱里是否还有没用掉的门禁卡。入场核对到 1 件时置真，刷开门或入仓后置假。"""
        self._round_card_swiped: bool = False
        """开房卡模式：本局是否已刷开房卡门。"""
        self._round_pickup_presses: int = 0
        """本局为拾取点按 F 的次数（含地面拾取与容器全部拾取）。"""
        self._round_needs_organize: bool = False
        """本局是否存在尚未整理进安全箱的新拾取；为 False 时退出前不打开背包。"""
        self._cards_out: bool = False
        """开房卡模式：挑卡时仓库已没有该房间的卡；本局收尾后结束任务。"""
        self._buy_card_attempted: bool = False
        """开房卡模式：当前轮次是否已尝试过自动购买房卡，防止循环购买。"""
        self._warehouse_capacity: tuple[int, int] | None = None
        """开房卡模式：最近一次挑卡发现没卡时读到的仓库 (占用, 容量)，读不到为 None；自动买卡按它定张数。"""
        self._init_investigation()
        self._keycard_room_name: str = ''
        """开房卡模式：目标房间的显示名称，启动检查时读出。"""
        self._red_tracker: RedCollectionTracker | None = None
        """红色品质收集模式：图鉴拥有状态；其他模式为 None。"""
        self._red_scanned_task: bool = False

    def execute(self) -> OperationResult:
        """正式应用返回前完成本次运行的事件收尾。"""
        with bagel_run_events(self):
            try:
                result = super().execute()
                if dry_run.resuming_anchor():
                    log.info('贝果接手撤离锚点结束，%s，耗时 %.1f 秒', result.status, self.operation_usage_time)
                    return result
                if self.run_record is not None and not self._breakpoint_name(result):
                    self.run_record.update('retry_summary', {
                        'consecutive_failures': self.consecutive_failures,
                        'route_failures': self.route_failures,
                        'limit': self.config.max_consecutive_failures,
                        'failures': self.failure_history,
                        'success_rounds': self.success_rounds,
                        'stop_reason': result.status,
                        'stop_detail': str(result.data) if result.data is not None else None,
                    })
                target = self._target_profit_value()
                earned = getattr(self, 'earned_profit', 0)
                progress = f'已核实收益累计={earned}/{target}；' if target > 0 else ''
                log.info(
                    '贝果任务结束：%s；入场=%s，成功=%s，失败结算=%s，连续空箱=%s；%s'
                    '连续失败=%s/%s；最近正常结算返回=%s；耗时=%.1f秒',
                    result.status, self.attempts, self.success_rounds, self.defeat_rounds,
                    self.empty_rounds, progress, self.consecutive_failures, self.config.max_consecutive_failures,
                    self.last_return_status or '未记录', self.operation_usage_time,
                )
                return result
            finally:
                release_flow_inputs(self.ctx)
                try:
                    self._stats.finish_task()
                except Exception:
                    log.error('输出贝果统计总表失败', exc_info=True)
                self._report_routes()

    def _breakpoint_name(self, result: OperationResult) -> str | None:
        if result.success or not self.is_intentional_stop(result.status) or not dry_run.previewing():
            return None
        hits = dry_run.hits()
        return hits[-1]['node'] if hits else None

    def after_operation_done(self, result: OperationResult) -> None:
        """正式任务停止也保存现场，程序错误或收尾失败不能只留下旧的局内截图。"""
        unexpected_stop = not result.success and not self._breakpoint_name(result)
        try:
            if unexpected_stop and self.last_screenshot is not None:
                self.screenshot()
                path = screenshot.save_screenshot(self.ctx, self.last_screenshot, 'BagelApp')
                usage.log_screenshot(path)
            elif unexpected_stop:
                log.warning('没有可保存的现场截图。请查看相关日志。')
        except Exception:
            log.error('保存贝果任务停止截图时发生异常', exc_info=True)
            log.warning('本次未确认保存现场截图。请查看相关日志。')
        finally:
            if unexpected_stop:
                if result.data is not None:
                    log.info('贝果停止详情：%s', result.data)
                log.info(usage.stop_guidance(result.status))
                if not self.is_intentional_stop(result.status):
                    usage.log_feedback()
            self._finish_stats(result)
            self._map_layers = None
            self._recording_locator = None
            super().after_operation_done(result)

    def _finish_stats(self, result: OperationResult) -> None:
        """输出统计总表并推送摘要；只写统计，出错不影响停止流程。"""
        try:
            self._stats.finish_task()
        except Exception:
            log.error('输出贝果统计总表失败', exc_info=True)
        self._report_routes()
        if self._breakpoint_name(result):
            return
        try:
            self._push_summary(result)
        except Exception:
            log.error('推送贝果收益摘要失败', exc_info=True)

    def _record_route(self, finished: BagelRound | None) -> None:
        """把收尾的这一局写入路线数据记录；未完成的局不写。只写记录，出错不影响流程。

        Args:
            finished: ``BagelRunStats.finish_round`` 返回的这一局。
        """
        if finished is None or finished.outcome == stats.OUTCOME_UNFINISHED:
            return
        try:
            route = self._round_route
            self._route_recorder.append(BagelRouteRecord(
                ended_at=now_iso(),
                instance=self.ctx.current_instance_idx,
                map_id=self._round_map_id,
                spawn_id=self._round_spawn.spawn_id if self._round_spawn is not None else None,
                route_source=route.source if route is not None else None,
                route_id=route.route_id if route is not None else None,
                route_name=route.name if route is not None else None,
                route_version=route_stats.route_version(route) if route is not None else None,
                outcome=finished.outcome,
                seconds=round(finished.seconds, 1),
                income=finished.income,
                red=stats.red_counts(finished.items),
            ))
            self._route_rounds += 1
        except Exception:
            log.error('记录贝果路线数据失败', exc_info=True)

    def _report_routes(self) -> None:
        """任务结束输出路线数据汇总表；本次任务没写入记录时不输出，重复调用只输出一次。"""
        if self._route_reported or self._route_rounds == 0:
            return
        self._route_reported = True
        try:
            catalog = BagelRouteStore(self.ctx).load_catalog()
            for line in route_stats.report_lines(self._route_recorder.load(), catalog):
                log.info('贝果路线数据：%s', line)
        except Exception:
            log.error('输出贝果路线数据汇总失败', exc_info=True)

    def _push_summary(self, result: OperationResult) -> None:
        """任务结束推送收益摘要，按本应用的节点通知设置发送；用户手动停止不推送。

        正常结束和异常停止都可能发生在任一节点，不能只靠单个节点的 ``@node_notify``，
        所以在这里按节点通知的同一套规则发送：关闭不发，仅失败时只在异常停止时发，
        合并时放进通知池，由框架在应用结束时一起发出。
        """
        if self.ctx.run_context.is_context_stop:
            return
        if not self.ctx.notify_config.enable_notify or not self.ctx.run_context.is_app_need_notify(self.app_id):
            return
        mode = self.ctx.notify_config.get_app_detail_mode(self.app_id)
        if mode == NotifyDetailMode.OFF.value.value:
            return
        if mode == NotifyDetailMode.ERROR_ONLY.value.value and result.success:
            return
        # 失败原因常带「；」后的细节，推送只取第一段。
        stop_reason = None if result.success else str(result.status).split('；')[0]
        summary = self._stats.summary(stop_reason)
        if summary is None:
            return
        title = f'{gt("任务")}「{gt(const.APP_NAME)}」{gt("收益统计")}'
        content = f'{title}\n{summary}'
        if mode == NotifyDetailMode.MERGE.value.value:
            self.ctx.run_context.notify_pool.add(content=content)
        else:
            self.ctx.push_service.push_async(title=self.ctx.notify_config.title, content=content)

    def _execute_one_round(self) -> OperationRoundResult:
        """初始化以外的程序异常也直接停止，不获得业务重开额度。"""
        return execute_bagel_round(self)

    def handle_pause(self) -> None:
        """暂停释放按键，不打断当前拖拽，也不重置累计状态；暂停时长不计入统计用时。"""
        release_flow_inputs(self.ctx, release_mouse=False)
        self._auction_interrupted = True
        self._stats.pause()
        super().handle_pause()

    def handle_resume(self) -> None:
        """恢复后统计继续计时。"""
        self._stats.resume()
        super().handle_resume()

    def handle_init(self) -> None:
        """新任务重置计数；子操作切换和暂停恢复不调用此初始化。"""
        super().handle_init()
        self.attempts = 0
        self._unsupported_spawn_rounds = 0
        self.success_rounds = 0
        self.earned_profit = 0
        self._round_profit_credited = False
        self._no_profit_rounds = 0
        self.rounds_since_sell = 0
        self.empty_rounds = 0
        self.defeat_rounds = 0
        self.consecutive_failures = 0
        self.route_failures = {}
        self.failure_retry_pending = False
        self.failure_reason = None
        self.failure_history = []
        self._spawn_hud_misses = 0
        self.initial_clear_pending = True
        self.last_return_status = None
        self._stats = BagelRunStats()
        self._round_ledger = None
        self._round_survey = None
        self._reset_round_route()
        self._route_rounds = 0
        self._route_reported = False
        self._card_in_safe = False
        self._round_card_swiped = False
        self._cards_out = False
        self._buy_card_attempted = False
        self._warehouse_capacity = None
        self._init_investigation()
        self._keycard_room_name = ''
        self._selected_route = None
        self._red_tracker = None
        self._red_scanned_task = False
        self._route_recorder.prune()
        screenshot.prune_screenshots(self.ctx)

    def _init_investigation(self) -> None:
        self._stop_plan = None
        self._room_names: dict[str, str] = {}
        self._available_cards: tuple[str, ...] = ()
        self._buy_pending: dict[str, int] = {}
        self._cards_bought = 0
        self._stock: KeycardStock | None = None
        self._carried_disks = 0
        self._protect_lost_items = False
        self._auction_checked = False

    def _time_limit_reason(self) -> str | None:
        plan = getattr(self, '_stop_plan', None)
        if plan is not None and plan.remaining_seconds(datetime.now()) <= 0:
            return plan.stop_text
        return None

    def _reset_round_route(self) -> None:
        """新的一局开始前清空地图、出生点和路线。"""
        self._auction_interrupted = False
        self._auction_exit_week = None
        self._round_combat = None
        self._round_budget = None
        self._round_map_id = None
        self._round_spawn = None
        self._round_route = None
        self._round_card_swiped = False
        self._round_pickup_presses = 0
        self._round_needs_organize = False
        self._recording_locator: MultiMapLocator | None = None
        self._recording_frame_at: float | None = None

    def _count_round_failure(self) -> None:
        """失败局计入全局连续失败；已执行路线时同时计入该路线。"""
        self.consecutive_failures += 1
        if self._round_route is not None:
            key = str(self._round_route.ref)
            self.route_failures[key] = self.route_failures.get(key, 0) + 1

    def _clear_round_failures(self) -> None:
        """成功入仓清零全局计数和本局路线的计数；其他路线的计数保留。"""
        self.consecutive_failures = 0
        if self._round_route is not None:
            self.route_failures.pop(str(self._round_route.ref), None)

    def _round_route_failures(self) -> int:
        """本局路线的连续失败局数；本局没跑路线时为 0。"""
        if self._round_route is None:
            return 0
        return self.route_failures.get(str(self._round_route.ref), 0)

    def _route_combat_enabled(self) -> bool:
        mode = getattr(self.config, 'mode', None)
        return (self.config.is_combat
                or mode == MODE_RUN and getattr(self.config, 'run_combat', False) is True
                or mode == MODE_EXTRACT and getattr(self.config, 'extract_combat', False) is True)

    def _needs_combat_guard(self) -> bool:
        """关闭沿途应战时，带预设撤离仍在最后一段和锚点应战。"""
        return self._route_combat_enabled() or (
            self.config.uses_loadout and bool(self.config.loadout_preset)
        )

    def _target_profit_value(self) -> int:
        """读取本次任务的累计目标收益；非整数或非正整数视为未设置。"""
        value = getattr(self.config, 'target_profit', 0)
        return value if type(value) is int and value > 0 else 0

    def _profit_stalled(self) -> bool:
        return (self._target_profit_value() > 0
                and self._no_profit_rounds >= self.config.max_consecutive_failures)

    def _failure_progress(self) -> str:
        """连续失败进度的日志文本；本局跑了路线时带上该路线的计数。"""
        limit = self.config.max_consecutive_failures
        progress = f'连续失败 {self.consecutive_failures}/{limit}'
        if self._round_route is not None:
            progress += f'，路线「{self._round_route.name}」连续失败 {self._round_route_failures()}/{limit}'
        return progress

    def _record_round_income(self, read_hud: bool) -> None:
        """把本局调查收益和带出物品记入统计；只写统计，出错不影响流程。

        Args:
            read_hud: 是否先截一张新图读 HUD。失败局已在结算画面，HUD 不可见。
        """
        try:
            value: int | None = None
            if read_hud:
                self.screenshot()
                value = stats.parse_value(screen.read_area(
                    self.ctx, self.last_screenshot, '贝果-局内', '调查收益',
                ))
            if self._round_ledger is not None:
                self._stats.set_items(self._round_ledger.report())
            self._stats.set_income(value if value is not None else self._round_survey)
        except Exception:
            log.error('记录贝果本局收益失败', exc_info=True)

    @operation_node(
        name='检查贝果运行条件', is_start_node=True, screenshot_before_round=False,
    )
    def check_ready(self) -> OperationRoundResult:
        """校验配置和路线选择；是否零携带由入场时的当前画面确认。

        路线选择无效时拒绝开始，不自动换成其他路线。
        """
        if dry_run.resuming_anchor():
            return self.round_success('仅接手撤离锚点')
        try:
            self.config.validate()
            if getattr(self.config, 'stop_mode', '') in ('clock', 'duration'):
                now = datetime.now()
                self._stop_plan = plan_stop(now, now, self.config.stop_mode,
                                            self.config.stop_at_time, self.config.max_run_hours)
            if self.config.is_red_collection:
                self._red_tracker = RedCollectionTracker(self.ctx)
            if self.config.uses_loadout and not pad_driven(self.ctx):
                raise ValueError('撤离和战斗模式需要后台手柄模式')
            if not pad_driven(self.ctx) and self._route_combat_enabled():
                raise ValueError('跑刀遇敌战斗需要后台手柄模式')
            if self.config.is_record:
                if not any(spawn.map_id == self.config.map for spawn in BagelRouteStore(self.ctx).load_spawns()):
                    raise ValueError(f'{self.config.map}没有登记的出生点')
                self._map_layers = load_map_locators(map_id=self.config.map)
                return self.round_success()
            catalog = BagelRouteStore(self.ctx).load_catalog()
            if getattr(self.config, 'is_rally', False) is True:
                room_name = None
                for map_id in self.config.rally_run_maps:
                    catalog.validate_run_selection(map_id, self.config.run_difficulty, rally=True)
                if self.config.uses_keycard:
                    room_name = self._check_keycard_ready(catalog)
            elif self.config.is_keycard:
                room_name = self._check_keycard_ready(catalog)
                self._keycard_room_name = room_name
            elif self.config.route_override:
                self._selected_route = catalog.selected_run(
                    self.config.route_override, self.config.map, require_extract=self.config.uses_loadout,
                )
                route = catalog.route(self._selected_route)
                if not catalog.spawn(route.spawn_id).appears_in(self.config.run_difficulty):
                    raise ValueError('指定路线不适用于当前难度或仅限拉力调查')
                room_name = None
            else:
                room_name = None
                problems = catalog.selection_problems(self.config.map)
                if problems:
                    raise ValueError('；'.join(problems))
                map_name = self.config.map
                if catalog.active_count(map_name, getattr(self.config, 'run_difficulty', None)) == 0:
                    if self.config.uses_loadout:
                        raise ValueError(f'{map_name}没有开启路线，请先录制或选择以撤离点收尾的路线')
                    raise ValueError(f'{map_name}没有开启的跑刀路线，先在路线编辑器里为{map_name}的出生点开启路线')
            if self.config.uses_loadout and not self.config.route_override:
                # 撤离/战斗模式要求每条开启的跑刀路线都以撤离点收尾；
                # 没录撤离点的路线走完后只能暂停退出，失去撤离的意义。
                from .route.route_model import EXTRACT
                missing = []
                for spawn in catalog.spawns:
                    if spawn.map_id != self.config.map or not spawn.appears_in(self.config.run_difficulty):
                        continue
                    ref = catalog.active_ref(spawn.spawn_id)
                    route = catalog.route(ref) if ref is not None else None
                    if route is not None and (not route.points or route.points[-1].kind != EXTRACT):
                        missing.append(f'{spawn.name}「{route.name}」')
                if missing:
                    raise ValueError(
                        f'{"战斗" if self.config.is_combat else "撤离"}模式要求路线末点是撤离点，以下路线缺少撤离点：'
                        + '、'.join(missing)
                    )
            if self._needs_combat_guard():
                # 在套用预设前确认战斗模板可加载。
                from .operation.combat import build_combat_guard
                try:
                    build_combat_guard(self.ctx)
                except Exception as error:  # noqa: BLE001 - init_auto_op 抛裸 Exception
                    if self.config.is_combat:
                        mode = '战斗'
                    elif self.config.uses_loadout:
                        mode = '预设撤离' if self.config.loadout_preset else '撤离'
                    else:
                        mode = '跑刀'
                    raise ValueError(f'{mode}模式的自动战斗模板无法加载：{error}') from error
        except (OSError, ValueError, BagelRouteConfigError, RedCollectionError) as error:
            return self.round_fail(f'贝果配置无效：{error}')
        if not self.config.is_keycard:
            for spawn in catalog.spawns:
                if spawn.map_id != self.config.map:
                    continue
                ref = catalog.active_ref(spawn.spawn_id)
                route = catalog.route(ref) if ref is not None else None
                log.info('贝果出生点 %s：%s', spawn.name, f'开启「{route.name}」' if route is not None else '未开启路线')
        usage.log_start(self.config, room_name)
        if self.config.is_red_collection and self._red_tracker is not None:
            log.info(
                '贝果红色图鉴：资料库 %s（%s），上次扫描 %s；%s；待收集：%s',
                self._red_tracker.catalog.game_version, self._red_tracker.catalog.checked_at,
                self._red_tracker.state.scanned_at or '无', self._red_tracker.summary_text(),
                self._red_tracker.missing_preview(),
            )
        return self.round_success()

    def _red_missing_names(self) -> tuple[str, ...]:
        """红品模式未拥有清单物品名；其他模式返回空元组。"""
        if not getattr(self.config, 'is_red_collection', False) or self._red_tracker is None:
            return ()
        return self._red_tracker.missing_names

    def _check_keycard_ready(self, catalog: BagelRouteCatalog) -> str:
        """开房卡启动检查：房间已登记且与所选地图一致、房间段与入口段有效、至少一个出生点开启了入口段。

        Returns:
            房间显示名称。

        Raises:
            ValueError: 任一条件不满足。
        """
        rally = self.config.is_rally
        if rally and set(self.config.rally_keycard_maps) != {MAP_OUTSKIRTS}:
            raise ValueError('当前仅城郊幻境有门禁卡房间')
        map_id = MAP_OUTSKIRTS if rally else self.config.map
        selected = set(self.config.keycard_rooms)
        for room_id in selected:
            catalog.selected_room(room_id, map_id)
        self._room_names = {}
        for room in catalog.rooms:
            if room.room_id not in selected:
                continue
            problem = catalog.keycard_problem(room.room_id)
            if problem:
                raise ValueError(problem)
            choice = catalog.keycard_selection(room.room_id)
            if choice.room is None or not any(
                choice.entries.get(spawn.spawn_id) and spawn.appears_in(self.config.run_difficulty, rally=rally)
                for spawn in catalog.spawns
            ):
                raise ValueError(f'{room.name}没有可用入口或房间段')
            self._room_names[room.room_id] = room.name
        return '、'.join(self._room_names.values())

    @node_from(from_name='检查贝果运行条件', status='仅接手撤离锚点', ignore_status=False)
    @operation_node(name='接手撤离锚点', screenshot_before_round=False)
    def resume_anchor(self) -> OperationRoundResult:
        """仅在单次调试中接手已选锚点。以胜负结算页为终点，不处理仓库或重新入场。"""
        from .operation.extract import BagelExtract
        if not dry_run.resuming_anchor():
            return self.round_fail('锚点接手任务已取消')
        return self.round_by_op_result(BagelExtract(self.ctx, resume_only=True).execute())

    @node_from(from_name='检查贝果运行条件')
    @node_from(from_name='返回入口')
    @node_from(from_name='判断成功局数', status='继续入场')
    @node_from(from_name='自动购买房卡', status='购买房卡成功', ignore_status=False)
    @operation_node(name='零携带入场', screenshot_before_round=False)
    def enter(self) -> OperationRoundResult:
        """入场次数按实际局内 HUD 计数；无路线出生点最多连续重开四次。"""
        reason = self._time_limit_reason()
        if reason:
            return self.round_success('已到停止时间', data=reason)
        self.screenshot()
        allow_clear_loadout = self.initial_clear_pending and not self.config.is_record
        # 资格在调用入场前消耗，不能等出生识别增加 attempts 才关闭。
        self.initial_clear_pending = False
        if not allow_clear_loadout and all(
            self.round_by_find_area(self.last_screenshot, '贝果-仓库', name).is_success
            for name in ('放入仓库', '返回研究站')
        ):
            occupied = safe_occupied_indices(self.last_screenshot)
            backpack = read_carried_backpack(self.ctx, self.last_screenshot)
            if occupied is None or backpack is None:
                return self.round_fail('结算仓库背包或安全箱状态不明，禁止开始新局')
            if backpack[0]:
                return self.round_fail('结算仓库背包仍有物资，禁止开始新局')
            # 开房卡留到下一局的门禁卡占安全箱 1 格。
            allowed = 1 if self.config.is_keycard and self._card_in_safe else 0
            if len(occupied) > allowed:
                return self.round_fail('结算仓库安全箱仍有物资，先核对去向，禁止开始新局')
        self._spawn_hud_misses = 0
        retrying_failure = self.failure_retry_pending
        if retrying_failure:
            self.failure_retry_pending = False
            log.warning('贝果失败重开：%s；%s', self.failure_reason, self._failure_progress())
        log.info('贝果收集：准备第 %s 次入场', self.attempts + 1)
        self._stats.start_round(self.attempts + 1)
        self._round_ledger = None
        self._round_profit_credited = False
        self._round_survey = None
        self._reset_round_route()
        rooms = getattr(self, '_room_names', {})
        keycard = self.config.is_keycard and not rooms
        claim = (getattr(self.config, 'claim_auction_coin', False) is True and not self._auction_checked
                 and self.run_record is not None and not self.run_record.is_auction_coin_claimed_today)
        auto_clean, groups = _warehouse_clean_plan(self.config)
        red_tracker = None
        if self.config.is_red_collection and not self._red_scanned_task:
            red_tracker = self._red_tracker
            self._red_scanned_task = True
        preset = self.config.loadout_preset if self.config.uses_loadout else None
        operation = BagelEnter(
            self.ctx, allow_clear_loadout=allow_clear_loadout, allow_world_recovery=True,
            prepare_shortcut_entry=allow_clear_loadout,
            recovery_auto_clean=(auto_clean and not self.config.is_record and not self._protect_lost_items
                                 and getattr(self.config, 'sell_mode', None) != SELL_MODE_SAFE),
            recovery_filter_groups=groups,
            difficulty=self.config.run_difficulty,
            map_name=self.config.entry_map_name if getattr(self.config, 'is_rally', False) is True else self.config.map,
            card_rooms=tuple(rooms.items()), buy_pending=getattr(self, '_buy_pending', None),
            claim_auction=claim,
            carry_card=keycard,
            card_in_safe=keycard and self._card_in_safe,
            card_room_name=self._keycard_room_name if keycard else None,
            card_template=self.config.keycard_template if keycard else None,
            card_reserve=self.config.keycard_reserve if keycard or rooms else 0,
            loadout_preset=preset or None,
            max_loadout_value=self.config.max_loadout_value if preset else 0,
            support_only=self.config.uses_loadout and self.config.is_combat and not preset,
            red_tracker=red_tracker,
        )
        if rooms and self.config.is_rally and self.config.rally_run_maps and not self.config.auto_buy_keycard:
            operation.allow_cardless_run = True
        result = operation.execute()
        checkpoint = self._breakpoint_name(result)
        if checkpoint:
            # 备战演练会预先登记下一局。只撤销尚未出发的登记，保留上一局和已入场的结果。
            if not operation.entry_requested or checkpoint in ('贝果-确认入场提示', '贝果-零投资入场'):
                self._stats.cancel_round()
            return self.round_by_op_result(result)
        if claim:
            self._auction_checked = True
            if operation.claimed_auction:
                self.run_record.mark_auction_coin_claimed()
        if rooms and (result.success or result.status in BagelCheckKeycard.STOP_STATUSES):
            self._stock = operation.stock
            if not isinstance(self._stock, KeycardStock):
                return self.round_fail('未核实门禁卡库存')
            self._buy_pending.clear()
            counts = self._stock.counts
            self._available_cards = tuple(sorted(
                (rid for rid in rooms if counts.get(rid) is not None and counts[rid] > self.config.keycard_reserve),
                key=lambda rid: -counts[rid],
            ))
            if not result.success:
                self._stats.cancel_round()
                return self.round_success(self.STATUS_CARDS_OUT)
            if not self._available_cards and not getattr(self.config, 'is_rally', False):
                return self.round_fail('已选房间均无已确认可用的卡，停止并保留现场')
            self._buy_card_attempted = False
        if self.config.is_red_collection and result.success and result.status == STATUS_RED_DONE:
            self._stats.cancel_round()
            return self.round_success(STATUS_RED_DONE, data=result.data)
        if keycard and not result.success and result.status in BagelPickKeycard.STOP_STATUSES:
            self._warehouse_capacity = result.data
            return self.round_success(self.STATUS_CARDS_OUT)
        if keycard and result.success:
            # 入场核对过安全箱正好 1 件，按带着门禁卡处理。
            self._card_in_safe = True
            self._buy_card_attempted = False
        if retrying_failure and not result.success:
            return self._finish_failed_round(result, '额外入场')
        return self.round_by_op_result(result, wait=1)

    @node_from(from_name='零携带入场', status='已到停止时间', ignore_status=False)
    @operation_node(name='定时结束', screenshot_before_round=False)
    def stop_at_deadline(self) -> OperationRoundResult:
        return self.round_success(self._time_limit_reason() or '已到停止时间')

    @node_from(from_name='零携带入场', status=STATUS_RED_DONE)
    @operation_node(name='红品收集已完成', screenshot_before_round=False)
    def red_collection_done(self) -> OperationRoundResult:
        """扫描已确认当前可收集红品全部拥有：不进入局内，任务成功结束。"""
        self._stats.cancel_round()
        summary = self._red_tracker.summary_text() if self._red_tracker is not None else ''
        log.info('贝果红色图鉴：%s，任务结束', summary)
        if self._red_tracker is not None:
            self._red_tracker.publish(phase='红品收集')
        return self.round_success(STATUS_RED_DONE, data=summary)

    def _pick_card_in_warehouse(self) -> None:
        """开房卡：结算入仓后就地挑下一局的卡。仓库没卡则记下，本局收尾后结束任务。

        其他失败只写日志，下一局入场在备战发现安全箱为空时再挑一次。
        """
        if getattr(self, '_room_names', None) or not self.config.is_keycard or self._card_in_safe:
            return
        self.screenshot()
        result = BagelPickKeycard(
            self.ctx, self._keycard_room_name, self.config.keycard_template, from_prepare=False,
            reserve=self.config.keycard_reserve,
        ).execute()
        self.screenshot()
        if result.success:
            self._card_in_safe = True
            self._buy_card_attempted = False
        elif result.status in BagelPickKeycard.STOP_STATUSES:
            self._cards_out = True
            self._warehouse_capacity = result.data
        else:
            log.warning('贝果开房卡：结算仓库挑卡未完成（%s），下一局在备战再挑', result.status)

    @node_from(from_name='零携带入场', status=STATUS_CARDS_OUT, ignore_status=False)
    @operation_node(name='门禁卡用完结束', screenshot_before_round=False)
    def finish_cards_out(self) -> OperationRoundResult:
        """入场挑卡时仓库已没有该房间的卡：若开启自动买卡则去商店购买，否则正常结束任务。"""
        if self._time_limit_reason() or self._cards_bought >= self.config.buy_keycard_limit:
            return self.round_success(self.STATUS_CARDS_OUT)
        if self.config.auto_buy_keycard and not self._buy_card_attempted:
            self._buy_card_attempted = True
            log.info('贝果开房卡：门禁卡不足，准备自动前往商店买卡')
            return self.round_success('需要自动购买房卡')
        self._buy_card_attempted = False
        log.info('贝果开房卡：%s，任务结束。已成功 %s 局。', self.STATUS_CARDS_OUT, self.success_rounds)
        return self.round_success(self.STATUS_CARDS_OUT)

    @node_from(from_name='门禁卡用完结束', status='需要自动购买房卡', ignore_status=False)
    @node_from(from_name='判断成功局数', status='需要自动购买房卡', ignore_status=False)
    @node_from(from_name='判断连续失败次数', status='需要自动购买房卡', ignore_status=False)
    @operation_node(name='自动购买房卡', screenshot_before_round=False)
    def auto_buy_cards(self) -> OperationRoundResult:
        """自动前往商店购买目标房间门禁卡；张数不超过仓库空位，仓库满了就停止。"""
        if self._time_limit_reason():
            return self.round_success('已到停止时间')
        if not self.config.auto_buy_keycard or self._stock is None or self._buy_pending:
            return self.round_fail('尚未核实门禁卡库存，未购买')
        if self._stock.capacity is None or any(
            type(self._stock.counts.get(r)) is not int or self._stock.counts[r] < 0 for r in self._room_names
        ):
            return self.round_fail('卡包张数或仓库容量不明，未购买')
        quota = self.config.buy_keycard_limit - self._cards_bought
        needs = [(rid, self.config.keycard_reserve + self.config.buy_keycard_count - self._stock.counts[rid])
                 for rid in self._room_names if self._stock.counts[rid] <= self.config.keycard_reserve]
        orders = plan_keycard_orders(needs, quota, self._stock.capacity)
        if not orders:
            return self.round_fail('仓库已满或没有可用购买额度，未购买')
        names = [(self._room_names[rid], count) for rid, count in orders]
        if not valid_keycard_orders(names):
            return self.round_fail('门卡名称或张数无法核实，未购买')
        result = BagelBuyKeycard(self.ctx, names).execute()
        if not result.success:
            return self.round_fail(f'自动购买房卡失败：{result.status}')
        self._buy_pending = {rid: self._stock.counts[rid] + count for rid, count in orders}
        self._cards_bought += sum(count for _, count in orders)
        self._cards_out = False
        return self.round_success('购买房卡成功')

    @node_from(from_name='零携带入场')
    @operation_node(name='识别出生点', timeout_seconds=10)
    def check_spawn(self) -> OperationRoundResult:
        """核实局内画面，录制时单独确认出生点。"""
        status = bagel_result_status(self)
        if status is not None:
            return self.round_fail(status)
        if not in_run_hud(self):
            self._spawn_hud_misses += 1
            if self._spawn_hud_misses < 4:
                return self.round_wait('局内 HUD 暂未识别，再看一帧', wait=0.3)
            return self.round_fail(BagelOperation.STATUS_ROUND_FAILED, data='未识别贝果局内画面')
        self._spawn_hud_misses = 0
        area = self.ctx.screen_loader.get_area('贝果-局内', '定位小地图')
        if area is None:
            if self.config.is_record:
                return self.round_fail(BagelOperation.STATUS_ROUND_FAILED, data='缺少贝果定位小地图区域')
            return self.round_fail('缺少贝果定位小地图区域')
        if self.config.is_record:
            return self._identify_recording_spawn(area.pc_rect)
        self.attempts += 1
        # 出生点识别由路线执行器完成：这里只确认画面是贝果局内并可以开始。
        log.info('第 %s 次入场成功，交给路线执行器识别出生点', self.attempts)
        return self.round_success(self.STATUS_A)

    def _identify_recording_spawn(self, rect) -> OperationRoundResult:
        if not fresh_spawn_frame(self.last_screenshot_time, self._recording_frame_at):
            return self.round_wait('等待录制出生点的新画面', wait=0.25)
        self._recording_frame_at = self.last_screenshot_time
        if self._map_layers is None:
            return self.round_fail('没有可用于录制的地图底图')
        locator = self._recording_locator
        if locator is None:
            locator = self._recording_locator = MultiMapLocator(self._map_layers)
            locator.lock_map(self.config.map)
            self._recording_spawns = BagelRouteStore(self.ctx).load_spawns()
        located = locator.locate(crop_minimap(self.ctx, self.last_screenshot, rect))
        match = match_spawn(self._recording_spawns, located[0].name, located[2]) if located else None
        spawn = match.spawn if match is not None and match.kind == SPAWN_HIT else None
        if spawn is None or spawn != self._round_spawn:
            self._round_spawn = spawn
            return self.round_wait('等待核验录制出生点', wait=0.25)
        self.attempts += 1
        self._recording_locator = None
        self._round_map_id = spawn.map_id
        return self.round_success(self.STATUS_RECORD)

    @node_from(from_name='识别出生点', status=STATUS_RECORD)
    @operation_node(name='录制路线', screenshot_before_round=False)
    def record_route(self) -> OperationRoundResult:
        spawn = self._round_spawn
        if spawn is None:
            return self.round_fail('未确认录制出生点')
        name = f'{spawn.name}-{datetime.now():%Y%m%d-%H%M%S}'

        from .route.recorder_bindings import RecorderBindings
        bindings = RecorderBindings.from_config(self.config.record_keys)
        key_problem = bindings.validate()
        if key_problem is not None:
            return self.round_fail(self.STATUS_RECORD_END, data=f'录制按键绑定：{key_problem}')

        overlay = None
        close_overlay = None
        try:
            from src.tasks.bagel_recorder_overlay import close_recorder_overlay, open_recorder_overlay
            close_overlay = close_recorder_overlay
            overlay = open_recorder_overlay(self.ctx, self.config, bindings, name)
        except Exception:
            log.warning('贝果录制悬浮窗初始化失败，本次录制不显示悬浮窗', exc_info=True)

        def status(message):
            self.ctx.run_context.report_progress('录制路线', message)
            log.info('贝果录制：%s', message)
            if overlay is not None:
                overlay.on_status(message)

        recorder = BagelPointRecorder(
            self.ctx, name, spawn,
            on_status=status,
            on_point=overlay.on_point if overlay is not None else None,
            on_undo=overlay.on_undo if overlay is not None else None,
            on_stats=overlay.on_stats if overlay is not None else None,
            bindings=bindings,
            map_layers=self._map_layers,
        )
        try:
            recorder.run()
        finally:
            if close_overlay is not None:
                close_overlay()
        if recorder.saved_route is None:
            return self.round_fail(self.STATUS_RECORD_END, data=recorder.failure)
        self._round_route = recorder.saved_route
        return self.round_success(self.STATUS_RECORD_END, data=recorder.saved_route.route_id)

    @node_from(from_name='录制路线', status=STATUS_RECORD_END)
    @node_from(from_name='录制路线', success=False, status=STATUS_RECORD_END)
    @operation_node(name='退出录制局', screenshot_before_round=False)
    def finish_recording(self) -> OperationRoundResult:
        """Leave a recording round without counting a failed route or selling items."""
        recording = self._previous_round_result
        if self.ctx.run_context.is_context_stop:
            return self.round_fail('已取消录制')
        release_flow_inputs(self.ctx)
        exited = BagelExit(self.ctx).execute()
        if not exited.success:
            return self.round_fail(f'录制局退出失败：{exited.status}', data=recording.data)
        settled = BagelSettleWarehouse(self.ctx, auto_clean=False).execute()
        if not settled.success:
            return self.round_fail(f'录制局入仓失败：{settled.status}', data=recording.data)
        if not recording.is_success:
            return self.round_fail(recording.data or recording.status or '未保存路线')
        return self.round_success('路线已保存', data=recording.data)

    @node_from(from_name='执行局内流程', status=STATUS_ANCHOR_SKIP)
    @operation_node(name='退出非支持局', screenshot_before_round=False)
    def exit_unsupported(self) -> OperationRoundResult:
        """仅零携带可安全退出重选出生点，预设局不能以暂停退出代替撤离。"""
        if self.config.uses_loadout and self.config.loadout_preset:
            release_flow_inputs(self.ctx)
            return self.round_fail('已携带预设，当前出生点无可用撤离路线，请接管')
        self._stats.set_outcome(stats.OUTCOME_UNSUPPORTED)
        self._stats.set_income(0)
        return self.round_by_op_result(BagelExit(self.ctx).execute())

    @node_from(from_name='退出非支持局')
    @node_from(from_name='判断连续失败次数', status='继续入场')
    @operation_node(name='返回入口', screenshot_before_round=False)
    def return_entry(self) -> OperationRoundResult:
        """返回主页面后开下一局；大世界落点由入场操作重建入口。"""
        result = BagelReturn(self.ctx).execute()
        self._record_route(self._stats.finish_round())
        if result.success and self._unsupported_spawn_rounds >= self.MAX_UNSUPPORTED_SPAWN_ROUNDS:
            reason = (
                f'连续 {self._unsupported_spawn_rounds} 局未命中已开启路线，'
                '已退出并返回贝果入口，停止重开'
            )
            log.error('贝果出生点重选上限：%s', reason)
            return self.round_fail(reason)
        return (
            self._finish_failed_round(result, '返回入口') if self.failure_retry_pending
            else self.round_by_op_result(result)
        )


    def _extraction_budget(self) -> 'ExtractionBudget | None':
        """撤离/战斗模式按难度构造撤离时间预算；其他模式返回 None（walker 不做时间决策）。

        预算线 = 撤离点关闭时间 + 安全余量。容器搜索时间不够时跳过容器，
        倒计时达到预算线时停止移动，交给用户接管。
        """
        if not self.config.uses_loadout:
            return None
        from .defs import EXTRACTION_CLOSES_AT, EXTRACTION_MARGIN_SECONDS
        from .vision.timer import ExtractionBudget
        difficulty = self.config.run_difficulty
        closes_at = EXTRACTION_CLOSES_AT.get(difficulty, 300)
        log.info(
            '贝果撤离：按 %s 构造撤离时间预算，关闭线 %ss + 余量 %ss',
            difficulty, closes_at, EXTRACTION_MARGIN_SECONDS,
        )
        return ExtractionBudget(closes_at=closes_at, margin=EXTRACTION_MARGIN_SECONDS)

    @node_from(from_name='识别出生点', status=STATUS_A)
    @operation_node(name='执行局内流程', screenshot_before_round=False)
    def run_flow(self) -> OperationRoundResult:
        """按出生点开启的路线执行；出生点识别与推进由路线执行器负责。"""
        collect_round_garbage()
        try:
            rally = getattr(self.config, 'is_rally', False) is True
            if self._map_layers is None:
                self._map_layers = load_map_locators(map_id=None if rally else self.config.map)
            combat = None
            if self._needs_combat_guard():
                from .operation.combat import build_combat_guard
                try:
                    combat = build_combat_guard(self.ctx)
                except Exception as error:  # noqa: BLE001 - init_auto_op 抛裸 Exception
                    return self.round_fail(f'路线执行器初始化失败：战斗模板无法加载：{error}')
            self._round_combat = combat
            self._round_budget = self._extraction_budget()
            multi = bool(getattr(self, '_room_names', None))
            record = getattr(self, 'run_record', None)
            low_priority = getattr(self.config, 'active_low_priority_items', None)
            difficulty = getattr(self.config, 'run_difficulty', None)
            walker = BagelRouteWalker(
                self.ctx, blueprint_priority=self.config.blueprint_priority,
                keycard_room=self.config.keycard_room if self.config.is_keycard and not multi else None,
                keycard_rooms=self._available_cards if multi else None,
                keycard_reserve=self.config.keycard_reserve if multi else 0,
                rally_map_modes=self.config.rally_map_modes if rally else None,
                difficulty=difficulty if isinstance(difficulty, str) else None,
                container_scope=getattr(self.config, 'container_scope', 'all'),
                low_priority=low_priority if isinstance(low_priority, dict) else None,
                skip_low_yield=getattr(self.config, 'skip_low_yield', False) is True,
                auction_card_capped=record is not None and record.is_auction_card_capped() is True,
                turn_memory=self._turn_memory,
                organize_backpack=True,
                map_layers=self._map_layers,
                map_id=None if rally else self.config.map,
                route_ref=self._selected_route,
                skip_other_spawns=self._selected_route is not None,
                combat=combat,
                combat_at_extract_only=combat is not None and not self._route_combat_enabled(),
                combat_at_container_only=combat is not None and not self.config.uses_loadout,
                budget=self._round_budget,
                collect_quality=stats.QUALITY_RED if getattr(self.config, 'is_red_collection', False) else None,
                min_profit=getattr(self.config, 'min_profit', 0) or 0,
                target_profit=self._target_profit_value(),
                earned_profit=getattr(self, 'earned_profit', 0),
                missing_targets=self._red_missing_names(),
            )
        except ValueError as error:
            return self.round_fail(f'路线执行器初始化失败：{error}')
        outcome = walker.execute()
        walker.remember_turn_ratio()
        self._round_ledger = walker.ledger
        self._round_survey = walker.survey_value
        self._round_spawn = walker.spawn
        source_route = getattr(walker, 'source_route', None)
        if isinstance(source_route, BagelRoute):
            self._round_route = source_route
        else:
            self._round_route = walker.routes[0] if walker.routes else None
        self._round_map_id = walker.spawn.map_id if walker.spawn is not None else walker.last_map_id
        self._round_card_swiped = walker.card_swiped
        self._round_pickup_presses = walker.pickup_presses
        self._round_needs_organize = walker.needs_backpack_organize
        if getattr(walker, 'lost_items_requested', False) is True:
            # 原装备与本局新物品会混在仓库里，后续局也无法用类型/品质区分。
            self._protect_lost_items = True
            self._carried_disks = 0
            log.info('贝果小拾遗：保护回收物资，本次任务后续结算只入仓，跳过出售和合成')
        if walker.card_swiped:
            self._card_in_safe = False
        if walker.last_screenshot is not None:
            self.last_screenshot = walker.last_screenshot
            self.last_screenshot_time = walker.last_screenshot_time
        if outcome.status == BagelRouteWalker.STATUS_ANCHOR_MISS:
            self._unsupported_spawn_rounds += 1
            log.warning(
                '贝果出生点未命中已开启路线：连续 %s/%s 局',
                self._unsupported_spawn_rounds, self.MAX_UNSUPPORTED_SPAWN_ROUNDS,
            )
        else:
            self._unsupported_spawn_rounds = 0
        if outcome.success:
            if outcome.status == BagelRouteWalker.STATUS_DONE:
                return self.round_success(BagelRouteWalker.STATUS_DONE)
            return self.round_fail('路线执行提前结束，未确认全部路线完成', data=outcome.status)
        if not outcome.success and outcome.status == BagelRouteWalker.STATUS_ANCHOR_MISS:
            # 未命中时由下一节点区分零携带重开与预设局接管。
            return self.round_success(self.STATUS_ANCHOR_SKIP)
        if not outcome.success and outcome.status == BagelOperation.STATUS_EXTRACTED:
            # 撤离结算和失败结算版式相同、只差标题；撤离按正常局退出到仓库，不计失败。
            return self.round_by_op_result(outcome)
        if not outcome.success and outcome.status == BagelRouteWalker.STATUS_TIME_LOW:
            return self.round_by_op_result(outcome)
        if not outcome.success and outcome.status == BagelRouteWalker.STATUS_SPAWN_FAILED:
            # 出生点识别没有稳定结论：按失败局退出，计入连续失败。
            reason = f'{outcome.status}：{outcome.data}' if outcome.data else outcome.status
            return self.round_fail(BagelOperation.STATUS_ROUND_FAILED, data=reason)
        if not outcome.success and outcome.status == BagelRouteWalker.STATUS_KEYCARD_MISSING:
            if not self.config.is_keycard:
                # 跑刀路线的房卡门点已被路线校验拒绝；万一漏过，只按本局失败处理，不停止跑刀任务。
                return self.round_fail(BagelOperation.STATUS_ROUND_FAILED, data=f'{outcome.status}：{outcome.data}')
            return self.round_success(self.STATUS_KEYCARD_MISSING, data=outcome.data)
        if not outcome.success and outcome.status == BagelRouteWalker.STATUS_CONFIG_INVALID:
            return self.round_fail(f'贝果路线配置无效：{outcome.data}')
        if not outcome.success and (
            isinstance(outcome.data, BagelRecoverableFailure)
            or outcome.status == self.STATUS_TIMEOUT
        ):
            reason = outcome.data.reason if isinstance(outcome.data, BagelRecoverableFailure) else outcome.status
            return self.round_fail(BagelOperation.STATUS_ROUND_FAILED, data=reason)
        return self.round_by_op_result(outcome)

    @node_from(from_name='执行局内流程', status=STATUS_KEYCARD_MISSING)
    @operation_node(name='没有门禁卡退出', screenshot_before_round=False)
    def exit_keycard_missing(self) -> OperationRoundResult:
        """刷卡处持卡计数为 0：带的不是这个房间的卡，重开也没用。退出、入仓后停止任务。"""
        previous = self._previous_round_result
        detail = previous.data if previous is not None else None
        release_flow_inputs(self.ctx)
        self._stats.set_outcome(stats.OUTCOME_FAILED)
        self._record_round_income(read_hud=True)
        exited = BagelExit(self.ctx).execute()
        if not exited.success:
            return self.round_fail(f'{self.STATUS_KEYCARD_MISSING}；退出失败：{exited.status}', data=exited.data)
        stored = self._settle_warehouse()
        self._card_in_safe = False
        if not stored.success:
            return self.round_fail(f'{self.STATUS_KEYCARD_MISSING}；入仓失败：{stored.status}', data=stored.data)
        returned = BagelReturn(self.ctx).execute()
        self._record_route(self._stats.finish_round())
        suffix = '' if returned.success else f'；返回入口失败：{returned.status}'
        return self.round_fail(
            f'{self.STATUS_KEYCARD_MISSING}（{detail}），已退出并把安全箱入仓，停止任务。'
            f'请确认安全箱放的是目标房间的门禁卡{suffix}',
        )

    def _needs_safe_valuation(self) -> bool:
        """拾取已整理后，仅在手柄收益目标尚未达标时补看本局未知价值。"""
        ledger = getattr(self, '_round_ledger', None)
        if ledger is None or not pad_driven(self.ctx):
            return False
        minimum = getattr(self.config, 'min_profit', 0) or 0
        target = self._target_profit_value()
        if not minimum and not target:
            return False
        total, complete = ledger.loot_value()
        return not complete and (total < minimum or total + self.earned_profit < target)

    def _minimum_profit_problem(self, action: str) -> str | None:
        """核对本局安全箱带出物资价值是否达到最低收益；达标或未设置返回 None。"""
        target = getattr(self.config, 'min_profit', 0) or 0
        if target <= 0:
            return None
        ledger = self._round_ledger
        if ledger is None:
            return f'没有本局安全箱物品账本，无法核实是否达到最低收益 {stats.format_value(target)}，未{action}'
        total, complete = ledger.loot_value()
        if total < target:
            if not complete:
                return (
                    f'安全箱存在未核实价值的入箱物品，已核实收益 {stats.format_value(total)} '
                    f'尚未达到最低收益 {stats.format_value(target)}，无法确认达标，未{action}'
                )
            return (
                f'安全箱已核实收益 {stats.format_value(total)} 低于最低收益 '
                f'{stats.format_value(target)}，未{action}'
            )
        if not complete:
            log.warning(
                '贝果安全箱仍有未核实价值物品，但已核实收益 %s >= %s，满足最低收益，允许%s',
                stats.format_value(total), stats.format_value(target), action,
            )
        else:
            log.info(
                '贝果最低收益达标：安全箱已核实收益 %s >= %s',
                stats.format_value(total), stats.format_value(target),
            )
        return None

    @node_from(from_name='执行局内流程', status=BagelRouteWalker.STATUS_DONE)
    @node_from(from_name='执行局内流程', success=False, status=BagelOperation.STATUS_EXTRACTED)
    @node_from(from_name='执行局内流程', success=False, status=BagelRouteWalker.STATUS_TIME_LOW)
    @node_from(from_name='识别出生点', success=False, status=BagelOperation.STATUS_EXTRACTED)
    @operation_node(name='正常局退出', screenshot_before_round=False)
    def exit_after_success(self) -> OperationRoundResult:
        """路线完整结束后退出到仓库；存在尚未整理的拾取时先整理背包。退出失败时不入仓或计成功。

        退出只保留安全箱物资，整理把背包里更值钱的物品换进安全箱。
        跑刀与开房卡统一处理：已在最后一个容器内整理且之后未再拾取时直接跳过；
        若末点非容器、容器内整理未完成、或关面板后又触发了拾取，则在这里打开背包兜底整理。
        整理失败时保留现场，防止背包物资因误退出丢失。
        撤离结算已在结算页上，局内输入一律不补发：不整理背包，直接走「继续」进仓库。
        """
        release_flow_inputs(self.ctx)
        previous = self._previous_round_result
        settled = previous is not None and previous.status == BagelOperation.STATUS_EXTRACTED
        if settled:
            log.info('贝果本局已撤离结算，退出前不整理背包')
        elif self.config.uses_loadout and (previous is None or previous.status != BagelRouteWalker.STATUS_DONE):
            reason = previous.status if previous is not None else '路线状态不明'
            return self.round_fail(f'未确认到达撤离点，请接管：{reason}')
        elif previous is not None and previous.status == BagelRouteWalker.STATUS_TIME_LOW:
            log.info('贝果本局剩余时间不足，退出前不整理背包')
        elif not self._round_needs_organize and not self._needs_safe_valuation():
            if self._round_pickup_presses == 0:
                log.info('贝果本局没有点按 F 拾取，退出前不整理背包')
            else:
                log.info('贝果已在最后一个容器内整理背包，退出前不再打开背包')
        else:
            organizer = BagelOrganizeBackpack(
                self.ctx, blueprint_priority=self.config.blueprint_priority, ledger=self._round_ledger,
                collect_quality=stats.QUALITY_RED if getattr(self.config, 'is_red_collection', False) else None,
                min_profit=getattr(self.config, 'min_profit', 0) or 0,
                target_profit=self._target_profit_value(),
                earned_profit=getattr(self, 'earned_profit', 0),
                verify_safe_only=not self._round_needs_organize,
            )
            record = getattr(self, 'run_record', None)
            organizer.auction_card_capped = record is not None and record.is_auction_card_capped() is True
            organized = organizer.execute()
            if organized.status == BagelOperation.STATUS_DEFEATED:
                return self.round_fail(organized.status, data=organized.data)
            if organized.status == BagelOperation.STATUS_EXTRACTED:
                settled = True
            elif not organized.success:
                if (self.config.uses_loadout and previous is not None
                        and previous.status == BagelRouteWalker.STATUS_DONE
                        and organized.status == '背包页不在画面内'):
                    # 撤离/战斗局途中被战斗锁住时背包页打不开；没有发生任何拖拽，
                    # 锚点撤离会保留背包与安全箱全部物资，继续尝试长按锚点。
                    log.warning('贝果整理背包未能打开背包页（%s），撤离模式直接尝试撤离锚点', organized.status)
                else:
                    return self.round_fail(f'背包整理未完成，请接管：{organized.status}', data=organized.data)
        if (not settled and previous is not None
                and previous.status == BagelRouteWalker.STATUS_DONE):
            action = '撤离' if self.config.uses_loadout else '退出'
            problem = self._minimum_profit_problem(action)
            if problem is not None:
                log.warning('贝果最低收益未达标：%s；保留局内现场，不发送%s', problem, action)
                return self.round_fail(self.STATUS_MIN_PROFIT, data=problem)
        if not settled and self.config.uses_loadout:
            # 撤离/战斗模式：路线走完先去撤离锚点长按撤离；成功则结算页直接出现，
            # BagelExit 看到 VICTORY 结算页会直接走「继续」进仓库；
            # 倒计时、画面和交互状态不明确时，不能用暂停退出代替撤离，背包会丢失。
            from .operation.extract import BagelExtract
            from .route.anchor_return import AnchorReturn
            recovery = None
            if self._round_combat is not None and self._round_budget is not None:
                recovery = AnchorReturn.from_route(self._round_route, self._map_layers)
            extracted = BagelExtract(
                self.ctx, combat=self._round_combat, budget=self._round_budget, recovery=recovery,
            ).execute()
            if extracted.success:
                settled = True
                log.info('贝果撤离：锚点撤离成功，结算页已出现')
            elif extracted.status == BagelOperation.STATUS_DEFEATED:
                log.warning('贝果撤离：已确认 DEFEAT 结算，转入失败局结算')
                return self.round_fail(BagelOperation.STATUS_DEFEATED, data=extracted.data)
            else:
                log.warning('贝果撤离未确认（%s），停止并保留现场，未发送退出指令', extracted.status)
                return self.round_fail(f'撤离未确认，请接管：{extracted.status}', data=extracted.data)
        self._record_round_income(read_hud=not settled)
        operation = BagelExit(self.ctx, settlement_only=settled)
        record = getattr(self, 'run_record', None)
        week = record.current_week() if record else None
        result = operation.execute()
        if record and operation.saw_auction_notice is True:
            record.record_auction_card_notice_seen()
        elif result.success and getattr(getattr(self, '_round_ledger', None), 'auction_card_seen', False) is True:
            self._auction_exit_week = week
        self.last_screenshot = operation.last_screenshot
        self.last_screenshot_time = operation.last_screenshot_time
        return self.round_by_op_result(result)

    @node_from(from_name='正常局退出')
    @operation_node(name='结算仓库', screenshot_before_round=False)
    def settle(self) -> OperationRoundResult:
        """背包或安全箱有物且确实入仓才计成功；空仓局仍要返回入口。"""
        target = self._target_profit_value()
        if target > 0:
            projected = getattr(self, 'earned_profit', 0)
            if self._round_ledger is not None:
                projected += self._round_ledger.loot_value()[0]
            finishing = projected >= target
        else:
            finishing = (self.config.max_success_rounds > 0
                         and self.success_rounds + 1 >= self.config.max_success_rounds)
        if getattr(self, '_stop_plan', None) is not None:
            finishing = bool(self._time_limit_reason()) or (target > 0 and finishing)
        result = self._settle_warehouse(finishing=finishing)
        self._record_auction_settlement(result.success)
        if result.success:
            # 结算会清空安全箱；万一没刷门就走完了路线，卡也随之入仓。
            self._card_in_safe = False
            if result.status == BagelDeposit.STATUS_DONE:
                self.success_rounds += 1
                self.empty_rounds = 0
                self._clear_round_failures()
                self._stats.set_outcome(stats.OUTCOME_SUCCESS)
                self._credit_round_profit()
            elif result.status == BagelDeposit.STATUS_EMPTY:
                self.empty_rounds += 1
                self._stats.set_outcome(stats.OUTCOME_EMPTY)
            # 本局之后要结束（达到成功上限或连续空箱上限）就不挑卡，免得把新卡留在安全箱。
            if not finishing and self.empty_rounds < 3 and not self._profit_stalled():
                self._pick_card_in_warehouse()
            log.info('贝果单局结算：第 %s 次入场，结果=%s；成功=%s，连续空箱=%s，出售累计=%s/%s',
                     self.attempts, result.status,
                     self.success_rounds, self.empty_rounds, self.rounds_since_sell, self.config.sell_interval)
        return self.round_by_op_result(result)

    def _record_auction_settlement(self, success: bool) -> None:
        week = getattr(self, '_auction_exit_week', None)
        self._auction_exit_week = None
        if not success or not week or self._auction_interrupted or self.run_record is None:
            return
        run = self.ctx.run_context
        if (run.is_context_running and getattr(run, 'inputs_taken', False) is not True
                and week == self.run_record.current_week()):
            if self.run_record.record_auction_card_miss() == 2:
                log.info('连续两次带出竞拍金卡未见转化，本周金卡仅填补空位')

    def _settle_warehouse(self, finishing: bool = False) -> OperationResult:
        """应用持有本任务出售计数，结算成功后再更新；失败局也复用。"""
        safe_sale = getattr(self.config, 'sell_mode', None) == SELL_MODE_SAFE
        due = safe_sale or self.rounds_since_sell + 1 >= self.config.sell_interval
        auto_clean, groups = _warehouse_clean_plan(self.config)
        protected = getattr(self, '_protect_lost_items', False) is True
        if protected:
            auto_clean, groups = False, ()
        log.info('贝果出售计划：自动清理=%s，累计入仓=%s/%s，本局非空入仓后到期=%s，正常结束补卖=%s',
                 auto_clean, self.rounds_since_sell,
                 self.config.sell_interval, due, finishing)
        options = {}
        if safe_sale and not protected:
            options = dict(sell_mode=SELL_MODE_SAFE, sell_items=self.config.active_sell_items,
                           count_carried_disks=self.config.auto_craft_disk)
        elif not protected and getattr(self.config, 'auto_craft_disk', False) is True:
            options['count_carried_disks'] = True
        result = BagelSettleWarehouse(
            self.ctx, auto_clean, filter_groups=groups,
            sell_due=due or finishing, **options,
        ).execute()
        if result.success:
            data = result.data if isinstance(result.data, dict) else {}
            carried = data.get('carried_s_disks')
            if not safe_sale and data.get('sale_confirmed', data.get('sale_completed')):
                # 仓库模式可能出售前几局入仓的存盘，原计数不能继续作为合成额度。
                self._carried_disks = 0
            elif (not protected and result.status == BagelDeposit.STATUS_DONE
                    and getattr(self.config, 'auto_craft_disk', False) is True
                    and type(carried) is int and carried > 0):
                self._carried_disks += carried
            if (result.status == BagelDeposit.STATUS_DONE and self.config.is_red_collection
                    and self._red_tracker is not None and self._round_ledger is not None):
                acquired = self._round_ledger.loot_names()
                newly = self._red_tracker.record_acquired(acquired)
                if newly:
                    log.info(
                        '贝果红品收集：本局新增拥有 %s｜%s',
                        '、'.join(newly), self._red_tracker.summary_text(),
                    )
                self._red_tracker.publish(phase='结算')
            if isinstance(result.data, dict) and result.data.get('sale_completed'):
                self.rounds_since_sell = 0
                self._stats.record_sale(result.data.get('sale_coins'))
            elif result.status == BagelDeposit.STATUS_DONE:
                self.rounds_since_sell += 1
        return result

    def _credit_round_profit(self) -> None:
        """把本局成功入仓的安全箱已核实价值计入任务累计目标，同一局只计一次。"""
        if getattr(self, '_round_profit_credited', False):
            return
        self._round_profit_credited = True
        ledger = getattr(self, '_round_ledger', None)
        if ledger is None:
            total, complete = 0, False
        else:
            total, complete = ledger.loot_value()
        earned = getattr(self, 'earned_profit', 0) + total
        self.earned_profit = earned
        target = self._target_profit_value()
        if target > 0:
            self._no_profit_rounds = self._no_profit_rounds + 1 if total <= 0 else 0
            value_text = f'{stats.format_value(total)}{"" if complete else "（含未核实项）"}'
            log.info(
                '贝果目标收益：本局已核实带出 %s，累计 %s / %s',
                value_text, stats.format_value(earned), stats.format_value(target),
            )
            publish_status(
                f'目标收益：累计 {stats.format_value(earned)} / {stats.format_value(target)}'
                f'｜本局 {value_text}',
                phase='目标收益', kind='bagel_target',
            )
        elif total or ledger is not None:
            log.info('贝果累计收益：本局已核实带出 %s，累计 %s',
                     stats.format_value(total), stats.format_value(earned))

    @node_from(from_name='结算仓库')
    @operation_node(name='成功局返回入口', screenshot_before_round=False)
    def return_after_success(self) -> OperationRoundResult:
        """最后一局也返回，并记录实际到达的页面。"""
        result = BagelReturn(self.ctx).execute()
        self._record_route(self._stats.finish_round())
        self.last_return_status = result.status if result.success else None
        if (result.success and not self._protect_lost_items and getattr(self.config, 'auto_craft_disk', False) is True
                and getattr(self, '_carried_disks', 0) >= CRAFT_DISK_TRIGGER_COUNT
                and not self._time_limit_reason() and not self._profit_stalled()):
            crafted = BagelCraftDisk(self.ctx, max_crafts=self._carried_disks // MIN_DISKS_TO_CRAFT).execute()
            if not crafted.success:
                return self.round_by_op_result(crafted)
            self._carried_disks = 0
        return self.round_by_op_result(result)

    @node_from(from_name='成功局返回入口')
    @operation_node(name='判断成功局数', screenshot_before_round=False)
    def decide_success_rounds(self) -> OperationRoundResult:
        """只有正常入仓的局计入上限与累计收益；设置目标收益时达标才结束。"""
        if reason := self._time_limit_reason():
            return self.round_success(reason)
        if self.config.is_red_collection and self._red_tracker is not None and self._red_tracker.complete:
            summary = self._red_tracker.summary_text()
            log.info('贝果红色图鉴：%s，任务完成', summary)
            self._red_tracker.publish(phase='红品收集')
            return self.round_success(STATUS_RED_DONE, data=summary)
        target = self._target_profit_value()
        earned = getattr(self, 'earned_profit', 0)
        location = {'已返回贝果入口': '贝果入口', '已返回大世界': '大世界'}.get(self.last_return_status)
        if target > 0:
            if earned >= target:
                log.info(
                    '已达到目标收益：累计带出已核实 %s >= %s，已成功入仓 %s 局。%s。本次任务已结束。',
                    stats.format_value(earned), stats.format_value(target), self.success_rounds,
                    f'程序已完成结算检查，并返回{location}' if location is not None
                    else f'返回结果：{self.last_return_status or "位置未确认"}',
                )
                publish_status(
                    f'目标收益达成：累计 {stats.format_value(earned)} / '
                    f'{stats.format_value(target)}｜已成功入仓 {self.success_rounds} 局',
                    phase='目标收益', kind='bagel_target_done',
                )
                return self.round_success(
                    f'已赚取 {stats.format_value(earned)}，达到目标收益 {stats.format_value(target)}',
                )
            if self._profit_stalled():
                return self.round_fail(f'连续 {self._no_profit_rounds} 次入仓未核实新增收益，停止自动重开')
            log.info(
                '目标收益未完成：累计带出已核实 %s / %s，已成功入仓 %s 局，继续下一局。',
                stats.format_value(earned), stats.format_value(target), self.success_rounds,
            )
            publish_status(
                f'目标收益：累计 {stats.format_value(earned)} / {stats.format_value(target)}'
                '，继续入场',
                phase='目标收益', kind='bagel_target',
            )
        elif not getattr(self, '_stop_plan', None) and 0 < self.config.max_success_rounds <= self.success_rounds:
            if location is not None:
                log.info('已达到成功次数上限。已成功入仓 %s 局。程序已完成结算检查，并返回%s。本次任务已结束。', self.success_rounds, location)
            else:
                log.info('已达到成功次数上限。已成功入仓 %s 局。返回结果：%s。本次任务已结束。', self.success_rounds, self.last_return_status or '位置未确认')
            return self.round_success(f'已成功入仓 {self.success_rounds} 局')
        if self.empty_rounds >= 3:
            return self.round_fail('连续 3 局背包和安全箱均为空，未计成功，停止自动重开')
        if self.config.is_keycard and self._cards_out:
            if self.config.auto_buy_keycard and not self._buy_card_attempted:
                self._buy_card_attempted = True
                log.info('贝果开房卡：结算挑卡时门禁卡不足，准备自动前往商店买卡')
                return self.round_success('需要自动购买房卡')
            self._buy_card_attempted = False
            log.info('贝果开房卡：%s，任务结束。已成功 %s 局。', self.STATUS_CARDS_OUT, self.success_rounds)
            return self.round_success(self.STATUS_CARDS_OUT)
        return self.round_success('继续入场')

    @node_from(from_name='识别出生点', success=False, status=BagelOperation.STATUS_DEFEATED)
    @node_from(from_name='识别出生点', success=False, status=BagelOperation.STATUS_ROUND_FAILED)
    @node_from(from_name='识别出生点', success=False, status=ZApplication.STATUS_TIMEOUT)
    @node_from(from_name='执行局内流程', success=False, status=BagelOperation.STATUS_ROUND_FAILED)
    @node_from(from_name='执行局内流程', success=False, status=ZApplication.STATUS_TIMEOUT)
    @node_from(from_name='执行局内流程', success=False, status=BagelOperation.STATUS_CONTAINER_FAILED)
    @node_from(from_name='执行局内流程', success=False, status=BagelOperation.STATUS_DEFEATED)
    @node_from(from_name='正常局退出', success=False, status=BagelOperation.STATUS_DEFEATED)
    @node_from(from_name='执行局内流程', success=False, status=BagelOperation.STATUS_INTERRUPTED)
    @operation_node(name='失败局退出', screenshot_before_round=False)
    def exit_after_defeat(self) -> OperationRoundResult:
        """记住原始失败，释放输入并从新画面选择退出和结算路径。"""
        if self.config.is_record:
            return self.finish_recording()
        previous = self._previous_round_result
        self.failure_reason = (
            f'{previous.status}：{previous.data}' if previous is not None and previous.data
            else previous.status if previous is not None else '局内失败'
        )
        release_flow_inputs(self.ctx)
        defeated = previous is not None and previous.status == BagelOperation.STATUS_DEFEATED
        if self.config.uses_loadout and not defeated:
            return self.round_fail(f'未确认失败结算，请接管：{self.failure_reason}')
        self._count_round_failure()
        self._stats.set_outcome(stats.OUTCOME_FAILED)
        self._record_round_income(read_hud=False)
        path = screenshot.save_screenshot(self.ctx, self.last_screenshot, 'BagelApp')
        self.failure_history.append({
            'reason': self.failure_reason,
            'screenshot': str(path) if path is not None else '',
            'consecutive_failures': self.consecutive_failures,
            'route': str(self._round_route.ref) if self._round_route is not None else None,
            'route_failures': self._round_route_failures(),
        })
        log.error('本局失败：%s。程序正在退出并处理仓库结算。本局不计成功。%s。',
                  self.failure_reason, self._failure_progress())
        usage.log_screenshot(path)
        return self._finish_failed_round(BagelExit(self.ctx, settlement_only=defeated).execute(), '退出')

    def _finish_failed_round(self, result: OperationResult, phase: str) -> OperationRoundResult:
        """收尾失败同时报告原始原因，不能继续返回或开局。"""
        if not result.success:
            return self.round_fail(
                f'本局失败：{self.failure_reason}；{phase}失败：{result.status}',
                data=result.data,
            )
        return self.round_by_op_result(result)

    @node_from(from_name='失败局退出')
    @operation_node(name='失败局结算仓库', screenshot_before_round=False)
    def settle_after_defeat(self) -> OperationRoundResult:
        """失败局同样入仓清理；清理失败则保留其错误，不改口成撤离失败。"""
        if self.config.auto_clean_warehouse:
            log.info('失败局有物入仓计入出售间隔，不补卖；满仓或残留允许提前出售并重试一次入仓。')
        else:
            log.info('清理仓库已关闭。失败局只入仓，不出售物品。')
        if self._keep_card_after_defeat():
            self.defeat_rounds += 1
            log.info('贝果失败局结算：第 %s 次入场，%s，不入仓；累计失败结算=%s，不计成功',
                     self.attempts, self.STATUS_CARD_KEPT, self.defeat_rounds)
            return self.round_success(self.STATUS_CARD_KEPT)
        result = self._settle_warehouse()
        if result.success:
            self._card_in_safe = False
            if self._defeat_limit_subject() is None:
                self._pick_card_in_warehouse()
            self.defeat_rounds += 1
            log.info('贝果失败局结算：第 %s 次入场，结果=%s；累计失败结算=%s，不计成功；出售累计=%s/%s',
                     self.attempts, result.status, self.defeat_rounds,
                     self.rounds_since_sell, self.config.sell_interval)
        return self._finish_failed_round(result, '入仓或清理')

    def _keep_card_after_defeat(self) -> bool:
        """开房卡失败局：没刷门、安全箱只占 1 格（就是带进来的卡）、且不会因此停止时，卡留在安全箱。

        任务要停止时不留卡，随入仓存回仓库。安全箱读不清时也按入仓处理。
        """
        if not self.config.is_keycard or not self._card_in_safe or self._round_card_swiped:
            return False
        if self._defeat_limit_subject() is not None:
            log.info('贝果开房卡：失败次数已达上限，门禁卡随入仓存回仓库')
            return False
        self.screenshot()
        occupied = safe_occupied_indices(self.last_screenshot)
        backpack = read_carried_backpack(self.ctx, self.last_screenshot)
        if occupied is None or len(occupied) != 1 or backpack is None or backpack[0]:
            log.info('贝果开房卡：未确认仅有一张门禁卡，全部入仓。安全箱 %s，背包 %s', occupied, backpack)
            return False
        return True

    def _defeat_limit_subject(self) -> str | None:
        """全局或本局路线的连续失败达到上限时返回说明，否则返回 None。"""
        limit = self.config.max_consecutive_failures
        route = self._round_route
        if self.consecutive_failures >= limit:
            return f'连续失败 {self.consecutive_failures} 局'
        if route is not None and self._round_route_failures() >= limit:
            return f'路线「{route.name}」连续失败 {self._round_route_failures()} 局'
        return None

    @node_from(from_name='失败局结算仓库')
    @operation_node(name='判断连续失败次数', screenshot_before_round=False)
    def decide_defeat_rounds(self) -> OperationRoundResult:
        """结算后决定是否再开：全局或本局路线的连续失败达到上限就停止。"""
        if reason := self._time_limit_reason():
            return self.round_success(reason)
        if self.config.is_red_collection and self._red_tracker is not None and self._red_tracker.complete:
            summary = self._red_tracker.summary_text()
            log.info('贝果红色图鉴：%s，任务完成', summary)
            self._red_tracker.publish(phase='红品收集')
            return self.round_success(STATUS_RED_DONE, data=summary)
        limit = self.config.max_consecutive_failures
        subject = self._defeat_limit_subject()
        if subject is None:
            if self.config.is_keycard and self._cards_out:
                if self.config.auto_buy_keycard and not self._buy_card_attempted:
                    self._buy_card_attempted = True
                    # 买完仍按失败重开入场，沿用失败局的重试记录。
                    self.failure_retry_pending = True
                    # 与成功局一致：先从结算仓库返回入口，买卡从主页面或大世界出发。
                    # 返回入口会处理撤离奖励提示和落点等待，买卡操作不处理这些。
                    returned = BagelReturn(self.ctx).execute()
                    self._record_route(self._stats.finish_round())
                    if not returned.success:
                        return self._finish_failed_round(returned, '返回入口')
                    log.info('贝果开房卡：失败局结算挑卡时门禁卡不足，准备自动前往商店买卡')
                    return self.round_success('需要自动购买房卡')
                self._buy_card_attempted = False
                log.info('贝果开房卡：%s，任务结束。最后一局失败：%s', self.STATUS_CARDS_OUT, self.failure_reason)
                return self.round_success(self.STATUS_CARDS_OUT)
            self.failure_retry_pending = True
            return self.round_success('继续入场')
        return self.round_fail(
            f'{subject}，达到上限 {limit}，已完成仓库结算，停止自动重开；'
            f'最后一局失败：{self.failure_reason}',
        )
