<!-- 原始位置：/d/Temp/bagel_live/hudeval/REPORT.md（仓库外，2026-11-25 复制进仓库；文中行号是当天的状态，改代码后需重新对照） -->
<!-- 内容：正常攻击 HUD 模板在实机贝果帧上的命中率测量（16:9 0.985、16:10 还原后 0.977）；结论喂给 48cf77b。 -->

# Normal-attack HUD check on live Bagel frames — measurement report

Read-only w.r.t. `D:/ok-zzz-dev` (no repo file created, modified or deleted; no game, no pytest).
Verified afterwards: `git status --porcelain` lists only the other worker's edits, and the cached
bytecode of the modules imported here (`battle_presence`, `frame_geometry`, `recorder`) still carries
its Oct 18 / Nov 23 timestamps. No import failed, so no retry was needed.
Interpreter `D:/ok-zzz-dev/.venv/Scripts/python.exe`, `PYTHONIOENCODING=utf-8`, `TMP=TEMP=D:/Temp`.
Frames: 112 (5 × 16:10 fixtures, 1 × 16:9 fixture, 2 × named 16:9 captures, 104 × `run1` series).
Raw data: `results.json`; crops: `crops/`.

## Method

`D:/Temp/bagel_video/BattlePresenceEval/harness.py` was imported **unmodified**; `harness.build()`
loads the real `ScreenContext` / `TemplateLoader` / `TemplateMatcher` from an isolated work dir and
`harness.normalize(bgr, source)` mirrors production:
```
    if (width, height) == (1920, 1080):
        screen = bgr
    else:
        ... cv2.resize(bgr, (1920, 1080), ...)
    rgb = cv2.cvtColor(screen, cv2.COLOR_BGR2RGB)
    aligned = align_combat_hud(rgb, source_size)
```
Colour order: frames are read with `cv2.imread` (**BGR**) and the harness converts to **RGB**;
templates come from `cv2_utils.read_image`, which already returns RGB (`cv2_utils.py:28`).
Saved crops are converted back to BGR only for writing.

- ROI `战斗画面/按键-普通攻击` = (1403, 916)–(1505, 1017) → **102×101 px**
  (`assets/game_data/screen_info/battle.yml:89-95`); the brief said 102×102, actual is 102×101.
- Template `battle/btn_normal_attack` raw = [82, 82, 3], mask = 82×82.
- `score` = finite maximum of `cv2.matchTemplate(part, raw, TM_CCOEFF_NORMED, mask=mask)`, i.e. the
  array that `cv2_utils.match_template` thresholds (`cv2_utils.py:216-227`). Cross-checked on four
  frames against the matcher's own `max.confidence` at `threshold=0.0`: identical (0.985 / 0.9828 /
  0.9766 / 0.9768).
- `bool` = the production call shape `match_template(..., threshold=0.9).max is not None`; each row's
  bool was asserted equal to what `battle.is_normal_attack_btn_available(frame)` returned.
- `presence prod` = `detect_battle_presence(aligned, battle, attack_hud_visible=bool_aligned)`;
  `presence forced` = same call with `attack_hud_visible=True`.
- Harness caveat (its own docstring): the chain-portrait catalogue is empty, so `'连携技'` can never
  be returned here.

## (a) Production code as read

`src/zzz_od/auto_battle/auto_battle_context.py:1127-1136`:
```
    def is_normal_attack_btn_available(self, screen: MatLike) -> bool:
        ...
        part = cv2_utils.crop_image_only(screen, self.area_btn_normal.rect)
        mrl = self.ctx.tm.match_template(part, 'battle', 'btn_normal_attack',
                                         threshold=0.9)
        return mrl.max is not None
```

`src/zzz_od/auto_battle/battle_presence.py:13-33` (alignment; only three edge bands are warped):
```
def align_combat_hud(screen, source_size):
    ...
    sx, sy = geometry.ui_scale
    if sx == sy == 1 or (width, height) != (1920, 1080):
        return screen
```
```
    for x, y, w, h, ax, ay in ((0, 0, 980, 135, 0, 0),
                              (1048, 0, 872, 110, width - 1, 0),
                              (1340, 755, 580, 325, width - 1, height - 1)):
```
The attack ROI (1403–1505, 916–1017) lies inside the third band (1340, 755, 580, 325).

`src/runtime/frame_geometry.py:26-37`:
```
    def ui_scale(self):
        x = self.width / self.standard_width
        y = self.height / self.standard_height
        scale = min(x, y)
        return scale / x, scale / y
```

