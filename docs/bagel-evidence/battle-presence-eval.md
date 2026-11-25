<!-- 原始位置：/d/Temp/bagel_video/BattlePresenceEval/REPORT.md（仓库外，2026-11-25 复制进仓库；文中行号是当天的状态，改代码后需重新对照） -->
<!-- 内容：combat 交权给宿主战斗引擎的离线评估（线程归属、清场判据、1 fps 回放结果）。 -->

# 贝果 `combat` 交权离线评估（BagelCombatGuard + 宿主战斗引擎）

只读研读 + 离线回放。未改 `D:/ok-zzz-dev` 任何文件，未启动游戏、未发任何输入。
所有脚本、结果、截图在 `D:/Temp/bagel_video/BattlePresenceEval/`。

## Part A — 代码研读

### A1 宿主如何把输入交给自动战斗，谁在按手柄，怎么保证松键

- 唯一的按键执行链：`ctx.controller.*` → `ZPcController._action_btn`（`src/zzz_od/controller/zzz_pc_controller.py:96-103`）→ `btn_press/btn_tap/btn_release`（`src/onedragon/base/controller/pc_controller_base.py:184-206`）→ 后台模式下 `btn_controller = XboxButtonController`（`pc_controller_base.py:244-262`）→ vgamepad。
- 线程归属（"哪个线程按"）：
  - `AutoBattleOperator.operate_periodically` 的自动锁定/自动转向跑在 `_auto_battle_operator_executor`（`auto_battle_operator.py:29,209-214`），并且 `if not self.ctx.last_check_in_battle: continue`（`auto_battle_operator.py:231-235`）——**战斗标志为假时它根本不发锁定/转向**。
  - 状态→指令场景由 `ConditionalOperator._normal_scene_loop` 跑在 `od_conditional_op`（`operator.py:34,135`），每个场景再提交一个 `OperationExecutor` 到 `_od_op_task_executor`（`operation_executor.py:17,40-47`）。
  - 识别（闪避/角色/目标/距离）跑在 `od_battle_state_check`（`auto_battle_context.py:44`），由 `check_battle_state` 提交（`auto_battle_context.py:650-690`）。
- 生命周期：`init_auto_op` 只加载 DSL 并建 `AutoBattleOperator`（`auto_battle_context.py:119-172`）；`start_auto_battle` = 清状态 + 起上下文 + `start_running_async`（`:174-186`）；`stop_auto_battle` = `auto_op.stop_running()` + `stop_context()`（`:217-226`）。
- 松键保证（四层）：
  1. `guarded_battle_action` 只拦截**非 release** 调用（`auto_battle_context.py:47-64`），`release` 永远放行；
  2. `ZzzController.btn_release` 与 `PcController.btn_release` 不检查任何 guard（`zzz_controller.py:65-68`、`pc_controller_base.py:204-206`）；
  3. `stop_context` 里 `松开所有按键` 逐项 release 普攻/特攻/终结/移动等（`auto_battle_context.py:1145-1179`）；
  4. 每个 `AtomicOp.stop` 在 `is_press` 时补一次 release（`atomic_op/btn_common.py:121-128`，`btn_normal_attack.py:35-37`），`OperationExecutor.stop` 再对所有在飞 op 调 `stop()`（`operation_executor.py:41-62`）。
- 先例：`BattleOpBase`（`src/zzz_od/operation/battle/base.py`）固定节点"等普攻按钮 → 战前移动 → start → 循环 check_battle_state"，暂停即 `stop_auto_battle`（`:175-177`）。常驻助手 `src/tasks/auto_combat_task.py` 额外装了输入门 `battle_input_guard/battle_action_guard`（`:116-119`）和 20 ms 看门狗线程（`:130-131,248`），一旦"窗口/前台/帧龄/代际"任一不满足就 `_suspend_actions` → `stop_running()` + `btn_controller.reset()`（`:200-222`）。迷失之地用 **10 秒战斗租约**：证据续租、0.3 秒缺席确认才停（`lost_void_run_level.py:1269,1289-1295`）；锄大地停战后固定 `time.sleep(2)` 等松键（`world_patrol_run_route.py:140-142`）。

### A2 `detect_battle_presence` / 普攻模板 / 手柄变体

