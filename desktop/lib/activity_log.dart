part of 'main.dart';

// Only the activity table is condensed. The original messages remain available
// in the file viewer and exports. Keep the presentation state across polls.
class ActivityLog {
  String task = '';
  String step = '';
  String _outcome = '';
  String _summary = '';
  String _capture = '';
  String _lastStep = '';
  String _active = '';
  String _lastResult = '';
  final assistants = <String, String>{};
  bool _captureTimeout = false;

  static final _prefix = RegExp(r'^(?:OneDragonDailyTask:|一条龙(?: · |:))');
  static final _begin = RegExp(r'^一条龙开始执行 (.+)（账号 (\d+)）$');
  static final _end = RegExp(r'^一条龙应用结束 (.+?)：(成功|失败)；(.*)$');
  static final _plan = RegExp(r'^账号 (\d+) 一条龙执行顺序：(.*)$');
  static final _totals = RegExp(
    r'执行 (\d+) 项，成功 (\d+) 项，(?:已完成)?跳过 (\d+) 项，失败 (\d+) 项(?:；(.*))?$',
  );
  static final _round = RegExp(r'^指令\[ (.*?) \] 节点 (.*?) 返回状态 (.*)$');
  static final _retry = RegExp(r'（重试 (\d+)/(\d+)）$');
  static final _charge = RegExp(r'^剩余电量 (\d+) 储蓄电量 (\d+) 以太电池 (\d+)');
  static final _size = RegExp(r'capturing frame \((\d+), (\d+)\)');
  static final _result = RegExp(r'^指令\[ (.*?) \] 执行(成功|失败) 返回状态 (.*)$');
  static final _assistant = RegExp(r'^(.+?) · 助手状态 · (.+)$');
  static final _single = RegExp(
    r'^(?:App_\w+:)?([^：·]+?)(?:：| · 执行结果 · )(已完成|已停止|未能启动)(?:：(.*))?$',
  );
  static final _mirror = RegExp(
    r'^序列任务 · (?:当前账号|当前应用|任务交互方式|进度|账号 \d+ .+?) · ',
  );

  void changeTask(String id) {
    if (_active == id) return;
    _active = id;
    if (id.isNotEmpty) _lastResult = _summary = '';
    _next('');
  }

  String caption(String name, {required bool paused}) {
    final parts = [
      if (paused) '已暂停',
      name,
      if (task.isNotEmpty && task != name) task,
    ];
    if (step.isNotEmpty && step != parts.last) parts.add(step);
    return parts.join(' · ');
  }

  void _next(String name) {
    task = name;
    step = _outcome = _lastStep = '';
  }

  List<Data> format(List<Data> batch, {bool connected = true}) {
    if (!connected) _capture = '';
    final output = <Data>[];
    for (final row in batch) {
      // Without a game window the engine creates a temporary BitBlt backend.
      if (!connected &&
          (row['level'] as int) < 30 &&
          (row['text'] as String).startsWith('截图方式 · ')) {
        continue;
      }
      final item = _format(row);
      if (item != null) output.add(item);
    }
    return output;
  }

