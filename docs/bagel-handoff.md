# 贝果计划移植：交接说明（2026-11-25）

目标：把 `Cora093/zzz-bagel-plugin@e49672b`（GPL-3.0）移植为 ok-zzz 一等应用「贝果计划」，在**后台手柄模式**下依次交付三种模式：`run`（零携带跑刀→安全箱→暂停退出→入仓）、`extract`（预设组合→撤离）、`combat`（遭遇战→撤离），外加前台手动打点的 `record`。前台键鼠行为保持上游不变。原始方案见本节末「方案摘要」。

实机证据与按键结论统一记在 `docs/major-feature-parity.md` 的「贝果后台手柄实测」「贝果路线录制」两节；本文只写状态、约束和下一步。

## 进度

| 步骤 | 状态 | 说明 |
|---|---|---|
| S0 三段拖拽时序 | 完成 | `bef20e8`；`DragTiming` 传到前台 `drag_mouse` 与 `WindowMessageInput.drag` |
| S1–S2 移植与注册 | 完成 | `19e2379`；代码在 `src/zzz_od/application/bagel/`，资源在 `assets/{template,game_data}/bagel/`、`assets/game_data/map_locator/`，画面合并进 `_od_merged.yml`，`App_Bagel` 已生成 |
| S3 后台手柄适配 | 完成（离线） | 返回/暂停键、选行、输入线程串行化、`_pad` 模板选择、快捷手册手柄导航 |
| S4 实机采样 | 部分 | 见下表 |
| S5 `run` 实机验收 V3 | 阻塞 | 账号雅努斯困难/高危未解锁（主线「首要委托」）；不能用常规冒充 |
| S6 `extract` | 未开始实现 | 结算页已能区分 `VICTORY`/`DEFEAT` 并路由成 `已撤离`（`50ef240`；`VICTORY` 只有第三方录像的 OCR 行，本账号没见过）；局内计时按点亮段读，16:9 与 16:10 都有回放（`e3d8eef`）；`ExtractionBudget` 已接进 `BagelRouteWalker(budget=…)`、`时间不足` 走正常局退出（`8f2e6b0`），但没有调用方构造它；没有 `extract` 模式、预设选择或撤离交互 |
| S7 `combat` | 骨架 | `operation/combat.py::BagelCombatGuard` 已写并接进 `BagelRouteWalker(combat=…)`，有 `tests/test_bagel_combat.py`；没有任何模式启用它。清场仍是「攻击 HUD 可见且 3 秒无敌人证据」；按宿主 10 秒租约重放也分不出优劣（见下），规则未改 |
| S8 `record` | 离线完成 | 热键 1–6、8（撤离点）、退格、F8 保存；三点离线录制与 Qt 下拉已测；未实机录制 |

### S7 清场规则重放

两份第三方录像的逐帧数据（1 fps，命中作敌人证据），每段战斗从首次命中开始，判清场时距该段结束 >5 秒算「提前」：

| 配置 | 现行 3 秒 A / B | 宿主 10 秒租约 A / B |
|---|---|---|
| `attack_score ≥ 0.85` 作攻击 HUD 门 | 提前 2 · 按时 15 · 永不 2 ／ 6 · 7 · 3 | 6 · 13 · 0 ／ 7 · 8 · 1 |
| HUD 视为恒可读，`>= 3 s` | 11 · 8 · 0 ／ 10 · 5 · 1 | 10 · 9 · 0 ／ 8 · 7 · 1 |
| 同上，`> 3 s`（复现原报告的 A 行） | 10 · 9 · 0 ／ 7 · 8 · 1 | 10 · 9 · 0 ／ 8 · 7 · 1 |

三行都看不出宿主规则更好：差 ≤2 场，且随 1 秒边界变号；0.3 秒的缺席确认在 1 fps 下退化成 1 帧。规则未改；要定论需要真实帧率的控制器 HUD 战斗帧。

### S4 探针