- `detect_battle_presence`（`src/zzz_od/auto_battle/battle_presence.py:309-326`）：先要求 **1920×1080**（`:310`）；`attack_hud_visible` 为空时自己调 `is_normal_attack_btn_available`（`:312-313`）；为真才查"敌人血条"（`:315-319`，`find_enemy_health_bar`）与"敌人方向箭头"（`:320-324`）；为假只走连携（`:326` → `:329-343`，需 `has_chain_timer` 或 `战斗-连携条` 流水线 + 头像匹配）。
- `find_enemy_health_bar`（`:124-170`）：Boss 条在 `[25:100, 1050:1888]` 找绿色实心条（`:126-133`）；世界血条在 `screen[180:852, 90:1850]` 内用红/绿/黄的种子轮廓 + 灰度 L 形模板 `TM_CCOEFF_NORMED`，默认阈值 **0.74**（`:179,219`），模板按 0.45–1.2 共 15 档缩放（`:66-73`）。**不判敌我**：任何带 L 形血条的实体都算。
- `find_enemy_direction_arrow`（`:229-289`）：屏幕四周（`cx<320 / cx>1600 / cy>760`）的实心红三角 + 暗描边 + 尖端朝外（`:244-288`）。
- `is_normal_attack_btn_available`（`auto_battle_context.py:1127-1136`）：裁 `战斗画面/按键-普通攻击` = **(1403,916)-(1505,1017)**（`assets/game_data/screen_info/battle.yml:89-101`），匹配 `battle/btn_normal_attack`（82×82，`assets/template/battle/btn_normal_attack/raw.png`），**阈值 0.9**（`:1133-1135`）。
- 手柄变体：**不存在**。全仓只有 `assets/template/bagel/interact_key_f_pad/`（A/F 键帽）与 `assets/template/lost_void/story_confirm_xbox/` 两个手柄模板；`assets/template/battle/` 下无任何 `*pad*`/`*xbox*` 模板，`battle.yml` 也只有一套普攻区域。实机结论见 `docs/major-feature-parity.md:40`：「局内手柄画面未命中宿主普攻模板；以贝果计时、队长血量和 `RB` HUD 核对」。
- 手柄模式下的替代判据只有 `field_visible`（`src/navigation/bagel.py:211-215` = 局内计时 + `n/50` 容量 + `RB` 字样）与 `in_run_hud`（`operation/operation.py:65-70`，`pad_driven` 时直接改走 `field_visible`）。

### A3 `BagelCombatGuard` + walker 的失效路径（每条带行号）

1. **永不进战斗（生产路径）**：`seen()` → `detect_battle_presence`（`combat.py:34`）→ 普攻模板 0.9（`auto_battle_context.py:1133-1135`）→ 手柄 HUD 必然为假（parity:40）→ 落到连携分支（`battle_presence.py:326`），连携条只在连携技出现（实测 4180 帧 0 次）。结果：`_check_encounter` 永远返回 None（`route_walker.py:2030-2032`），路线照走，敌人不还手。
2. **永不结束（`cleared` 不可达）**：`combat.py:81-86` 的 3 秒清场只统计 `attack` 为真且无证据的帧；普攻恒假 → `clear_since` 恒为 None → 只能等 180 秒 `timeout`（`combat.py:46,88`）或 `defeated`。这期间 walker 被占住、引擎一直在跑（`:76`）。
3. **提前结束 / 抖动**：就算 HUD 命中，3 秒无血条即判 `cleared`（`:85-86`）。实测（0.85 阈值）19 场里 10 场、16 场里 12 场会在战斗仍继续时被判清场；walker 回去走两步又被 `seen()` 触发（`:2032`），引擎 `stop/start` 反复（`:76`、`:92`、`:58`）。
4. **打空气 / 空放终结技**：血条只是"有敌人在画面里"，不区分敌对/中立/待机。实测大量命中发生在玩家开箱、跑路、与静止敌人同框时（A#193/#214/#433/#951）。交权后引擎会在无目标时挥砍最多 180 秒。
5. **对着物资格交权**：`_check_encounter` 只等 `instant_idle/movement_idle`（`route_walker.py:2037-2040`），不检查贝果搜取面板是否开着。血条能穿透菜单（本次仅测到"普攻 HUD 消失时仍有 12 帧命中"），一旦菜单期间交权，普攻会打进 UI。
6. **引擎被饿死**：`fight()` 把 `attack_hud_visible=attack` 传给 `check_battle_state`（`combat.py:87`）；`check_battle_state` 在 `in_battle=False` 时逐帧**清空** `按键可用-普通攻击/特殊/终结/快速支援/后援`（`auto_battle_context.py:634-643`），而战斗 DSL 有 52 处 `按键可用-*` 条件（含 `[按键可用-普通攻击]`/`[按键可用-特殊攻击]`/`[按键可用-终结技]`）（`config/auto_battle/全配队通用.merged.yml:51,6132,12495-12513`）。而且闪避/角色/目标识别也只在 `if in_battle:` 里提交（`auto_battle_context.py:652-660`），`else` 分支只剩连携检查。也就是说：手柄 HUD 下即使强行 `start_auto_battle`，除连携外引擎**完全空转**，不是"只会闪避"。`operate_periodically` 也因 `last_check_in_battle` 为假直接跳过（`auto_battle_operator.py:231-235`）。
7. **确认窗口与 walker 轮速**：`seen()` 要求两次正样本间隔 ≤0.5 秒（`combat.py:37`，去重在 `:31-32`）。walker 一轮包含截图 + 小地图定位 + OCR，若轮耗时 >0.5 秒则**永远无法确认**；`defer()`（`:41-43`）只是把时间戳前移，不解决轮速。
8. **暂停时序**：`handle_pause` 只在 `_fighting` 为真时停引擎（`route_walker.py:3036-3037`）；`fight()` 内的暂停分支会停引擎并空转（`combat.py:56-62`），超过 180 秒则 `round_recoverable_fail('战斗超时')`（`route_walker.py:2055`）。
9. **每帧两次 OCR**：`op.is_bagel_result()`（`combat.py:69`）在手柄模式走 `defeat_visible`（`nav/bagel.py:229-231`），每帧两次 OCR，可能把战斗循环拖到 100 ms 级（未离线测量）。
10. **骨架未接线**：`BagelCombatGuard` 目前没有任何构造点（仅 `route_walker.py:107` 的 TYPE_CHECKING 引用），`combat=None` 是默认值（`:536`）。

