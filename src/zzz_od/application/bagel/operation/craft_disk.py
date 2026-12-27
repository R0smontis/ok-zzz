# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/operation/craft_disk.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.log_utils import log

from ..defs import pad_driven
from ..route.spawn import fresh_spawn_frame
from ..vision import screen
from .open_compendium import BagelOpenCompendium
from .operation import BagelOperation
from .store_carried import warehouse_button_center

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext

MIN_DISKS_TO_CRAFT: int = 3
"""每合成 1 张高速迷宫存盘需要消耗的常规迷宫存盘数量。"""
ONE_KEY_CRAFT_MAX_ATTEMPTS: int = 3
"""点击一键合成后未弹出预览的最大尝试次数；超出按无可合成存盘跳过。"""
CONFIRM_WAIT_FRAMES: int = 3
"""合成确认只发一次。弹窗持续存在时等待新画面，随后取消。"""


def parse_disk_count(text: str) -> int | None:
    """解析解算中心常规迷宫存盘数量；无法确认时返回 None。"""
    cleaned = text.strip()
    if not cleaned or not re.fullmatch(r'\d+', cleaned):
        return None
    return int(cleaned)


def parse_craftable_button_count(text: str) -> int | None:
    """解析迷宫存盘仓库左下角「合成(N)」里的可合成次数；「取消合成」或无数字返回 None。"""
    cleaned = ''.join(text.split())
    if not cleaned or '取消' in cleaned:
        return None
    match = re.search(r'合成[（(](\d+)[）)]', cleaned)
    if match is None:
        return None
    return int(match.group(1))


def parse_preview_craft_count(text: str) -> int | None:
    """解析一键合成预览弹窗里的「共计合成高级存盘数量: N」。"""
    cleaned = ''.join(text.split())
    match = re.fullmatch(r'(?:共计)?合成(?:高级|高速)(?:迷宫)?存盘数量[:：]?([1-9]\d*)', cleaned)
    if match is None:
        return None
    return int(match.group(1))


