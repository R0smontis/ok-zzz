"""No desktop, game, controller or debug session is required to check the saved daily."""
import json
from pathlib import Path

import pytest

from src.live import client
from src.live.daily_plan import daily_plan


def save(root, name, value):
    path = root / 'configs' / (name + '.json')
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8-sig')
    return path


def queue(root, names, **fields):
    return save(root, 'OneDragonDailyTask', {'启用应用': names, **fields})


def skill():
    return dict(category_name='实战模拟室', mission_type_name='代理人技能', mission_name='升温测试',
                plan_times=6, auto_battle_config='PRIVATE_PRESET', plan_id='PRIVATE_ID')


def test_saved_order_and_options_are_read_only_without_a_session(tmp_path, monkeypatch):
    queue(tmp_path, ['体力刷本', '邮件', '随便观', '咖啡店'], 执行顺序=['随便观', '邮件', '随便观', '体力刷本'],
          已移除应用=['咖啡店'], 启动游戏=False, 结束后='关闭游戏')
    save(tmp_path, 'App_ChargePlan', dict(plan_list=json.dumps([skill()]), restore_charge='使用以太电池'))
    save(tmp_path, 'App_SuibianTemple', dict(craft_quantity_limit=0, boo_box_purchase_enabled=True,
         boo_box_refresh_limit=2, custom_plan='PRIVATE_NAME'))
    monkeypatch.setattr(client, 'find_session', lambda *_: pytest.fail('should not connect'))
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    out = tmp_path / 'summary.json'
    assert client.run(['--root', str(tmp_path), '--output', str(out), 'daily-plan']) == 0
    data = json.loads(out.read_text('utf-8'))
    assert data['valid'] and not data['launch_game'] and data['close_game']
    assert [row['name'] for row in data['items']] == ['随便观', '邮件', '体力刷本']
    temple, _, charge = data['items']
    assert '邦巢付费刷新' in temple['resources'] and '制造材料' not in temple['resources']
    assert '以太电池' in charge['resources']
    assert charge['plan'][0]['mission_name'] == '升温测试' and charge['plan'][0]['plan_times'] == 6
    assert 'PRIVATE' not in json.dumps(data)
    assert {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file() and p != out} == before


def test_desktop_empty_plan_stays_empty_and_unset_plan_uses_active_profile(tmp_path):
    queue(tmp_path, ['体力刷本'])
    profile = tmp_path / 'config/03/one_dragon'
    profile.mkdir(parents=True)
    (tmp_path / 'config/one_dragon.yml').write_text(
        'instance_list:\n- {idx: 3, name: PRIVATE_ACCOUNT, active: true, active_in_od: true}\n')
    (profile / 'charge_plan.yml').write_text(json.dumps({'plan_list': [skill()]}))
    save(tmp_path, 'App_ChargePlan', {'plan_list': '[]'})
    assert not daily_plan(tmp_path)['valid']
    save(tmp_path, 'App_ChargePlan', {'plan_list': ''})
    data = daily_plan(tmp_path)
    assert data['valid'] and data['items'][0]['plan_source'] == 'account'
    assert 'PRIVATE' not in json.dumps(data)


@pytest.mark.parametrize('raw', ['[]', 'INVALID_PRIVATE', '{}', '[{"category_name":"PRIVATE_CATEGORY"}]'])
def test_empty_or_invalid_plan_is_reported_even_when_requested_only_by_coffee(tmp_path, raw):
    queue(tmp_path, ['咖啡店'])
    save(tmp_path, 'App_Coffee', dict(run_charge_plan_afterwards=True))
    save(tmp_path, 'App_ChargePlan', dict(plan_list=raw))
    data = daily_plan(tmp_path)
    assert not data['valid'] and data['issues']
    assert data['items'][0]['afterwards']['app'] == 'charge_plan'
    assert 'PRIVATE' not in json.dumps(data)


def test_discarded_drives_expose_s_rank_risk_even_with_lower_level_selected(tmp_path):
    queue(tmp_path, ['驱动盘拆解'])
    save(tmp_path, 'App_DriveDiscDismantle', dict(dismantle_level='B', dismantle_abandon=True))
    assert 'S 级驱动盘' in daily_plan(tmp_path)['items'][0]['resources']


@pytest.mark.parametrize('name,task,extra', [
    ('随便观', 'App_SuibianTemple', {'boo_box_refresh_limit': 21}),
    ('随便观', 'App_SuibianTemple', {'craft_quantity_limit': -1}),
    ('驱动盘拆解', 'App_DriveDiscDismantle', {'dismantle_abandon': 1}),
    ('体力刷本', 'App_ChargePlan', {'restore_charge': 'PRIVATE', 'plan_list': [skill()]}),
])
def test_invalid_spending_settings_are_never_shown_as_safe(tmp_path, name, task, extra):
    queue(tmp_path, [name])
    save(tmp_path, task, extra)
    data = daily_plan(tmp_path)
    assert not data['valid'] and 'PRIVATE' not in json.dumps(data)


def test_frozen_client_checks_another_directory_without_seeding_user_profile(tmp_path, monkeypatch):
    import runpy
    import sys
    from src.runtime import performance_policy

    root = tmp_path / 'other'
    root.mkdir()
    queue(root, ['邮件'])
    local = tmp_path / 'unused'
    out = tmp_path / 'summary.json'
    monkeypatch.setenv('LOCALAPPDATA', str(local))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'argv', ['ok-zzz.exe', '--live-client', '--root', str(root),
                                      '--output', str(out), 'daily-plan'])
    monkeypatch.setattr(performance_policy, 'configure_native_threads', lambda: None)
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'), run_name='__main__')
    assert result.value.code == 0 and not local.exists()
    assert json.loads(out.read_text('utf8'))['items'][0]['app'] == 'email'


def test_unselected_accounts_and_invalid_queues_report_an_issue_without_names(tmp_path):
    queue(tmp_path, ['邮件'])
    config = tmp_path / 'config'
    config.mkdir()
    file = config / 'one_dragon.yml'
    file.write_text('instance_list:\n- {idx: 2, name: PRIVATE, active: true, active_in_od: false}')
    assert not daily_plan(tmp_path)['valid']
    file.write_text('instance_list:\n- {idx: 1, name: PRIVATE, active: false, active_in_od: true}')
    result = daily_plan(tmp_path)
    assert not result['valid'] and 'PRIVATE' not in json.dumps(result)
    queue(tmp_path, 'PRIVATE')
    with pytest.raises(ValueError, match='格式无效'):
        daily_plan(tmp_path)


def test_preflight_rejects_invalid_settings_and_never_overwrites_a_source(tmp_path):
    source = queue(tmp_path, ['体力刷本'])
    save(tmp_path, 'App_ChargePlan', {'plan_list': '[]'})
    before = source.read_bytes()
    for target in (source, source.with_name('new.json'), tmp_path / 'config/new.yml'):
        assert client.run(['--root', str(tmp_path), '--output', str(target), 'daily-plan']) == 1
    assert source.read_bytes() == before and not (tmp_path / 'config').exists()
    out = tmp_path / 'result.json'
    assert client.run(['--root', str(tmp_path), '--output', str(out), 'daily-plan']) == 1
    assert '计划' in out.read_text('utf8')
    queue(tmp_path, ['邮件'])
    assert client.run(['--root', str(tmp_path), '--output', str(out), 'daily-plan']) == 1
    assert '计划' in out.read_text('utf8')
