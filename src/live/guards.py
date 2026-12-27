"""可在真实游戏中演练到的操作边界。节点与动作名均由运行中的服务端提供。"""

# 保留已发布的配置名。仅在一条龙中开放的应用通过 --app 启动。
_DAILY_ONLY = frozenset({'coffee', 'notify'})
_PROFILES = {
    'App_SuibianTemple': ('suibian_temple', (
        '随便观-派遣', '随便观-开始制造', '随便观-上架', '随便观-刷新采办', '随便观-提交采办',
        '随便观-兑换好物', '随便观-刷新邦巢', '随便观-聘用邦布', '随便观-德丰兑换',
    )),
    'App_Bagel': ('bagel', (
        '清空启动战备', '选择预设组合', '贝果-确认入场', '贝果-确认入场提示', '贝果-零投资入场',
        '贝果-兑换门卡', '贝果-出售', '贝果-合成', '贝果-刷卡', '贝果-回收遗失物', '贝果-确认退出',
        '核对安全箱并入仓', '批量转存携带物',
    )),
    'App_ChargePlan': ('charge_plan', ('合成电池', '实战模拟室-编辑方案', '实战模拟室-保存方案',
                                       '下一步', '恢复电量', '确认恢复电量', '出战', '战斗结果-再来一次')),
    'App_NotoriousHunt': ('notorious_hunt', ('下一步', '恢复电量', '确认恢复电量', '出战', '战斗结果-再来一次')),
    'App_DriveDiscDismantle': ('drive_disc_dismantle', ('快速选择', '点击拆解', '点击拆解确认')),
    'App_Coffee': ('coffee', ('对话选咖啡', '点单', '不占用点单确认', '结束后运行体力计划')),
    'App_IntelBoard': ('intel_board', ('刷新委托', '接取委托', '下一步', '点击出战')),
    'App_LifeOnLine': ('life_on_line', ('进入副本',)),
    'App_Notify': ('notify', ('发送通知',)),
    'App_WitheredDomain': ('withered_domain', (
        '下一步', '检测编队', '出战', '接续挑战结果', '自动运行', '购买', '鸣徽催化',
    )),
    'App_LostVoid': ('lost_void', (
        '矩阵行动-点击预备编队', '矩阵行动-选择代理人', '矩阵行动-点击协战代理人', '矩阵行动-开始挑战',
        '选择调查战略', '选择周期增益', '下一步', '选择预备编队', '出战', '加载自动战斗配置', '层间移动', '全部领取',
        '迷失之地-刷新商店', '迷失之地-购买藏品',
    )),
    'App_ShiyuDefense': ('shiyu_defense', ('选择配队', '多间-选择房间', '多间-出战', '出战', '领取奖励')),
    'App_PredefinedTeamChecker': ('predefined_team_checker', ('识别编队角色',)),
    'App_MouseSensitivityChecker': ('mouse_sensitivity_checker', ('结果统计',)),
}


def profile(task: str, app: str | None = None) -> tuple[str, ...]:
    if task == 'OneDragonDailyTask' and app:
        for application, nodes in _PROFILES.values():
            if app == application:
                return nodes
    elif app is None and task in _PROFILES and _PROFILES[task][0] not in _DAILY_ONLY:
        return _PROFILES[task][1]
    raise ValueError('此任务没有匹配的消费断点，一条龙请指定受支持的单个应用')


def profiles() -> dict:
    result = {}
    for name, (app, nodes) in _PROFILES.items():
        args = ['OneDragonDailyTask', '--app', app] if app in _DAILY_ONLY else [name]
        result[name] = dict(app=app, before=list(nodes), argv=['run', *args, '--guard'])
    return result
