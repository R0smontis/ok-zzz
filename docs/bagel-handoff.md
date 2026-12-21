# 贝果计划移植与验证记录

2026-12-20 预设撤离与跑刀满箱保护（离线回归）：

- 针对仓库北带预设到点后遭守卫击杀的记录，带预设的 `extract` 在进局前校验战斗模板，仅在前往撤离末点时启用路线战斗守卫。途中清场后保留游标并重新定位。到点后由 `BagelExtract` 复用守卫，清场后重新核验锚点提示；战斗直接进入结算时按实际结果分流。零携带撤离和跑刀不启用战斗。锚点交互阶段若战斗导致离开交互范围且无法再核实提示，仍停止等待接管。
- 手柄满箱换物前核实背包空间、换入价值和目标格。移出后要求锁格与其他占用不变，只允许回填腾出的格子，复核价值、品类和品质后才更新入箱记录。若中途停止，请立即查看背包，原物可能已离开安全箱。搜查面板内换物未完成时也会保留现场，不会把该错误当成普通整理失败继续走路线。
- 多位数量与单价粘连且没有件数旁证、件数超过上限或补帧时焦点移动，均不采用该次估值。跑刀目标收益是已核实带出物资的估值，硬币回补要单独核对余额。
- 本轮 `pytest -q tests -k bagel` 通过 1615 项，33 条警告来自 qfluentwidgets 的 Qt 弃用接口。补充回填品类核对、估值补帧焦点校验和测试后，最终代码的 16 个相关测试文件通过 823 项，两组覆盖有重叠。
- 源码和安装目录均未发现运行中的实时调试接口，本轮没有启动客户端或操作游戏，未消耗资金、装备或耐久。预设撤离和手柄满箱换物仍需实机验收。

2026-12-18 跑刀目标收益与退出前价值比对（代码与离线回归）：
- **任务累计目标收益**：新增选项 `target_profit`（默认 `0`，关闭）。仅累计成功入仓局的安全箱已核实带出价值，累计达到目标后任务才正常结束；设置后忽略 `max_success_rounds`，未核实价值不计入，空箱/失败局不累计。状态栏与日志实时显示 `累计 / 目标`，退出前入箱、整理背包与启动日志均带目标进度。
- **退出前价值比对与最高价值携带**：`plan_store_moves` 支持按核实价值填空、并在满箱时用严格更高价值候选换出最低价值安全箱格；目标与箱内价值未知时不会用未核实物品换出。手柄模式先在背包页逐格移动焦点读取估值（不按 A），键鼠模式单击各格读取估值；安全箱价值来自本局账本与扫描。手柄满箱时新增受守卫的「安全箱格移回背包」流程（方向键寻焦安全箱、OCR 核实「放入背包」焦点后才按 A、核对格子空出并清账本），随后重新扫描并把最高价值物品换入安全箱；任何焦点/按钮/结果核验失败都停止并保留现场。
- **验证**：`test_bagel_min_profit.py` + `test_bagel_organize_plan.py` 79 passed；手柄转存/导航筛选回归 56 passed；路线执行、输入、撤离、结算保护和性能回归 295 passed。实机启动尝试被旧源码客户端缓存阻断（非管理员无法静默重启已提权客户端），临时配置已还原并核对 MD5，未完成新功能的实机对局验收。

2026-12-18 17:10–17:25 预设重建与撤离模式验证（未通过）：
- **预设 2 重建并成功应用入场**：用健康自有蓝 1/6 装备（11000）+ 生命×2/修复×1（300）覆盖预设 2 后，`mode=extract`、城郊常规、`loadout_preset=2` 实机通过预设应用与携带核对（槽位 `[False, False, False, True, False, False, True, True, False, False]`，背包/安全箱空）并入场；出生 `巴哈姆特仓库_北`，自动走完 47 点 `巴哈姆特仓库_北-楼梯撤离（试验）` 到达 `(933,678)`。
- **撤离模式无法处理锚点守卫**：终点附近有强敌守卫，`extract` 模式不构建战斗守卫（`combat=None`），`BagelExtract` 在战斗中未核验到可用锚点提示而按设计报「未核验撤离锚点提示，未操作」停止；随后角色被击杀并 `DEFEAT`（撤离点无、00:03:27），本次预设置价约 11,300 的装备/道具丢失，地图再次出现可找回遗失物。结论：带守卫的城郊锚点应走 `combat` 模式（带战斗守卫）或先清场，`extract` 不能直接扛守卫。
- **用户要求「不许用这个金色的」**：已卸下并归还仓库的 Lv.50 金色音擎（4/4），用非金色蓝 1/1 装备（价值 100）重新覆盖预设 2，之后未再装备金色音擎。游戏内助战物资预使用已恢复开启。
- **收尾**：三份配置文件已从 `D:/Temp/bagel_live/backup_extract2/` 还原并核对 MD5 一致，重启源码客户端清除缓存配置；游戏退出贝果菜单回到大世界。预设局锚点撤离仍待补验。

2026-12-18 16:19–16:46 实机续测与贴边定位修复：
- **终点战后贴边定位失败**：启动 `App_Bagel` 恢复遗留 `DEFEAT` 并自动重入东线；最终守卫战后角色仍存活（满血、倒计时 19:44），但位置落在 `05_1_0 (863,707)`、小地图窗口部分越出底图，连续帧最高分仅 0.175–0.178，低于 `ACCEPT_SCORE=0.18`，触发 `连续 10s 定位失败，停止移动` 后停止接管。手动走回 `(931,677)` 长按 A 后正常出现倒计时并完成 `VICTORY`（撤离奖励 3043）。
- **修复**：`MapLocator.near_boundary()` + `EDGE_ACCEPT_SCORE=0.15`，仅当前/允许层在底图边界追踪时放宽门槛；普通全层搜索仍保持 0.18/0.22。`tests/test_bagel_map_layers.py` 增加实机裁剪 `tests/fixtures/bagel/town-edge-minimap.png` 的普通与 `preferred_layers` 路径回归，18 passed。
- **自动全流程复跑**：重启源码客户端加载修复后，`App_Bagel` 从遗留 `VICTORY` 自动继续结算、入仓并返回入口；随后 3 次入场中前两次为 `风蚀公路_高` 非支持出生点自动退出，第 3 次 `野人镇_西` 自动走完 49 点路线（遭遇战、进出电梯、安全箱整理、锚点倒计时、三层胜利结算、入仓至仓库 137/180、返回入口），用时 5m34s、调查收益 1.2K、任务成功。路线汇总显示 `野人镇_西-楼梯撤离(试验)(45132bb7) · 1 局 · 成功率 100% · 每局 1.2K · 用时 5m34s`，版本号与当前路线一致。
- **配置收尾**：`configs/App_Bagel.json`、`config/01/one_dragon/bagel.yml`、`plugin_data/bagel/route_settings.yml` 已从 `D:/Temp/bagel_live/backup_extract2/` 还原并核对 MD5 一致；游戏停在研究站，无运行中的自动化任务。

2026-12-18 15:00–15:40 实机复核（未改源码）：
- **预设 0 重建与十格核对通过**：将 3 名异常角色、2 紫 Lv40 + 1 紫 Lv30 武备、蓝异体刃与 4 个战术道具覆盖到预设 0（66900 分）；重启源码客户端后 `loadout_preset: '0'` 自动应用并由 `预设携带核对通过`（槽位占用 `[True, True, True, True, False, False, True, True, True, True]`，背包/安全箱皆空）。此前曾用 2 金 Lv50 + 金 Lv40 武备重建一次，但手动探索风蚀公路误入战斗导致全队战败，8 件预设物品丢失。
- **自动战斗与路线推进通过**：第二次入场命中 `风蚀公路_高`，自动执行 33 点 `风蚀公路_高-旅馆至公路撤离（首领区试验）`；途中多次自动战斗清场（两次记录 7.0s、3.6s），15:17:57 入场、15:21:22 路线走完，到达 `(204,201)`。`BagelExtract` 连续 3 次未核验到锚点提示并按设计停止接管；与上午记录一致，风蚀公路同区无绿色撤离锚点。
- **跨区尝试与第二次损失**：用游戏地图追踪仓储中心并以 Custom3 底图 A* 路径步行前往 `(430,456)`，在 `(355,378)` 附近被 3D 屏障/多层地形阻挡，未找到可通行出口；最终暂停退出结算 `DEFEAT`（撤离点无、时长 00:16:49），重建的 66900 分预设物品丢失（仓储枢纽总价值 3.342M→3.278M，地图出现可找回遗失物）。当前预设 0 再次缺件，不能用于出发。
- **配置收尾**：`loadout_preset` 已恢复为空，`mode` 保持 `combat`（改回助战物资路线）；城郊启用巴哈姆特仓库北/东与野人镇东/西默认楼梯撤离路线，风蚀公路低/高恢复关闭。运行中的源码客户端仍缓存预设 0 配置，后续需先重启再执行任务。

2026-12-18 13:20–14:10 实机复核（未改源码）：
- **常规战斗助战物资守卫与安全箱**：常规战斗要求六格助战物资完整且背包/安全箱为空。手动探索期间角色自动拾取了「稳定结晶」进入安全箱（1/2），导致下一局在「核对零携带」被拒；在备战页进入仓库长按 A 转存后恢复（未出售、未消耗菲林，仓储枢纽总值 3.507M→3.508M，齿轮硬币 14.15K 不变）。
- **风蚀公路空间裂隙实机 3 次均未刷出**：低/高出生沿临时裂隙路线到达 `(322,308)` 附近 3 次，均未出现「裂隙·通往…」交互提示，地图检查也未见该点的白色齿轮裂隙标记；`BagelExtract` 均因未核验到撤离锚点提示而在重试 3 次后安全停止，零携带退出。
- **小拾遗与遗失物**：全图蓝兔「小拾遗」标记经分层底图配准，不同局分别落在约 `(208,190)`（风蚀公路北侧）和 `(700,300)`（野人老街附近），提示位置可能随局变化或受多层高度影响。高线试验路线在 `(208,190)` 加入 `lost_item` 点后，到点原地等待 4s 无提示并自动跳过，`(205,203)` 仍无撤离锚点；改走野人镇_西拾遗试验路线从 `(683,390)` 前往 `(700,300)` 时在 `(688,317)` 被墙体/卷帘门阻挡，触发「慢步前进但位置未变化（已退回重走 2 次）」停止，未进入小拾遗面板、未回收遗失物。
- **收尾**：临时新增的 3 条自定义路线已删除；`configs/App_Bagel.json`、`config/01/one_dragon/bagel.yml`、`plugin_data/bagel/route_settings.yml` 已还原至 `D:/Temp/bagel_live/backup_extract2` 并核对 MD5 一致；游戏停在研究站主界面。预设 2 仍因遗失物未回收而阻塞。

2026-12-18 11:20 实机续探：
- **风蚀公路南侧工业园与「下层电梯」定位**：风蚀公路_高（助战物资、常规战斗）沿临时 15 点路线走到 `(226,598)` 绿渊工业园北侧并清敌；手动经集装箱场、脚手架与红色金属栈桥探索到 `(238~246,609~611)` 一带并清掉两处敌人，游戏内地图确认「下层电梯」POI 位于绿渊工业园南侧，但 `Custom3` 小地图定位不区分多层高度（同一坐标可对应地上场所、栈桥与檐廊），2D 掩码路径在 `(246,611)` 被砖墙/栏杆阻挡，倒计时内仍未找到下层电梯入口。手动暂停退出结算为 `DEFEAT`（撤离点无、调查收益 0、时长 00:20:06），背包/安全箱为空，仓库总价值 3.506M、齿轮硬币 14.15K 未变化；风蚀公路低/高路线继续保持关闭。
- **第二次续探（11:28–11:56）与地图追踪**：再次用临时路线到达绿渊工业园北侧，清掉蓝墙金属坡道沿途敌人并到达蓝墙楼梯/脚手架 `(226,606)`。发现游戏地图可用左摇杆移动白色准星，把准星移到「下层电梯」六边形图标可按 A 选中并显示 **A 追踪**，追踪后 HUD 出现距离标记（约 76.8m）且小地图显示目标点；沿坡道和蓝墙楼梯移动可将距离降到 75.4m，但仍未在倒计时内找到下到地面/下层电梯入口的连通楼梯，最后暂停退出 `DEFEAT`（无收益，仓库 3.506M、齿轮硬币 14.15K 未变）。临时路线已删、配置再次还原。
- **第三次复核（11:47–12:05）**：再次使用临时路线和地图追踪确认：从屋顶平台可沿红色金属栈桥与混凝土坡道走到箱堆平台（距离 93.4→75.4m），回到蓝坡道底部 `(212,588)` 后进入西侧土质场地，但向南在 `(209,601)` 被围墙阻挡；红桥/蓝墙楼梯与箱堆平台互不相通到南侧地面，解锁「下层电梯」入口仍需另找楼梯或单向裂隙。已零损失退出回研究站（仓库 3.506M、硬币 14.15K 不变），临时路线再次删除、配置还原 MD5 一致。
- **遗失物排查**：10:30–10:50 在野人镇_东与风蚀公路旅馆东侧复核路线，地图可见蓝兔「小拾遗」图标但旅馆区/锚点附近无拾遗提示；手动探索工业园东南时被敌人击杀（零携带 `DEFEAT`，无物品损失），小拾遗仍未回收。
- **收尾与回归**：临时 `custom_windworn_{low,high}_{hotel,south2}.route.json` 已删除；`configs/App_Bagel.json`、`config/01/one_dragon/bagel.yml`、`plugin_data/bagel/route_settings.yml` 已还原至 `backup_extract2` 并核对 MD5 一致；游戏停在研究站主界面、助战物资预使用保持开启。定向回归 `test_bagel_route_warehouse_replay.py` 等 5 文件 **202 passed**，另 4 文件 **263 passed**（合计 465 passed）；全量 `tests/test_bagel_*.py` 一次运行在 300 秒命令超时内未跑完（不是测试失败）。

