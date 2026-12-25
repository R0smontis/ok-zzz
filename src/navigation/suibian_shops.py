"""随便观邻里商店。每次消费都要核对当前选项、单价和总额。"""
import re

from onedragon.base.geometry.rectangle import Rect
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
    pad(op.ctx, 'b')
    return op.round_wait('等待返回随便观', wait=1.2)


def shop_step(op, screen):
    if not getattr(op, 'shop_opened', False):
        return open_neighbourhood(op, screen, ocr_rows(op, screen), op.shop)
    if getattr(op, 'shop_result', None):
        if is_entry(ocr_rows(op, screen)):
            return op.round_success(op.shop_result)
        return op.round_retry('等待返回随便观', wait=.6)
    if getattr(op, 'pending', None):
        return _purchase_result(op, screen)
    if op.shop == '好物铺':
        return _goods(op, screen)
    return _boo_box(op, screen)


def _purchase_result(op, screen):
    button = obtained_confirm(op, screen)
    if button and label_focused(screen, button.center):
        labels = _labels(op, screen, Rect(680, 575, 1240, 665))
        if not any(op.pending in word for word in labels):
            return op.round_retry('未核验获得物品', wait=.6)
        pad(op.ctx, 'a')
        op.pending = None
        op.bought += 1
        return op.round_wait('已确认获得', wait=1)
    if op.shop == '邦巢':
        if '跳过' in _labels(op, screen, Rect(1610, 90, 1900, 188)):
            return op.round_wait('等待邦巢聘用动画', wait=1)
        rows = ocr_rows(op, screen, Rect(650, 420, 1280, 740))
        words = [norm_text(r.data).replace('佈', '布') for r in rows]
        if ('是否确认聘用当前邦布？' in words and '将消耗云纹徽聘用当前已选择的邦布' in words
                and '取消' in words and not op.hire_confirmed
                and any(r.data == '确认' and label_focused(screen, r.center) for r in rows)):
            op.hire_confirmed = True
            pad(op.ctx, 'a')
            return op.round_wait('等待聘用结果', wait=2)
    return op.round_retry('等待获得弹窗，不重复购买', wait=1)


def _goods(op, screen):
    if getattr(op, 'quote', False) and not op.bought:
        return _exchange(op, screen)
    labels = _labels(op, screen, Rect(35, 590, 490, 990))
    if '经营购置' not in labels or '邦布能源插件' not in labels:
        return op.round_retry('未找到经营购置的邦布能源插件', wait=.6)
    if op.bought:
        return _leave(op, '已兑换邦布能源插件')
    price = _labels(op, screen, Rect(98, 880, 275, 980))
    if '已售罄' in price:
        return _leave(op, '邦布能源插件已售罄')
    if '500' not in price or not _outlined(screen, 185, 845, 88):
        return op.round_retry('未核验插件单价或焦点', wait=.6)
    pad(op.ctx, 'a')
    op.quote = True
    return op.round_wait('查看兑换数量', wait=.8)


