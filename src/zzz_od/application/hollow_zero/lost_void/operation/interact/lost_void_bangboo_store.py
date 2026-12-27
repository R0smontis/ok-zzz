# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/hollow_zero/lost_void/operation/interact/lost_void_bangboo_store.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import time
import re

import cv2
from cv2.typing import MatLike

from onedragon.base.geometry.point import Point
from onedragon.base.geometry.rectangle import Rect
from onedragon.base.operation import dry_run
from onedragon.base.operation.operation_edge import node_from
from onedragon.base.operation.operation_node import operation_node
from onedragon.base.operation.operation_round_result import OperationRoundResult
from onedragon.utils import cv2_utils, str_utils
from onedragon.utils.i18_utils import gt
from onedragon.utils.log_utils import log
from zzz_od.application.hollow_zero.lost_void.context.lost_void_artifact import (
    LostVoidArtifact,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_artifact_pos import (
    LostVoidArtifactPos,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_choose_common import (
    LostVoidChooseCommon,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.application.hollow_zero.lost_void.mission_screen import common_choice
from zzz_od.operation.zzz_operation import ZOperation
from src.controls.gamepad import press as pad


class LostVoidBangbooStore(ZOperation):

    def __init__(self, ctx: ZContext):
        ZOperation.__init__(self, ctx, op_name='迷失之地-邦布商店')

        self.refresh_times: int = 0  # 刷新次数
        self.store_type: str | None = None
        self.slide_to_right: bool = False  # 滑动到右侧看更多的商品

    @operation_node(name='识别商店类型', is_start_node=True)
    def check_store_type(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '迷失之地-邦布商店', '标识-金币')
        if result.is_success:
            self.store_type = result.status
            return self.round_success(result.status)

        result = self.round_by_find_area(self.last_screenshot, '迷失之地-邦布商店', '标识-血量')
        if result.is_success:
            self.store_type = result.status
            return self.round_success(result.status)

        return self.round_retry(status='未识别商店类型', wait=1)

    @node_from(from_name='识别商店类型')
    @node_from(from_name='识别商店类型', success=False)
    @node_from(from_name='确认后处理')
    @operation_node(name='购买藏品', timeout_seconds=120)
    def buy_artifact_gold(self) -> OperationRoundResult:
        if self.store_type not in ('标识-金币', '标识-血量'):
            return self.round_fail('商店类型未核验，结束购买')
        if getattr(self.ctx.controller, 'background_mode', False):
            return self._buy_with_pad()
        # 移动鼠标到空的区域 防止阻碍识别
        area = self.ctx.screen_loader.get_area('迷失之地-邦布商店', '文本-详情')
        self.ctx.controller.mouse_move(area.center + Point(0, 100))
        time.sleep(0.1)

        if self.store_type == '标识-血量':
            if not self.ctx.lost_void.challenge_config.store_blood:
                return self.round_fail('不使用血量购买')

            if not self.check_min_blood_valid(self.last_screenshot):
                return self.round_fail('血量低于设定最小值')
        elif self.store_type == '标识-金币':
            if not self.ctx.lost_void.challenge_config.store_gold:
                return self.round_fail('不使用金币购买')

        # 按刷新之后的确认
        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-邦布商店', '按钮-刷新-确认')
        if result.is_success:
            self.refresh_times += 1
            return self.round_wait(result.status, wait=1)

        screen_name = self.check_and_update_current_screen()
        if screen_name != '迷失之地-邦布商店':
            # 进入本指令之前 有可能识别错画面
            # 处理小概率可能会漏掉的武备升级环节
            if screen_name == '迷失之地-通用选择':
                op = LostVoidChooseCommon(self.ctx)
                op_result = op.execute()
                if op_result.success:
                    return self.round_wait(status='武备升级', wait=1)
                else:
                    return self.round_retry(status='武备升级失败', wait=1)
            return self.round_retry(status=f'当前画面 {screen_name}', wait=1)

        all_artifact_list, art_list = self.get_artifact_pos(self.last_screenshot)
        if len(art_list) == 0:
            if len(all_artifact_list) >= 4:
                return self.round_fail('已识别藏品但无可购买项')
            if not self.slide_to_right:
                start = Point(self.ctx.controller.standard_width // 2, self.ctx.controller.standard_height // 2)
                end = start + Point(-400, 0)
                self.ctx.controller.drag_to(start=start, end=end)
                self.slide_to_right = True
                return self.round_wait(status='向右滑动')
            return self.round_retry(status='未识别可购买藏品', wait=1)

        # 规则日志只在第1轮和放行状态变化轮打印，其他轮次不重复刷
        release_round = self.ctx.lost_void.challenge_config.buy_only_priority_2 - 1
        if self.refresh_times == 0 or self.refresh_times == release_round:
            self._log_priority_rules(self.refresh_times + 1)

        priority_list: list[LostVoidArtifactPos] = self.ctx.lost_void.get_artifact_by_priority(
            art_list, 1,
            consider_priority_1=True,
            consider_priority_2=self.refresh_times >= self.ctx.lost_void.challenge_config.buy_only_priority_2 - 1,
            consider_not_in_priority=self.refresh_times >= self.ctx.lost_void.challenge_config.buy_only_priority_2 - 1,
            consider_priority_new=self.ctx.lost_void.challenge_config.artifact_priority_new
        )

        if len(priority_list) == 0:
            if not self.slide_to_right:
                start = Point(self.ctx.controller.standard_width // 2, self.ctx.controller.standard_height // 2)
                end = start + Point(-400, 0)
                self.ctx.controller.drag_to(start=start, end=end)
                self.slide_to_right = True
                return self.round_wait(status='向右滑动')

            log.info(f'邦布商店 第{self.refresh_times + 1}轮 | 结果 | 未选中可购买藏品 下一步=刷新')
            result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-邦布商店', '按钮-刷新-可用')
            if result.is_success:
                self.slide_to_right = False  # 刷新后 重置滑动
                return self.round_wait(result.status, wait=1)

            # 不可以刷新了 就不管优先级都买了
            priority_list = self.ctx.lost_void.get_artifact_by_priority(art_list, len(art_list))

        if len(priority_list) == 0:
            return self.round_retry(status='按优先级选择藏品失败', wait=1)

        target: LostVoidArtifactPos = priority_list[0]
        target_item: LostVoidArtifact = target.artifact

        log.info(f'邦布商店 第{self.refresh_times + 1}轮 | 结果 | 购买 {target_item.display_name}')
        self.ctx.controller.click(target.store_buy_rect.center)
        return self.round_success(target_item.name, wait=1)

    def _pad(self, action):
        return pad(self.ctx, {'confirm': 'a', 'back': 'b'}.get(action, 'dpad_'+action))

    def _gold_balance(self):
        matches = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=Rect(1620,20,1790,85))
        numbers = [re.sub(r'\s+', '', str(m.data)) for m in matches]
        values = [int(s) for s in numbers if re.fullmatch(r'\d+', s)]
        return values[0] if len(values) == 1 else None

    def _refresh_price(self):
        if not self.round_by_find_area(self.last_screenshot, '迷失之地-邦布商店', '标识-金币').is_success:
            return None
        if not self.round_by_find_area(self.last_screenshot, '迷失之地-邦布商店', '按钮-刷新-可用').is_success:
            return None
        read = self.ctx.ocr.run_ocr_single_line
        key = read(self.last_screenshot[990:1055, 1615:1682]).strip().upper()
        if key not in ('RS', 'R3'):
            return None
        text = read(self.last_screenshot[992:1050, 1558:1612]).strip()
        return int(text) if re.fullmatch(r'[1-9][0-9]{1,2}', text) else None

    def _confirm_focused(self, action):
        # 购买和刷新的确认区域相同，必须同时核对对话框内容和右侧焦点。
        title = self.ctx.ocr.run_ocr_single_line(self.last_screenshot[465:572, 585:1320])
        title = re.sub(r'\s+', '', title)
        if action == '购买':
            if '购买此商品' not in title or '刷新' in title:
                return False
        elif action == '刷新':
            # 右摇杆按下后，弹窗仍须与刚才两帧核验的刷新价格一致。
            quote = re.search(r'花费([1-9][0-9]{1,2})枚齿轮硬币刷新商店', title)
            pending = getattr(self, '_pad_purchase', None)
            if not quote or not pending or int(quote[1]) != pending.get('price') or '购买' in title:
                return False
        else:
            return False
        hsv = cv2.cvtColor(self.last_screenshot[600:654, 680:1230], cv2.COLOR_RGB2HSV)
        highlight = cv2.inRange(hsv, (20, 145, 100), (75, 255, 255))
        return highlight[:, -196:].mean() > 110 and highlight[:, :208].mean() < 45

    def _refresh_with_pad(self, balance):
        # 只为配置中的高优先级轮次刷新。必须留够购买所见最低价商品的硬币。
        cheapest = getattr(self, '_pad_cheapest', None)
        if (not cheapest or self.refresh_times >= self.ctx.lost_void.challenge_config.buy_only_priority_2 - 1
                or balance <= cheapest):
            return self.round_fail('当前轮次无可购优先商品，结束购买')
        price = self._refresh_price()
        if price is None or price + cheapest > balance:
            return self.round_fail('刷新费用未核验或余款不足，结束购买')
        quote = (balance, price)
        if getattr(self, '_pad_refresh_quote', None) != quote:
            self._pad_refresh_quote = quote
            return self.round_retry(f'复核刷新费用 {price} 和余额 {balance}', wait=.25)
        if dry_run.checkpoint(self, '迷失之地-刷新商店'):
            return self.round_fail('调试演练停止于：迷失之地-刷新商店')
        if not pad(self.ctx, 'r_thumb'):
            return self.round_retry('商店刷新键未送达', wait=.5)
        self._pad_purchase = {'name': '刷新商店', 'balance': balance, 'price': price,
                              'refresh': True, 'confirms': 0, 'waits': 0}
        return self.round_wait(f'请求刷新商店，等待核验 {price} 齿轮硬币', wait=.8)

    def _buy_with_pad(self):
        cfg = self.ctx.lost_void.challenge_config
        if self.store_type != '标识-金币':
            return self.round_fail('后台血量商店暂不扣除血量，返回继续挑战')
        if not cfg.store_gold:
            return self.round_fail('不使用金币购买')
        pending = getattr(self, '_pad_purchase', None)
        screen_name = self.check_and_update_current_screen(self.last_screenshot)
        if screen_name == '迷失之地-通用选择' or common_choice(self.ctx, self.last_screenshot):
            op = LostVoidChooseCommon(self.ctx)
            op.return_screen_name = '迷失之地-邦布商店'
            result = op.execute()
            return self.round_wait('商店奖励已处理', wait=.5) if result.success else self.round_fail(result.status)
        if pending is not None:
            refresh = pending.get('refresh', False)
            action = '刷新' if refresh else '购买'
            confirm = self.round_by_find_area(self.last_screenshot, '迷失之地-邦布商店', f'按钮-{action}-确认')
            if confirm.is_success and not pending['confirms']:
                if not self._confirm_focused(action):
                    return self.round_retry(f'{action}弹窗内容或焦点未核验，未确认', wait=.35)
                if not self._pad('confirm'):
                    return self.round_retry(f'{action}确认键未送达', wait=.5)
                pending['confirms'] += 1
                return self.round_wait(f'确认{action}，等待实际金币变化', wait=.8)
            balance = self._gold_balance() if not confirm.is_success and screen_name == '迷失之地-邦布商店' else None
            if balance == pending['balance'] - pending['price']:
                self._pad_purchase = None
                self._pad_target_name = None
                self._pad_scan_steps = 0
                self._pad_refresh_quote = self._pad_cheapest = None
                self.ctx.lost_void.priority_updated = False
                if refresh:
                    self.refresh_times += 1
                detail = '刷新商店' if refresh else '购买' + pending['name']
                return self.round_wait(f"已核验{detail}，齿轮硬币 {pending['balance']} → {balance}", wait=.5)
            pending['waits'] += 1
            if pending['waits'] >= 5:
                return self.round_fail(f'{action}后未核验到扣款，不重复{action}')
            return self.round_wait(f'等待{action}结果，未重复操作', wait=.5)
        if screen_name != '迷失之地-邦布商店':
            return self.round_retry('等待实际商店画面，未操作', wait=.5)
        balance = self._gold_balance()
        if balance is None:
            return self.round_retry('商店金币未识别，未购买', wait=.5)
        # 当前焦点的购买按钮为绿底黑字，不能依赖白字 OCR 的购买列表。
        hsv = cv2.cvtColor(self.last_screenshot[760:860], cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv, (20,145,100), (75,255,255))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        focus = [(x+w/2) for c in contours for x,y,w,h in [cv2.boundingRect(c)] if 140<w<340 and h>25]
        if len(focus) != 1:
            # The focused button can be disabled (too expensive/sold out).
            # Browse a bounded number of real shop slots instead of waiting 120s.
            steps = getattr(self, '_pad_scan_steps', 0)
            if steps >= 8:
                return self._refresh_with_pad(balance)
            if not self._pad('right'):
                return self.round_retry('商店方向键未送达', wait=.5)
            self._pad_scan_steps = steps + 1
            return self.round_wait('跳过不可用购买按钮，浏览下一商品', wait=.5)
        all_items, buyable = self.get_artifact_pos(self.last_screenshot)
        available = [i for i in all_items if i.store_price is not None and 0 < i.store_price <= balance
            and (i in buyable or abs(i.rect.center.x-focus[0]) < 100)]
        if available:
            self._pad_cheapest = min(getattr(self, '_pad_cheapest', None) or balance,
                                     min(i.store_price for i in available))
        # 与上游六级优先级模型一致：放行轮之前只买第1级，放行轮起放开其余等级
        release = self.refresh_times >= cfg.buy_only_priority_2 - 1
        priority = self.ctx.lost_void.get_artifact_by_priority(available, 1,
            consider_priority_1=True,
            consider_priority_2=release,
            consider_not_in_priority=release,
            consider_priority_new=cfg.artifact_priority_new) if available else []
        target_name = getattr(self, '_pad_target_name', None)
        target = next((i for i in available if i.artifact.display_name == target_name), None)
        if target is None and priority:
            target = priority[0]
            self._pad_target_name = target.artifact.display_name
        steps = getattr(self, '_pad_scan_steps', 0)
        if steps >= 8 and target is None and not target_name:
            return self._refresh_with_pad(balance)
        if target is None or abs(target.rect.center.x-focus[0]) >= 100:
            if steps >= 8:
                return self.round_fail('后台商店未找到可核验的优先商品，结束购买')
            if not self._pad('left' if target is not None and target.rect.center.x < focus[0] else 'right'):
                return self.round_retry('商店方向键未送达', wait=.5)
            self._pad_scan_steps = steps + 1
            return self.round_wait('手柄浏览商店商品', wait=.5)
        if dry_run.checkpoint(self, '迷失之地-购买藏品'):
            return self.round_fail('调试演练停止于：迷失之地-购买藏品')
        if not self._pad('confirm'):
            return self.round_retry('购买键未送达', wait=.5)
        self._pad_purchase = {'name': target.artifact.display_name, 'balance': balance,
                              'price': target.store_price, 'confirms': 0, 'waits': 0}
        return self.round_wait('请求购买，等待实际确认及扣款', wait=.8)

    def _log_priority_rules(self, round_num: int) -> None:
        """
        打印当前轮次生效的优先级规则，便于日志直接看出为什么买/不买。
        只在第1轮和放行状态变化轮调用。
        """
        lv = self.ctx.lost_void
        level_parts = []
        if len(lv.dynamic_priority_list) > 0:
            level_parts.append(f'第1级(动态)={",".join(lv.dynamic_priority_list)}')
        if len(lv.challenge_config.artifact_priority) > 0:
            level_parts.append(f'第2级(配置一)={",".join(lv.challenge_config.artifact_priority)}')
        if len(lv.challenge_config.artifact_priority_2) > 0:
            level_parts.append(f'第3级(配置二)={",".join(lv.challenge_config.artifact_priority_2)}')
        if len(lv.challenge_config.artifact_priority_in_battle) > 0:
            level_parts.append(f'第4级(战斗组)={",".join(lv.challenge_config.artifact_priority_in_battle)}')
        level_text = ' '.join(level_parts) if len(level_parts) > 0 else '无'
        abandon_text = ', '.join(lv.dynamic_abandon_list) if len(lv.dynamic_abandon_list) > 0 else '空'
        log.info(f'邦布商店 第{round_num}轮 | 规则 | {level_text} 放弃组={abandon_text}')

    def _gold_price(self, screen, x):
        # 原价用小号灰字加删除线。只读本列同一基线上的白色大数字，
        # 不把红色余额不足、已售罄、相邻卡的价格当成当前报价。
        if not 160 <= x <= 1740:
            return None
        row = screen[740:776, x-110:x+110]
        mask = cv2.inRange(row, (183, 183, 183), (255, 255, 255))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        digits = sorted((left, left + w) for c in contours
                        for left, top, w, h in [cv2.boundingRect(c)]
                        if 15 <= h <= 26 and 3 <= top <= 12 and 4 <= w <= 86)
        if not digits or any(b[0] - a[1] > 7 for a, b in zip(digits, digits[1:])):
            return None
        left, right = digits[0][0], digits[-1][1]
        if left < 8 or right > 212 or not 22 <= right - left <= 86:
            return None
        text = self.ctx.ocr.run_ocr_single_line(row[:, left-8:right+6]).strip()
        if not re.fullmatch(r'[1-9][0-9]{1,4}', text) or not 10 <= (right - left) / len(text) <= 17:
            return None
        return int(text)

    def get_artifact_pos(self, screen: MatLike) -> tuple[list[LostVoidArtifactPos], list[LostVoidArtifactPos]]:
        """
        获取藏品的位置
        @param screen: 游戏画面
        @return: 全部识别到的藏品、可购买的藏品
        """
        artifact_pos_list: list[LostVoidArtifactPos] = self.ctx.lost_void.get_artifact_pos(
            screen,
            screen_name='迷失之地-邦布商店'
        )

        if getattr(self.ctx.controller, 'background_mode', False) and self.store_type == '标识-金币':
            for item in artifact_pos_list:
                item.store_price = self._gold_price(screen, item.rect.center.x)
        else:
            area = self.ctx.screen_loader.get_area('迷失之地-邦布商店', '区域-价格')
            part = cv2_utils.crop_image_only(screen, area.rect)
            mask = cv2.inRange(part, (200, 200, 200), (255, 255, 255))
            mask = cv2_utils.dilate(mask, 2)
            to_ocr = cv2.bitwise_and(part, part, mask=mask)
            ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)
            for ocr_result, mrl in ocr_result_map.items():
                price = str_utils.get_positive_digits(ocr_result)
                if price is None:
                    continue
                for mr in mrl:
                    mr.add_offset(area.left_top)
                    for artifact_pos in artifact_pos_list:
                        artifact_pos.add_price(price, mr.rect)

        # 识别购买按钮
        area = self.ctx.screen_loader.get_area('迷失之地-邦布商店', '区域-购买按钮')
        part = cv2_utils.crop_image_only(screen, area.rect)
        mask = cv2.inRange(part, (200, 200, 200), (255, 255, 255))
        mask = cv2_utils.dilate(mask, 2)
        to_ocr = cv2.bitwise_and(part, part, mask=mask)
        ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)
        for ocr_result, mrl in ocr_result_map.items():
            if not str_utils.find_by_lcs(gt('购买', 'game'), ocr_result):
                continue

            for mr in mrl:
                mr.add_offset(area.left_top)
                for artifact_pos in artifact_pos_list:
                    artifact_pos.add_buy(mr.rect)

        can_buy_list = [i for i in artifact_pos_list if i.store_buy_rect is not None]
        display_text = ', '.join([i.artifact.display_name for i in can_buy_list]) if len(can_buy_list) > 0 else '无'
        log.info(f'当前可购买藏品 {display_text}')

        return artifact_pos_list, can_buy_list

    def check_min_blood_valid(self, screen: MatLike) -> bool:
        """
        识别当前血量是否满足购买
        @param screen: 游戏画面
        @return:
        """
        min_blood = self.ctx.lost_void.challenge_config.store_blood_min

        area = self.ctx.screen_loader.get_area('迷失之地-邦布商店', '区域-角色头像')
        ocr_result_map = self.ctx.ocr.crop_and_run_ocr(screen, area.rect)
        for ocr_result, _mrl in ocr_result_map.items():
            blood = str_utils.get_positive_digits(ocr_result)
            if blood is None:
                continue
            if blood < min_blood:
                return False

        return True

    @node_from(from_name='购买藏品')
    @operation_node(name='点击确认')
    def click_confirm(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(screen_name='迷失之地-邦布商店', area_name='按钮-购买-确认',
                                                 success_wait=1, retry_wait=1,
                                                 until_not_find_all=[('迷失之地-邦布商店', '按钮-购买-确认')])

    @node_from(from_name='点击确认')
    @operation_node(name='确认后处理')
    def after_confirm(self) -> OperationRoundResult:
        """
        处理可能出现的武备升级环节
        @return:
        """
        screen_name = self.check_and_update_current_screen(self.last_screenshot)

        if screen_name == '迷失之地-通用选择':
            op = LostVoidChooseCommon(self.ctx)
            op_result = op.execute()
            if op_result.success:
                return self.round_wait(status='武备升级', wait=1)
            else:
                return self.round_retry(status='武备升级失败', wait=1)
        elif screen_name == '迷失之地-邦布商店':
            return self.round_success(status=self.store_type, wait=1)
        else:
            return self.round_retry(status=f'未知画面 {screen_name}', wait=1)

    @node_from(from_name='购买藏品', success=False)
    @operation_node(name='购买结束', timeout_seconds=20)
    def finish(self) -> OperationRoundResult:
        if getattr(self.ctx.controller, 'background_mode', False):
            name = self.check_and_update_current_screen(self.last_screenshot)
            if name != '迷失之地-邦布商店':
                if getattr(self, '_pad_back_requested', False):
                    return self.round_success('已核验商店关闭')
                return self.round_retry('未核验商店画面，未操作', wait=.5)
            if not getattr(self, '_pad_back_requested', False):
                if not self._pad('back'):
                    return self.round_retry('商店返回键未送达', wait=.5)
                self._pad_back_requested = True
            return self.round_wait('关闭商店，等待画面确认', wait=.5)
        return self.round_by_find_and_click_area(screen_name='迷失之地-邦布商店', area_name='按钮-返回',
                                                 success_wait=1, retry_wait=1,
                                                 until_not_find_all=[('迷失之地-邦布商店', '按钮-返回')])


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.init_ocr()
    ctx.lost_void.init_before_run()
    ctx.run_context.start_running()

    op = LostVoidBangbooStore(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