  Data? _format(Data row) {
    var raw = row['text'] as String;
    if (raw.startsWith('一条龙日常 · ')) {
      raw = raw.replaceFirst('一条龙日常', '序列任务');
      row = {...row, 'text': raw};
    }
    final level = row['level'] as int;
    Data event(String text, {String? tag, int? severity, String? en}) => {
      ...row,
      'text': text,
      if (tag != null) 'tag': tag,
      if (severity != null) 'level': severity,
      if (en != null) 'translation': en,
    };

    final assistant = _assistant.firstMatch(raw);
    if (assistant != null) {
      final name = assistant[1]!;
      final state = assistant[2]!;
      assistants[name] = state;
      return {...event('$name · $state'), 'assistant': true};
    }
    if (raw.endsWith(' · 已结束')) {
      final name = raw.split(' · ').first;
      assistants.remove(name);
      if (_lastResult.startsWith('$name · ')) return null;
    }
    final single = _single.firstMatch(raw);
    if (single != null && level < 30) {
      final name = single[1]!.trim();
      final state = single[2]!;
      final detail = _brief(single[3] ?? '');
      final key = '$name · $state · $detail';
      if (_lastResult == key) return null;
      _lastResult = key;
      final tag = switch (state) {
        '未能启动' => '错误',
        '已停止' => '结束',
        _ when detail.contains('本次未刷本') => '跳过',
        _ => '完成',
      };
      return event(
        [
          name,
          if (state != '已完成') state,
          if (detail.isNotEmpty) detail,
        ].join(' · '),
        tag: tag,
        severity: tag == '错误' ? 40 : level,
      );
    }
    final message = raw.replaceFirst(_prefix, '').trim();
    final plan = _plan.firstMatch(message);
    if (plan != null) {
      _summary = '';
      final account = plan[1]!;
      _next('');
      final count = plan[2]!.isEmpty ? 0 : plan[2]!.split(' → ').length;
      return event(
        '账号 $account · 序列任务 · 共 $count 项',
        en: 'Account $account · Task sequence · $count tasks',
        tag: '开始',
      );
    }

    // One result can arrive as a node, a notification and a task info update.
    // Display one settlement, without claiming that every check earned a reward.
    final totals = _totals.firstMatch(message);
    if (totals != null &&
        (message.contains('一条龙') || message.contains('序列任务'))) {
      if (_summary == totals[0]) return null;
      _summary = totals[0]!;
      _next('');
      final skipped = int.parse(totals[3]!);
      final processed = int.parse(totals[1]!) + skipped;
      final failed = int.parse(totals[4]!);
      final notice = totals[5];
      final parts = [
        '序列任务',
        '已处理 $processed 项',
        if (skipped > 0) '跳过 $skipped 项',
        '失败 $failed 项',
        if (notice != null) _brief(notice),
      ];
      final english = [
        'Task sequence',
        '$processed processed',
        if (skipped > 0) '$skipped skipped',
        '$failed failed',
        if (notice != null) runtimeMessage(_brief(notice), english: true),
      ];
      return event(
        parts.join(' · '),
        en: english.join(' · '),
        tag: failed == 0 ? '结束' : '错误',
        severity: failed == 0 ? level : 40,
      );
    }

    final begin = _begin.firstMatch(message);
    if (begin != null) {
      _summary = '';
      final account = begin[2]!;
      _next(begin[1]!);
      return event('$task · 账号 $account', tag: '开始');
    }
    final end = _end.firstMatch(message);
    if (end != null) {
      final name = end[1]!;
      final failed = end[2] == '失败';
      final detail = failed ? end[3]! : _brief(end[3]!);
      final reason = !failed && name == task && detail.isEmpty
          ? _outcome
          : detail;
      _next('');
      final skipped = reason.contains('本次未刷本') || reason.contains('今日已完成，跳过');
      return event(
        reason.isEmpty ? name : '$name · $reason',
        tag: failed
            ? '错误'
            : skipped
            ? '跳过'
            : '完成',
        severity: failed ? 40 : level,
      );
    }
    if (message.startsWith('一条龙应用跳过 ')) {
      _next('');
      return event(message.substring('一条龙应用跳过 '.length), tag: '跳过');
    }
    if (message.startsWith('跳过已完成应用 ')) {
      _next('');
      return event(
        message.substring('跳过已完成应用 '.length) + ' · 今日已完成',
        tag: '跳过',
      );
    }

    if (raw.startsWith('start_controller:')) {
      final size = _size.firstMatch(raw);
      if (size != null) {
        _captureTimeout = false;
        return event('游戏已连接 · ${size[1]} × ${size[2]}', tag: '完成');
      }
      if (raw.contains('time out try_capture_a_frame') ||
          raw.contains('try_capture_a_frame returned None') ||
          raw.contains('waiting for game to start error Capture failed')) {
        if (_captureTimeout) return null;
        _captureTimeout = true;
        return event('获取游戏画面超时，正在重试', severity: 30);
      }
      if (raw.startsWith('start_controller:starting game ')) {
        _captureTimeout = false;
        return event('正在启动绝区零');
      }
    }
    if (raw.contains('PC version requires admin privileges')) {
      return event('启动失败 · 请以管理员身份重新打开助手', severity: 40);
    }
    // Preserve unexpected warnings and errors, including diagnostic codes.
    if (level >= 30 && !message.startsWith('指令[')) return row;
    if (level < 30 && message.contains('] 失败时画面文字：')) return null;
    if (raw.startsWith('已使用游戏路径：')) {
      return event(raw.replaceFirst('已使用游戏路径：', '游戏路径 · '));
    }
    if (message.startsWith('截图方式 · ')) {
      if (_capture == message) return null;
      _capture = message;
      return row;
    }
    final charge = _charge.firstMatch(message);
    if (charge != null) {
      return event(
        '当前电量 ${charge[1]} · 储蓄电量 ${charge[2]} · 以太电池 ${charge[3]}',
        en: 'Charge ${charge[1]} · Reserve ${charge[2]} · Batteries ${charge[3]}',
      );
    }
    final round = _round.firstMatch(message);
    if (round != null) {
      return _step(row, round[1]!, round[2]!.split(' -> ').last, round[3]!);
    }
    final result = _result.firstMatch(message);
    if (result != null) {
      final failed = result[2] == '失败';
      if (!failed &&
          level < 30 &&
          (task.isNotEmpty ||
              _active.startsWith('App_') ||
              _internal(result[1]!)))
        return null;
      final detail = failed ? result[3]! : _brief(result[3]!);
      if (task.isEmpty) step = '';
      return event(
        [result[1]!, if (detail.isNotEmpty) detail].join(' · '),
        tag: failed
            ? '错误'
            : level < 30
            ? '完成'
            : null,
        severity: failed && level < 40 ? 40 : level,
      );
    }
    if (level >= 30) return row;
    if (_mirror.hasMatch(raw) || _quiet.any(message.startsWith)) return null;
    if (message.startsWith('已按游戏刷新日重置体力计划已运行次数 ')) {
      return event('体力刷本 · 每日刷新 · 已重置计划次数');
    }
    if (const ['启动游戏 · 游戏已连接', '已请求关闭游戏', '游戏窗口已关闭'].contains(message)) {
      return event(message, tag: '完成');
    }
    if (raw == '序列任务 · 运行中' &&
        _summary.isEmpty &&
        (task.isNotEmpty || _active == 'OneDragonDailyTask'))
      return null;
    if (raw == '序列任务 · 已结束' && _summary.isNotEmpty) return null;
    if (message.startsWith('任务交互方式：')) {
      return event('交互方式 · ' + message.substring('任务交互方式：'.length));
    }
    if (message.startsWith('一条龙已停止')) {
      _next('');
      return event('序列任务 · 已停止');
    }
    if (message.startsWith('一条龙账号 ') && message.contains('执行队列：')) return null;
    if (raw.endsWith('配置已应用') &&
        (raw.startsWith('App_') || raw.contains(' · Log · '))) {
      return null;
    }
    return row;
  }