| 探针 | 结果 |
|---|---|
| P1 定位 | 实机 `3024×1898` 客户区 200 帧：原裁剪 0/200，按 HUD 比例还原后 200/200（仅改建工程区出生点附近）。`vision/map_locator.py::crop_minimap` |
| P2 局内标识 | `in_run_hud()` / `field_visible`：局内计时（按点亮段读，16:9 与 16:10 都有回放）+ 队长血量 + `RB`，保持不变。宿主普攻模板其实能命中手柄画面：16:9 客户区 0.985，16:10 未还原 0.52、按真实客户区还原后 0.977；早前记的 `false` 是调试接口按 1920×1080 预览尺寸对齐所致（`48cf77b`） |
| P3 提示行 | 只采到「助战物资」一种提示，`interact_key_f_pad` 已建；容器、房卡、搜查面板未采 |
| P4–P7 | 未做：需要在局内走到容器，且用户未批准改难度配置跑自动 run |
| P8 退出 | 回放测试 + 16:10 手动调试帧：Start → Y → 仅保留安全箱 A → 结算 `继续` A → 仓库 Start。自动化路径从未走到暂停菜单、也从未按过 Y（日志里没有任何 `输入:手柄 Y`，见 parity）；`Y` 键帽在线上裁剪 OCR 里读不出（0/52），退出步改判同行 `退出` 文字（`c7b0cdf`）；结算页门是标题 + `继续`。16:9 没有暂停菜单/退出确认帧 |
| P9 菜单 | 首页、选图、难度、备战入场、入场提示、结算页、空仓库返回都有实机帧和回放测试（`tests/test_bagel_entry_navigation.py`；16:10 全套，16:9 只有备战、局内 HUD、`DEFEAT`、空仓库四张，`tests/fixtures/bagel/*-169.*`）；有物入仓、出售未验证 |
| P10 转向 | 右摇杆 30/50/100/200 ms 平均 3.1°/5.6°/12.4°/25.7° → 后台死区 4.7° / 7.9°（`route/tuning.py`） |
| P11 碎步 | 左摇杆 50/100/200/500 ms 平均 0.7/1.6/2.1/6.8 px → 后台碎步 0.05 s，半径不变 |
| P12 | 预设面板 = 焦点离开代理人槽后**长按 X 1 s**；卸装 = 焦点在已装备槽**短按 X**（Y 是出售，禁止）；撤离/VICTORY 只有他人录像证据；局内背包键、敌人 HUD 未采 |

画面覆盖与菜单几何（哪些画面有 16:9 实机帧、哪些 rect 是折算值）见 `docs/major-feature-parity.md` 的「贝果后台手柄实测」。

## 用户的约束（必须遵守）

- 中文回复；工作在 `D:`，临时文件放 `D:/Temp` 并清理。Git 用 `git -c safe.directory='*'`；提交用 eval 的 `commit` 草稿只提交自己的改动。
- 用户自己启动并登录游戏。每次启动游戏、或跑会**消耗武备耐久**的局（`extract`/`combat`）前重新取得同意。
- 不推进主线、不自动修复/重造武备、不改用抢前台的物理鼠标。
- 不得为了测试悄悄改贝果默认难度（`config/01/one_dragon/bagel.yml` 现为 `高危`）或打开自动出售。用户 2026-11-24 的答复：不确定常规与高危内容是否一致，**常规自动采样暂缓**；允许把战术道具卸回仓库（已做）；预设应用与撤离采样「不便就暂缓」（已暂缓）；路线录制以后再做。
- 「已送达」≠「已生效」：每步用新帧核验状态/焦点再发下一步；未知弹窗保留现场，不点确认。
- 不要把常规局成功当成 V3 高危验收。

## 当前现场

- 2026-11-25 18:16 复核：`tools/live_debug.py status` 返回「没有运行中的实时调试接口」（`bagel-live-entry` 实例已退出），`ZenlessZoneZero.exe` 未运行。任何实机步骤前先由用户启动并登录游戏、重开调试实例，再 `status` 读最新 hwnd/PID，别信旧值；不要同时起两个实例。
- 日志最后一条是 2026-11-25 13:38:07 的窗口消失（`connected:0`、`exists:0`）；之后没有运行记录，游戏与调试实例的状态只能按上一条重新读。
- 16:9 客户区（2560×1440）在 11-25 采到四张实机帧：`entry-prepare-169`（11:34:37）、`p1-run-hud-169`（11:59:57）、`p9-run-result-169`（12:26:29）、`p9-run-warehouse-169`（12:34:19）。`entry-prepare-169` 里武备/装备/道具槽全空，与 16:10 的 `p12-tactical-unloaded`（焦点槽按 X 后页脚「已放入仓储枢纽」）一致：那次卸回之后没有重新装备。
- 全量离线套件在 `8f2e6b0` 上 `2244 passed, 2 skipped`（195 s）；`tools/gen_app_tasks.py --check` 与生成器一致。
- 命令（仓库根，Git Bash）：