2026-12-18 上午续：
- **风蚀公路同区锚点未开放再确认**：风蚀公路_高战斗模式又两次走到 `(203,205)` 均无撤离锚点提示（累计四次低/高出生均无提示）。游戏内地图图例确认绿色为撤离锚点、粉色为单向裂隙；本局风蚀公路区域无绿色锚点，绿色锚点位于仓库/绮梦沙滩等东南区域。
- **跨区探路仍未走通**：风蚀公路→`04_1` 的 2D 掩码直连在 `(430,456)` 被卷帘门/板条箱墙挡住；南下工业园路线（25 点与楼梯段 8px 加密 48 点）均在 `(240~246,610)` 楼梯结构受阻，退回 2 次后安全停止。手动到过楼梯下层和周边街道，但尚未核验「下层电梯」入口/交互；2D 掩码不含高度，不能直接拼接多层楼梯。风蚀公路路线默认继续保持关闭，待拿到电梯/裂隙实机踩点后再写回路线与测试。
- 07:58 遇账号在其他地方登录，按约定释放控制等待 1 小时后 08:59 重新登录；临时自定义路线已删除，配置/路线设置已还原至 `backup_extract2`（MD5 一致）。完整证据见 [实机记录](live-test-2026-12-17.md) 第 17 节。
- **遗失物回收与重建核查**：野人镇_东 `(909,297)` 与风蚀公路锚点 `(203,205)/(205,203)` 的 `lost_item` 点均无小拾遗提示；改用东路避开酒店楼梯的 17 点路线可稳定到达风蚀公路锚点 `(205,204)`（同区锚点仍无提示）。野人镇_东战斗撤离成功并结算空箱：仓库 144→149、齿轮硬币 13579→14153；地图显示当前小拾遗图标在加油站东侧/野人老街附近。智造工坊查看 `进阶武备·异常·Lv.20` 制作需 18000 硬币+材料，当前 14153 不足未制作。临时路线已删、配置/路线设置已还原至 backup_extract2；完整证据见 live-test-2026-12-17.md 第 18 节。

2026-12-17 晚–12-18 凌晨，源码工作区继续实机与回归：
- **战斗模式西线实机成功**：`野人镇_西-楼梯撤离`（49 点，助战物资）第 2 次入场成功走完战斗、电梯、安全箱与锚点，`VICTORY` 后三层提示、入仓并返回入口；本局调查收益 1.2K。修复撤离路线末点被改写为途径点导致路线统计版本号不匹配：`BagelRouteWalker.source_route` 保留原始目录路线，`BagelApp` 记录统计版本用原始路线，`tests/test_bagel_route_warehouse_replay.py` 新增用例。
- **预设 2 重建并实测应用**：用账号自有健康物品重建 21400 方案（3 件武备 20700、基础异体刃 100、道具 600），覆盖不可用的旧预设 2；实机 `0→1→2` 焦点核验、按 A 应用、十格与容器核对全部通过并进入城郊常规。出生 `风蚀公路_低` 无开启路线，程序按设计停止并保留现场。后续手动沿试验路线走到末点 `(205,203)`，该点没有撤离锚点提示，常规倒计时耗尽出现 **DEFEAT×**（撤离点无，00:25:01），新预设 10 格测试物品再次丢失（约 21.4K），地图页重新出现「可找回遗失物」；风蚀公路试验路线仍缺上楼/锚点可走通证据，默认保持关闭。另发现预设面板有 5 槽而自动化只支持前 3 张可见卡（第四/五张会报未唯一命中），如需选择后两张仍需实现横移导航。
- **零携带撤离稳定性与两处修复**：连续两轮 4 次未命中出生点均按「连续 4 局未命中已开启路线」安全停止，不计失败局；野人镇_西零携带撤离在第 33 点普通箱子处因 2.2↔3.2px 定位抖动反复清零 5 秒碎步超时，最终触发「单点输入达到上限」——已改为 4.9px 迟滞内不清零计时并补回归。野人镇_东 48 点零携带走到锚点提示后，因途中拾取触发撤离前整理背包，而零携带撤离无战斗守卫、敌人贴身导致背包页打不开而失败；已允许撤离/战斗局在整理仅报「背包页不在画面内」时直接继续尝试锚点撤离，并补回归。相关完整回归见下方记录。
- 本次测试配置已还原至 `D:/Temp/bagel_live/backup_extract2/`（高危、雅努斯跑刀、城郊路线全关）并核对 MD5；助战物资预使用已在游戏内恢复开启。

2026-12-18 凌晨续：
- **小拾遗拾取实机通过并修复锚点战斗锁**：野人镇_东 `lost_item` 交互点成功打开小拾遗、长按全部拾取并关闭，5 格拾取物入仓（仓库 134→138/180、背包 0/15，`VICTORY` 调查收益 1441）。`BagelExtract.hold_anchor` 修复为长按前先判 `combat.in_battle`，战斗中即便锚点提示可见也先转清场；手柄按键按提示只显示 LT 时改按 LT。新增两条回归，`tests/test_bagel_extract.py` + `tests/test_bagel_lost_item.py` 163 passed。
- **预设状态**：预设 2 仍缺 3 件代理人武备（游戏弹「缺少以下道具，是否继续应用？」已取消，未确认）；预设 3 位于第四张卡，已随后补齐横向查找支持。配置与路线设置已还原至 backup_extract2（MD5 一致），游戏内助战物资预使用已恢复开启。
- **五张预设卡横移选择**：`preset_focused_left` + 扩展后的 `preset_shifted`/`preset_focused_card` 覆盖面板横移后右侧焦点与再次横移；`BagelChooseLoadout` 仅在初始三张无目标且布局可核验时按 dpad_right 逐帧核验查找，最多 4 步，到目标卡核验整卡槽位与数量后才按 A。另修复左缘图标 OCR 噪声丢上一张价格、以及 `preset_item_quantity` 小裁框 2 误读 3 / 1 漏读。新增 `p24-preset5-focus0..4.png`、`p24-preset5-focus4-noise.png` 与真实 OCR 回放，`tests/test_bagel_*.py` **1571 passed**。实机 `loadout_preset=4` 成功走到第 5 张并按 A，但游戏弹「缺少以下道具，是否继续应用？」3 件（各 1），已取消；持有武备/装备耐久 0/1（损坏），按约束不修复/重造，预设局撤离仍阻塞。配置还原至 backup_extract2（MD5 一致），助战物资预使用已恢复开启。
- **风蚀公路绕行段修复与终点锚点阻塞**：实机确认旧路线 `(175,381)→(186,398)` 被旅馆东侧露台围墙卡死；手动沿 `(170,388)→(171,394)→(171,400)→(183,406)→(202,414)→(209,399)→(215,384)→(216,377)` 绕过并接回原线，已更新低/高 `旅馆至公路撤离` 路线为 30/33 点，`test_bagel_route_wind_replay.py` 9 passed。风蚀公路_高战斗模式实机 33 点全部走完并自动战斗，07:01:12 到达 `(203,205)` 后 `BagelExtract` 连续 3 次未核验到锚点提示而安全停止；现场任务 `消灭猎犬·乌利迪姆 0/1`、无战斗 HUD。同区出生锚点可能未开放，后续需确认开启条件或另寻可用锚点。配置已还原至 backup_windworn（与 backup_extract2 MD5 一致）。

2026-12-17 03:12–04:04，源码工作区补齐实机证据：
- **最低收益达标退出**：高危零携带 4 局全部成功（录像店 1 局、六昏街南站 2 局、录像店 1 局）。录像店局扫描估值 3.15M 的 S 战术棱镜，入箱/结算按产出价值差核实为 33.0K；守卫记录 `安全箱已核实收益 33.0K >= 1.0K` 并正常退出。仓库 171→174，三局连续任务调查收益合计 639.5K，总价值 3.768M，自动清理关闭、未出售、未消耗菲林。
- **撤离模式只到入场**：预设 `0` 与 `1` 均触发「缺少以下道具，是否继续应用？」实机弹窗并在确认前停止、手动取消；预设 `2` 逐格核验应用成功（十格装备、背包 0/35、安全箱 0/2）并进入城郊常规，但出生点命中 `野人镇_东` 无可用路线，按设计停下等待接管。随后手动退出导致 9 格装备从仓储消失（约 134K），地图页显示「可找回遗失物」，本轮未验证找回；当前两个低预设缺件、预设 2 物品待恢复，完整撤离路线/胜利结算仍待实测，不能对带预设局自动选择退出。
- **录制模式闭环**：前台真实按键 `1/4/8/F8` 打出录像店三点路线（v3）；前台热键切到键盘 HUD 后 `field_visible` 只认手柄 `RB`，首轮保存成功但退出失败。修复后接受 `RB/SPACE`，在白鸽工地站重录三点并走通退出、结算、入仓，任务 `路线已保存`、成功，耗时 123.7 秒；已加真实 OCR 失败帧回归。
- **预设横移补读**：预设 2 第二次右移后，横移布局末张空卡孤立的 `0` 在窄 OCR 框里漏读导致「横移后无法核实预设卡位置」；改为窄框优先、无值才用带留白宽框补读一次。重启复测已顺利 `0→1→2` 并按 A，随后弹出缺少 5 类道具的确认窗，守卫仍停住未确认；证明预设 2 的装备已在首次带预设失败退出时丢失，需找回/补齐后才能撤离或战斗。
- **红色未拥有实机命中**：高危红色模式 13 点路线中，普通箱子带出 **Z 战术道具**并存入安全箱，跳过高价值 S 战术棱镜/S 蓝图/S 材料与 A 材料；结算后 `red_collection_state.json` 新增 `骸影·太初梦魇`，任务成功、仓库 174→175、调查收益 384.2K。该物品原被资料库误列为 `not_pickable`，已改为 `collectible`（当前 **87 可收集 / 5 绝版 / 13 非局内拾取**，账号 12/87）；86/86 完成停止用例同步改为 87/87。
- **预设四卡与重建**：为恢复撤离/战斗入口，在备战逐槽装备廉价自有物品（武备 300/装备 11100/道具 2600，合计 **14000**）并保存到空白槽，游戏自动命名 `3`；为适配三可视卡代码，把已因丢失不可用的预设 `2` 覆盖为同一套。修复横移后第四张为有效 `3/14000` 的校验，并给数量 `1` 的 OCR 加 2× 回退。复测应用预设 2 成功（十格全 True、背包 0/25、安全箱 0/2）进入城郊常规，但出生 `野人镇_西` 无撤离路线，按设计等待接管；手动退出后该 10 格物品丢失（仓库 175→165/180，成本 14000），预设 2/3 再次缺件。
- 证据见[实机报告](live-test-2026-12-17.md)。

2026-12-17，源码工作区在后台 Xbox 手柄模式补完**红色品质物品收集**：内置资料库 `assets/game_data/bagel/red_collection.yml`（3.4.0，86 件当前可收集、5 件已绝版、14 件非局内拾取；另按类别排除代理人武备与队伍装备），新增图鉴扫描操作 `BagelScanCompendium`、拥有状态 `plugin_data/bagel/red_collection_state.json` 与完成判定。实机扫描贵重物品 127 格与门禁卡 19 格，耗时 88.8 秒，识别已拥有红品 12 件（收集清单 11/86；含 1 件已绝版摆件·天使布与 1 张已拥有红卡光映中心顶层会议室），全程未按 X 领取任何图鉴奖励、未按 A 打开卡片；扫描后把焦点归位「前往空洞」，任务继续完成一局改建工程区常规红色模式：普通箱子与电子保险箱结果格里的 B 战术棱镜、A 贵重物品、A/B 材料均按非 Z 品质跳过并全部拾取，路线 13 点走完，正常退出并在空箱结算后返回入口。该局未遇到红色物品，因此**拥有状态随带出入仓更新、未拥有红品优先于价值排序、以及 86/86 完成即停止**只有离线测试，尚缺实机红品掉落证据。随后实机验证最低收益：常规局中详情金币行把 3420 读成 342.0K，而容器产出价值仅减少 3.4K，结算后仓库总价值证明实际约 3420；已改为冲突时采用产出价值差，并放行“已核实小计已达标、另有未核实物品”的场景。该次实机也确认守卫在无法证实达标时会阻止退出并保留现场；修正后的正常达标退出随后由 03:21–03:35 的四局高危跑刀实机覆盖（见本节开头及报告第 7 节）。记录见[红色品质收集与最低收益实机验证](live-test-2026-12-17.md)。当次测试配置已还原为备份（`D:/Temp/bagel_live/config_backup_min_profit`），之后撤离/最低收益测试使用 `backup_extract` 备份还原；03:37 重启后应用启动器自动向 JSON 补入 `min_profit: 0`，其余基线与备份一致，游戏回到贝果入口。

2026-12-16，源码工作区在后台 Xbox 手柄模式跑通一局**雅努斯幻境·高危零携带**跑刀：六昏街南站 10 点路线、两处容器（机械保险箱与电子保险箱）、RS+十字键+A 直放安全箱与叠放、全部拾取、正常退出、结算入仓和返回贝果入口全自动完成，任务成功，耗时 214.0 秒。面板 RS 后的第一次十字键会被焦点切换动画吞掉：等待由 0.45 秒提高到 0.60 秒，并在确认焦点未变后补帧重按一次；实机在第二个容器触发一次重试并恢复。安全箱 2 格 → 0 格，仓储枢纽总价值 **3.176M → 3.196M**。记录见[高危实机验收](live-test-2026-12-16.md)。仍需多局、其他出生点和预设/撤离/战斗验收。

