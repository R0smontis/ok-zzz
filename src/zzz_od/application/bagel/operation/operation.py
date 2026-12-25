# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/operation/operation.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import atexit
import ctypes
from contextlib import contextmanager
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING

from onedragon.base.controller.pc_button import pc_button_utils
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation.operation import Operation
from onedragon.utils import str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from pynput import mouse
from zzz_od.operation.zzz_operation import ZOperation

from .. import screenshot
from ..defs import pad_driven

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from onedragon.base.operation.context_event_bus import ContextEventItem
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


def press_back(ctx: ZContext) -> None:
    """关闭面板或退出误开的界面：前台 ESC，后台手柄 B。

    后台模式下 ``btn_press('esc')`` 会交给手柄控制器，手柄没有这个键。
    """
    if pad_driven(ctx):
        from src.controls import gamepad
        gamepad.press(ctx, 'b')
    else:
        ctx.controller.btn_press('esc', press_time=0.1)


def press_pause_menu(ctx: ZContext) -> None:
    """打开局内暂停菜单：前台 ESC，后台手柄 Start（B 在局内不开菜单）。"""
    if pad_driven(ctx):
        from src.controls import gamepad
        gamepad.press(ctx, 'start')
    else:
        ctx.controller.btn_press('esc', press_time=0.1)


def select_prompt_row(ctx: ZContext, down: bool) -> None:
    """把交互提示的选中行移一格：前台发一格滚轮（光标和镜头原位），后台按十字键。"""
    if pad_driven(ctx):
        from src.controls import gamepad
        gamepad.press(ctx, 'dpad_down' if down else 'dpad_up')
    else:
        ctypes.windll.user32.mouse_event(0x0800, 0, 0, -120 if down else 120, 0)


def in_run_hud(operation: Operation) -> bool:
    """Controller HUD has different attack controls; require Bagel's own timer too."""
    if pad_driven(operation.ctx):
        from src.navigation.bagel import field_visible
        return field_visible(operation, operation.last_screenshot)
    return operation.round_by_find_area(operation.last_screenshot, '战斗画面', '按键-普通攻击').is_success


def bagel_result(operation: Operation) -> str | None:
    """当前结算页的种类：`VICTORY` 撤离、`DEFEAT` 失败，未出现结算页时为 None。"""
    from src.navigation.bagel import result_title

    # 键鼠旧版区域只覆盖 DEFEAT，撤离成功也需要标题和地图双重核验。
    if not pad_driven(operation.ctx) and operation.round_by_find_area(
            operation.last_screenshot, '贝果-结算', '失败').is_success:
        return 'DEFEAT'
    return result_title(operation, operation.last_screenshot)


def is_bagel_result(operation: Operation) -> bool:
    """结算页已经出现，局内流程必须停下；是哪一种看 `bagel_result`。

    撤离结算（VICTORY）与失败结算（DEFEAT）版式相同，标题是唯一的判据。
    """
    return bagel_result(operation) is not None


def bagel_result_status(operation: Operation) -> str | None:
    """结算页对应的失败状态：撤离记 `已撤离`，只有 DEFEAT 才是撤离失败。"""
    title = bagel_result(operation)
    if title is None:
        return None
    return BagelOperation.STATUS_EXTRACTED if title == 'VICTORY' else BagelOperation.STATUS_DEFEATED


def release_flow_inputs(ctx: ZContext, *, release_mouse: bool = True) -> None:
    """释放流程输入；暂停回调不松鼠标，让当前拖拽自行完成。"""
    controller = ctx.controller
    controller.is_moving = False
    if pad_driven(ctx):
        # 后台只有虚拟手柄和窗口消息在按键；物理键鼠是用户的，不代为松开。
        controller.btn_controller.reset()
        if release_mouse:
            controller.window_input.reset()  # 进行中的窗口消息拖拽在下一个检查点抬起
        return
    if release_mouse:
        controller.btn_controller.reset()
        controller.keyboard_controller.reset()
    # 定时按键不在持续按下集合里，需要额外释放。
    keys = controller.game_config.get_action_keys('keyboard')
    for action in ('move_w', 'interact'):
        key = keys[action]
        if pc_button_utils.is_mouse_button(key):
            if release_mouse:
                controller.keyboard_controller.mouse.release(pc_button_utils.get_mouse_button(key))
        else:
            controller.keyboard_controller.keyboard.release(pc_button_utils.get_keyboard_button(key))
    if not release_mouse:
        return
    controller.keyboard_controller.mouse.release(mouse.Button.left)


