part of 'main.dart';

// Keep the original engine text in the log buffer. This also lets a language
// change re-render existing entries without losing diagnostic values.
class _DesktopScope extends InheritedWidget {
  final bool english;
  final ValueNotifier<double> paneWidth;
  const _DesktopScope(this.paneWidth, this.english, {required super.child});
  @override
  bool updateShouldNotify(_DesktopScope old) => old.english != english;
}

const _messages = <String, String>{
  '复制所选文字': 'Copy selected text',
  '仅复制内容': 'Copy messages only',
  '全选': 'Select all',
  '取消选择': 'Clear selection',
  '已选择': 'Selected',
  '已复制': 'Copied',
  '无法复制日志': 'Could not copy log entries',
  '运行日志': 'Activity log',
  '时间': 'Time',
  '等级': 'Level',
  '内容': 'Message',
  '信息': 'Info',
  '警告': 'Warning',
  '错误': 'Error',
  '严重': 'Critical',
  '运行中': 'Running',
  '正在启动': 'Starting',
  '已启动': 'Started',
  '已暂停': 'Paused',
  '已启用': 'Enabled',
  '已停止': 'Stopped',
  '已结束': 'Ended',
  '已完成': 'Completed',
  '排队中': 'Queued',
  '执行结果': 'Result',
  '当前账号': 'Account',
  '当前应用': 'Current task',
  '当前步骤': 'Step',
  '步骤状态': 'Step status',
  '失败画面': 'Failure screen',
  '进度': 'Progress',
  '一条龙日常': 'Daily routine',
  '一条龙': 'Daily routine',
  '常驻助手': 'Assistants',
  '体力刷本': 'Charge plan',
  '恶名狩猎': 'Notorious Hunt',
  '迷失之地': 'Lost Void',
  '枯萎之都': 'Withered Domain',
  '式舆防卫战': 'Shiyu Defense',
  '每日签到': 'Daily check-in',
  '咖啡店': 'Coffee shop',
  '锄大地': 'World patrol',
  '随便观': 'Suibian Temple',
  '邮件': 'Mail',
  '兑换码': 'Redemption codes',
  '录像店营业': 'Video store',
  '丽都城募': 'City Fund',
  '活跃度奖励': 'Engagement rewards',
  '情报板': 'Intel board',
  '贝果计划': 'Bagel',
  '自动战斗': 'Auto combat',
  '闪避助手': 'Dodge assist',
  '自动跳过对话': 'Skip dialogue',
  '真·拿命验收': 'Life on the Line',
  '驱动盘拆解': 'Dismantle discs',
  '应用注册完成': 'Applications registered',
  '已使用游戏路径': 'Game path',
  '一条龙已就绪': 'Daily routine ready',
  '初始化完成': 'Initialization complete',
  '截图方式': 'Capture method',
  '初始化失败': 'Initialization failed',
  '游戏正在启动': 'The game is starting',
  '游戏已启动': 'Game started',
  '配置已应用': 'Settings applied',
  '已重置今日状态': "Today’s local record was reset",
  '重置今日状态': "Reset today’s record",
  '已与任务引擎断开连接': 'Disconnected from the task engine',
  '请运行 ok-zzz.exe 打开应用': 'Open the app with ok-zzz.exe',
  '引擎已退出': 'The engine has exited',
  '界面设置格式错误': 'Invalid appearance settings',
  '界面选项无效': 'Invalid interface option',
  '请确认首次运行提示': 'Confirm the first-run prompt',
  '请先停止贝果计划，再打开路线设置': 'Stop Bagel before editing routes',
  '请先暂停运行': 'Pause execution first',
  '设备选项无效': 'Invalid device option',
  '后台游戏已经关闭': 'The background game has closed',
  '请在游戏连接成功且没有任务运行时使用 OCR':
      'Connect to the game and stop all tasks before using OCR',
  '请先停止任务和监控': 'Stop tasks and monitoring first',
  '未知更新操作': 'Unknown update action',
  '截图不可用，请检查游戏连接': 'Capture unavailable. Check the game connection',
  '截图失败': 'Capture failed',
  '暂无错误记录': 'No errors recorded',
  '未知操作': 'Unknown action',
  '请先停止任务再保存': 'Stop the task before saving',
  '未知设置项': 'Unknown setting',
  '该地图没有登记的出生点': 'No spawn points registered for this map',
  '请重新选择不可用的路线或关闭对应出生点': 'Choose an available route or disable its spawn point',
  '找不到当前账号的任务记录': 'No task record found for this account',
  '该任务不支持重置今日状态': 'This task does not support a daily reset',
  '无法读取界面设置，暂时使用系统设置':
      'Unable to read appearance settings. Using system defaults',
  '版本号无效': 'Invalid version',
  '下载文件大小不匹配': 'Download size mismatch',
  '更新包校验失败': 'Update verification failed',
  '更新包过大': 'Update archive is too large',
  '更新包路径无效': 'Unsafe path in update archive',
  '更新包版本或内容不匹配': 'Unexpected update version or content',
  '程序自检失败': 'Application self-test failed',
  '无法识别安装目录': 'Unrecognized installation folder',
  '无效的更新配置': 'Invalid update settings',
  '当前无法切换更新方式': 'Cannot change update settings right now',
  '该版本没有可用的独立安装包': 'No standalone package is available for this version',
  '更新尚未就绪': 'The update is not ready',
  '正在检查更新': 'Checking for updates',
  '更新失败，请检查网络和磁盘空间后重试':
      'Update failed. Check your connection and disk space and try again',
  '上次更新失败，已保留原版本': 'The last update failed. Your previous version was kept',
  '正在校验安装文件': 'Verifying installation files',
  '正在安装更新': 'Installing update',
  '可用版本': 'Available version',
  '暂无新版本': 'No updates available',
  '正在下载': 'Downloading',
  '已就绪，退出时安装': 'Ready to install on exit',
  '已就绪': 'Ready',
  '检查更新': 'Check for updates',
  '更新分支': 'Update branch',
  '正式版': 'Stable',
  '开发版': 'Development',
  '修复安装': 'Repair installation',
  '当前版本': 'Current version',
  '应用更新': 'App updates',
  '下载版本': 'Download version',
  '重启并安装': 'Restart and install',
  '未能启动': 'Could not start',
  '启动失败': 'Launch failed',
  '配置错误': 'Configuration error',
  '游戏未连接': 'Game disconnected',
  '未识别到文字': 'No text recognized',
  '检测游戏窗口': 'Check game window',
  '打开并进入游戏': 'Open and enter the game',
  '运行子应用': 'Run subtask',
  '未选择子应用': 'No subtask selected',
  '切换到下一个实例': 'Switch accounts',
  '执行应用': 'Run task',
  '全部完成': 'All tasks completed',
  '返回大世界': 'Return to the city',
  '领取奖励': 'Claim rewards',
  '全部领取': 'Claim all',
  '登录游戏': 'Log in',
  '领取': 'Claim',
  '返回状态': 'Status',
  '节点': 'Step',
  '等待': 'Waiting',
  '重试': 'Retry',
  '重试次数用尽': 'Retry limit reached',
  '人工结束': 'Stopped by user',
  '今日已完成，跳过': 'Already completed today. Skipped',
  '跳过已完成应用': 'Skipping completed task',
  '一条龙开始执行': 'Starting daily task',
  '一条龙运行结束': 'Daily routine finished',
  '一条龙运行失败': 'Daily routine failed',
  '一条龙已停止，尚未完成': 'Daily routine stopped before completion',
  '未启用任何日常应用': 'No daily tasks enabled',
  '未选择运行账号': 'No account selected',
  '未打开游戏窗口': 'Game window not open',
  '任务重试': 'Retrying task',
  '开始10秒战斗': 'Start 10-second combat',
  '输入阶段': 'Input phase',
  '实时战斗响应': 'Real-time combat response',
  '对话操作': 'Dialogue action',
  '录制视频分段': 'Recording segment',
  '进入战斗': 'Enter combat',
  '预警未采用': 'Warning ignored',
  '战斗助手暂停': 'Combat assistant paused',
  '敌人识别': 'Enemy detection',
  '连携技识别': 'Chain attack detection',
  '对话识别': 'Dialogue detection',
  '对话输入检查': 'Check dialogue input',
  '识别后端': 'Recognition backend',
  '战斗识别': 'Combat detection',
  '战斗启动': 'Combat started',
  '战斗停止': 'Combat stopped',
  '战斗操作': 'Combat action',
  '战斗输入拦截': 'Combat input blocked',
  '程序输入': 'App input',
  '窗口输入': 'Window input',
  '闪避识别': 'Dodge detection',
  '闪避响应': 'Dodge response',
  '敌人血条识别': 'Enemy HP detection',
  '敌人方向识别': 'Enemy direction detection',
  '窗口尺寸变化': 'Window size changed',
  '阶段超时': 'Phase timed out',
  '已拦截': 'Blocked',
  '等待攻击界面': 'Waiting for combat controls',
  '攻击界面可见': 'Combat controls visible',
  '等待对话': 'Waiting for dialogue',
  '等待敌人': 'Waiting for enemies',
  '支援弹刀': 'Defensive assist',
  '红光': 'Red flash',
  '黄光': 'Yellow flash',
  '声音': 'Sound',
  '闪避': 'Dodge',
  '任务': 'Task',
  '阶段': 'Phase',
  '依据': 'Source',
  '预警': 'Alert',
  '回退原因': 'Fallback reason',
  '原因': 'Reason',
  '响应': 'Response',
  '文件': 'File',
  '操作': 'Action',
  '桌面操作失败': 'Desktop action failed',
  '关闭后台游戏': 'Close background game',
  '确认退出当前后台运行的绝区零？': 'Close Zenless Zone Zero running in the background?',
  '重新下载当前版本并保留用户配置？':
      'Download the current version again and keep your settings?',
  '安装更新': 'Install update',
  '关闭助手并安装，完成后自动重启？':
      'Close the assistant, install the update and restart automatically?',
  '任务阶段': 'Task phase',
  '执行状态': 'Execution status',
  '配置未能应用，任务已停止': 'Could not apply settings. Task stopped',
  '超时': 'Timed out',
  '跳过': 'Skipped',
  '成功': 'Success',
  '失败': 'Failed',
  '执行': 'Run',
  '更新配置读取失败，已关闭自动检查':
      'Could not load update settings. Automatic checks are off',
  '上次更新失败': 'The last update failed',
  '缺少 Flutter 界面，请先运行 tools/build_desktop.ps1':
      'Flutter UI missing. Run tools/build_desktop.ps1 first',
  '执行成功': 'Task succeeded',
  '执行失败': 'Task failed',
  '一条龙执行顺序': 'Daily task order',
  '一条龙未启动': 'Daily routine did not start',
  '请先勾选要执行的日常应用': 'Select at least one daily task',
  '运行失败': 'Run failed',
  '已跳过': 'Skipped',
  '任务已停止': 'Task stopped',
  '任务已完成': 'Task finished',
  '任务启动失败': 'Could not start task',
  '找不到游戏窗口': 'Game window not found',
  '游戏窗口': 'Game window',
  '游戏路径': 'Game path',
  '游戏未启动': 'Game is not running',
  '未找到': 'Not found',
  '等待游戏加载': 'Waiting for the game to load',
  '打开菜单': 'Open menu',
  '返回菜单': 'Return to menu',
  '进入游戏': 'Enter game',
  '进入主界面': 'Open main screen',
  '返回主界面': 'Return to main screen',
  '检查游戏窗口': 'Check game window',
  '识别失败': 'Recognition failed',
  '无可领取奖励': 'No rewards available',
  '已领取': 'Claimed',
  '收件箱': 'Inbox',
  '每日登录': 'Daily login',
  '已签到': 'Already checked in',
  '签到失败': 'Check-in failed',
  '签到成功': 'Checked in',
  '签到': 'Check in',
  '丽都周纪 (领奖励)': 'Ridu Weekly rewards',
  '执行顺序': 'Run order',
  '保存失败': 'Save failed',
  '网络错误': 'Network error',
  '请求失败': 'Request failed',
  '操作失败': 'Operation failed',
  '更新失败': 'Update failed',
  '应用更新失败': 'App update failed',
  '自动更新启动失败': 'Could not start automatic update',
  '无法保存': 'Unable to save',
  '请检查': 'Please check',
  '的格式错误': 'has an invalid format',
  '的选项无效': 'has an invalid selection',
  '输入': 'Input',
  '账号': 'Account',
  '权限不足': 'Access denied',
  '文件不存在': 'File not found',
  '连接超时': 'Connection timed out',
  '连接失败': 'Connection failed',
  '未知错误': 'Unknown error',
  '路径': 'Path',
};

