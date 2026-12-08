# 开发交接

## 工作区与运行实例

- 源码：`D:/ok-zzz-dev`，分支 `review-latest`，基线 `1a02deb`（`v0.2.18-beta.6`）。交接时工作区含多轮未提交改动；先按模块查看 `git status --short --branch` 和差异，不要整树回滚，也不要把这些改动当作已发布。
- 安装版：`D:/ok-zzz/data/apps/ok-zzz/working`。桌面仍运行 `ok-zzz v0.2.17 Global`；未替换安装版、未启动第二个实例。源码测试结果不等于安装版已加载修复。

## 实时调试：已修与验证

| 改动 | 可复查的结果 |
| --- | --- |
| [`LiveClient.save_frame()`](../src/live/client.py)：`frame` / `bundle` 按状态中的 ID 抓取截图，避免 PNG 和 JSON 记录不同帧。无帧或 ID 不符时拒绝写出。 | 交接前运行下方定向命令：5 通过。覆盖采集刷新时的帧配对、无帧/不匹配、回环协议与窗口尺寸变化。 |
| [`GameRuntime.target()`](../src/live/runtime.py) 排除隐藏、最小化或无效窗口；后台可见窗口仍可用。 | 此修复完成时，`pytest -q tests/test_live_debug.py tests/test_started_window.py` 共 69 通过。 |
| [`LiveDebugService`](../src/live/service.py)：分析拒绝窗口几何已变化的旧帧；同一服务对象在上一轮线程尚未退出时拒绝重启。 | 此前分别跑过分析和重启回归。未验证安装版或面板重建服务的跨实例场景。 |
| [贝果撤离锚点 OCR](../src/zzz_od/application/bagel/operation/extract.py) 只接受完整短语和两种已观察到的字形混淆，不把通用「撤离点」当成锚点。 | 此修复完成时，`pytest -q tests/test_bagel_extract.py` 共 29 通过；未实机验收。 |

在源码根目录运行本次收尾的定向回归：

```powershell
.venv\Scripts\python.exe -m pytest -q tests/test_live_debug.py -k "save_frame or protocol_frozen_smoke or resolution_change_rejects"
```

## 实机阻塞与恢复顺序

1. **游戏窗口已启动，但安装版实时接口仍无有效帧（2026-12-08）。** 游戏窗口为 1920×1080；安装版仍是 `v0.2.17 Global`。实时状态为 `frame=null`，WGC 1.5 秒未出帧后回退 `BitBlt_RenderFull`，但接口仍报告游戏帧不稳定。此前 `driverError.log` 的 3012,5 是旧记录；这次游戏已正常显示登录奖励页，不能再据此判断当前启动失败。
2. **实机任务探测结果。** 经 `/commands` 启动 `OneDragonDailyTask` 后，应用注册和「检测游戏窗口」节点通过，随后因持续无帧重试并以异常结束，未进入签到、咖啡、电量计划等子应用。`App_LostVoid` 同样完成计划初始化和窗口检测后因无帧异常；本日/本周次数仍为 0，已停止任务。启动期间旧程序把账号配置镜像为应用级任务配置，已恢复启动前的 `mission_name: 战线肃清`；运行记录保留本次失败状态。`App_Bagel` 在该安装版未注册，`task_start` 被拒绝；源码中已存在该任务，需用包含源码的客户端才能实测。此处均不算功能通过，也未观察到进入副本或子应用。
3. **恢复采集后再测。** 按[实时调试说明](live-debug.md#运行目录与本机客户端)检查实际运行实例；先确认 `frame` 连续刷新，再重复三项测试。不要绕过反作弊或修改游戏文件、驱动、安全设置；保留账号约束，不消耗菲林、不出售、不推进主线、不改默认配置。验证源码修复必须确认运行服务端已加载源码，不能拿旧安装版结果代替。
4. **先采证，再扩大贝果测试。** 按[贝果下一步](bagel-handoff.md#下一步)核验常规跑刀的完整路线、预设应用、撤离倒计时与结算、战斗交权、路线录制；这些均不能用离线用例代替。尝试输入前必须有有效新帧，结果以输入后的新帧为准。不要公开实时会话文件、凭据、UID 或未脱敏日志。
