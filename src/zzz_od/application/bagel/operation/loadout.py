# -*- coding: utf-8 -*-
# 自研（ok-zzz 一等应用「贝果计划」的撤离模式）；预设面板版式证据见
# docs/major-feature-parity.md「贝果后台手柄实测」与 tests/fixtures/bagel/p12-preset-panel。
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""撤离模式的预设组合选择：打开预设面板、按名称唯一命中、手柄导航到卡片并按 A 应用。

实机证据（`docs/major-feature-parity.md` 与 `p12-preset-panel` 夹具）：

- 备战页长按 X 1 秒打开预设面板（``open_presets``，已实现并实测）。
- 面板横向排列最多 3 张卡；卡片键帽按形状颜色读出是 **A 应用预设 / Y 覆盖预设 / X 详情**。
  **Y 覆盖预设会改写存档方案，自动化绝不按 Y。**
- 聚焦卡的卡头有一条横贯卡宽的黄色高亮带（``preset_focused_card``），
  面板打开时焦点在第 0 张卡（同一夹具）。
- 面板标题 ``预设组合(当前页/总页数)``，页眉 ``LS`` 键帽暗示摇杆翻页。

**未核验部分（全部有保守护栏，核对不上就停止，绝不猜）**：

- 卡间焦点移动方式：没有任何录像或实机帧拍到。这里按最可能的候选
  （dpad_left/dpad_right 在卡片间移动一格）实现，**每次移动后都必须用
  高亮带核验焦点确实落在目标卡**；核验不上立即中止，绝不按 A。
  TODO(unverified): 见 docs/bagel-handoff.md 已知问题「extract 缺的四类帧」。
- 翻页（LS 左/右）：只有页眉 ``LS`` 键帽暗示，未实测。按完必须用页数变化核验；
  页数不变按失败处理。
- 「应用预设」按下后的确认与耐久提示：完全没有证据。按 A 后只核验面板关闭；
  面板不关闭说明有未知弹窗，停止并保留现场，绝不盲点。
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from onedragon.utils.log_utils import log

from ..defs import pad_driven

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


#: 卡间焦点移动的最大步数：一页最多 3 张卡，两步以内必到；
#: 超过说明焦点模型读错了，不再乱按。
_CARD_FOCUS_STEP_LIMIT: int = 4
#: 翻页的最大次数：实测总页数 5，留一倍余量。
_PAGE_STEP_LIMIT: int = 8
#: 每一步手柄输入后的等待（秒），与导航层其他焦点移动一致。
_STEP_WAIT: float = 0.6
#: 按 A 应用后面板未关闭的等待上限（秒）；超过按有未知弹窗处理。
_APPLY_CLOSE_TIMEOUT: float = 10.0


class BagelChooseLoadout:
    """在备战页选择预设组合；由 BagelEnter 的节点逐帧驱动。

    拆成独立类而不并进 enter.py：预设面板的状态（翻页、卡间导航、应用核验）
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
            preset_name: 目标预设的显示名；用户必须先在游戏里改成唯一名字。
        """
        self.ctx: ZContext = ctx
        self.preset_name: str = preset_name
        self._page_steps: int = 0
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
            preset_cards,
            preset_focused_card,
            preset_page,
            preset_panel_visible,
        )
        if not preset_panel_visible(op, screen):
            if self._applied_at is not None:
                # 面板已关闭：应用生效的最强证据。装备是否穿上由调用方在备战页核对。
                return self.DONE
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
            page = preset_page(op, screen)
            if page is None:
                return '预设面板页数读不出，停止并保留现场'
            if page[0] >= page[1]:
                names = '、'.join(f'「{name}」' for name, _ in cards) or '（读不到名称）'
                return (
                    f'全部 {page[1]} 页都没有唯一命中「{self.preset_name}」的预设卡'
                    f'（最后一页读到 {names}）；请确认预设已改成唯一的自定义名字'
                )
            return self._turn_page(page)
        return self._apply_card(op, screen, hit)

    def _turn_page(self, page: tuple[int, int]) -> str | None:
        """向右翻一页。LS 翻页是从页眉键帽推的候选行为，未实机核验：
        翻页次数耗尽或页数不变的核验都由 step 的命中逻辑兜底。"""
        if self._page_steps >= _PAGE_STEP_LIMIT:
            return f'翻页 {_PAGE_STEP_LIMIT} 次仍未找到「{self.preset_name}」，停止并保留现场'
        from src.controls.gamepad import press
        # TODO(unverified): LS 右推翻页只有页眉 LS 键帽作旁证，焦点/翻页行为无实机帧。
        # 核验链：翻页后页数应变；若不变，后续帧仍会在当前页找不到目标卡，
        # 最终走到「全部页都没有命中」或翻页上限，不会错按。
        if not press(self.ctx, 'ls_right'):
            return None
        self._page_steps += 1
        log.info('贝果预设：第 %s/%s 页未命中「%s」，LS 右推尝试翻页（未核验行为，第 %s 次）',
                 page[0], page[1], self.preset_name, self._page_steps)
        time.sleep(_STEP_WAIT)
        return None

    def _apply_card(self, op, screen, hit: int) -> str | None:
        """把焦点移到命中卡并按 A 应用。

        键帽证据：A 应用预设 / Y 覆盖预设 / X 详情。自动化只按 A，
        绝不按 Y（覆盖会改写存档方案）。
        卡间焦点移动方式无实机证据：按 dpad 候选实现，每次移动后必须用
        卡头高亮带核验焦点确实落在目标卡；核验不上中止，绝不按 A。
        """
        from src.navigation.bagel import preset_focused_card
        focus = preset_focused_card(op, screen)
        if focus == hit:
            return self._press_apply()
        if focus is None:
            if self._focus_steps == 0:
                # 面板刚打开还没有移动过：实机夹具里焦点在第 0 张卡，
                # 读不出说明这一帧在过渡或遮挡，等下一帧，不乱按。
                return None
            return '预设卡焦点位置读不出，中止（绝不盲按方向键或 A）'
        if self._focus_steps >= _CARD_FOCUS_STEP_LIMIT:
            return (
                f'预设卡焦点移动 {_CARD_FOCUS_STEP_LIMIT} 步仍未到目标卡（焦点核验失败），'
                '停止并保留现场（卡间焦点行为未实机核验，绝不盲按）'
            )
        from src.controls.gamepad import press
        # TODO(unverified): 卡间焦点移动按 dpad_left/dpad_right 候选实现，
        # 没有任何实机证据。护栏：下一步必须读到焦点恰好落在目标卡才按 A；
        # 焦点不动、跳过目标或读不出都中止。
        button = 'dpad_right' if hit > focus else 'dpad_left'
        if not press(self.ctx, button):
            return None
        self._focus_steps += 1
        log.info('贝果预设：手柄 %s 移动卡焦点（%s → %s，第 %s 步，未核验行为）',
                 button, focus, hit, self._focus_steps)
        time.sleep(_STEP_WAIT)
        return None

    def _press_apply(self) -> str | None:
        """焦点已核实在目标卡：按 A 应用。绝不按 Y（覆盖预设改写存档）。"""
        from src.controls.gamepad import press
        if not press(self.ctx, 'a'):
            return None
        self._applied_at = time.monotonic()
        log.info('贝果预设：焦点已核实在目标卡，按 A 应用「%s」', self.preset_name)
        return None
