# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/commission_assistant/commission_assistant_config.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from enum import Enum

from onedragon.base.config.config_item import ConfigItem
from onedragon.base.operation.application.application_config import ApplicationConfig
from zzz_od.application.commission_assistant import commission_assistant_const


class DialogOptionEnum(Enum):

    FIRST = ConfigItem('第一个')
    LAST = ConfigItem('最后一个')


class StoryMode(Enum):

    CLICK = ConfigItem('自动点击')
    AUTO = ConfigItem('等待剧情自动播放')
    SKIP = ConfigItem('跳过剧情')


class CommissionAssistantConfig(ApplicationConfig):

    def __init__(self, instance_idx: int, group_id: str):
        ApplicationConfig.__init__(
            self,
            app_id=commission_assistant_const.APP_ID,
            instance_idx=instance_idx,
            group_id=group_id,
        )

    @property
    def pause_in_background(self) -> bool:
        return self.get('pause_in_background', True)

    @pause_in_background.setter
    def pause_in_background(self, new_value: bool) -> None:
        self.update('pause_in_background', new_value)

    @property
    def dialog_click_interval(self) -> float:
        return self.get('dialog_click_interval', 0.5)

    @dialog_click_interval.setter
    def dialog_click_interval(self, new_value: float) -> None:
        self.update('dialog_click_interval', new_value)

    @property
    def story_mode(self):
        mode = self.get('story_mode', StoryMode.CLICK.value.value)
        # 旧版组合模式已并入上游「跳过剧情」，与常驻对话助手的迁移保持一致。
        return StoryMode.SKIP.value.value if mode == '跳过剧情 + 自动点击' else mode

    @story_mode.setter
    def story_mode(self, new_value: str) -> None:
        self.update('story_mode', new_value)

    @property
    def dialog_option(self) -> str:
        return self.get('dialog_option', DialogOptionEnum.LAST.value.value)

    @dialog_option.setter
    def dialog_option(self, new_value: str) -> None:
        self.update('dialog_option', new_value)

    @property
    def dialog_gamepad_only(self) -> bool:
        return self.get('dialog_gamepad_only', False)

    @dialog_gamepad_only.setter
    def dialog_gamepad_only(self, new_value: bool) -> None:
        self.update('dialog_gamepad_only', new_value)

    @property
    def dodge_config(self) -> str:
        return self.get('dodge_config', '闪避')

    @dodge_config.setter
    def dodge_config(self, new_value: str) -> None:
        self.update('dodge_config', new_value)

    @property
    def dodge_switch(self) -> str:
        return self.get('dodge_switch', '5')

    @dodge_switch.setter
    def dodge_switch(self, new_value: str) -> None:
        self.update('dodge_switch', new_value)

    @property
    def auto_battle(self) -> str:
        return self.get('auto_battle', '全配队通用')

    @auto_battle.setter
    def auto_battle(self, new_value: str) -> None:
        self.update('auto_battle', new_value)

    @property
    def auto_battle_switch(self) -> str:
        return self.get('auto_battle_switch', '6')

    @auto_battle_switch.setter
    def auto_battle_switch(self, new_value: str) -> None:
        self.update('auto_battle_switch', new_value)

    @property
    def sleep_after_empty_screen(self) -> float:
        return self.get('sleep_after_empty_screen', 0.5)

    @sleep_after_empty_screen.setter
    def sleep_after_empty_screen(self, new_value: float) -> None:
        self.update('sleep_after_empty_screen', new_value)