class BagelCraftDisk(BagelOperation):
    """自动前往解算中心一键合成「高速迷宫存盘」并返回主页面。

    所有按钮均通过 OCR 文字识别或通用返回图标模板匹配定位后再点击，不盲点固定坐标。

    具体流程：
    1. 确保停在贝果计划-主页面（若在其他子页面则退回，若在大世界则通过快捷手册进入）；
    2. 识别并点击右侧「解算中心」；
    3. 核对是否可合成，识别并点击左下角「存盘合成/出售」进入迷宫存盘仓库；
    4. 识别并点击左下角「合成」进入合成模式；
    5. 识别并点击右下角「一键合成」弹出预览弹窗；
    6. 在放宽识别范围的底部确认区域识别并点击「确认」；
    7. 在「获得」弹窗识别并点击「确认」关闭提示；
    8. 识别并点击左上角返回按钮，从迷宫存盘仓库退回解算中心，再退回贝果主页面。

    无可合成存盘或齿轮硬币不足时，取消弹窗并安全返回主页面，不中断后续跑图任务。
    """

    STATUS_CRAFTED: str = '已合成高速迷宫存盘'
    STATUS_NOTHING_TO_CRAFT: str = '无可合成的高速迷宫存盘'
    STATUS_SKIPPED_COINS: str = '一键合成未完成，可能齿轮硬币不足'

    def __init__(self, ctx: ZContext, *, max_crafts: int | None = None) -> None:
        super().__init__(ctx, op_name='贝果-自动合成高速迷宫存盘', timeout_seconds=90)
        if max_crafts is not None and (type(max_crafts) is not int or max_crafts <= 0):
            raise ValueError('可合成张数无效')
        self.max_crafts = max_crafts
        self.crafted_count: int | None = None
        """本次从一键合成预览读到的预计合成数量；未读到为 None。"""
        self._no_craft_checks: int = 0
        self._one_key_attempts: int = 0
        self._preview_at: float | None = None
        self._preview_pad: bool | None = None
        self._confirmed = False
        self._remaining_preview_frames = 0
        self._craftable: int | None = None
        self._gain_seen: bool = False
        self._clear_frames: int = 0
        self._outcome_status: str = self.STATUS_NOTHING_TO_CRAFT

    def handle_init(self) -> None:
        """每次运行重置计数与状态。"""
        super().handle_init()
        self.crafted_count = None
        self._no_craft_checks = 0
        self._one_key_attempts = 0
        self._preview_at = None
        self._preview_pad = None
        self._confirmed = False
        self._remaining_preview_frames = 0
        self._craftable = None
        self._gain_seen = False
        self._clear_frames = 0
        self._outcome_status = self.STATUS_NOTHING_TO_CRAFT

    def handle_pause(self) -> None:
        self._preview_at = None
        self._preview_pad = None
        super().handle_pause()

    def _in_decode_center(self) -> bool:
        """当前是否在解算中心页面。"""
        return any(
            self.round_by_find_area(self.last_screenshot, '贝果-解算中心', name).is_success
            for name in ('标题', '存盘合成出售')
        )

    def _in_disk_warehouse(self) -> bool:
        """当前是否在迷宫存盘仓库页面。"""
        return self.round_by_find_area(self.last_screenshot, '贝果-存盘仓库', '标题').is_success

    def _in_craft_mode(self) -> bool:
        """当前是否已在迷宫存盘仓库的合成模式。"""
        return any(
            self.round_by_find_area(self.last_screenshot, '贝果-存盘仓库', name).is_success
            for name in ('合成预览', '取消合成')
        )

    def _preview_open(self) -> bool:
        """一键合成预览弹窗是否开着。"""
        return self.round_by_find_area(
            self.last_screenshot, '贝果-存盘仓库', '一键合成预览标题',
        ).is_success

    def _gain_open(self) -> bool:
        """合成后的「获得」弹窗是否开着。"""
        return self.round_by_find_area(
            self.last_screenshot, '贝果-存盘仓库', '获得标题',
        ).is_success

    def _click_back(self) -> bool:
        """通过主程序「菜单/返回」模板识别并点击左上角返回图标。"""
        return self.round_by_find_and_click_area(
            self.last_screenshot, '菜单', '返回',
        ).is_success

    @operation_node(name='准备前往解算中心', is_start_node=True, timeout_seconds=30)
    def prepare_navigation(self) -> OperationRoundResult:
        """从当前画面回到或进入贝果计划-主页面。"""
        if self._gain_open():
            return self.round_fail('合成前已有获得弹窗，未操作')
        if self._preview_open():
            return self.round_fail('合成前已有预览，未操作')
        if self._in_disk_warehouse():
            return self.round_success('已在存盘仓库')
        if self._in_decode_center():
            return self.round_success('已在解算中心')
        if self._at_main_page():
            return self.round_success('已在主页面')

        if (
            self.round_by_find_area(self.last_screenshot, '贝果-选图', '前往备战').is_success
            or self.round_by_find_area(self.last_screenshot, '贝果-备战', '预设组合').is_success
            or self.round_by_find_area(self.last_screenshot, '贝果-仓库', '放入仓库').is_success
            or self.round_by_find_area(self.last_screenshot, '贝果-商店', '标题').is_success
        ):
            self._click_back()
            return self.round_wait('从子页面返回主页面', wait=0.8)

        if self.round_by_find_area(self.last_screenshot, '大世界-普通', '快捷手册').is_success:
            log.info('贝果自动合成：当前在大世界画面，通过快捷手册进入主页面')
            res = BagelOpenCompendium(self.ctx).execute()
            self.screenshot()
            if not res.success:
                return self.round_fail('大世界进入主页面失败')
            return self.round_wait('等待主页面加载', wait=1.0)

        self._click_back()
        return self.round_wait('尝试返回主页面', wait=0.6)

    @node_from(from_name='准备前往解算中心', status='已在主页面')
    @operation_node(name='打开解算中心', timeout_seconds=15)
    def open_decode_center(self) -> OperationRoundResult:
        """在贝果主页面 OCR 识别并点击右侧「解算中心」。"""
        if self._in_decode_center():
            return self.round_success('已打开解算中心')

        clicked = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果计划-主页面', '解算中心',
        ).is_success
        if clicked:
            return self.round_wait('已点击解算中心，等待加载', wait=0.8)
        return self.round_wait('等待识别主页面解算中心入口', wait=0.5)

    @node_from(from_name='打开解算中心', status='已打开解算中心')
    @node_from(from_name='准备前往解算中心', status='已在解算中心')
    @operation_node(name='打开迷宫存盘仓库', timeout_seconds=15)
    def open_disk_warehouse(self) -> OperationRoundResult:
        """在解算中心确认可合成后，OCR 识别并点击左下角「存盘合成/出售」。"""
        if self._in_disk_warehouse():
            return self.round_success('已打开存盘仓库')
        if not self._in_decode_center():
            return self.round_wait('等待解算中心加载', wait=0.5)

        if not self.node_clicked:
            craftable_badge = self.round_by_find_area(
                self.last_screenshot, '贝果-解算中心', '可合成',
            ).is_success
            if not craftable_badge:
                count_text = screen.read_area(
                    self.ctx, self.last_screenshot, '贝果-解算中心', '常规存盘数量',
                )
                regular_count = parse_disk_count(count_text)
                if regular_count is not None and regular_count < MIN_DISKS_TO_CRAFT:
                    self._no_craft_checks += 1
                    if self._no_craft_checks < 2:
                        return self.round_wait('复核常规迷宫存盘数量', wait=0.4)
                    log.info(
                        '贝果自动合成：当前常规迷宫存盘 %s 张，不足 %s 张，跳过合成并返回主页面',
                        regular_count, MIN_DISKS_TO_CRAFT,
                    )
                    self._outcome_status = self.STATUS_NOTHING_TO_CRAFT
                    return self.round_success('无需合成')
            self._no_craft_checks = 0

        clicked = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-解算中心', '存盘合成出售',
        ).is_success
        if clicked:
            self.node_clicked = True
            return self.round_wait('已点击存盘合成/出售，等待进入迷宫存盘仓库', wait=0.8)
        return self.round_wait('等待识别存盘合成/出售按钮', wait=0.5)

    @node_from(from_name='打开迷宫存盘仓库', status='已打开存盘仓库')
    @node_from(from_name='准备前往解算中心', status='已在存盘仓库')
    @operation_node(name='进入存盘合成模式', timeout_seconds=15)
    def enter_craft_mode(self) -> OperationRoundResult:
        """在迷宫存盘仓库 OCR 识别并点击左下角「合成」进入合成模式。"""
        if self._preview_open():
            return self.round_fail('进入合成模式前已有预览，未操作')
        if self._in_craft_mode():
            return self.round_success('已进入合成模式')
        if not self._in_disk_warehouse():
            return self.round_wait('等待迷宫存盘仓库加载', wait=0.5)

        button_text = screen.read_area(
            self.ctx, self.last_screenshot, '贝果-存盘仓库', '合成按钮',
        )
        if '取消合成' in button_text:
            return self.round_success('已进入合成模式')
        button_count = parse_craftable_button_count(button_text)
        self._craftable = button_count
        if button_count == 0:
            log.info('贝果自动合成：仓库合成按钮显示可合成 0 次，跳过合成并返回主页面')
            self._outcome_status = self.STATUS_NOTHING_TO_CRAFT
            return self.round_success('无需合成')

        clicked = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-存盘仓库', '合成',
        ).is_success
        if clicked:
            return self.round_wait('已点击合成，等待进入合成模式', wait=0.6)
        return self.round_wait('等待识别左下角合成按钮', wait=0.5)

    @node_from(from_name='进入存盘合成模式', status='已进入合成模式')
    @operation_node(name='点击一键合成', timeout_seconds=15)
    def click_one_key_craft(self) -> OperationRoundResult:
        """在合成模式下 OCR 识别并点击右下角「一键合成」。"""
        if self._preview_open():
            if self._preview_at is None:
                return self.round_fail('缺少本次一键合成记录，未操作')
            return self.round_success('已打开一键合成预览')
        if self._gain_open():
            return self.round_fail('合成前已有获得弹窗，未操作')

        if self.round_by_find_area(
            self.last_screenshot, '贝果-存盘仓库', '缺少迷宫存盘',
        ).is_success:
            log.info('贝果自动合成：当前缺少迷宫存盘，跳过合成并返回主页面')
            self._outcome_status = self.STATUS_NOTHING_TO_CRAFT
            return self.round_success('无需合成')

        if self._one_key_attempts >= ONE_KEY_CRAFT_MAX_ATTEMPTS:
            log.info('贝果自动合成：点击一键合成后未弹出预览，可能可合成存盘不足，跳过并返回主页面')
            self._outcome_status = self.STATUS_NOTHING_TO_CRAFT
            return self.round_success('无需合成')

        if not fresh_spawn_frame(self.last_screenshot_time, self._preview_at):
            return self.round_wait('等待存盘仓库新画面', wait=0.3)
        self._preview_pad = pad_driven(self.ctx)
        clicked = self.round_by_find_and_click_area(
            self.last_screenshot, '贝果-存盘仓库', '一键合成',
        ).is_success
        if clicked:
            self._one_key_attempts += 1
            self._preview_at = self.last_screenshot_time
            return self.round_wait('已点击一键合成，等待预览弹窗', wait=0.7)
        return self.round_wait('等待识别右下角一键合成按钮', wait=0.5)

    @node_from(from_name='点击一键合成', status='已打开一键合成预览')
    @operation_node(name='确认一键合成', timeout_seconds=20)
    def confirm_craft_preview(self) -> OperationRoundResult:
        """只确认本次发起、数量与可用额度均已核实的预览。"""
        if self._preview_at is None or self._preview_pad != pad_driven(self.ctx):
            return self.round_fail('合成预览已中断，未操作')
        if not fresh_spawn_frame(self.last_screenshot_time, self._preview_at):
            return self.round_wait('等待合成预览新画面', wait=0.3)
        self._preview_at = self.last_screenshot_time
        if self._gain_open():
            if not self._confirmed:
                return self.round_fail('合成确认前出现获得弹窗，未操作')
            return self.round_success('已确认合成')
        if not self._preview_open():
            if self._confirmed:
                return self.round_success('已确认合成')
            return self.round_wait('等待一键合成预览弹窗', wait=0.5)

        if self._confirmed:
            self._remaining_preview_frames += 1
            if self._remaining_preview_frames < CONFIRM_WAIT_FRAMES:
                return self.round_wait('等待合成结果', wait=0.8)
            clicked = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-存盘仓库', '一键合成取消',
            ).is_success
            if clicked:
                self._outcome_status = self.STATUS_SKIPPED_COINS
                return self.round_success('取消合成', wait=0.6)
            return self.round_wait('等待识别预览弹窗取消按钮', wait=0.5)

        count = parse_preview_craft_count(screen.read_area(
            self.ctx, self.last_screenshot, '贝果-存盘仓库', '一键合成数量',
        ))
        if count is None:
            return self.round_retry('合成数量无法核实，等待新画面', wait=0.5)
        if (self.max_crafts is None or count > self.max_crafts
                or (self._craftable is not None and self._craftable != count)):
            return self.round_fail('合成数量与本次入仓额度或仓库读数不符，未确认合成')
        if self.crafted_count is None:
            self.crafted_count = count
            return self.round_wait('复核合成数量', wait=0.3)
        if self.crafted_count != count:
            return self.round_fail('合成数量发生变化，未确认合成')
        button = warehouse_button_center(self, '一键合成确认', '贝果-存盘仓库')
        if (self._preview_at is None or self._preview_pad != pad_driven(self.ctx)
                or not self.ctx.run_context.is_context_running):
            return self.round_fail('合成预览已中断，未确认合成')
        if button is None:
            return self.round_retry('未识别唯一的合成确认按钮', wait=0.5)
        if dry_run.checkpoint(self, '贝果-合成'):
            return self.round_fail('调试演练停止')
        self._confirmed = True
        if not self.ctx.controller.click(button):
            return self.round_fail('合成确认未送达，请核对仓库')
        log.info('贝果自动合成：确认本次合成高速迷宫存盘 %s 个', count)
        return self.round_wait('已点击一键合成确认，等待合成结果', wait=0.8)

    @node_from(from_name='确认一键合成', status='已确认合成')
    @operation_node(name='确认获得存盘', timeout_seconds=15)
    def confirm_gain(self) -> OperationRoundResult:
        """在「获得」弹窗 OCR 识别并点击「确认」按钮并等待弹窗关闭。"""
        if (not self._confirmed or self._preview_at is None or self._preview_pad != pad_driven(self.ctx)
                or not self.ctx.run_context.is_context_running):
            return self.round_fail('缺少本次合成确认记录')
        if not fresh_spawn_frame(self.last_screenshot_time, self._preview_at):
            return self.round_wait('等待合成结果新画面', wait=0.3)
        self._preview_at = self.last_screenshot_time
        if self._gain_open():
            if self._gain_seen:
                return self.round_wait('等待获得弹窗关闭', wait=0.6)
            if (self._preview_at is None or self._preview_pad != pad_driven(self.ctx)
                    or not self.ctx.run_context.is_context_running):
                return self.round_fail('合成结果核对已中断')
            clicked = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-存盘仓库', '获得确认',
            ).is_success
            if clicked:
                self._gain_seen = True
                self._outcome_status = self.STATUS_CRAFTED
                return self.round_wait('已点击获得弹窗确认，等待关闭', wait=0.6)
            return self.round_wait('等待识别获得弹窗确认按钮', wait=0.5)

        if self._preview_open():
            self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-存盘仓库', '一键合成取消',
            )
            return self.round_wait('取消残留预览弹窗', wait=0.6)

        if not self._gain_seen and self._clear_frames < 2:
            self._clear_frames += 1
            return self.round_wait('确认获得弹窗是否出现', wait=0.5)

        if not self._gain_seen:
            return self.round_fail('未核实获得高速迷宫存盘，请核对仓库')
        return self.round_success('已关闭获得弹窗')

    @node_from(from_name='确认获得存盘', status='已关闭获得弹窗')
    @node_from(from_name='打开迷宫存盘仓库', status='无需合成')
    @node_from(from_name='进入存盘合成模式', status='无需合成')
    @node_from(from_name='点击一键合成', status='无需合成')
    @node_from(from_name='确认一键合成', status='取消合成')
    @operation_node(name='返回贝果主页面', timeout_seconds=25)
    def return_to_hub(self) -> OperationRoundResult:
        """通过识别返回图标连续退回：迷宫存盘仓库 -> 解算中心 -> 贝果主页面。"""
        if self._at_main_page():
            if self._outcome_status == self.STATUS_CRAFTED and self.crafted_count:
                status = f'{self.STATUS_CRAFTED} {self.crafted_count} 个'
            else:
                status = self._outcome_status
            log.info('贝果自动合成结束并已返回主页面：%s', status)
            return self.round_success(status)

        if self._gain_open():
            clicked = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-存盘仓库', '获得确认',
            ).is_success
            if clicked:
                return self.round_wait('关闭获得弹窗后继续返回', wait=0.6)
            return self.round_wait('等待识别获得弹窗确认按钮', wait=0.5)

        if self._preview_open():
            clicked = self.round_by_find_and_click_area(
                self.last_screenshot, '贝果-存盘仓库', '一键合成取消',
            ).is_success
            if clicked:
                return self.round_wait('取消一键合成预览后继续返回', wait=0.6)
            return self.round_wait('等待识别预览弹窗取消按钮', wait=0.5)

        if self._in_disk_warehouse():
            if self._click_back():
                return self.round_wait('从迷宫存盘仓库返回解算中心', wait=0.8)
            return self.round_wait('等待识别存盘仓库返回按钮', wait=0.5)

        if self._in_decode_center():
            if self._click_back():
                return self.round_wait('从解算中心返回主页面', wait=0.8)
            return self.round_wait('等待识别解算中心返回按钮', wait=0.5)

        self._click_back()
        return self.round_wait('等待返回主页面', wait=0.8)
