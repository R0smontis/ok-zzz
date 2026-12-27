# 实时调试与游戏控制

实时调试接口用于在「不抢前台、不移动物理鼠标」的前提下观察游戏实时画面、识别状态、线程栈，或通过本机脚本接管手柄/窗口消息并执行节点演练。

## 开启与关闭监控

实时调试默认关闭。在「游戏连接」页选好游戏窗口后，可通过以下三种方式开启只读监控，无需按 F9 或启动诊断录制。

1. **界面手动开启**：在「调试 → 实时调试与控制」点击「开始监控」。
2. **启动参数或环境变量**：`python main.py --live-debug`，或设置环境变量 `OK_ZZZ_LIVE_DEBUG=1` 后启动。
3. **运行中按需唤醒（供本机脚本 / Agent）**：

   ```powershell
   python tools/live_debug.py --root <运行目录> enable
   ```

   客户端在运行目录写入 `debug/live/request`，主程序每 0.5 秒轮询一次，删除该文件并开启监控；客户端等待会话就绪后输出接口地址（默认超时 15 秒，可用 `--timeout` 调整；已开启时直接返回现有会话）。

**控制生命周期与安全边界**：

- 点击「接管控制」或发送 `acquire` 会先停止当前自动任务，复用账号选定的 Xbox 或 DS4 虚拟手柄。响应中的 `gamepad_type` 表示实际设备。点击「释放控制」或发送 `release` 会松开按键，还原原控制器和键位。自动任务需重新启动。
- 独立桌面实测 DS4 会出现标题无响应和菜单焦点漂移。确认游戏和引擎同在独立桌面、用户正在使用 Default 时，DS4 配置临时使用 Xbox。接管和 `step --once` 返回 `gamepad_fallback=isolated_desktop`，账号设置保持原值。`map` 沿用传送模块的 `minimap` 快捷键，`menu` 和 `compendium` 也使用当前手柄的账号映射。`pad_back` 保留物理键名，对应 Xbox Back 或 DS4 Share。
- **自动释放条件**：接管后超过 **60 秒**未发送操作或 `heartbeat`、切换游戏窗口、窗口最小化或分辨率变化时，自动释放控制与按键。
- **停止监控**：点击「停止监控」会一并关闭 HTTP 接口、输入监听和调试控制；此后需重新请求才会再次开启。实时监控仅保留最近 **600 条**事件，长期归档请使用「画面与日志诊断」录制或 `bundle` 导出。

---

## 运行目录与本机客户端

接口每次启动分配随机端口，仅监听 `127.0.0.1`。地址与随机 Bearer Token 保存在运行目录的 `debug/live/session.json`（程序退出时自动删除；**切勿将 `session.json` 打包进公开问题附件**）：

| 运行形态 | `<运行目录>` 路径 |
| --- | --- |
| 源码直接运行 | 项目根目录（如 `D:\ok-zzz-dev`） |
| Windows 独立版 | `%LOCALAPPDATA%\ok-zzz` |

安装包不附带源码树的 `tools/` 目录；在源码环境运行 `tools/live_debug.py`（或 `python main.py --live-client`），把 `--root` 指向目标实例的 `<运行目录>` 即可连接：

```powershell
# 查看实时状态、抓取单帧 PNG、读取事件流、导出完整现场包
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" status
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" frame D:\Temp\live-frame.png
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" events
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" bundle D:\Temp\live-bundle
```

`frame` 和 `bundle` 的截图与同名 JSON 使用同一个帧 ID。若画面已被淘汰或截取时窗口已改变，命令会报错，不会改存更新的画面。

向 `command` 子命令传 JSON 时，建议写入文件后用 `@文件路径` 传入，避免 PowerShell 引号转义问题：

```json
{"op": "acquire", "mode": "gamepad"}
```

```powershell
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" command @D:\Temp\command.json
```

---

## 快速核验

从源码根目录运行以下命令。连接独立版时，在子命令前加 `--root "$env:LOCALAPPDATA\ok-zzz"`。用 `--output` 指定结果文件，截图、识别结果和会话文件各用独立路径。

```powershell
python tools/live_debug.py inspect
python tools/live_debug.py guards
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" daily-plan
python tools/live_debug.py snapshot D:\Temp\map.png --roi 1390 15 480 950
python tools/live_debug.py wait --node 搜索传送点循环 --stable 2 --timeout 90
python tools/live_debug.py wait --app bagel --counter 6 49 --stable 1 --timeout 120
python tools/live_debug.py inspect --bagel-map 城郊幻境
python tools/live_debug.py inspect --patrol-near former_employee_community_3 1410 1060 65
python tools/live_debug.py wait --app world_patrol --stalled 30 --save D:\Temp\stalled.png
python tools/live_debug.py wait --idle --timeout 600 --trace D:\Temp\patrol.jsonl
python tools/live_debug.py run App_ChargePlan --guard --trace D:\Temp\charge.jsonl --save D:\Temp\charge.png
python tools/live_debug.py run App_Bagel --guard --before 检查贝果运行条件 --save D:\Temp\bagel-check.png
python tools/live_debug.py run OneDragonDailyTask --app suibian_temple --guard --before 识别初始画面 --timeout 180
```

