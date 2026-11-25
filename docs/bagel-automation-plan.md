# ok-zzz「迷宫诡域：贝果计划」自动化方案

目标仓库：`D:/ok-zzz-dev`（origin `R0smontis/ok-zzz`，HEAD `1c7b4e5 release: v0.2.17`，GPL-3.0）。
本文件只是方案，尚未改动仓库。

## 1. 已确认的决策

| 项 | 决定 |
|---|---|
| 交付顺序 | 分阶段：A 跑刀 → B 撤离跑刀 → C 战斗流；D 高危肃清不做 |
| 输入模式 | 第一版就必须支持后台手柄模式；前台键鼠同时保留 |
| 实机采样 | 由我在本机开游戏采样，每次启动前先征得同意 |
| 代码落位 | `src/zzz_od/application/bagel/` 一等应用 |
| 装备与角色 | 用游戏内「预设组合」，自动化按序号或名称选中并核对 |

## 2. 调研结论

### 2.1 玩法（3.1 上线，当前 3.3 赛季「古怪试炼」，2026-12-02 进 3.4）

- 入口：快捷手册 →「作战」→「周期征讨」→「迷宫诡域」→ 主页面「前往空洞」→ 选图 → 选难度 → 备战页 →（高危）投资页 → 确认。
- 备战页 10 槽：3 个代理人武备槽、3 格队伍装备（异体刃 / 抗蚀器 / 背包）、4 格道具；有「预设组合」按钮。
- 代理人等级和面板由武备决定，驱动盘无效；每局扣武备耐久 1 / 2 / 3（常规 / 困难 / 高危）。
- 撤离方式：撤离锚点（常有守卫）、地铁付费撤离（点前无怪）、尾王、猎犬领域；手动退出只保留安全箱（上限 5 格）。
- 困难剩 5 分钟、高危剩 10 分钟时普通和付费撤离点关闭；单局 24–25 分钟。
- 高危失败全损且无医疗站；常规 / 困难可复活，下局可回原位拾回。
- 容器取舍：电子保险箱保底 1 件贵重品（光圈 QTE）；机械保险箱长按交互，≥4 格才值得看；公文包 ≥2 格、垃圾桶 ≥3 格才看；武备箱出图纸。
- 猎犬按背包金额触发；把高价物放进安全箱可压低金额规避。3.2 之后旧的杀狗流程已不稳定。

### 2.2 上游插件 `Cora093/zzz-bagel-plugin`（v0.6.2，commit `e49672b`，GPL-3.0）

- 已实现：入口状态机、零携带核对、小地图定位（23 张图层，分层 NCC）、朝向识别、按路线行走、门 / 电梯 / 房卡门、容器交互、电子保险箱光圈 QTE、按优先级入安全箱、ESC 退出、入仓、按规则出售、自动买房卡。
- 未实现：战斗、敌人或猎犬检测、撤离点导航。
- 自带 16 条路线：雅努斯 5 条高危 + 2 条非高危跑刀路线，城郊 3 条房间段 + 6 条入口段。
- 坐标全部在 1920×1080 截图空间，与 ok-zzz 的逻辑分辨率归一化一致。

### 2.3 对 ok-zzz 的可移植性（实测对照）

- `one_dragon.*` → `onedragon.*` 为机械改名，插件用到的宿主符号在 ok-zzz 基本都在。
- 缺口：
  - `DragTiming` 与 `drag_to(timing=)` 不存在（`pc_controller_base.py:449` 只有 `duration`）。
  - `one_dragon_qt` 不存在，插件的设置页和路线编辑器不能直接用。
  - 路线编辑器依赖 `QtWebEngineWidgets`，ok-zzz 排除了 `pyside6-addons`。
- 上游对后台模式只有局部分支（已核对 `e49672b` 源码）：
  - `operation/store.py:69-72,775-777` 与 `organize_backpack.py:490-491` 按 `ctx.controller.background_mode` 选前后台两套拖拽时序。
  - `operation/operation.py:47-61` 在后台只重置手柄按键、不打断鼠标拖拽。
  - 交互提示选行固定用 `mouse_event` 滚轮（`operation/operation.py:32`），没有后台分支。
  - 除此之外全仓 `bagel/**/*.py` 没有其他 `background_mode` / 手柄相关分支；行走与转向在后台下是否可用未验证。
- ok-zzz 的 controller 同样有 `background_mode` 属性，上游这几处分支可原样保留。

### 2.4 ok-zzz 现有可复用能力

