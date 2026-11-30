# -*- coding: utf-8 -*-
# 自研（ok-zzz 一等应用「贝果计划」的撤离模式）；预设面板版式证据见
# docs/major-feature-parity.md「贝果后台手柄实测」与 tests/fixtures/bagel/p12-preset-panel。
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""撤离模式的预设组合选择：打开预设面板、按名称唯一命中、焦点核验后按 A 应用。

实机证据（`docs/major-feature-parity.md` 第 41 行与 `p12-preset-panel` 夹具）：

- 备战页长按 X 1 秒打开预设面板（``open_presets``，已实现并实测）。
- 面板横向排列最多 3 张卡；页脚键帽是 **A 应用预设 / Y 覆盖预设 / B 返回**。
  **Y 覆盖预设会改写存档方案，自动化绝不按 Y。**
- 卡头左侧的 ``LS`` 键帽旁边是铅笔图标——**LS 是改名键**，不是翻页键。
  改名会改写存档方案名称，自动化绝不按 LS。
- 标题 ``预设组合(2/5)`` 的括号数字含义没有证据（可能是页数也可能是件数），
  **不能当作可翻页的依据**；面板没有任何已核验的翻页手段。
  因此预设不在当前可见卡片里时只能停止，要求用户把目标预设排到可见位置。

**未核验部分（全部有保守护栏，核对不上就停止，绝不猜）**：

- 卡间焦点移动方式：没有任何录像或实机帧拍到。这里按最可能的候选
  （dpad_left/dpad_right 在卡片间移动一格）做**逐步核验**：每按一次，
  下一帧必须用高亮带核验焦点确实按方向移动了一格；焦点不动、跳格、
  反向或读不出都立即中止，**绝不在焦点没变或意外时再按任何方向键**。
  TODO(unverified): 见 docs/bagel-handoff.md 已知问题「extract 缺的四类帧」。
- 「应用预设」按下后的确认与耐久提示：完全没有证据。按 A 后必须看到
  面板关闭**且备战页正面核验可读**才算成功；否则停止并保留现场，绝不盲点。
- 名称匹配的视野完整性：任何一张卡的名称读不出（OCR 空串）时，
  无法证明名称唯一，即使另一张卡看似唯一命中也停止。模糊命中（双命中）同样停止。
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from onedragon.utils.log_utils import log

from ..defs import pad_driven

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext
#: 单步移动后的等待（秒），与导航层其他焦点移动一致。
_STEP_WAIT: float = 0.6
#: 按 A 应用后面板未关闭的等待上限（秒）；超过按有未知弹窗处理。
_APPLY_CLOSE_TIMEOUT: float = 10.0
#: 卡间焦点移动的最大步数：一页最多 3 张卡，两步以内必到；
#: 超过说明焦点模型读错了，不再乱按。
_CARD_FOCUS_STEP_LIMIT: int = 4