| 命令 | 核验方式 |
| --- | --- |
| `focus-check` | 独立采样 Windows 输入桌面、前台菜单和系统窗口。无需启动游戏或调试会话，全程只读。 |
| `daily-plan` | 读取保存的每日队列，列出刷本计划、可能消耗的资源及异常选项。无需启动游戏或调试会话。 |
| `inspect` | 查看当前应用、生效参数、排队任务、最内层节点、节点耗时、上次进展距今时间和最近运行结果。 |
| `guards` | 列出当前服务支持的应用和消费断点。新增应用随服务端代码更新。 |
| `snapshot` | 固定一个帧号，保存遮挡 UID 的 PNG、同帧 OCR 和任务摘要。识别区域按 1920×1080 输入左上角及宽高。 |
| `wait` | 同时满足所有指定条件才返回。文字或图像条件按不同帧计数，任务条件按不同观测计数。可用 `--idle --hit 节点名` 核对演练结束。 |
| `run` | 只启动一次。按会话和启动批次核对任务结果。超时只结束观察，先用 `inspect` 核对活动任务。 |
| `step` | 在已有接管下执行一次动作。加 `--once` 可在任务空闲且无人接管时临时使用账号手柄。命令要求一个全新目录，用于留存操作前后两帧。重复使用该目录会在发出动作前结束。 |

开战前可运行 `python tools/live_debug.py focus-check --seconds 4`。全部采样通过时 `ready` 为 true，退出码为 0。系统窗口占用、焦点查询超时、线程调度延迟或采样失败时退出码为 1。`blocked` 按系统界面种类计数，`slow_queries` 统计单次查询超时，`late_samples` 还包含连续采样间隔过长。输出只含计数和耗时，实际操作仍逐次核验焦点。

用 `python tools/live_debug.py focus-check --seconds 8 --details` 排查慢查询。返回的 `phases` 分别列出输入桌面、前台窗口、系统快捷键、菜单、系统窗口和再次核验时的样本数、超时次数、最长耗时及第 95 百分位耗时。各项按实际执行顺序计时。一次查询已识别系统界面时，后续步骤不采样。前一项耗时长也会推迟后面的查询，单靠这一张表无法确定造成延迟的程序。

`stability` 按系统窗口遮挡、查询超时和采样中断分段。`slow_seconds` 是超时查询本身的总耗时，`longest_clean_ms` 是最长连续正常采样时长。每段都从满足 `settle_ms` 的第一份正常样本开始，统计之后还有观测的段数 `windows_after_settle`、最长时长 `longest_after_settle_ms` 及总秒数 `seconds_after_settle`。长按经常中断时，可用这些值对照所需时长。它们描述刚结束的采样区间，实时输入仍由手柄保护逐次核验。

`--guard` 启用服务端登记的断点。单项任务使用类名，一条龙需指定一个 `--app`。可重复使用 `--before` 追加动作或节点名称。旧服务、未登记应用和不匹配的组合会在启动前报错。断点覆盖 `guards` 列出的操作，之前的登录、领取奖励和导航仍会执行。

`guards` 为每个配置返回可直接传给客户端的 `argv` 参数列表。咖啡和通知使用一条龙单项入口。例如 `run OneDragonDailyTask --app notify --guard` 在“发送通知”节点执行前结束。配置名 `App_Notify` 和 `App_Coffee` 仅供查找配置。

后台手柄可用 `run OneDragonDailyTask --app coffee --before 咖啡店-确认对话点单 --before 点单 --before 不占用点单确认 --before 结束后运行体力计划` 核对两家对话式咖啡店的首次点单选项。普通 `--guard` 更早结束，适合只验证能否到店。

`run --save` 先识别结束画面，再按相同帧号取图。原帧过期且本次任务已结束时，客户端在 5 秒内最多再向同一任务请求两帧。窗口、尺寸、当前任务、控制权、运行结果或断点变化即结束补图。该过程只读，任务只启动一次。收到 `capture_error` 时可用 `last_run`、`reached_breakpoint` 和时间线判断任务本身的结果。

实战模拟室指定卡片数与现有方案不同时，体力计划的手柄演练会在打开编辑菜单前结束。数量相同则检查到“下一步”。单独设置 `--before 实战模拟室-保存方案` 会在编辑页停留，尚未保存。