  static const _quiet = [
    'DeviceManager:',
    'hwnd_window:',
    'gpu_driver_settings:',
    'start_controller:',
    'screenshot:',
    'capture:check available',
    'ok:pyappify',
    'ok:use_dml',
    'ok:SetProcessDpiAwareness',
    'ok:start runtime',
    'ok:headless translation',
    'waiting for started window',
    'started window stable',
    'TaskExecutor:',
    '输入:',
    '应用通知 ',
    '应用注册完成，',
    '已启用后台模式:',
    '开始运行应用 一条龙 ',
    '切换到实例 ',
    '应用运行结束 一条龙 ',
    '松开所有按键',
    '[小地图]',
    '每次执行重置计划次数',
  ];

  static bool _internal(String operation) =>
      const ['一条龙', '打开游戏', '打开并登录游戏', '进入游戏', '返回大世界'].contains(operation) ||
      operation.startsWith('传送 ') ||
      operation.startsWith('快捷手册 ');

  static String _brief(String detail) {
    if (const ['大世界-普通', '成功', '无需运行', 'None'].contains(detail)) return '';
    return detail
        .replaceFirst(
          '计划已全部完成（未开启每次执行重置、每日重置和循环），本次未刷本',
          '计划已完成，等待手动重置 · 本次未刷本',
        )
        .replaceFirst('今日计划已全部完成，等待每日重置，本次未刷本', '计划已完成，等待每日刷新 · 本次未刷本')
        .replaceFirstMapped(
          RegExp(r'(^|体力刷本：)[^；：]*：电量不足，本次未刷本；剩余电量 (\d+)'),
          (m) => '${m[1]}电量不足，本次未刷本 · 剩余电量 ${m[2]}',
        )
        .replaceFirst('本次未刷本；剩余电量', '本次未刷本 · 剩余电量');
  }