_EXIT_HOOK_REGISTERED: bool = False
"""退出钩子只注册一次；插件热刷新会重载本模块，flag 随之重置、每个刷新周期会再注册一次。"""


def release_inputs_safely(ctx: ZContext) -> None:
    """释放流程输入，失败只记日志：收尾时 controller 可能已被清理。"""
    try:
        release_flow_inputs(ctx)
    except Exception:
        log.error('释放流程输入失败', exc_info=True)


def register_release_at_exit(ctx: ZContext) -> None:
    """注册进程退出时的松键兜底，同一模块实例只注册一次；回调退出时才取 ctx.controller。"""
    global _EXIT_HOOK_REGISTERED
    if _EXIT_HOOK_REGISTERED:
        return
    _EXIT_HOOK_REGISTERED = True

    def _release_on_exit() -> None:
        try:
            release_inputs_safely(ctx)
        except Exception:
            log.error('退出时释放流程输入失败', exc_info=True)

    atexit.register(_release_on_exit)


CONTAINER_TITLE_AREAS: tuple[str, ...] = (
    '搜查容器标题',
    '搜查容器标题_包',
    '搜查容器标题_柜',
    '搜查容器标题_搜索物资',
    '搜查容器标题_医疗站',
    '搜查容器标题_残响容器',
)
"""普通容器搜查面板标题栏的识别区域。

游戏里容器有纸箱、行李箱、提包、单斗柜、医疗站等。前四种的面板标题都是
「搜索物资」，医疗站用自己的名字；只认箱、包、柜会漏掉这几种。漏认的后
果不是少识别一次：面板明明开着却认为没开，调用方就会用「交互提示消失」
推断已经完事，跳过收集入箱和关闭面板，面板一直盖住小地图，后面整段导航
都定位失败。

所以标题栏按叫法分别建几个同坐标区域，箱、包、柜、搜索物资、医疗站、残响容器任一
命中即算开到面板。这些面板的格子、安全箱和「全部拾取」按钮位置都与普通
容器相同，只有排数随容器大小变化，排数由「全部拾取」按钮位置另行判断。
"""


def execute_bagel_round(operation: Operation) -> OperationRoundResult:
    """贝果程序异常直接停止，避免框架重试把错误改写为业务超时。"""
    try:
        return Operation._execute_one_round(operation)
    except Exception as error:
        log.error('贝果节点执行异常，停止并保留现场', exc_info=True)
        return operation.round_fail('异常', data=f'{type(error).__name__}：{error}')


class _BagelRunEvents:
    """贝果单次执行的事件订阅，关闭后拒绝已经排队的旧回调。"""

    def __init__(
        self,
        on_pause: Callable[[ContextEventItem | None], None],
        on_resume: Callable[[ContextEventItem | None], None],
    ) -> None:
        """保留原有暂停恢复行为，每次执行单独创建。"""
        self.on_pause: Callable[[ContextEventItem | None], None] = on_pause
        self.on_resume: Callable[[ContextEventItem | None], None] = on_resume
        self.lock: RLock = RLock()
        self.active: bool = True

    def pause(self, event: ContextEventItem | None = None) -> None:
        """暂停清理与关闭互斥，避免操作结束后继续松键。"""
        with self.lock:
            if self.active:
                self.on_pause(event)

    def resume(self, event: ContextEventItem | None = None) -> None:
        """仅向仍在执行的贝果操作转发恢复。"""
        with self.lock:
            if self.active:
                self.on_resume(event)

    def close(self) -> None:
        """等待已经开始的回调结束，并永久停用本次订阅。"""
        with self.lock:
            self.active = False


