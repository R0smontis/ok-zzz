"""Mixed portals captured during the live task-force navigation failure."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from onedragon.yolo.detect_utils import DetectClass, DetectObjectResult, DetectFrameResult
from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import LostVoidContext
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import LostVoidMoveByDet, MoveTargetWrapper, LostVoidStuckState
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import LostVoidRunLevel
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import LostVoidRegionType


def target(x, name):
    return DetectObjectResult([x,240,x+45,285], .9, DetectClass(5,name))


def test_mixed_challenge_store_remains_navigable_after_store_visit():
    lost = object.__new__(LostVoidContext)
    lost.had_interacted_ophelia_on_current_level = False
    lost.challenge_config = SimpleNamespace(region_type_priority=['挑战-无伤','邦布商店'])
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(lost_void=lost)
    op.ignore_entry_list = ['邦布商店']
    op.last_target_result = None
    frame = DetectFrameResult(np.zeros((1080,1920,3),np.uint8),
        [target(1515,'0005-挑战-无伤'),target(1565,'0010-邦布商店')],100)
    result = op.get_entry_target(frame)
    assert result is not None and result.merge_parent is None
    assert result.target_name_list == ['挑战-无伤','邦布商店']
    assert result.leftest_target_name == '挑战-无伤'
    assert (result.entire_rect.x1,result.entire_rect.x2) == (1515,1610)


def test_completed_shop_does_not_hide_standalone_portal_from_level_navigation(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level as source
    frame = DetectFrameResult(np.zeros((1080,1920,3),np.uint8),
        [target(1000, '0010-邦布商店')], 100)
    detector = SimpleNamespace(is_frame_with_all=lambda _: (False, False, True))
    lost = SimpleNamespace(in_normal_world=lambda _: True,
        check_battle_encounter=lambda *_: False, priority_updated=True,
        detector=detector, detect_to_go=Mock(return_value=frame))
    op = object.__new__(LostVoidRunLevel)
    op.ctx = SimpleNamespace(lost_void=lost, controller=SimpleNamespace(background_mode=True))
    op.last_screenshot, op.last_screenshot_time = frame.raw_image, 100
    op.operation_start_time = 99
    op.boss_pre_battle = False
    op.attempt_start_time = 0
    op.region_type = LostVoidRegionType.COMBAT_RESONIUM
    op.had_been_list = ['邦布商店']
    op.stuck_state = LostVoidStuckState()
    op._after_round_wait = lambda **_: None
    movement = Mock(return_value=SimpleNamespace(execute=lambda: SimpleNamespace(
        success=True, status=LostVoidMoveByDet.STATUS_ARRIVAL, data='邦布商店')))
    monkeypatch.setattr(source, 'LostVoidMoveByDet', movement)
    result = op.non_battle_check()
    assert result.is_success and result.status == 'xxxx-入口'
    assert lost.detect_to_go.call_args.kwargs.get('ignore_list') is None
    assert movement.call_args.kwargs.get('ignore_entry_list') is None


def test_three_adjacent_icons_merge_once_without_cycles_or_duplicates():
    items = [MoveTargetWrapper(target(100+i*50,f'{i:04d}-区域{i}')) for i in range(3)]
    for first in items:
        for second in items:
            if first is not second:
                first.merge_another_target(second)
    roots = [x for x in items if x.merge_parent is None]
    assert len(roots) == 1
    assert roots[0].target_name_list == ['区域0','区域1','区域2']
    assert roots[0].entire_rect.x2 == 245
    assert not roots[0].merge_another_target(roots[0])


def test_acknowledged_room_restart_resets_deadline_and_interaction_memory(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level as source
    op = object.__new__(LostVoidRunLevel)
    op.ctx = SimpleNamespace(lost_void=SimpleNamespace(completed_npc_names={'奥菲莉亚'},
        had_interacted_ophelia_on_current_level=True))
    op.restart_count = 0
    op.operation_start_time = 1
    op.nothing_times = 49
    op.had_been_list = ['邦布商店']
    op.interacted_target_key_list = ['感叹号:奥菲莉亚']
    op.repeated_interact_counts = {'奥菲莉亚':3}
    op.locked_interact_target = object()
    op.ao_fei_li_ya_talked = True
    op.entry_gear_name_list = ['[携游]敕令玄幡']
    op.entry_gear_repeat_times, op.entry_gear_interact_done, op.entry_door_block_times = 2, True, 3
    op.region_type = LostVoidRegionType.BOSS
    op._after_round_wait = lambda **_: None
    monkeypatch.setattr(source.time,'time',lambda:1000)
    monkeypatch.setattr(source,'RestartInBattle',Mock(return_value=SimpleNamespace(
        execute=lambda:SimpleNamespace(success=True))))
    assert op.handle_find_target_fail().status == '准备重试'
    assert op.attempt_start_time == 1000 and op.operation_start_time == 1
    assert not op.entry_gear_name_list and op.entry_gear_repeat_times == 0 and op.entry_door_block_times == 0
    assert op.restart_count == 1 and op.boss_pre_battle
    assert not op.had_been_list and not op.interacted_target_key_list and not op.repeated_interact_counts
    assert not op.ctx.lost_void.completed_npc_names
    assert not op.ctx.lost_void.had_interacted_ophelia_on_current_level


def test_failed_restart_keeps_original_deadline(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level as source
    op = object.__new__(LostVoidRunLevel)
    op.ctx = object()
    op.restart_count = 0
    op.region_type = LostVoidRegionType.BOSS
    op.attempt_start_time = 5
    op._after_round_wait = lambda **_: None
    monkeypatch.setattr(source,'RestartInBattle',Mock(return_value=SimpleNamespace(
        execute=lambda:SimpleNamespace(success=False,status='未核验重新开始'))))
    assert op.handle_find_target_fail().is_fail
    assert op.attempt_start_time == 5


def test_friendly_talk_interact_timeout_skips_marker_instead_of_restarting(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level as source
    op = object.__new__(LostVoidRunLevel)
    op.ctx = object()
    op.region_type = LostVoidRegionType.FRIENDLY_TALK
    op.interact_target = SimpleNamespace(is_exclamation=True)
    op.had_been_list = []
    op.attempt_start_time = 5
    op.nothing_times = 12
    op.stuck_state = LostVoidStuckState()
    op._after_round_wait = lambda **_: None
    monkeypatch.setattr(source.time, 'time', lambda: 1000)
    monkeypatch.setattr(source, 'RestartInBattle', Mock(side_effect=AssertionError(
        'A friendly-talk room is not a battle restart screen')))

    result = op.handle_find_target_fail()

    assert result.status == '准备重试'
    assert op.had_been_list == ['感叹号']
    assert op.attempt_start_time == 1000
    assert op.nothing_times == 0
    assert op.stuck_state.stuck_times == 0


def test_static_chosen_target_triggers_escape_despite_peripheral_flicker(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source
    op=object.__new__(LostVoidMoveByDet)
    op.ctx=SimpleNamespace(controller=Mock())
    op._after_round_wait=lambda **_:None
    op.stuck_state=LostVoidStuckState()
    op.last_target_result=MoveTargetWrapper(target(900,'0003-战斗-武备'))
    op._reset_stuck_status()
    clock=[100]
    monkeypatch.setattr(source.time,'time',lambda:clock[0])
    for i in range(7):
        clock[0]=100+i
        chosen=target(900+i%2,'0003-战斗-武备')
        objects=[chosen]+([target(1400,'0012-战斗-道中危机')] if i%2 else [])
        frame=DetectFrameResult(np.zeros((1080,1920,3),np.uint8),objects,clock[0])
        result=op.check_stuck(frame,MoveTargetWrapper(chosen))
        if i<6:assert result is None
    assert result.status == '尝试脱困'
    assert op.stuck_state.stuck_times == 1
    op.ctx.controller.stop_moving_forward.assert_called_once()


def test_approaching_target_does_not_trigger_static_escape(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source
    op=object.__new__(LostVoidMoveByDet)
    op.ctx=SimpleNamespace(controller=Mock())
    op.stuck_state=LostVoidStuckState()
    op.last_target_result=MoveTargetWrapper(target(900,'0003-战斗-武备'))
    op._reset_stuck_status()
    clock=[100]
    monkeypatch.setattr(source.time,'time',lambda:clock[0])
    for i in range(20):
        clock[0]=100+i
        chosen=target(900+20*i,'0003-战斗-武备')
        frame=DetectFrameResult(np.zeros((1080,1920,3),np.uint8),[chosen],clock[0])
        assert op.check_stuck(frame,MoveTargetWrapper(chosen)) is None
    assert op.stuck_state.stuck_times == 0
    op.ctx.controller.stop_moving_forward.assert_not_called()


def test_friendly_table_replay_escapes_even_as_npc_markers_swap(monkeypatch):
    import json
    from pathlib import Path
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source

    # 23:11:10–23:12:28 桌边停留画面，每秒最后一帧经仓库模型重放，仅保留检测框。
    path = Path(__file__).parent / 'fixtures/lost_void/friendly_desk_markers.json'
    frames = json.loads(path.read_text(encoding='utf8'))
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(controller=Mock(standard_width=1920))
    op.target_type = source.LostVoidDetector.CLASS_INTERACT
    op.stuck_state = LostVoidStuckState()
    op._after_round_wait = lambda **_: None
    op._reset_stuck_status()
    clock = [0]
    monkeypatch.setattr(source.time, 'time', lambda: clock[0])
    op.last_target_result = None
    for second, (_, boxes) in enumerate(frames):
        clock[0] = second
        objects = [DetectObjectResult(box, .9, DetectClass(0, op.target_type)) for box in boxes]
        chosen = MoveTargetWrapper(min(objects, key=lambda o: o.x1))
        frame = DetectFrameResult(None, objects, second)
        result = op.check_stuck(frame, chosen)
        op.last_target_result = chosen
        if result is not None:
            break
    assert result is not None and result.status == '尝试脱困'
    assert 6 <= second <= 9
    op.ctx.controller.stop_moving_forward.assert_called_once()


def test_interaction_turns_while_approaching_are_not_a_stall():
    from onedragon.base.geometry.rectangle import Rect
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import LostVoidDetector
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(controller=Mock(standard_width=1920))
    op.target_type = LostVoidDetector.CLASS_INTERACT
    for i in range(20):
        x, size = (750 if i % 2 else 1150), 30 + i * 3
        assert not op._interact_oscillating(Rect(x, 300, x + size, 300 + size), i)


def test_region_badge_does_not_become_a_distance_target():
    import numpy as np
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import LostVoidDetector
    detector = object.__new__(LostVoidDetector)
    frame = np.full((1080, 1920, 3), 241, dtype=np.uint8)
    masked = detector.mask_battle_avatars(frame)
    # 01:22:16 和 01:22:17 的错误距离框。
    assert not masked[50:110, 1775:1835].any()
    assert not masked[50:100, 180:730].any()
    assert (masked[125:186, 1775:1835] == 241).all()
    assert (frame == 241).all()


def test_friendly_pillar_uses_other_visible_talk_marker_to_choose_side():
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import LostVoidDetector
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(controller=Mock(standard_width=1920))
    op.target_type = LostVoidDetector.CLASS_INTERACT
    op.current_region = LostVoidRegionType.FRIENDLY_TALK
    op._after_round_wait = lambda **_: None
    # 01:12:09，右侧标志前有立柱。右移会进入墙角，左侧为道路。另测镜像情况。
    for mirror in (False, True):
        op.ctx.controller.reset_mock()
        op.stuck_state = LostVoidStuckState()
        op._reset_stuck_status()
        boxes = [[888, 397, 940, 447], [496, 394, 549, 445]]
        if mirror:
            boxes = [[1920-x2, y1, 1920-x1, y2] for x1, y1, x2, y2 in boxes]
        objects = [DetectObjectResult(b, .9, DetectClass(0, op.target_type)) for b in boxes]
        chosen = MoveTargetWrapper(objects[0])
        op.last_target_result = chosen
        frame = DetectFrameResult(None, objects, 0)
        for _ in range(25):
            result = op.check_stuck(frame, chosen)
            if result is not None:
                break
        assert result.status == '尝试脱困'
        assert op.get_out_of_stuck().status == LostVoidMoveByDet.STATUS_NEED_DETECT
        first = op.ctx.controller.move_d if mirror else op.ctx.controller.move_a
        first.assert_called_once()
        op.stuck_state.stuck_times += 1
        assert op.get_out_of_stuck().status == LostVoidMoveByDet.STATUS_NEED_DETECT
        op.ctx.controller.move_a.assert_called_once()
        op.ctx.controller.move_d.assert_called_once()
        op.ctx.controller.normal_attack.assert_not_called()


def test_friendly_table_goes_around_then_acquires_a_fresh_target(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source
    monkeypatch.setattr(source.auto_battle_utils, 'switch_to_best_agent_for_moving', lambda *_: None)
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(controller=Mock(), auto_battle_context=Mock())
    op.ctx.auto_battle_context.is_normal_attack_btn_available.return_value = False
    op.target_type = source.LostVoidDetector.CLASS_INTERACT
    op.current_region = LostVoidRegionType.FRIENDLY_TALK
    op.last_screenshot = None
    op.stuck_state = LostVoidStuckState(stuck_times=1)
    op._after_round_wait = lambda **_: None
    assert op.get_out_of_stuck().status == LostVoidMoveByDet.STATUS_NEED_DETECT
    op.ctx.controller.move_d.assert_called_once()
    op.stuck_state.stuck_times += 1
    assert op.get_out_of_stuck().status == LostVoidMoveByDet.STATUS_NEED_DETECT
    op.ctx.controller.move_a.assert_called_once()
    op.ctx.controller.move_w.assert_not_called()


def test_momentary_door_occlusion_rechecks_and_honors_higher_priority(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source
    op = object.__new__(LostVoidMoveByDet)
    lost = Mock()
    lost.check_battle_encounter.return_value = False
    op.ctx = SimpleNamespace(controller=Mock(background_mode=True), lost_void=lost)
    op.target_type = source.LostVoidDetector.CLASS_ENTRY
    op.last_screenshot, op.last_screenshot_time = None, 1
    op.ignore_entry_list, op.last_target_result = [], None
    op._entry_missing_since = None
    op._after_round_wait = lambda **_: None
    op.check_interact_stop = Mock(return_value=False)
    op.get_move_target = Mock(return_value=None)
    empty = DetectFrameResult(None, [], 0)
    other = DetectFrameResult(None, [target(926, source.LostVoidDetector.CLASS_INTERACT)], .1)
    lost.detect_to_go.side_effect = [empty, other, empty, empty]
    monkeypatch.setattr(source, 'time', SimpleNamespace(monotonic=Mock(side_effect=[0, .5, .61])))
    assert op.turn_at_first().status == '复核入口标记'
    assert op.turn_at_first().status == op.STATUS_NEED_DETECT
    assert op.turn_at_first().status == '复核入口标记'
    assert op.turn_at_first().status == op.STATUS_NO_FOUND
    op.ctx.controller.turn_by_distance.assert_not_called()


def test_reacquired_door_prevents_blind_turn_after_combat_check(monkeypatch):
    import zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det as source
    op = object.__new__(LostVoidMoveByDet)
    lost = Mock()
    lost.check_battle_encounter_in_period.return_value = False
    op.ctx = SimpleNamespace(controller=Mock(background_mode=True), lost_void=lost)
    op.target_type = source.LostVoidDetector.CLASS_ENTRY
    op.last_screenshot, op.last_screenshot_time = None, 1
    op.ignore_entry_list, op.last_target_result = [], None
    op.no_target_handle_times = 0
    op.stop_when_interact, op.stop_when_disappear = True, False
    op._after_round_wait = lambda **_: None
    op.screenshot = Mock()
    op.check_interact_stop = Mock(return_value=False)
    door = target(973, '0011-挚交会谈')
    lost.detect_to_go.return_value = DetectFrameResult(None, [door], 2)
    lost.had_interacted_ophelia_on_current_level = False
    lost.get_entry_by_priority.side_effect = lambda options, _: options[0]
    monkeypatch.setattr(source, 'time', SimpleNamespace(sleep=Mock()))
    assert op.handle_no_target().status == op.STATUS_CONTINUE
    assert op.screenshot.call_count == 2
    op.ctx.controller.turn_by_distance.assert_not_called()
    op.ctx.controller.move_w.assert_not_called()


def test_task_force_opening_rejects_weapon_icons_and_preserves_actual_doors():
    from pathlib import Path
    screen = np.zeros((1080, 1920, 3), np.uint8)
    marks = [target(50, '0000-感叹号'), target(155, '0001-距离')]
    with np.load(Path(__file__).parent / 'fixtures/lost_void/tf_opening_icons.npz') as samples:
        for key, x, label in [('lei', 400, '0003-战斗-武备'), ('gear_agent', 700, '0013-战斗-终结之役'),
                              ('far_door', 1000, '0002-战斗-鸣徽'), ('near_door', 1300, '0002-战斗-鸣徽')]:
            patch = samples[key]
            h, w = patch.shape[0] // 2, patch.shape[1] // 2
            screen[300:300+2*h, x-w:x+w] = patch
            marks.append(DetectObjectResult([x-w//2, 300-h, x-w//2+w, 300], .9, DetectClass(3, label)))
    frame = DetectFrameResult(screen, marks, 123.)
    lv = object.__new__(LostVoidContext)
    lv.detector = Mock()
    lv.detector.run.return_value = frame
    lv.ctx = SimpleNamespace(controller=SimpleNamespace(background_mode=True), lost_void=lv)
    lv.mission_name, lv.in_start_room = '特遣调查', True
    assert lv.detect_to_go(screen, 123.).results == marks[:2] + marks[4:]
    assert len(marks) == 6
    lv.in_start_room = False
    assert lv.detect_to_go(screen, 123.) is frame
    lv.in_start_room, lv.mission_name = True, '矩阵行动'
    assert lv.detect_to_go(screen, 123.) is frame
    lv.mission_name = '特遣调查'
    lv.ctx.controller.background_mode = False
    assert lv.detect_to_go(screen, 123.) is frame


def test_task_force_barrier_recovery_avoids_locking_onto_training_dummy():
    from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import LostVoidDetector
    op = object.__new__(LostVoidMoveByDet)
    op.ctx = SimpleNamespace(controller=Mock(), lost_void=SimpleNamespace(task_force_opening=True))
    op.target_type = LostVoidDetector.CLASS_ENTRY
    op.current_region = LostVoidRegionType.ENTRY
    op._after_round_wait = lambda **_: None
    op.stuck_state = LostVoidStuckState(stuck_times=1)
    assert op.get_out_of_stuck().status == op.STATUS_NEED_DETECT
    op.ctx.controller.move_d.assert_called_once()
    op.stuck_state.stuck_times = 2
    assert op.get_out_of_stuck().status == op.STATUS_NEED_DETECT
    op.ctx.controller.move_a.assert_called_once()
    op.ctx.controller.normal_attack.assert_not_called()


def test_shop_door_is_not_the_vendor_after_leaving_the_menu():
    from pathlib import Path
    screen = np.zeros((1080, 1920, 3), np.uint8)
    marks = [target(80, '0000-感叹号'), target(155, '0001-距离'), target(270, '0005-挑战-无伤')]
    with np.load(Path(__file__).parent / 'fixtures/lost_void/store_signs.npz') as samples:
        for x, key in [(350, 'portal'), (700, 'counter'), (1100, 'near_counter')]:
            panel = samples[key]
            h, w = panel.shape[0] // 2, panel.shape[1] // 2
            screen[300:300+2*h, x-w:x+w] = panel
            marks.append(DetectObjectResult([x-w//2, 300-h, x-w//2+w, 300], .9, DetectClass(10, '0010-邦布商店')))
    frame = DetectFrameResult(screen, marks, 70.)
    lv = object.__new__(LostVoidContext)
    lv.detector = Mock()
    lv.detector.run.return_value = frame
    lv.ctx = SimpleNamespace(controller=SimpleNamespace(background_mode=True), lost_void=lv)
    lv.in_start_room = False
    assert lv.detect_to_go(screen, 70.).results == marks[:4]
    assert len(frame.results) == 6
    lv.ctx.controller.background_mode = False
    assert lv.detect_to_go(screen, 70.) is frame
