"""随便观制造确认页。键鼠和手柄共用份数、库存和消耗核对。"""
import re
from dataclasses import dataclass

from onedragon.base.geometry.rectangle import Rect
from src.navigation.common import in_rect, norm_text, ocr_rows


@dataclass(frozen=True)
class CraftOrder:
    name: str
    quantity: int
    energy: tuple[int, int]
    materials: tuple[tuple[int, int], ...]

    def preview(self):
        text = f'核对制造 {self.name} × {self.quantity}'
        if not self.quantity:
            return text
        costs = '、'.join(f'{cost}/{balance}' for balance, cost in self.materials)
        return f'{text}，预计用电 {self.energy[1]}/{self.energy[0]}，材料消耗/现有 {costs}'


def _read(rows, rect, pattern):
    values = [norm_text(r.data) for r in rows if in_rect(r.center, rect)]
    if len(values) == 1 and (m := re.fullmatch(pattern, values[0])):
        return m.groups()
    return None


def craft_start_button(rows):
    found = [r for r in rows if in_rect(r.center, Rect(1300, 925, 1700, 1000))
             and norm_text(r.data) in ('开始制造', '调整计划')]
    return found[0] if len(found) == 1 and norm_text(found[0].data) == '开始制造' else None


def _energy(rows, op, screen):
    rect = Rect(1160, 296, 1380, 375)
    pair = _read(rows, rect, r'(\d+)[-−](\d+)')
    if pair:
        return pair if int(pair[1]) > 0 else None
    if op is None or screen is None:
        return None
    # 红色减号偶尔丢失。分别识别白色电量和红色消耗，拼接后须与全图一致。
    combined = _read(rows, rect, r'(\d+)')
    if not combined:
        return None
    # 实机制造 1 件静笃护腕需 12 秒，无红色扣电数字。用短耗时和原电量底板交叉核对。
    short = _read(rows, Rect(1300, 870, 1700, 925), r'预计耗时00分([0-5]\d)秒')
    if short and 0 < int(short[0]) < 60 and 0 < int(combined[0]) <= 9999:
        part = screen[328:349, 1243:1329]
        red = (part[:, :, 0] > 150) & (part[:, :, 1] < 100) & (part[:, :, 2] < 100)
        if (not red.any() and (part.min(axis=2) > 210).sum() > 25
                and (part.max(axis=2) < 75).sum() > 400):
            # 12 秒实测开工后 790 → 789，短单按至少 1 点核对。
            return combined[0], '1'
    parts = sorted(ocr_rows(op, screen, Rect(1243, 321, 1329, 353)), key=lambda r: r.center.x)
    if len(parts) != 2 or not 1246 < parts[0].center.x < 1288 < parts[1].center.x < 1326:
        return None
    before, cost = norm_text(parts[0].data), norm_text(parts[1].data).lstrip('-−')
    if not (before.isdecimal() and cost.isdecimal() and before + cost == combined[0]):
        return None
    box = screen[327:349, 1293:1325]
    if ((box[:, :, 0] > 150) & (box[:, :, 1] < 100) & (box[:, :, 2] < 100)).sum() < 10:
        return None
    return before, cost


def read_craft_order(rows, op=None, screen=None):
    names = [norm_text(r.data) for r in rows if in_rect(r.center, Rect(1380, 380, 1800, 445))]
    amount = _read(rows, Rect(1340, 630, 1700, 700), r'待制造(\d+)')
    stock = _read(rows, Rect(1300, 760, 1780, 850), r'库存\d+(?:[+＋](\d+))?')
    if len(names) != 1 or not re.fullmatch(r'[一-鿿]{2,}', names[0]) or not amount or not stock:
        return None
    quantity = int(amount[0])
    if (stock[0] or '0') != amount[0]:
        return None
    # 调节数量时可短暂落在 0，此时不会显示能量消耗，也不能开工。
    if quantity == 0:
        return CraftOrder(names[0], 0, (0, 0), ())
    energy = _energy(rows, op, screen)
    if not energy or not 0 < int(energy[1]) <= int(energy[0]):
        return None
    costs = sorted((r.center.x, norm_text(r.data)) for r in rows
                   if in_rect(r.center, Rect(1380, 300, 1830, 380)))
    if (len(costs) == 1 and op is not None and abs(costs[0][0] - 1598) < 20
            and costs[0][1].count('/') == 2):
        # 两行材料的数量会被整行识别为“6352/63406352/6340”。
        split = [(r.center.x, norm_text(r.data)) for x in (1478, 1598)
                 for r in ocr_rows(op, screen, Rect(x, 316, x + 120, 353))]
        if len(split) != 2 or split[0][1] + split[1][1] != costs[0][1]:
            return None
        costs = split
    materials = []
    for x, text in costs:
        pair = re.fullmatch(r'(\d+)/(\d+)', text)
        if not pair or not 0 < int(pair[2]) <= int(pair[1]):
            return None
        materials.append((int(pair[1]), int(pair[2])))
    # 两个材料图标左右对称。三个图标之间的读数漏一项时，不能按两种材料处理。
    if len(materials) not in (2, 3):
        return None
    first_x = 1598 - (len(materials) - 1) * 60
    if any(abs(x - first_x - i * 120) > 30 for i, (x, _) in enumerate(costs)):
        return None
    return CraftOrder(names[0], quantity, tuple(map(int, energy)), tuple(materials))