2026-12-14，第四赛季实机核对了城郊与雅努斯的困难、高危选图，处理了城郊解锁提示，确认可从黑水基地切回这两张地图。黑水基地目前只支持选图中转。导航节点从键鼠哨站切到手柄，往返城郊常规备战并恢复高危。实机还核实了雅努斯两页引导、前三张预设的移动和第三张换装，已取回转入仓储的 1 件道具，未出发。

城郊的四条跑刀短线和三条试验撤离路线默认关闭。城郊两处撤离、胜利结算与仓库转存已用历史录像和模拟控制器复核。仓库北与风蚀公路低、高均有撤离末点，尚无从这三个出生点连续走到锚点并撤离的实测。预设局未核实撤离时停下等人接管。具体场景见[实机与回放记录](bagel-evidence/replay-2026-12-14.md)。下文的历史状态以各节日期为准。

2026-12-09，源码客户端已实机跑通一局雅努斯幻境常规零携带。改建工程区 13 点路线走完，安全箱转存与有物入仓得到核验，任务自动返回入口。连续挂机、高难度和其他模式仍待验收。[实机验收记录](live-test-2026-12-09.md)

目标：把 `Cora093/zzz-bagel-plugin@e49672b`（GPL-3.0）移植为 ok-zzz 一等应用「贝果计划」，在**后台手柄模式**下交付 `run`（零携带跑刀→安全箱→暂停退出→入仓）、`extract`（预设组合→撤离）、`combat`（遭遇战→撤离）和前台手动打点 `record`。截至 2026-12-17，`run` 已在高危零携带下连续 3 局完成（另 1 高危及多局常规），覆盖录像店/六昏街/改建工程区及最低收益达标退出；红色模式高危实机带出未拥有 `骸影·太初梦魇` 并更新状态（12/87），只剩全收集自动停止未实机；`extract` 实机完成预设 0/1/2 缺失弹窗拦截、自建 14000 预案应用与入场、无路线出生点停止接管；但预设在无路线出生点退出时两次丢失装备，当前预设 2/3 缺件，尚未走通撤离与 VICTORY；`record` 三点前台打点、保存与退出入仓实机通过，悬浮窗交互未测；`combat` 实机验收未完成。本文保留实机证据、约束、现场、操作要点、资料索引和下一步。

## 进度

| 步骤 | 状态 | 说明 |
|---|---|---|
| S0 三段拖拽时序 | 完成 | `bef20e8`；`DragTiming` 传到前台 `drag_mouse` 与 `WindowMessageInput.drag` |
| S1–S2 移植与注册 | 完成 | `19e2379`；代码在 `src/zzz_od/application/bagel/`，资源在 `assets/{template,game_data}/bagel/`、`assets/game_data/map_locator/`，画面合并进 `_od_merged.yml`，`App_Bagel` 已生成 |
| S3 后台手柄适配 | 完成（离线） | 返回/暂停键、选行、输入线程串行化、`_pad` 模板选择、快捷手册手柄导航 |
| S4 实机采样 | 部分（今晚推进最大） | **2026-11-25 19:14–19:45 在原生 1920×1080 客户区、后台手柄模式下，自动化路径把 `run` 的整圈跑通 17 次**（1 次启动恢复 + 16 次入场，19:14:18.8–19:45:19.6，`logs/ok-script.log`）：入场 → 出生点识别 → 暂停退出（Start / Y / A）→ 结算（A）→ 仓库 → 主页面。修复提交 `890d5ab`（退出确认页脚 16:9）、`3b46dc0`（启动恢复后的仓库不能交给通用返回）、`15407e0`（离开仓库后的黑屏不要吃满节点重试）。P4–P7（容器、搜查面板、安全箱、整理背包）仍未采到 |
| S5 `run` 实机验收 V3 | 常规及高危多局通过，最低收益达标退出通过 | 11 月曾连续进入改建工程区 16 次。12 月 9 日常规改建工程区 13 点全程；12 月 16 日高危六昏街南站 1 局；**12 月 17 日高危零携带 4 局全部成功**（录像店 1、六昏街 2、录像店 1），安全箱核实收益 33.0K/12.0K/170.0K/36.5K 均高于 `min_profit=1000` 并正常退出，连续 3 局任务耗时 568.9 秒、调查收益 639.5K；覆盖多出生点/多局、低价值 OCR 冲突与达标退出。城郊跑刀及其他样例仍待验收 |
| S9 红色品质收集 | 实机未拥有红品带出、过滤、入仓与状态增补通过；全收集停止待实测 | 2026-12-17：扫描 127+19 格 88.8 秒，识别 12 件已拥有红品（当时清单 11/86），未领奖励；一局常规 13 点所有非 Z 过滤；**高危 13 点普通箱子实机带出 Z 战术道具 `骸影·太初梦魇`**，跳过 S 战术棱镜/S 蓝图/S 材料/A 材料，入安全箱并结算（仓库 174→175，收益 384.2K），状态新增该物品且未领图鉴奖励。资料库原误将该物列 `not_pickable`，已改 `collectible`，现 **87 可收集 / 5 绝版 / 13 非局内**，账号 12/87；87/87 自动停止仅离线用例，见[报告第 10 节](live-test-2026-12-17.md) |
| S6 `extract` | 自建预案可应用入场；四卡横移与数量1 OCR 修复；撤离/VICTORY 未验收 | 2026-12-17：预设 `0/1/2` 均实机触发「缺少以下道具」并守卫停止。逐槽装备并保存空槽得到预设 `3`（14000），适配第四卡横移和数量 1 的 OCR 后，将不可用预设 2 覆盖为同套 14000 预案；复测应用成功（十格全 True、背包 0/25、安全箱 0/2）进入城郊常规。出生 `野人镇_西` 无路线，退出丢失 10 格（仓库 175→165，成本 14000），2/3 再次缺件；仍未走通锚点长按/倒计时/VICTORY |
| S7 `combat` | 离线实现完成（`292673b` + 注册），未实机验收 | `operation/combat.py::BagelCombatGuard` 已写并接进 `BagelRouteWalker(combat=…)`；`build_combat_guard(ctx, op_name)` 构造工厂（默认模板 `全配队通用`）、`seen()` 确认超时诊断日志、walker 交权前的搜查/解锁面板否决（`搜查容器标题`/`电子保险箱标题`/`大保险解锁提示` 任一开者暂不把输入交给战斗引擎，防止普攻打进 UI；面板由既有恢复路径关闭后下一轮照常交权）。**模式注册已完成**：`MODE_COMBAT` 进 `MODES`、难度限常规/困难、`uses_loadout` 复用撤离链路（预设入场 + 撤离时间预算 + 路线末点撤离点校验 + 收尾锚点撤离）；`run_flow` 按模式构造守卫传 `combat=`，模板加载失败在 `check_ready` 与 `run_flow` 两处都拒绝进局；`gen_app_tasks` 已重新生成。回归全部在 `tests/test_bagel_combat.py`（26 条：守卫判据、面板否决、结局映射、续走、注册配置、run_flow 分派、模板失败拒绝）。清场仍是「攻击 HUD 可见且 3 秒无敌人证据」；按宿主 10 秒租约重放也分不出优劣（见下），规则未改。**实机验收阻塞项见下「S7 实机证据清单」** |
| S8 `record` | 实机三点录制、保存与退出闭环通过；悬浮窗交互未测 | 2026-12-17：前台真实键 `1/4/8/F8` 在录像店和白鸽工地站各录一条三点 v3 路线（途径点/普通箱子/撤离点）；实测前台键盘 HUD（`Space`）切换曾使 `BagelExit` 报未识别局内画面三次，修复 `field_visible` 接受 `RB`/`SPACE` 并加真实 OCR 失败帧回归，复测录制→退出→结算入仓 `路线已保存` 成功。悬浮窗拖拽/置顶不抢焦/排除截图/自定义按键仅离线验证 |

### S7 清场规则重放

两份第三方录像的逐帧数据（1 fps，命中作敌人证据），每段战斗从首次命中开始，判清场时距该段结束 >5 秒算「提前」：

| 配置 | 现行 3 秒 A / B | 宿主 10 秒租约 A / B |
|---|---|---|
| `attack_score ≥ 0.85` 作攻击 HUD 门 | 提前 2 · 按时 15 · 永不 2 ／ 6 · 7 · 3 | 6 · 13 · 0 ／ 7 · 8 · 1 |
| HUD 视为恒可读，`>= 3 s` | 11 · 8 · 0 ／ 10 · 5 · 1 | 10 · 9 · 0 ／ 8 · 7 · 1 |
| 同上，`> 3 s`（复现原报告的 A 行） | 10 · 9 · 0 ／ 7 · 8 · 1 | 10 · 9 · 0 ／ 8 · 7 · 1 |

三行都看不出宿主规则更好：差 ≤2 场，且随 1 秒边界变号；0.3 秒的缺席确认在 1 fps 下退化成 1 帧。规则未改；要定论需要真实帧率的控制器 HUD 战斗帧。完整评估见 `docs/bagel-evidence/battle-presence-eval.md`。

### S7 实机证据清单（注册已完成 2026-11-27；验收前必读）

`combat` 模式注册已按本节前版本规格落地：`defs.py` 的 `MODE_COMBAT`/`LOADOUT_MODES`、配置的 `is_combat`/`uses_loadout`/`BagelMode.COMBAT` 与难度限制、`bagel_app.py` 的模板检查/预设入场/`combat=` 传递/撤离收尾、`gen_app_tasks` 重新生成。run/record/extract 行为不变（155 条相关测试全绿）。**实机验收（V5）前必须拿到的证据**（离线不可判，已按既有约束留失败路径）：

- **真实帧率的控制器 HUD 战斗帧**：3 秒清场规则在 1 fps 回放分不出优劣（见上表）；需要实机战斗中逐帧验证「攻击 HUD 可见且 3 秒无敌人证据」不会提前判清场。`seen()` 已加确认超时诊断日志（`贝果战斗：敌人证据确认超时`）——实机若频繁出现说明 walker 轮速超过 0.5 秒确认窗口，需要放宽。
- **手柄模式普攻 HUD 在战斗中的可见性**：实机静态帧已命中（0.985/0.977），但战斗中（技能特效、受击闪光）是否持续命中无证据；若战斗中 `attack` 恒假，清场判据永不成立，只能等 180 秒 `timeout`。
- **敌人证据的语义**：血条=敌人上屏≠正在交战（评估 B5）；守卫路线开箱时旁边站敌人会触发交权打空气。是否需要「正在交战」的进一步判据（如受击/仇恨指示）要有实机帧才能定。
- **面板否决的实际触发频率**：`搜查容器标题`等否决是离线推断的防护；若实机上面板开着时被敌人打断、面板自动关闭，否决不触发也不影响正确性；若否决后角色在原地被打死，需要改为「先关面板再交权」。

### S4 探针

| 探针 | 结果 |
|---|---|
| P1 定位 | 实机 `3024×1898` 客户区 200 帧：原裁剪 0/200，按 HUD 比例还原后 200/200（仅改建工程区出生点附近）。`vision/map_locator.py::crop_minimap` |
| P2 局内标识 | `in_run_hud()` / `field_visible`：局内计时（按点亮段读，16:9 与 16:10 都有回放）+ 队长血量 + `RB`，保持不变。宿主普攻模板能命中手柄画面：16:9 客户区 0.985，16:10 还原后 0.977（`48cf77b`） |
| P3 提示行 | 「助战物资」「box」「electronic_safe」三种提示已实机采到，`interact_key_f_pad` 已建；2026-11-27 probe7/8 第9点普通箱子 3.2px 与第13点电子保险箱 7px 均命中提示（`D:/Temp/bagel_live/nov27/probe.md`）。房卡提示未采 |
| P4–P7 | **部分已观测**（2026-11-27 probe7/probe8，常规零携带，`改建工程区-默认`）：**P4 容器开箱+搜查面板**✅（点按F后面板打开）；**P6 安全箱放入**✅首件（RS+dpad+A 直放，correct item 无丢弃，`BagelDeposit_1795785167326.png`），但**安全箱满时对换不可用**（`d28f141` 起诚实跳过不计失败）；**P5/P7 全部拾取/整理背包**——`全部拾取`=长按 A 0.9s 已实装且日志报「已清空」，但**拾取后背包计数是否增加未确认**（对换失败阻断、DEFEAT局物品不保留，缺拾取前后两个计数快照）；**P7 整理背包**未实测。完整 13 点路线尚未一次跑完：probe9 在第9点 1.0px 提示未触发被跳点、随后跳点离场时箱面板迟到打开遮挡世界致镜头朝向丢失（详见 probe.md 第九次） |
| P8 退出 | **实测自动走通 17 次**（1 次启动恢复 + 16 次入场，19:14:18–19:45:19，后台手柄 1920×1080）：`输入:手柄 START` → 19:14:20.772「已到暂停菜单」→ `输入:手柄 Y` → 19:14:21.816「已到退出确认」→ `输入:手柄 A` → 19:14:22.781「已到贝果结算」→ `输入:手柄 A` → 19:14:23.936「已继续结算」→ 19:14:25.345「已到结算仓库」→ `输入:手柄 START` → 19:15:19/19:45:19「已返回贝果入口」。门依次是 `pause_visible`（战况/设置 + 脱离卡死/退出）、`exit_prompt_visible`（确认退出战斗 / 仅保留安全箱内物资）、`result_title`、`warehouse_visible`（长按入库 + 返回研究站）。`Y` 键帽在线上裁剪 OCR 里读不出（0/52），退出步改判同行 `退出` 文字（`c7b0cdf`）；**16:9 的 `A 选择` 页脚比 16:10 低约 55 px**，16:10 采样的窄 rect 会裁掉，导致 19:03 那局三次重试后停止（`890d5ab`，夹具 `p8-run-exit-confirm-169`）。结算页门是标题 + `继续` |
| P9 菜单 | 首页、选图、难度、备战入场、入场提示、结算页、空仓库返回都有实机帧和回放测试（`tests/test_bagel_entry_navigation.py`）。**结算仓库有物入仓已验证**（2026-11-27 probe8：安全箱 1 格→0、仓库占用 28→29，手柄长按 A 入库，页脚 `A 长按入库`，`final_state.png`）；出售仍未验证（`auto_clean_warehouse` 测试期一直关闭） |
| P10 转向 | 右摇杆 30/50/100/200 ms 平均 3.1°/5.6°/12.4°/25.7° → 后台死区 4.7° / 7.9°（`route/tuning.py`） |
| P11 碎步 | 左摇杆 50/100/200/500 ms 平均 0.7/1.6/2.1/6.8 px → 后台碎步 0.05 s，半径不变 |
| P12 | 预设面板 = 焦点离开代理人槽后**长按 X 1 s**；卸装 = 焦点在已装备槽**短按 X**（Y 是出售，禁止）；撤离/VICTORY 只有他人录像证据。手柄长按 View 0.8 秒打开局内背包已实测，手柄敌人 HUD 待采 |

