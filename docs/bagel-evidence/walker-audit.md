<!-- 原始位置：/d/Temp/bagel_live/walker-audit.md（仓库外，2026-11-25 复制进仓库；文中行号是当天的状态，改代码后需重新对照） -->
<!-- 内容：BagelRouteWalker 15 个节点、每帧截图时序、游标与跳过机制、STATUS 出口与 app 映射的只读审计。 -->

# Bagel route walker — wiring audit (read-only)

Read-only inspection of `D:/ok-zzz-dev` on 2026-11-25, Git Bash, no repo writes.
`bagel_app.py`, `operation/*.py` and `src/navigation/bagel.py` are being edited by another worker;
**all line numbers below are the state read at audit time** — re-anchor before patching.

`[INFERENCE]` marks conclusions not directly readable. Everything else is quoted from the file named.

---

## A. Walker node graph

`route_walker.py` defines **15** `@operation_node` methods. Start node is **出生点识别**
(`route_walker.py:883`, `@operation_node(name='出生点识别', is_start_node=True)`).

Decorator defaults that matter: `operation_node(..., screenshot_before_round=True)` (`operation_node.py:25, 85`),
`node_from(from_name, success=True, status=None, ignore_status=True)` (`operation_edge.py:68-73`);
with `status=None` the edge is a **fallback that fires on any status** as long as `success` matches
(`operation_edge.py:40-44`, `_get_next_node` at `operation.py:577-604`).

| # | node (`name=`) | method:line | incoming `@node_from` (success flag unless noted) | what it does |
|---|---|---|---|---|
| 1 | 出生点识别 | `anchor` 884 (deco 883) | — (start) | locate once/frame, confirm same spawn 2 frames (`SPAWN_CONFIRM_FRAMES=2`), ≤10 s, then pick route snapshot |
| 2 | 点调度 | `dispatch` 993 (deco 992, `mute=True`) | 游标推进/`已推进` (987); 导航移动/`已到点` (988); 导航移动/`跳过此点` (989); 碎步移动/`跳过此点` (990); 进出电梯/`已离开电梯` (991) | read `_current_point()`; map kind → `下一格是途径点` / `下一格是箱类` / `下一格是电梯` / `路线走完` (999-1002) |
| 3 | 现场交互判断 | `check_surroundings` 1008 (deco 1007) | 点调度/`路线走完` (1004); 导航移动/`路线走完` (1005); 碎步移动/`路线走完` (1006) | stop, look for a fresh prompt at route end, ignore green-check and card readers (1010-1034) |
| 4 | 现场交互 | `interact_nearby` 1049 (deco 1048) | 现场交互判断/`现场有交互物` (1047) | latch `current_kind` once, then `_interact_by_kind` (1051-1055) |
| 5 | 路线结束 | `finish_route` 1059 (deco 1058) | 现场交互判断/`现场无交互物` (1057) | log + `round_success(self.STATUS_DONE)` (1061-1062) |
| 6 | 导航移动 | `navigate` 1069 (deco 1068, `mute=True`) | 出生点识别/`已锚定` (1066); 点调度/`下一格是途径点` (1067) | `return self._move_toward()` (1076) |
| 7 | 碎步移动 | `small_step` 1082 (deco 1081, `mute=True`) | 点调度/`下一格是箱类` (1078); 按类型交互/`刷卡提示消失` (1079); 按类型交互/`机械保险箱提示消失` (1080) | also `return self._move_toward()` (1086) |
| 8 | 进出电梯 | `elevator` 1090 (deco 1089) | 点调度/`下一格是电梯` (1088) | 4-phase elevator state machine (enter → option → click → exit), 1101-1110 |
| 9 | 按类型交互 | `interact` 1233 (deco 1232) | 碎步移动/`提示已出现` (1230); 导航移动/`提示已出现` (1231) | dispatch by `current_kind` to unlock/hold/press-F (1239-1247) |
| 10 | 收集入箱 | `collect` 1869 (deco 1868) | 按类型交互/`电子保险箱已解锁`,`机械保险箱已打开`,`面板已打开` (1862-1864); 现场交互/same three (1865-1867) | run `BagelStoreSafe`, return `已入箱` or `STATUS_FAIL_SURVEY` |
| 11 | 拾取剩余 | `pick_all_rest` 1883 (deco 1882) | 收集入箱/`已入箱` (1881) | one "全部拾取" F tap, poll result slots, ≤`PICK_ALL_MAX_WAIT` |
| 12 | 容器内整理背包 | `organize_in_panel` 1911 (deco 1909-1910, `screenshot_before_round=False`) | 拾取剩余 — **no status** (1909, fallback) | organize in the search panel only if `organize_backpack and _is_last_container()` |
| 13 | 关闭面板 | `close_panel` 1934 (deco 1933) | 容器内整理背包 — **no status** (1932, fallback) | `BagelCloseSearch`, then read HUD survey |
| 14 | 失败前补读收益 | `read_survey_before_fail` 1959 (deco 1958) | 收集入箱 `success=False` `status=STATUS_FAIL_SURVEY` (1956); 关闭面板 `success=False` `status=STATUS_FAIL_SURVEY` (1957) | re-read HUD survey twice-stable, then re-fail with the original reason (`_finish_fail` 1991-2001) |
| 15 | 游标推进 | `advance` 2007 (deco 2006) | 按类型交互/`已完成` (2003); 现场交互/`已完成` (2004); 关闭面板/`已关闭面板` (2005) | pick leftover in place, then `_enter_point(cursor+1)` + `已推进` (2024-2025) |