@contextmanager
def bagel_run_events(operation: Operation) -> Iterator[None]:
    """隔离贝果单次执行的回调，返回前等待回调结束并解除订阅。"""
    events = _BagelRunEvents(operation._on_pause, operation._on_resume)
    # 基类从这两个入口注册监听；独立订阅使旧队列事件不能影响下一次执行。
    operation._on_pause, operation._on_resume = events.pause, events.resume
    try:
        yield
    finally:
        events.close()
        try:
            operation.ctx.run_context.event_bus.unlisten_all_event(events)
            operation.ctx.run_context.event_bus.unlisten_all_event(operation)
        finally:
            # 删掉实例上的覆盖，恢复类上的方法；写回绑定方法会让操作引用自身，
            # 结束后只能等完整垃圾回收释放，截图和地图会跨局滞留。
            vars(operation).pop('_on_pause', None)
            vars(operation).pop('_on_resume', None)


def execute_foreign_operation(operation: Operation) -> OperationResult:
    """执行主仓操作，返回后清掉它及其子操作留在运行事件总线上的监听。

    主仓操作向 ``ctx.run_context.event_bus`` 注册暂停、恢复回调，收尾时却在
    ``ctx`` 自身的总线上解除，回调会一直留着，连带持有操作和最后一张截图。
    这里只移除执行期间新增、且属于操作对象的回调，不动其它监听。
    """
    bus = operation.ctx.run_context.event_bus
    before = {event_id: list(callbacks) for event_id, callbacks in bus.callbacks.items()}
    try:
        return operation.execute()
    finally:
        for event_id, callbacks in list(bus.callbacks.items()):
            existed = before.get(event_id, [])
            for callback in list(callbacks):
                if callback not in existed and isinstance(getattr(callback, '__self__', None), Operation):
                    bus.unlisten_event(event_id, callback)


@dataclass(frozen=True)
class BagelRecoverableFailure:
    """明确可结算重开的业务失败；框架异常不会产生此标记。"""

    reason: str