- 自动战斗嵌入：`ctx.auto_battle_context.init_auto_op / start_auto_battle / stop_auto_battle / check_battle_state`。
- 敌人存在判据：`battle_presence.detect_battle_presence`（血条 / 方向箭头）。
- 未识别代理人降级到通用战斗逻辑。
- 入口复用：`Transport`、`CompendiumChooseCategory`、`BackToNormalWorld`。
- 后台输入原语：`move_mouse_relative` 在后台走 `_gamepad_turn`（右摇杆满偏，时长 = 像素 / 1000 px/s，开环）；`click` 支持窗口消息和 `gamepad_key` 替代；`_background_drag` 走 `window_input.drag`；`scroll` 在后台走 `window_input.scroll`。
- 后台 UI 导航约定：`src/navigation/**` 手柄逐帧焦点核验。

## 3. 打法选型

| 模式 | 配置 | 收尾 | 默认难度 | 阶段 |
|---|---|---|---|---|
| A 跑刀 | 零携带 | 塞满安全箱后退出 | 高危（可选常规 / 困难） | M1–M2 |
| B 撤离跑刀 | 预设组合（背包，可选黄金邦布 / 骸蚁） | 走到地铁付费撤离点 | 常规 / 困难 | M3 |
| C 战斗流 | 预设组合（武备 + 队伍） | 遇敌自动战斗，清守卫后锚点撤离 | 常规 / 困难 | M4–M5 |

- 默认地图雅努斯幻境（插件的 7 条跑刀路线都在此图）。
- B / C 默认不上高危（失败全损）。
- 所有模式的兜底：先把高价物放进安全箱，出问题就手动退出。

## 4. 单局流程

```mermaid
flowchart TD
  A[检查运行条件] --> B[入口: 手册→周期征讨→主页面]
  B --> C[选图/选难度]
  C --> D{模式}
  D -->|A| E1[核对零携带/清空战备]
  D -->|B/C| E2[选预设组合+核对耐久]
  E1 --> F[确认弹窗→加载]
  E2 --> F
  F --> G[小地图定位→匹配出生点]
  G -->|无路线| X[退出重开, 不计失败]
  G --> H[按路线行走]
  H --> I[容器: 点按/长按/光圈QTE]
  I --> J[按优先级入安全箱/背包]
  J --> H
  H -->|遇敌 B/C| K[自动战斗→重定位]
  K --> H
  H -->|路线完成或时间预算到| L{收尾}
  L -->|A 或兜底| M[暂停菜单→退出战斗→确认]
  L -->|B/C| N[导航到撤离点→交互撤离]
  N -->|失败/关闭| M
  M --> O[结算→入仓→按规则出售]
  N --> O
  O --> P[返回主页面→判断局数/连败]
  P --> C
```

## 5. 架构与文件落位

### 5.1 新增包 `src/zzz_od/application/bagel/`

目录和文件名与上游保持 1:1，便于后续对比上游差异。

| 路径 | 来源 | 说明 |
|---|---|---|
| `bagel_const.py` `bagel_config.py` `bagel_run_record.py` `bagel_app.py` `bagel_factory.py` | 上游 `const / config / run_record / app / factory`，按仓库命名约定改名 | `*_factory.py` 才会被 `app_registry` 自动注册 |
| `operation/*.py`（19 个） | 上游 `bagel/operation/` | 入口、容器、QTE、入箱、退出、结算、出售、买卡 |
| `route/*.py`（8 个） | 上游 `bagel/route/` | 行走状态机、输入线程、路线模型与存储、出生点匹配、录制 |
| `vision/*.py`（11 个） | 上游 `bagel/vision/` | 定位、朝向、提示行、格子状态、物品识别 |
| `defs.py` `screens.py` `stats.py` `screenshot.py` `diag.py` | 上游同名 | 路径锚点从 `PLUGIN_DIR` 改为仓库 assets 根 |
| `combat.py` `extract.py` `loadout.py` `timer.py` | 自研 | 见第 7 节 |

不移植：`bagel/gui/**`、`bagel/web/index.html`、`app_setting.py`、`plugin.json`、`usage.py` 中面向插件商店的文案。

### 5.2 宿主补丁

- `src/onedragon/base/controller/drag_timing.py`：新增 `DragTiming`，按上游 OneDragon 实现移植。
- `pc_controller_base.py:449` `drag_to` 增加 `timing` 参数；先用 LSP 查全部调用方，旧调用保持 `duration` 语义不变。
- 交互提示选行、手柄版交互按键等后台原语，见第 6 节。

### 5.3 资源