All edges above are `success=True` unless stated. Note `拾取剩余 → 容器内整理背包` and
`容器内整理背包 → 关闭面板` are status-less fallbacks, so any success status flows through.

---

## B. Per-round frame access

**The screenshot is taken by the framework, once per round, just before the node method**

`operation.py:552-553`:
```
            if self._current_node.screenshot_before_round:
                self.screenshot()
```
`operation.py:764`: `self.last_screenshot_time, self.last_screenshot = self.ctx.controller.screenshot()`
and the clock is **wall time**: `controller_base.py:69` `screenshot_time = time.time()`.

So `self.last_screenshot_time` is `time.time()`-based, **not** monotonic. The walker uses
`time.monotonic()` for every internal duration (all 60+ sites, e.g. `_check_timeout` 2844-2847,
`_check_hud` 2869-2870, `_check_encounter` 2041/2059).

The walker's own round override runs **before** that screenshot:

`route_walker.py:762-766`:
```
        if not self._game_in_foreground():
            ...
        result = super()._execute_one_round()
```
Therefore observing a budget there would use the previous frame; the first point that sees the
**current** frame is the node method.

| runs once per frame | file:line | sees | clock it uses |
|---|---|---|---|
| `_execute_one_round` (override) | 755 | previous frame only | none (foreground check only) |
| `navigate` → `_move_toward` | 1069 / 2067 | `self.last_screenshot`, `self.last_screenshot_time` | `time.monotonic()` inline (2103-2104); no local `now` |
| `small_step` → `_move_toward` | 1082 / 2067 | same | same |
| `_cruise` (sub-branch of `_move_toward`, far move) | 2359 | `self.last_screenshot` via `player_angle()`/`_prompts()` | `_check_stuck` 2674/2681, `_angle_miss_result` 2350 — each calls `time.monotonic()` itself |
| `_slow_step` (sub-branch; beacon ≤`BEACON_SLOW_RADIUS`, box beyond small-step radius) | 2573 | same | `_prepare_forward_step` 2485, `_check_slow_stuck` 2710 |
| `_short_step` (≤`BOX_SMALL_STEP_RADIUS`) | 2520 | same | none (input timing only) |
| `_wait_here` (≤`BOX_WAIT_RADIUS`) | 2278 | prompt list | `time.monotonic()` 2290/2292 |
| `dispatch` | 993 | `_current_point()` only | none |
| `check_surroundings` | 1008 | `self.last_screenshot` via `_prompts()`/`_has()` | local `now = time.monotonic()` 1015 |
| `advance` | 2007 | same | local `now = time.monotonic()` 2014 |
| `elevator` (+4 phase helpers) | 1090 / 1131-1223 | `self.last_screenshot` | `time.monotonic()` 1139/1168/1218/1223 |
| `anchor` | 884 | same | local `now = time.monotonic()` 891 |

Choke point for "moving": **`_move_toward` (2067)** is the only body both moving nodes call, and it runs
once per fresh screenshot (it is the first thing after the node is entered). `_cruise`/`_slow_step` are
plain helpers of `_move_toward`, not nodes, and receive no `now` parameter.

"is this a new frame?" idiom already used twice:

`route_walker.py:1620`:
```
        if self.prompt_frame is None or self.prompt_frame.stamp != self.last_screenshot_time:
```
`route_walker.py:2126`: `if self.last_input_frame is not None and self.last_screenshot_time <= self.last_input_frame:`

`_record_input` stamps `max(time.time(), self.last_screenshot_time)` (2969), i.e. the same wall clock.

For the budget: `ExtractionBudget` takes `now` in `observe` and `decision` and stores
`_read_after`/`_expires_at` from it (`timer.py:95-118`); `read_remaining_seconds` returns `None`
unless `screen.shape[:2] == (1080, 1920)` (`timer.py:67-68`) — it still un-stretches 16:10 clients
via `ctx.controller.frame_geometry` (`timer.py:42-63`). Passing `last_screenshot_time` (wall clock)
would work only if `decision()` is also given wall time. `[INFERENCE]` the clean hook is a
`time.monotonic()` read at the top of `_move_toward`, guarded by a `prompt_frame`-style stamp.

Precedent for a guard object fed the screenshot stamp: `_check_encounter` passes
`self.last_screenshot_time` into `combat.seen` (2031), whose window is 0.5 s (`combat.py:29-41`).

---

## C. Route cursor

Fields: `self.route_index: int = 0` (`route_walker.py:567`), `self.cursor: int = 0` (568).
Routes are snapshotted per run: `self.routes: list[BagelRoute] = []` (init comment "只含一条", 553-554),
filled in `_start_route_at` (`self.routes = [route]`, 979) and the cursor starts at 0 via
`self._enter_point(0, 0)` (980).

`_current_point` (`route_walker.py:2893-2900`, guard `if not self.routes: return None` at 2895):
```
        if self.cursor >= len(route.points):
            return None
        return route.points[self.cursor]
```

`_enter_point` (`2902-2907`) sets `route_index`, `cursor`, resets `point_started_at` and per-point state.
`_previous_point` is `route.points[self.cursor - 1]` (2832-2839).

**Number of container-kind points not yet visited** (current point included — it is not done yet):
```python
route = self.routes[self.route_index]
remaining_containers = sum(p.kind in CONTAINER_KINDS for p in route.points[self.cursor:])
```
Strictly-after-current variant (what `_is_last_container` uses, `1853`):
`route.points[self.cursor + 1:]`.

Container kinds (`route_model.py:83-86`):
```
CONTAINER_KINDS: frozenset[str] = frozenset(
    {'electronic_safe', 'mechanical_safe', 'box', *BOX_CATEGORIES},
)
```
`BOX_CATEGORIES` (`route_model.py:68-77`) keys: `cardboard_box`, `crate`, `trash_can`,
`medical_station`, `suitcase`, `handbag`, `cabinet`. So the full set is 10 kinds:
`electronic_safe`, `mechanical_safe`, `box` + those 7. `KIND_ALIASES = {'briefcase': 'box'}` (88-90)
is applied on load, so in-memory points never carry `briefcase`.

Note `_start_route_at` replaces a terminal `EXTRACT` with `BEACON` on a **copy** (975-979), so the
walked route's last point is a beacon and `CONTAINER_KINDS` never matches it.

Unvisited count for the whole route can also be derived from `state_snapshot()` (`725-752`), which
exposes `'cursor'` and `'total': len(route.points)` (745-746) — it recomputes from the cursor, no second truth.

---

## D. How a point is skipped today

There is one building block for pass-through at point level:
**advance the cursor with `_enter_point(self.route_index, self.cursor + 1)` and return a success status
that `点调度`/`现场交互判断` accepts.** Sites:

| mechanism | file:line | status returned | outgoing edge |
|---|---|---|---|
| terminal `EXTRACT` rewritten to `BEACON` in run mode | 975-979 | (setup) | — |
| beacon reached (≤`ARRIVE_RADIUS` 3 px) | 2146-2150 | `已到点` | 导航移动 → 点调度 (988) |
| box point waited `BOX_PROMPT_SECONDS` (1.0 s) with no prompt | 2297-2307 | `跳过此点` | 导航移动/碎步移动 → 点调度 (989-990) |
| small-step timeout `SMALL_STEP_TIMEOUT` (5 s) | 2552-2565 | `跳过此点` (card-reader points divert to `_start_card_probe` instead) | same |
| interaction finished, cleanup done | 2024-2025 | `已推进` | 游标推进 → 点调度 (987) |
| elevator exit, map visible again | 1215-1216 | `已离开电梯` | 进出电梯 → 点调度 (991) |