只验证一局时，为体力计划或恶名狩猎指定 `--before 战斗结果-再来一次`，在结算页发送 X 或点击重开前核对。`--before 恢复电量` 在结算重开时只拦截实际出现的补电弹窗，电量充足时自动接管下一局。禁止补电和合成时同时指定 `--before 确认恢复电量 --before 合成电池`。「结束后运行体力计划」是咖啡流程中的检查节点，命中它时还需核对配置和后续任务。

用 `--trace` 为 `run` 或 `wait` 指定一个新的 JSONL 文件。首次采样、节点变化、进入战斗、手柄拦截和恢复会产生记录，状态稳定时每 15 秒记录一次。时间线省略截图、OCR 原文和连接凭据。最后一行包含 `workflow` 与命令结果 `success`。判断任务结果请看 `task_reason`，判断等待条件和断点分别用 `matched` 与 `reached_breakpoint`。配置或初始化抛异常时，`task_error` 只记录异常类型，详情可在本机任务日志里查看。

结果中的 `reached_breakpoint` 与 `stopped_before` 表示本批次实际到达的断点。任务提前结束时检查 `notice`、`error` 和 `last_run`。等待超时或取图失败后先核对 `launched`，避免重复启动。手动结束排队任务会取消相应断点。

### 每日队列预检

```powershell
python tools/live_debug.py --root "$env:LOCALAPPDATA\ok-zzz" daily-plan
.\ok-zzz.exe --live-client --output "$env:TEMP\daily-$([guid]::NewGuid()).json" daily-plan
```

`items` 按已勾选的执行顺序列出任务。可检查 `resources`、`settings` 和 `plan`。咖啡店的后续刷本计划在 `afterwards` 中。刷本计划明确保存为 `[]` 时报告计划为空，尚未填写时读取当前账号计划。报告省略账号名、自定义队名和模板名。

`valid` 表示保存的配置通过预检。计划为空、账号范围不一致或参数无效时会列出 `issues` 并返回退出码 1。执行时还会根据当日完成记录、实际体力、库存和解锁情况跳过部分任务。资源列表只说明可能使用的项目。预检不会开始运行或授权消费。通过 `--output` 保存时应使用配置目录以外的新文件。

### 等待助手和战斗动作

```powershell
python tools/live_debug.py wait --assistant DodgeAssistantTriggerTask --battle-action dodge --min-actions 1 --timeout 90
python tools/live_debug.py wait --app withered_domain --battle-action normal_attack --min-actions 5 --stable 2 --save fifth.png
```

`inspect` 的 `settings` 取自当前应用已加载的配置。可在断点前核对咖啡店位置、后续刷本开关、体力计划条数和补电方式、随便观的派遣与采购、真·拿命验收的每日次数和预备编队编号、式舆的关卡与编队编号、贝果的难度与购买清仓开关。自定义预设只记录是否已设置。字段缺失表示本次未读取到有效值。`--trace` 在参数变化时保存摘要，`trace-summary` 按应用列出最后一次采样值。

`trace-summary` 的 `battles` 按时间列出最近几段战斗，`--limit` 控制段数。每段保留首尾画面文件名和实际采样到的首尾倒计时秒数。换队、采集失效和手柄拦截会分段，采样间隔内的时间不做推算。

`inspect` 的 `assistants` 列出已启用且运行中的助手。`wait --assistant` 同时核对当前任务，其他应用战斗中的动作不会满足助手条件。`--battle-action` 默认等待 1 次，可用 `--min-actions` 指定本轮累计次数。进入下一场战斗后重新计数。

`battle_actions.index` 是战斗上下文的轮次。`sent` 记录控制器已接受的按键请求，`skipped` 记录守卫拦截、设备拒绝或当前动作不适用。松键不计数。游戏中的命中或技能施放效果需结合画面核实。时间线在采样、节点变化及战斗结束时保存计数。

### 定位长时间等待和重复步骤

```powershell
python tools/live_debug.py trace-summary D:\Temp\patrol.jsonl --limit 3
```

命令直接读本地时间线，可以在游戏退出后使用，也可以检查仍在写入的文件。统计截止到最后一条完整记录，时间按相邻采样间隔计算。用 `frame_id` 和相对秒数定位对应画面。默认每类显示前 5 条，`--limit` 可选 1 至 50。

| 字段 | 判读方法 |
| --- | --- |
| `finished`、`result`、`hit` | 分别表示时间线是否结束、命令与任务结果、曾到达的断点。命令成功也可能是按要求在出战前中止 |
| `longest_steps` | 同一任务、指令、节点及进度保持不变的最长时段。战斗、手柄拦截和过期帧单独计时 |
| `repeated_steps` | 一条指令内同一步骤进入至少 3 次，`visits` 列出各步骤的进入次数。可用来排查往返寻路和反复打开菜单 |
| `gamepad_waits` | 每次手柄拦截的原因、开始时间和观测时长 |
| `gamepad_delta` | 服务端手柄中断次数和等待秒数在观察期间的增量，包含两次采样之间的短中断。首条样本为起点 |
| `observed_seconds`、`battle_actions` | 各类状态的累计观测秒数，以及按战斗轮次去重的已发送、跳过动作数 |

