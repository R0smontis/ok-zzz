# -*- coding: utf-8 -*-
# 自研（ok-zzz 一等应用「贝果计划」的撤离模式）；撤离交互证据见
# docs/bagel-evidence/video-pad-controls.md 第 6 节与 docs/bagel-evidence/video-ui-catalog.md 第 2 节。
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""撤离锚点交互：按住交互键激活锚点，倒计时出现即松手，等倒计时结束进 VICTORY 结算。

录像证据（全部是他人录像，本账号没有实机帧）：

- 锚点提示行：``长按 LT / A [锚点图标] 撤离锚点·<地点>``——手柄模式按提示长按 A
  或仅显示 LT 时长按 LT，键鼠模式长按 F（``video-pad-controls.md`` 场景 4，
  `cn_extract_prompt.jpg`）。
- 长按完成后出现 ``锚点激活倒计时：3`` 或 ``撤离倒计时: 3``（手柄录像），
  倒计时不需再操作；提示→结算全程约 4-7 秒（436 两局：7s / 4s）。
- 随后黑屏过场进 ``VICTORY`` 结算页；结算路由（标题识别、已撤离状态）已实现并实测。

**未核验部分（全部有保守护栏）**：

- 键鼠录像的进度环在倒计时出现时消失，手柄实际按压时长仍待实测。
  按住后逐帧观察，倒计时标题或副标题出现立刻松手；
  超过 ``EXTRACT_HOLD_SECONDS``（4 秒，保守偏长）仍没出现也松手，
  新画面仍为同一锚点时重试一次。遇到转场黑屏只等待结算。
- 提示行的识别：锚点提示与普通容器提示共用交互提示区，文字含 ``撤离锚点``。
  仅兼容录像中已观察到的 OCR 混淆。多行提示需要核验高亮所在行。