- 10 个屏幕 YAML 并入 `assets/game_data/screen_info/` 与 `_od_merged.yml`。
- 模板：`assets/template/bagel/`；键鼠版沿用上游，手柄版由实机采样新增。
- 数据：`assets/game_data/bagel/`（地图图层 + `layers.json`、`spawn_points.yml`、`keycard_rooms.yml`、`routes/*.sample.route.json`、`item_badges/`）。
- 运行数据：`plugin_data/bagel/`（自定义路线、路线统计 7 天、失败截图 3 天且 ≤500 MB）。

### 5.4 任务层与界面

- 运行 `tools/gen_app_tasks.py` 重新生成 `src/tasks/app_tasks.py` 与 `app_options_data.py`。
- 补 `OPTION_LABELS`、`TASK_DESCRIPTIONS`、`i18n` 的 `ok.po`。
- `tests/test_app_options.py:38` 计数 29 → 30；确认 `tests/test_task_layout.py:26` 的 `<= 22` 上限仍满足。
- 配置项：模式、地图、难度、成功局数上限、连续失败上限、图纸优先、自动出售（默认规则 / 不出售）、预设组合序号、撤离方式、单局时间预算。
- 嵌套出售规则 `clean_steps` 第一版不进界面。
- `THIRD_PARTY_NOTICES.md` 增加插件署名与固定 commit。

## 6. 后台手柄模式适配（第一版必须项）

后台模式下游戏以手柄为当前输入设备，界面提示图标和交互方式都会变。这部分是第一版最大的工作量和风险。

| 环节 | 上游做法 | 后台方案 | 需实机确认 |
|---|---|---|---|
| 转向 | 鼠标相对位移，近乎即时 | `_gamepad_turn` 右摇杆定时偏转；沿用上游 `_TurnWorker` 的朝向闭环与 `turn_ratio` 学习，另立一组摇杆常量（死区、单次上限、切片间隔） | 摇杆转向的最小可控角度与延迟 |
| 前进与小步 | W 键按压 30–500 ms | 左摇杆；重测短按位移表 | 各时长下的位移 |
| 冲刺 | 按住前进 + 周期点闪避 | 手柄默认闪避与交互同为 A 键，容器或门附近禁用冲刺 | 局内手柄键位是否与常规一致 |
| 交互 | F 点按 / 长按 | `controller.interact`（手柄 A） | 长按撬锁和刷卡的时长 |
| 交互提示选行 | 原始滚轮事件 | 优先手柄方向键；备选 `window_input.scroll` | 手柄下的选行键 |
| 提示图标识别 | F 键图标模板 | 新增手柄图标模板，按当前输入模式选用 | 手柄版提示行布局 |
| 光圈 QTE | 鼠标点屏幕中心 | 手柄确认键按时序点按 | 按键延迟对命中窗口的影响 |
| 入安全箱 | 鼠标拖拽 | `_background_drag`（窗口消息）；不响应则改手柄焦点操作 | 窗口消息拖拽是否生效 |
| 菜单界面（入口、备战、仓库、出售） | 固定坐标鼠标点击 | 优先窗口消息点击；不响应的界面改用 `src/navigation/` 手柄焦点导航 | 各界面对窗口消息的响应 |
| 暂停与退出 | ESC | 手柄 `menu` 键 | — |

- 实现方式：在 `route/input_worker.py` 和各 operation 里，通过 `ctx.controller` 现有抽象分支，不复制两套状态机。
- 前台键鼠路径保留上游常量，作为对照和回退。

## 7. 自研部分

### 7.1 装备与角色（`loadout.py`，M3）

- 备战页点「预设组合」，按配置的序号或名称 OCR 选中。
- 核对 10 槽占用与武备耐久；耐久不足则停止并提示，不自动修复。
- 逐条处理弹窗：未满编、装备价值不足、未装备武备、未穿戴队伍装备、零投资；高危投资默认 MIN。
- 推荐队伍写入文档：直伤优先；小光 / 叶瞬光 / 蕾米跑图快；凯撒护盾容错。

### 7.2 撤离（`extract.py` + `timer.py`，M3）

- 路线 JSON 增加点类型 `extract`，schema 升到 v3，旧路线向后兼容读取。
- 撤离点坐标用录制器在上游地图坐标系里实录；dukezzz 的世界坐标只作位置参考。
- 局内倒计时 OCR + 时间预算：到撤离点关闭时间加安全余量前必须到达；来不及或交互失败就回退到手动退出。
- 出发去撤离点前，把最高价物品放进安全箱。

### 7.3 战斗（`combat.py`，M4–M5）

- 贝果局内普攻键常驻，不能用它判断进战。行走时每帧调用 `detect_battle_presence`，命中则暂停行走、启动自动战斗；敌人证据消失一段时间后停止，重定位，从最近路线点续走。
- 战斗模板用预设对应队伍的 `auto_battle`，默认「全配队通用」。
- 第一版不用佩洛伊斯格挡 / 暗杀和骸影。
- 单人倒地走医疗站点；全灭、超时、战斗超上限走兜底退出。
- 猎犬：靠“高价物进安全箱”规避；检测到就兜底退出，不尝试击杀。