画面覆盖与菜单几何（哪些画面有 16:9 实机帧、哪些 rect 仍是折算值）见 `docs/major-feature-parity.md` 的「贝果后台手柄实测」。

## 用户的约束（必须遵守）

- 中文回复；工作在 `D:`，临时文件放 `D:/Temp` 并清理。Git 用 `git -c safe.directory='*'`；提交用 eval 的 `commit` 草稿只提交自己的改动。
- **2026-11-25 晚的新授权（原文）**：「只要不消耗菲林，我允许你进行任何操作（不包含会被反作弊系统反制的操作），你可通过 computer use 或 okzzz 调试接口继续推进」。
  - **放宽了什么**：不再需要每次开跑前单独征得同意——常规局、以及**消耗武备耐久的 `extract`/`combat` 局**都可以直接起（`extract`/`combat` 仍要看下面「需要用户决定」第 3 条的确认）。
  - **没有放宽**：任何消耗菲林（原石）的操作都禁止——商店购买、兑换、充值、抽卡、用菲林补体力、月卡，一律不做；看到菲林/购买/充值/兑换/补充/确认消耗的弹窗，不点确认，按 B 退出并留图报告。
  - **没有放宽**（沿旧约束，除非用户另行说明）：不做反作弊会反制的事（不改游戏文件、不读写游戏内存、不注入、不加速/改时间、不做封包、不挂调试器）；不自动修复/重造武备；不推进主线。
  - **自动出售：用户存着的设置是开着的**——`configs/App_Bagel.json` 是 `auto_clean_warehouse: true`、`sell_interval: 5`，`config/01/one_dragon/bagel.yml` 同值，两份都等于 `D:/Temp/bagel_live/backup2/` 与上午的 `backup/App_Bagel.json`。**不要永久改它**，也不要让它在测试里悄悄生效：**每次测试运行前都必须在两份文件里临时改成 `false`**（连同难度、失败上限一起改，见「操作要点」第 1 条），跑完从新备份还原并做 md5 核对。今晚日志里的「清理仓库已关闭」只是临时关掉的结果，不是用户的常态；直接拿还原后的文件 `task_start`，日志会写「自动出售已开启，使用默认方案，共 2 步」（18:48:06、18:51:46 原文）。
  - **难度**：默认难度仍是 `高危`（`config/01/one_dragon/bagel.yml` / `configs/App_Bagel.json`）。临时改成 `常规` 必须在结束时还原（今晚已还原）。
  - **是否覆盖「改默认难度」**：授权原文没有提设置项，见「需要用户决定」第 4 条；在得到答复前，除临时改回常规并在收尾时还原之外，不要改默认难度。
- 用户自己启动并登录游戏；程序不要替用户登录、不要找账号口令或验证码。每次启动游戏前重新读一遍现场，不信旧 hwnd。
- 「已送达」≠「已生效」：每步用新帧核验状态/焦点再发下一步；未知弹窗保留现场，不点确认。手动输入一律 `acquire` → 绑帧 → `action` → 新帧确认 → `release`（脚本里放 `trap`）。
- 不要把常规局成功当成 V3 高危验收。
- 不要同时起两个调试实例；`ZenlessZoneZero.exe` 不要动（只关 ok-zzz 自己的窗口）。

## 上次现场快照（2026-11-25；仅作历史记录）

本节以下记录不代表当前设备、账号配置、运行实例、窗口句柄或工作区状态。每次实机测试前必须重新核验当前进程、窗口、正确运行目录的 `tools/live_debug.py --root <运行目录> status` 与配置；不得复用本节旧 PID/HWND，也不得在没有有效 HWND 和新帧时发送输入。

- **游戏**：`ZenlessZoneZero.exe` PID 23740（`绝区零`）仍在运行，是用户今晚之前自己启动的。最后一次看到的画面是**贝果主页面**（「迷宫诡域：古怪试炼」，右下 `前往空洞`、`B 返回`），帧 `D:/Temp/bagel_live/run2/907-final-hub.png`（2026-11-25 20:02 前后）。不在局内，没有挂着的弹窗；控制已释放（`lease_seconds: 0`），任务已停（`人工结束`，最后一次统计「入场=16」）。
- **调试实例**：已按「关 ok-zzz 主窗口」的方式关闭（`CloseMainWindow()` 返回 True），`tools/live_debug.py status` 现在报「没有运行中的实时调试接口」，`debug/live/session.json` 已删除；`Get-CimInstance` 检查后没有 `main.py` 进程残留（只剩本机工具用的 python）。
- **配置**：早已还原并与 `D:/Temp/bagel_live/backup2/` 逐字节一致（md5 相同）——
  - `configs/App_Bagel.json`（**实际生效的那份**，`difficulty: 高危`、`auto_clean_warehouse: true`、`max_consecutive_failures: 5`）
  - `config/01/one_dragon/bagel.yml`（同三项；程序每次起任务会从上面那份覆盖写，所以两份要一起看）
  - `plugin_data/bagel/route_settings.yml`（`janus_video_store → 录像店-默认`、`janus_worksite_station → 白鸽工地站-默认`、`janus_south_station → 六昏街南站-默认`，其余 null）
  - `configs/devices.json` 没有还原：程序自己把 `preferred`/`selected_hwnd` 从 `pc_134524` 改成 `pc_1183260`（当前在跑的那个窗口），还原会指回一个已经不存在的 hwnd。
- **证据**：`D:/Temp/bagel_live/run2/`（1801 个文件、415 MB，含 `r4-*` 逐帧 jpg 与 `*_timeline.txt`）、`D:/Temp/bagel_live/run1/`（104 个文件、26 MB）、`backup/`、`backup2/`、`plugin_data/bagel/screenshots/`（今晚的失败现场与 16:9 备战图）。全部是仓库外路径，见下一节表格。
- **代码**：功能代码停在 `15407e0`，其上只有一次文档提交（本文档），`git log --oneline -1` 与空白的 `git status --porcelain` 就是干净状态。
- **全量套件**（2026-11-25 20:09，Python 3.12 / `.venv`）：`2247 passed, 2 skipped, 1 warning in 219.78s (0:03:39)`；`tools/gen_app_tasks.py --check` 输出「生成文件与生成器一致」。
- 今晚没有花任何菲林、没有买卖、没有修造装备、没有推主线、没有改画质或分辨率。

## 操作要点（今天踩过的坑）

1. **跑测前的配置四步（今晚就是这么改的，别省）**：
   1. **备份**：`mkdir -p D:/Temp/bagel_live/backup<N>`，把 `configs/App_Bagel.json`、`config/01/one_dragon/bagel.yml`、`plugin_data/bagel/route_settings.yml`（可再加 `configs/devices.json`）按 `<目录>_<文件名>` 复制进去。
   2. **`configs/App_Bagel.json`**（实际生效的那份）改三项：`difficulty` `高危`→`常规`、`auto_clean_warehouse` `true`→`false`、`max_consecutive_failures` `5`→`1`；`mode: run`、`map: 雅努斯幻境`、`max_success_rounds: 1`、`sell_interval: 5`、`buy_keycard_count: 1`、`keycard_reserve: 0`、`keycard_room: ''`、`clean_mode: default`、`blueprint_priority: true`、`auto_buy_keycard: false` 全部保持原值。
   3. **`config/01/one_dragon/bagel.yml`** 改同样三项（它会在起任务时被上面那份覆盖，两份必须一致；程序还会顺手加一行 `route_override: ''`，还原时按备份原样盖回去）。
   4. **`plugin_data/bagel/route_settings.yml`** 改三项：`janus_video_store` `录像店-默认`→`录像店-非高危`、`janus_worksite_station` `白鸽工地站-默认`→`白鸽工地站-非高危`、`janus_south_station` `六昏街南站-默认`→`null`（其余出生点本来就是 `null`）。
   验证生效：`task_start` 后日志应出现「即将进入雅努斯常规。成功次数上限：1。连续失败上限：1。」与「清理仓库已关闭。程序只入仓，不出售物品。」（今晚 19:25:58.112 / .113 两条）。**不改就跑会怎样**：18:48:06 与 18:51:46 的日志原文是「即将进入雅努斯高危」「连续失败上限：5」「自动出售已开启，使用默认方案，共 2 步」——也就是会进高危并开自动出售。
   还原：三份 `cp` 回去后 `md5sum` 两侧一致才算收工（今晚还原后的值：`e38b1abaeee16182618e4d82ecea5e21` = `config/01/one_dragon/bagel.yml`、`8f2c30051db614039e3568a549f2d2ee` = `configs/App_Bagel.json`、`f899e1babea087022a160b2ee579c406` = `plugin_data/bagel/route_settings.yml`）。
2. **实时配置的源头是 `configs/App_Bagel.json`**，不是 `config/01/one_dragon/bagel.yml`。程序在每次 `task_start` 时把 JSON 里的值写进 yml（日志「🥯 贝果计划：配置已应用」，19:48 那次 yml 被改写并多出 `route_override: ''`）。**只改 yml 不起作用**；要改就两份都改，收尾再一起还原。
3. **出生点路线开关**保存在 `plugin_data/bagel/route_settings.yml`，按出生点 ID 记录。雅努斯有 `janus_video_store`（录像店）、`janus_worksite_station`（白鸽工地站）、`janus_south_station`（六昏街南站）、`janus_construction`（改建工程区）、`janus_worksite_depths`（工地深处），城郊有 `windworn_*`、`bahamut_*` 和 `bunless_bae_town_east`、`bunless_bae_town_west`。值形如 `{source: default, route_id: 录像店-非高危}`，`null` 表示关闭。手动改文件前先备份到 `D:/Temp/bagel_live/backup*/`。雅努斯初始开启上一节列出的三条路线，城郊初始全关。
   - **开启野人镇跑刀**。选「城郊幻境」和「跑刀」，把「指定路线」设为「按出生点开启路线」。打开「出生点路线」，在 `野人镇_东`、`野人镇_西` 分别选择对应的「街边机械保险箱」路线，可只开其中一条，最后点「保存路线」。
   - **只跑指定路线**。在「指定路线」直接选野人镇东线、西线或风蚀公路低、高的「旅馆外箱」。`route_override` 只匹配所选路线的出生点，不更改出生点开关。
   - **关闭城郊跑刀路线**。先把「指定路线」切回「按出生点开启路线」，再把对应出生点设为「关闭」并保存。城郊跑刀可恢复全关，未指定路线且全关时 `check_ready` 会拦截启动。雅努斯跑刀、撤离和战斗仍要求至少开启一条适用路线才能保存。
4. **出生点重选保护**：同一任务连续 4 局未命中已开启路线后，程序仍先退出并返回贝果入口，再停止任务；识别到有路线的出生点会清零连续计数。
5. **改代码后要换实例**：现在没有热重载。关 ok-zzz 主窗口（`(Get-Process -Id <pid>).CloseMainWindow()`，返回 True 后 `session.json` 会消失）→ 确认 `status` 报「没有运行中的实时调试接口」→ 重新 `main.py --live-debug`。绝不要杀 `ZenlessZoneZero.exe`。
6. **静态画面会被判「画面冻结」**：任何页面 15 秒完全不变，截图通道会拒绝发布，任务报「无法取得可用的游戏画面」并停止（18:54 在选图页遇到）。开任务前把游戏放到会动的画面上（大世界），或者开机即点，别让它在备战/选图页干等。
7. **`analyze` 的整帧 OCR 与线上「先裁 rect 再 OCR」不是一条路径**：键帽（`Y`、`A`）在裁剪路径里经常读不出，整帧能读到。判门要么走真实 OCR 后端写测试，要么改判同行文字。
8. **调试接口的坑**：`@文件` 必须写 `D:/Temp/...`（写 `/d/Temp/...` 会被拼成 `D:\d\Temp`）；`cmd //c` 在这个 shell 里会把 `/c` 吃掉，查进程用 PowerShell `Get-CimInstance Win32_Process`；`op: "key"` 走的是窗口消息，游戏一旦显示手柄键帽就忽略它——**按手柄键用 `op:"action"`**（`pad_y`、`pad_a`、`confirm`、`menu`、`back`、`dpad_*`、`tab_prev/tab_next`）。接管（`acquire`）空闲 60 秒自动释放，隔一会儿不发指令会收到「请先接管控制」。

常用命令（Git Bash，仓库根；`export PYTHONIOENCODING=utf-8 TMP=D:/Temp TEMP=D:/Temp` 先做一次）：