"""
from __future__ import annotations

import re
import time
from math import isfinite
from typing import TYPE_CHECKING, NamedTuple

from onedragon.base.matcher.ocr.ocr_utils import merge_ocr_lines
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log

from ..defs import EXTRACT_HOLD_SECONDS, pad_driven
from ..vision.prompt_list import ANCHOR_LABEL_PATTERN, is_anchor_text, prompt_highlights
from .operation import BagelOperation

if TYPE_CHECKING:
    from onedragon.base.operation.operation_base import OperationResult
    from onedragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext
    from ..route.anchor_return import AnchorReturn
    from ..vision.timer import ExtractionBudget
    from .combat import BagelCombatGuard


_ANCHOR_OCR_CONFUSIONS: tuple[str, ...] = ('锁', '错', '铺', '销')
_UNSAFE_PROMPTS = ('付费', '收费', '支付', '消耗', '花费', '扣除', '扣款', '扣费', '购买', '兑换',
                   '交费', '缴费', '费用', '车票', '票价', '门禁卡', '使用道具', '需要', '不足',
                   '已关闭', '不可用', '未开放', '未解锁', '已锁定', '已失效', '不可撤离', '无法撤离',
                   '齿轮硬币', '齒輪硬幣', '电源设备', '電源設備')
# 录像里的键鼠行只识别到锚点名称，手柄行还可能读出「长按 LT / A」。
_ANCHOR_LABEL = re.compile(
    rf'(?:长按)?(?:LT/A|LT|A|F)?(?:\[图标\])?{ANCHOR_LABEL_PATTERN}(?:·([一-鿿]+))?'
)
#: 倒计时出现后等结算的上限（秒）：录像提示→结算全程 4-7 秒，留足余量。
_COUNTDOWN_TIMEOUT: float = 20.0


def _prompt_rows(ctx, screen):
    """交互提示区的 OCR 行（与 bagel_hud.yml 的「交互提示」同坐标）。"""
    from onedragon.base.geometry.rectangle import Rect
    rows = ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(1285, 440, 1660, 740),
    )
    return rows if isinstance(rows, (list, tuple)) else []


class _AnchorPrompt(NamedTuple):
    state: str
    target: str | None = None
    button: str = 'a'


def _anchor_prompt_state(ctx, screen) -> _AnchorPrompt:
    """共用交互区里可能还有拾取和门禁提示，不能对着未选中的锚点长按。"""
    center = None
    if screen is not None:
        geometry = getattr(ctx.controller, 'frame_geometry', None)
        centers, _ = prompt_highlights(screen, geometry)
        # 多行高亮和两种版式冲突都不能退回单行 OCR，长按过程中也要立即松手。
        if len(centers) > 1:
            return _AnchorPrompt('ambiguous')
        if centers:
            center = centers[0]
    rows = _prompt_rows(ctx, screen)
    if not rows:
        return _AnchorPrompt('missing')
    if any(not isinstance(row.data, str) or not row.data.strip() for row in rows):
        return _AnchorPrompt('ambiguous')
    # 分框或换行可能拆开「付费」「消耗」等词。拼接只用于否决，不能跨框拼出可按的锚点。
    if len(rows) > 1 and any(getattr(row, 'center', None) is None for row in rows):
        return _AnchorPrompt('ambiguous')
    lines = merge_ocr_lines(list(rows), distance=12)
    text = ''.join(''.join(line.data.split()) for line in lines)
    if any(word in text for word in _UNSAFE_PROMPTS):
        return _AnchorPrompt('unsafe')
    matches = [row for row in rows if is_anchor_text(''.join(row.data.split()))]
    # OCR 也可能将两个撤离选项并入同一框，单框本身不能证明目标唯一。
    if len(matches) != 1 or len(re.findall('撤[离商]', text)) > 1:
        return _AnchorPrompt('ambiguous')
    target = getattr(matches[0], 'center', None)
    if center is None:
        if len(rows) != 1:
            return _AnchorPrompt('ambiguous')
        label = text
    else:
        # 与 PromptFrame.text_at 保持同一行高。同一行拆出的金额或限制不能忽略。
        if target is None or abs(target.y - center) > 31:
            return _AnchorPrompt('ambiguous')
        label = ''.join(''.join(line.data.split()) for line in lines if abs(line.center.y - center) <= 31)
    # 仅取核实过的同一行键帽，避免相邻「A 拾取」覆盖当前锚点的 LT。
    button = 'lt' if 'LT' in label and 'A' not in label else 'a'
    if gt('撤离锚点', 'game') == '撤离锚点':
        match = _ANCHOR_LABEL.fullmatch(label)
        if not match:
            return _AnchorPrompt('ambiguous')
        # OCR 误字、键帽状态可以变化，但地点必须一致。
        return _AnchorPrompt('ready', match[1] or '', button)
    return _AnchorPrompt('ready', label, button)


def anchor_prompt_visible(ctx, screen) -> bool:
    return _anchor_prompt_state(ctx, screen).state == 'ready'


def countdown_visible(ctx, screen) -> bool:
    """锚点激活倒计时标题或副标题是否出现。

    证据：``锚点激活倒计时：N``（原生帧 829,193,244,29）+
    副标题 ``倒计时结束后可通过锚点撤离``（826,231,252,22）。
    仅接受完整短语和已知的「锚」字混淆，避免通用倒计时触发松键。
    """
    from onedragon.base.geometry.rectangle import Rect
    rows = ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(700, 150, 1220, 300),
    ) or []
    title = ''.join(gt('锚点激活倒计时', 'game').split())
    subtitle = ''.join(gt('倒计时结束后可通过锚点撤离', 'game').split())
    pad_title = ''.join(gt('撤离倒计时', 'game').split())
    # 避免「倒计时：30」被拆成「倒计时：3」和「0」时只读第一框。
    if len(rows) > 1 and all(getattr(row, 'center', None) is not None for row in rows):
        rows = merge_ocr_lines(list(rows), distance=12)
    reread = False
    for row in rows:
        text = ''.join(str(row.data).split())
        # 手柄录像 V1 及 436 第 1266 秒的 OCR。标题必须附带完整秒数。
        if re.fullmatch(rf'(?:{re.escape(pad_title)}|锁点激酒倒计时)[:：]?[0-3]', text):
            return True
        for confused in _ANCHOR_OCR_CONFUSIONS:
            text = text.replace(confused, '锚')
        if re.fullmatch(rf'{re.escape(title)}[:：]?[0-3]', text) or text == subtitle:
            return True
        # 第 37953、37954 帧淡入时，宽框把「可」读成「司」。窄框须读到完整副标题。
        if text == '倒计时结束后司通过锚点撤离':
            reread = True
    if reread and screen is not None:
        rows = ctx.ocr_service.get_ocr_result_list(image=screen, rect=Rect(790, 175, 1130, 270)) or []
        return any(''.join(str(row.data).split()) == subtitle for row in rows)
    return False


class BagelExtract(BagelOperation):
    """在撤离点按住交互键激活锚点，倒计时出现即松手，等 VICTORY 结算。

    调用方（app 层）负责：走到撤离点（walker 已把角色带到末点 3px 内）、
    出发前把高价物放进安全箱、处理失败结果。
    """

    STATUS_HOLD_TIMEOUT: str = '撤离长按超时'
    STATUS_COUNTDOWN_TIMEOUT: str = '撤离倒计时超时'
    STATUS_PROMPT_MISS: str = '未核验撤离锚点提示，未操作'
    STATUS_UNSAFE_ANCHOR: str = '撤离锚点不可用或涉及消耗'
    STATUS_FRAME_LOST: str = '撤离画面不可用'
    STATUS_TRANSITION: str = '撤离转场，等待核实结算'
    STATUS_CLEAR_BATTLE: str = '锚点被战斗占用'

    def __init__(
        self, ctx: ZContext, combat: BagelCombatGuard | None = None, *, budget: ExtractionBudget | None = None,
        recovery: AnchorReturn | None = None, resume_only: bool = False,
    ) -> None:
        """战斗或带预设撤离时，锚点被敌人锁住就先清场。"""
        super().__init__(
            ctx, op_name='贝果-撤离锚点', timeout_seconds=300 if combat is not None else 60,
        )
        self.combat = combat
        self.budget = budget
        self.recovery = recovery
        self._resume_only = resume_only
        self._resume_prompt = None
        self._after_clear = False
        self._attempted_hold = False
        self._prompt_button = 'a'
        self._hold_started: float | None = None
        self._hold_retried: bool = False
        self._anchor_target: str | None = None
        self._held_key: str | None = None
        self._held_device = None
        self._countdown_since: float | None = None
        self._first_pause_start_time: float | None = None
        self._pause_generation = 0
        self._frame_stamp: float | None = None

    def handle_init(self) -> None:
        """重跑时清零长按与倒计时状态。"""
        super().handle_init()
        self._resume_prompt = None
        self._finish_recovery()
        self._attempted_hold = False
        self._hold_started = None
        self._hold_retried = False
        self._anchor_target = None
        self._held_key = None
        self._held_device = None
        self._countdown_since = None
        self._first_pause_start_time = None
        self._pause_generation = 0
        self._frame_stamp = None

    def _fresh_frame(self) -> bool:
        stamp = self.last_screenshot_time
        if (getattr(self.last_screenshot, 'shape', None) != (1080, 1920, 3)
                or type(stamp) not in (float, int) or not isfinite(stamp) or stamp <= 0
                or (self._frame_stamp is not None and stamp <= self._frame_stamp)):
            self._end_hold()
            return False
        self._frame_stamp = stamp
        return True

    def _end_hold(self) -> None:
        self._finish_recovery()
        if self._hold_started is not None:
            self._hold_started = None
            self._release_interact()

    def _finish_recovery(self) -> None:
        if self._after_clear:
            self._after_clear = False
            recovery, self.recovery = self.recovery, None
            if recovery is not None:
                recovery.close()

    def _return_after_clear(self, generation: int) -> OperationRoundResult:
        """复位期间仍逐帧检查结算、锚点和再战，任何交互都交回长按节点。"""
        recovery = self.recovery
        if recovery is None or self.budget is None:
            return self.round_fail(self.STATUS_PROMPT_MISS)

        def allowed() -> bool:
            run = self.ctx.run_context
            return (generation == self._pause_generation and self._after_clear
                    and run.is_context_running is True and run.is_context_stop is not True
                    and run.is_context_pause is not True and self._game_in_foreground())

        status = recovery.advance(self.ctx, self.last_screenshot, self.last_screenshot_time, self.budget, allowed)
        interrupted = self._interrupted(generation)
        if interrupted is not None:
            recovery.close()
            return interrupted
        if status == '复位中':
            return self.round_wait('清场后接近原撤离点', wait=0.1)
        self._finish_recovery()
        if status == '已回到末点':
            return self.round_wait(status, wait=0.2)
        return self.round_fail(status)

    def after_operation_done(self, result: OperationResult) -> None:
        # 人工停止、节点超时或截图异常时，框架可能不再进入 hold_anchor。
        try:
            self._end_hold()
        except Exception:
            log.error('释放撤离交互键失败', exc_info=True)
        finally:
            super().after_operation_done(result)

    def handle_pause(self) -> None:
        self._resume_prompt = None
        # 框架可能在本轮结束时再次暂停，保留首次起点以完整扣除暂停时间。
        if self._first_pause_start_time is None:
            self._first_pause_start_time = self.pause_start_time
            self._pause_generation += 1
        else:
            self.pause_start_time = self._first_pause_start_time
        self._end_hold()
        super().handle_pause()

    def handle_resume(self) -> None:
        self._first_pause_start_time = None
        super().handle_resume()

    def _press_interact_hold(self) -> bool:
        """按住交互键不松（手柄按提示 A 或 LT / 键盘 F），返回是否送达。"""
        controller = self.ctx.controller
        if pad_driven(self.ctx):
            from src.controls import gamepad
            key = gamepad.pad_key(self.ctx, self._prompt_button)
        else:
            key = controller.action_keys['interact']
        # interact() 不返回拒绝投递的结果。固定本次按键和设备，避免松手时重读配置。
        device = controller.btn_controller
        if not key or controller.btn_press(key, press_time=None) is False:
            return False
        self._held_device = device
        self._held_key = key
        return True

    def _release_interact(self) -> None:
        """按下后切换手柄类型或前后台时，松开原来的键。"""
        key, device = self._held_key, self._held_device
        self._held_key = self._held_device = None
        if key is None:
            return
        if device is self.ctx.controller.btn_controller:
            self.ctx.controller.btn_release(key)
        else:
            device.release(key)

    def _interrupted(self, generation: int) -> OperationRoundResult | None:
        """截图和 OCR 期间可能收到暂停或结束，事件回调也可能晚于运行状态。"""
        run = self.ctx.run_context
        if run.is_context_stop is True:
            self._end_hold()
            return self.round_fail('人工结束')
        if (generation != self._pause_generation or self._first_pause_start_time is not None
                or run.is_context_pause is True):
            self._end_hold()
            return self.round_wait('等待重新核验撤离画面', wait=0.3)
        return None

    def _check_result(self, generation: int, success_status: str) -> OperationRoundResult | None:
        title = self.bagel_result()
        interrupted = self._interrupted(generation)
        if interrupted is not None or title is None:
            return interrupted
        self._end_hold()
        if self._resume_only and not self._attempted_hold:
            return self.round_fail('已进入结算，本次未长按撤离锚点')
        if title == 'VICTORY':
            return self.round_success(success_status)
        if title == 'DEFEAT':
            return self.round_fail(self.STATUS_DEFEATED, data=f'撤离后出现 {title} 结算')
        return self.round_fail(f'撤离后出现 {title} 结算，按失败处理')

    @node_from(from_name='清场后撤离', status='战斗已清场')
    @operation_node(name='长按撤离锚点', is_start_node=True, timeout_seconds=20)
    def hold_anchor(self) -> OperationRoundResult:
        """确认锚点提示后按住交互键；倒计时出现立刻松手。

        结算页随时可能直接出现（超时结束的 VICTORY 没有锚点过程）。
        """
        generation = self._pause_generation
        if not self._fresh_frame():
            return self.round_fail(self.STATUS_FRAME_LOST)
        result = self._check_result(generation, '已到贝果结算')
        if result is not None:
            return result
        if countdown_visible(self.ctx, self.last_screenshot):
            self._end_hold()
            interrupted = self._interrupted(generation)
            if interrupted is not None:
                return interrupted
            if self._resume_only and not self._attempted_hold:
                return self.round_fail('倒计时已开始，本次未长按撤离锚点')
            return self.round_success('倒计时已出现')
        if self._resume_only and self._hold_started is None and not self._attempted_hold and not self.in_run_hud():
            self._resume_prompt = None
            return self.round_retry('等待贝果局内画面', wait=.3)
        prompt, target, button = _anchor_prompt_state(self.ctx, self.last_screenshot)
        interrupted = self._interrupted(generation)
        if interrupted is not None:
            return interrupted
        if self._attempted_hold and prompt == 'missing' and self.last_screenshot[::8, ::8].mean() < 3:
            # 录像 B 在 1265.3 秒出现倒计时、1266.5 秒就已黑屏。慢帧可能漏掉整段倒计时。
            # 黑屏只允许松手并等待，仍须在后续新帧读到结算标题和地图才能认定结果。
            self._end_hold()
            return self.round_success(self.STATUS_TRANSITION)
        # 长按进度环和转场会短时遮住提示。若仍有 OCR 行但目标变了，立即松手。
        if (prompt == 'unsafe' or (self._hold_started is not None and prompt == 'ambiguous')
                or (target is not None and self._anchor_target is not None and target != self._anchor_target)):
            self._end_hold()
            return self.round_fail(self.STATUS_UNSAFE_ANCHOR)
        in_battle = self.combat is not None and self.combat.in_battle(self.last_screenshot)
        interrupted = self._interrupted(generation)
        if interrupted is not None:
            return interrupted
        if in_battle:
            # 战斗中锚点提示仍可能显示（甚至只显示 LT），但长按会被战斗锁住/打断，
            # 必须交给战斗守卫清场后再回来长按。
            self._end_hold()
            if target is not None:
                self._anchor_target = target
            log.info('贝果撤离：锚点交互区处于战斗状态，先自动战斗清场')
            return self.round_success(self.STATUS_CLEAR_BATTLE)
        if self._after_clear:
            if prompt == 'missing':
                return self._return_after_clear(generation)
            # 提示在移动中出现时先停止转向和前进，下一张静止画面才能长按。
            self._finish_recovery()
            return self.round_wait('清场后重新核验锚点', wait=0.2)
        now = time.monotonic()
        if self._hold_started is not None:
            if now - self._hold_started < EXTRACT_HOLD_SECONDS:
                return self.round_wait('长按撤离锚点中', wait=0.3)
            # 按满时长倒计时仍未出现时先松手。重新核对后只重试一次，仍失败则保留现场。
            self._end_hold()
            if self._hold_retried:
                return self.round_fail(self.STATUS_HOLD_TIMEOUT)
            self._hold_retried = True
            log.info('贝果撤离：长按 %.1f 秒倒计时未出现，松手后重试一次', EXTRACT_HOLD_SECONDS)
            return self.round_wait('长按超时，松手后重试', wait=0.5)
        if prompt != 'ready':
            self._resume_prompt = None
            return self.round_retry(self.STATUS_PROMPT_MISS, wait=0.5)
        if self._resume_only:
            previous = self._resume_prompt
            self._resume_prompt = (target, button, self.last_screenshot_time)
            if (previous is None or previous[:2] != (target, button)
                    or self.last_screenshot_time - previous[2] > 1.5):
                return self.round_wait('复核当前撤离锚点', wait=.2)
            self._resume_prompt = None
        self._prompt_button = button
        if not self._press_interact_hold():
            return self.round_retry('撤离交互输入未送达', wait=0.5)
        self._anchor_target = target
        self._attempted_hold = True
        self._hold_started = now
        interrupted = self._interrupted(generation)
        if interrupted is not None:
            return interrupted
        log.info('贝果撤离：核验到锚点提示，长按 %s（上限 %.1f 秒）', self._held_key, EXTRACT_HOLD_SECONDS)
        return self.round_wait('已按住撤离锚点，等待倒计时', wait=0.5)

    def _game_in_foreground(self) -> bool:
        """按键能否送到游戏：后台手柄不看前台窗口；键鼠要求游戏窗口在前台。"""
        if pad_driven(self.ctx):
            return True
        game_win = self.ctx.controller.game_win
        hwnd = game_win.get_hwnd()
        if hwnd is None:
            return True
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow()) == int(hwnd)

    @node_from(from_name='长按撤离锚点', status=STATUS_CLEAR_BATTLE)
    @operation_node(name='清场后撤离', timeout_seconds=240)
    def clear_battle(self) -> OperationRoundResult:
        """锚点被敌人锁住时先交给自动战斗；清场或结算后回到锚点核验。"""
        generation = self._pause_generation
        if not self._fresh_frame():
            return self.round_fail(self.STATUS_FRAME_LOST)
        result = self._check_result(generation, '已到贝果结算')
        if result is not None:
            return result
        if self.combat is None:
            return self.round_fail('缺少战斗守卫，无法清场')
        self._end_hold()
        log.info('贝果撤离：锚点交互区处于战斗状态，先自动战斗清场')
        outcome = self.combat.fight(self, self._game_in_foreground, budget=self.budget)
        self._end_hold()
        if outcome == 'stopped':
            return self.round_fail('人工结束')
        if outcome == 'window-lost':
            return self.round_fail(self.STATUS_FRAME_LOST)
        if outcome == 'timeout':
            return self.round_fail('撤离前战斗超时，保留现场')
        if outcome == 'time-low':
            return self.round_fail('撤离前战斗时间不足，保留现场')
        if outcome == 'defeated':
            return self.round_fail(self.STATUS_DEFEATED, data='锚点战斗中出现 DEFEAT 结算')
        if outcome == 'extracted':
            return self.round_success('已到贝果结算')
        if outcome != 'cleared':
            return self.round_fail('撤离前战斗结果未确认，保留现场')
        self._frame_stamp = self.last_screenshot_time
        self._after_clear = self.recovery is not None and self.budget is not None
        log.info('贝果撤离：锚点前战斗结束（%s），重新核验锚点', outcome)
        return self.round_success('战斗已清场')

    @node_from(from_name='长按撤离锚点', status=STATUS_TRANSITION)
    @node_from(from_name='长按撤离锚点', status='倒计时已出现')
    @node_from(from_name='清场后撤离', status='倒计时已出现')
    @operation_node(name='等待撤离倒计时', timeout_seconds=25)
    def wait_countdown(self) -> OperationRoundResult:
        """倒计时期间不需再操作；VICTORY 结算出现即成功。"""
        generation = self._pause_generation
        if not self._fresh_frame():
            return self.round_fail(self.STATUS_FRAME_LOST)
        result = self._check_result(generation, '撤离成功')
        if result is not None:
            return result
        now = self.operation_usage_time
        if self._countdown_since is None:
            self._countdown_since = now
        if now - self._countdown_since >= _COUNTDOWN_TIMEOUT:
            return self.round_fail(self.STATUS_COUNTDOWN_TIMEOUT)
        return self.round_wait('等待撤离倒计时结束', wait=0.5)
