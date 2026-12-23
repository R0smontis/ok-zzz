import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:fluent_ui/fluent_ui.dart';
import 'package:ok_zzz/main.dart';
import 'package:ok_zzz/channel.dart';

const full = bool.fromEnvironment('LIVE_FIXTURE');
const daily = 'OneDragonDailyTask';

Data fixture() {
  if (full)
    return jsonDecode(
      File('../.pytest_cache/desktop-test/state.json').readAsStringSync(),
    );
  return {
    'appearance': <String, dynamic>{'language': 'zh_CN', 'theme': 'Auto'},
    'daily': <String, dynamic>{},
    'settings': <Data>[],
    'tasks': <Data>[
      {
        'name': '一条龙日常',
        'id': daily,
        'app': '',
        'debug': false,
        'trigger': false,
        'fields': <Data>[
          {
            'key': '启用应用',
            'value': ['邮件'],
            'choices': <Data>[
              {'value': '邮件'},
              {'value': '咖啡店'},
            ],
          },
          {
            'key': '执行顺序',
            'value': ['邮件', '咖啡店'],
          },
        ],
      },
      {
        'id': 'App_ChargePlan',
        'app': 'charge_plan',
        'debug': false,
        'trigger': false,
        'name': '体力刷本',
        'fields': <Data>[],
      },
      {
        'id': 'AutoCombatTask',
        'app': '',
        'debug': false,
        'trigger': true,
        'name': '自动战斗',
        'fields': <Data>[],
      },
    ],
    'status': <String, dynamic>{
      'states': {},
      'devices': <Data>[],
      'messages': <Data>[],
      'paused': true,
      'interaction': 'BackgroundGamepad',
      'capture': 'WGC',
    },
  };
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  testWidgets(
    'Title bar, three side-by-side selectors and right pane dialog follow window size',
    (tester) async {
      tester.view.physicalSize = const Size(1200, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = fixture();
      state['dailyReset'] = <String, dynamic>{'邮件': 'email'};
      final events = <String>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      const channel = MethodChannel('ok_zzz/window');
      messenger.setMockMethodCallHandler(channel, (call) async {
        events.add(call.method);
        if (call.method == 'isMaximized') return false;
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      Future<Data> request(Data message) async {
        if (message['action'] == 'capture') {
          events.add(message['id']);
          state['status']['capture'] = message['id'];
        }
        if (message['action'] == 'init') return state;
        return {...state['status'] as Data};
      }

      await tester.pumpWidget(DesktopApp(request: request, showCaption: true));
      await tester.pumpAndSettle();
      expect(
        tester.getSize(find.byKey(const ValueKey('window-caption'))).height,
        36,
      );
      for (final command in ['minimize', 'maximize', 'close']) {
        await tester.tap(find.byKey(ValueKey('window-$command')));
        await tester.pumpAndSettle();
        expect(events, contains(command));
      }
      for (final method in ['BitBlt_RenderFull', 'BitBlt', 'WGC']) {
        await tester.tap(find.text(method).hitTestable().last);
        await tester.pumpAndSettle();
        expect(events.last, method);
      }
      tester.view.physicalSize = const Size(586, 442);
      await tester.pumpAndSettle();
      expect(
        tester.getCenter(find.text('截图方式')).dy,
        tester.getCenter(find.text('游戏窗口')).dy,
      );
      expect(
        tester.getCenter(find.text('截图方式')).dy,
        tester.getCenter(find.text('交互方式')).dy,
      );
      expect(
        tester.getCenter(find.text('截图方式')).dx,
        greaterThan(tester.getCenter(find.text('游戏窗口')).dx),
      );
      expect(
        tester.getCenter(find.text('截图方式')).dx,
        lessThan(tester.getCenter(find.text('交互方式')).dx),
      );
      for (final method in ['WGC', 'BitBlt_RenderFull', 'BitBlt']) {
        expect(find.text(method).hitTestable(), findsOneWidget);
      }
      tester.view.physicalSize = const Size(1200, 800);
      await tester.pumpAndSettle();
      await tester.tap(find.text('一条龙日常').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('邮件').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 35));
      final dialog = find.byType(ContentDialog);
      final entering = tester.getCenter(dialog);
      final fade = find
          .ancestor(of: dialog, matching: find.byType(FadeTransition))
          .first;
      expect(
        tester.widget<FadeTransition>(fade).opacity.value,
        inExclusiveRange(0, 1),
      );
      await tester.pumpAndSettle();
      final centered = tester.getCenter(dialog);
      expect(entering.dy, greaterThan(centered.dy));
      expect(centered.dx, closeTo(675, 1));
      expect(centered.dy, closeTo(418, 1));
      tester.view.physicalSize = const Size(600, 450);
      await tester.pumpAndSettle();
      final compact = tester.getCenter(dialog);
      expect(compact.dx, closeTo(325, 1));
      expect(compact.dy, closeTo(243, 1));
      await tester.tap(find.text('取消').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(tester.getCenter(dialog).dy, greaterThan(compact.dy));
      expect(
        tester.widget<FadeTransition>(fade).opacity.value,
        inExclusiveRange(0, 1),
      );
      await tester.pumpAndSettle();
      expect(dialog, findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets('Log selects characters, words and wrapped ranges across cells', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(740, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture();
    final long = 'before ' + 'abc def ' * 9 + 'after';
    const first = 'Start 编辑器 message';
    const last = 'Finish 内容 xyz';
    List<Data> batch = [
      {'time': '10:21:01', 'level': 20, 'text': first},
      {'time': '10:21:02', 'level': 30, 'text': long},
      {'time': '10:21:03', 'level': 40, 'text': last},
    ];
    Future<Data> request(Data msg) async {
      final entries = batch;
      batch = [];
      return {
        ...(msg['action'] == 'init' ? state : state['status'] as Data),
        'logs': entries,
      };
    }

    String? copied;
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = call.arguments['text'];
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
    );
    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();

    Offset at(String value, int index) {
      final paragraph = tester.renderObject<RenderParagraph>(find.text(value));
      final rect = paragraph
          .getBoxesForSelection(
            TextSelection(baseOffset: index, extentOffset: index + 1),
          )
          .first
          .toRect();
      return paragraph.localToGlobal(rect.centerLeft + const Offset(.5, 0));
    }

    Future<void> drag(Offset start, Offset end) async {
      final gesture = await tester.startGesture(
        start,
        kind: ui.PointerDeviceKind.mouse,
      );
      await gesture.moveTo(end);
      await tester.pump();
      await gesture.up();
      await tester.pumpAndSettle();
    }

    Future<void> checkCopy(String expected) async {
      copied = null;
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
      expect(copied, expected);
    }

    await drag(at(first, 6), at(first, 9));
    await checkCopy('编辑器');
    await tester.tapAt(at(first, 7), buttons: 2);
    await tester.pumpAndSettle();
    await tester.tap(find.text('复制所选文字'));
    await tester.pumpAndSettle();
    expect(copied, '编辑器');
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await drag(at(last, 9), at(last, 7));
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await checkCopy('编辑器\r\n内容');

    expect(at(long, long.length - 1).dy, greaterThan(at(long, 1).dy));
    await drag(at(long, 2), at(long, long.length - 1));
    await checkCopy(long.substring(2, long.length - 1));
    await drag(at(last, 9), at(first, 6));
    final expected =
        '编辑器 message\r\n10:21:02\t警告\t$long\r\n10:21:03\t错误\tFinish 内容';
    await checkCopy(expected);
    batch = [
      {'time': '10:21:04', 'level': 20, 'text': 'later'},
    ];
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    await checkCopy(expected);
    await drag(at('10:21:01', 3), at(first, 5));
    await checkCopy('21:01\t信息\tStart');
    await tester.tapAt(at(first, 2));
    await tester.pump();
    expect(find.byKey(const ValueKey('copy-log')), findsNothing);
    await tester.tapAt(at(first, 2));
    await tester.pumpAndSettle();
    await checkCopy('Start');
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('copy-log')), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'Nonadjacent log copy stays in chronological order as the buffer rotates',
    (tester) async {
      tester.view.physicalSize = const Size(1000, 700);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = fixture();
      var batch = List<Data>.generate(
        500,
        (i) => {
          'time': '10:00:00',
          'level': i == 499 ? 40 : 20,
          'text': '记录 $i',
        },
      );
      Future<Data> request(Data msg) async {
        final rows = batch;
        batch = [];
        return {
          ...(msg['action'] == 'init' ? state : state['status'] as Data),
          'logs': rows,
        };
      }

      String? copied;
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') copied = call.arguments['text'];
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      await tester.tap(find.text('记录 499'));
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.tap(find.text('记录 497'));
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
      expect(find.text('已选择 2'), findsOneWidget);
      batch = [
        {'time': '10:01:00', 'level': 20, 'text': '记录 500'},
      ];
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pumpAndSettle();
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
      expect(copied, '10:00:00\t信息\t记录 497\r\n10:00:00\t错误\t记录 499');
      await tester.tap(find.text('记录 499'), buttons: 2);
      await tester.pumpAndSettle();
      await tester.tap(find.text('仅复制内容'));
      await tester.pumpAndSettle();
      expect(copied, '记录 497\r\n记录 499');
      await tester.tap(find.text('记录 497'));
      await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
      await tester.tap(find.text('记录 499'));
      await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
      await tester.pumpAndSettle();
      expect(find.text('已选择 3'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('copy-log')));
      await tester.pumpAndSettle();
      expect(copied, contains('记录 498'));
      await tester.tap(find.byKey(const ValueKey('clear-log-selection')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('copy-log')), findsNothing);
      final last = tester.renderObject<RenderParagraph>(find.text('记录 499'));
      final end = last
          .getBoxesForSelection(
            const TextSelection(baseOffset: 5, extentOffset: 6),
          )
          .single
          .toRect();
      final drag = await tester.startGesture(
        last.localToGlobal(end.centerRight),
        kind: ui.PointerDeviceKind.mouse,
      );
      await drag.moveTo(Offset(350, tester.getTopLeft(find.text('时间')).dy));
      for (var i = 0; i < 45; ++i) {
        await tester.pump(const Duration(milliseconds: 20));
      }
      await drag.up();
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('copy-log')));
      await tester.pumpAndSettle();
      expect(copied!.split('\r\n').length, greaterThan(13));
      expect(copied, endsWith('记录 499'));
      expect(copied, isNot(contains('记录 500')));
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyA);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
      expect(copied!.split('\r\n'), hasLength(500));
      expect(copied, endsWith('记录 500'));
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'Splitter persists only after a drag, shares across pages and resets',
    (tester) async {
      tester.view.physicalSize = const Size(1080, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = fixture();
      final writes = <int>[];
      Future<Data> request(Data msg) async {
        if (msg['action'] == 'appearance') {
          expect(msg['id'], 'menuRatio');
          writes.add(msg['value']);
          state['appearance']['menuRatio'] = msg['value'];
          return {};
        }
        return msg['action'] == 'init' ? state : state['status'];
      }

      final divider = find.byKey(const ValueKey('log-divider'));
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      final center = tester.getCenter(divider);
      final drag = await tester.startGesture(center);
      await drag.moveBy(const Offset(0, 24));
      await drag.moveBy(const Offset(0, 72));
      await tester.pump();
      expect(writes, isEmpty);
      await drag.up();
      await tester.pumpAndSettle();
      final moved = tester.getCenter(divider).dy;
      expect(moved, greaterThan(center.dy + 60));
      expect(writes.single, greaterThan(500));
      for (final name in ['任务', '一条龙日常', '常驻助手']) {
        await tester.tap(find.text(name).first);
        await tester.pumpAndSettle();
        expect(tester.getCenter(divider).dy, closeTo(moved, 1));
      }
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      expect(tester.getCenter(divider).dy, closeTo(moved, 1));
      await tester.tap(divider);
      await tester.pump(const Duration(milliseconds: 70));
      await tester.tap(divider);
      await tester.pumpAndSettle();
      expect(writes.last, 500);
      expect(tester.getCenter(divider).dy, closeTo(center.dy, 1));
      await tester.pumpWidget(const SizedBox());
    },
  );

  test('Runtime events and desktop failures have English labels', () {
    for (final text in [
      '执行状态:实时战斗响应：预警=闪避识别-红光，响应=闪避，回退原因=None',
      '录制视频分段：文件=video.mp4',
      '应用更新失败 更新包校验失败',
      '桌面操作失败',
      '更新配置读取失败，已关闭自动检查',
    ]) {
      expect(
        runtimeMessage(text, english: true),
        isNot(matches(RegExp(r'[\u4e00-\u9fff]'))),
      );
    }
    expect(runtimeMessage('Warning', english: false), '警告');
  });

  test('Messages preserve diagnostics and support both languages', () {
    expect(
      runtimeMessage('邮件 节点 领取奖励 返回状态 成功（重试 2/3）', english: true),
      'Mail · Step · Claim rewards · Status · Success (Retry 2/3)',
    );
    expect(
      runtimeMessage(r'已使用游戏路径：D:\游戏\任务.exe', english: true),
      r'Game path: D:\游戏\任务.exe',
    );
    expect(
      runtimeMessage('更新包校验失败', english: true),
      'Update verification failed',
    );
    expect(
      runtimeMessage('Download size mismatch', english: false),
      '下载文件大小不匹配',
    );
    expect(
      runtimeMessage('[Errno 13] Permission denied', english: false),
      '[Errno 13] 权限不足',
    );
    expect(
      runtimeMessage('账号 02 邮件 · 成功（0 分 3 秒）', english: true),
      'Account 02 Mail · Success (0m 3s)',
    );
  });

  testWidgets(
    'Paused routine and copied rows use the same human-readable status',
    (tester) async {
      tester.view.physicalSize = const Size(600, 450);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final model = fixture();
      final status = model['status'] as Data;
      status['current'] = daily;
      status['paused'] = true;
      status['progress'] = <String, dynamic>{'done': 3, 'total': 7};
      final records = <Data>[
        for (final value in [
          '一条龙 · 一条龙开始执行 体力刷本（账号 01）',
          '输入:手柄 A',
          '一条龙 · 指令[ 体力刷本 ] 节点 前往大世界 -> 打开快捷手册 返回状态 成功',
        ])
          {'time': '10:03:04', 'level': 20, 'text': value},
      ];
      String? result;
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') result = call.arguments['text'];
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );
      await tester.pumpWidget(
        DesktopApp(
          request: (msg) async => msg['action'] == 'init'
              ? {...model, 'logs': records}
              : {...status},
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('已暂停 · 一条龙日常 · 体力刷本 · 打开快捷手册'), findsOneWidget);
      expect(find.text('3 / 7'), findsOneWidget);
      expect(find.text('输入:手柄 A'), findsNothing);
      await tester.tap(find.text('体力刷本 · 打开快捷手册'));
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyA);
      await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
      expect(
        result,
        '10:03:04\t开始\t体力刷本 · 账号 01\r\n10:03:04\t信息\t体力刷本 · 打开快捷手册',
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'Log progress switches between queue, single task and assistants',
    (tester) async {
      final state = fixture();
      state['appearance'] = <String, dynamic>{
        'language': 'en_US',
        'theme': 'Auto',
      };
      final status = state['status'] as Data;
      status['current'] = daily;
      status['progress'] = <String, dynamic>{'done': 3, 'total': 7};
      Future<Data> request(Data msg) async => msg['action'] == 'init'
          ? {
              ...state,
              'logs': <Data>[
                {'time': '11:20:01', 'level': 40, 'text': '更新包校验失败'},
              ],
            }
          : {...status};
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      final bar = find.byKey(const ValueKey('task-progress'));
      expect(find.text('Update verification failed'), findsOneWidget);
      expect(find.text('Activity log'), findsOneWidget);
      expect(tester.widget<ProgressBar>(bar).value, closeTo(300 / 7, 0.001));
      expect(find.text('3 / 7'), findsOneWidget);
      status['current'] = 'App_ChargePlan';
      status['progress'] = <String, dynamic>{'done': 2, 'total': 5};
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pump();
      expect(tester.widget<ProgressBar>(bar).value, 40);
      status['progress'] = <String, dynamic>{};
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pump();
      expect(tester.widget<ProgressBar>(bar).value, isNull);
      status['current'] = 'AutoCombatTask';
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pump();
      expect(bar, findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'Rows without settings offer a confirmed reset only when opened and idle',
    (tester) async {
      tester.view.physicalSize = const Size(1200, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = fixture();
      state['dailyReset'] = <String, dynamic>{'邮件': 'email'};
      final writes = <Data>[];
      Future<Data> request(Data msg) async {
        if (msg['action'] == 'resetToday') writes.add(msg);
        if (msg['action'] == 'status') return {...state['status'] as Data};
        return state;
      }

      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      await tester.tap(find.text('一条龙日常').first);
      await tester.pumpAndSettle();
      final control = find.text('邮件');
      for (final confirm in [false, true]) {
        expect(find.text('重置今日'), findsNothing);
        await tester.tap(control.first);
        await tester.pumpAndSettle();
        expect(find.textContaining('当前账号「邮件」'), findsOneWidget);
        await tester.tap(find.text(confirm ? '重置今日' : '取消').first);
        await tester.pumpAndSettle();
        expect(writes.length, confirm ? 1 : 0);
        expect(find.text('重置今日'), findsNothing);
      }
      expect(writes.single['id'], 'email');
      expect(writes.single['confirmed'], isTrue);
      state['status']['current'] = daily;
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pumpAndSettle();
      await tester.tap(control.first);
      await tester.pumpAndSettle();
      expect(find.text('重置今日'), findsNothing);
      expect(writes, hasLength(1));
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets('Log follows batches of wrapped messages beyond the viewport', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(900, 650);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture();
    List<Data> batch = List.generate(
      12,
      (i) => {'time': '10:00:00', 'level': 20, 'text': 'Startup $i'},
    );
    Future<Data> request(Data msg) async {
      final rows = batch;
      batch = [];
      return {
        ...(msg['action'] == 'init' ? state : state['status'] as Data),
        'logs': rows,
      };
    }

    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    final position = tester
        .state<ScrollableState>(
          find
              .ancestor(
                of: find.text('Startup 11'),
                matching: find.byType(Scrollable),
              )
              .first,
        )
        .position;
    batch = [
      for (int i = 0; i < 50; i++)
        {
          'time': '10:00:01',
          'level': 20,
          'text': i < 20 ? 'Ready $i' : 'Long line ' * 14,
        },
      {'time': '10:00:02', 'level': 20, 'text': 'Daily 1/7'},
    ];
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    expect(position.extentAfter, lessThan(1));
    expect(find.text('Daily 1/7').hitTestable(), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Log follows new messages but preserves the row being read', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(600, 411);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture();
    final entries = List<Data>.generate(
      500,
      (i) => {'time': '10:00:00', 'level': 20, 'text': '记录 $i'},
    );
    List<Data> pending = entries;
    Future<Data> request(Data msg) async {
      final batch = pending;
      pending = [];
      return {
        ...(msg['action'] == 'init' ? state : state['status'] as Data),
        'logs': batch,
      };
    }

    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    final logs = find
        .ancestor(of: find.text('记录 499'), matching: find.byType(Scrollable))
        .first;
    final position = tester.state<ScrollableState>(logs).position;
    expect(position.pixels, position.maxScrollExtent);
    expect(find.text('截图方式'), findsOneWidget);
    expect(find.text('通知'), findsNothing);
    expect(find.text('游戏连接'), findsNothing);
    expect(find.text('前台模式').hitTestable(), findsOneWidget);
    expect(
      tester.getCenter(find.text('截图方式')).dy,
      tester.getCenter(find.text('游戏窗口')).dy,
    );
    expect(
      tester.getCenter(find.text('截图方式')).dy,
      tester.getCenter(find.text('交互方式')).dy,
    );
    expect(
      tester.getCenter(find.text('截图方式')).dx,
      greaterThan(tester.getCenter(find.text('游戏窗口')).dx),
    );
    expect(
      tester.getCenter(find.text('截图方式')).dx,
      lessThan(tester.getCenter(find.text('交互方式')).dx),
    );
    for (final method in ['WGC', 'BitBlt_RenderFull', 'BitBlt']) {
      expect(find.text(method).hitTestable(), findsOneWidget);
    }

    pending = [
      {'time': '10:01:00', 'level': 30, 'text': '任务重试'},
    ];
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    expect(find.text('任务重试').hitTestable(), findsOneWidget);
    expect(find.text('警告'), findsOneWidget);
    tester.view.physicalSize = const Size(1000, 700);
    await tester.pumpAndSettle();
    tester.view.physicalSize = const Size(600, 411);
    await tester.pumpAndSettle();
    expect(find.text('任务重试').hitTestable(), findsOneWidget);
    position.jumpTo(position.maxScrollExtent - 280);
    await tester.pumpAndSettle();
    final before = tester.getTopLeft(find.text('记录 489')).dy;
    pending = [
      {'time': '10:01:01', 'level': 40, 'text': '错误提示'},
    ];
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(find.text('记录 489')).dy, before);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'Binary choices keep their stored values and other menus fit their labels',
    (tester) async {
      final writes = <dynamic>[];
      final yesNo = <Data>[
        {'value': 'No', 'label': '禁用'},
        {'value': 'Yes', 'label': '启用'},
      ];
      await tester.pumpWidget(
        FluentApp(
          home: Column(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              choice(yesNo, 'No', writes.add),
              choice(
                [
                  {'value': 1, 'label': '是'},
                  {'value': 0, 'label': '否'},
                ],
                1,
                writes.add,
              ),
              choice(
                [
                  ...yesNo,
                  {'value': 'Auto', 'label': '自动'},
                ],
                'Yes',
                writes.add,
              ),
              choice(
                [
                  {'value': 'a', 'label': '前台模式'},
                  {'value': 'b', 'label': '后台模式'},
                ],
                'a',
                writes.add,
              ),
            ],
          ),
        ),
      );
      await tester.pumpAndSettle();
      final switches = find.byType(ToggleSwitch);
      expect(switches, findsNWidgets(2));
      await tester.tap(switches.first);
      await tester.tap(switches.last);
      await tester.pumpAndSettle();
      expect(writes, ['Yes', 0]);
      final menus = find.byType(ComboBox<int>);
      expect(menus, findsNWidgets(2));
      final short = tester.getRect(menus.first);
      final longer = tester.getRect(menus.last);
      expect(short.height, greaterThanOrEqualTo(34));
      expect(short.width, lessThanOrEqualTo(104));
      expect(short.width, lessThan(longer.width));
      expect(longer.right, short.right);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('About offers updates and repair only on standalone builds', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1100, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture()..['updates'] = true;
    state['status']['update'] = <String, dynamic>{
      'current': 'v1.0.0',
      'channel': 'stable',
      'enabled': false,
      'versions': ['v1.1.0', 'v1.0.0'],
      'latest': 'v1.1.0',
    };
    final commands = <Data>[];
    Future<Data> request(Data msg) async {
      if (msg['action'] == 'updates') commands.add(msg);
      return msg['action'] == 'init' ? state : state['status'];
    }

    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    expect(find.text('通知'), findsNothing);
    await tester.tap(find.text('关于').first);
    await tester.pumpAndSettle();
    final menus = find.byType(ComboBox<int>).hitTestable();
    expect(menus, findsNWidgets(2));
    expect(tester.getSize(menus.first), tester.getSize(menus.last));
    expect(find.text('更新分支'), findsOneWidget);
    expect(find.text('正式版'), findsOneWidget);
    await tester.tap(find.byType(ToggleSwitch).hitTestable().first);
    await tester.pumpAndSettle();
    expect(commands.single['id'], 'enabled');
    expect(commands.single['value'], true);
    commands.clear();
    await tester.tap(find.text('检查更新').last);
    await tester.pumpAndSettle();
    expect(commands.single['id'], 'check');
    await tester.tap(find.text('修复安装'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(commands, hasLength(1));
    await tester.tap(find.text('修复安装'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认'));
    await tester.pumpAndSettle();
    expect(commands.last['id'], 'repair');
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Settings open inline, save one option and switch theme', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1100, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture();
    final field = <String, dynamic>{
      'key': 'Launch with DX11',
      'label': '使用 DX11 启动',
      'value': false,
      'default': false,
    };
    state['settings'] = <Data>[
      {
        'id': 'Basic Options',
        'name': '基本设置',
        'fields': <Data>[field],
      },
    ];
    final saves = <Data>[];
    Future<Data> request(Data msg) async {
      if (msg['action'] == 'status') return state['status'];
      if (msg['action'] == 'appearance') {
        state['appearance'][msg['id']] = msg['value'];
      }
      if (msg['action'] == 'save') {
        saves.add(msg);
        field['value'] = msg['values'][field['key']];
      }
      return state;
    }

    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    await tester.tap(find.text('设置').first);
    await tester.pumpAndSettle();
    expect(find.text('使用 DX11 启动').hitTestable(), findsOneWidget);
    expect(find.text('编辑').hitTestable(), findsNothing);
    expect(find.byType(ContentDialog), findsNothing);
    final admin = find.byKey(const ValueKey('runAsAdmin'));
    for (final value in [true, false]) {
      await tester.tap(admin);
      await tester.pumpAndSettle();
      expect(tester.widget<ToggleSwitch>(admin).checked, value);
      expect(state['appearance']['runAsAdmin'], value);
    }
    final dx11 = find.descendant(
      of: find.byType(Editor),
      matching: find.byType(ToggleSwitch),
    );
    await tester.tap(dx11);
    await tester.pumpAndSettle();
    expect(saves.single['values'], {'Launch with DX11': true});
    expect(saves.single['scope'], 'settings');
    await tester.tap(find.text('恢复默认').hitTestable().first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认').hitTestable().first);
    await tester.pumpAndSettle();
    expect(saves.last['values'], {'Launch with DX11': false});
    expect(tester.widget<ToggleSwitch>(dx11).checked, isFalse);
    Finder menu(String id) => find.descendant(
      of: find.byKey(ValueKey(id)),
      matching: find.byType(ComboBox<int>),
    );
    final themeMenu = menu('theme');
    final languageMenu = menu('language');
    expect(tester.getSize(themeMenu), tester.getSize(languageMenu));
    expect(
      tester.getTopRight(themeMenu).dx,
      tester.getTopRight(languageMenu).dx,
    );
    final groupTop = tester.getTopLeft(find.text('基本设置')).dy;
    await tester.tap(themeMenu);
    await tester.pumpAndSettle();
    await tester.tap(find.text('深色').hitTestable().first);
    await tester.pumpAndSettle();
    expect(
      FluentTheme.of(tester.element(find.text('软件设置'))).brightness,
      Brightness.dark,
    );
    expect(tester.getTopLeft(find.text('基本设置')).dy, groupTop);
    expect(
      find.descendant(of: themeMenu, matching: find.text('深色')),
      findsOneWidget,
    );
    expect(
      find.descendant(of: languageMenu, matching: find.text('简体中文')),
      findsOneWidget,
    );
    await tester.tap(find.text('基本设置'));
    await tester.pumpAndSettle();
    expect(find.text('使用 DX11 启动').hitTestable(), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'Task labels, empty header space and arrows toggle without changing controls',
    (tester) async {
      final state = fixture();
      tester.view.physicalSize = const Size(1100, 760);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final task = rows(
        state['tasks'],
      ).firstWhere((t) => t['id'] == 'AutoCombatTask');
      task['fields'] = <Data>[
        {'key': 'mode', 'label': '测试开关', 'value': false, 'default': false},
      ];
      Future<Data> request(Data msg) async =>
          msg['action'] == 'status' ? state['status'] : state;
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      await tester.tap(find.text('常驻助手').first);
      await tester.pumpAndSettle();
      final row = find.byKey(const ValueKey('header-AutoCombatTask'));
      await tester.tap(
        find.descendant(of: row, matching: find.byType(ToggleSwitch)),
      );
      await tester.pumpAndSettle();
      expect(find.text('测试开关'), findsNothing);
      await tester.tap(find.text('自动战斗'));
      await tester.pumpAndSettle();
      expect(find.text('测试开关'), findsOneWidget);
      final toggle = find.descendant(
        of: find.byType(Editor),
        matching: find.byType(ToggleSwitch),
      );
      await tester.tap(toggle);
      await tester.pumpAndSettle();
      expect(tester.widget<ToggleSwitch>(toggle).checked, isTrue);
      await tester.tapAt(tester.getRect(row).topCenter + const Offset(0, 3));
      await tester.pumpAndSettle();
      expect(find.text('测试开关'), findsNothing);
      await tester.tap(
        find.descendant(of: row, matching: find.byType(IconButton)).last,
      );
      await tester.pumpAndSettle();
      expect(find.text('测试开关'), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets(
    'Daily forms slide both ways, keep actions fixed and scroll long content',
    (tester) async {
      tester.view.physicalSize = const Size(1100, 760);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = fixture();
      state['daily'] = {'邮件': 'mail'};
      var count = 1;
      Future<Data> request(Data msg) async {
        if (msg['action'] == 'status') return state['status'];
        if (msg['action'] == 'editor')
          return {
            'id': 'mail',
            'name': '编辑邮件',
            'fields': <Data>[
              for (var i = 0; i < count; i++)
                {
                  'key': 'f$i',
                  'label': '选项$i',
                  'value': true,
                  'default': false,
                },
            ],
          };
        return state;
      }

      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      await tester.tap(find.text('一条龙日常').first);
      await tester.pumpAndSettle();
      final title = find.text('编辑邮件');
      final cancel = find.text('取消');
      await tester.tap(find.text('邮件').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 38));
      final entering = tester.getTopLeft(title).dy;
      await tester.pumpAndSettle();
      final top = tester.getTopLeft(title);
      final bottom = tester.getBottomLeft(cancel);
      expect(entering, greaterThan(top.dy));
      await tester.tap(cancel);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 112));
      expect(tester.getTopLeft(title).dy, greaterThan(top.dy));
      await tester.pumpAndSettle();
      expect(title, findsNothing);
      count = 24;
      await tester.tap(find.byKey(const ValueKey('daily-edit-邮件')));
      await tester.pumpAndSettle();
      expect(tester.getTopLeft(title), top);
      expect(tester.getBottomLeft(cancel), bottom);
      expect(find.text('选项23').hitTestable(), findsNothing);
      await tester.drag(find.text('选项1'), const Offset(0, -1200));
      await tester.pumpAndSettle();
      expect(find.text('选项23').hitTestable(), findsOneWidget);
      expect(tester.getTopLeft(title), top);
      expect(tester.getBottomLeft(cancel), bottom);
      tester.view.physicalSize = const Size(600, 450);
      await tester.pumpAndSettle();
      expect(cancel.hitTestable(), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.tap(cancel);
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets('Windows navigation, input selection and daily order', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1160, 780);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = fixture();
    final events = <Data>[];
    Future<Data> request(Data msg) async {
      events.add(msg);
      if (['init', 'save'].contains(msg['action'])) return state;
      return state['status'];
    }

    final key = GlobalKey();
    if (full) {
      for (final pair in {
        'Microsoft YaHei UI': 'C:/Windows/Fonts/msyh.ttc',
        'packages/fluent_ui/SegoeIcons':
            '../.pytest_cache/fluent/fonts/SegoeIcons.ttf',
        'packages/fluent_ui/FluentIcons':
            '../.pytest_cache/fluent/fonts/FluentIcons.ttf',
      }.entries) {
        final file = File(pair.value);
        if (!file.existsSync()) continue;
        await tester.runAsync(() async {
          final loader = FontLoader(pair.key)
            ..addFont(
              Future.value(ByteData.sublistView(file.readAsBytesSync())),
            );
          await loader.load();
        });
      }
    }
    Future<void> shot(String id) async {
      if (!full) return;
      final boundary =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      await tester.runAsync(() async {
        final img = await boundary.toImage(pixelRatio: 1);
        final bytes = await img.toByteData(format: ui.ImageByteFormat.png);
        File(
          '../.pytest_cache/ui-$id.png',
        ).writeAsBytesSync(bytes!.buffer.asUint8List());
        img.dispose();
      });
    }

    await tester.pumpWidget(
      RepaintBoundary(
        key: key,
        child: DesktopApp(request: request),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('截图方式'), findsOneWidget);
    expect(find.text('通知'), findsNothing);
    expect(find.text('游戏连接'), findsOneWidget);
    for (final label in ['运行日志', '时间', '等级', '内容', '游戏窗口', '交互方式']) {
      expect(find.text(label), findsOneWidget);
    }
    expect(
      tester.getTopLeft(find.text('游戏窗口')).dy,
      tester.getTopLeft(find.text('交互方式')).dy,
    );
    await shot('home');
    await tester.tap(find.text('前台模式'));
    await tester.pumpAndSettle();
    expect(
      events.any((m) => m['action'] == 'interaction' && m['id'] == 'Pynput'),
      isTrue,
    );
    for (final name in ['一条龙日常', '常驻助手', '任务', '调试', '设置', '关于']) {
      await tester.tap(find.text(name).first);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      if (['常驻助手', '任务', '一条龙日常'].contains(name)) {
        expect(find.text('运行日志').hitTestable(), findsOneWidget);
        expect(tester.getTopLeft(find.text('运行日志')).dy, greaterThan(300));
        expect(find.text('时间').hitTestable(), findsOneWidget);
      } else {
        expect(find.text('运行日志').hitTestable(), findsNothing);
      }
      if (name == '一条龙日常') {
        expect(find.text('邮件'), findsOneWidget);
        await shot('daily');
        await tester.tap(find.text('邮件').first);
        await tester.pumpAndSettle();
        expect(
          events.any((e) => e['action'] == 'save' && e['id'] == daily),
          isTrue,
        );
      }
      if (name == '任务') {
        expect(find.text('全部分类'), findsNothing);
        await shot('tasks');
        tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
        await tester.pumpAndSettle();
        await shot('dark');
        tester.platformDispatcher.clearPlatformBrightnessTestValue();
        await tester.pumpAndSettle();
        expect(find.byType(TextBox).hitTestable(), findsNothing);
        expect(find.text('体力刷本'), findsOneWidget);
      }
      if (name == '设置' && full) {
        expect(find.text('软件设置'), findsOneWidget);
        expect(find.text('应用主题'), findsOneWidget);
        expect(find.text('使用 DX11 启动'), findsOneWidget);
        await shot('settings');
      }
    }
    await tester.tap(find.text('游戏连接').first);
    await tester.pumpAndSettle();
    tester.view.physicalSize = const Size(600, 445);
    await tester.pumpAndSettle();
    await shot('narrow');
    expect(tester.takeException(), isNull);
    expect(find.text('游戏路径'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    if (full) {
      for (final data in [
        ...rows(state['settings']),
        ...rows(state['tasks']),
      ]) {
        await tester.pumpWidget(
          FluentApp(
            themeMode: ThemeMode.dark,
            darkTheme: FluentThemeData(
              brightness: Brightness.dark,
              fontFamily: 'Microsoft YaHei UI',
            ),
            home: Editor(
              key: ValueKey(data['id']),
              task: data,
              scope: 'task',
              request: request,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull, reason: data['id']);
      }
      await tester.pumpWidget(const SizedBox());
    }
  });
}