`src/zzz_od/auto_battle/battle_presence.py:309-326`:
```
def detect_battle_presence(screen, battle_ctx, attack_hud_visible: bool | None = None):
    ...
    if attack_hud_visible:
        panel = find_enemy_health_bar(screen)
```

`src/zzz_od/application/bagel/operation/combat.py:25-27` and `:79-83` (file is being edited by
another worker — mtime 16:46 — quoted as read at audit time):
```
    def _hud(self, screen: MatLike) -> MatLike:
        geometry = getattr(self.ctx.controller, 'frame_geometry', None)
        return align_combat_hud(screen, geometry['source']) if isinstance(geometry, dict) else screen
```
```
                hud = self._hud(screen)
                attack = self.battle.is_normal_attack_btn_available(hud)
                evidence = detect_battle_presence(hud, self.battle, attack_hud_visible=attack)
```

### Geometry implied by those constants

| source | x = W/1920 | y = H/1080 | scale = min | sx | sy | `align_combat_hud` |
|---|---:|---:|---:|---:|---:|---|
| 3024×1898 (16:10) | 1.5750 | 1.7574 | 1.5750 | 1.0000 | 0.8962 | warps the three bands |
| 2560×1440 (16:9) | 1.3333 | 1.3333 | 1.3333 | 1.0000 | 1.0000 | early return, identity |

For 3024×1898 the bottom-right band is anchored at (1919, 1079): ROI row 916 is sampled from source
row ≈ 932.9 and row 1017 from ≈ 1023.4, i.e. a 90.5 px source slice is magnified 1.116× to fill the
101 px ROI. Measured on `p1-run-hud`: the bright button core inside the ROI is 62×59 px unaligned and
62×65 px aligned, versus 62×66 px in the template; alignment also moves the core from y 28–86 to
y 13–77. No bright pixel touches the ROI border in either variant, so the unaligned failure (0.5159)
is a squeezed-glyph plus offset mismatch, not clipping.

## (b) Measurements

### 16:10 client, source (3024, 1898)

| frame | score raw | score aligned | bool raw | bool aligned | presence prod | presence forced |
|---|---:|---:|:--:|:--:|---|---|
| `p1-run-hud` | 0.5159 | 0.9766 | False | True | None | None |
| `p3-run-prompt` | 0.5209 | 0.9768 | False | True | None | None |
| `p8-run-pause` | 0.0556 | 0.0591 | False | False | None | 敌人血条 |
| `p8-run-exit-confirm` | 0.0642 | 0.0508 | False | False | None | None |
| `p9-run-result` | 0.1888 | 0.2526 | False | False | None | None |

`p8-run-pause`, `p8-run-exit-confirm`, `p9-run-result` are menu/result screens, not in-run HUD; both
bools False is the expected answer there. The only in-run 16:10 frames are `p1-run-hud` and
`p3-run-prompt`: raw 0.5159 / 0.5209 → aligned 0.9766 / 0.9768.

### 16:9 client, source (2560, 1440)

Named captures:

| frame | score raw | score aligned | bool raw | bool aligned | presence prod | presence forced |
|---|---:|---:|:--:|:--:|---|---|
| `p1-run-hud-169` | 0.9850 | 0.9850 | True | True | None | None |
| `run1-now` | 0.9850 | 0.9850 | True | True | None | None |
| `run1-end` | 0.9850 | 0.9850 | True | True | None | None |

`run1` series (104 frames, ~0.5 fps): for a 2560×1440 source `align_combat_hud` is a true identity —
`np.array_equal(plain, hud)` was `True` on `p1-run-hud-169` and on `run1/0095-2713.jpg`, and every
`score raw` equals `score aligned` to four decimals.

| phase | frames | score min | score max | median | bool raw True | bool aligned True | presence prod | presence forced |
|---|---|---:|---:|---:|---:|---:|---|---|
| loading / map (0000–0092) | 93 | -0.1148 | 0.5636 | -0.0711 | 0 | 0 | None | None |
| in-run HUD (0093–0103) | 11 | 0.9807 | 0.9828 | 0.9828 | 11 | 11 | None | None |

One loading frame (index 0052) has no finite match score: its ROI is a single colour
(std 0, one unique pixel value), so the masked CCOEFF returns only non-finite values; reported as
`—` and counted as False. The first in-run frame is **0093**
(0.9807), one earlier than the "roughly 0094" hint; 0090–0092 are still pre-HUD (−0.1137).

Per-frame rows, indices ≥ 0090:

