"""Directional ultimate selection, real templates and guarded recorder inputs only."""
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from onedragon.base.conditional_operation.operation_def import OperationDef
from onedragon.base.conditional_operation.state_recorder import StateRecord
from onedragon.base.controller.input_guard import execution_input_guard
from src.runtime.frame_geometry import FrameGeometry
from test_runtime_interactions import initialized_assistant, task_factory  # noqa: F401
from test_skill_release import skills  # noqa: F401
from zzz_od.auto_battle.atomic_op.directional_ultimate import AtomicDirectionalUltimate
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.auto_battle.battle_presence import has_directional_ultimate_wheel


def wheel_frame(source_size=(1920, 1080), missing=None):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    geometry = FrameGeometry(*source_size)
    sx, sy = geometry.ui_scale
    for name, (x, y) in {'up': (1506, 682), 'down': (1506, 862),
                         'left': (1418, 772), 'right': (1594, 772)}.items():
        if name == missing:
            continue
        x, y = geometry.ui_point(x, y, anchor=(1920, 1080))
        cv2.ellipse(frame, (round(x), round(y)), (round(45*sx), round(45*sy)),
                    0, 0, 360, (180, 180, 180), 3)
    return frame


@pytest.mark.parametrize('source_size', [(1920, 1080), (3840, 2160), (3024, 1898)])
@pytest.mark.parametrize('missing', [None, 'up', 'down', 'left', 'right'])
def test_directional_wheel_requires_all_four_spatially_aligned_branches(source_size, missing):
    assert has_directional_ultimate_wheel(wheel_frame(source_size, missing), source_size) == (missing is None)


@pytest.mark.parametrize('name', ['world-no-dialogue', 'chapter-preview-no-dialogue',
                                  'story-central-numbered-choice', 'story-skip-confirm-pad'])
def test_other_game_interfaces_are_not_ultimate_wheels(name):
    frame = cv2.imread(str(Path(__file__).parent / 'fixtures/dialogue' / f'{name}.png'))
    assert not has_directional_ultimate_wheel(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))


@pytest.mark.parametrize('merged', [True, False])
@pytest.mark.parametrize('forced', [True, False])
@pytest.mark.parametrize('buff_age,expected', [(None, '下'), (100, '上'), (201, '下')])
def test_real_pyrois_template_selects_ultimate_branch(skills, merged, forced, buff_age, expected):
    battle, _, _ = skills
    op = AutoBattleOperator(battle, 'auto_battle', '全配队通用', read_from_merged=merged)
    battle.auto_op = op
    op.init()
    now = time.time()
    states = [StateRecord('前台-佩洛伊斯', now), StateRecord('前台-强攻', now),
              StateRecord('按键可用-普通攻击', now), StateRecord('佩洛伊斯-终结技可用', now)]
    if forced:
        states.append(StateRecord('自定义-终结技被强制释放', now))
    if buff_age is not None:
        states.append(StateRecord('自定义-佩洛伊斯-buff', now-buff_age))
    battle.state_record_service.batch_update_states(states)
    selected = op.normal_scene.match_execution(now).op_list
    assert len(selected) == 1 and isinstance(selected[0], AtomicDirectionalUltimate)
    assert selected[0].direction == expected


@pytest.mark.parametrize('template', ['全配队通用', '专属配队-克拉蕾-洛克茜',
                                     '击破站场-强攻速切', '强攻站场-击破支援速切', '自动守护'])
def test_bundled_pyrois_handler_dispatches_forced_directional_ultimate(skills, template):
    battle, _, _ = skills
    op = AutoBattleOperator(battle, 'auto_battle', template)
    battle.auto_op = op
    op.init()
    now = time.time()
    battle.state_record_service.batch_update_states([
        StateRecord('前台-佩洛伊斯', now), StateRecord('前台-强攻', now),
        StateRecord('按键可用-普通攻击', now), StateRecord('自定义-终结技被强制释放', now)])
    def role_handlers(handlers):
        for handler in handlers:
            if handler.states == '[前台-佩洛伊斯]':
                yield handler
            yield from role_handlers(handler.sub_handlers)

    handlers = [handler for scene in op.scenes for handler in role_handlers(scene.handlers)]
    assert handlers
    for handler in handlers:
        selected = handler.match_execution(now).op_list
        assert len(selected) == 1 and isinstance(selected[0], AtomicDirectionalUltimate)
        assert selected[0].direction == '下'


