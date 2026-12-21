# -*- coding: utf-8 -*-
# 自研（ok-zzz 一等应用「贝果计划」的撤离模式）；预设面板版式证据见
# docs/major-feature-parity.md「贝果后台手柄实测」与 tests/fixtures/bagel/p12-preset-panel。
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""撤离模式的预设组合选择：打开预设面板、按名称唯一命中、焦点核验后按 A 应用。

实机证据见 `p12-preset-panel` 和 `preset-169-*` 夹具。

- 备战页长按 X 1 秒打开预设面板（``open_presets``，已实现并实测）。
- 面板横向排列最多 5 张卡（实机 ``5/5``），初始可见前三张；2026-12-18 实机核实
  dpad_right 可逐张向右并触发横移：第 4 张在横移后右侧，第 5 张再横移后位于右侧。
  页脚键帽是 **A 应用预设 / Y 覆盖预设 / B 返回**。
  **Y 覆盖预设会改写存档方案，自动化绝不按 Y。**
- 卡头左侧的 ``LS`` 键帽旁边是铅笔图标——**LS 是改名键**，不是翻页键。
  改名会改写存档方案名称，自动化绝不按 LS。
- 标题 ``预设组合(2/5)`` 的括号数字含义没有证据（可能是页数也可能是件数），
  **不能当作可翻页的依据**；初始三张无目标时只按核验后的 dpad_right 最多 4 步
  查找第 4/5 张，每步核验焦点与卡片连续性；仍找不到或布局读不出时停止。

**焦点和换装核对**

- 16:9 实帧核实 dpad_right 可逐张移到第三张，第三张会横移至中央。
  左移再右移后第三张位于第二列，下一次打开时仍须重新核实布局。每按一次，
  下一帧必须用高亮带核验焦点确实按方向移动了一格；焦点不动、跳格、
  反向或读不出都立即中止，**绝不在焦点没变或意外时再按任何方向键**。
- 第三张卡按 A 后直接回到备战页，物资差一个的情况必须同时核实道具数量和总价。
  其他确认与耐久提示没有证据，出现时停止并保留现场。
- 名称匹配的视野完整性：任何一张卡的名称读不出（OCR 空串）时，
  无法证明名称唯一，即使另一张卡看似唯一命中也停止。模糊命中（双命中）同样停止。