  static const _outcomes = {
    '今日已领取': '今日已领取',
    '正在营业': '正在营业',
    '不可贪杯确认': '今日已喝过咖啡',
    '无奖励可领取': '暂无可领取奖励',
    '活跃度已满': '活跃度已满',
    '已核验当前任务无可领取奖励': '任务奖励已领完',
    '已核验等级回馈页无可领取奖励': '等级回馈暂无可领取奖励',
    '已核验无可领取积分': '暂无可领取积分',
    '已核验当前可领取周纪奖励处理完毕': '周纪奖励已检查',
  };
  static const _steps = {
    '日常': '打开快捷手册',
    '识别营业状态': '检查营业状态',
    '等待经营画面加载': '查看经营状况',
    '等待咖啡店加载': '等待点单',
    '选择咖啡': '选择咖啡',
    '打开快捷手册': '打开快捷手册',
    '选择副本': '选择副本',
    '快捷手册-日常': '检查日常奖励',
    '点击成长任务': '检查成长任务',
    '点击等级回馈': '检查等级回馈',
    '丽都周纪': '检查周纪任务',
    '领取积分': '检查可领取积分',
    '领取奖励': '检查奖励',
  };

  Data? _step(Data row, String op, String node, String status) {
    final label = task.isEmpty ? op : task;
    final retry = _retry.firstMatch(status);
    final detail = status.replaceFirst(RegExp(r'（(?:等待|失败|重试 \d+/\d+)）$'), '');
    final outcome = _outcomes[detail];
    if (outcome != null && task.isNotEmpty && (row['level'] as int) < 30) {
      _outcome = switch ((_outcome, outcome)) {
        ('任务奖励已领完', '等级回馈暂无可领取奖励') => '暂无可领取奖励',
        _ => outcome,
      };
      return null;
    }
    if (op == '一条龙' && status.contains('游戏刚启动') && (row['level'] as int) < 30) {
      step = '等待游戏加载';
    } else if (status.endsWith('（失败）') ||
        status.contains('重试次数用尽') ||
        (row['level'] as int) >= 30) {
      return {
        ...row,
        'text': '$label · $node · $detail',
        if ((row['level'] as int) < 30) 'level': 30,
      };
    } else if (op == '进入游戏') {
      step = switch (detail) {
        '登录成功' => '登录成功',
        '加载中' => '正在加载场景',
        '登录游戏服务器中' => '正在登录',
        '大世界' => '已进入游戏',
        _ => '等待游戏加载',
      };
    } else if (op.startsWith('传送 ') && !op.startsWith('传送 快捷手册')) {
      step = switch (op.split(' ').last) {
        '柜台' => '前往录像店柜台',
        '咖啡店' => '前往六分街',
        final destination => '前往$destination',
      };
    } else if (op.startsWith('实战模拟室 ') && node == '选择副本') {
      step = '选择副本 · ${op.substring('实战模拟室 '.length)}';
    } else if (retry != null) {
      final n = int.parse(retry[1]!);
      step = _steps[node] ?? (op == '返回大世界' ? op : node);
      final transition =
          detail.startsWith('手柄') ||
          detail.startsWith('转向') ||
          detail.contains('等待真实') ||
          detail == '未到达大世界' ||
          detail == '未知画面，手柄返回';
      // The engine also uses retry rounds to wait for a normal scene change.
      if (n != int.parse(retry[2]!) && (transition || n > 1) && n % 5 != 0)
        return null;
      final reason = transition
          ? '等待画面切换'
          : detail.replaceAll('未找到 点单', '未找到点单按钮');
      return {
        ...row,
        'tag': '重试',
        'text': [
          label,
          if (step != label) step,
          if (reason.isNotEmpty && reason != step) reason,
          '${retry[1]} / ${retry[2]}',
        ].join(' · '),
      };
    } else if (_internal(op) || node == '检测游戏窗口') {
      return null;
    } else if (_steps.containsKey(node)) {
      step = _steps[node]!;
    } else if (status.endsWith('（等待）') && !detail.startsWith('手柄')) {
      step = node;
    } else if (task.isEmpty) {
      step = node;
    } else {
      return null;
    }
    final text = op == '进入游戏' || op == '一条龙' || label == step
        ? step
        : '$label · $step';
    if (text == _lastStep) return null;
    _lastStep = text;
    return {...row, 'text': text};
  }
}