### 从枯萎之都编队页续跑

```powershell
python tools/live_debug.py run App_WitheredDomain --before 出战
python tools/live_debug.py run App_WitheredDomain --resume-squad --before 出战
python tools/live_debug.py run App_WitheredDomain --resume-squad --timeout 1500
```

第一条命令进入已配置的副本并在出战前中止。可在编队页调整队员。第二条只复核当前编队并再次中止。第三条会实际出战，最多运行一局，保留购买、鸣徽催化和下一步断点。三条命令须使用同一个调试服务。进入其他任务后需从第一条重新开始。

接手要求上一次断点确实停在枯萎之都的出战节点。当前副本配置和领队须与断点一致，日、周计划仍有剩余次数，当前画面须两次通过后台编队识别。任一条件不符时结束，不经快捷手册重建队伍。

### 从迷失之地编队页续跑

```powershell
python tools/live_debug.py run App_LostVoid --before 出战 --timeout 180
python tools/live_debug.py run App_LostVoid --resume-squad --before 出战 --timeout 30
python tools/live_debug.py run App_LostVoid --resume-squad --timeout 2400 --trace D:\Temp\lost-void.jsonl
```

适用于手柄模式的特遣调查和战线肃清。第一条命令从核验过的副本详情进入三人编队并在出战前中止。第二条仅复核原队伍，第三条实际运行一局。原断点在同一服务内有效 5 分钟，复核沿用原到期时间。切换任务或重启服务会使断点失效。

`inspect` 和 `run` 的 `squad_checkpoint` 显示可接手的任务类名。程序在两次新截图中核对出战按钮、3/3 人数、三名队员的顺序、等级及试用标记。按下出战键前再次比对。切换账号、副本、挑战配置或预备编队，计划完成、画面不符时结束。矩阵行动有独立编队流程，使用 `--before 矩阵行动-开始挑战` 检查。

### 从式舆双队编队页接手

```powershell
python tools/live_debug.py run App_ShiyuDefense --before 出战 --before 多间-出战 --timeout 180
python tools/live_debug.py run App_ShiyuDefense --resume-squad --before 出战 --timeout 45
python tools/live_debug.py run App_ShiyuDefense --resume-squad --timeout 1500 --trace D:\Temp\shiyu.jsonl
```

第一条命令用于手柄模式的固定双队。到达出战前断点后，检查 `squad_checkpoint` 为 `App_ShiyuDefense`。此时可在本场编队页调整队员，保留两位队长。第二条仅复核，第三条实际出战。程序打开关卡详情比对防线编号，返回后再次核对两位队长、六个等级和 6/6。续跑只挑战当前防线。更换账号实例、改动编队号、降低挑战上限至当前防线以下、开启自动配队、启动其他任务或重启服务后，需重新取得断点。

原断点有效 10 分钟，复核不延长时间。多间模式和按属性自动选队使用正常任务流程。

### 核对路线和撤离

先查询当前游戏目录中的巡逻编号，再单独运行一条。

```powershell
python tools/live_debug.py patrol-routes
python tools/live_debug.py run App_WorldPatrol --patrol-route former_employee_community_3 --timeout 1800 --trace D:\Temp\patrol-south.jsonl
```

`--patrol-route` 只在这次调试中执行指定路线一次，使用当前战斗配置，进度留在内存。保留每日完成记录、路线清单、重试次数和结束后操作设置。这个入口会实际传送、移动和战斗。可用 `--before 传送` 在出发前检查。编号缺失或重复时结束，旧版服务会在启动前报错。清单的指令数是原路线长度，锁定传送点的步行路段另计。询问状态或观察超时不会停止运行中的路线。

`wait --counter 6 49` 等待当前计数为 6、总数为 49。路点、指令、游历小队和物资清理均可使用。与 `--app`、`--node` 一起指定可区分含相同计数的流程。快速经过的路点可指定 `--stable 1`。例如 `wait --app life_on_line --counter 80 80 --stable 1` 可观察真·拿命验收清理达标。

巡逻时用 `inspect` 查看 `step.navigation`。`position` 和 `target` 是大地图像素坐标，`distance` 是直线距离。普通行走、绕行和回溯分别显示 `route`、`detour` 和 `backtrack`。目标使用本次移动的实际路点。战斗中或未获得定位时省略此项。时间线在状态改变时附上坐标，持续移动时约每秒补一条。`trace-summary` 的 `last_navigation` 保留最后一次有效坐标和采样时间，便于核对受阻位置。

`inspect --bagel-map 城郊幻境` 在同一帧返回局内界面标志、楼层、坐标、匹配分数、朝向和引导点。支持雅努斯幻境、城郊幻境、黑水基地。暂停页和大地图下 `hud` 为假，位置为空。

