# -*- coding: utf-8 -*-
# 自研（ok-zzz 一等应用「贝果计划」的撤离模式）；撤离交互证据见
# docs/bagel-evidence/video-pad-controls.md 第 6 节与 docs/bagel-evidence/video-ui-catalog.md 第 2 节。
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""撤离锚点交互：按住交互键激活锚点，倒计时出现即松手，等倒计时结束进 VICTORY 结算。

录像证据（全部是他人录像，本账号没有实机帧）：

- 锚点提示行：``长按 LT / A [锚点图标] 撤离锚点·<地点>``——手柄模式长按 A，
  键鼠模式长按 F（``video-pad-controls.md`` 场景 4，`cn_extract_prompt.jpg`）。
- 长按完成后出现 ``锚点激活倒计时：3``（副标题 ``倒计时结束后可通过锚点撤离``），
  倒计时不需再操作；提示→结算全程约 4-7 秒（436 两局：7s / 4s）。
- 随后黑屏过场进 ``VICTORY`` 结算页；结算路由（标题识别、已撤离状态）已实现并实测。

**未核验部分（全部有保守护栏）**：

- 长按的确切时长没有实测帧：录像只见到提示出现时进度环已填充约 30%（1 fps 抽样），
  无法分辨按压过程。实现为按住后逐帧观察：倒计时标题出现立刻松手；
  超过 ``EXTRACT_HOLD_SECONDS``（4 秒，保守偏长）仍没出现也松手并按超时重试一次，
  再失败则报错，由调用方回退暂停退出。
  TODO(unverified): 见 docs/bagel-handoff.md 已知问题「extract 缺的四类帧」。
- 提示行的识别：锚点提示与普通容器提示共用交互提示区，文字含 ``撤离锚点``。
  OCR 在 640 宽帧会把 ``锚`` 读成 ``锁/错``，匹配用 LCS 而不是全字匹配。
- 撤离失败的回退：长按超时或倒计时卡住时，本操作报错；
  调用方（app 层）回退到普通的暂停退出（``BagelExit``，只保留安全箱）。
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils import str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log

from ..defs import EXTRACT_HOLD_SECONDS, pad_driven
from .operation import BagelOperation

if TYPE_CHECKING:
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext


_ANCHOR_OCR_CONFUSIONS: tuple[str, ...] = ('锁', '错')
"""已观察到的低分辨率 OCR 字形混淆；锚点短语的其他字符必须完整匹配。"""
#: 倒计时出现后等结算的上限（秒）：录像提示→结算全程 4-7 秒，留足余量。
_COUNTDOWN_TIMEOUT: float = 20.0


def _prompt_rows(ctx, screen):
    """交互提示区的 OCR 行（与 bagel_hud.yml 的「交互提示」同坐标）。"""
    from onedragon.base.geometry.rectangle import Rect
    rows = ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(1285, 440, 1660, 740),
    )
    return rows if isinstance(rows, (list, tuple)) else []


def anchor_prompt_visible(ctx, screen) -> bool:
    """交互提示区有没有撤离锚点行。

    只读 OCR 文字，不依赖图标模板——锚点图标没有模板（未采样），
    而文字 ``撤离锚点·<地点>`` 在两段录像里都稳定出现。
    """
    target = gt('撤离锚点', 'game').replace(' ', '')
    variants = [target]
    if '锚' in target:
        variants.extend(target.replace('锚', confused) for confused in _ANCHOR_OCR_CONFUSIONS)
    for row in _prompt_rows(ctx, screen):
        text = str(row.data).replace(' ', '')
        if any(str_utils.find_by_lcs(variant, text, 1.0) for variant in variants):
            return True
    return False


def countdown_visible(ctx, screen) -> bool:
    """锚点激活倒计时标题或副标题是否出现。

    证据：``锚点激活倒计时：N``（原生帧 829,193,244,29）+
    副标题 ``倒计时结束后可通过锚点撤离``（826,231,252,22）。
    640 宽帧会把「锚」读成「锁/错」，用 LCS 匹配。
    """
    from onedragon.base.geometry.rectangle import Rect
    rows = ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(700, 150, 1220, 300),
    ) or []
    title = gt('锚点激活倒计时', 'game')
    subtitle = gt('倒计时结束后可通过锚点撤离', 'game')
    for row in rows:
        text = str(row.data).replace(' ', '')
        if (str_utils.find_by_lcs(title, text, 0.6)
                or str_utils.find_by_lcs(subtitle, text, 0.6)):
            return True
    return False