| frame | score raw | score aligned | bool raw | bool aligned | presence prod | presence forced |
|---|---:|---:|:--:|:--:|---|---|
| `0090-2701` | -0.1137 | -0.1137 | False | False | None | None |
| `0091-2703` | -0.1137 | -0.1137 | False | False | None | None |
| `0092-2705` | -0.1137 | -0.1137 | False | False | None | None |
| `0093-2707` | 0.9807 | 0.9807 | True | True | None | None |
| `0094-2710` | 0.9828 | 0.9828 | True | True | None | None |
| `0095-2713` | 0.9828 | 0.9828 | True | True | None | None |
| `0096-2715` | 0.9828 | 0.9828 | True | True | None | None |
| `0097-2717` | 0.9828 | 0.9828 | True | True | None | None |
| `0098-2719` | 0.9828 | 0.9828 | True | True | None | None |
| `0099-2722` | 0.9828 | 0.9828 | True | True | None | None |
| `0100-2724` | 0.9828 | 0.9828 | True | True | None | None |
| `0101-2726` | 0.9828 | 0.9828 | True | True | None | None |
| `0102-2728` | 0.9828 | 0.9828 | True | True | None | None |
| `0103-2730` | 0.9828 | 0.9828 | True | True | None | None |

### Why the stored 16:10 live JSON says `attack_hud_visible: false`

The live debug analyzer does call alignment, but with the wrong size:

`src/live/runtime.py:346-350`:
```
        screen = normalize_bgr(private_frame(image))
        hud_screen = align_combat_hud(screen, image.shape[1::-1])
        hud = context.auto_battle_context.is_normal_attack_btn_available(hud_screen)
```
`image` there is **not** the native client frame: `LiveDebugService.publish` already resizes it and
stores that copy (`src/live/service.py:164-176`: `display = cv2.resize(frame if source is None else source,
(1920, 1080), ...)`, `'image': display`), and `analyze` receives `item['image']` (`src/live/service.py:421`). Hence
`image.shape[1::-1] == (1920, 1080)`, `FrameGeometry(1920, 1080, 1920, 1080).ui_scale == (1.0, 1.0)`,
and `align_combat_hud` returns the frame unchanged — the 16:10 HUD is scored still stretched. The true
source is present in the same record (`controller_frame_geometry.source == [3024, 1898]`) but is not
used on this line. `BagelCombatGuard._hud` instead uses `ctx.controller.frame_geometry['source']`
(`combat.py:25-27`), i.e. 3024×1898, which is the path measured above.

`[INFERENCE]` the recorded `false` came from this no-op alignment: the alignment commit `e4610f1`
(2026-11-23 18:56) predates the fixture commit `1251c08` (2026-11-24 18:29), and the unaligned 16:10
score measured here (0.5159) is what the live JSON reports.

## (c) Conclusion

1. The unmodified production check passes on the 16:9 pad HUD: 0.9850 on `p1-run-hud-169`, `run1-now` and `run1-end`, and 0.9807–0.9828 on all 11 in-run `run1` frames (0093–0103), bool True in every case.
2. It fails on the 16:10 pad HUD **without** alignment: best raw score 0.5209 (`p3-run-prompt`; `p1-run-hud` 0.5159), i.e. 0.379–0.384 below the 0.9 threshold.
3. It passes on the same 16:10 frames **after** `align_combat_hud`: 0.9766 (`p1-run-hud`) and 0.9768 (`p3-run-prompt`), bool True — so the 16:10 failure is the missing un-stretch, not the template or the 0.9 threshold.
4. Best aligned 16:10 score is 0.9768, 0.0082 below the 16:9 pads' 0.9850; alignment is the identity for 2560×1440 (`sx == sy == 1`), which is why every 16:9 raw score equals its aligned score.
5. On the non-HUD 16:10 screens the aligned score stays ≤ 0.2526 (pause / exit-confirm / result), so alignment introduces no false attack-HUD positive; `detect_battle_presence` returned None (no enemy evidence) on all 16 in-run pad frames, and only a forced `attack_hud_visible=True` on the pause screen returned `敌人血条`.

## Files

- `results.json` — one record per frame (scores, bools, presence, source, phase).
- `crops/<frame>.png` — aligned 102×101 attack ROI for the in-run frames (`p1-run-hud`,
  `p1-run-hud-169`, `p3-run-prompt`, `run1-now`, `run1-end`, `run1` 0090–0103).
- `crops/_template_btn_normal_attack_raw.png` — the 82×82 template actually matched.
- `crops/_compare_p1-run-hud_raw_vs_aligned.png` — 16:10 ROI side by side (raw left, aligned right).