```bash
# 启动（会开一个 ok-zzz 窗口；stdout 留档）
nohup .venv/Scripts/python.exe main.py --live-debug > D:/Temp/bagel_live/app-stdout.log 2>&1 &
.venv/Scripts/python.exe tools/live_debug.py status
# 起任务（不带演练）：        {"op":"task_start","task":"App_Bagel"}
# 起任务（演练停在节点前）：  {"op":"task_start","task":"App_Bagel","stop_before":["确认入场并等待加载"]}
.venv/Scripts/python.exe tools/live_debug.py command "@D:/Temp/bagel_live/c7.json"
.venv/Scripts/python.exe tools/live_debug.py command "@D:/Temp/bagel_live/c4.json"
# 停任务 / 释放控制 / 抓帧
.venv/Scripts/python.exe tools/live_debug.py command "@D:/Temp/bagel_live/c8.json"   # {"op":"task_stop","task":"App_Bagel"}
.venv/Scripts/python.exe tools/live_debug.py release
.venv/Scripts/python.exe tools/live_debug.py frame "D:/Temp/bagel_live/run2/x.png"
# 干净关闭实例（先拿到 main.py --live-debug 的 PID）
powershell -NoProfile -Command "(Get-Process -Id <pid>).CloseMainWindow()"
```

## 后续工作用到的文件与资料

### 计划与状态

| 路径 | 是什么 / 什么时候用 |
|---|---|
| `docs/bagel-handoff.md` | 本文。接手先读这一份 |
| `docs/major-feature-parity.md` | 「贝果后台手柄实测」「贝果路线录制」两节 + 功能表里的贝果行；实机按键与画面覆盖以它为准 |
| `docs/live-debug.md` | 实时调试接口的完整说明（`status`/`frame`/`command`/`stop_before`/泄漏与冻结保护），开实例前必读 |
| `docs/technical-notes.md` | 全库技术札记；**目前没有贝果或快捷手册相关内容**（`grep -c '贝果\|Bagel'` = 0），不用去翻 |
| `THIRD_PARTY_NOTICES.md` | 第 29–34 行是 zzz-bagel-plugin（GPL-3.0，`e49672b`）的移植声明与文件范围；新增贝果文件时照抄这一条 |
| `docs/bagel-automation-plan.md` | 已经过用户批准的执行方案（S0–S8 全部要求与验收口径）。**原件在仓库外** `D:/Temp/BAGEL_AUTOMATION_PLAN.md`（16 KB，可能被清理），这份是 2026-11-25 复制进仓库的副本 |
| `docs/bagel-evidence/hud-attack-template.md` | 正常攻击 HUD 模板在实机贝果帧上的命中率测量（16:9 0.985、16:10 还原后 0.977）→ `48cf77b`。改 `in_run_hud`/战斗门时看 |
| `docs/bagel-evidence/walker-audit.md` | `BagelRouteWalker` 15 个节点、每帧截图时序、游标与跳过机制、STATUS 出口与 app 映射的只读审计。动 walker 前必读 |
| `docs/bagel-evidence/video-ui-catalog.md` | 两段键鼠录像（430/436）的结算页、备战、仓库、搜查面板 UI/OCR 目录；`VICTORY` 版式的唯一来源 |
| `docs/bagel-evidence/video-pad-controls.md` | 三段公开手柄录像的键帽（glyph）与点按/长按证据；局内背包键、容器交互提示要在这里找线索 |
| `docs/bagel-evidence/battle-presence-eval.md` | `combat` 交权给宿主战斗引擎的离线评估（线程归属、清场判据、1 fps 回放结果） |

### 代码地图

| 路径 | 是什么 / 什么时候用 |
|---|---|
| `src/zzz_od/application/bagel/bagel_app.py`（1038 行） | 应用节点图：`check_ready` → `enter` → `check_spawn` → `run_flow` → `exit_after_success`/`exit_unsupported` → `settle`/`settle_after_defeat` → `return_after_success` → `decide_success_rounds`。改流程先看它 |
| `.../bagel_config.py`（476） | `BagelConfig`：mode/map/difficulty/rounds/clean 的读写与 `validate()` |
| `.../defs.py`（113） | `pad_driven()`、模式/难度/地图常量、清理方案默认值、`INTERACT_TAP_SECONDS` |
| `.../operation/enter.py`（653） | 入场：启动恢复、仓库、快捷手册、选图、难度、备战、零携带核对、入场确认 |
| `.../operation/exit.py`（191） | 局内退出到仓库：暂停菜单 → Y → 确认 → 结算 → 仓库 |
| `.../operation/settle.py`（172） | 结算仓库：入仓判断、成功/空箱计数 |
| `.../operation/clear_loadout.py` | 备战卸装，两帧稳定且页脚核实后短按 X，复核状态，超时不补按，绝不按 Y |
| `.../operation/combat.py`（93） | `BagelCombatGuard`：把输入交给宿主自动战斗并判清场 |
| `.../operation/operation.py`（376） | 贝果操作基类：`press_back`/`press_pause_menu`/`in_run_hud`/`release_flow_inputs` |
| `.../operation/organize_backpack.py` | 局内整理背包。手柄长按 View 打开，按焦点移动物品，按 B 返回。仅整理普通背包完整可见的排 |
| `.../operation/container.py`（165） | 容器交互（打开/拾取） |
| `.../operation/open_compendium.py`（226） | 从快捷手册进贝果入口 |
| `.../route/route_walker.py`（3102） | 局内路线执行器：15 个节点、定位、转向、卡死、战斗、整理 |
| `.../route/input_worker.py`（1165） | 手柄输入线程（串行化、脉冲、松键） |
| `.../route/route_model.py`（656） | `BagelRoute`/点位/`check_run_points`/`check_route_start` |
| `.../route/route_store.py`（915） | 路线目录、开启选择读写、损坏文件处理 |
| `.../route/route_recorder.py`（560） | 前台录制（按键绑定走 `recorder_bindings`，默认 1–8/退格/F8） |
| `.../route/recorder_bindings.py`（150） | 录制按键绑定：默认值、键名校验、重复拒绝、配置还原/序列化 |
| `.../route/recorder_overlay.py`（543） | 录制悬浮窗面板与快照桥：无边框置顶不抢焦、拖拽/边缘缩放、排除截图、游戏失焦自动隐藏 |
| `src/tasks/bagel_recorder_overlay.py`（228） | 悬浮窗宿主：GUI 线程创建/销毁的编组（Signal+事件握手），Qt 不可用时静默降级 |
| `.../route/route_stats.py`（304） | 路线统计与收益 |
| `.../route/tuning.py`（39） | 后台死区/碎步/到点半径（实测值都在这里） |
| `.../vision/timer.py` | 局内倒计时读数（点亮段）与 `ExtractionBudget` |
| `.../vision/map_locator.py` | 小地图裁剪与分层底图定位 |
| `.../vision/prompt_list.py` | 交互提示行识别 |
| `.../vision/template.py` | 模板 id 与 `has_template` |
| `.../vision/screen.py` | 贝果画面判定小工具 |
| `src/navigation/bagel.py`（314） | **后台手柄的菜单导航层**：所有 rect（`_ENTRY_*`、`_PAUSE_*`、`_RESULT_*`、`_WAREHOUSE_*`、`_PREPARE_*`、`_PRESET_TITLE`）与 `_menu()` 折算都在这里。16:9 问题全在这一层 |
| `src/navigation/common.py` | `ocr_rows`/`norm_text`/`focus_mask`/`bump`/`lit`（判门公用件） |
| `src/navigation/menus.py`、`map.py` | 其他应用的菜单/地图导航，贝果复用的部分 |
| `src/controls/gamepad.py` | `press(ctx, button, duration)`：所有后台手柄按键的唯一入口 |
| `src/controls/window_input.py` | `WindowMessageInput`：后台点击/拖拽/按键 |
| `src/live/runtime.py` | 调试接口的运行时桥：`acquire/release/analyze/action/task_*`、坐标映射、手柄切换 |
| `src/live/service.py` | HTTP 端口、鉴权、指令队列、`pad_combo` |
| `src/live/check.py` | 会话自检 |
| `tools/live_debug.py` | 本机客户端（`status/enable/release/events/frame/command/bundle/watch`） |
| `tools/gen_app_tasks.py` | 生成 `src/tasks/app_tasks.py`；改应用注册后跑 `--check` |
| `tools/sync_option_i18n.py` | 选项文案 i18n 同步 |
| `src/tasks/app_tasks.py` | 自动生成的 `App_Bagel` 入口（不要手改） |
| `src/tasks/app_option_ui.py` | 应用设置页（贝果的面板、路线编辑器、录制选项都挂这里） |
| `src/tasks/task_presentation.py` | 任务名/图标/展示信息 |
| `src/config.py` | 运行目录、`config_folder`、迁移钩子（`main.py` 先读它） |

### 资源

| 路径 | 是什么 |
|---|---|
| `assets/template/bagel/`（17 个子目录） | 键帽与图标模板：`interact_key_f`（键鼠 F）、`interact_key_f_pad`（手柄 A）、`card_key_icon`、`searched_icon`、`safe_slot_locked`、10 个门禁卡图标目录 |
| `assets/game_data/bagel/routes/` | 23 个 `*.sample.route.json`，共 284 点。11 条独立跑刀路线共 95 点，3 条试验撤离路线共 103 点，另有 6 个房卡入口段共 51 点、3 个房间段共 35 点。 |
| `assets/game_data/bagel/spawn_points.yml` | 11 个出生点（坐标/层/半径/首次默认路线） |
| `assets/game_data/bagel/keycard_rooms.yml` | 开房卡的房间清单 |
| `assets/game_data/bagel/item_badges/` | 物品角标 |
| `assets/game_data/map_locator/layers/{janus,suburb}/` + `layers.json` | 分层小地图底图（雅努斯、城郊），定位与录制共用 |
| `assets/game_data/screen_info/bagel_*.yml`（10 个） | 贝果画面定义：`bagel_{hub,map,prepare,enter_confirm,exit_confirm,warehouse,result,hud,mimic_notice,shop}.yml`；改区域前先看它和 `_od_merged.yml` 的合并结果 |

### 路线覆盖和验证范围

| 地图与用途 | 样例及点数 | 验证情况 |
|---|---|---|
| 雅努斯幻境跑刀 | 7 条共 67 点。`录像店-默认` 7 点、`录像店-非高危` 6 点、`白鸽工地站-默认` 13 点、`白鸽工地站-非高危` 4 点、`改建工程区-默认` 13 点、`六昏街南站-默认` 10 点、`工地深处-默认` 14 点 | 覆盖全部 5 个登记出生点。[2026-12-09 实机记录](live-test-2026-12-09.md)确认改建工程区常规零携带走完 1 局，搜查了第 9 点普通箱和第 13 点电子保险箱，入仓后返回入口。其他路线、高危和连续挂机仍待验证。 |
| 城郊幻境跑刀 | 4 条共 28 点。野人镇东、西各 5、8 点，风蚀公路低、高的「旅馆外箱」各 6、9 点 | 覆盖 6 个登记出生点中的 4 个。巴哈姆特仓库北、东暂无独立跑刀短线。四条路线仅做过分段回放。 |
| 城郊幻境试验撤离 | 仓库北 47 点，末点 `05_1_0 (931, 677)`。风蚀公路低、高各 30、33 点（2026-12-18 实机绕行段），末点 `Custom3 (205, 203)` | 仓库北/东与野人镇路线已实机走通；风蚀公路高线已实机走完全程但同区出生终点无锚点提示，低/高默认关闭。 |
| 城郊幻境房卡 | 野人镇东、西到仓储中心二层板房分别 11、12 点，到芝邦邦餐厅分别 5、8 点。风蚀公路低、高到汽车旅馆二层分别 6、9 点。按上述房间顺序，房间段分别为 15、10、10 点 | 入口段和房间段按目标房间拼接，已做离线校验，尚待实机验证。 |

**野人镇两条路线**沿用芝邦邦餐厅入口段的前 3 个（东）或 6 个（西）途径点，在 `城郊幻境/Custom4 (937, 189)` 转向 `(918, 195)` 的机械保险箱，路线中没有开门或刷卡操作。录像 A 和 B 分别验证东、西出生点，录像 A 的 186.3–189.2 秒验证末段定位、保险箱提示和模拟长按后的搜查面板。中间路段沿用原有点位，两条路线都未做完整实机验收。录像 B 同一位置附近还出现过古怪卜卜箱，容器和收益可能变化。

**风蚀公路**低、高两条短线分别沿用汽车旅馆入口的前 3、6 个点，从 `(168, 371)` 前往院内 `(137, 380)`，停在一层。两条「旅馆至公路撤离（首领区试验）」沿短线返回院内，绕过楼梯再走公路。撤离模式不会自动处理首领，选择长线前请确认模式。

**撤离末段**可在[城郊撤离回放](bagel-evidence/replay-2026-12-14.md)中复核风蚀公路 `Custom3 (205, 203)` 和巴哈姆特仓库 `05_1_0 (935, 661)` 的站位、长按提示、倒计时与结算。录像 B 从野人镇开局，仓库北样例取自同层经过出生点附近的分段轨迹。前两段逆向取点，仓库北出生与同区免费锚点能否同时出现仍需核实。风蚀公路在首领出现前后分段取样，尚未验证战斗结束后能否继续走完。

**脱战重定位**保留当前地图和路线目标，清空旧坐标与快速拾取状态。战斗末帧不参与重定位，新帧定位成功前不会按 F 拾取。首次新帧定位失败后停下等待，不消耗起步重试次数。10 秒内恢复则继续前往原目标，连续失败满 10 秒则返回可恢复失败。已用模拟时钟验证，仍待实机复核。

### 测试与夹具

