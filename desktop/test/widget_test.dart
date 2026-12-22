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
    await shot('home');
    await tester.tap(find.text('前台模式'));
    await tester.pumpAndSettle();
    expect(
      events.any((m) => m['action'] == 'interaction' && m['id'] == 'Pynput'),
      isTrue,
    );
    for (final name in ['一条龙日常', '常驻助手', '任务', '调试', '通知', '设置', '关于']) {
      await tester.tap(find.text(name).first);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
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
        await shot('tasks');
        tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
        await tester.pumpAndSettle();
        await shot('dark');
        tester.platformDispatcher.clearPlatformBrightnessTestValue();
        await tester.pumpAndSettle();
        await tester.enterText(find.byType(TextBox).first, '体力');
        await tester.pumpAndSettle();
        expect(find.text('体力刷本'), findsOneWidget);
      }
      if (name == '设置' && full) {
        await tester.tap(find.text('编辑').first);
        await tester.pumpAndSettle();
        expect(find.text('使用 DX11 启动'), findsOneWidget);
        await shot('settings');
        await tester.tap(find.text('取消'));
        await tester.pumpAndSettle();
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
