import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';
import 'widget_test.dart' show fixture, full;

void main() {
  testWidgets(
    'Driver guide opens only on request and a new check updates the status',
    (tester) async {
      addTearDown(() => rootBundle.clear());
      tester.view.physicalSize = const Size(1200, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final model = fixture();
      final state = model['status'] as Data;
      state['vigemBus'] = 'missing';
      final actions = <String>[];
      Future<Data> request(Data message) async {
        final action = message['action'];
        if (action == 'init') return model;
        if (action != 'status') actions.add(action);
        if (action == 'checkVigemBus') state['vigemBus'] = 'running';
        if (action == 'link') expect(message['id'], 'vigembus');
        if (action == 'interaction') state['interaction'] = message['id'];
        return {...state};
      }

      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      expect(find.byType(ContentDialog), findsNothing);
      final refresh = find.byTooltip('重新检测 ViGEmBus');
      final card = find
          .ancestor(of: refresh, matching: find.byType(Card))
          .first;
      expect(
        tester.getRect(card).bottom - tester.getRect(refresh).bottom,
        closeTo(8, 1),
      );
      await tester.tap(find.textContaining('安装指引').hitTestable());
      await tester.pumpAndSettle();
      expect(find.text('ViGEmBus 安装与排查'), findsNWidgets(2));
      expect(actions, isEmpty);
      await tester.tap(find.text('打开官方发布页'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('关闭'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('重新检测 ViGEmBus'));
      await tester.pumpAndSettle();
      expect(actions, ['link', 'checkVigemBus']);
      expect(find.text('ViGEmBus 已安装'), findsOneWidget);
      expect(find.textContaining('安装指引'), findsNothing);
      for (final status in ['stopped', 'unknown']) {
        state['vigemBus'] = status;
        await tester.pump(const Duration(seconds: 1));
        await tester.pumpAndSettle();
        expect(find.textContaining('排查指引'), findsOneWidget);
        expect(find.textContaining('安装指引'), findsNothing);
      }
      await tester.tap(find.text('前台模式'));
      await tester.pumpAndSettle();
      expect(find.textContaining('排查指引'), findsNothing);
      expect(find.byTooltip('重新检测 ViGEmBus'), findsNothing);
    },
  );

  testWidgets(
    'Read bundled guide offline, filter by body, switch topics and resize',
    (tester) async {
      tester.view.physicalSize = const Size(1200, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final model = fixture();
      Future<Data> request(Data message) async {
        expect(message['action'], anyOf('init', 'status'));
        return message['action'] == 'init' ? model : model['status'];
      }

      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('open-guide')));
      await tester.pumpAndSettle();
      expect(find.text('第一次运行'), findsNWidgets(2));
      await tester.tap(find.byKey(const ValueKey('guide-编排序列任务')));
      await tester.pumpAndSettle();
      expect(find.text('选择与排序'), findsOneWidget);
      final box = find.descendant(
        of: find.byKey(const ValueKey('guide-query')),
        matching: find.byType(EditableText),
      );
      Future<void> filter(String query) async {
        await tester.enterText(box, query);
        await tester.pumpAndSettle();
      }

      await filter('计划次数重置');
      expect(find.text('体力刷本'), findsNWidgets(2));
      expect(find.text('计划次数重置的三个选项'), findsOneWidget);
      await filter('自动战斗');
      expect(find.widgetWithText(SelectionArea, '自动战斗'), findsOneWidget);
      await filter('重启并安装');
      expect(find.text('关于与应用更新'), findsNWidgets(2));
      await filter('no_such_control');
      expect(find.text('没有匹配的章节'), findsOneWidget);
      await tester.tap(find.byTooltip('清空'));
      await tester.pumpAndSettle();
      tester.view.physicalSize = const Size(586, 442);
      await tester.pumpAndSettle();
      await tester.tap(find.text('第一次运行').hitTestable().first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('游戏预览').hitTestable().first);
      await tester.pumpAndSettle();
      expect(find.textContaining('小窗', findRichText: true), findsWidgets);
      await tester.tap(find.byTooltip('关闭'));
      await tester.pumpAndSettle();
      expect(find.byType(ContentDialog), findsNothing);
      await tester.tap(find.byKey(const ValueKey('open-guide')));
      await tester.pumpAndSettle();
      await tester.sendKeyEvent(LogicalKeyboardKey.escape);
      await tester.pumpAndSettle();
      expect(find.byType(ContentDialog), findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets(
    'Only allow OCR while connected and idle, block duplicate log exports',
    (tester) async {
      tester.view.physicalSize = const Size(1200, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final model = fixture();
      final state = model['status'] as Data;
      state.addAll({
        'paused': false,
        'connected': true,
        'current': 'App_ChargePlan',
        'exporting': true,
      });
      await tester.pumpWidget(
        DesktopApp(
          request: (message) async =>
              message['action'] == 'init' ? model : {...state},
        ),
      );
      await tester.pumpAndSettle();
      Button action(String name) => tester.widget<Button>(
        find.ancestor(of: find.text(name), matching: find.byType(Button)),
      );
      expect(action('OCR').onPressed, isNull);
      expect(action('导出日志').onPressed, isNull);
      state.addAll({'current': '', 'exporting': false});
      await tester.pump(const Duration(milliseconds: 800));
      await tester.pumpAndSettle();
      expect(action('OCR').onPressed, isNotNull);
      expect(action('导出日志').onPressed, isNotNull);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );
}