| 路径 | 覆盖什么 |
|---|---|
| `tests/test_bagel_entry_navigation.py`（564） | 入场/选图/难度/备战/零携带/暂停退出/结算/仓库的键串与回放；**新增三条**：16:9 退出确认页脚（真实 OCR）、启动恢复后从仓库回主页面、黑屏时等待而不是吃重试 |
| `tests/test_bagel_route_interaction.py` | 局内提示、容器、保险箱、拾取、脱战后等待新帧定位和 10 秒超时 |
| `tests/test_bagel_route_town_replay.py` | 野人镇东、西出生点和入口段接续、保险箱末段、指定路线和按出生点开关 |
| `tests/test_bagel_route_wind_replay.py` | 风蚀公路低、高短线与撤离线的接续、容器提示、三轮光圈、单排和双排物品格、分层定位和末点 |
| `tests/test_bagel_anchor_replay.py` | 城郊两处撤离站位的小地图定位与提示识别、倒计时和结算 |
| `tests/test_bagel_route_recording.py` | 录制、保存、v2/v3 路线校验 |
| `tests/test_bagel_background_input.py`（253） | 后台手柄输入线程与串行化 |
| `tests/test_bagel_input_worker.py`（215） | `input_worker` 的脉冲/空闲/松键 |
| `tests/test_bagel_combat.py`（112） | `BagelCombatGuard` 判据与交权 |
| `tests/test_bagel_prompt_list.py`（128） | 交互提示行解析 |
| `tests/test_bagel_memory_release.py`（160） | 局间垃圾回收与内存 |
| `tests/test_bagel_round_perf.py`（43） | 单局耗时统计 |
| `tests/test_bagel_unlock_safe.py`（94） | 电子保险箱解锁 |
| `tests/test_bagel_buy_keycard.py`（38） | 开房卡自动买卡的门 |
| `tests/test_live_debug.py`（641） | 调试接口：端口、鉴权、指令、帧、`stop_before` |
| `tests/test_quick_nav.py`（208） | 快捷手册导航（贝果入口复用它） |
| `tests/test_background_navigation.py`（228） | 后台窗口消息导航 |
| `tests/test_drag_timing.py`（90） | 三段拖拽时序 |
| `tests/bagel_prompt_frames.py`（25） | 提示帧样例的辅助脚本 |
| `tests/fixtures/bagel/`（58 个文件：25 png + 26 json + 7 webp） | 见下表 |

夹具表（`tests/fixtures/bagel/`；json 是同一帧的整帧 OCR 行，webp 只有图）：

| 夹具 | 客户区 | 画面 | 采集方式 |
|---|---|---|---|
| `entry-hub` | 16:10 `3024×1898` | 贝果主页面（迷宫诡域） | 实机调试接口 analyze |
| `entry-map-{locked,normal,outskirts}` | 16:10 | 选图页（锁定 / 常规可进 / 城郊） | 实机调试接口 analyze |
| `entry-prepare`、`p9-entry-start`、`p9-entry-after-weapon` | 16:10 | 备战页 / 按 Start 后 / 入场弹窗 | 实机调试接口 analyze |
| `p1-run-hud`、`p3-run-prompt` | 16:10 | 局内 HUD / 「助战物资」提示 | 实机调试接口 analyze |
| `p8-run-pause`、`p8-run-exit-confirm` | 16:10 | 暂停菜单 / 退出确认 | 手动按键后抓帧（`runtime.log` 的 acquire→action→analyze） |
| `p9-run-result`、`p9-run-warehouse`、`p9-warehouse-return` | 16:10 | `DEFEAT` 结算 / 仓库 / 返回 | 实机调试接口 analyze |
| `p12-preset-panel`、`p12-prepare-item-focus`、`p12-tactical-focus`、`p12-tactical-unloaded` | 16:10 | 预设面板 / 备战焦点槽 / 卸装前后 | 实机调试接口 analyze |
| `handbook-bagel-focus`、`handbook-letterboxed` | 16:10 | 快捷手册（贝果焦点 / 黑边） | 实机调试接口 analyze |
| `entry-prepare-169`、`p1-run-hud-169` | 16:9 `2560×1440` | 备战 / 局内 HUD | 自动运行截图（11-25 11:34、11:59） |
| `p9-run-result-169`、`p9-run-warehouse-169` | 16:9 `2560×1440` | `DEFEAT` 结算（时限耗尽）/ 仓库 | 自动运行截图（12:26、12:34） |
| `p8-run-exit-confirm-169` | **16:9 `1920×1080`** | 退出确认（`取消`/`确认` 高亮/`A 选择`） | 自动运行失败现场（19:03，程序自己存），2026-11-25 新加，配 `890d5ab` |
| `prompt_{aligned,done_zero,holding,pickup_above,pickup_over_box,pickup_over_safe,searched}.webp` | 第三方 720p | 容器提示的键帽/点按/长按/已搜 | 他人录像抽帧（非本账号） |
| `result-victory-pad.json` | 第三方 720p | `VICTORY` 结算页的 OCR 行（**只有 json，没有 png**） | 他人手柄录像放大帧 |

### 运行时数据与配置

| 路径 | 是什么 |
|---|---|
| `configs/App_Bagel.json` | **实际生效的贝果设置**（程序启动/起任务时读它并写进下面的 yml） |
| `config/01/one_dragon/bagel.yml` | 一条龙组里的贝果设置副本；每次起任务被上面那份覆盖 |
| `plugin_data/bagel/route_settings.yml` | 路线开启选择（出生点 → 路线引用，`null` 为关闭）+ 开房卡房间段选择 |
| `plugin_data/bagel/routes/` | 自定义录制路线 `custom_*.route.json`。**现在不存在**——还没录过，录第一条后才会创建 |
| `plugin_data/bagel/route_records.jsonl` | 每局路线结果（今晚 16 局写进去了，4.7 KB） |
| `plugin_data/bagel/screenshots/` | 失败现场与关键帧（`Bagel{Enter,Exit,App,OpenCompendium}_<ms>.png`） |
| `configs/devices.json` | 启动页选择：截图方式 `WGC`、交互方式 `BackgroundGamepad`、当前窗口 hwnd |
| `logs/ok-script.log`（+ `.2026-1x-xx.log` 归档） | 任务日志（节点、返回状态、输入、失败现场路径）；交接时 614 KB |
| `logs/runtime.log` | 调试接口与窗口事件日志（acquire/action/analyze、窗口尺寸变化） |

### 仓库外的证据（可能被清理）

| 路径 | 大小 | 是什么 / 什么时候需要 |
|---|---|---|
| `D:/Temp/bagel_live/run2/` | 1801 文件 / 415 MB | 今晚逐帧 jpg（`r1-*`…`r4-*`）+ `*_timeline.txt`（每帧 OCR 摘要）+ `000`–`907` 关键帧（`902-pause`、`903-exit-confirm`、`904-result`、`905-warehouse`、`906-hub`、`907-final-hub`）。查今晚任何画面都从这里找 |
| `D:/Temp/bagel_live/run1/` | 104 文件 / 26 MB | 11-25 上午 11:27–12:44 的帧与 json |
| `D:/Temp/bagel_live/backup/` | 2.4 KB | 11-25 上午改配置前的三份原件（`App_Bagel.json`、`one_dragon-bagel.yml`、`route_settings.yml`） |
| `D:/Temp/bagel_live/backup2/` | 2.6 KB | **今晚的备份，收尾还原用的就是它**（`config_01_one_dragon_bagel.yml`、`configs_App_Bagel.json`、`configs_devices.json`、`plugin_data_bagel_route_settings.yml`） |
| `D:/Temp/bagel_live/hudeval/` | 371 KB | `REPORT.md`（已抄进仓库）+ `results.json` + `crops/` |
| `D:/Temp/bagel_live/walker-audit.md` | 31 KB | 已抄进仓库 `docs/bagel-evidence/walker-audit.md` |
| `D:/Temp/bagel_live/*.png|json` | — | 更早的探针帧：`prep0`、`hub1/hub2`、`wh1`、`now1`、`s0`、`keep-169-defeat`、`keep-169-warehouse-empty`、`run1-now`、`run1-end`、`tz-{169,1610a,1610b}`、`timer-montage`、`timer-zoom` |
| `D:/Temp/bagel_live/{lv,roi,watch}.py`、`sample.py`、`diag_exit.py`、`probe_footer*.py`、`make_fixture.py` | 小脚本 | 今晚的取证/采样/夹具生成脚本；要复现某个测量就看它们 |
| `D:/Temp/bagel_video/PadVideoHunt/` | 19 MB | 手柄录像键帽证据：`REPORT.md`（已抄进仓库）+ `frames/` + `harness.py`。要认新键帽先来这里 |
| `D:/Temp/bagel_video/LocalVideoUiCatalog/` | 9.2 MB | 键鼠录像 UI/OCR 目录：`REPORT.md`（已抄进仓库）+ `harness.py` + `out/`。做 `extract` 的撤离/VICTORY 版式时看 |
| `D:/Temp/bagel_video/BattlePresenceEval/` | 79 MB | 战斗交权离线评估：`REPORT.md`（已抄进仓库）+ `harness.py` + 回放脚本。做 `combat` 前看 |
| `D:/Temp/ref/zzz-bagel-plugin` | 59 MB | 上游 checkout（`e49672b`），含它自己的 `docs/`（`entry.md`、`container.md`、`editor.md`、`heading.md`…）。移植语义有疑义时对照 |
| `D:/Documents/Codex/2026-11-24/ch-c-k/outputs/43072818430-1-192-视频描述.md`、`43675223072-1-192-视频描述.md` | — | 两段键鼠录像的逐帧描述（高危 1 局 / 困难 2 局），做 `extract` 时的人类可读参考 |
| `D:/Temp/bagel_work/` | — | **不存在**（本次会话没有建过） |

### 外部参考

