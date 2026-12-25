"""每日签到 alternatives in the background: 刮刮卡 at the 报刊亭 and 卦象集录 at 阿朔.

All three sign-ins (吼吼饼铺, 刮刮卡, 卦象集录) share one reward a day. Verified live on
2026-10-12 with the day's reward already taken at the bakery: the 报刊亭 page shows the
刮刮卡 button under an X prompt, and opening it answers 「今日已经完成过一次相同类型的奖励领取」
with a focused 确认 that A accepts.
"""
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import bump, in_rect, norm_text, ocr_rows
from src.navigation.menus import CENTER_REWARD_BUTTON, label_focused, obtained_confirm

DIALOGUE_OPTIONS = ('叫醒他', '叫醒嗷呜', '只是来看刮刮卡和报纸')
ALREADY_DONE = '按钮-同类型确认'


def _text(value) -> str:
    return norm_text(value)


def _press(op, button, counter, limit, status):
    count = op.__dict__.get(counter, 0)
    if count >= limit:
        return op.round_fail(f'{status}未生效')
    op.__dict__[counter] = count + 1
    pad(op.ctx, button)
    return op.round_wait(status, wait=1.2)


def newsstand_step(op, screen):
    """报刊亭 → the 刮刮卡 page, or report the day's reward taken elsewhere."""
    found = lambda area: op.round_by_find_area(screen, '报刊亭', area).is_success
    if found('每日可刮取一次'):
        return op.round_success('每日可刮取一次')
    if found(ALREADY_DONE):
        op._signin_taken = True
        return _press(op, 'a', '_signin_confirms', 3, '手柄确认今日已领取同类奖励')
    if found('刮刮卡'):
        if getattr(op, '_signin_taken', False):
            return op.round_success(ALREADY_DONE)
        return _press(op, 'x', '_scratch_opens', 3, '手柄打开刮刮卡')
    options = [r for r in ocr_rows(op, screen,op.ctx.screen_loader.get_area('报刊亭', '对话选项').rect)
               if _text(r.data) in DIALOGUE_OPTIONS]
    if options or found('嗷呜被你叫醒了') or found('嗷呜标题'):
        # Every 嗷呜 dialogue choice leads to the newsstand, so the focused one is fine.
        return _press(op, 'a', '_scratch_dialogue', 6, '手柄继续嗷呜对话')
    return op.round_retry('未识别报刊亭画面，未操作', wait=1)


def trigrams_step(op, screen):
    """阿朔: A 占卜 on the 卦象集录 page; A accepts the 确认 that follows (reward or already taken)."""
    rows = ocr_rows(op, screen,Rect(0, 400, 1920, 1080))
    texts = [_text(r.data) for r in rows]
    if '确认' in texts:
        op.claim_reward = True
        return _press(op, 'a', '_trigram_confirms', 3, '手柄确认卦象结果')
    if any('拨动右摇杆以获取卦象' in t.replace('桿', '杆') for t in texts):
        # 手柄实机静置约 10 秒后进度自动填满，不能在 0% 时耗尽画面识别重试。
        if bump(op, '_trigram_progress', 20):
            return op.round_fail('等待卦象进度超时')
        return op.round_wait('等待卦象进度', wait=1)
    if any('滑动屏幕以获取卦象' in t for t in texts):
        return _trigram_swipe(op)
    # issue #1：旧代码还要求同帧读到「占卜」，少一个词就永远「未识别卦象集录画面」。前台路径
    # 看到标题就点，这里按同一门槛处理。
    if any('卦象集录' in t or '卦象集錄' in t for t in texts):
        if getattr(op, 'claim_reward', False):
            return op.round_success('卦象集录')
        return _press(op, 'a', '_trigram_divines', 3, '手柄占卜')
    return op.round_retry('未识别卦象集录画面，未操作', wait=1)


def _trigram_swipe(op):
    """按「滑动屏幕以获取卦象」的提示做两次全屏拖动，次数有界，不做无限等待。"""
    count = op.__dict__.get('_trigram_swipes', 0) + 1
    op.__dict__['_trigram_swipes'] = count
    if count > 6:
        return op.round_fail('卦象集录滑动后仍未出现卦象，未操作')
    width = getattr(op.ctx.controller, 'standard_width', 1920)
    height = getattr(op.ctx.controller, 'standard_height', 1080)
    start = Point(width - 100, 100)
    end = Point(100, height - 100)
    op.ctx.controller.drag_to(start=start, end=end, duration=1)
    op.ctx.controller.drag_to(start=end, end=start, duration=1)
    return op.round_wait('等待卦象出现', wait=1)


def scratch_step(op, screen):
    """The 刮刮卡 page prints 「R 刮一刮」: right-stick strokes scrape the coating (live 2026-10-13).

    A circular pass may leave the centre covered. Completion shows either the reward popup
    or the cleared card with 「B 返回」 in the centre.
    """
    card = op.round_by_find_area(screen, '报刊亭', '每日可刮取一次').is_success
    count = op.__dict__.get('_scratch_rounds', 0)
    if not card:
        if count:
            # 首次领奖会遮住卡面，交给下一节点「返回大世界」在新帧上核验焦点并关闭。
            confirm = obtained_confirm(op, screen)
            if (confirm is not None and in_rect(confirm.center, CENTER_REWARD_BUTTON)
                    and label_focused(screen, confirm.center)):
                return op.round_success('已核验刮刮卡奖励')
        return op.round_retry('等待刮刮卡画面，未操作', wait=1)
    prompts = ocr_rows(op, screen, Rect(760, 700, 1160, 780))
    if not any('刮一刮' in _text(row.data) for row in prompts):
        if any('返回' in _text(row.data) and 920 <= row.center.x <= 1020 for row in prompts):
            return op.round_success('刮刮卡已刮开')
        return op.round_retry('等待刮刮卡提示，未操作', wait=1)
    if count >= 4:
        return op.round_fail('手柄刮刮卡未生效')
    op._scratch_rounds = count + 1
    directions = ('up', 'right', 'down', 'left') if count == 0 else ('left', 'right', 'up', 'down')
    for _ in range(3):
        for direction in directions:
            pad(op.ctx, 'rs_' + direction, .2)
    return op.round_wait('手柄右摇杆刮刮卡', wait=1.5)