Quotes:

`975-978`:
```
        if route.points[-1].kind == EXTRACT:
            # A recorded evacuation marker is the route endpoint, never an interaction in run mode.
            route = route.copy()
```
`2297-2307` (elided: keycard doors divert to `_start_card_probe` at 2300-2302):
```
        if elapsed >= BOX_PROMPT_SECONDS:
            self._enter_point(self.route_index, self.cursor + 1)
            return self.round_success('跳过此点')
```
`2554-2565`:
```
        if time.monotonic() - self.small_step_since < SMALL_STEP_TIMEOUT:
            return None
        ...  # -> _enter_point(cursor + 1); return self.round_success('跳过此点')
```

**Constraint for reusing it:** `跳过此点` has outgoing edges only from `导航移动` and `碎步移动`
(989-990). `点调度` has **no self-edge** — its outgoing statuses are only `下一格是途径点`,
`下一格是箱类`, `下一格是电梯`, `路线走完` (999-1002) — so a skip performed inside `dispatch` cannot
return `跳过此点`; it must advance and then classify the **new** point in the same round, or the
chain dead-ends (`_get_next_node` → `None` ⇒ operation ends with that round result, `operation.py:501-516`).
`现场交互判断` emits only `现场有交互物` / `现场无交互物` (1047, 1057), so a skip status returned from it would dead-end too.

Things that are **not** point skipping:
- `retreat_point` (`2760-2772`, `_retreat` 2778): walks back to `_previous_point()` and redoes the
  **same** point; fails after `RETREAT_LIMIT`.
- `skip_other_spawns` (`945-948`): aborts the whole run with `STATUS_ANCHOR_MISS` when a trial route
  is bound to a different spawn — route selection, not a point.
- `pickup_ignored` (init 611, `_try_pickup`): remembers items that cannot be picked; item level only.
- `_card_probe_step` / `_start_card_probe` (1530+): detours within a keycard door point.

Extraction-point rules live in `route_model.check_run_points` (`route_model.py:576-589`):
```
    if require_extract and (not route.points or route.points[-1].kind != EXTRACT):
        return '路线缺少撤离点'
```
```
    if any(point.kind == EXTRACT for point in route.points[:-1]):
        return '撤离点只能作为路线末点'
```

---

## E. How the walker finishes

Status constants: `route_walker.py:493-499`; inherited `BagelOperation.STATUS_DEFEATED = '贝果撤离失败'`
(`operation/operation.py:247`).

| status | emitted at | condition |
|---|---|---|
| `STATUS_DONE` (`'路线走完'`) | **1062 only** | `finish_route`, reached only after `dispatch` sees `cursor >= len(points)` → `'路线走完'` (999-1000) → `check_surroundings` → `'现场无交互物'` (1034) |
| `STATUS_DEFEATED` | 1925 | `organize_in_panel`: `BagelOrganizeBackpack` returned `BagelOperation.STATUS_DEFEATED` |
| | 2047 | `_check_encounter`: `combat.fight(...) == 'defeated'` |
| | 2093 | `_move_toward`: locate failed **and** `self.is_bagel_result()` |
| `STATUS_ANCHOR_MISS` | 913 | spawn match kind `SPAWN_MISS` (position outside every registered spawn) |
| | 945 | trial route bound to another spawn **and** `skip_other_spawns` |
| | 962 | keycard mode: spawn has no enabled entry segment to `keycard_room` |
| | 971 | normal mode: spawn has no enabled route (`active_route` → None) |
| `STATUS_SPAWN_FAILED` | 897 | 10 s (`SPAWN_OBSERVE_SECONDS`) without a stable conclusion |
| | 915 | match kind not `SPAWN_HIT` |
| | 951 | trial route bound to another spawn, `skip_other_spawns=False` |
| `STATUS_KEYCARD_MISSING` | 1378 | card reader shows count 0 before any hold was pressed |
| | 1452 | count 0 after hold, never observed non-zero, prompt still present after `CARD_SPENT_WAIT_SECONDS` |
| `STATUS_CONFIG_INVALID` | 959 | `store.keycard_route(...)` raised `BagelRouteConfigError` |
| | 968 | `store.active_route(...)` raised `BagelRouteConfigError` |
| | 974 | `check_route_start(route, spawn)` returned a problem |
| (not requested) `STATUS_NOT_FOREGROUND` | 765, 1266, 2051 | foreground check failed / prepare-open window lost / combat `window-lost` |