## Part B — 离线测量

### B0 素材真相（与任务书不一致，必须先说明）

| 视频 | 任务书说 | 实际 JPEG | 帧数 | 时长 |
|---|---|---|---|---|
| 43072818430-1-192 | 1280×720 | **640×360**（16:9） | 1830 | 30:29 |
| 43675223072-1-192 | 1152×720 | **640×400**（16:10） | 2350 | 39:09 |

即目录里是 1/2 分辨率副本。按任务要求统一 `cv2.resize(..., INTER_CUBIC)` 到 1920×1080（= `normalize_bgr` 的行为，`frame_geometry.py:71-77`），16:10 再走 `align_combat_hud(..., (640,400))`（`ui_scale=(1.0,0.9)`，`frame_geometry.py:26-32`）。**这会让 82×82 模板对着 3× 放大的 27px 按钮，分数系统性偏低**（见 B5）。

### B1 方法

- `harness.py`：隔离工作目录（`D:/Temp/.../work`，从仓库复制 assets/config，**不写仓库**），真 `TemplateLoader/TemplateMatcher/CvService/ScreenContext`，`BattleStub` 复刻 `is_normal_attack_btn_available`，`record_event` 不落盘。
- 每帧同时算三路：
  - `attack`：真模板 + 0.9 阈值（= 生产路径）；
  - `prod`：`detect_battle_presence(hud, battle, attack_hud_visible=attack)`（= 生产路径）；
  - `forced`：`detect_battle_presence(hud, battle, attack_hud_visible=True)`（= 假设普攻门可用的上界，用来单独评估"血条/箭头"的判别力）。
- 连携头像匹配用空名单（`get_possible_agent_list=[]`），因此 `'连携技'` 不可能返回；`has_chain_timer` 单独统计（实测两视频 **0 帧**）。
- 战斗区间按 `-视频描述.md` 手工整理（±5 秒）：A 19 段 683 秒，B 16 段 803 秒（`fight_intervals.py`）。

### B2 总体

| 指标 | A | B |
|---|---|---|
| 帧数 | 1830 | 2350 |
| 普攻分 max | 0.867 | 0.874 |
| ≥0.9（生产阈值） | **0** | **0** |
| ≥0.85 | 813 (44.4%) | 1156 (49.2%) |
| ≥0.8 | 917 (50.1%) | 1199 (51.0%) |
| **生产路径命中** `prod` | **0** | **0** |
| `forced` 命中 | 219 (12.0%) | 270 (11.5%) |
| 证据类型 | 敌人血条 219 / 箭头 0 | 敌人血条 270 / 箭头 0 |
| 面板类型 | world-health 213, world-daze 6 | world-health 259, world-daze 9, boss 2 |
| 置信度 min/中位/max | 0.740 / 0.764 / 0.872 | 0.740 / 0.776 / 0.867 |
| 置信度 <0.78 | 150 / 219 | 146 / 270 |
| 连携条帧 | 0 | 0 |

**结论 1：这两份录像上，生产路径 0/4180 帧命中。** 普攻模板永远摸不到 0.9，连携条从不出现，`seen()` 永远不确认；`fight()` 一次也不会被调用。

