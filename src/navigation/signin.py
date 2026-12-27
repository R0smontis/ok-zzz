"""每日签到 alternatives in the background: 刮刮卡 at the 报刊亭 and 卦象集录 at 阿朔.

All three sign-ins (吼吼饼铺, 刮刮卡, 卦象集录) share one reward a day. Verified live on
2026-10-12 with the day's reward already taken at the bakery: the 报刊亭 page shows the
刮刮卡 button under an X prompt, and opening it answers 「今日已经完成过一次相同类型的奖励领取」
with a focused 确认 that A accepts.
"""
from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import bump, in_rect, norm_text, ocr_rows, xbox_green_pixels, xbox_interact_ready
from src.navigation.menus import CENTER_REWARD_BUTTON, label_focused, obtained_confirm

DIALOGUE_OPTIONS = ('叫醒他', '叫醒嗷呜', '只是来看刮刮卡和报纸')
ALREADY_DONE = '按钮-同类型确认'
BAKERY_CHOICES = ('每日可领取一次', '每日可领取一份')


def _text(value) -> str:
    return norm_text(value)


def _press(op, button, counter, limit, status, *, on_sent=None):
    count = op.__dict__.get(counter, 0)
    if count >= limit:
        return op.round_fail(f'{status}未生效')
    if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, button) is False:
        return op.round_retry(f'{status}受阻，重新核验画面', wait=.25)
    op.__dict__[counter] = count + 1
    if on_sent:
        setattr(op, on_sent, True)
    return op.round_wait(status, wait=1.2)


def bakery_words(op, screen):
    return [_text(row.data) for row in ocr_rows(op, screen)]


def bakery_taken(words):
    return any('同类型奖励' in word or '同类型的奖励' in word for word in words)


def bakery_choice(words):
    return next((label for label in BAKERY_CHOICES if any(label in word for word in words)), None)


def enter_bakery(op, screen):
    """传送结束和输入恢复后均以新帧核验柜台，避免把送出交互当作已经进店。"""
    words = bakery_words(op, screen)
    if bakery_taken(words) or bakery_choice(words):
        return op.round_success('已核验饼铺领奖界面')
    if '吼吼先生' not in words:
        return op.round_retry('等待吼吼先生或盲盒界面，未操作', wait=.6)
    return interact_step(op, verify_bakery=True)


def interact_step(op, *, walk=False, verify_bakery=False):
    if getattr(op, 'gamepad_interrupted', False) is True:
        return op.round_retry('签到交互受阻，重新核验画面', wait=.25)
    if not getattr(op, '_signin_ready', False):
        if (walk and not xbox_interact_ready(op.last_screenshot)
                and op.ctx.controller.move_w(press=True, press_time=1, release=True) is False):
            return op.round_retry('签到移动受阻，等待重新定位', wait=.25)
        op._signin_ready = True
        return op.round_wait('等待签到交互提示', wait=1)
    attempts = getattr(op, '_signin_interactions', 0)
    if attempts >= 3:
        return op.round_fail('交互后仍在柜台，未进入领奖界面')
    if op.ctx.controller.interact(press=True, press_time=.15, release=True) is False:
        return op.round_retry('签到交互受阻，重新核验画面', wait=.25)
    op._signin_interactions = attempts + 1
    if verify_bakery:
        return op.round_wait('已与吼吼先生交互，等待盲盒界面', wait=2)
    return op.round_success(wait=3)


def newsstand_step(op, screen):
    """报刊亭 → the 刮刮卡 page, or report the day's reward taken elsewhere."""
    found = lambda area: op.round_by_find_area(screen, '报刊亭', area).is_success
    if found('每日可刮取一次'):
        return op.round_success('每日可刮取一次')
    if found(ALREADY_DONE):
        return _press(op, 'a', '_signin_confirms', 3, '手柄确认今日已领取同类奖励',
                      on_sent='_signin_taken')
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


def _trigram_confirm(op, screen, rows, texts):
    """首次领奖、今日已领和解卦页使用三个不同的确认位置。"""
    buttons = [r for r in rows if _text(r.data) == '确认']
    if screen is None or len(buttons) > 1:
        return False
    if '获得' in texts:
        button = obtained_confirm(op, screen)
        return (button is not None and in_rect(button.center, CENTER_REWARD_BUTTON)
                and label_focused(screen, button.center))
    if len(buttons) != 1 or not hasattr(buttons[0], 'center'):
        return False
    center = buttons[0].center
    if bakery_taken(texts):
        return (in_rect(center, Rect(915, 596, 1040, 657)) and label_focused(screen, center)
                and any('同类型' in _text(r.data) and in_rect(r.center, Rect(710, 466, 1210, 567))
                        for r in rows))
    if not in_rect(center, Rect(1080, 927, 1220, 995)):
        return False
    # 解卦页是黑底 A 确认，右侧另有分享，不能按黄底弹窗处理。
    green = xbox_green_pixels(screen, 1011, 963)
    return (green is not None and 95 <= green <= 260
            and any(_text(r.data) == '解卦' and in_rect(r.center, Rect(715, 927, 878, 995)) for r in rows)
            and any(_text(r.data) == '分享' and in_rect(r.center, Rect(1740, 917, 1919, 995)) for r in rows))


def trigrams_step(op, screen):
    """阿朔: A 占卜 on the 卦象集录 page; A accepts the 确认 that follows (reward or already taken)."""
    rows = ocr_rows(op, screen,Rect(0, 400, 1920, 1080))
    texts = [_text(r.data) for r in rows]
    if '确认' in texts or '获得' in texts or bakery_taken(texts) or '解卦' in texts:
        if not _trigram_confirm(op, screen, rows, texts):
            return op.round_retry('等待核验卦象结果和确认按钮', wait=.6)
        return _press(op, 'a', '_trigram_confirms', 3, '手柄确认卦象结果', on_sent='claim_reward')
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
        if count or getattr(op, '_scratch_strokes', 0):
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
    directions = ('up', 'right', 'down', 'left') if count == 0 else ('left', 'right', 'up', 'down')
    for i in range(getattr(op, '_scratch_strokes', 0), 12):
        if getattr(op, 'gamepad_interrupted', False) is True or pad(op.ctx, 'rs_' + directions[i % 4], .2) is False:
            return op.round_retry('刮卡受阻，重新核验卡面', wait=.25)
        op._scratch_strokes = i + 1
    op._scratch_rounds = count + 1
    op._scratch_strokes = 0
    return op.round_wait('手柄右摇杆刮刮卡', wait=1.5)