`round_recoverable_fail` (all timeout/stuck/locate/combat-timeout paths) returns `success=False` with
`data=BagelRecoverableFailure(reason)` (`operation/operation.py:264-266`).

### `run_flow` mapping (`bagel_app.py:710-767`)

| walker outcome | run_flow line | app result | next app node (`@node_from`) |
|---|---|---|---|
| success, `STATUS_DONE` | 742-744 | success `STATUS_DONE` | **正常局退出** (`exit_after_success`, 793-795) |
| success, anything else | 745 | **fail** `'路线执行提前结束，未确认全部路线完成'`, `data=outcome.status` | none → app ends |
| fail `STATUS_ANCHOR_MISS` | 746-749 | **success** `STATUS_ANCHOR_SKIP` | **退出非支持局** (684-685) → 返回入口 (697-698) |
| fail `STATUS_SPAWN_FAILED` | 750-753 | fail `BagelOperation.STATUS_ROUND_FAILED` | **失败局退出** (902) |
| fail `STATUS_KEYCARD_MISSING`, keycard mode | 754-758 | success app `STATUS_KEYCARD_MISSING` | **没有门禁卡退出** (769-770) |
| fail `STATUS_KEYCARD_MISSING`, run mode | 755-757 | fail `STATUS_ROUND_FAILED` | 失败局退出 (902) |
| fail `STATUS_CONFIG_INVALID` | 759-760 | fail `'贝果路线配置无效：…'` (free-form) | **no edge matches** → `_get_next_node` returns None → whole app operation ends |
| fail `BagelRecoverableFailure` or `STATUS_TIMEOUT` | 761-766 | fail `STATUS_ROUND_FAILED`, `data=reason` | 失败局退出 (902) |
| anything else (e.g. `STATUS_NOT_FOREGROUND`) | 767 | `round_by_op_result(outcome)` | no edge → app ends |

### `STATUS_DONE` in the middle of a route

If the walker returned `success=True, status=STATUS_DONE` before the end, today's code cannot tell:
- `run_flow:743-744` maps it straight to the success status; nothing compares `walker.cursor` to
  `len(route.points)` (`run_flow` reads `walker.routes[0]` at 732 only for stats).
- Edge 793 enters **正常局退出** (`exit_after_success` 795). Its docstring starts
  `"""路线完整结束后退出到仓库；…` (796). It organizes the backpack iff `_round_needs_organize`
  (804-814), reads HUD income (815) and runs `BagelExit` (816-817).
  Mid-route `_is_last_container()` is False, so `organize_in_panel` returned `无需容器内整理`
  (1913-1914) and `_round_needs_organize` is True → the backpack fallback runs. `[INFERENCE]` that
  path is safe, just slower.
- Edge 822 enters **结算仓库** (`settle` 824): deposits the safe box; `BagelDeposit.STATUS_DONE`
  increments `success_rounds` and clears failure counters (832-835), i.e. the short run counts as a success.
- Edge 867 enters **成功局返回入口** (`return_after_success` 869), which writes the round record
  (`_record_route`, 872) as `OUTCOME_SUCCESS` against `_round_route`; no completion check exists.
- Edge 876 enters **判断成功局数** (`decide_success_rounds` 878): may end the task at
  `max_success_rounds`, fail after 3 empty rounds, emit `STATUS_CARDS_OUT`, or return `继续入场` →
  **零携带入场** (481-484).

**Consequence for a new early-exit status:** returning success with a status other than `STATUS_DONE`
hits the guard at 745 and becomes a *failure* with a free-form status; because no `@node_from` on
执行局内流程 matches it, the app operation terminates immediately — no `BagelExit`, no warehouse
settle, no return to entry (`operation.py:501-516`). So an "exit because the countdown is short"
outcome must either reuse `STATUS_DONE` (and accept the "route complete" semantics above) or add both
a `run_flow` branch and a matching `@node_from` edge. `[INFERENCE]` on the intended design; the
mapping behaviour is read, not inferred.

---

## F. Construction and config

### Call sites

