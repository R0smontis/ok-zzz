"""随便观邻里商店。每次消费都要核对当前选项、单价和总额。"""
import re

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.utils.log_utils import log
from src.controls.gamepad import press as pad
from src.navigation.common import bump, focus_mask, norm_text, ocr_rows
from src.navigation.menus import label_focused, obtained_confirm
from src.navigation.suibian import is_entry, open_neighbourhood
from zzz_od.application.suibian_temple.suibian_temple_config import BangbooPrice

S_PRICES = {int(value) for value in BangbooPrice if value != BangbooPrice.NONE}


def _labels(op, screen, rect):
    return [norm_text(row.data).replace('兌', '兑').replace('換', '换').replace('佈', '布')
            for row in ocr_rows(op, screen, rect)]


def _outlined(screen, x, y, width):
    return all(focus_mask(screen[y-78:y+78, edge-6:edge+6]).mean() > .13
               for edge in (x-width, x+width))


def _leave(op, result):
    op.shop_result = result
    if not getattr(op.ctx.controller, 'background_mode', False):
        return op.round_success(result)
    if not pad(op.ctx, 'b'):
        return op.round_fail('离开商店未送达')
    return op.round_wait('等待返回随便观', wait=1.2)


def _known_shop_page(shop, rows):
    labels = {norm_text(r.data) for r in rows}
    if len(labels.intersection(('饮茶仙', '好物铺', '德丰大押', '邦巢'))) >= 2:
        return True
    if shop == '好物铺':
        return {'经营购置', '邦布能源插件'} <= labels
    if shop == '邦巢':
        return {'聘用', 'OFF'} <= labels
    if shop == '德丰大押':
        return any(re.fullmatch(r'德丰珍宝|(百通宝|云纹徽)[-－·]?周期', word) for word in labels)
    return False


def shop_step(op, screen):
    previous = op.__dict__.pop('_shop_quote', None)
    if not getattr(op, 'shop_opened', False):
        return open_neighbourhood(op, screen, ocr_rows(op, screen), op.shop)
    if getattr(op, 'shop_result', None):
        rows = ocr_rows(op, screen)
        if is_entry(rows):
            return op.round_success(op.shop_result)
        if _known_shop_page(op.shop, rows):
            if bump(op, '_shop_backs', 3) or not pad(op.ctx, 'b'):
                return op.round_fail('返回随便观未生效')
            return op.round_wait('离开商店，等待返回随便观', wait=1.2)
        return op.round_retry('等待返回随便观', wait=.6)
    if getattr(op, 'pending', None):
        return _purchase_result(op, screen)
    if op.bought:
        return _verify_balance(op, screen)
    phase = (getattr(op, '_goods_moves', 0), getattr(op, '_refresh_count', 0), len(op.skipped),
             getattr(op, '_pawn_offer', None))
    if getattr(op, '_shop_phase', None) != phase:
        op._shop_phase = phase
        op._shop_reads = 0
    if bump(op, '_shop_reads', 14):
        return _leave(op, f'{op.shop}选择或读数未稳定，已取消')
    if op.shop == '好物铺':
        return _goods(op, screen, previous)
    if op.shop == '邦巢':
        return _boo_box(op, screen, previous)
    if op.shop == '德丰大押':
        from src.navigation.suibian_pawnshop import pawn_step
        return pawn_step(op, screen, previous, _leave)
    return op.round_fail('未识别邻里商店')


def _verify_balance(op, screen):
    expected = getattr(op, '_expected_charge', None)
    if not expected:
        return _leave(op, f'{op.shop}已完成本轮购买')
    currency, before, charge = expected
    x = 1420 if currency == '百通宝' else 1645
    values = [int(s) for s in _labels(op, screen, Rect(x - 83, 10, x + 83, 88)) if s.isdecimal()]
    # 结算后顶栏金额有滚动动画，须等待两帧均达到预期差额。
    previous = op.__dict__.pop('_balance_after', None)
    if values == [before - charge]:
        if previous == values[0]:
            result = f'{op.shop}已领取，{currency} {before} → {previous}，实际消耗 {charge}'
            log.info('随便观：%s', result)
            return _leave(op, result)
        op._balance_after = values[0]
    if bump(op, '_balance_checks', 5):
        log.warning('随便观：%s已领取，%s预计扣除 %d，原余额 %d，现读数 %s', op.shop, currency, charge, before, values)
        return _leave(op, f'{op.shop}已领取，{currency}余额变化未核验')
    return op.round_wait('核对购买后的余额', wait=.6)