```bash
export PYTHONIOENCODING=utf-8 TMP=D:/Temp TEMP=D:/Temp
.venv/Scripts/python.exe tools/live_debug.py status
.venv/Scripts/python.exe tools/live_debug.py command '{"op":"analyze"}'
.venv/Scripts/python.exe tools/live_debug.py command '{"op":"acquire","mode":"gamepad"}'
.venv/Scripts/python.exe tools/live_debug.py release
```

  输入命令必须带新帧的 `frame_id` 与 `hwnd`（3 秒内）；接管空闲 60 秒自动释放。当前模型看不了图，证据靠 OCR `rect`、OpenCV 焦点色（`common.focus_mask`）和日志。

## 已知问题

- `tests/test_option_controls.py::test_bagel_panel_selects_recording_and_saved_route` 在全量套件中偶发 Qt 退出访问冲突（单独运行不复现）。原因推测为下拉菜单 `WA_DeleteOnClose` 的延迟删除晚于卡片删除；已在测试末尾先关闭菜单并冲刷 `DeferredDelete`。如再出现，按此方向查。
- Python LSP 在此盘对 `.py` 报「No language server」，不代表没有引用。
- 后台备战仓库转存（背包/安全箱有物时的清空）没有手柄方案，`BagelClearLoadout` 会明确失败停止。
- 武备、装备列的焦点移动是按已见布局推算的，只实测过道具列。
- `BagelOrganizeBackpack` 后台仍明确报「打开局内背包的按键尚未实机核验」并不操作。
- 回放测试喂的是录制好的整帧 OCR 行（`tests/test_bagel_entry_navigation.py::_rows`），不经过线上「先裁 rect 再 OCR」的路径；单个键帽字形（A/Y）在那条路径里读不出（`c7b0cdf` 实测 0/52）。所以回放全绿**不能**证明某个字形门：门的判定要么接真实 OCR 后端（同文件 `test_pad_pause_exit_reads_the_exit_row_through_the_real_ocr`），要么改用同行文字（`退出`、`继续`）。
- `extract` / `combat` 在拿到实机帧之前无法注册。缺的四类帧：应用预设的确认与耐久提示、撤离提示与长按、本账号的 `VICTORY` 结算页、控制器 HUD 的战斗帧。

## 下一步（按优先级）

1. **常规零携带实机一局（需用户同意）**：确认自动暂停退出（`打开贝果暂停菜单` → Y → 仅保留安全箱 A → 结算 `继续` → 仓库 Start）与 P3–P7 的容器/保险箱/搜查面板流程。困难、高危仍未解锁，常规局不能当 V3 高危验收。
2. **耐久局同意后采样 `extract`**：应用预设的确认/耐久提示、撤离锚点提示与长按、本账号的 `VICTORY` 结算；之后实现预设选择与 `extract` 模式（`STATUS_EXTRACTED` 与 `时间不足` 的路由已在 `50ef240` / `8f2e6b0` 接好，`ExtractionBudget` 还缺构造方）。预设卡片实测（`tests/fixtures/bagel/p12-preset-panel.json`）：面板 `预设组合(2/5)`，两张卡的价值是 `6600` 与 `29500`，卡面只有 `×`、`详情` 和右卡一行默认名 `未命名方案`，页脚是 `覆盖预设`/`应用预设` —— 没有可区分的自定义名称；`loadout_preset` 按名称匹配还是按价值/序号选，先问用户，不要拿 `未命名方案` 当标识。
3. **困难解锁后采 `combat`**：录一段真实帧率的控制器 HUD 战斗，验证 `BagelCombatGuard` 的开启与清场判据（3 秒规则在 1 fps 重放里分不出优劣，未改；`in_run_hud()` 已是手柄局内门，不需要换判据）。
4. S8/V6：用户切前台手动录一条三点路线，核对 `version: 3`、`load_catalog()`、设置可选、退出入仓不计失败。
5. S5 `run` 验收 V3 仍阻塞在高危解锁。

## 方案摘要

完整方案的耐久副本：会话 artifact `local://bagel-automation-plan.md`（交接包内 `plan/bagel-automation-plan.md`）。要点：S0 拖拽时序 → S1/S2 移植注册 → S3 后台手柄适配 → S4 十二个实机探针 → S5 `run` 验收（高危、3 局、7 条样例各 ≥3 局）→ S6 `extract`（常规 10 局 ≥8 次撤离、余量不足时暂停退出）→ S7 `combat`（困难、守卫路线打完续走、全灭回入口）→ S8 录制。