### B3 战斗区间内的召回（`forced` 路径）

| | A | B |
|---|---|---|
| 区间内帧数 | 683 | 803 |
| 区间内命中 | 177 (**25.9%**) | 247 (**30.8%**) |
| 区间外命中 | 42 | 23 |
| 完全没有命中的区间 | 0/19 | 2/16（经查是标注错误：B 945/950 帧是 PERFECT 圆环 + 物资格，B 1520/1530 是骑行/跑路；真正的战斗在 937、1505 且被检出） |
| 命中运行段数 | 103（1 秒的 58 段，2 秒 18 段，最长 9 秒） | 106（1 秒的 43 段，最长 16 秒） |
| 战斗区间内相邻命中间隔 | 中位 0 秒，p90 4 秒，最大 13 秒 | 中位 0 秒，p90 3 秒，最大 21 秒 |
| 战斗内 ≥3 秒空档 | 23 | 27 |

命中率只有 26–31%，原因是**血条只在敌人上屏且被渲染时出现**：演出、转镜头、跑位、开箱都会让它消失。这不是漏检，而是"敌人可见"与"正在交战"不是一回事。

### B4 3 秒清场规则模拟（从首次命中开始，逐秒判定）

| 普攻门阈值 | A 提前判清场 | A 按时 | A 永不结束 | B 提前 | B 按时 | B 永不 |
|---|---|---|---|---|---|---|
| 0.9（现行） | 0 | 0 | **19** | 0 | 0 | **16** |
| 0.85（假设修好 HUD） | **10** | 9 | 0 | **12** | 1 | 3 |
| 0.8 | **13** | 6 | 0 | **12** | 2 | 2 |

"提前"= 判清场时距离该段战斗结束还有 >5 秒。最夸张的两段：A 1220–1300 秒的战斗在 1238 秒判结束（还剩 62 秒）；B 1120–1225 秒的战斗在 1157 秒判结束（还剩 68 秒）。

0.9 行的含义是"若通过别的途径进了 `fight()`"：生产路径其实连 `seen()` 都过不了，这一行只是说明"清场条件永远不成立"。

### B4b `seen()` 的开战模拟（1 fps 的限制）

- **0.5 秒双命中规则在 1 fps 下不可测**：相邻帧天然相隔 1 秒，两次正样本永远凑不进 0.5 秒。按原规则直接模拟的结果是 **A 0 次、B 0 次开战**——这只反映采样率，不能说明真实轮速下的行为。
- 放宽成"连续 2 帧正样本"（≈ 真实 10 Hz 下任意一段 ≥1 秒的血条都能满足）：A **45 段**、B **63 段**会开战；其中战斗区间外 A 7 段（116-117、276-278、280-282、315-319、350-351、561-565、956-958）、B 7 段（314-317、478-479、811-812、937-938、1505-1507、1556-1558、2156-2158）。逐一目视这些段都在战斗边缘/敌人旁，**没有"纯误报开战"**。
- 生产路径（普攻门 0.9）：开战 **0 次**，即"敌人打你也不还手"。

### B5 误报裁定（逐帧目视）

- 逐段取中点帧，画上检出的 rect 后人工看（`sheet_A_1/2.jpg`、`sheet_B_1.jpg`、`zoom_*.png`）。共检视 A 24 段 / B 10 段"战斗区间外"命中；**区间内的 177/247 帧命中未逐帧核验**（它们本来就落在战斗里，对 guard 无害）。
- **唯一确认的检测误报**：`A#424`（07:04），confidence 0.742，rect `[1553,683,45,23]`，落在画面右缘一个绿色发光物件/敌人残影上，放大后看不到 L 形血条；该帧本身正在出招（旋转斩），所以对 guard 无害。
- 其余全部是**真血条**：`A#193/#214`（方砖室内开箱，敌人站在旁边）、`A#433`（NPC 旁的红血条敌人）、`A#951`（画面右上一条远处目标的血条）、`B#1021` 等。也就是说检测器精度很高（约 1/489），但语义是"敌人上屏"，不是"正在战斗"。
- 所有命中里普攻分 <0.5（HUD 被隐藏/菜单吃掉）的只有 A 8 帧、B 4 帧，且都是战斗转场；**没有观察到"物资格全屏时命中"**。

### B6 两处附带实验

