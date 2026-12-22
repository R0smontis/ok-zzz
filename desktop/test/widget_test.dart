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
    expect(find.text('截图方式'), findsNothing);
    expect(find.text('前台模式').hitTestable(), findsOneWidget);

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
      if (msg['action'] == 'appearance')
        state['appearance'] = <String, dynamic>{
          'theme': msg['value'],
          'language': 'Auto',
        };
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
    await tester.tap(find.byType(ToggleSwitch).hitTestable().first);
    await tester.pumpAndSettle();
    expect(saves.single['values'], {'Launch with DX11': true});
    expect(saves.single['scope'], 'settings');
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
      find.descendant(of: languageMenu, matching: find.text('使用系统设置')),
      findsOneWidget,
    );
    await tester.tap(find.text('基本设置'));
    await tester.pumpAndSettle();
    expect(find.text('使用 DX11 启动').hitTestable(), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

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
    expect(find.text('截图方式'), findsNothing);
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
