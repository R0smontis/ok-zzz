# 贝果计划移植：交接说明（2026-11-24）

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
| S6 `extract` | 未开始实现 | 只有计时读取 `vision/timer.py::read_remaining_seconds` / `ExtractionBudget`、路线 v3 与末尾撤离点约束 |
| S7 `combat` | 骨架 | `operation/combat.py::BagelCombatGuard` 已写并接进 `BagelRouteWalker(combat=...)`，有 `tests/test_bagel_combat.py`；没有任何模式启用它 |
| S8 `record` | 离线完成 | 热键 1–6、8（撤离点）、退格、F8 保存；三点离线录制与 Qt 下拉已测；未实机录制 |

### S4 探针

| 探针 | 结果 |
|---|---|
| P1 定位 | 实机 `3024×1898` 客户区 200 帧：原裁剪 0/200，按 HUD 比例还原后 200/200（仅改建工程区出生点附近）。`vision/map_locator.py::crop_minimap` |
| P2 局内标识 | 宿主普攻模板在手柄画面不命中；`in_run_hud()` 用计时 + 队长血量 + `RB` |
| P3 提示行 | 只采到「助战物资」一种提示，`interact_key_f_pad` 已建；容器、房卡、搜查面板未采 |
| P4–P7 | 未做：需要在局内走到容器，且用户未批准改难度配置跑自动 run |
| P8 退出 | 已验证：Start → Y → A（仅保留安全箱）→ `DEFEAT` 继续 A → 仓库 Start 返回 |
| P9 菜单 | 首页、选图、难度、备战入场、三种入场提示、结算、空仓库返回均已验证并有回放测试；有物入仓、出售未验证 |
| P10 转向 | 右摇杆 30/50/100/200 ms 平均 3.1°/5.6°/12.4°/25.7° → 后台死区 4.7° / 7.9°（`route/tuning.py`） |
| P11 碎步 | 左摇杆 50/100/200/500 ms 平均 0.7/1.6/2.1/6.8 px → 后台碎步 0.05 s，半径不变 |
| P12 | 预设面板 = 焦点离开代理人槽后**长按 X 1 s**；卸装 = 焦点在已装备槽**短按 X**（Y 是出售，禁止）；撤离/VICTORY 只有他人录像证据；局内背包键、敌人 HUD 未采 |

## 用户的约束（必须遵守）

- 中文回复；工作在 `D:`，临时文件放 `D:/Temp` 并清理。Git 用 `git -c safe.directory='*'`；提交用 eval 的 `commit` 草稿只提交自己的改动。
- 用户自己启动并登录游戏。每次启动游戏、或跑会**消耗武备耐久**的局（`extract`/`combat`）前重新取得同意。
- 不推进主线、不自动修复/重造武备、不改用抢前台的物理鼠标。
- 不得为了测试悄悄改贝果默认难度（`config/01/one_dragon/bagel.yml` 现为 `高危`）或打开自动出售。用户 2026-11-24 的答复：不确定常规与高危内容是否一致，**常规自动采样暂缓**；允许把战术道具卸回仓库（已做）；预设应用与撤离采样「不便就暂缓」（已暂缓）；路线录制以后再做。
- 「已送达」≠「已生效」：每步用新帧核验状态/焦点再发下一步；未知弹窗保留现场，不点确认。
- 不要把常规局成功当成 V3 高危验收。

## 当前现场

- 游戏：用户的 ZZZ 窗口停在贝果主页面（迷宫诡域首页），未接管。备战携带已为零（战术道具「隐匿×1」已用 X 卸回仓库）。
- 调试实例 `bagel-live-entry` 仍在运行（`main.py --live-debug`）。先 `tools/live_debug.py status` 读最新 hwnd/PID，别信旧值；不要再起第二个实例。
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

## 下一步（按优先级）

1. **等高危解锁或用户批准常规采样**再做 P3–P7：容器提示模板、多行选行、开箱/长按、电子保险箱 QTE、搜查面板入箱（拖拽→双击→手柄键依次试，均无效即停止报告）、有物入仓。常规与高危路线不同（上游另有两条「非高危」路线，需手动在路线设置里开启）。
2. S6：取得耐久局同意后采样「应用预设」(A) 的确认/耐久提示、撤离锚点「长按 F」、`VICTORY` 结算；实现 `operation/loadout.py::BagelChooseLoadout`、`STATUS_EXTRACTED`、`is_bagel_result` 区分 VICTORY/DEFEAT（只看标题字样，撤离点一栏可能为「无」），把 `ExtractionBudget` 接进 `BagelRouteWalker._move_toward()`。预设没有可读名称，`loadout_preset` 的 LCS 匹配需改成按价值或序号选择，先问用户。
3. S7：困难解锁后实录守卫路线，验证 `BagelCombatGuard` 在手柄画面上的「3 秒无敌情且攻击 HUD 可见」判据（宿主普攻模板在手柄画面不命中，可能需要换成 `in_run_hud()`）。
4. S8/V6：用户切前台手动录一条三点路线，核对 `version: 3`、`load_catalog()`、设置可选、退出入仓不计失败。

## 方案摘要

完整方案的耐久副本：会话 artifact `local://bagel-automation-plan.md`（交接包内 `plan/bagel-automation-plan.md`）。要点：S0 拖拽时序 → S1/S2 移植注册 → S3 后台手柄适配 → S4 十二个实机探针 → S5 `run` 验收（高危、3 局、7 条样例各 ≥3 局）→ S6 `extract`（常规 10 局 ≥8 次撤离、余量不足时暂停退出）→ S7 `combat`（困难、守卫路线打完续走、全灭回入口）→ S8 录制。