def _purchase_result(op, screen):
    gamepad = getattr(op.ctx.controller, 'background_mode', False)
    if bump(op, '_receipt_checks', 18):
        return op.round_fail('等待购买结果超时，未重复购买')
    button = obtained_confirm(op, screen)
    if button and (not gamepad or label_focused(screen, button.center)):
        labels = _labels(op, screen, Rect(680, 575, 1240, 665))
        if not any(op.pending in word for word in labels):
            return op.round_retry('未核验获得物品', wait=.6)
        if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(button.center)) is False:
            return op.round_fail('领取确认未送达')
        op.pending = None
        op.bought += 1
        return op.round_wait('已确认获得', wait=1)
    if op.shop == '邦巢':
        if '跳过' in _labels(op, screen, Rect(1610, 90, 1900, 188)):
            return op.round_wait('等待邦巢聘用动画', wait=1)
        rows = ocr_rows(op, screen, Rect(650, 420, 1280, 740))
        words = [norm_text(r.data).replace('佈', '布') for r in rows]
        if any('无法聘用' in word for word in words):
            return _leave(op, '无法聘用，保留现有邦布')
        confirms = [r for r in rows if norm_text(r.data) == '确认']
        if ('是否确认聘用当前邦布？' in words and '将消耗云纹徽聘用当前已选择的邦布' in words
                and '取消' in words and not op.hire_confirmed
                and len(confirms) == 1 and (not gamepad or label_focused(screen, confirms[0].center))):
            if dry_run.checkpoint(op, '随便观-聘用邦布'):
                return op.round_fail('调试演练停止')
            op.hire_confirmed = True
            if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(confirms[0].center)) is False:
                return op.round_fail('聘用确认未送达')
            return op.round_wait('等待聘用结果', wait=2)
    return op.round_retry('等待获得弹窗，不重复购买', wait=1)


def _goods(op, screen, previous):
    if getattr(op.config, 'good_goods_quantity_limit', 1) <= 0:
        return _leave(op, '好物铺兑换上限为零')
    if getattr(op, 'quote', False):
        return _exchange(op, screen, previous)
    labels = _labels(op, screen, Rect(35, 590, 490, 990))
    if '经营购置' not in labels or '邦布能源插件' not in labels:
        return op.round_retry('未找到经营购置的邦布能源插件', wait=.6)
    price = _labels(op, screen, Rect(98, 880, 275, 980))
    if '已售罄' in price:
        return _leave(op, '邦布能源插件已售罄')
    gamepad = getattr(op.ctx.controller, 'background_mode', False)
    if '500' not in price or (gamepad and not _outlined(screen, 185, 845, 88)):
        return op.round_retry('未核验插件单价或焦点', wait=.6)
    if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(Point(185, 845))) is False:
        return op.round_fail('打开插件兑换未送达')
    op.quote = True
    return op.round_wait('查看兑换数量', wait=.8)


def _exchange(op, screen, previous):
    rows = ocr_rows(op, screen, Rect(555, 264, 1360, 821))
    labels = [norm_text(row.data).replace('兌', '兑').replace('換', '换') for row in rows]
    if (any(labels.count(word) != 1 for word in ('兑换确认', '邦布能源插件×1', '确认'))
            or any('菲林' in word or '永久限购' in word or '余额不足' in word for word in labels)
            or sum(bool(re.search(r'×\d+$', word)) for word in labels) != 3):
        return op.round_retry('未核验插件兑换弹窗', wait=.6)
    number = re.findall(r'^兑换数量×(\d+)$', '\n'.join(labels), re.M)
    price = re.findall(r'^(\d+)/(\d+)$', '\n'.join(labels), re.M)
    stock = re.findall(r'^日剩余×(\d+)$', '\n'.join(labels), re.M)
    if len(number) != 1 or len(price) != 1 or len(stock) != 1:
        return op.round_retry('未核验兑换数量或总价', wait=.6)
    amount = int(number[0])
    balance, cost = map(int, price[0])
    maximum = min(int(stock[0]), balance // 500)
    if not 1 <= amount <= maximum <= 300 or cost != amount * 500 or int(stock[0]) > 300:
        return op.round_fail('兑换数量、价格或余额异常，停止购买')
    maxima = [int(norm_text(r.data)) for r in rows
              if 1130 < r.center.x < 1210 and 645 < r.center.y < 700 and norm_text(r.data).isdecimal()]
    if maxima and maxima != [maximum]:
        return op.round_fail('兑换滑条上限与余额或库存不符')
    target = min(maximum, getattr(op.config, 'good_goods_quantity_limit', 1))
    initial = op.__dict__.setdefault('_exchange_initial', (balance, stock[0], target))
    if initial != (balance, stock[0], target) or (not getattr(op, 'adjusted', False) and amount != 1):
        return op.round_fail('兑换初始数量、余额或库存异常')
    quote = (amount, balance, cost, stock[0], target)
    if previous != quote:
        op._shop_quote = quote
        return op.round_wait(f'核对邦布能源插件 × {amount}，合计 {cost}', wait=.5)
    gamepad = getattr(op.ctx.controller, 'background_mode', False)
    if amount != target:
        if getattr(op, 'adjusted', False) and amount == getattr(op, '_exchange_before', 1):
            if bump(op, '_goods_stale', 3):
                return _leave(op, '兑换数量未更新，取消本次兑换')
            op._shop_quote = quote
            return op.round_retry('等待兑换数量更新', wait=.6)
        op._goods_stale = 0
        if bump(op, '_goods_moves', 20):
            return _leave(op, '未能调到指定兑换数量')
        if gamepad:
            right, left = (target - amount) % maximum, (amount - target) % maximum
            direction = 'dpad_right' if right < left else 'dpad_left'
            gap = min(right, left)
            duration = .12 if gap < 6 else min(1.5, .3 + gap * .025)
            delivered = pad(op.ctx, direction, duration)
        else:
            if abs(target - amount) <= 3:
                x = 1232 if amount < target else 686
            else:
                x = round(797 + 326 * (target - 1) / (maximum - 1))
            delivered = op.ctx.controller.click(Point(x, 672))
        if delivered is False:
            return op.round_fail('兑换数量调节未送达')
        op.adjusted = True
        op._exchange_before = amount
        return op.round_wait(f'调节兑换数量至 {target}', wait=.6)
    buttons = [r for r in rows if norm_text(r.data) == '确认']
    if len(buttons) != 1 or not (990 < buttons[0].center.x < 1260 and 718 < buttons[0].center.y < 810):
        return op.round_retry('未核验兑换确认按钮', wait=.5)
    if gamepad and not exchange_button_focused(screen, buttons[0].center):
        return op.round_retry('未核验兑换确认按键', wait=.5)
    if dry_run.checkpoint(op, '随便观-兑换好物'):
        return op.round_fail('调试演练停止')
    op.pending = '邦布能源插件'
    op._expected_charge = '云纹徽', balance, cost
    if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(buttons[0].center)) is False:
        return op.round_fail('兑换确认未送达')
    return op.round_wait(f'兑换邦布能源插件×{amount}', wait=1)


