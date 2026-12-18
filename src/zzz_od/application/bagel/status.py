# -*- coding: utf-8 -*-
"""把贝果最低收益、物品估值和红品收集进度实时显示到主程序状态栏。"""
from __future__ import annotations

from src.runtime.status_hub import status_hub

from .bagel_const import APP_NAME

TASK_NAME: str = APP_NAME
PIN_SECONDS: float = 4.0


def clean(message: object) -> str:
    return ' '.join(str(message or '').split())


def publish_status(
    message: str, *, phase: str = '', state: str = '', kind: str = 'bagel_status',
    pin_seconds: float = PIN_SECONDS,
):
    """发布一条钉选状态，保证详细日志不会被紧跟的通用节点日志立即覆盖。"""
    text = clean(message)
    if not text:
        return None
    return status_hub.publish(
        kind, text, task=TASK_NAME, phase=phase, state=state, pin_seconds=pin_seconds,
    )


def safe_progress(
    ledger, target: int = 0, *, earned: int = 0, target_total: int = 0,
) -> str:
    """把安全箱已核实收益、最低收益和任务累计目标格式化成状态栏片段。"""
    from .stats import format_value

    if ledger is None:
        value = '未记录'
        projected = max(0, int(earned or 0))
        complete = True
    else:
        total, complete = ledger.loot_value()
        value = format_value(total) if complete else f'{format_value(total)}（含未核实项）'
        projected = max(0, int(earned or 0)) + total
    parts = [f'{value} / 目标 {format_value(target)}' if target and target > 0 else value]
    if target_total and target_total > 0:
        projected_text = format_value(projected)
        if not complete:
            projected_text += '（含未核实项）'
        reached = complete and projected >= target_total
        parts.append(
            f'累计 {projected_text} / 目标 {format_value(target_total)}{" 已达标" if reached else ""}',
        )
    return '｜'.join(parts)
