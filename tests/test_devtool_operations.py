from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from zzz_od.application.devtools.screenshot_helper import screenshot_helper_app as shots
from zzz_od.application.devtools.operation_debug import operation_debug_app as commands


@pytest.fixture()
def helper(monkeypatch):
    controller = NS(max_screenshot_cnt=2, screenshot_alive_seconds=3)
    ctx = NS(controller=controller, listen_event=Mock())
    app = object.__new__(shots.ScreenshotHelperApp)
    app.screenshot_cache = shots.deque()
    app.ctx = ctx
    app.config = NS(length_second=1, frequency_second=.1, key_save='f24',
                    screenshot_before_key=True, dodge_detect=False, mini_map_angle_detect=False)
    app.round_success = Mock(return_value='ok')
    app.round_wait = Mock(return_value='wait')
    app.round_fail = Mock(return_value='fail')
    app.to_save_screenshot = app.is_saving_after_key = False
    app.last_save_screenshot_time = 0
    monkeypatch.setattr(shots.ZApplication, 'handle_init', lambda self: None)
    monkeypatch.setattr(shots.ZApplication, 'after_operation_done', lambda self, result: None)
    monkeypatch.setattr(shots.debug_utils, 'save_debug_image', Mock())
    app.handle_init()
    return app


def sample(helper, t):
    helper.last_screenshot_time = t
    helper.last_screenshot = f'frame-{t}'
    return helper.repeat_screenshot()


def test_shortcut_saves_only_recent_frames_and_resumes(helper):
    assert sample(helper, 1) == 'wait'
    helper.round_wait.assert_called_once_with(wait_round_time=.1)
    assert sample(helper, 3) == 'wait'
    helper._on_key_press(NS(data='f24'))
    assert sample(helper, 3.1) == 'ok'
    assert helper.do_save_screenshot() == 'ok'
    assert [c.args[0] for c in shots.debug_utils.save_debug_image.call_args_list] == ['frame-3', 'frame-3.1']
    assert not helper.screenshot_cache
    assert sample(helper, 3.2) == 'wait'


def test_shortcut_after_key_saves_one_new_frame(helper):
    helper.config.screenshot_before_key = False
    helper._on_key_press(NS(data='f24'))
    assert sample(helper, 2) == 'ok'
    assert helper.do_save_screenshot() == 'wait'
    helper._on_key_press(NS(data='f24'))
    shots.debug_utils.save_debug_image.assert_not_called()
    helper.last_screenshot = 'new'
    assert helper.do_save_screenshot() == 'ok'
    shots.debug_utils.save_debug_image.assert_called_once_with('new', prefix='switch')
    assert sample(helper, 3) == 'wait'


def test_debug_images_do_not_change_shared_history(helper):
    assert sample(helper, 1) == 'wait'
    helper.after_operation_done(None)
    assert not helper.screenshot_cache
    assert helper.ctx.controller.max_screenshot_cnt == 2
    assert helper.ctx.controller.screenshot_alive_seconds == 3


@pytest.mark.parametrize('freq, length', [(0, 1), (-1, 1), (.1, -1), (float('nan'), 1), (.1, float('inf'))])
def test_bad_timing_fails_before_dodge_model_start(helper, freq, length):
    helper.config.length_second = length
    helper.config.frequency_second = freq
    helper.handle_init()
    assert helper.init_context() == 'fail'


def test_no_actions_after_expansion_is_reported(monkeypatch):
    app = object.__new__(commands.OperationDebugApp)
    app.ctx = NS(auto_battle_context=None)
    app._get_config = lambda: NS(operation_template='empty')
    app.round_success = Mock(return_value='ok')
    app.round_fail = Mock(return_value='fail')
    loader = Mock()
    loader.load_yaml_config.return_value = {'operations': [{'op_name': '等待秒数', 'data': ['.2']}]}
    loader.return_value.load_template_for_operation.return_value = []
    monkeypatch.setattr(commands, 'ConditionalOperatorLoader', loader)
    assert app.load_op() == 'fail'
    assert app.round_fail.call_args.args[0]


def test_no_actions_in_execution_is_safe():
    app = object.__new__(commands.OperationDebugApp)
    app.ops, app.op_idx = [], 0
    app.round_fail = Mock(return_value='fail')
    assert app.run_operations() == 'fail'


@pytest.mark.parametrize('outcome', ['ok', 'rejected', 'skipped', 'exception'])
def test_debug_actions_do_not_repeat_failed_commands(monkeypatch, outcome):
    from zzz_od.auto_battle.auto_battle_context import BattleActionCounts

    counts = BattleActionCounts()
    app = object.__new__(commands.OperationDebugApp)
    app.ctx = NS(auto_battle_context=NS(action_counts=counts))
    app.round_success = Mock(return_value='ok')
    app.round_fail = Mock(return_value='fail')
    app._get_config = lambda: NS(repeat_enabled=False)
    app._held = set()
    monkeypatch.setattr(commands.ZApplication, 'after_operation_done', lambda self, result: None)

    def run():
        if outcome == 'exception':
            raise RuntimeError
        if outcome == 'rejected':
            return False
        counts.add('normal_attack', outcome != 'skipped')

    op = Mock(async_op=True, op_name='普通攻击')
    op.execute.side_effect = run
    app.ops, app.op_idx = [op], 0
    assert app.run_operations() == ('ok' if outcome == 'ok' else 'fail')
    assert app.op_idx == (1 if outcome == 'ok' else 0)
    op.execute.assert_called_once()
    if outcome == 'ok':
        app.handle_pause()
        op.stop.assert_called_once()
    app.after_operation_done(None)
    op.stop.assert_called_once()


def test_no_shortcut_does_not_listen_or_retain_game_frames(helper):
    helper.config.key_save = ''
    assert helper.init_context() == 'ok'
    helper.ctx.listen_event.assert_not_called()
    assert sample(helper, 1) == 'wait'
    assert not helper.screenshot_cache