def exchange_button_focused(screen, center):
    if label_focused(screen, center):
        return True
    # 好物铺确认键为黑底绿色 A，不会显示黄色焦点。
    icon = screen[748:779, 1003:1035]
    green = (icon[:, :, 0] < 70) & (icon[:, :, 1] > 125) & (icon[:, :, 2] < 150)
    return green.sum() > 65 and (icon.max(axis=2) < 75).sum() > 500


def _boo_prices(rows):
    """选中下排时卡片列表整体上移约 40 像素。货币图标偶尔被读成额外的 0。"""
    cards = []
    for top, bottom in ((402, 472), (671, 744)):
        row = sorted((r for r in rows if top <= r.center.y < bottom and norm_text(r.data).isdecimal()
                      and 500 <= int(norm_text(r.data)) <= 40000), key=lambda r: r.center.x)
        if len(row) != 3 or any(abs(r.center.x - x) > 33 for r, x in zip(row, (1258, 1475, 1692))):
            return None
        if max(r.center.y for r in row) - min(r.center.y for r in row) > 9:
            return None
        cards.extend(row)
    if not 253 < cards[3].center.y - cards[0].center.y < 276:
        return None
    return cards


def _boo_box(op, screen, previous):
    gamepad = getattr(op.ctx.controller, 'background_mode', False)
    footer = ocr_rows(op, screen, Rect(1140, 809, 1790, 1030))
    words = [norm_text(r.data) for r in footer]
    if '聘用' not in words or 'OFF' not in _labels(op, screen, Rect(1540, 123, 1820, 191)):
        return op.round_retry('等待邦巢单选界面', wait=.6)
    limits = {'游历': op.config.boo_box_adventure_price, '制造': op.config.boo_box_craft_price,
              '售卖': op.config.boo_box_sell_price}
    if any(v not in BangbooPrice.__members__ for v in limits.values()):
        return _leave(op, '聘用价格设置未核验')
    if all(value == 'NONE' for value in limits.values()):
        return _leave(op, '未选择聘用类型')
    refresh = [r for r in footer if re.fullmatch(r'刷新\d+/20', norm_text(r.data))]
    if len(refresh) != 1 and not any('次数用尽' in word for word in words):
        return op.round_retry('未核验邦巢刷新次数', wait=.6)
    left = int(norm_text(refresh[0].data)[2:-3]) if len(refresh) == 1 else 0
    balance = [int(t) for t in _labels(op, screen, Rect(1560, 5, 1780, 83)) if t.isdecimal()]
    if len(balance) != 1 or left > 20:
        return op.round_retry('未核验云纹徽余额或刷新次数', wait=.6)
    balance = balance[0]
    if getattr(op, '_after_refresh', None):
        if op._after_refresh != (left, balance):
            if bump(op, '_refresh_checks', 4):
                return _leave(op, '刷新次数或扣款未核验，结束本轮')
            return op.round_wait('核对邦巢刷新次数和云纹徽余额', wait=.6)
        op._after_refresh = None
        op._refresh_checks = 0
    cards = _boo_prices(ocr_rows(op, screen, Rect(1140, 390, 1800, 765)))
    if cards is None:
        return op.round_retry('未核验六张邦布卡片价格', wait=.6)
    prices = tuple(int(norm_text(r.data)) for r in cards)
    candidates = [i for i, value in enumerate(prices) if value in S_PRICES and i not in op.skipped]
    if not candidates:
        limit = getattr(op.config, 'boo_box_refresh_limit', 0)
        if not left or getattr(op, '_refresh_count', 0) >= limit:
            return _leave(op, '本页无符合条件的邦布，已结束聘用')
        if any(price not in S_PRICES and price not in (1500, 2000) for price in prices):
            return _leave(op, '出现未核验的卡片价格，保留现有邦布')
        if balance < min(int(BangbooPrice[v]) for v in limits.values() if v != 'NONE') + 200:
            return _leave(op, '云纹徽不足以刷新后聘用')
        costs = [int(norm_text(r.data)) for r in footer if r.center.x < 1430
                 and norm_text(r.data).isdecimal() and int(norm_text(r.data)) > 0]
        if costs != [200] or not 1 <= left <= 20:
            return _leave(op, '邦巢刷新价格或次数异常')
        quote = ('刷新', prices, left, balance)
        if previous != quote:
            op._shop_quote = quote
            return op.round_wait('复核邦巢刷新消耗 200 云纹徽', wait=.5)
        if dry_run.checkpoint(op, '随便观-刷新邦巢'):
            return op.round_fail('调试演练停止')
        op.skipped.clear()
        op._after_refresh = left - 1, balance - 200
        op._refresh_count = getattr(op, '_refresh_count', 0) + 1
        if (pad(op.ctx, 'rb') if gamepad else op.ctx.controller.click(refresh[0].center)) is False:
            return op.round_fail('邦巢刷新未送达')
        return op.round_wait('等待邦巢刷新', wait=1.5)
    target = max(candidates, key=prices.__getitem__)
    if gamepad:
        focus = [i for i, r in enumerate(cards)
                 if any(_outlined(screen, r.center.x + dx, r.center.y - 107, 101) for dx in (0, -10, -16))]
        if len(focus) != 1:
            return op.round_retry('未核验唯一邦布焦点', wait=.6)
        current = focus[0]
        if current != target:
            if bump(op, '_boo_moves', 6):
                return op.round_fail('手柄选择邦布未生效')
            if current // 3 != target // 3:
                pad(op.ctx, 'dpad_up' if target < current else 'dpad_down')
            else:
                pad(op.ctx, 'dpad_left' if target < current else 'dpad_right')
            return op.round_wait('选择目标邦布', wait=.5)
    elif getattr(op, '_boo_target', None) != (target, prices, left):
        pos = cards[target].center
        if op.ctx.controller.click(Point(pos.x, pos.y - 105)) is False:
            return op.round_fail('选择邦布未送达')
        op._boo_target = target, prices, left
        return op.round_wait('选择目标邦布', wait=.6)
    op._boo_moves = 0
    title = ''.join(_labels(op, screen, Rect(630, 123, 1035, 199)))
    kinds = [name for name in limits if name in title]
    price = prices[target]
    hire = [r for r in footer if norm_text(r.data) == '聘用']
    totals = [int(norm_text(r.data)) for r in footer if r.center.x > 1500 and norm_text(r.data).isdecimal()]
    if len(kinds) != 1 or totals != [price] or len(hire) != 1:
        return op.round_retry('未核验邦布类型或聘用价格', wait=.6)
    kind = kinds[0]
    limit = BangbooPrice[limits[kind]]
    if limit == BangbooPrice.NONE or price < int(limit) or balance < price:
        op.skipped.add(target)
        return op.round_wait('跳过不符合配置或余额不足的邦布', wait=.3)
    quote = ('聘用', title, prices, target, balance, left)
    if previous != quote:
        op._shop_quote = quote
        return op.round_wait(f'复核聘用{kind}邦布，价格{price}', wait=.5)
    if dry_run.checkpoint(op, '随便观-聘用邦布'):
        return op.round_fail('调试演练停止')
    op.pending = kind
    op._expected_charge = '云纹徽', balance, price
    op.hire_confirmed = False
    if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(hire[0].center)) is False:
        return op.round_fail('聘用按键未送达')
    return op.round_wait(f'聘用{kind}邦布，价格{price}', wait=1)