class StepClock:
    def __init__(self, op, monkeypatch, step):
        self.op, self.step = op, step
        self.now = 1000.0
        monkeypatch.setattr('zzz_od.auto_battle.atomic_op.directional_ultimate.time',
                            SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now))
        monkeypatch.setattr(op._stop_event, 'wait', self.wait)

    def wait(self, timeout):
        self.now += timeout
        self.step(self.now)
        return self.op._stop_event.is_set()


@pytest.mark.parametrize('direction', ['上', '下'])
@pytest.mark.parametrize('backend', ['keyboard', 'xbox', 'ds4'])
def test_ultimate_selects_direction_then_records_cast(skills, monkeypatch, direction, backend):
    battle, ctx, recorder = skills
    monkeypatch.setattr(ctx.controller, 'battle_action_guard', None)
    monkeypatch.setattr(ctx.controller, 'action_keys', ctx.game_config.get_action_keys(backend))
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': [direction]}))
    wheel, blank = wheel_frame(), np.zeros((1080, 1920, 3), np.uint8)
    selected_at = [None]

    def step(now):
        if op._selected:
            if selected_at[0] is None:
                selected_at[0] = now
            op.observe(blank, now, attack_hud=now-selected_at[0] > .2)
        else:
            op.observe(wheel, now, attack_hud=False)

    StepClock(op, monkeypatch, step)
    op.execute()
    keys = ctx.game_config.get_action_keys(backend)
    direction_key = keys['move_w' if direction == '上' else 'move_s']
    assert recorder.events == [('tap', keys['ultimate']), ('press', direction_key), ('release', direction_key)]
    buff = battle.state_record_service.get_state_recorder('自定义-佩洛伊斯-buff')
    assert (buff.last_record_time > 0) == (direction == '下')
    assert battle.directional_ultimate is None


@pytest.mark.parametrize('reason', ['no_wheel', 'stale_frame', 'stopped', 'disabled', 'cancelled', 'stuck_wheel'])
def test_selection_failure_never_records_buff_and_stops_inputs(skills, monkeypatch, reason):
    battle, ctx, recorder = skills
    monkeypatch.setattr(ctx.controller, 'battle_action_guard', None)
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']}))
    wheel, blank = wheel_frame(), np.zeros((1080, 1920, 3), np.uint8)
    allowed = [True]

    def step(now):
        if reason == 'stopped':
            op.stop()
        elif reason == 'disabled':
            battle.auto_ultimate_enabled = False
        elif reason == 'cancelled':
            allowed[0] = False
        else:
            stamp = now-1 if reason == 'stale_frame' else now
            op.observe(blank if reason == 'no_wheel' else wheel, stamp, False)

    clock = StepClock(op, monkeypatch, step)
    token = execution_input_guard.set(lambda: allowed[0])
    try:
        op.execute()
    finally:
        execution_input_guard.reset(token)
    direction_key = ctx.game_config.get_action_keys('keyboard')['move_s']
    presses = recorder.events.count(('press', direction_key))
    assert presses == (4 if reason == 'stuck_wheel' else 0)
    assert clock.now <= 1006.03
    assert battle.state_record_service.get_state_recorder('自定义-佩洛伊斯-buff').last_record_time <= 0
    assert battle.directional_ultimate is None
    assert recorder.events[-1] == ('release', direction_key)


def test_disabled_ultimate_never_opens_wheel(skills):
    battle, _, recorder = skills
    battle.auto_ultimate_enabled = False
    AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']})).execute()
    assert recorder.events == []
    assert battle.directional_ultimate is None