单步可用 `--expect-bagel` 核对起点，用 `--until-bagel` 等待终点。两者都接收完整图层名、横坐标、纵坐标和像素半径。图层名取自 `inspect` 返回的 `bagel.layer`。起点、终点须属同一张地图，可以跨层。起点定位失败时不发送动作。动作结束后先释放临时控制，再等待目标位置连续出现，默认两帧。每次只发一次动作。

```powershell
python tools/live_debug.py step move_w debug/one-step --once --no-ocr --duration 0.25 --expect-bagel 城郊幻境/05_1_0 994 692 8 --until-bagel 城郊幻境/05_1_0 994 703 3
```

已走到撤离锚点时，可执行以下两次独立调试。第一条在长按前结束，第二条会实际撤离。

```powershell
python tools/live_debug.py run App_Bagel --resume-anchor --before 长按撤离锚点
python tools/live_debug.py run App_Bagel --resume-anchor --timeout 90
```

接手只运行撤离流程，保留正式任务的配置。两帧局内画面须显示相同的高亮锚点与按键。结算页留给下一次单独操作。接手前已到倒计时或结算页时会返回原因。

贝果的 `--guard` 包含清空启动战备、选择预设组合、入场及确认提示、零投资入场、兑换门卡、出售、合成、刷卡、回收遗失物、确认退出、安全箱入仓和批量转存。用 `guards` 查看本机当前版本的精确节点名。

### 临时单步和巡逻定位

空闲时可用 `--once` 做一次短按。服务先检查队列、战斗、助手和手柄租约，借用账号的手柄后再核对指定帧、窗口和焦点。动作结束或中途中断都由服务释放控制。已有接管的会话继续使用普通 `step`。

```powershell
python tools/live_debug.py step back D:\Temp\leave-map --once --expect 区域列表
python tools/live_debug.py step move_w D:\Temp\test-walk --once --duration 0.3 --settle 2 --no-ocr --patrol-near former_employee_community_3 1410 1060 65
```

`inspect`、`snapshot`、`step` 都接受 `--patrol-near ROUTE X Y RADIUS`，与 `--bagel-map` 互斥。先用 `patrol-routes` 查询路线编号。后三项是大地图的像素坐标与搜索半径。选用离角色最近的已知路点，缩小重复道路造成的定位误差。服务独立加载路线所在地图，运行中的巡逻保留自己的位置和缓存。

定位结果含 `patrol.route`、`patrol.position` 和 `patrol.heading`。位置为空时，单步只写入操作前证据。位置只表示指定半径内的小地图匹配，仍需查看路障和实际朝向。动作前后的结果分别在 `before.patrol`、`after.patrol`。长时间操作可用 `--settle` 延后采集，等游戏中角色站稳。

`delivered=false` 且 `partial=true` 表示曾有按键发出。目标在输入前发生变化时服务报告 `input_sent=false`，单步显示“未发送动作”。连接异常等无法判定送达的情况返回 `delivered=null`。先看最新画面并核对 `control`。若操作后的截图在分析前过期，客户端会在原等待期限内请求更新的画面，保持原窗口、分辨率和会话，不重放动作。

### 系统界面与手柄

手柄工作时会订阅输入桌面的 Windows 前台切换、系统菜单、弹出菜单、任务切换和桌面切换事件。切换发生在持键或输入检查期间时，独立线程立即请求手柄归零。切到普通窗口也可能中断当时的长按。恢复期间再切窗会重新计算稳定时间。订阅失败时仍逐次查询焦点，并由独立线程在最后一次有效采样超过 150 毫秒后请求归零。

用 `python tools/live_debug.py wait --gamepad blocked --timeout 120` 观察手柄拦截。用 `python tools/live_debug.py wait --gamepad resumed --timeout 1800` 等待同一设备经历过拦截并恢复。可附加 `--task`、`--trace`、`--save`。仅观察状态，任务继续运行。运行命令超时后，可用 `wait --hit 断点名` 继续观察原任务。

接管虚拟手柄后，`step pad_ls_up+ls_right D:\Temp\diagonal --duration 0.17` 同时向前和向右推左摇杆。两个方向合成等幅斜向，释放其中一个后保留另一个方向。系统界面接管会清除两个方向。

开始菜单、文件资源管理器、任务栏、系统搜索、系统菜单和文件对话框取得焦点时，虚拟 Xbox 和 DS4 会释放按住的按键、摇杆和扳机。游戏在独立桌面时仍检查 Windows 输入桌面。按下 Windows 键、菜单键、Ctrl+Esc、Alt+Tab、Alt+空格或点击系统窗口时会提前拦截。Windows 切换事件触发释放，持键期间约每 4 毫秒复核一次。切换后前台稳定 350 毫秒才读取新帧。地图移动按新位置重新计算，确认动作不自动重放。

