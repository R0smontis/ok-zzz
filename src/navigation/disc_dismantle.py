"""驱动盘快速选择。筛选结果、已选数量和确认弹窗必须独立核对。"""
import re

from onedragon.base.geometry.rectangle import Rect
from src.controls.gamepad import press as pad
from src.navigation.common import bump, norm_text, ocr_rows
from src.navigation.menus import label_focused, obtained_confirm

ABANDON = '全选已弃置'
POSITIONS = {ABANDON: (790, 483), 'B': (790, 590), 'A及以下': (1130, 590), 'S及以下': (790, 647)}


def text(op, rect):
    return ''.join(norm_text(r.data) for r in ocr_rows(op, op.last_screenshot, rect))


def selected_count(op):
    title = text(op, Rect(135, 15, 620, 100))
    match = re.fullmatch(r'驱动盘拆解(\d{1,3})/300', title)
    if not match or '显示已装备OFF' not in text(op, Rect(1420, 12, 1790, 95)):
        return None
    count = int(match[1])
    expected = '取消选择' if count else '快速选择'
    if expected not in text(op, Rect(90, 969, 415, 1070)):
        return None
    if count and '拆解' not in text(op, Rect(1620, 865, 1830, 932)):
        return None
    return count


def inventory(op):
    title = text(op, Rect(45, 100, 600, 180))
    match = re.search(r'驱动仓库[【\[]?(\d{1,4})/\d+', title)
    return int(match[1]) if match else None


def confirm_dismantle(op):
    if not op._count:
        return op.round_fail('拆解数量未核验')
    screen = op.last_screenshot
    if obtained_confirm(op, screen) is not None:
        return op.round_success('已出现获得弹窗')
    rows = ocr_rows(op, screen, Rect(630, 445, 1290, 756))
    prompt = ''.join(norm_text(r.data) for r in rows if r.center.y < 580)
    prompt = re.sub('[，,？?]', '', prompt)
    warning = re.fullmatch(r'选中的驱动盘稀有度包含([AS])级确认要分解吗', prompt)
    if warning:
        grade = warning[1]
        if not op.config.dismantle_abandon and op.config.dismantle_level not in (f'{grade}及以下', 'S及以下'):
            return op.round_fail(f'选中项包含配置外的{grade}级驱动盘，取消拆解')
    elif prompt != '确认要分解吗':
        return op.round_retry('未核验拆解确认弹窗', wait=.5)
    buttons = [r for r in rows if norm_text(r.data) == '确认' and 1030 < r.center.x < 1220
               and 610 < r.center.y < 685 and label_focused(screen, r.center)]
    if len(buttons) != 1 or not any(norm_text(r.data) == '取消' for r in rows):
        return op.round_retry('拆解确认焦点未核验', wait=.5)
    if not pad(op.ctx, 'a'):
        return op.round_fail('拆解确认未送达')
    return op.round_success('等待拆解结果', wait=1)


def filter_state(op):
    screen = op.last_screenshot
    if screen.shape != (1080, 1920, 3):
        return None
    rows = ocr_rows(op, screen, Rect(544, 245, 1376, 910))
    labels = [norm_text(r.data).replace('棄', '弃') for r in rows]
    if not all(label in labels for label in ('快速选择', '重置', '确认', *POSITIONS)):
        return None
    line = ''.join(norm_text(r.data) for r in sorted(rows, key=lambda r: r.center.x)
                   if 692 <= r.center.y <= 730)
    match = re.fullmatch(r'符合以上条件的驱动盘数量[：:]?(\d+)', line)
    if not match:
        return None
    focus, chosen = [], set()
    for name, (x, y) in POSITIONS.items():
        if not any(label == name and abs(r.center.x - x) < 80
                   and abs(r.center.y - y) < 20 for label, r in zip(labels, rows)):
            return None
        box = screen[y-29:y+30, x-170:x+170]
        if ((box[:, :, 0] > 80) & (box[:, :, 1] > 80) & (box[:, :, 2] < 60)).mean() > .08:
            focus.append(name)
        inner = box[15:-15, 25:-25]
        if ((inner[:, :, 0] < 55) & (inner[:, :, 1] > 90) & (inner[:, :, 2] > 170)).mean() > .65:
            chosen.add(name)
        elif (inner.max(axis=2) < 75).mean() < .65:
            return None
    if len(focus) == 1:
        return focus[0], chosen, int(match[1])
    return None


def choose(op, abandon=False):
    state = filter_state(op)
    if state is None:
        return op.round_retry('未核验快速选择选项', wait=.4)
    focus, chosen, _ = state
    level = op.config.dismantle_level
    if level not in POSITIONS or level == ABANDON:
        return op.round_fail('未知拆解等级')
    target = {level}
    if abandon and op.config.dismantle_abandon:
        target.add(ABANDON)
    if chosen == target:
        return op.round_success('已核验拆解筛选')
    if bump(op, '_filter_steps', 10):
        return op.round_fail('快速选择未生效')
    if chosen - target:
        if abandon or bump(op, '_filter_reset', 1):
            return op.round_fail('驱动盘筛选不符')
        button = 'y'
    elif abandon and level not in chosen:
        return op.round_fail('拆解等级未选中')
    elif focus == (ABANDON if abandon else level):
        button = 'a'
    elif abandon:
        button = 'dpad_up'
    elif focus == ABANDON:
        button = 'dpad_down'
    elif focus == 'B':
        button = 'dpad_right' if level == 'A及以下' else 'dpad_down'
    else:
        button = 'dpad_left' if focus == 'A及以下' else 'dpad_up'
    pad(op.ctx, button)
    return op.round_wait('等待快速选择更新', wait=.5)
