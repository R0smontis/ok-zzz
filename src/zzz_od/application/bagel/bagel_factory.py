# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (commit e49672b)
# 路径: bagel/factory.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

from typing import TYPE_CHECKING

from onedragon.base.operation.application.application_factory import ApplicationFactory

from . import bagel_const as const
from .bagel_app import BagelApp
from .bagel_config import BagelConfig
from .bagel_run_record import BagelRunRecord

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class BagelFactory(ApplicationFactory):
    """由 app_registry 按 ``*_factory.py`` 发现并注册；不进一条龙默认应用组，单独运行。"""

    def __init__(self, ctx: ZContext) -> None:
        """保存上下文，实例配置由工厂缓存管理。"""
        super().__init__(const)
        self.ctx: ZContext = ctx

    def create_application(self, instance_idx: int, group_id: str) -> BagelApp:
        """使用调用者指定的账号和应用组。"""
        return BagelApp(
            self.ctx,
            self.get_config(instance_idx, group_id),
            self.get_run_record(instance_idx),
        )

    def create_config(self, instance_idx: int, group_id: str) -> BagelConfig:
        """创建独立应用配置。"""
        return BagelConfig(instance_idx, group_id)

    def create_run_record(self, instance_idx: int) -> BagelRunRecord:
        """创建账号级运行记录；旧物资进度不作为入场条件。"""
        return BagelRunRecord(
            instance_idx,
            self.ctx.game_account_config.game_refresh_hour_offset,
        )
