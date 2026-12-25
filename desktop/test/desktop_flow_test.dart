import 'dart:async';
import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';
import 'widget_test.dart' show fixture, full;

void main() {
  late Data model;
  late List<Data> commands;
  setUp(() {
    model = fixture();
    commands = [];
  });
  Future<Data> request(Data m) async {
    final status = model['status'] as Data;
    if (m['action'] == 'init') return model;
    if (m['action'] == 'status') return {...status};
    commands.add(m);
    if (m['action'] == 'checkVigemBus') status['vigemBus'] = 'running';
    if (m['action'] == 'finishSetup') return {'restarting': false};
    return {...status};
  }

  Future<void> open(WidgetTester tester) async {
    tester.view.physicalSize = const Size(1160, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
  }

  Future<void> tap(WidgetTester tester, String name) async {
    await tester.tap(find.text(name).hitTestable().first);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'First launch allows skipping, checking the driver and opening the guide without installing',
    (tester) async {
      model['firstSetup'] = 'admin';
      model['status']['vigemBus'] = 'missing';
      await open(tester);
      final dialog = find.byKey(const ValueKey('first-setup'));
      expect(dialog, findsOneWidget);
      expect(find.text('开启并重启'), findsOneWidget);
      expect(commands, isEmpty);
      await tap(tester, '安装指引');
      expect(find.text('打开官方发布页'), findsOneWidget);
      expect(commands, isEmpty);
      await tester.tap(find.byTooltip('关闭').hitTestable().first);
      await tester.pumpAndSettle();
      await tester.tap(
        find.descendant(of: dialog, matching: find.byTooltip('重新检测 ViGEmBus')),
      );
      await tester.pumpAndSettle();
      expect(find.text('已安装'), findsOneWidget);
      expect(find.text('安装指引'), findsNothing);
      await tap(tester, '暂不开启');
      expect(commands.map((m) => m['action']), [
        'checkVigemBus',
        'finishSetup',
      ]);
      expect(commands.last['enableAdmin'], false);
      expect(dialog, findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );
  testWidgets(
    'Admin is requested only by explicit confirmation and installed drivers are not offered again',
    (tester) async {
      model['firstSetup'] = 'admin';
      model['status']['vigemBus'] = 'running';
      await open(tester);
      expect(find.text('安装指引'), findsNothing);
      expect(commands, isEmpty);
      await tap(tester, '开启并重启');
      expect(commands.single, {'action': 'finishSetup', 'enableAdmin': true});
      expect(model['appearance']['runAsAdmin'], true);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );
  testWidgets(
    'An existing profile never shows setup on update and source builds offer manual version selection',
    (tester) async {
      model['updates'] = false;
      model['status']['vigemBus'] = 'missing';
      model['status']['update'] = {'current': 'v1.0.0', 'channel': 'stable'};
      await open(tester);
      expect(find.byType(ContentDialog), findsNothing);
      await tap(tester, '关于');
      expect(find.text('版本切换与降级'), findsOneWidget);
      expect(find.text('下载修复包'), findsOneWidget);
      expect(find.text('自动检查更新'), findsNothing);
      await tap(tester, '检查更新');
      expect(commands.single['id'], 'check');
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );
  testWidgets(
    'Disconnected preview is passive, then shows resolution, capture rate and aligned recording time',
    (tester) async {
      await open(tester);
      expect(find.text('等待画面'), findsOneWidget);
      expect(find.text('— FPS'), findsOneWidget);
      expect(commands, isEmpty);
      model['status']['connected'] = true;
      model['status']['liveStatus'] = <String, dynamic>{
        'capture': <String, dynamic>{
          'width': 1920,
          'height': 1080,
          'fps': 42.5,
        },
        'recording': <String, dynamic>{
          'state': '录制中',
          'elapsed': 12,
          'duration': 60,
          'video_frames': 240,
          'dropped': 1,
        },
      };
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pumpAndSettle();
      expect(find.text('WGC  ·  1920 × 1080'), findsOneWidget);
      final fps = tester.getTopRight(find.text('42.5 FPS'));
      final elapsed = tester.getTopRight(find.text('00:12 / 01:00'));
      expect(fps.dx, elapsed.dx);
      expect(fps.dy, lessThan(elapsed.dy));
      expect(find.textContaining('丢帧 1'), findsOneWidget);
      model['status']['liveStatus'] = <String, dynamic>{
        'capture': <String, dynamic>{
          'width': 1920,
          'height': 1080,
          'fps': null,
          'idleFps': 2.7,
        },
      };
      await tester.pump(const Duration(milliseconds: 800));
      expect(tester.getTopRight(find.text('预览  2.7 FPS')).dx, fps.dx);
      expect(find.text('42.5 FPS'), findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets(
    'Game bindings capture one focused keyboard or mouse input and Escape cancels',
    (tester) async {
      final capture = <bool>[];
      await tester.pumpWidget(
        FluentApp(
          home: Editor(
            onCapture: capture.add,
            task: {
              'id': 'Game Hotkey Config',
              'name': '游戏按键',
              'fields': <Data>[
                {
                  'key': 'Dodge Key',
                  'label': '闪避',
                  'value': 'shift',
                  'default': 'shift',
                },
              ],
            },
            scope: 'settings',
            onDone: (_) {},
            request: request,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byType(TextBox), findsNothing);
      await tap(tester, 'Shift');
      expect(find.text('请按键'), findsOneWidget);
      await tester.sendKeyEvent(LogicalKeyboardKey.escape);
      await tester.pumpAndSettle();
      expect(commands, isEmpty);
      await tap(tester, 'Shift');
      await tester.sendKeyEvent(LogicalKeyboardKey.keyW);
      await tester.pumpAndSettle();
      expect(commands.single['values'], {'Dodge Key': 'w'});
      await tap(tester, 'W');
      await tester.tap(find.text('请按键'), buttons: 2);
      await tester.pumpAndSettle();
      expect(commands.last['values'], {'Dodge Key': 'mouse_right'});
      await tap(tester, '鼠标右键');
      await tester.sendKeyEvent(LogicalKeyboardKey.numpad3);
      await tester.pumpAndSettle();
      expect(commands.last['values'], {'Dodge Key': 'numpad_3'});
      await tap(tester, 'Numpad 3');
      await tester.sendKeyEvent(LogicalKeyboardKey.space);
      await tester.pumpAndSettle();
      expect(commands.last['values'], {'Dodge Key': 'space'});
      expect(capture, [
        for (int i = 0; i < 5; i++) ...[true, false],
      ]);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'Task numbers and text save without blur and a late acknowledgement survives collapse',
    (tester) async {
      final done = Completer<Data>();
      final accepted = <Data?>[];
      await tester.pumpWidget(
        FluentApp(
          home: Editor(
            task: {
              'id': 'App_Test',
              'name': '测试',
              'fields': <Data>[
                {'key': 'count', 'label': '次数', 'value': 1, 'default': 1},
                {'key': 'note', 'label': '备注', 'value': '', 'default': ''},
              ],
            },
            scope: 'task',
            onDone: accepted.add,
            request: (m) async {
              commands.add(m);
              if (m['values']['note'] != null) return done.future;
              return {};
            },
          ),
        ),
      );
      await tester.pumpAndSettle();
      final fields = find.byType(EditableText);
      await tester.enterText(fields.first, '');
      await tester.pump();
      expect(commands, isEmpty);
      await tester.enterText(fields.first, '23');
      await tester.pumpAndSettle();
      expect(commands.single['values'], {'count': 23});
      await tester.enterText(fields.last, '持续输入');
      await tester.pump();
      expect(commands.last['values'], {'note': '持续输入'});
      await tester.pumpWidget(const SizedBox());
      done.complete({'ok': true});
      await tester.pumpAndSettle();
      expect(accepted.last, {'ok': true});
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Existing plan rows publish edits immediately while a new row requires Add',
    (tester) async {
      final edits = <Data>[];
      final row = <String, dynamic>{
        'plan_times': 3,
        'mission_type_name': '目标',
        'auto_battle_config': '演示',
        'predefined_team_idx': -1,
      };
      Future<Data> plan(Data message) async => {
        'row': {...row},
        'double': false,
        'choices': <String, dynamic>{
          for (final key in [
            'mission_type_name',
            'auto_battle_config',
            'predefined_team_idx',
          ])
            key: <Data>[
              {'value': row[key], 'label': row[key].toString()},
            ],
        },
      };
      await tester.pumpWidget(
        FluentApp(
          home: PlanEditor(
            hunt: true,
            initial: row,
            request: plan,
            onChanged: edits.add,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(edits, isEmpty);
      await tester.enterText(find.byType(EditableText), '12');
      await tester.pumpAndSettle();
      expect(edits.single['plan_times'], 12);
      expect(find.text('关闭'), findsOneWidget);
      expect(find.text('确定'), findsNothing);
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(
        FluentApp(home: PlanEditor(hunt: true, request: plan)),
      );
      await tester.pumpAndSettle();
      expect(find.text('添加'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'An unsuccessful save restores the last confirmed choice and leaves the editor open',
    (tester) async {
      int calls = 0;
      await tester.pumpWidget(
        FluentApp(
          home: Editor(
            task: {
              'id': 'App_Test',
              'name': '测试',
              'fields': <Data>[
                {
                  'key': 'enabled',
                  'label': '检测',
                  'value': false,
                  'default': false,
                },
              ],
            },
            scope: 'task',
            onDone: (_) {},
            request: (m) async {
              if (++calls == 2) throw const FormatException('请先停止任务再保存');
              return {};
            },
          ),
        ),
      );
      await tester.pumpAndSettle();
      final toggle = find.byType(ToggleSwitch);
      for (int i = 0; i < 2; i++) {
        await tester.tap(toggle);
        await tester.pumpAndSettle();
      }
      expect(tester.widget<ToggleSwitch>(toggle).checked, isTrue);
      expect(find.text('请先停止任务再保存'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    },
  );
}