class BagelOperation(ZOperation):
    """贝果操作失败时保存最后画面，便于核对停在哪一步。"""

    STATUS_DEFEATED: str = '贝果撤离失败'
    STATUS_EXTRACTED: str = '已撤离'
    STATUS_INTERRUPTED: str = '贝果搜查或解锁被打断'
    STATUS_ROUND_FAILED: str = '贝果局内流程失败'
    STATUS_CONTAINER_FAILED: str = '贝果容器靠近或开箱恢复失败'

    def handle_init(self) -> None:
        """每个子操作开始前注册进程退出松键兜底。

        子类覆盖时必须调用 super()。
        """
        super().handle_init()
        register_release_at_exit(self.ctx)

    def _execute_one_round(self) -> OperationRoundResult:
        """程序异常不在局内继续重试输入。"""
        return execute_bagel_round(self)

    def round_recoverable_fail(self, reason: str) -> OperationRoundResult:
        """保留原始状态，并供正式应用区分业务失败与程序错误。"""
        return self.round_fail(reason, data=BagelRecoverableFailure(reason))

    def _has(self, area: str, screen_name: str = '贝果-局内') -> bool:
        """只使用当前截图核对指定画面区域。

        容器标题共用同一坐标，合并为一次 OCR 匹配多个关键词。
        """
        if screen_name == '贝果-局内' and area == '搜查容器标题':
            return self._has_container_title()
        found = self.round_by_find_area(self.last_screenshot, screen_name, area).is_success
        if found or screen_name != '贝果-局内' or area != '搜查安全箱':
            return found
        # 16:10 键鼠画面中标题中心为 y=835，标准框会截去文字下沿。
        geometry = getattr(self.ctx.controller, 'frame_geometry', None)
        source = geometry.get('source') if isinstance(geometry, dict) else None
        if not source or source[0] * 10 != source[1] * 16:
            return False
        rows = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot, rect=Rect(240, 814, 330, 856), crop_first=True,
        )
        return len(rows) == 1 and str_utils.remove_whitespace(rows[0].data) == gt('安全箱', 'game')

    def _has_container_title(self) -> bool:
        """对普通容器标题栏只跑一次 OCR，再按各区域配置匹配标题关键词。"""
        base = self.ctx.screen_loader.get_area('贝果-局内', CONTAINER_TITLE_AREAS[0])
        if base is None:
            return False
        matches = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot, rect=base.pc_rect,
            crop_first=True, color_range=base.color_range,
        )
        if not matches:
            return False
        for name in CONTAINER_TITLE_AREAS:
            area = self.ctx.screen_loader.get_area('贝果-局内', name)
            if area is None or not area.text:
                continue
            target = gt(area.text, 'game')
            if any(str_utils.find_by_lcs(target, item.data, percent=area.lcs_percent) for item in matches):
                return True
        return False

    def _has_settlement_notice(self) -> bool:
        from src.navigation.bagel import settlement_notice
        if self._has('标题', '贝果-竞拍卡转化提示'):
            self.saw_auction_notice = True
            return True
        return (self._has('标题', '贝果-拟态单质提示')
                or (pad_driven(self.ctx) and settlement_notice(self, self.last_screenshot) is not None))

    def _at_main_page(self) -> bool:
        """核对是否停在贝果计划-主页面。

        左上标题是「迷宫诡域：<赛季名>」，赛季名随换季变化，所以标题只认「迷宫诡域」；
        再要求右下有「前往空洞」。投资页标题「迷宫诡域：贝果计划」前缀相同，
        它的「前往空洞」不在主页面的区域内，另外再用右上角风险提示排除。
        """
        if self._has('投资风险提示', '贝果-入场确认'):
            return False
        if not pad_driven(self.ctx) and all(self._has(name, '贝果计划-主页面') for name in ('标题', '前往空洞')):
            return True
        # 哨站赛季的键鼠和手柄左上角均为「新人指南」。
        from src.navigation.bagel import hub_visible
        return hub_visible(self, self.last_screenshot)

    def _at_bagel_hub(self) -> bool:
        """核对是否已到达可继续的贝果页面：主页面或选图页。"""
        if pad_driven(self.ctx):
            from src.navigation.bagel import map_selection
            return self._at_main_page() or map_selection(self, self.last_screenshot) is not None
        return self._at_main_page() or self._has('前往备战', '贝果-选图')

    def execute(self) -> OperationResult:
        """操作返回前完成事件清理。"""
        with bagel_run_events(self):
            return super().execute()

    def bagel_result(self) -> str | None:
        """当前结算页的种类：`VICTORY` 撤离、`DEFEAT` 失败，未出现结算页时为 None。"""
        return bagel_result(self)

    def is_bagel_result(self) -> bool:
        """结算页已经出现，局内流程必须停下；不以地图名称或单角色零血量判断。"""
        return is_bagel_result(self)

    def result_fail_status(self) -> str | None:
        """结算页对应的本操作失败状态：撤离记 `STATUS_EXTRACTED`，只有失败才是撤离失败。"""
        return bagel_result_status(self)

    def in_run_hud(self) -> bool:
        return in_run_hud(self)

    def is_failure_scene(self, result: OperationResult) -> bool:
        """本次结果是否算失败现场；子类可把流程内正常的未成功结果排除。"""
        return not result.success

    def after_operation_done(self, result: OperationResult) -> None:
        """松键后保存失败现场；截图写入异常不能阻止框架释放事件监听。"""
        try:
            release_inputs_safely(self.ctx)
            if self.is_failure_scene(result) and self.last_screenshot is not None:
                path = screenshot.save_screenshot(
                    self.ctx, self.last_screenshot, self.__class__.__name__,
                )
                if path:
                    log.info('贝果现场截图：%s', path)
                if result.data is not None:
                    log.info('贝果操作停止详情：%s', result.data)
        except Exception:
            log.error('保存贝果失败截图时发生异常', exc_info=True)
        finally:
            self.ctx.run_context.event_bus.unlisten_all_event(self)
            super().after_operation_done(result)
