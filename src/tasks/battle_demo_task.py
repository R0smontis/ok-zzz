# -*- coding: utf-8 -*-
"""一次性战斗演示。复用常驻助手的按帧检测与输入保护。"""
import math
import time

import cv2

from onedragon.base.operation import dry_run
from src.tasks.auto_combat_task import BattleFrameTask, list_battle_templates


class BattleDemoTask(BattleFrameTask):
    use_background_application = True
    stop_on_result = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '战斗演示（单场）'
        self.visible = False
        self.debug_tool = True
        self.last_debug_result = None
        self.description = '识别敌人后开始战斗，结算或超时后结束'
        self.default_config = {'战斗配置': '全配队通用', '最长运行秒数': 180}
        self.config_type['战斗配置'] = {
            'type': 'drop_down', 'options': list_battle_templates('auto_battle'),
        }

    def validate_config(self, key, value):
        if key == '最长运行秒数':
            try:
                seconds = float(value)
            except (TypeError, ValueError, OverflowError):
                seconds = 0
            if isinstance(value, bool) or not math.isfinite(seconds) or seconds <= 0:
                return '最长运行秒数必须是正数'
        return super().validate_config(key, value)

    def enable(self):
        self.stop_battle_triggers()
        super().enable()

    def pause(self):
        self._stop_engine()
        super().pause()

    def _battle_result(self, frame):
        result = super()._battle_result(frame)
        if result is not None or not self._engaged or frame.shape[:2] != (1080, 1920):
            return result
        # 专项训练打完后直接回列表。核对所选条目同一行的绿勾，避免用相邻项目判定。
        hsv = cv2.cvtColor(frame[160:920, 545:1330], cv2.COLOR_RGB2HSV)
        edges = cv2.inRange(hsv, (20, 145, 120), (40, 255, 255))
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        rows = [y + h // 2 for c in contours for x, y, w, h in [cv2.boundingRect(c)]
                if 640 <= w <= 720 and 85 <= h <= 110 and 20 <= x <= 48]
        if len(rows) != 1:
            return None
        y = rows[0]
        check = cv2.inRange(hsv[y-36:y+36, 630:701], (38, 150, 115), (90, 255, 255))
        if not 500 < cv2.countNonZero(check) < 1600:
            return None
        read = self.ctx.ocr.run_ocr_single_line
        if (read(frame[788:891, 244:516]).strip() == '专项训练'
                and read(frame[793:889, 1450:1638]).strip() == '自由训练'):
            return '已回到训练场，所选项目已完成'
        return None

    @dry_run.task_scope
    def run(self):
        self.completion_notice = None
        started = time.time()
        self.last_debug_result = None
        try:
            reason = self._run_demo()
        finally:
            self._stop_engine()
        if reason == 'COMPLETED':
            self.completion_notice = f'任务已完成 · {self.name}'
        launch = dry_run.active_launch_id()
        if launch:
            finished = time.time()
            self.last_debug_result = dict(application='battle_demo', launch_id=launch,
                                          reason=reason, status=self.info['演示结果'], started_at=started,
                                          finished_at=finished, seconds=round(finished - started, 2))

    def _run_demo(self):
        duration = self.config.get('最长运行秒数', 180)
        error = self.validate_config('最长运行秒数', duration)
        if error:
            raise ValueError(error)
        deadline = time.monotonic() + float(duration)
        self.info['演示结果'] = '等待战斗'
        # 一次性任务只会被执行器调用一次，需主动获取后续帧。
        while self.enabled and self._update_interval():
            started = time.monotonic()
            if started >= deadline:
                self.info['演示结果'] = '已超时'
                self.log_info('战斗演示超时')
                return 'TIMEOUT'
            if self.executor.next_frame(time_out=min(1, deadline - started)) is None:
                continue
            if not self.enabled or self.paused or time.monotonic() >= deadline:
                continue
            result = self._process_battle_frame()
            if result is not None:
                self.info['演示结果'] = str(result)
                self.log_info(f'战斗演示结束，{result}')
                return 'FAILED' if any(s in str(result) for s in ('撤退', '失败', '战败')) else 'COMPLETED'
            delay = min(deadline, started + self.trigger_interval) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        self.info['演示结果'] = '已停止'
        return 'STOPPED'