| file:line | call / kwargs |
|---|---|
| `bagel_app.py:716-724` (only production site) | `BagelRouteWalker(self.ctx, blueprint_priority=self.config.blueprint_priority, keycard_room=self.config.keycard_room if self.config.is_keycard else None, turn_memory=self._turn_memory, organize_backpack=True, map_layers=self._map_layers, route_ref=self._selected_route, skip_other_spawns=self._selected_route is not None)` |
| `tests/test_bagel_route_interaction.py:75` | `BagelRouteWalker(ctx)` (Mock ctx, fixture `scene`) |
| `tests/test_bagel_background_input.py:152` | `BagelRouteWalker(ctx)` inside fixture `walker_factory` (142-154) |
| `tests/test_bagel_memory_release.py:88` | `BagelRouteWalker(ctx, map_layers=layers)` |
| `tests/test_bagel_memory_release.py:108` | `BagelRouteWalker(make_ctx(), map_layers=[Mock()])` |

Signature: `__init__(self, ctx, blueprint_priority=True, route_ref=None, keycard_room=None, turn_memory=None, organize_backpack=False, map_layers=None, *, skip_other_spawns=False, combat: BagelCombatGuard | None = None)` (`route_walker.py:501-508`).

### How `self.config.*` reaches the walker

**It does not, except through the two constructor arguments above.** The walker has no `config` attribute:
`grep -n "self\.config\|config\." route_walker.py` returns only `route_walker.py:2455`
`self.ctx.controller.game_config.turn_dx` (input tuning, unrelated). Mapping:

| walker arg | config source | note |
|---|---|---|
| `blueprint_priority` | `BagelConfig.blueprint_priority` (`bagel_config.py:224`) | default `True` |
| `keycard_room` | `BagelConfig.keycard_room` only when `is_keycard` (`bagel_app.py:718`) | run/record modes pass `None` |
| everything else | app-local (`_turn_memory`, `_map_layers`, `_selected_route`, literal `True`) | `organize_backpack=True` hard-coded |

Mode/difficulty never reach the walker directly. `run_difficulty` reaches the *entry* op:
`bagel_app.py:519` `difficulty=self.config.run_difficulty` (inside `BagelEnter` construction), and
`is_keycard` / `is_record` gate app nodes (405, 411, 489, 500, 513, 542, 614, 617, 755, 889).

### `BagelConfig` (mode/difficulty-related)

| property | line | default / rule |
|---|---|---|
| `mode` | 56 | `self.get('mode', DEFAULT_MODE)`; unknown → `DEFAULT_MODE` (`'run'`) |
| `mode` setter | 64 | rejects anything not in `MODES` |
| `is_keycard` | 71 | `self.mode == MODE_KEYCARD` |
| `is_record` | 76 | `self.mode == MODE_RECORD` |
| `map` | 89 | `self.get('map', None)`; unknown/absent → `MODE_DEFAULT_MAPS[self.mode]` |
| `route_override` | 80 | default `''` (single-route trial) |
| `keycard_room` | 124 | default `''`; non-str → `''` |
| `run_difficulty` | 181 | `KEYCARD_DIFFICULTY if self.is_keycard else self.difficulty` → keycard always `'高危'` |
| `difficulty` | 186 | default `DIFFICULTY_NORMAL` when `is_record` else `DEFAULT_DIFFICULTY` (`'高危'`); unknown value → same default |
| `stored_mode_map_problem` | 107 | validation of raw stored `mode`/`map` |

### `defs.py` constants

| constant | line | value |
|---|---|---|
| `DIFFICULTY_NORMAL/HARD/HAZARD` | 56-58 | `'常规'`, `'困难'`, `'高危'` |
| `DIFFICULTIES` | 59 | `(常规, 困难, 高危)` |
| `DEFAULT_DIFFICULTY` | 60 | `高危` |
| `MODE_RUN/KEYCARD/RECORD` | 91-93 | `'run'`, `'keycard'`, `'record'` |
| `MODES` | 94 | `(run, keycard, record)` |
| `DEFAULT_MODE` | 95 | `run` |
| `KEYCARD_DIFFICULTY` | 101 | `高危` |
| `MODE_DEFAULT_MAPS` | 104 | `{run: 雅努斯幻境, keycard: 城郊幻境, record: 雅努斯幻境}` |
| `MODE_DIFFICULTIES` | 106-108 | `{run: DIFFICULTIES, keycard: (高危,), record: DIFFICULTIES}` |

So a budget `closes_at`/`margin` per difficulty would have to be derived in the app (or passed as a
new ctor arg), because the walker cannot see `run_difficulty`. `[INFERENCE]`

---

## G. `BagelCombatGuard` wiring as it is now

Constructor stores it untyped/optional (`route_walker.py:536-537`):
```
        self.combat = combat
        self._fighting = False
```