- **16:10 对齐**：B 抽样 157 帧，`align_combat_hud` 对"敌人血条"结果 **0 差异**（血条 ROI 在屏幕中部，不在被 warp 的三个角区）；但对普攻裁片是决定性的：97 帧上对齐后均分 0.866 vs 不对齐 0.547，97/97 都是对齐更好。`_hud()`（`combat.py:25-27`）对普攻门必要，对血条门无影响。
- **放大损失**：A 的 4 个清晰鼠标 HUD 帧，640×360 原生 1/3 模板得分 **0.907/0.913/0.914/0.907（>0.9）**；同帧 CUBIC 3× 放大后 0.850/0.858/0.864/0.856，NEAREST 0.78–0.79，LANCZOS 0.865–0.878。**按钮确实存在、模板确实匹配，是"低分辨率→1920 放大"把分数压到 0.9 以下**；同帧菜单（A#900）只有 0.16–0.20，判别力本身没问题。

## 无法离线评估的部分

- **手柄 HUD**：两份录像都是键鼠 HUD（右下 `Space`/鼠标图标）。手柄 UI 的普攻模板/区域没有任何样本，A2 的"无 pad 变体"只能证明代码里没有替代路径，不能证明手柄下长什么样。
- **0.5 秒双命中规则**：1 fps 下两次正样本最小间隔 1 秒，**规则本身不可测**；只能说正样本是连续段、多数 ≥2 秒（A 45/103、B 63/106 段），在真实轮速下大概率能凑够两次。
- **720p**：手上是 640×360 副本，1280×720 的真实得分未知（介于 0.86 与 0.91 之间 `[INFERENCE]`）；因此 B2 的"0/4180"是**下界**，不能当作 720p 键鼠也必然失败。
- **连携技分支**：0 帧样本，`战斗-连携条` 流水线与头像匹配未验证。
- **OCR 类判据**：`defeat_visible`、`field_visible`、`is_bagel_result` 需要真 OCR，本次全部未跑。
- **1 fps 采样**：3 秒空档只是 3 个采样点；真实 10–20 Hz 下短空档可能被填上。但实测空档 p90 已到 3–4 秒、最长 21 秒，量级上不是采样假象。

## 建议（每条对应上面的数字）

1. **别把交权门建在普攻模板上（手柄模式）**。生产路径 0/4180；手柄 HUD 实机也不命中（parity:40）。改为：`pad_driven` 时用 `field_visible`（`nav/bagel.py:211-215`）当"局内在场"门，再显式 `detect_battle_presence(hud, battle, attack_hud_visible=True)`。强迫路径下血条判别力是 1 误报 / 489 命中。
2. **同时修引擎的输入状态**，否则交了权也白交：`check_battle_state(attack_hud_visible=False)` 会清空 `按键可用-*`（`auto_battle_context.py:634-643`），而 DSL 有 52 处依赖它。手柄模式至少要传一个 pad 版"普攻可用"（例如 `field_visible` 且非菜单），否则 `start_auto_battle` 之后引擎什么都不做（识别不提交、锁定/转向跳过）。
3. **把 3 秒清场换成 8–10 秒租约 + 0.3 秒缺席确认**（照 `lost_void_run_level.py:1269,1289-1295`）。依据：命中间隔 p90 3–4 秒、最长 13/21 秒；0.85 阈值下现行 3 秒规则会提前结束 10/19 与 12/16 场。租约到期再由 walker 收回，能避免"一刀两断"式抖动。
4. **`cleared` 不能以"普攻 HUD 消失"为前提**（`combat.py:81-86`）。手柄模式下它恒假，等于永不松手；改成"租约到期 or `DEFEAT` or 180 秒上限"三选一，并在日志里写明依据。
5. **交权前加"物资格/菜单在场"否决**。`_check_encounter` 目前只看按键空闲（`route_walker.py:2037-2040`）；实测有 12 帧在普攻 HUD 消失（score<0.5）时仍命中血条。walker 已有 `_recover_pickup_panel/_try_pickup`，直接把"搜取面板可见"作为否决条件即可。
6. **尊重轮速**：`seen()` 的 0.5 秒窗口要求 walker 一轮 <0.5 秒。建议改成"两次正样本 + 距上次截图 <0.6 秒"，并在超时时记一条诊断（当前是静默 False，`combat.py:31-32`）。
7. **不要为了压误报把血条阈值从 0.74 抬高**：置信度中位只有 0.764/0.776，抬到 0.78 会丢掉 68%/54% 的真命中；误报本来就只有 1 例。要压"打空气"，应该压"语义"（敌人是否在战斗/是否开箱），不是压"像素"。
8. **给 720p/低分辨率补一条回归**：现有 0.9 阈值在 3× 放大下必失（0.85–0.87），原生 1/3 模板 0.907–0.914。若短期仍要用键鼠 HUD，按 `frame_geometry` 对低于 1080p 的源降到 0.85，或直接把模板按 `ui_scale` 缩放后再匹配。