### 7.4 失败保护

- 沿用上游：连续失败上限（默认 5，全局与单路线各计）、连续 3 局空手停止、无路线出生点免费重开、失败截图。
- 新增：单局总时长上限、战斗时长上限、耐久耗尽即停、停止或异常时释放全部按键和摇杆。

## 8. 里程碑与验收

验收一律在后台手柄模式下进行；前台键鼠只做冒烟。

| 阶段 | 内容 | 验收 |
|---|---|---|
| M0 实机采样 | 手柄模式下的截图和录像：提示行、交互图标、QTE、搜查面板、仓库、备战、预设组合、倒计时、撤离交互、战斗 HUD；测摇杆转向与短步位移；验证非 1080p 下定位精度 | 第 10 节未知项逐条关闭或改方案 |
| M1 骨架 | 宿主补丁、应用注册、入口、退出、结算、返回 | “进局即退出并入仓”连跑 5 局 |
| M2 跑刀（模式 A） | 定位、朝向、后台行走、容器、QTE、入箱、出售 | 雅努斯 7 条样例路线各成功 ≥3 局 |
| M3 撤离跑刀（模式 B） | 预设组合、背包整理、倒计时、`extract` 点 | 常规难度整包撤离成功率 ≥80% |
| M4 遭遇战 | 自动战斗嵌入、医疗站、战后续走 | 有守卫路线可走完；全灭时安全箱内容保住 |
| M5 战斗流（模式 C） | 困难难度战斗路线、猎犬规避 | 另行评估，不承诺成功率 |
| M6 工具与文档 | 热键路线录制、README、技术文档 | — |

每个阶段完成后停下汇报，再进入下一阶段。

## 9. 测试

- 移植上游测试：`test_prompt_list`、`test_unlock_safe`、`test_input_worker`、`test_route_interaction`、`test_round_perf`、`test_buy_keycard`。
- 新增识别逻辑用 M0 采样截图做 fixture，放 `tests/fixtures/bagel/`（仓库已有同类惯例）。
- 路线 schema v3 的读写与 v2 兼容性用属性测试覆盖。
- 更新仓库卫生测试的计数；每阶段跑 `pytest tests`（改动相关文件）。
- 实机验证记录写入 `docs/`，沿用仓库“后台核验”的记录格式。

## 10. 风险与未知项

- 手柄模式下的交互提示选行键、提示行布局、搜查面板和仓库的操作方式未知；若窗口消息拖拽和点击都不生效，入箱与出售要整体改写为手柄焦点操作。
- 摇杆转向是开环定时，精度低于鼠标；上游的到达半径 3 px、容器小步半径 1.9 px 在后台可能达不到，需要放宽或增加修正步。
- 贝果局内战斗 HUD、头像条、闪避闪光是否与常规一致未知，决定自动战斗能否直接复用。
- 撤离锚点激活方式、付费撤离价格、骸影和药剂键位、倒计时位置未知。
- 解锁条件来源不一（绳网 20 级加主线，或 40 级）；账号是否已解锁各难度需在 M0 确认。
- 2026-12-02 的 3.4 会重置安全箱临时扩容并改赛季标题，模板和标题识别届时要复核。
- 上游迭代快（v0.6.2 于 2026-11-23 发布），移植后需定期对比差异。
- 插件大文件（`route_store.py`、`pick_keycard.py`、`organize_backpack.py` 等）只确认了接口和常量，函数体未逐行读过；在 ok-zzz 里能否跑通未验证。
- B / C 模式实跑消耗武备耐久；高危零携带失败只损失背包内物品。

## 11. 主要来源

- 插件：<https://github.com/Cora093/zzz-bagel-plugin>，文档 `docs/entry.md`、`container.md`、`settle.md`、`routes.md`
- 上游讨论：OneDragon issue #2769、PR #2820
- 攻略：<https://forum.gamer.com.tw/C.php?bsn=74860&snA=10619>、<https://forum.gamer.com.tw/C.php?bsn=74860&snA=10531>、<https://taptap.cn/moment/868871930252363916>、<https://3h3.com/news/252772.html>、<https://www.enjoygm.com/zh-TW/blog/zenless-zone-zero/zzz-enigma-of-labyrinth-operation-bagel-event-guide>
- 数据：<https://dukezzz.com/>（`janus-data.json`、`suburbs-data.json`、`research/*-source-locations.json`、`item-catalog.json`）
