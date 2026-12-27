"""德丰大押周期页。独立于常驻的德丰珍宝，每轮只兑换一份。"""
import json
import re
from dataclasses import dataclass

from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from src.controls.gamepad import press as pad
from src.navigation.common import bump, focus_mask, in_rect, lit, norm_text, ocr_rows
from src.navigation.suibian_shops import exchange_button_focused
from zzz_od.application.suibian_temple.suibian_temple_config import PawnshopCrestGoods, PawnshopOmnicoinGoods


@dataclass(frozen=True)
class PawnOffer:
    currency: str
    name: str
    pack: int
    price: int
    balance: int
    remaining: int | None


def _priorities(value, goods):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return [goods[key].value for key in value if isinstance(key, str) and key in goods.__members__]


def _enabled_pages(cfg):
    pages = {}
    if cfg.pawnshop_omnicoin_enabled is True:
        pages['百通宝'] = _priorities(cfg.pawnshop_omnicoin_priority, PawnshopOmnicoinGoods)
    if cfg.pawnshop_crest_enabled is True:
        pages['云纹徽'] = _priorities(cfg.pawnshop_crest_priority, PawnshopCrestGoods)
    return {k: v for k, v in pages.items() if v}


def _read(rows, rect, pattern):
    words = [norm_text(r.data) for r in rows if in_rect(r.center, rect)]
    return re.fullmatch(pattern, words[0]) if len(words) == 1 else None


def _read_card(rows, label, currency, allow_unlimited):
    x, y = label.center.x, label.center.y
    pack = _read(rows, Rect(x - 100, y + 146, x + 100, y + 191), r'[xX×](\d+)')
    quota = _read(rows, Rect(x - 112, y + 192, x + 112, y + 246), r'(?:(?:本期|周期)?限购[xX×](\d+)|不限购)')
    price = _read(rows, Rect(x - 110, y + 251, x + 110, y + 310), r'(\d+)')
    balance_x = 1420 if currency == '百通宝' else 1645
    balance = _read(rows, Rect(balance_x - 82, 15, balance_x + 82, 85), r'(\d+)')
    name = norm_text(label.data)
    if not (pack and quota and price and balance) or not 0 < int(price[1]) <= int(balance[1]):
        return None
    remaining = int(quota[1]) if quota[1] else None
    if not int(pack[1]) or remaining == 0:
        return None
    if remaining is None and not (allow_unlimited is True and currency == '云纹徽' and name == '丁尼'):
        return None
    return PawnOffer(currency, name, int(pack[1]), int(price[1]), int(balance[1]), remaining)


def _tab_highlight(screen, tab):
    x, y = tab.center.x, tab.center.y
    part = screen[y - 17:y + 21, x - 103:x + 103]
    return bool(part.size) and ((part[:, :, 0] > 175) & (part[:, :, 1] > 120)
                                & (part[:, :, 2] < 150)).mean() > .45


def _focused_card(screen):
    mask = focus_mask(screen)
    cards = [(x, y) for x in (1186, 1434, 1682) for y in (258, 605)
             if all(lit(mask, edge - 6, edge + 6, y + 40, y + 250, .18)
                    for edge in (x - 115, x + 115))]
    return cards[0] if len(cards) == 1 else None


def _confirm_button(rows, offer):
    dialog = [r for r in rows if in_rect(r.center, Rect(550, 255, 1365, 825))]
    labels = [norm_text(r.data).replace('兌', '兑').replace('換', '换') for r in dialog]
    if labels.count('兑换确认') != 1 or labels.count(f'{offer.name}×{offer.pack}') != 1:
        return None
    if [s for s in labels if '兑换数量' in s] != ['兑换数量×1']:
        return None
    if any(s in ('菲林', '永久限购') or '不足' in s or '上限' in s for s in labels):
        return None
    # 确认框必须再次明确标出币种及余额，避免另一商店同名商品串页。
    if not any(offer.currency in s for s in labels):
        return None
    if any(('百通宝' in s or '云纹徽' in s) and offer.currency not in s for s in labels):
        return None
    costs = [re.search(r'(\d+)/(\d+)$', s) for s in labels if '/' in s]
    if len(costs) != 1 or not costs[0] or tuple(map(int, costs[0].groups())) != (offer.balance, offer.price):
        return None
    if offer.remaining is None:
        if labels.count('不限购') != 1:
            return None
    elif not any(re.fullmatch(fr'(本期|周期)?剩余×{offer.remaining}', s) for s in labels):
        return None
    buttons = [r for r in dialog if norm_text(r.data) == '确认' and in_rect(r.center, Rect(995, 710, 1260, 806))]
    return buttons[0] if len(buttons) == 1 else None