焦点查询超过 150 毫秒会触发归零。仅发生查询超时、事件订阅连续且六秒内复核到同一窗口、进程和窗口类时，重新取得间隔至少 50 毫秒的两次有效采样后恢复。切窗、菜单弹出或丢失订阅均需完整等待 350 毫秒。每次新输入仍要重新检查焦点。

`gamepad_blocked` 表示当前拦截，`gamepad_interruptions` 与 `gamepad_wait_seconds` 是当前设备的累计次数和时长。`gamepad_last_interruption` 给出最近一次的开始时间和触发类别。拦截期间 `wait --stalled` 排除这段等待，`step` 拒绝发送动作。焦点观察核对窗口类、进程名、菜单和快捷键状态，鼠标按下时只临时定位所属窗口。虚拟手柄属于系统设备，焦点切换和设备归零间存在短暂轮询间隔。

`run` 返回的 `gamepad_delta.interruptions` 和 `gamepad_delta.seconds` 分别统计本次启动前至结束观察的新增拦截次数和秒数。补图时保留结束观察时的统计。设备计数回到零后从新基数继续计算。`trace-summary` 按时间线首尾采样计算，首帧前发生的拦截计入 `run` 的结果。

单步操作示例要求当前已接管，且画面上能逐行核对“返回”字样。

```powershell
python tools/live_debug.py step back D:\Temp\map-step-01 --expect 返回
python tools/live_debug.py release
```

任务空闲时可临时按一次按键，释放手柄后继续观察目标画面。实测从贝果备战页返回选图页，操作前后使用不同的文字区域。

```powershell
python tools/live_debug.py step back D:\Temp\bagel-back-01 --once --expect 预设组合 --roi 970 848 360 154 --until 前往备战 --after-roi 1330 806 560 234 --timeout 14
python tools/live_debug.py step back D:\Temp\back-world-01 --once --no-ocr --until-world --stable 2 --timeout 20
```

`--expect-world` 在按键前核对普通大世界。`--until` 可重复指定，要求所有文字各自整行匹配。`--until-world` 等待普通大世界。两个条件同时使用时都要满足，默认核对两帧。中间出现不匹配或过期画面时重新计数。每次单步只提交一次输入，等待期间只做观察。

`delivered` 表示输入是否送达设备，`matched` 表示是否观察到目标，`observed` 与 `stable` 分别为已核验帧数和连续匹配帧数。等待超时时会尽量保留最后一张已分析画面。部分送达时保留 `partial` 和按键计数，即使画面已达到目标也要检查中断结果。

## 指令参考（`command` / `POST /commands`）

| `op` | 参数与说明 |
| --- | --- |
| `acquire` | `mode` 默认为 `"gamepad"`，使用账号配置的 Xbox 或 DS4。可选 `"messages"` 使用后台窗口消息。接管会停止自动任务，租约有效期为 60 秒 |
| `release` | 立即释放控制租约与所有按键 |
| `heartbeat` | 续期控制租约 60 秒 |
| `action_once` | 空闲时临时借用手柄执行一次 `action`，显式提供 `frame_id`、`hwnd`、`action`，可选 `duration`。返回 `gamepad_type`，结束后释放手柄。 |
| `analyze` | 对当前截图执行攻击按钮、敌人血条、方向箭头、连携条与大世界状态检测；`ocr` 默认 `true`；`roi` 为 `[x, y, width, height]` |
| `analyze` 巡逻定位 | 附加 `"patrol_near": ["former_employee_community_3", 1410, 1060, 65]`。在同一张截图上返回巡逻位置和朝向。 |
| `click` | `x`、`y`、`button`（`left` / `right` / `middle`）、`duration` |
| `drag` | `x`、`y`、`end_x`、`end_y`、`duration` |
| `scroll` | `x`、`y`、`amount`（正数向下，范围 `-10`～`10`） |
| `key` | `key`（如 `w`、`space`、`esc`、`mouse_left`）、`duration` |
| `action` | 预定义动作：`normal_attack`、`special_attack`、`ultimate`、`dodge`、`switch_next`、`switch_prev`、`chain_left`、`chain_right`、`move_w/a/s/d`、`confirm`、`back`、`menu`、`dpad_up/down/left/right`、`turn_left/right`（转向需手柄） |
| `action`（组合键） | 手柄后台下用 `pad_lt+b` 形式同时按住 2～3 个手柄键（支持 `lt`、`rt`、`lb`、`rb`、`a`、`b`、`x`、`y`、`start`、`back`、`l_thumb`、`r_thumb`） |
| `task_patrol_route` | `task` 填 `App_WorldPatrol`，`route` 填完整路线 ID，支持 `stop_before` |
| `task_start` / `task_pause` / `task_resume` / `task_stop` | `task` 为 `/status` 返回的任务类名；`task_start` 可选附 `app`（一条龙子应用 ID）与 `stop_before`（节点名前置停止列表，见下节）；启动前若处于手动接管会自动释放接管 |