class BagelExtract(BagelOperation):
    """在撤离点按住交互键激活锚点，倒计时出现即松手，等 VICTORY 结算。

    调用方（app 层）负责：走到撤离点（walker 已把角色带到末点 3px 内）、
    出发前把高价物放进安全箱、失败时回退到暂停退出。
    """

    STATUS_HOLD_TIMEOUT: str = '撤离长按超时'
    STATUS_COUNTDOWN_TIMEOUT: str = '撤离倒计时超时'

    def __init__(self, ctx: ZContext) -> None:
        """创建有界撤离流程。"""
        super().__init__(ctx, op_name='贝果-撤离锚点', timeout_seconds=60)
        self._hold_started: float | None = None
        self._hold_retried: bool = False
        self._countdown_since: float | None = None

    def handle_init(self) -> None:
        """重跑时清零长按与倒计时状态。"""
        super().handle_init()
        self._hold_started = None
        self._hold_retried = False
        self._countdown_since = None

    def _press_interact_hold(self) -> bool:
        """按住交互键不松（手柄 A / 键盘 F），返回是否送达。"""
        if pad_driven(self.ctx):
            from src.controls import gamepad
            # press_time=None：按住不放，倒计时出现或超时再显式松开。
            return bool(gamepad.press(self.ctx, 'a', None))
        self.ctx.controller.interact(press=True)
        return True

    def _release_interact(self) -> None:
        """松开交互键。"""
        if pad_driven(self.ctx):
            from src.controls import gamepad
            self.ctx.controller.btn_release(gamepad.pad_key(self.ctx, 'a'))
        else:
            self.ctx.controller.interact(release=True)

    @operation_node(name='长按撤离锚点', is_start_node=True, timeout_seconds=20)
    def hold_anchor(self) -> OperationRoundResult:
        """确认锚点提示后按住交互键；倒计时出现立刻松手。

        结算页随时可能直接出现（超时结束的 VICTORY 没有锚点过程）。
        """
        title = self.bagel_result()
        if title is not None:
            if self._hold_started is not None:
                self._release_interact()
            if title == 'VICTORY':
                return self.round_success('已到贝果结算')
            if title == 'DEFEAT':
                return self.round_fail(self.STATUS_DEFEATED, data=f'撤离后出现 {title} 结算')
            return self.round_fail(f'撤离后出现 {title} 结算，按失败处理')
        if countdown_visible(self.ctx, self.last_screenshot):
            if self._hold_started is not None:
                self._release_interact()
            return self.round_success('倒计时已出现')
        now = time.monotonic()
        if self._hold_started is not None:
            if now - self._hold_started < EXTRACT_HOLD_SECONDS:
                return self.round_wait('长按撤离锚点中', wait=0.3)
            # 按满时长倒计时仍未出现：松手。重试一次，再失败报错由调用方回退。
            self._release_interact()
            self._hold_started = None
            if self._hold_retried:
                return self.round_fail(self.STATUS_HOLD_TIMEOUT)
            self._hold_retried = True
            log.info('贝果撤离：长按 %.1f 秒倒计时未出现，松手后重试一次', EXTRACT_HOLD_SECONDS)
            return self.round_wait('长按超时，松手后重试', wait=0.5)
        if not anchor_prompt_visible(self.ctx, self.last_screenshot):
            return self.round_retry('未核验撤离锚点提示，未操作', wait=0.5)
        # TODO(unverified): 长按时长与进度环行为无实测帧；倒计时标题出现即松手，
        # 按满 EXTRACT_HOLD_SECONDS 仍没出现按超时处理。
        if pad_driven(self.ctx):
            log.info('贝果撤离：核验到锚点提示，长按 A（上限 %.1f 秒，未核验时长）', EXTRACT_HOLD_SECONDS)
        else:
            log.info('贝果撤离：核验到锚点提示，长按 F（上限 %.1f 秒，未核验时长）', EXTRACT_HOLD_SECONDS)
        if not self._press_interact_hold():
            return self.round_retry('手柄输入未送达', wait=0.5)
        self._hold_started = now
        return self.round_wait('已按住撤离锚点，等待倒计时', wait=0.5)

    @node_from(from_name='长按撤离锚点', status='倒计时已出现')
    @operation_node(name='等待撤离倒计时', timeout_seconds=25)
    def wait_countdown(self) -> OperationRoundResult:
        """倒计时期间不需再操作；VICTORY 结算出现即成功。"""
        title = self.bagel_result()
        if title is not None:
            if title == 'VICTORY':
                log.info('贝果撤离：VICTORY 结算页出现，撤离成功')
                return self.round_success('撤离成功')
            if title == 'DEFEAT':
                return self.round_fail(self.STATUS_DEFEATED, data=f'撤离后出现 {title} 结算')
            return self.round_fail(f'撤离后出现 {title} 结算，按失败处理')
        if self._countdown_since is None:
            self._countdown_since = time.monotonic()
        if time.monotonic() - self._countdown_since >= _COUNTDOWN_TIMEOUT:
            return self.round_fail(self.STATUS_COUNTDOWN_TIMEOUT)
        return self.round_wait('等待撤离倒计时结束', wait=0.5)