def pawn_step(op, screen, previous, leave):
    if op.config.pawnshop_purchase_enabled is not True:
        return leave(op, '未开启德丰大押购买')
    rows = ocr_rows(op, screen)
    gamepad = getattr(op.ctx.controller, 'background_mode', False)
    pages = _enabled_pages(op.config)
    offer = getattr(op, '_pawn_offer', None)
    if offer:
        button = _confirm_button(rows, offer)
        if (not button or (gamepad and not exchange_button_focused(screen, button.center))
                or offer.name not in pages.get(offer.currency, [])):
            if bump(op, '_pawn_checks', 3):
                return leave(op, '兑换详情未核验，跳过购买')
            return op.round_wait('核对德丰兑换详情', wait=.6)
        if previous != ('确认', offer):
            op._shop_quote = '确认', offer
            return op.round_wait(f'复核 {offer.name} 一份，消耗{offer.price}{offer.currency}', wait=.5)
        if dry_run.checkpoint(op, '随便观-德丰兑换'):
            return op.round_fail('调试演练停止')
        op.pending = offer.name
        op._expected_charge = offer.currency, offer.balance, offer.price
        if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(button.center)) is False:
            return op.round_fail('德丰兑换未送达')
        return op.round_wait(f'已发送{offer.name}一份兑换确认', wait=1)

    tabs = {}
    for row in rows:
        if not in_rect(row.center, Rect(1015, 108, 1850, 190)):
            continue
        label = norm_text(row.data)
        match = re.fullmatch(r'(百通宝|云纹徽)[-－·]?周期', label)
        if not match and label != '德丰珍宝':
            continue
        key = match[1] if match else label
        if key in tabs:
            return leave(op, '德丰页签重复，跳过兑换')
        tabs[key] = row
    if not tabs:
        return op.round_retry('等待德丰大押页面', wait=.6)
    currency = next((key for key in pages if key in tabs and key not in op.skipped), None)
    if currency is None:
        return leave(op, '未开放已选周期页或没有可兑换的商品')
    active = [key for key, tab in tabs.items() if _tab_highlight(screen, tab)]
    if len(active) != 1:
        return op.round_retry('等待核验德丰大押页签', wait=.6)
    tab = tabs[currency]
    if active[0] != currency:
        if bump(op, '_pawn_switch', 5):
            return leave(op, '未切换至选定周期页，跳过兑换')
        direction = 'rb' if tab.center.x > tabs[active[0]].center.x else 'lb'
        if (pad(op.ctx, direction) if gamepad else op.ctx.controller.click(tab.center)) is False:
            return op.round_fail('德丰大押切换页签未送达')
        return op.round_wait(f'切换至{currency}周期页', wait=1)
    choices = []
    for priority, name in enumerate(pages[currency]):
        for row in rows:
            if not in_rect(row.center, Rect(1050, 220, 1820, 650)) or norm_text(row.data) != name:
                continue
            item = _read_card(rows, row, currency, op.config.pawnshop_crest_unlimited_denny_enabled)
            if item:
                choices.append((item.remaining is None, priority, item, row))
    if not choices:
        op.skipped.add(currency)
        return op.round_wait(f'本期{currency}没有可核验的商品', wait=.6)
    _, _, offer, label = min(choices, key=lambda entry: entry[:2])
    if gamepad:
        focus = _focused_card(screen)
        if not focus:
            return op.round_retry('德丰商品焦点未核验', wait=.6)
        dx, dy = label.center.x - focus[0], label.center.y - focus[1]
        if abs(dx) > 45 or abs(dy) > 45:
            if bump(op, '_pawn_moves', 8):
                return leave(op, '商品选择未生效')
            key = ('dpad_down' if dy > 0 else 'dpad_up') if abs(dy) > 45 else (
                'dpad_right' if dx > 0 else 'dpad_left')
            pad(op.ctx, key)
            return op.round_wait(f'选择德丰商品 {offer.name}', wait=.6)
    if previous != ('预览', offer):
        op._shop_quote = '预览', offer
        return op.round_wait(f'核对{currency}周期商品 {offer.name}', wait=.5)
    op._pawn_offer = offer
    if (pad(op.ctx, 'a') if gamepad else op.ctx.controller.click(label.center)) is False:
        return op.round_fail('打开德丰商品未送达')
    return op.round_wait(f'查看{offer.name}兑换详情', wait=1)