def _exchange(op, screen):
    labels = _labels(op, screen, Rect(555, 264, 1360, 821))
    if not {'兑换确认', '邦布能源插件×1', '确认'} <= set(labels):
        return op.round_retry('未核验插件兑换弹窗', wait=.6)
    number = re.findall(r'^兑换数量×(\d+)$', '\n'.join(labels), re.M)
    price = re.findall(r'^(\d+)/(\d+)$', '\n'.join(labels), re.M)
    stock = re.findall(r'^日剩余×(\d+)$', '\n'.join(labels), re.M)
    if len(number) != 1 or len(price) != 1 or len(stock) != 1:
        return op.round_retry('未核验兑换数量或总价', wait=.6)
    amount = int(number[0])
    balance, cost = map(int, price[0])
    maximum = min(int(stock[0]), balance // 500)
    if not 1 <= amount <= maximum <= 300 or cost != amount * 500:
        return op.round_fail('兑换数量、价格或余额异常，停止购买')
    # 与原流程一致，购买可兑换的最大数量。手柄在 1 时向左会跳到上限。
    if not getattr(op, 'adjusted', False) and maximum > 1:
        if amount != 1:
            return op.round_fail('兑换初始数量异常')
        pad(op.ctx, 'dpad_left')
        op.adjusted = True
        return op.round_wait('核对最大兑换数量', wait=.6)
    if amount != maximum:
        return op.round_retry('等待最大兑换数量生效', wait=.5)
    op.pending = '邦布能源插件'
    if not pad(op.ctx, 'a'):
        return op.round_fail('兑换确认未送达')
    return op.round_wait(f'兑换邦布能源插件×{amount}', wait=1)


def _boo_box(op, screen):
    footer = ocr_rows(op, screen, Rect(1140, 809, 1790, 955))
    words = [norm_text(r.data) for r in footer]
    if '聘用' not in words or 'OFF' not in _labels(op, screen, Rect(1540, 123, 1820, 191)):
        return op.round_retry('等待邦巢单选界面', wait=.6)
    limits = {'游历': op.config.boo_box_adventure_price, '制造': op.config.boo_box_craft_price,
              '售卖': op.config.boo_box_sell_price}
    if all(value == 'NONE' for value in limits.values()):
        return _leave(op, '未选择聘用类型')
    remaining = re.search(r'刷新(\d+)/20', ''.join(words))
    if not remaining and not any('次数用尽' in word for word in words):
        return op.round_retry('未核验邦巢刷新次数', wait=.6)
    left = int(remaining[1]) if remaining else 0
    if getattr(op, 'last_left', None) is not None and left != op.last_left - 1:
        return op.round_retry('等待刷新次数减少', wait=.6)
    op.last_left = None
    prices = []
    for top, bottom in ((438, 480), (703, 749)):
        row = sorted(ocr_rows(op, screen, Rect(1140, top, 1800, bottom)), key=lambda r: r.center.x)
        if len(row) != 3 or not all(str(r.data).isdecimal() and abs(r.center.x-x) < 40
                                    for r, x in zip(row, (1264, 1482, 1699))):
            return op.round_retry('未核验六张邦布卡片价格', wait=.6)
        prices.extend(int(r.data) for r in row)
    candidates = [i for i, value in enumerate(prices) if value in S_PRICES and i not in op.skipped]
    balance = [int(t) for t in _labels(op, screen, Rect(1560, 5, 1780, 83)) if t.isdecimal()]
    if len(balance) != 1:
        return op.round_retry('未核验云纹徽余额', wait=.6)
    if not candidates:
        if not left:
            return _leave(op, f'刷新次数用尽，已聘用{op.bought}只')
        if balance[0] < min(int(BangbooPrice[v]) for v in limits.values() if v != 'NONE') + 200:
            return _leave(op, '云纹徽不足以刷新后聘用')
        if not any(r.data == '200' and r.center.x < 1400 for r in footer) or not 1 <= left <= 20:
            return op.round_fail('邦巢刷新价格或次数异常')
        op.skipped.clear()
        op.last_left = left
        if not pad(op.ctx, 'rb'):
            return op.round_fail('邦巢刷新未送达')
        return op.round_wait('等待邦巢刷新', wait=1.5)
    target = max(candidates, key=prices.__getitem__)
    focus = [i for i in range(6) if _outlined(screen, 1250+219*(i%3), 351+263*(i//3), 101)]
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
    op._boo_moves = 0
    title = ''.join(_labels(op, screen, Rect(630, 123, 1035, 199)))
    kinds = [name for name in limits if name in title]
    price = prices[current]
    if len(kinds) != 1 or not any(r.data == str(price) and r.center.x > 1500 for r in footer):
        return op.round_retry('未核验邦布类型或聘用价格', wait=.6)
    kind = kinds[0]
    limit = BangbooPrice[limits[kind]]
    if limit == BangbooPrice.NONE or price < int(limit):
        op.skipped.add(current)
        return op.round_wait('跳过不符合配置的邦布', wait=.3)
    if balance[0] < price:
        op.skipped.add(current)
        return op.round_wait('余额不足，跳过当前邦布', wait=.3)
    op.pending = kind
    op.hire_confirmed = False
    pad(op.ctx, 'a')
    return op.round_wait(f'聘用{kind}邦布，价格{price}', wait=1)