final _messageKeys = RegExp(
  (_messages.keys.toList()..sort((a, b) => b.length.compareTo(a.length)))
      .map(RegExp.escape)
      .join('|'),
);
final _reverseMessages = {
  for (final entry in _messages.entries) entry.value: entry.key,
};
final _registration = RegExp(r'应用注册完成，共 (\d+) 个');
final _ordinal = RegExp(r'（第 (\d+)/(\d+) [项个]）');

final _duration = RegExp(r'（(\d+) 分 (\d+) 秒）');
final _summary = RegExp(r'(执行|失败|成功|跳过) (\d+) 项');
final _diagnostics = RegExp(
  _diagnosticLabels.keys.map(RegExp.escape).join('|'),
  caseSensitive: false,
);
const _diagnosticLabels = {
  'the system cannot find the path specified': '系统找不到指定的路径',
  'the specified module could not be found': '找不到指定的模块',
  'network is unreachable': '网络不可达',
  'failed to establish a new connection': '无法建立连接',
  'connection reset by peer': '远端已断开连接',
  'connection aborted': '连接已中止',
  'certificate verify failed': '证书验证失败',
  'permission denied': '权限不足',
  'access is denied': '访问被拒绝',
  'no such file or directory': '文件或目录不存在',
  'the system cannot find the file specified': '系统找不到指定的文件',
  'connection refused': '连接被拒绝',
  'connection timed out': '连接超时',
  'read timed out': '读取超时',
  'no space left on device': '磁盘空间不足',
  'the process cannot access the file because it is being used by another process':
      '文件正被其他进程占用',
};