Only consumer besides pause (`_check_encounter`, 2029-2065):
```
        combat = self.combat
        if combat is None or not combat.seen(self.last_screenshot, self.last_screenshot_time):
            return None
```
```
        if not (self.input_worker.instant_idle and self.input_worker.movement_idle):
            # No old pad release may overwrite the battle engine's first input.
            combat.defer(self.last_screenshot_time)
```
Wrapped in `self._fighting = True` (2040), cleared in `finally` (2044-2045):
```
            outcome = combat.fight(self, self._game_in_foreground)
        finally:
            self._fighting = False
```
Outcome mapping 2046-2053: `defeated` → `STATUS_DEFEATED`; `stopped` → `'人工结束'`;
`window-lost` → `STATUS_NOT_FOREGROUND`; `timeout` → recoverable fail `'战斗超时'`;
otherwise reset locator/point state and `'战斗结束，重新定位'` (2054-2065).

Pause handler (`handle_pause`, 3018-3040):
```
        if self._fighting and self.combat is not None:
            self.combat.battle.stop_auto_battle()
```

`_check_encounter` is called **only** from `_move_toward` (2072), i.e. combat can only trigger while
navigating/small-stepping, never in `check_surroundings`, `interact` or `advance`.

**Callers passing `combat=`:** none.
`grep -rn "BagelCombatGuard\|combat=" --include=*.py src tests tools | grep -v __pycache__` →
```
src\zzz_od\application\bagel\operation\combat.py:16:class BagelCombatGuard:
src\zzz_od\application\bagel\route\route_walker.py:107:    from ..operation.combat import BagelCombatGuard
src\zzz_od\application\bagel\route\route_walker.py:507:        *, skip_other_spawns: bool = False, combat: BagelCombatGuard | None = None,
tests\test_bagel_combat.py:8:from zzz_od.application.bagel.operation.combat import BagelCombatGuard
tests\test_bagel_combat.py:19:    return BagelCombatGuard(ctx, '全配队通用'), battle, state
```
There is no production construction of `BagelCombatGuard` anywhere; `bagel_app.run_flow` never passes
`combat=`, so `self.combat is None` in every real run. One test assigns it post-construction:
`tests/test_bagel_route_interaction.py:565` `walker.combat = Mock()`.

`tests/test_bagel_combat.py` (5 tests, guard only — no walker):

| test | line | covers |
|---|---|---|
| `test_enemy_confirmation_rejects_stale_frames_and_expired_hits` | 22 | `seen` needs two positives ≤0.5 s apart, rejects repeated/older stamps |
| `test_clear_requires_three_seconds_of_fresh_visible_attack_hud` | 33 | `fight` returns `cleared` after 3 s of fresh frames with attack HUD, stops auto-battle |
| `test_combat_pause_releases_before_waiting_and_cancellation_does_not_restart` | 48 | pause stops battle, context stop returns `stopped`, no restart |
| `test_exception_during_battle_releases_inputs` | 70 | exception propagates but `stop_auto_battle` still runs |
| `test_captured_frame_cannot_start_combat_after_focus_moves` | 85 | focus lost mid-fight → `window-lost`, battle never started |

---

## H. Existing tests on the timer/budget and route end points

### `tests/test_bagel_route_recording.py`

| test | line | covers |
|---|---|---|
| `test_recording_saves_last_point_when_f8_immediately_follows_it` | 20 | F8 right after a point key still persists the last point |
| `test_recording_ignores_keys_in_other_windows_and_does_not_save_on_cancel` | 72 | other-window keys ignored; cancel writes nothing |
| `test_legacy_route_loads_but_cannot_be_used_for_extraction` | 118 | v2 route loads; `check_run_points(require_extract=True)` → `'路线缺少撤离点'` |
| `test_countdown_is_read_from_lit_segments_and_never_guessed` | 137 | `read_remaining_seconds` on fixtures; `None` for 16:10/other screens |
| `test_recording_exits_once_without_selling_or_counting_failure` | 146 | recording finish exits once, no sell, failure counters untouched |
| `test_extraction_budget_survives_unreadable_timer_and_respects_difficulty` | 181 | budget keeps last read, 5 s read throttle, `skip`→`exit` around `closes_at+margin` (300+120) |

The budget test builds **no walker**: it constructs `timer.ExtractionBudget(closes_at=300, margin=120)`
directly (184) and patches `timer.read_remaining_seconds` (183). The recorder tests use
`route_recorder.BagelPointRecorder` (55, 110) with `SimpleNamespace`/`Mock` contexts.