class BagelChooseLoadout:
    """在备战页选择预设组合；由 BagelEnter 的节点逐帧驱动。

    拆成独立类而不并进 enter.py：预设面板的状态（逐步核验、应用核验）
    与入场状态机正交，单独测试。

    用法：调用方确认已在备战页后，逐帧调用 ``step``；返回 None 表示还在进行
    （本帧已发了至多一次输入或纯观察），返回字符串表示结束
    （``DONE`` 或失败原因）。每次调用发输入前都重新核验当前画面——
    「已送达」≠「已生效」。
    """

    #: 成功结束的标记。
    DONE: str = 'done'

    def __init__(self, ctx: ZContext, preset_name: str) -> None:
        """只支持后台手柄模式；前台键鼠的预设选择没有实现。

        Args:
            ctx: 运行上下文。
            preset_name: 目标预设的显示名；用户必须先在游戏里改成唯一名字，
                且预设要在面板打开时可见（没有已核验的翻页手段）。
        """
        self.ctx: ZContext = ctx
        self.preset_name: str = preset_name
        # 方向步进状态：None 无在途步进；否则为 (按下的键, 按前的焦点)。
        # 每按一次方向键，下一帧必须核验焦点按方向移动一格才允许继续；
        # 核验失败置 _step_failed，之后绝不再按任何方向键。
        self._pending_step: tuple[str, int] | None = None
        self._step_failed: bool = False
        self._focus_steps: int = 0
        self._applied_at: float | None = None

    def step(self, op, screen) -> str | None:
        """推进一次预设选择。

        Args:
            op: 调用方操作（用它发 round 结果与手柄输入）。
            screen: 当前 1080p 截图。

        Returns:
            None 表示还在进行；``DONE`` 表示预设已应用并核验；
            其他字符串是失败原因，调用方应停止并保留现场。
        """
        if not pad_driven(self.ctx):
            return '前台键鼠的预设选择尚未实现'
        from src.navigation.bagel import (
            match_preset_card,
            open_presets,
            prepare_visible,
            preset_cards,
            preset_panel_visible,
        )
        if not preset_panel_visible(op, screen):
            if self._applied_at is not None:
                # 面板已关闭。光标题消失不算成功：必须正面核验回到备战页
                # （预设组合/前往空洞按钮都在），且没有覆盖在上面的未知弹窗——
                # 备战页完整可读就是没有未知弹窗的最强证据。
                if prepare_visible(op, screen):
                    return self.DONE
                if time.monotonic() - self._applied_at > _APPLY_CLOSE_TIMEOUT:
                    return (
                        '应用预设后面板关闭但未核验到完整备战页：可能有未知弹窗，'
                        '已停止并保留现场（该画面版式无实机证据，未操作）'
                    )
                return None
            opened = open_presets(op, screen)
            if opened.is_fail:
                return f'打开预设面板失败：{opened.status}'
            return None
        if self._applied_at is not None:
            # 已按过 A 但面板还在：按下被吃掉，或有未知的确认/耐久提示弹窗。
            # 该弹窗版式完全没有证据，不猜不点；超时按失败处理、保留现场。
            if time.monotonic() - self._applied_at > _APPLY_CLOSE_TIMEOUT:
                return (
                    '应用预设后面板未关闭：可能有未知的确认或耐久提示，'
                    '已停止并保留现场（该弹窗版式无实机证据，未操作）'
                )
            return None
        cards = preset_cards(op, screen)
        hit = match_preset_card(cards, self.preset_name)
        if hit is None:
            names = '、'.join(f'「{name}」' for name, _ in cards if name) or '（读不到名称）'
            return (
                f'可见预设卡没有唯一命中「{self.preset_name}」（读到 {names}）。'
                '面板没有已核验的翻页手段（标题括号数字含义无证据，LS 是改名键），'
                '请确认预设已改成唯一的自定义名字、并排在预设列表前列'
            )
        if any(not name for name, _ in cards):
            # 反幻觉护栏：有卡名称读不出，视野不完整。
            # 即使目标在另一张卡上唯一命中，读不出的卡也可能是同名卡，绝不按 A。
            return (
                f'有预设卡名称读不出（{[(n, v) for n, v in cards]}），视野不完整，'
                '无法证明名称唯一，停止并保留现场'
            )
        return self._apply_card(op, screen, hit)

    def _apply_card(self, op, screen, hit: int) -> str | None:
        """把焦点移到命中卡并按 A 应用。

        键帽证据：A 应用预设 / Y 覆盖预设 / B 返回；LS 是改名键（铅笔图标）。
        自动化只按 A，绝不按 Y 或 LS。
        卡间焦点移动方式无实机证据：方向键按**逐步核验**实现——
        每按一次，下一帧必须用卡头高亮带核验焦点确实按方向移动了一格，
        核验通过才允许下一步；焦点不动（方向键无效）、跳格、反向或读不出
        都立即中止，**绝不在焦点没变或意外时再按任何方向键**。
        """
        from src.navigation.bagel import preset_focused_card
        focus = preset_focused_card(op, screen)
        if self._pending_step is not None:
            verdict = self._verify_step(focus)
            if verdict is not None:
                return verdict
            # 核验通过，继续按本帧画面走正常流程（focus 已是新位置）。
        if focus == hit:
            # 当前帧焦点核验在目标卡上：立即按 A，不用任何过期状态。
            return self._press_apply()
        if focus is None:
            if self._step_failed:
                return '预设卡焦点读不出且方向步进已失败过，中止（绝不盲按方向键或 A）'
            # 面板刚打开还没有移动过：实机夹具里焦点在第 0 张卡，
            # 读不出说明这一帧在过渡或遮挡，等下一帧，不乱按。
            return None
        if self._step_failed:
            return '方向步进已失败过（焦点不动或意外），不再按任何方向键，停止并保留现场'
        if self._focus_steps >= _CARD_FOCUS_STEP_LIMIT:
            return (
                f'预设卡焦点移动 {_CARD_FOCUS_STEP_LIMIT} 步仍未到目标卡（焦点核验失败），'
                '停止并保留现场（卡间焦点行为未实机核验，绝不盲按）'
            )
        from src.controls.gamepad import press
        # TODO(unverified): 卡间焦点移动按 dpad_left/dpad_right 候选实现，
        # 没有任何实机证据。护栏：下一步必须读到焦点恰好按方向移动一格；
        # 不动、跳格、反向或读不出都中止，绝不再按。
        button = 'dpad_right' if hit > focus else 'dpad_left'
        if not press(self.ctx, button):
            return None
        self._pending_step = (button, focus)
        self._focus_steps += 1
        log.info('贝果预设：手柄 %s 移动卡焦点（%s → %s，第 %s 步，未核验行为，逐步核验）',
                 button, focus, hit, self._focus_steps)
        time.sleep(_STEP_WAIT)
        return None

    def _verify_step(self, focus: int | None) -> str | None:
        """核验上一步方向移动：焦点必须按方向恰好移动一格。

        Returns:
            None 表示核验通过（调用方按新焦点继续）；
            字符串是失败原因——焦点不动、跳格、反向或读不出都永久中止，
            绝不再按任何方向键。
        """
        button, before = self._pending_step
        self._pending_step = None
        expected = before + (1 if button == 'dpad_right' else -1)
        if focus == expected:
            log.info('贝果预设：方向步进核验通过，焦点 %s → %s', before, focus)
            return None
        self._step_failed = True
        if focus is None:
            return (
                f'方向步进（{button}）后焦点高亮带读不出，步进失败，'
                '绝不再按方向键或 A，停止并保留现场'
            )
        if focus == before:
            return (
                f'方向步进（{button}）后焦点仍在卡 {before}，方向键不能移动卡焦点'
                '（该行为无实机证据），绝不再按，停止并保留现场'
            )
        return (
            f'方向步进（{button}）后焦点落在意外的卡 {focus}（预期 {expected}），'
            '焦点模型与实机不符，绝不再按，停止并保留现场'
        )

    def _press_apply(self) -> str | None:
        """焦点已在当前帧核实在目标卡：按 A 应用。绝不按 Y（覆盖预设）或 LS（改名）。"""
        from src.controls.gamepad import press
        if not press(self.ctx, 'a'):
            return None
        self._applied_at = time.monotonic()
        log.info('贝果预设：焦点已核实在目标卡，按 A 应用「%s」', self.preset_name)
        return None