String runtimeMessage(String text, {required bool english}) {
  if (!english && _reverseMessages.containsKey(text))
    return _reverseMessages[text]!;
  if (english && _messages.containsKey(text)) return _messages[text]!;
  // Preserve paths, URLs and exception details as emitted by the engine.
  final path = text.indexOf(RegExp(r'(?:[A-Za-z]:[\\/]|https?://)'));
  final source = path < 0 ? text : text.substring(0, path);
  final suffix = path < 0 ? '' : text.substring(path);
  if (!english) {
    return source.replaceAllMapped(
          _diagnostics,
          (m) => _diagnosticLabels[m[0]!.toLowerCase()]!,
        ) +
        suffix;
  }
  return source
          .replaceAllMapped(_duration, (m) => ' (${m[1]}m ${m[2]}s)')
          .replaceAllMapped(_summary, (m) => '${_messages[m[1]]} ${m[2]}')
          .replaceAll(' 节点 ', ' · Step · ')
          .replaceAll(' 返回状态 ', ' · Status · ')
          .replaceAllMapped(
            _registration,
            (m) => 'Registered ${m[1]} applications',
          )
          .replaceAllMapped(_ordinal, (m) => ' (${m[1]}/${m[2]})')
          .replaceAllMapped(_messageKeys, (m) => _messages[m[0]]!)
          .replaceAll('（', ' (')
          .replaceAll('）', ')')
          .replaceAll('，', ', ')
          .replaceAll('：', ': ') +
      suffix;
}

bool _english(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<_DesktopScope>()?.english ??
    false;
String _msg(BuildContext context, String text) =>
    runtimeMessage(text, english: _english(context));
Widget _errorLabel(BuildContext context, String text) => Tooltip(
  message: runtimeMessage(text, english: !_english(context)),
  child: Text(_msg(context, text)),
);
