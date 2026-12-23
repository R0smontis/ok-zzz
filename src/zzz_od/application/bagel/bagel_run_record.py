# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/run_record.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import tempfile
from pathlib import Path

import yaml
from onedragon.base.config.yaml_operator import invalidate_cache
from onedragon.base.operation.application_run_record import AppRunRecord
from onedragon.utils import os_utils
from onedragon.utils.log_utils import log

from .bagel_const import APP_ID


class BagelRunRecord(AppRunRecord):
    """保存应用运行状态，写入时原子替换文件。"""

    def __init__(self, instance_idx: int, game_refresh_hour_offset: int = 0) -> None:
        """加载记录；坏文件由基类回落为空记录，旧版残留的物资记录直接丢弃。"""
        super().__init__(APP_ID, instance_idx, game_refresh_hour_offset)
        if not isinstance(self.data, dict):
            log.warning('贝果运行记录不是键值格式，按空记录处理：%s', self.file_path)
            self.data = {}
        self.data.pop('collection', None)

    @property
    def auction_coin_claimed_dt(self) -> str:
        """最近一次完成拍卖大亨每日竞拍硬币领取的游戏日期（YYYYMMDD）。"""
        value = self.get('auction_coin_claimed_dt', '')
        return value if isinstance(value, str) else ''

    @property
    def is_auction_coin_claimed_today(self) -> bool:
        """今天（按游戏区服刷新时间）是否已完成拍卖大亨每日竞拍硬币领取检查。"""
        return self.auction_coin_claimed_dt == self.get_current_dt()

    def mark_auction_coin_claimed(self) -> None:
        """记录当天已完成拍卖大亨每日竞拍硬币领取检查。"""
        self.update('auction_coin_claimed_dt', self.get_current_dt())

    def current_week(self) -> str:
        """按区服刷新后的游戏日期取周一，与主程序周任务分界相同。"""
        return os_utils.get_monday_dt(self.get_current_dt())

    @property
    def auction_card_cap_week(self) -> str:
        return self.get('auction_card_cap_week', '')

    @property
    def auction_card_miss_week(self) -> str:
        return self.get('auction_card_miss_week', '')

    @property
    def auction_card_miss_streak(self) -> int:
        count = self.get('auction_card_miss_streak', 0)
        return count if type(count) is int and count > 0 else 0

    def is_auction_card_capped(self) -> bool:
        return self.auction_card_cap_week == self.current_week()

    def record_auction_card_notice_seen(self) -> None:
        """见到转化提示立即恢复，防止一次误判影响整周。"""
        self.update('auction_card_cap_week', '', False)
        self.update('auction_card_miss_week', '', False)
        self.update('auction_card_miss_streak', 0, False)
        self.save()

    def record_auction_card_miss(self) -> int:
        """仅对确认带出金卡且完整结算的局调用。"""
        week = self.current_week()
        streak = self.auction_card_miss_streak + 1 if self.auction_card_miss_week == week else 1
        self.update('auction_card_miss_week', week, False)
        self.update('auction_card_miss_streak', streak, False)
        if streak >= 2:
            self.update('auction_card_cap_week', week, False)
        self.save()
        return streak

    def save(self) -> None:
        """原子替换记录，写入失败时保留原文件并向调用者报错。"""
        if not self._ensure_write_path_ready():
            return
        write_path = self._get_write_path()
        if write_path is None:
            return
        target = Path(write_path)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                encoding='utf-8',
                dir=target.parent,
                prefix=f'{target.name}.',
                suffix='.tmp',
                delete=False,
            ) as file:
                temporary = Path(file.name)
                yaml.safe_dump(self.data, file, allow_unicode=True, sort_keys=False)
            temporary.replace(target)
            invalidate_cache(str(target))
        except OSError:
            log.error('保存贝果运行记录失败', exc_info=True)
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