- 上游：`https://github.com/Cora093/zzz-bagel-plugin`，commit `e49672b`，GPL-3.0，插件版本 v0.6.2。
- OneDragon 的 `drag_timing.py`（S0 三段拖拽的来源）。
- 撤离点位图：`https://dukezzz.com/research/janus-source-locations.json`。
- 视频来源（只写报告里出现过的，不要自己编）：
  - `bilibili BV1xSti6XERt` —「低血压的进来治疗，来看鼠鼠第一次体验手柄是啥样的【绝区零搜打撤】」，柒神皮蛋怪，33:59，Xbox 键帽（V1）。
  - `bilibili BV1Hppz6gEEu` —「【绝区零搜打撤-雅努斯】手柄吃饭好难」，锤子草，20:01，PlayStation 键帽（V2）。
  - `youtube wZo8VO4UNjg` —「PS5 ZZZ New Mode (Enigma of the Labyrinth Operation Bagel (Hard Mode)」，Game Rattapol，6:20，PS（V3，困难）。
  - 键鼠两段：`43072818430-1-192`（1280×720，高危，1 局 VICTORY）、`43675223072-1-192`（1152×720，困难，2 局均 VICTORY）——见 `D:/Documents/Codex/2026-11-24/ch-c-k/outputs/`。
- 仓库：origin `R0smontis/ok-zzz`，基线发布 `1c7b4e5 v0.2.17`。

### 提交清单（`git -c safe.directory='*' log --oneline 1c7b4e5..15407e0`，18 条；本文档这次提交在它之后）

```
15407e0 Bagel: wait for the hub instead of spending the three retries on a loading screen   ← 今晚
3b46dc0 Bagel: leave the settlement warehouse from the hub step after a startup recovery    ← 今晚
890d5ab Bagel: read the 16:9 exit-confirm footer and name the retry after the dialog         ← 今晚
fda4685 docs(bagel): record the result/exit gates, HUD measurement and remaining live blockers
8f2e6b0 feat(bagel): stop or skip on the extraction time budget
c7b0cdf fix(bagel): gate the pause exit on its 退出 row instead of the unreadable Y keycap
48cf77b fix(live): align the analysed HUD with the client size, not the preview size
50ef240 fix(bagel): map the 16:9 menu rects and report a VICTORY result as 已撤离
e3d8eef fix(bagel): read the run countdown from its lit segments
b1888ff docs(bagel): add handoff notes; fix Qt teardown crash in Bagel panel test
27ad32b fix(bagel): use measured turn deadbands and step length for the background pad
01ddac6 feat(bagel): unload equipped slots with the controller before entry
7ff1658 feat(bagel): open the loadout preset panel with a held X
1251c08 fix(bagel): calibrate controller HUD, entry and exit from live frames
19e2379 feat(bagel): port routes, recording and controller entry
bef20e8 feat(input): support three-stage drag timing
dc07d33 fix: read complete compendium tab labels
0d0707b fix: align letterboxed quick navigation frames
```

分组：S0 = `bef20e8`；S1–S2 = `19e2379`；S3 与实机校准 = `1251c08` `7ff1658` `01ddac6` `27ad32b`；画面/HUD = `48cf77b` `e3d8eef` `50ef240`；退出/结算门 = `c7b0cdf` `fda4685`；预算 = `8f2e6b0`；宿主快捷手册 = `0d0707b` `dc07d33`；今晚的实机修复 = `890d5ab` `3b46dc0` `15407e0`。

## 已知问题

- **16:9 与 16:10 的小 rect 不是同一套像素**：`_ENTRY_FOOTER` 今晚就是这么坏的（16:10 采样 y 663–730，在 16:9 上把 `A 选择` 裁掉，`890d5ab` 加宽到 880,640,1120,770）。同类仍在 16:10 采样的还有 `_PREPARE_AGENT_ACTION`（备战代理人动作）、`_PREPARE_UNLOAD`（卸下页脚）、`_PREPARE_SLOTS`（备战槽位框）、`_PRESET_TITLE`（预设标题）。暂停页签/操作/退出键三条今晚在 1920×1080 上 17/17 命中，暂可放心。
- **2026-11-29 probe 对换入箱定性 + 不可装备布局修复**：(1) **对换在手柄模式不可用（实锤，非推断）**——安全箱满时「放入安全箱」焦点两次核实后按 A，两格外观无任何变化、无置换选格界面/弹窗，按完焦点直接回网格，按钮是空操作（标准「安全箱已满」行为）。此前 probe 7 推断的「同一枚按钮就是对换入口、游戏自行决定置换格」被推翻。危害链：每件对换候选耗两次空按约 6 秒、RS 中止后焦点永久卡死按钮区连累后续物品、再叠连续失败计数把整局判死——零携带模式安全箱 1 格、第 1 件之后每件都是对换候选，必失败局。修复：对换候选在挑选节点诚实跳过**不计连续失败**，物品留容器由「全部拾取」扫进背包（与前台对换成功后置换落回容器再被扫进背包同一终态），成功局结算照入仓库。(2) **按钮布局随物品类型变化**——可装备物品 2×2（装备/放入背包、放入安全箱/丢弃）；**不可装备物品（材料/贵重物品，大头）没有「装备」**，放入背包/放入安全箱同排并排（事故帧 `p22-esafe-nonequippable-btnfocus.png` 实测：放入背包 (878,630)、放入安全箱 (1060,631)），旧锚点写死装备导致此类物品 OCR「读不全」全灭。修复：锚点自适应——RS 后扫全部 OCR 按钮谁带焦点黄框谁就是锚点，导航改循环（≤4 步、每步重扫锚点重算方向），焦点已在放入安全箱上直接按 A。(3) **RS 在按钮区不循环切回网格**（probe 实测按多次无效、焦点永久卡死），恢复路径补一步 dpad_up（十字键不触发动作，按错无害）。回归：`test_pad_store_to_safe_nonequippable_layout`、`test_pad_transfer_vision_nonequippable_layout_on_incident_frame`（真 OCR+事故帧）、`test_store_swap_skipped_in_pad_mode`、`test_pad_store_to_safe_recovers_grid_focus_with_dpad_up` 等。**待实机复测**：不可装备物品直放填空（此次修复后应首次打通）；dpad_up 恢复有效性未知。
- **2026-11-27 probe 两个实机 bug 已离线修复**：(1) 后台窗口消息**拖拽**在搜查面板 8/8 次画面零变化（两件物品各首次+3 次重拖，probe 摘要里「一件成功」是误读，物流水显示全部失败），后台首次搬运改发**双击**（键鼠提示行有「双击搬运」，菜单链路证明窗口消息点击有效；双击在手柄面板的效果仍无实机帧，由画面核对兜底，重试回退拖拽）；(2) 结算页「继续」第一次点按被入场动画吃掉后 `_bagel_result_a` 锁存不重按，DEFEAT 页空等 40 秒超时——`continue_result` 改为按 2s 间隔补按、上限 5 次、页面消失即停（手动补按同一枚 xbox_a 当场生效，证明键正确）。回归：`test_continue_result_represses_while_the_result_page_stays`、`test_store_first_background_transfer_double_clicks_then_falls_back_to_drag`、`test_live_incident_frames_pass_their_gates_through_the_real_ocr`（真 OCR + 现场帧 `p13-*`）。**双击搬运在手柄面板未经实机验证，下次 probe 的首要观测点。**
- **2026-11-27 二次 probe bug #3 已离线修复**：普通箱子 4.5px 处提示在行进中出现、点按 F 一次后整列消失（首次 probe 同点 2.8px 一次成功；采信距离 40px 远大于生效范围，停稳瞬间还补了一发 15° 转向，余势/朝向边缘都会让提示只在行进中亮一帧），面板不开、选中行永远稳不住，原地空转 8 秒整局判失败。修复：`_box_prompt_lost`——提示整列稳定消失 0.5 秒即回碎步移动重新靠近（移动节点会重新对准目标角度并继续逼近），每点上限 3 次，次数用完按原超时逻辑；只限路线上的普通箱类点，路末现场交互无可回点维持原等待。回归：`test_box_prompt_vanish_returns_to_small_step` 等 5 条（`tests/test_bagel_route_interaction.py` 末尾）。**仍未解**：若重靠近后提示在同一边缘距离再亮再灭，循环不收敛——线下无法标定生效距离/朝向锥，下次 probe 观察重靠近后的实际停点距离与朝向。
- **2026-11-27 三次 probe：入箱搬运改为点「放入安全箱」按钮**（取代双击方案，双击在二次 probe 同样 8/8 零变化已被否定）。事故帧 `p14-store-detail-live.png` vision+OCR 核对：详情面板动作区 2×2——装备（无键帽）、X 放入背包、**放入安全箱（无键帽，纯文字按钮，文字中心 (867,779)，仅此路可激活）**、Y 丢弃；窗口消息点击在退出链路 4/4 生效。实现：后台 ACTION_FILL 先点结果格选中，OCR 在左列检索窗 (760,740)-(990,830) 全字匹配「放入安全箱」后点文字中心；**读不到就不点**（绝不盲点坐标——右边就是 Y 丢弃），回退拖拽由画面核对兜底；对换/叠放/反向复原不走按钮（语义未证实）。**已知风险**：格区焦点是手柄驱动的（事故帧黄框始终在格 1，点格 2 后详情仍是格 1 的物品），点击能否切换详情未证实；若按钮总是作用于焦点格，画面核对会判失败重试、绝不误记，下次 probe 首要观测。回归：`test_store_background_fill_clicks_the_store_button`、`test_store_button_ocr_reads_the_incident_frame`（真 OCR 核事故帧按钮位置 (867,779)±8px，右列背包/丢弃不进检索窗）。
- **2026-11-27 四次 probe：近距离提示消失改为原地等复现（修订 bug #3 重靠近策略）**。四次实机揭示了重靠近的死亡螺旋：2.0px 处提示消失后角色并未出范围（提示在 4.5/6.1px 都自行亮过，是**闪烁不是缺席**），但回移动节点重逼近时，贴脸距离上目标角全是坐标噪声——实测镜头 -175° 狂转、角色在停车等转向期间从 8px 漂到 19px（原因线下不可考：余势/碰撞推出/定位漂移皆有迹象），最后定位丢失+撤离超时整局 DEFEAT。修复：`_box_prompt_close_wait`——距点 ≤6px 时提示消失先原地等 2 秒（从消失起算，覆盖实测闪烁周期 0.7–1.6s），等待期松前进停转向；等满不复现才回移动重靠近（仍计 3 次上限）；>6px 消失按离席直接重靠近不等。回归：`test_box_prompt_vanish_close_waits_in_place` 等 3 条新增（`tests/test_bagel_route_interaction.py` 末尾）。**仍未解**：点按 F 后提示随即消失的直接原因不明——2.0px 与 4.5px 处按 F 均失败过（run1/run3 同样距离又成功过），可能与提示闪烁窗口对齐有关；F 键重按仍受选中行稳定门限制，若闪烁周期与判稳窗口错位，重按永远发不出——这是下一个该观测的点。
- **2026-11-27 点按不开面板的归因分析与两处保守修复**：逐帧复盘四次 probe 排除了两个假设——(1) 判稳门不是瓶颈：两次点按（20.379、21.797）都通过了两帧判稳正常发出；(2) 点按瞬间提示灭掉也不是全部真相：20.578 帧（点按后 0.2s）图标仍在，面板却未像 run1 那样 0.16s 内打开。剩下三个候选：**吃键**（交互键 0.05s 点按——全导航层验证过的手柄点按是 0.12s，结算页手动补按当场生效的同一枚 A 也是 0.12s；离散触发的扫描窗口未必吃得下 50ms）、**交互开始后被打断**（点按后提示消失可能不是闪烁而是交互已开始，但角色余势漂移/碰撞把打开动作中断）、**错位变闪避**（提示灭窗内 A=闪避，这能解释零输入时的位置漂移）。已实施：(a) `INTERACT_TAP_SECONDS` 0.05→0.12 对齐验证过的时长；(b) 每次点按（每点前 3 次）存决策帧 `BagelTapF_*.png`——下次 probe 用它能一锤定音：帧里提示在+面板不开=打断/吃键，帧里提示已灭=错位变闪避，帧里角色在动=余势打断。**未实施**（证据不足）：解耦重按与判稳（重按本来就发得出，且错位按下的代价是闪避位移，更频繁按反而更糟）、交互前强制静止等待（无量化证据）。回归：`test_press_f_saves_the_decision_frame_for_the_first_taps`。
- **2026-11-27 五次 probe 后续：手柄 UI 转存研究（离线，未实现）**。probe 5 确诊鼠标坐标点击「放入安全箱」不生效——手柄 UI 焦点驱动，该按钮无键帽。离线研究全文在 `D:/Temp/bagel_live/nov27/pad-transfer-research.md`，要点：(1) 键帽对称规律已核实——容器栏焦点 X=放入背包、背包栏焦点 X=放入容器、Y=丢弃，**放入安全箱在两个上下文中都无键帽**；页脚有 `RS 功能选择`，功能菜单是否含放入安全箱无证据。(2) V1 手柄玩家整局录像逐帧扫描：背包 4→13 件持续增长、安全箱全程不变——**没有任何录像拍到过手柄模式成功的入安全箱操作**，焦点如何上按钮、RS 菜单内容都是纯实机问题。(3) **埋伏的雷：全部拾取与地面拾取在手柄模式是长按**（V2 89.5-90.2s 进度环实证 0.7s；V1 字幕口播「长按a拾取」），walker 现在全部用点按——开箱点按有效（probe 5 实证）但全部拾取/拾取多半要改长按；门/撤离锚点本来就是长按。(4) 局内背包入口=长按 View（⧉，HUD 有 ▼ 标记），开包后的手柄画面零录像证据。(5) 设计方案两路线待实机 probe 裁决：甲=焦点可达则直放改写纯手柄导航；乙=两步法（长按A全部拾取/逐格X → 长按View开包 → 背包内搬入安全箱）。probe 清单 P-a~P-f 见研究报告第三节。模式 A 跑刀零携带手动退出只保留安全箱，第二步不可省略。
- **2026-11-27 手动 probe 突破后：手柄转存与长按交互已实现（路线甲）**。手动 probe（20:07-20:10）推翻研究假设拿到完整路径：RS=切换焦点到按钮区落「装备」→十字键→A 确认；直放成功实证（toast「已放入安全箱」、未经背包）。实现要点：(1) `vision/pad_transfer.py` 新模块——每次当场 OCR 按钮布局（**容器面板放入安全箱在装备下方、背包面板在右方**，盲按 down 在背包面板会落到丢弃，probe 已误丢过一件），方向由 OCR 相对位置算出；每步输入后焦点黄框核实（严格采样窗 half=(95,24)/band=5——**宽窗会把装备焦点纵向出血误判给邻位**，probe 帧像素级测量教训）；核不上绝不按 A，焦点可能丢在按钮区时按一次 RS 尝试切回网格。(2) 网格导航要求焦点严格按指令方向走一格，跳跃/不动都中止。(3) `store.py` 后台 ACTION_FILL 改走手柄导航（鼠标点击链路删除），SWAP/STACK/force_drag/前台仍拖拽；总超时 30→60s（手柄每件 3-6s）。(4) **Task A 结论：walker 的交互键本来就是手柄 A**——`tap_interact`→`controller.interact`→xbox 键表 A，「键盘 F 失效」是手动 probe 对闪烁时序问题的误判，无代码改动，已加链路回归锁。(5) 拾取与全部拾取手柄模式改长按 0.9s（`INTERACT_HOLD_SECONDS`，环实证 0.7s；键盘仍点按），`PICK_ALL_MAX_WAIT` 0.4→2.0s（旧上限会在按住期间提前放行）。(6) 局内背包开启：后台手柄=长按 View 0.8s（实证可用），替换「未核验不操作」的硬失败。**遗留**：背包面板内搬运（organize 的拖拽路径）仍是鼠标拖拽，手柄模式需同样的焦点化改造（下一步）；probe P-c（全部拾取实测）/P-f（长按整理语义）未测；背包焦点跨区（背包格↔安全箱格 dpad 直达）已实证可用。
- **2026-11-27 probe 6 零携带入场卡死根因：手柄确认只按一次、被吃键后永远等待**。事故帧 `BagelEnter_1795783798131.png`：弹窗「未穿戴队伍装备（異体刃、抗蚀器），是否直接出战？」OCR 三门（取消/确认/选择）齐全、焦点始终在「确认」（focus_mask 0.71，取消 0.0）——**识别门每一帧都愿意按 A，confirm_focused_dialog 本身没有缺陷**。根因在 enter.py 状态机：第一次确认成功后 `pad_regular or` 把手柄分支短路成永远「等待入场确认切换」，而唯一一次按 A 落在弹窗弹出动画的输入死窗里没生效，15 秒超时整局失败。probe 1-5 能入场是因为那次按 A 没被吃（或根本没遇到这个弹窗），不是逻辑正确。修复：删掉 `pad_regular or` 短路，手柄与键盘一致——3 秒后补确认一次（`confirm_focused_dialog` 自身核验焦点在「确认」才按 A，补按不会落到「取消」）。回归：`test_zero_carry_dialog_passes_confirm_gates_through_the_real_ocr`（真 OCR + 事故帧）、`test_pad_entry_reconfirms_after_the_first_press_is_eaten`（状态机时序）。
- **2026-11-27 probe 7 直放端到端验证成功 + 四个后续修复**。核心里程碑：RS+dpad+A 直放入箱端到端闭环——B 战术棱镜入安全箱并随退出保留到结算（决定性证据 `BagelDeposit_1795785167326.png`，correct item 无丢弃）。四个暴露问题的处置：(1) **关面板超时（阻断性）已修**：`close_search.py`/`exit.py` 的鼠标点击「搜查返回」在手柄 UI 全程无效，手柄模式改按 pad B（`press_back` 已有双模分支，手动 probe 实证 B 能关面板），回归 `test_close_search_presses_pad_b_in_pad_mode_and_clicks_in_keyboard_mode`。(2) **对换入箱已修（推断路径）**：安全箱满时的对换仍走拖拽所以全灭；手柄面板没有指定目标格的手段，同一枚「放入安全箱」就是对换的唯一入口，游戏自行决定置换哪一格——是否会换、换成哪格无实机证据，由画面核对裁决，换不进与拖拽一样跳过该格，不会更糟。回归 `test_store_pad_transfer_dispatch`。(3) **全部拾取实为误报**：日志写「点按 F」是残留文案，c16664c7 后实际走 `_pickup_press_seconds()` 手柄模式 0.9 秒长按 A；probe 时序（04.563 按下、05.47 清空）与 0.9s 按住一致。但物品并未真进背包（终帧背包 0/15）——**长按 A 是否真触发手柄 UI 的全部拾取仍待 P-c probe**（可能 A 在网格焦点下是「选择」而非拾取）；已修日志文案按模式如实输出。(4) **入库核验未修、需 probe 证据**：`deposit.py` 的「后台长按入库尚未核验有物转移，停止并保留仓库」是刻意硬停——手柄模式仓库入库的按键/焦点路径零证据（键盘是点击「放入仓库」按钮）。安全行为保留。**下次 probe 需拍**：结算仓库页底部的键帽与按钮布局（长按入库是否有键帽/焦点导航路径）、入库焦点核验帧。
- **2026-11-27 probe 8 阻塞链破解：结算仓库手柄入库 + 背包整理内部焦点化**。probe 8 卡死根因：run7 直放的战术棱镜残留安全箱（1/1），零携带要求全容器空，而备战页安全箱只读无入库入口、`clear_loadout` 的备战仓库转存全程鼠标——每次成功跑刀后下局必卡。(1) **结算入库已实现**：probe 7 结算帧决定性证据——左下「长按入库」带 **A 键帽 + ▲ 长按标记**，手柄入库=长按 A（0.9s，环时长推断）；`warehouse_visible` 已 OCR 核验按钮在场才按，重按路径同样手柄化，清空/仓库读数核验逻辑不变（真 OCR 回归 `test_settlement_warehouse_deposit_frame_passes_gates_through_the_real_ocr`：真帧读出「长按入库」与容量 27/70）。入库生效后安全箱在每次结算即清空，备战页阻塞链从根源消除；`clear_loadout` 的备战仓库转存仍为硬失败（正常流程不再触发，残留场景需先跑一次结算）。(2) **背包整理内部焦点化**：`_drag` 手柄模式走 `pad_store_to_safe`（背包面板方向由 OCR 决定——放入安全箱在装备**右边**，与容器面板不同）；手柄面板无指定目标格手段，游戏自行决定落格叠放，三种 choice 在手柄下是同一动作，画面核对裁决。**约束**：网格滚动未覆盖——焦点下移触发滚动后格心失效，焦点核验会中止，只有当前可见排的物品能走通；叠放变对换的反向拖拽在手柄模式不补发（拖拽本来就不生效，物品仍在安全箱内无资产风险）。回归：`test_pad_deposit_long_presses_a_when_safe_box_has_items`、`test_pad_deposit_represses_when_items_remain`、`test_organize_pad_transfer_uses_focus_navigation`。
- **常规雅努斯的出生点观察**：本账号 17/17 都在改建工程区（11:46 一局 + 19:27–19:45 十六局）。**这是观察，不是规则**；如果它成立，录像店／白鸽工地站那两条「非高危」路线在常规永远走不到。
- **备战仓库转存**已接入 16∶9 手柄流程。实机确认从代理人经第三格武备、道具和容器总览进入左侧背包。长按打开仓库、仓库页脚、非空转存和返回路径只有模拟验证。详情见[备战仓库入口记录](bagel-evidence/replay-2026-12-14.md#12-月-15-日备战背包与仓库入口)。
- **武备、装备列的焦点移动**有第一、第三格武备、第一格装备、三格道具的实帧，完整十格逐一卸装仅模拟通过。
- **手柄背包整理仅覆盖完整可见的排**。支持填空与叠放，满格跳过对换，焦点移动导致左栏滚动时停止本次搬运。已回放手柄 15 格背包的开关和键鼠 35、50 格背包的可见排定位。25 格仅有备战与仓库的容量读数。大背包跨屏整理和连续转存仍待实测，详见[搜查结果格和背包回放](bagel-evidence/replay-2026-12-14.md#局内背包整理)。
- **回放测试喂的是录制好的整帧 OCR 行**（`tests/test_bagel_entry_navigation.py::_rows`），不经过线上「先裁 rect 再 OCR」的路径；单个键帽字形（A/Y）在那条路径里读不出（`c7b0cdf` 实测 0/52）。所以回放全绿**不能**证明某个字形门：门的判定要么接真实 OCR 后端（同文件 `test_pad_pause_exit_reads_the_exit_row_through_the_real_ocr`、今晚新增的 `test_pad_exit_confirm_presses_a_on_a_native_16_9_client_through_the_real_ocr`），要么改用同行文字（`退出`、`继续`）。
- **静态画面 15 秒不动会被判冻结**，截图通道拒绝发布，任务报「无法取得可用的游戏画面」并停止（18:54 在选图页遇到）。
- **`extract` / `combat` 已注册，尚未完成整局验收**。缺少预设额外确认与耐久提示、手柄撤离提示与长按、本账号的 `VICTORY` 结算页、控制器 HUD 的战斗帧。
- **连续无路线出生点会触发安全停止**：达到 4 局后在退出并返回入口后终止；原先无上限重开的风险已关闭。
- `tests/test_option_controls.py::test_bagel_panel_selects_recording_and_saved_route` 曾在全量套件里偶发 Qt 退出访问冲突（单独运行不复现）；2026-11-25 20:09 的全量套件通过，未复现。
- Python LSP 在此盘对 `.py` 报「No language server」，不代表没有引用。

## 下一步

0. **红色品质收集剩余验收**：已实机命中并带出未拥有 `骸影·太初梦魇`、跳过 S/A 非 Z 品、入仓并更新 `red_collection_state.json`；资料库修正为 87 可收集（账号 12/87）。仍需在账号真实补齐其余 75 件后观察「红色品质物品已全部收集」自动停止（离线 87/87 用例已通过），以及多个红品同时出现时的优先级排序；扫描按 3.4 图鉴布局硬编码 127/19 格，新赛季须同步资料库与总格数。
0b. **最低收益达标退出（2026-12-17 已完成）**：四局高危零携带均以安全箱核实收益 ≥1000 正常退出（33.0K/12.0K/170.0K/36.5K）；无法证实达标时阻止退出已在第 3 节常规局实测。见报告第 3、7 节。
前置条件写在每条的括号里。

1. **扩大跑刀路线实机覆盖**。`改建工程区-默认` 已在常规零携带下完整走通 1 局。其余雅努斯路线与城郊的四条短线仍需分别命中对应出生点并完整走完。开跑前按「操作要点」第 1 条做整套配置改动（三份文件 + 备份 + 验证生效），跑完按同一条还原并做 md5 核对。**连续 4 局未命中路线会安全停止**。
2. **拿到路线后按顺序观测**（前置：第 1 条成功）——`导航移动`/转向/到点 → `容器提示` → 打开（点按/长按）→ 搜查面板 → `全部拾取` → 安全箱放入 → 电子/机械保险箱 → 整理背包 → 有物入仓。每一步存帧 + 记日志时间戳；失败就按「已送达≠已生效」的原则留现场。
3. **`extract`** 需要名称唯一的有效预设与以撤离点收尾的路线。12 月 17 日已实测 `0`、`1` 触发「缺少以下道具」守卫停止；在空槽逐槽装备廉价自有物品并保存产生预设 `3`（14000），修复四卡横移与数量 1 OCR 后覆盖不可用预设 2 为同一套；启动能逐格 `0→1→2`、按 A 应用、核对十格与容器并进入城郊常规。仍缺目标出生点的撤离路线：已覆盖风蚀公路低/高、巴哈姆特仓库北（概率 3/6），`野人镇_东/西` 与 `巴哈姆特仓库_东` 未覆盖。两次在无路线存活局手动退出分别丢失 9 格（约 134K）和新预案 10 格（成本 14000），因此未完成完整撤离前不要自动退出带预设局，也不要把未命中路线局计入成功；当前预设 2/3 又因 10 格丢失缺件。仍需实测锚点长按、倒计时、VICTORY，以及补齐三条缺失出生点的撤离路线和找回遗失物；常规/困难预算按关闭线 300 秒加 120 秒余量，实际关闭时间待核实。
4. **`combat`**（前置：困难解锁 + 用户同意消耗耐久）。需要一段真实帧率的控制器 HUD 战斗录像，验证 `BagelCombatGuard` 的开启与清场判据；1 fps 回放分不出优劣（见 S7 表）。
5. **V6 录制**（前置：**用户切前台手动打点**——ok-zzz 移植侧的 pynput `keyboard.Listener` 全局热键监听仅在游戏窗口前台时打点，`route_recorder.py::on_press` 用 `is_foreground(hwnd)` 门控，后台手柄模式下不录；游戏本身不提供这些热键）。默认热键：`1`途径点/`2`电子保险箱/`3`机械保险箱/`4`普通箱子/`5`门/`6`电梯/`7`房卡门/`8`撤离点、退格删上一点、`F8`保存并结束（1 秒待保存防抖）；2026-11-28 起全部按键可按账号在设置里改（见下「录制悬浮窗与自定义按键」）。验收口径：录一条**三点**路线，核对写盘 `version: 3`（`ROUTE_VERSION`，v3 增加撤离点；`route_store._write_route` 临时文件写入后读回核对点数一致才替换）、`load_catalog()` 能读到、设置里可选、退出入仓不计失败。**23 个样例文件共 284 点，仓库北和风蚀公路低、高的试验线有 `extract`**。按 `kind` 计有 248 个 `beacon`、9 个 `mechanical_safe`、12 个 `electronic_safe`、7 个 `box`、3 个 `keycard_door`、3 个 `extract`，以及 `door`、`cardboard_box` 各 1 个。撤离与战斗模式均要求路线末点为撤离点。补录时要核实从出生点到锚点的连续路径，在出现交互提示的站位打撤离点（默认 `8`）。
6. **V3 `run` 验收**。当前账号已能选择高危。高危入场前需核实零携带，入场时还需核实手柄投资页的金额和操作方式。改建工程区 13 点路线已通过一局常规验收，原计划中的雅努斯 7 条样例高危验收仍待进行。


### 录制悬浮窗与自定义按键（2026-11-28，`46360f6`/`e5cedc4`/`08be8ac`）

- **悬浮窗**：录制开始时弹出，标题栏拖动移位、边缘 6px 热区拉伸改大小，松手时位置尺寸写进 `config/<账号>/one_dragon/bagel.yml` 的 `record_overlay`（x/y/w/h）；置顶但**不抢游戏焦点**（Tool + ShowWithoutActivating + NoFocus），`SetWindowDisplayAffinity` 排除出截图（盖住小地图也不污染定位），游戏失焦/最小化自动隐藏、回前台恢复。显示内容：状态行、命中层+坐标+fps、最近 8 个打点、按当前绑定生成的按键提示。Qt 不可用或创建失败时录制照常进行，只是没有面板。**实机未验证**：拖拽手感、是否真不抢焦、排除截图是否生效，需第一次实机录制时确认。
- **自定义按键**：贝果任务设置页的「录制按键绑定」（10 个文本框：8 类打点+撤销+保存），填 `1`/`q`/`f8`/`backspace`/`numpad_0` 这类按键名，失焦即校验并写入 `record_keys`；重复或无效键名红色提示且不保存。「录制悬浮窗」开关同页，控制是否弹窗。几何没有界面控件：拖面板自动记忆，复位需手删 yaml 里的 x/y/w/h。启动校验会拒绝手改坏的绑定（重复键中文报错）。
- 宿主在 `Globals` 启动时于 GUI 主线程预建（`prime_recorder_overlay_owner`）；录制节点跑在任务线程，经 Signal 编组创建/销毁面板，快照经 `RecorderOverlayBridge` 排队刷新。回归测试 `tests/test_bagel_recorder_settings.py`（11 条：默认键位不变、重复/无效拒绝、配置往返、自定义键端到端录制、悬浮窗快照桥、无界面降级）。

## 历史问题与现状

1. **常规出生点覆盖**。早期常规 17 局均为改建工程区，该路线已完成单局验收。若后续仍只命中同一出生点，其他出生点的实机覆盖仍需另行安排。
2. **16:9 菜单**已增加原生 1920×1080 选图、备战、预设和引导夹具，预设变更后的图标与数量可分别回放。已有四个物品槽的焦点实帧和 16∶10 单件卸装前后实帧，十格逐一卸装仅做过模拟。
3. **实测范围**以当前用户授权为准。本轮优先零消耗，未带高价值装备进局，未改程序默认难度。
4. **预设选择**按名称唯一匹配。`0`、`1`、`2` 都是预设名，金额和所在列仅用于核验。
5. **`config/01/one_dragon/bagel.yml` 与 `configs/App_Bagel.json` 的重复**要不要合并成一份？

## 方案摘要

完整方案的**仓库内副本**在 `docs/bagel-automation-plan.md`（2026-11-25 从 `D:/Temp/BAGEL_AUTOMATION_PLAN.md` 抄入，原文 16 KB）。要点：S0 拖拽时序 → S1/S2 移植注册 → S3 后台手柄适配 → S4 十二个实机探针 → S5 `run` 验收（高危、3 局、7 条样例各 ≥3 局）→ S6 `extract`（常规 10 局 ≥8 次撤离、余量不足时暂停退出）→ S7 `combat`（困难、守卫路线打完续走、全灭回入口）→ S8 录制。
