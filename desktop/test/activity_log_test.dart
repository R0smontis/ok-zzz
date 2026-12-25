import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/main.dart';
import 'package:ok_zzz/channel.dart';

Data record(String message, {int level = 20}) => {
  'time': '11:20:01',
  'level': level,
  'text': message,
};

void main() {
  test(
    'Disconnected capture fallback and autosave echoes stay out of the log',
    () {
      final log = ActivityLog();
      final fallback = record('截图方式 · BitBlt_RenderFull');
      final warning = record('未收到游戏画面', level: 30);
      expect(
        log.format([
          fallback,
          record('录像店营业 · Log · 录像店营业：配置已应用'),
          warning,
        ], connected: false),
        [warning],
      );
      expect(log.format([fallback, fallback]), [fallback]);
      log.format([], connected: false);
      expect(log.format([fallback]), [fallback]);
    },
  );

  test('Plan summaries reflect the reset menu and localize both schedules', () {
    final entries = ActivityLog().format([
      record('OneDragonDailyTask:启动游戏 · 游戏已连接'),
      record('一条龙 · 已按游戏刷新日重置体力计划已运行次数 20261222'),
      record('一条龙 · 一条龙应用结束 体力刷本：成功；今日计划已全部完成，等待每日重置，本次未刷本；剩余电量 50'),
      record(
        'App_ChargePlan:体力刷本：已完成：计划已全部完成（未开启每次执行重置、每日重置和循环），本次未刷本；剩余电量 25',
      ),
      record('OneDragonDailyTask:已请求关闭游戏'),
    ]);
    expect(entries.first['text'], '启动游戏 · 游戏已连接');
    expect(entries[1]['text'], '体力刷本 · 每日刷新 · 已重置计划次数');
    expect(entries[2]['text'], '体力刷本 · 计划已完成，等待每日刷新 · 本次未刷本 · 剩余电量 50');
    expect(entries[3]['text'], '体力刷本 · 计划已完成，等待手动重置 · 本次未刷本 · 剩余电量 25');
    expect(entries[2]['tag'], '跳过');
    expect(entries[3]['tag'], '跳过');
    expect(entries.last['text'], '已请求关闭游戏');
    for (final entry in entries) {
      expect(
        runtimeMessage(entry['text'], english: true),
        isNot(matches(RegExp('[一-鿿]'))),
      );
    }
  });

  test(
    'Routine keeps useful results across polls and emits one honest summary',
    () {
      final log = ActivityLog()..changeTask('OneDragonDailyTask');
      final start = log.format([
        record('OneDragonDailyTask:账号 01 一条龙执行顺序：每日签到 → 体力刷本'),
        record('一条龙 · 一条龙开始执行 每日签到（账号 01）'),
        record('一条龙 · 指令[ 吼吼饼铺 ] 节点 移动交互 -> 领取奖励 返回状态 今日已领取'),
        record('序列任务 · 当前应用 · 每日签到（第 1/2 项）'),
      ]);
      expect(start, hasLength(2));
      expect(log.task, '每日签到');
      final next = log.format([
        record('一条龙 · 一条龙应用结束 每日签到：成功；大世界-普通'),
        record('序列任务 · 账号 01 每日签到 · 成功（0 分 2 秒）'),
        record('一条龙 · 指令[ 一条龙 ] 节点 执行应用 返回状态 next'),
        record('一条龙 · 一条龙开始执行 体力刷本（账号 01）'),
        record('一条龙 · 指令[ 实战模拟室 升温测试 ] 节点 等待入口加载 -> 选择副本 返回状态 选择成功'),
      ]);
      expect(next.first['text'], '每日签到 · 今日已领取');
      expect(next, hasLength(3));
      expect(
        log.caption('序列任务', paused: true),
        '已暂停 · 序列任务 · 体力刷本 · 选择副本 · 升温测试',
      );
      const reason = '实战模拟室 代理人技能：电量不足，本次未刷本；剩余电量 56';
      const summary = '执行 2 项，成功 2 项，已完成跳过 0 项，失败 0 项；账号 01 体力刷本：$reason';
      final result = log.format([
        record('一条龙 · 一条龙应用结束 体力刷本：成功；$reason'),
        record('一条龙 · 指令[ 一条龙 ] 节点 切换到下一个实例 -> 一条龙结束 返回状态 $summary'),
        record('一条龙 · 指令[ 一条龙 ] 执行成功 返回状态 $summary'),
      ]);
      expect(result, hasLength(2));
      expect(result.first['tag'], '跳过');
      expect(result.last['text'], contains('已处理 2 项'));
      expect(result.last['text'], contains('电量不足，本次未刷本'));
      expect(result.last['translation'], contains('2 processed'));
      expect(result.last['translation'], isNot(matches(RegExp('[一-鿿]'))));
      log.changeTask('');
      expect(
        log.format([
          record('OneDragonDailyTask:一条龙运行结束：$summary'),
          record('序列任务 · 执行结果 · $summary'),
          record('序列任务 · 已结束'),
        ]),
        isEmpty,
      );
      expect(log.task, isEmpty);
      log.changeTask('OneDragonDailyTask');
      expect(log.format([record('一条龙运行结束：$summary')]), hasLength(1));
    },
  );

  test(
    'Normal transitions stay quiet while retries and real failures retain context',
    () {
      final log = ActivityLog();
      final diagnostic = record(
        'DeviceManager:0x8040 capture unavailable',
        level: 40,
      );
      final entries = log.format([
        record('DeviceManager:refresh'),
        record('输入:手柄 A'),
        record('一条龙 · 指令[ 邮件 ] 失败时画面文字：raw OCR'),
        record('一条龙 · 指令[ 返回大世界 ] 节点 画面识别 返回状态 未知画面，手柄返回（重试 1/60）'),
        record('一条龙 · 指令[ 返回大世界 ] 节点 画面识别 返回状态 未知画面，手柄返回（重试 5/60）'),
        record('一条龙 · 指令[ 邮件 ] 节点 打开菜单 -> 领取奖励 返回状态 图标不可用（重试次数用尽）'),
        record('一条龙 · 一条龙应用结束 邮件：失败；无法读取收件箱'),
        diagnostic,
      ]);
      expect(entries, hasLength(4));
      expect(entries.first['text'], contains('5 / 60'));
      expect(entries[1]['level'], 30);
      expect(entries[1]['text'], contains('图标不可用'));
      expect(entries[2]['level'], 40);
      expect(entries[2]['text'], '邮件 · 无法读取收件箱');
      expect(entries.last, diagnostic);
    },
  );

  test(
    'Individual task and assistant feedback stays concise and localized',
    () {
      final log = ActivityLog()..changeTask('App_ChargePlan');
      final entries = log.format([
        record('App_ChargePlan:体力刷本：配置已应用'),
        record('App_ChargePlan:体力刷本：已完成：电量不足，本次未刷本'),
        record('体力刷本：已完成：电量不足，本次未刷本'),
        record('体力刷本 · 执行结果 · 已完成：电量不足，本次未刷本'),
        record('体力刷本 · 已结束'),
        record('自动战斗 · 助手状态 · 等待敌人'),
      ]);
      expect(entries, hasLength(2));
      expect(entries.first['tag'], '跳过');
      expect(entries.last['text'], '自动战斗 · 等待敌人');
      expect(
        runtimeMessage(entries.last['text'], english: true),
        isNot(matches(RegExp('[一-鿿]'))),
      );
      expect(log.assistants['自动战斗'], '等待敌人');
      log.format([record('自动战斗 · 已结束')]);
      expect(log.assistants, isEmpty);
    },
  );
}