### 坐标、时效与送达语义

长按或组合键在首个按下报告送出后中断，服务会同时返回 `delivered=false`、`partial=true`、已按键数 `pressed_count` 和请求按键数 `requested_count`。即使两个计数相等，实际按住时间也可能很短。`step` 会尝试保留中断后的新画面并提示核对。先检查角色位置和焦点，再决定下一步。

- **统一逻辑坐标**：所有 `x`、`y` 与 `roi`（起点 `x, y` 加宽高 `width, height`）均采用 `1920×1080` 逻辑坐标系，服务端自动映射到 720P、1080P、1440P 或 4K 真实客户区。
- **按住时长**：`duration` 范围 `0.01`～`2` 秒，每条指令执行完毕后自动松开，不支持无限长按。
- **帧与句柄防过期**：CLI 默认补齐最新 `frame_id` 与 `hwnd`；若基于某张已查看截图下发点击或按键，应显式传入对应的 `frame_id` 与 `hwnd`——画面超过 **3 秒**或窗口句柄变化会直接拒绝执行。
- **送达不等于生效**：返回 `delivered: true` 仅代表输入事件已发出，游戏是否实际响应必须根据后续新截图核验（Unity 界面可能忽略部分后台窗口消息，此时应改用 `gamepad` 模式）。

常用 JSON 示例：

```json
{"op": "action", "action": "dodge", "duration": 0.08}
```

```json
{"op": "click", "x": 1525, "y": 340, "duration": 0.08, "frame_id": 123, "hwnd": 456}
```

```json
{"op": "analyze", "roi": [700, 280, 1150, 150], "ocr": true}
```

---

## 调试演练（`stop_before`）

`task_start` 支持传入节点名列表 `stop_before`（最多 20 项）。当操作流即将进入任一目标节点前，立即停止整个应用且**不执行该节点**，适合在不消耗电量、不拆解装备、不接取委托的前提下验证前置导航与编队流程：

```json
{"op": "task_start", "task": "App_DriveDiscDismantle", "stop_before": ["快速选择"]}
```

- 命中时写入日志 `调试演练：已到达 … 之前，停止执行`，并在 `/status` 的 `dry_run.hits` 记录命中的节点名。
- `stop_before` 仅对本次 `task_start` 运行生效，运行结束（含未命中、失败或手动停止）后立即清空，不影响后续界面或热键启动的任务；`dry_run.hits` 保留至下一次 `task_start`。

---

## HTTP 接口与监视开销

所有请求须携带请求头 `Authorization: Bearer <会话token>` 且 `Host` 匹配本机回环地址；服务端拒绝含 `Origin` 或跨站 `Sec-Fetch-Site` 的浏览器请求，请求体上限 8192 字节，不提供任何任意代码执行入口。

### 端点一览

| 方法与路径 | 说明 |
| --- | --- |
| `GET /guards` | 按应用列出当前服务支持的消费断点及其一条龙应用 ID |
| `GET /patrol-routes` | 返回当前巡逻路线编号、区域、起始传送点和指令数 |
| `GET /status` | 返回监控状态、选中窗口与 `capture_ready`、`interaction_class`、任务列表、`runtime.recognition_queue`（各类识别待完成与繁忙跳过数）、`image_processing` 后端及 `dry_run.hits` |
| `GET /threads` | 返回所有线程名称、Windows 原生线程号 `native_id` 与当前调用栈（不含局部变量），便于对照进程 CPU 采样 |
| `GET /events?after=<序号>` | 增量拉取运行日志、指令结果与游戏前台物理输入事件（游戏外键鼠不采集） |
| `GET /frame.jpg?id=<编号>` | 1920×1080 JPEG 截图（已遮挡 UID，响应头带 `X-Frame-Id`），适合连续监视 |
| `GET /frame.png?id=<编号>` | 1920×1080 无损 PNG 截图（已遮挡 UID），适合单次精确取样或回归夹具采集 |
| `GET /preview.jpg` | 界面预览规格 JPEG |
| `POST /commands` | 提交异步指令（最多排队 8 条，排队超 5 秒作废；支持 `request_id` 幂等防重），返回 `202` 与 job 信息 |
| `GET /jobs/<指令编号>` | 查询指令执行状态（`queued` / `running` / `done` / `error` / `cancelled`） |
| `POST /cancel/<指令编号>` | 取消指定排队或运行中的指令 |
| `POST /release` | 紧急释放当前输入、清空控制租约并取消排队指令 |

### 降低监视开销与异常保护