"""
from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

import cv2
from onedragon.base.geometry.rectangle import Rect
from onedragon.utils.log_utils import log

from ..defs import pad_driven
from ..vision.slots import slot_crop
from .clear_loadout import LOADOUT_CENTERS
from .transfer import carried_slot_state

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext
#: 单步移动后的等待（秒），与导航层其他焦点移动一致。
_STEP_WAIT: float = 0.6
#: 按 A 应用后面板未关闭的等待上限（秒）；超过按有未知弹窗处理。
_APPLY_CLOSE_TIMEOUT: float = 10.0
#: 可见的三张卡之间最多移动两步。
_CARD_FOCUS_STEP_LIMIT: int = 2
#: 五张预设卡从第一张到第五张最多四步；仅用于逐帧核验的隐藏卡查找。
_PRESET_SEARCH_STEP_LIMIT: int = 4
# 16:9 手柄备战页，依次为三格武备和前两格装备的耐久图标中心。背包装备显示 ∞。
_DURABILITY_ICONS = ((1331, 389), (1331, 594), (1331, 799), (1502, 340), (1613, 340))


def _durability_reading(op, screen, index: int) -> tuple[int, int] | None:
    """先定位白色耐久图标，再读取右侧单个完整分数。"""
    x, y = _DURABILITY_ICONS[index]
    icon = screen[y - 12:y + 12, x - 12:x + 12]
    mask = cv2.inRange(icon, (165, 165, 165), (255, 255, 255))
    # 武备图标为 17×18 或 17×19，装备为 15×16。中上部有闪电形缺口。
    left, top, width, height = cv2.boundingRect(mask)
    if (not 14 <= width <= 19 or not 15 <= height <= 20
            or abs(left + width / 2 - 12) > 2 or abs(top + height / 2 - 12) > 2
            or not 120 <= cv2.countNonZero(mask) <= 215 or mask[8, 13] or not mask[15, 12]):
        return None
    rows = op.ctx.ocr_service.get_ocr_result_list(
        image=screen, rect=Rect(x + 14, y - 14, x + 72, y + 14), crop_first=True,
    )
    if not rows or len(rows) != 1:
        return None
    match = re.fullmatch(r'(0|[1-9][0-9]?)/([1-9][0-9]?)', str(rows[0].data))
    if match is None:
        return None
    current, maximum = map(int, match.groups())
    return (current, maximum) if current <= maximum else None


def _card_equipment(op, screen, index: int, left: int | None = None):
    """空槽保留位置，已占槽保存图标中心，道具额外核实数量。"""
    from src.navigation.bagel import preset_item_quantity, preset_slot_centers
    icons, counts = [], []
    for slot, center in enumerate(preset_slot_centers(op, index, left)):
        occupied = carried_slot_state(screen, center)
        if occupied is None:
            return None
        icons.append(slot_crop(screen, center, half=24).copy() if occupied else None)
        if slot >= 6:
            count = preset_item_quantity(op, screen, center) if occupied else None
            if occupied and count is None:
                return None
            counts.append(count)
    return (tuple(icons), tuple(counts)) if any(icon is not None for icon in icons) else None


def _same_icon(icon: MatLike, area: MatLike) -> bool:
    """P12 隐匿道具在卡面与备战页的缩放约为 1.1，必须保留图标颜色差异。"""
    # 16:9 实帧的武备和道具还分别匹配 51、52、53 像素模板。
    # 背包图案在 1.10 附近仍有轻微缩放误差，补齐 1.09 档避免临界误判。
    for scale in (1.1, 1.09, 1.0, 51 / 48, 52 / 48, 53 / 48, 1.05, 1.15):
        template = cv2.resize(icon, None, fx=scale, fy=scale)
        if cv2.matchTemplate(area, template, cv2.TM_SQDIFF_NORMED).min() < .04:
            return True
    return False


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

    def __init__(self, ctx: ZContext, preset_name: str, *, max_value: int = 0) -> None:
        """只支持后台手柄模式；前台键鼠的预设选择没有实现。

        Args:
            ctx: 运行上下文。
            preset_name: 目标预设在面板打开时可见且唯一的显示名，支持数字名。
            max_value: 应用前允许的装备总价上限，0 表示不限。
        """
        self.ctx: ZContext = ctx
        self.preset_name: str = preset_name
        self.max_value = max_value
        # 方向步进状态：None 无在途步进；否则为 (按下的键, 按前的焦点)。
        # 每按一次方向键，下一帧必须核验焦点按方向移动一格才允许继续；
        # 保留首次核验失败原因，后续调用不再发送输入。
        self._pending_step: tuple[str, int] | None = None
        self._outcome: str | None = None
        self._target_index: int | None = None
        self._target_card: tuple[str, str] | None = None
        self._previous_cards: list[tuple[str, str]] = []
        self._equipment: tuple[MatLike | None, ...] | None = None
        self._item_counts: tuple[int | None, ...] = ()
        self._durability: dict[int, tuple[int, int]] = {}
        self.applied_value: str = ''
        self.durability_mismatch = False
        self._focus_steps: int = 0
        self._applied_at: float | None = None
        # 目标不在初始三张可见卡时，逐步向右查找到第 4/5 张；每次只按一次并核验下一帧。
        self._search_pending: bool = False
        self._search_focus: int | None = None
        self._known_cards: dict[int, tuple[str, str]] = {}

    def step(self, op, screen) -> str | None:
        """推进一次预设选择。

        Args:
            op: 调用方操作（用它发 round 结果与手柄输入）。
            screen: 当前 1080p 截图。

        Returns:
            None 表示还在进行；``DONE`` 表示已返回备战页，待核对换装；
            其他字符串是失败原因，调用方应停止并保留现场。
        """
        if self._outcome is None:
            self._outcome = self._advance(op, screen)
        return self._outcome

    def _advance(self, op, screen) -> str | None:
        if not pad_driven(self.ctx):
            return '前台键鼠的预设选择尚未实现'
        from src.navigation.bagel import (
            match_preset_card,
            norm_text,
            open_presets,
            prepare_visible,
            preset_cards,
            preset_dialog_visible,
            preset_panel_visible,
            preset_shifted,
        )
        if getattr(op, '_resume_check', False) is True:
            return '预设选择已暂停，停止并保留现场'
        if self._applied_at is not None and time.monotonic() - self._applied_at > _APPLY_CLOSE_TIMEOUT:
            return '应用预设后未及时核验到完整备战页，停止并保留现场'
        pending = self._pending_step is not None or self._search_pending
        panel = preset_panel_visible(op, screen)
        if not panel and not pending and self._applied_at is None:
            opened = open_presets(op, screen)
            return f'打开预设面板失败：{opened.status}' if opened.is_fail else None
        if screen is not None and preset_dialog_visible(op, screen):
            return '检测到预设操作或资源提示，停止并保留现场'
        if not panel:
            if pending:
                return '移动焦点后预设面板消失，停止并保留现场'
            # 此处只核验返回备战页，携带内容还要在下一节点的新帧上复核。
            return self.DONE if prepare_visible(op, screen) else None
        if self._applied_at is not None:
            # 面板未关闭时只观察，绝不补按 A。
            return None
        if self._search_pending:
            return self._verify_and_continue_search(op, screen)
        cards = preset_cards(op, screen)
        shifted = preset_shifted(op, screen)
        if shifted:
            if len(cards) != 4:
                return '横移后无法核实预设卡位置，停止并保留现场'
            # 第三张起初只能读到名称，横移后必须复核原名称和左侧第二张价格。
            # 第四张卡已保存时右侧不再是空「未命名方案/0」，而是下一张真实卡
            # （2026-12-17 实机为「3/14000」）；空位或有效已保存卡都可证明
            # 横移布局，空白读数仍拒绝。
            trailing_ok = (
                cards[3] == ('未命名方案', '0')
                or (cards[3][0] not in ('', '未命名方案')
                    and re.fullmatch(r'[1-9][0-9]{2,5}', cards[3][1]) is not None)
            )
            if (self._pending_step != ('dpad_right', 1) or self._target_index != 2
                    or len(self._previous_cards) != 3
                    or not cards[1][1] or cards[1][1] != self._previous_cards[1][1]
                    or not trailing_ok):
                return '横移后无法核实预设卡位置，停止并保留现场'
            cards[:2] = self._previous_cards[:2]
        hit = match_preset_card(cards, self.preset_name)
        if hit is None and self._pending_step is None:
            return self._start_hidden_search(op, screen, cards, shifted)
        if self._pending_step is not None and (
            hit is None or hit != self._target_index or any(not n for n, _ in cards)
            or cards[hit][0] != self._target_card[0]
            or (not shifted and cards != self._previous_cards)
            or (self._target_card[1] and cards[hit][1] != self._target_card[1])
        ):
            return '移动焦点后无法核实原位置的预设，停止并保留现场'
        if hit is None:
            names = '、'.join(f'「{name}」' for name, _ in cards if name) or '（读不到名称）'
            return (
                f'可见预设卡没有唯一命中「{self.preset_name}」（读到 {names}）。'
                '已核验的翻页只有 dpad_right 逐张查找（标题括号数字含义无证据，LS 是改名键），'
                '请确认预设名称唯一、卡片可读'
            )
        if any(not name for name, _ in cards):
            # 反幻觉护栏：有卡名称读不出，视野不完整。
            # 即使目标在另一张卡上唯一命中，读不出的卡也可能是同名卡，绝不按 A。
            return (
                f'有预设卡名称读不出（{[(n, v) for n, v in cards]}），视野不完整，'
                '无法证明名称唯一，停止并保留现场'
            )
        name, value = cards[hit]
        # 模糊命中只能排除相似的第二张卡，不能独自授权换装。
        if norm_text(name) != norm_text(self.preset_name) or name == '未命名方案':
            return '预设名称未精确匹配唯一方案，停止并保留现场'
        cropped = hit == 2 and not shifted and not value
        if not cropped and not re.fullmatch(r'[1-9][0-9]{2,5}', value):
            return '目标预设价值不明，停止并保留现场'
        self._previous_cards = cards.copy()
        self._target_card = cards[hit]
        return self._apply_card(op, screen, hit)

    def _no_match_error(self, cards: list[tuple[str, str]]) -> str:
        names = '、'.join(f'「{name}」' for name, _ in cards if name) or '（读不到名称）'
        return (
            f'可见预设卡没有唯一命中「{self.preset_name}」（读到 {names}）。'
            '已核验的翻页只有 dpad_right 逐张查找（标题括号数字含义无证据，LS 是改名键），'
            '请确认预设名称唯一、卡片可读'
        )

    @staticmethod
    def _slot_readable(card: tuple[str, str]) -> bool:
        """完整槽位可读：已保存卡有名称和金币数，或游戏空槽「未命名方案/0」。"""
        name, value = card
        return bool(name) and (
            re.fullmatch(r'[1-9][0-9]{2,5}', value) is not None
            or card == ('未命名方案', '0')
        )

    def _press_search_right(self, op) -> str | None:
        from src.controls.gamepad import press
        from src.navigation.bagel import _pad_input_allowed
        if not _pad_input_allowed(op):
            return '预设选择中断，停止并保留现场'
        if not press(self.ctx, 'dpad_right'):
            return '预设方向输入未确认送达，停止并保留现场'
        self._search_pending = True
        self._focus_steps += 1
        log.info('贝果预设：目标「%s」未在前三张可见卡，按 dpad_right 向右查找（第 %s 步）',
                 self.preset_name, self._focus_steps)
        time.sleep(_STEP_WAIT)
        return None

    def _start_hidden_search(self, op, screen, cards, shifted: bool) -> str | None:
        """目标不在初始三张卡：只有完整核验布局后才允许按一次右方向键查找。"""
        from src.navigation.bagel import (
            PRESET_NAME_MATCH_MIN, preset_focused_card, preset_focused_left, preset_name_ratio,
        )
        if any(name and preset_name_ratio(name, self.preset_name) >= PRESET_NAME_MATCH_MIN
               for name, _ in cards):
            return self._no_match_error(cards)
        if (screen is None or shifted or self._focus_steps != 0 or self._pending_step is not None
                or self._target_index is not None or len(cards) != 3
                or any(not name for name, _ in cards)):
            return self._no_match_error(cards)
        focus = preset_focused_card(op, screen)
        left = preset_focused_left(op, screen)
        if focus not in (0, 1) or left != 60 + focus * 783:
            return self._no_match_error(cards)
        self._known_cards = {0: cards[0], 1: cards[1], 2: cards[2]}
        self._search_focus = focus
        return self._press_search_right(op)

    def _verify_and_continue_search(self, op, screen) -> str | None:
        """核验向右一格的焦点与卡片连续性；继续查找，或在目标聚焦后按 A。"""
        from src.navigation.bagel import (
            _pad_input_allowed,
            match_preset_card,
            norm_text,
            preset_cards,
            preset_focused_card,
            preset_focused_left,
            preset_shifted,
        )
        cards = preset_cards(op, screen)
        shifted = preset_shifted(op, screen)
        left = preset_focused_left(op, screen)
        focus_view = preset_focused_card(op, screen)
        old = self._search_focus
        if old is None or left is None or focus_view is None:
            return (
                '方向步进（dpad_right）后焦点高亮带读不出，步进失败，'
                '绝不再按方向键或 A，停止并保留现场'
            )
        known = self._known_cards
        new = old + 1
        mismatch = (
            '方向步进（dpad_right）后预设卡布局或读数与已验证状态不符，'
            '绝不再按，停止并保留现场'
        )
        if old == 0:
            if shifted or left != 843 or len(cards) != 3 or focus_view != 1:
                return mismatch
            if (cards[0] != known[0] or cards[1] != known[1]
                    or not cards[2][0] or cards[2][0] != known[2][0]
                    or (known[2][1] and cards[2][1] and cards[2][1] != known[2][1])):
                return mismatch
            if cards[2][1]:
                known[2] = cards[2]
        elif old == 1:
            if not shifted or left != 321 or len(cards) != 4 or focus_view != 2:
                return mismatch
            if (not cards[1][1] or cards[1][1] != known[1][1]
                    or not self._slot_readable(cards[2]) or not self._slot_readable(cards[3])
                    or cards[2][0] != known[2][0]
                    or (known[2][1] and cards[2][1] != known[2][1])):
                return mismatch
            known[2] = cards[2]
            known[3] = cards[3]
        elif old == 2:
            if not shifted or left != 1104 or len(cards) != 4 or focus_view != 3:
                return mismatch
            if (cards[1][1] != known[1][1] or cards[2] != known[2]
                    or not self._slot_readable(cards[3])
                    or (known[3][1] and cards[3][1] != known[3][1])):
                return mismatch
            if cards[3][1]:
                known[3] = cards[3]
        elif old == 3:
            if not shifted or left != 1104 or len(cards) != 4 or focus_view != 3:
                return mismatch
            if (not cards[1][1] or cards[1][1] != known[2][1]
                    or cards[2] != known[3]
                    or not self._slot_readable(cards[3])):
                return mismatch
            known[4] = cards[3]
        else:
            return mismatch
        self._search_pending = False
        self._search_focus = new
        log.info('贝果预设：方向步进核验通过，焦点卡 %s → %s', old, new)
        if not _pad_input_allowed(op):
            return '预设选择中断，停止并保留现场'
        if any(not name for i, (name, _) in sorted(known.items())):
            return '有预设卡名称读不出，视野不完整，无法证明名称唯一，停止并保留现场'
        known_list = [known[i] for i in sorted(known)]
        hit = match_preset_card(known_list, self.preset_name)
        if hit is None:
            return (
                self._no_match_error(known_list)
                if new >= _PRESET_SEARCH_STEP_LIMIT
                else self._press_search_right(op)
            )
        if hit > new:
            return self._press_search_right(op)
        if hit < new:
            return mismatch
        name, value = known_list[hit]
        if norm_text(name) != norm_text(self.preset_name) or name == '未命名方案':
            return '预设名称未精确匹配唯一方案，停止并保留现场'
        if not re.fullmatch(r'[1-9][0-9]{2,5}', value):
            return '目标预设价值不明，停止并保留现场'
        self._previous_cards = known_list
        self._target_card = (name, value)
        return self._apply_card(op, screen, focus_view)

    def matches_equipment(self, screen, states: list[bool | None]) -> bool:
        """匹配整套预设，不能用换装前已有的任意装备代替成功证据。"""
        if self._equipment is None or len(states) != len(self._equipment):
            return False
        for icon, occupied, center in zip(self._equipment, states, LOADOUT_CENTERS):
            if occupied != (icon is not None):
                return False
            if icon is not None and not _same_icon(icon, slot_crop(screen, center, half=50)):
                return False
        return True

    def matches_readings(self, op, screen) -> bool:
        """核对道具件数、总价，以及换装后和出发前可读的耐久分数。"""
        from src.navigation.bagel import prepare_preset_quantities, prepare_preset_value
        self.durability_mismatch = False
        if not self.applied_value or len(self._item_counts) != 4:
            return False
        counts = prepare_preset_quantities(op, screen, self._item_counts)
        return (counts == self._item_counts and prepare_preset_value(op, screen) == int(self.applied_value)
                and self._matches_durability(op, screen))

    def _matches_durability(self, op, screen) -> bool:
        geometry = getattr(op.ctx.controller, 'frame_geometry', None)
        source = geometry.get('source') if isinstance(geometry, dict) else None
        if (not pad_driven(self.ctx) or not isinstance(source, (list, tuple)) or len(source) != 2
                or not all(type(n) is int and n > 0 for n in source) or source[0] * 9 != source[1] * 16
                or getattr(screen, 'shape', None) != (1080, 1920, 3)):
            return True
        # 预设卡上没有耐久。只有同一次换装后两次都读到的数值才能比较。
        for index, icon in enumerate((self._equipment or ())[:len(_DURABILITY_ICONS)]):
            if icon is None or carried_slot_state(screen, LOADOUT_CENTERS[index]) is not True:
                continue
            reading = _durability_reading(op, screen, index)
            if reading is None:
                continue
            previous = self._durability.get(index)
            if reading[0] == 0 or (previous is not None and previous != reading):
                self.durability_mismatch = True
                log.warning('贝果预设第 %s 格耐久为零或发生变化，前次 %s，本次 %s', index + 1, previous, reading)
                return False
            self._durability[index] = reading
        return True

    def _apply_card(self, op, screen, hit: int) -> str | None:
        """把焦点移到命中卡并按 A 应用。

        键帽证据：A 应用预设 / Y 覆盖预设 / B 返回；LS 是改名键（铅笔图标）。
        自动化只按 A，绝不按 Y 或 LS。
        方向键按逐步核验实现——
        每按一次，下一帧必须用卡头高亮带核验焦点确实按方向移动了一格，
        核验通过才允许下一步；焦点不动（方向键无效）、跳格、反向或读不出
        都立即中止，**绝不在焦点没变或意外时再按任何方向键**。
        """
        from src.navigation.bagel import _pad_input_allowed, preset_focused_card
        focus = preset_focused_card(op, screen)
        if self._pending_step is not None:
            error = self._verify_step(focus)
            if error is not None:
                return error
            # 核验通过，继续按本帧画面走正常流程（focus 已是新位置）。
        if focus is None:
            # 面板刚打开还没有移动过：实机夹具里焦点在第 0 张卡，
            # 读不出说明这一帧在过渡或遮挡，等下一帧，不乱按。
            return None
        if focus == hit and screen is not None:
            if not self._target_card[1]:
                return '目标预设价值不明，停止并保留现场'
            from src.navigation.bagel import preset_focused_left
            left = preset_focused_left(op, screen)
            equipment = _card_equipment(op, screen, hit, left)
            if equipment is None:
                return '预设卡为空或槽位、数量识别不完整，停止并保留现场'
            self._equipment, self._item_counts = equipment
        if not _pad_input_allowed(op):
            return '预设选择中断，停止并保留现场'
        if focus == hit:
            return self._press_apply()
        if self._focus_steps >= _CARD_FOCUS_STEP_LIMIT:
            return (
                f'预设卡焦点移动 {_CARD_FOCUS_STEP_LIMIT} 步仍未到目标卡（焦点核验失败），'
                '停止并保留现场'
            )
        from src.controls.gamepad import press
        button = 'dpad_right' if hit > focus else 'dpad_left'
        if not press(self.ctx, button):
            return '预设方向输入未确认送达，停止并保留现场'
        self._pending_step = (button, focus)
        self._target_index = hit
        self._focus_steps += 1
        log.info('贝果预设：手柄 %s 移动卡焦点（%s → %s，第 %s 步）',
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
        if focus is None:
            return (
                f'方向步进（{button}）后焦点高亮带读不出，步进失败，'
                '绝不再按方向键或 A，停止并保留现场'
            )
        if focus == before:
            return (
                f'方向步进（{button}）后焦点仍在卡 {before}，方向键不能移动卡焦点，'
                '绝不再按，停止并保留现场'
            )
        return (
            f'方向步进（{button}）后焦点落在意外的卡 {focus}（预期 {expected}），'
            '焦点模型与实机不符，绝不再按，停止并保留现场'
        )

    def _press_apply(self) -> str | None:
        """焦点已在当前帧核实在目标卡：按 A 应用。绝不按 Y（覆盖预设）或 LS（改名）。"""
        from src.controls.gamepad import press
        if self.max_value:
            value = self._target_card[1]
            if not re.fullmatch(r'[1-9][0-9]{2,5}', value):
                return '目标预设价值不明，未应用预设'
            if int(value) > self.max_value:
                return f'预设装备总价 {value} 超过上限 {self.max_value}，未应用预设'
        if not press(self.ctx, 'a'):
            return '应用预设输入未确认送达，停止并保留现场'
        self.applied_value = self._target_card[1]
        self._applied_at = time.monotonic()
        log.info('贝果预设：焦点已核实在目标卡，按 A 应用「%s」', self.preset_name)
        return None
