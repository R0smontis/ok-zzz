# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/zzz_application.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from collections.abc import Callable
from contextlib import ExitStack

from onedragon.base.operation.application_base import Application
from onedragon.base.operation.application_run_record import AppRunRecord
from onedragon.base.operation.operation import Operation
from onedragon.base.operation.operation_base import OperationResult
from zzz_od.context.zzz_context import ZContext
from onedragon.base.operation.operation_round_result import OperationRoundResult
from src.navigation.popups import update_message_visible
from zzz_od.operation.enter_game import game_startup
from zzz_od.operation.enter_game.game_startup import at_title_screen
from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame


class ZApplication(Application):

    def __init__(self, ctx: ZContext, app_id: str,
                 node_max_retry_times: int = 1,
                 op_name: str | None = None,
                 timeout_seconds: float = -1,
                 op_callback: Callable[[OperationResult], None] | None = None,
                 need_check_game_win: bool = True,
                 op_to_enter_game: Operation | None = None,
                 run_record: AppRunRecord | None = None,
                 ):
        self.ctx: ZContext = ctx
        if op_to_enter_game is None:
            op_to_enter_game = OpenAndEnterGame(ctx)
        Application.__init__(
            self,
            ctx=ctx,
            app_id=app_id,
            node_max_retry_times=node_max_retry_times,
            op_name=op_name,
            timeout_seconds=timeout_seconds,
            op_callback=op_callback,
            need_check_game_win=need_check_game_win,
            op_to_enter_game=op_to_enter_game,
            run_record=run_record,
        )

    STATUS_AT_TITLE: str = game_startup.STATUS_AT_TITLE
    STATUS_STARTING: str = game_startup.STATUS_STARTING
    LOGIN_REQUIRED_STATUSES = frozenset((STATUS_AT_TITLE, STATUS_STARTING))
    _ocr_scope: ExitStack | None = None

    def execute(self) -> OperationResult:
        # 一条龙的子应用复用外层会话，避免在子任务交接或战斗中编译。
        if getattr(self.ctx.run_context, 'current_application', None) is not self:
            return super().execute()
        with ExitStack() as scope:
            self._ocr_scope = scope
            try:
                return super().execute()
            finally:
                self._ocr_scope = None

    def _prepare_ocr(self) -> None:
        # 保留动态会话首次真实输入的尺寸，窗口就绪后、进入任务节点前只预热一次。
        scope = self._ocr_scope
        if scope is None or self.ctx.run_context.is_context_stop:
            return
        self._ocr_scope = None
        from src.runtime.gpu_ocr import application_ocr
        scope.enter_context(application_ocr(self.app_id, getattr(self.ctx, '_get_ocr_lib', None)))

    def check_game_window(self) -> OperationRoundResult:
        """An open game window may still be starting up or on the title; route it through the enter-game step.

        The not-ready edge leads to OpenAndEnterGame, which skips launching an already open game.
        A freshly started game process goes there until it reaches the game once, because its splash
        screens are neither the title nor a game screen.
        """
        result = Application.check_game_window(self)
        if not result.is_success:
            return result
        try:
            screen = self.screenshot()
        except Exception:
            return result  # The app's own first step reports capture problems.
        if at_title_screen(self.ctx, screen) or update_message_visible(self.ctx, screen):
            return self.round_fail(ZApplication.STATUS_AT_TITLE)
        if game_startup.startup_seconds(self.ctx) is not None:
            if not game_startup.in_game_screen(self.ctx, screen):
                return self.round_fail(ZApplication.STATUS_STARTING)
            game_startup.mark_game_entered(self.ctx)  # Logged in by hand already.
        self._prepare_ocr()
        return result

    def open_and_enter_game(self) -> OperationRoundResult:
        result = Application.open_and_enter_game(self)
        if result.is_success:
            game_startup.mark_game_entered(self.ctx)
            self._prepare_ocr()
        return result

    def handle_resume(self) -> None:
        self.ctx.controller.active_window()
        Application.handle_resume(self)