def test_resident_keeps_only_pending_direction_operation_across_hud_loss(initialized_assistant):
    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.return_value = '敌人血条'
    task.run()
    battle = ctx.auto_battle_context
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']}))
    battle.directional_ultimate = op
    op._deadline = time.monotonic() + 6
    old_guard, deadline = task._make_input_guard(), task._input_until
    frames[0] = wheel_frame()
    battle.is_normal_attack_btn_available.return_value = False
    task.run()
    assert task._input_phase == 'ultimate' and old_guard()
    assert task._input_until == deadline
    assert task._action_allowed('move_s')
    assert not any(task._action_allowed(a) for a in ('normal_attack', 'ultimate', 'move_w',
                                                    'switch_next', 'dodge', 'turn', 'chain_left'))
    battle.stop_actions.assert_not_called()
    ctx.controller.btn_controller.reset.assert_not_called()
    frames[0] = np.zeros_like(frames[0])
    task.run()
    assert not task._action_allowed('move_s')
    op._deadline = time.monotonic()-1
    task.run()
    assert task._input_phase == 'idle' and not old_guard()
    battle.stop_actions.assert_called_once()
    ctx.controller.btn_controller.reset.assert_called_once()


@pytest.mark.parametrize('reason', ['expired_burst', 'stale_capture', 'disabled', 'wrong_window'])
def test_ultimate_phase_cannot_extend_input_permissions(initialized_assistant, reason):
    task, ctx, frames, presence = initialized_assistant()
    task._watchdog_stop.set()
    presence.return_value = '敌人血条'
    task.run()
    battle = ctx.auto_battle_context
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']}))
    battle.directional_ultimate = op
    op._deadline = time.monotonic()+6
    frames[0] = wheel_frame()
    battle.is_normal_attack_btn_available.return_value = False
    task.run()
    assert task._action_allowed('move_s')
    if reason == 'expired_burst':
        task._input_until = time.monotonic()-1
    elif reason == 'stale_capture':
        task._last_frame_seen = time.monotonic()-1
    elif reason == 'disabled':
        battle.auto_ultimate_enabled = False
    else:
        task._engine_hwnd = 999
    assert not task._input_allowed() and not task._action_allowed('move_s')


def test_completion_is_observed_by_scripted_battle_context(skills):
    battle, _, _ = skills
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']}))
    op._deadline = time.monotonic()+6
    battle.directional_ultimate = op
    op.observe = Mock(wraps=op.observe)
    frame = wheel_frame()
    battle.check_battle_state(frame, time.time(), sync=True, attack_hud_visible=False,
                              chain_ui_visible=False)
    op.observe.assert_called_once()
    assert op.allows('move_s') and not op.allows('ultimate')


def test_return_to_hud_without_cast_does_not_record_buff(skills, monkeypatch):
    battle, ctx, recorder = skills
    monkeypatch.setattr(ctx.controller, 'battle_action_guard', None)
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['下']}))
    wheel, blank = wheel_frame(), np.zeros((1080, 1920, 3), np.uint8)

    def step(now):
        op.observe(blank if op._selected else wheel, now, attack_hud=op._selected)

    StepClock(op, monkeypatch, step)
    op.execute()
    assert recorder.events.count(('press', ctx.game_config.get_action_keys('keyboard')['move_s'])) == 1
    assert battle.state_record_service.get_state_recorder('自定义-佩洛伊斯-buff').last_record_time <= 0


def test_expired_and_out_of_order_wheel_frames_cannot_authorize_directions(skills, monkeypatch):
    battle, _, _ = skills
    op = AtomicDirectionalUltimate(battle, OperationDef({'data': ['上']}))
    clock = [1000.0]
    monkeypatch.setattr('zzz_od.auto_battle.atomic_op.directional_ultimate.time',
                        SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0]))
    op._deadline = 1006
    op.observe(wheel_frame(), 1000, False)
    assert op.allows('move_w')
    clock[0] = 1000.3
    assert not op.allows('move_w')
    blank = np.zeros((1080, 1920, 3), np.uint8)
    op.observe(blank, clock[0], False)
    op.observe(wheel_frame(), 1000.2, False)
    assert not op.allows('move_w')