### `tests/test_bagel_route_interaction.py`

| test | line | covers |
|---|---|---|
| `test_moving_pickup_taps_once_without_stopping` | 88 | moving pickup: 2 stable frames then one F tap, no stop |
| `test_moving_past_loot_on_another_row_sends_no_input` | 102 | loot on a non-selected row produces no input |
| `test_round_175_stop_at_reader_then_scroll_off_door_and_hold` | 109 | 40 px trust radius, scroll off door, hold F once |
| `test_missing_keycard_stops_before_any_hold` | 132 | count 0 before hold → `STATUS_KEYCARD_MISSING`, no input |
| `test_mechanical_timeout_reselects_before_retry_and_releases_on_panel` | 141 | mechanical hold timeout reselects, releases when panel opens |
| `test_cleanup_selects_off_row_loot_then_advances_without_walking` | 171 | `advance` taps off-row loot then `cursor 0→1` with no move keys |
| `test_repeated_pickup_failure_skips_item_and_eventually_treats_bag_as_full` | 191 | 3 failed items → `pickup_ignored`, then bag-full handling |
| `test_electronic_safe_spends_budget_only_on_confirmed_f_and_rechecks_after_timeout` | 202 | `ContainerRecovery` interaction budget only on confirmed F |
| `test_moving_pickup_has_no_fixed_cooldown_except_same_item` | 238 | different items tap after 2 frames; same item blocked 0.4 s |
| `test_fast_round_skips_locate_until_time_limit` | 251 | fast round skips `locate` for ≤0.6 s, then full round |
| `test_fast_round_off_near_beacon_while_holding_forward` | 268 | fast round disabled within 20 px of a beacon while holding forward |
| `test_hud_throttled_when_located_but_forced_on_locate_fail` | 281 | HUD check 0.5 s throttle; forced on locate-fail round |
| `test_pause_menu_found_on_locate_fail_round` | 297 | pause menu detected on locate-fail round → stop |
| `test_short_step_waits_for_frame_after_rest` | 313 | short step only on a frame captured after the rest |
| `test_box_f_not_retapped_while_panel_opening` | 329 | no F re-tap within 0.4 s while the panel opens |
| `test_pick_all_rest_skips_empty_and_finishes_early_when_cleared` | 343 | skip empty result area, early finish, 0.4 s cap |
| `test_organize_in_panel_last_container_and_followup_pickup` | 379 | organize only at last container; `DEFEATED` passed through |
| `test_organize_backpack_in_search_panel_and_empty_recheck` | 430 | in-panel organize presses no B/esc; 0-item recheck |
| `test_container_title_single_ocr_matches_all_variants` | 462 | `搜查容器标题` = one OCR for five keywords |
| `test_cruise_stop_turn_hysteresis` | 480 | >16° stop / ≤10° resume in `_cruise` |
| `test_slow_step_turn_dispatch_during_step_wait` | 507 | `_slow_step` turn dispatch by distance/step state |
| `test_encounter_waits_for_navigation_and_resumes_same_point` | 554 | encounter waits for idle input, resumes same `cursor==0`; rebuilds locator |

**Walker-without-a-game helpers** (only these two exist; the recording file has none):
- `tests/test_bagel_route_interaction.py:63-86` fixture **`scene`**, returning `Scene`
  (`@dataclass` at 39-61). It builds `BagelRouteWalker(ctx)` at 75 with `ctx = Mock()`, patches
  `route_walker.BagelInputWorker`, `route_walker.BagelRouteStore`, `route_walker.load_map_locators`,
  `BagelOperation._after_round_wait`, and **replaces the module clock**:
  85 `monkeypatch.setattr(route_walker, 'time', result)` where `Scene.time()`/`monotonic()` both
  return the mutable `self.now` (46-50). `Scene.show(stamp, ...)` (52-56) sets
  `walker.last_screenshot_time = stamp` and the prompt frame, so tests drive frames explicitly.
- `tests/test_bagel_background_input.py:142-154` fixture **`walker_factory`** → `create(background)`
  returning `(BagelRouteWalker(ctx), worker)`; same three module patches, no clock replacement.

A budget wiring test would therefore be written against `scene` (deterministic `now`) or by setting
`walker.last_screenshot_time` and calling `_move_toward()` directly, as the existing moving tests do.