- 连续轮询画面请使用 `/frame.jpg`：调试截图缓存每秒最多更新 10 次并复用同一帧编码，不会拖慢默认 30 FPS 的任务识别循环。
- 调试页隐藏或主窗口最小化时跳过界面预览渲染，后台监控、事件流和 HTTP 截图照常可用；切回调试页后自动恢复显示最新帧。
- 全黑画面与 15 秒未变化的冻结画面均拒绝发布给任务和实时监控；当前窗口持续无有效画面时自动停止输入并报告捕获异常。

#### 迷失之地商店动作断点

在商店浏览期间，`--before 迷失之地-刷新商店` 拦截 RS 刷新，`--before 迷失之地-购买藏品` 拦截选中商品后的首次购买请求。两者可同时指定，适用于手柄流程。只有金币商店会执行这两种动作，使用本局齿轮硬币。默认挑战配置从第三轮放开次优先级商品，刷新前要求仍能支付已识别商品的最低价。

```powershell
python tools/live_debug.py run App_LostVoid --before 迷失之地-刷新商店 --before 迷失之地-购买藏品 --timeout 2400 --trace D:\Temp\lost-void-shop.jsonl
```

## 单场战斗演示和动作观测

进入训练场并关完引导后可以启动一次演示。演示仅处理当前战斗，使用任务配置中的「战斗配置」和「最长运行秒数」。演示使用独立的本次运行结果，适用于观察完成、超时、战败和主动结束。请使用普通的 `run` 命令，演示不支持 `--guard` 或节点断点。`--timeout` 仅控制命令行观察时长。

```powershell
python tools/live_debug.py run BattleDemoTask --timeout 200 --trace D:\Temp\demo.jsonl
python tools/live_debug.py wait --assistant DodgeAssistantTriggerTask --battle-action switch_next --min-actions 3
```

第二条命令在已开启闪避助手时单独使用。动作次数来自本轮战斗的发送记录。训练场判定以画面右上角的目标或训练列表完成标记为准。

在汀曼咖啡和片刻闲，`--guard` 会在「对话选咖啡」节点前结束。要测试对话推进和切换选项时，改用下列动作断点。此命令保留六分街的菜单点单、额外点单和结束后刷本保护。

```powershell
python tools/live_debug.py run OneDragonDailyTask --app coffee --before 咖啡店-确认对话点单 --before 点单 --before 不占用点单确认 --before 结束后运行体力计划
```

## 在时间线里保留关键帧

```powershell
python tools/live_debug.py wait --app suibian_temple --stalled 20 --timeout 300 --trace D:\Temp\temple-check.jsonl --trace-frames 60
python tools/live_debug.py trace-summary D:\Temp\temple-check.jsonl --limit 3
```

`run`、`wait` 都可把 `--trace-frames N` 与 `--trace` 组合。N 支持 1 至 1000，省略时只记录时间线。服务在任务节点、计数、战斗或手柄状态变化时记录当前画面，连续相同状态每 15 秒采样一次。示例使用同名新目录 `temple-check.frames` 保存最多 60 张遮挡 UID 的游戏画面。其他画面文字仍可见，分享前请检查。

`image` 指向该帧的 JPEG 文件。客户端核对帧号，跳过过期或不一致的画面。摘要的 `images` 是不同图片数，长步骤、重复步骤和手柄等待中的 `first_image` 及 `last_image` 可定位已保存的首尾画面。运行结果中的 `trace_frames` 给出目录、实际数量、上限、错失的帧数和写盘错误。达到上限后仍会记录文字时间线。

### 按步骤采图与离线拼图

```powershell
python tools/live_debug.py wait --idle --timeout 1800 --trace D:\Temp\store.jsonl --trace-frames 40 --trace-focus 购买藏品 --trace-focus 挑战结果
python tools/live_debug.py trace-summary D:\Temp\store.jsonl --sheet D:\Temp\store-review.jpg --match 购买藏品 --tiles 6
```

在任务运行时执行第一行。`--trace-focus` 可以匹配任务、应用、操作、步骤、断点或正在发生的手柄中断原因。无步骤名称的单场演示可用 `--trace-focus 战斗中`，系统窗口打断时可用 `--trace-focus 手柄拦截`。同一步骤内的状态发生变化也会尝试采图，状态原文只在内存中比较。文字时间线继续覆盖整局。服务读取已有画面，不发送输入。

第二行离线读取截止当前的完整记录。拼图以时间为序，标有相对秒数、帧号和步骤。`--match` 按任务、应用、操作、步骤、断点或中断原因筛选，可与 `--between 90 150` 指定的时间区间组合。筛选仅用于拼图。默认最多 12 张，`--tiles` 接受 1 至 24，超出张数时在匹配记录中等间隔取样。1 张时取最后一张。结果的 `sheet.matched` 给出符合条件的图片数，`sheet.frames` 给出图中每帧的文件名和时间。

拼图需要 Pillow。将新 JPG 保存在原始 `.frames` 目录之外，已有文件、损坏图片和缺失图片均会提示原因。
