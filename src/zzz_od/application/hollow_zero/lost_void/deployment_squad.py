"""迷失之地出战断点。只在调试请求中核对已停留的三人队伍。"""
from dataclasses import dataclass
import re
import time

from onedragon.base.geometry.rectangle import Rect
from zzz_od.game_data.agent import AgentEnum


@dataclass(frozen=True)
class DeploymentSquad:
    created: float
    settings: tuple
    members: tuple
    team_idx: int
    priority: bool

    @property
    def expired(self):
        return not 0 <= time.monotonic() - self.created <= 300


def _settings(app):
    config = app.config
    challenge = app.ctx.lost_void.challenge_config
    return (app.ctx.current_instance_idx, config.mission_name, config.challenge_config,
            challenge.predefined_team_idx, challenge.choose_team_by_priority, challenge.auto_battle)


def read_squad(ctx, screen):
    # OCR 以图像对象为缓存键。部分采集器会重用像素缓冲区，每次复核独立读取。
    screen = screen.copy()
    def read(rect):
        return [(str(row.data).replace(' ', ''), row.center.x, row.center.y)
                for row in ctx.ocr_service.get_ocr_result_list(image=screen, rect=rect, crop_first=True)]

    if not any(text == '3/3' for text, _, _ in read(Rect(1640, 13, 1810, 93))):
        return None
    labels = read(Rect(100, 862, 1432, 972))
    badges = read(Rect(100, 90, 1600, 214))
    names = {agent.value.agent_name for agent in AgentEnum}
    result = []
    for x in (280, 752, 1225):
        agents = [text for text, px, py in labels if abs(px - x) < 140 and py < 932 and text in names]
        levels = [text for text, px, py in labels if abs(px - x) < 120 and py >= 932
                  and re.fullmatch(r'等级(?:[1-9]|[1-5]\d|60)', text)]
        if len(agents) != 1 or len(levels) != 1:
            return None
        trial = any(text == '试用' and abs(px - x - 185) < 70 for text, px, _ in badges)
        result.append((agents[0], levels[0], trial))
    if len(set(member[0] for member in result)) != 3:
        return None
    return tuple(result)


def capture_squad(app, screen):
    if (not app.ctx.controller.background_mode or app.config.mission_name not in ('特遣调查', '战线肃清')
            or getattr(app, '_squad_mission', None) != app.config.mission_name
            or not app.round_by_find_area(screen, '通用-出战', '按钮-出战').is_success):
        return None
    members = read_squad(app.ctx, screen)
    if members is None:
        return None
    return DeploymentSquad(time.monotonic(), _settings(app), members, app.ctx.lost_void.predefined_team_idx,
                           app.use_priority_agent)


def verify_squad(app, squad, screen):
    if not isinstance(squad, DeploymentSquad) or squad.expired:
        return '迷失之地出战断点已过期'
    if (not app.ctx.controller.background_mode or _settings(app) != squad.settings
            or app.config.mission_name not in ('特遣调查', '战线肃清')):
        return '出战副本、账号或编队配置已变更'
    if app.run_record.should_skip_start or app.run_record.is_finished_by_day:
        return '迷失之地计划次数已完成'
    if not app.round_by_find_area(screen, '通用-出战', '按钮-出战').is_success:
        return '未核验到出战按钮'
    if read_squad(app.ctx, screen) != squad.members:
        return '队员、等级或试用标记与出战断点不符'
    return None
