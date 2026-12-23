import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';

import 'widget_test.dart' show daily, fixture, full;

void main() {
  late Data model;
  late List<Data> calls;

  Future<void> openDaily(WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    model = fixture();
    calls = [];
    model['daily'] = <String, dynamic>{'咖啡店': 'coffee'};
    model['dailyReset'] = <String, dynamic>{'咖啡店': 'coffee'};
    final task = rows(model['tasks']).firstWhere((t) => t['id'] == daily);
    rows(task['fields']).addAll([
      {'key': '启动游戏', 'value': true},
      {'key': '关闭游戏', 'value': false},
    ]);
    model['dailyDetails'] = <String, dynamic>{
      'coffee': <Data>[
        {
          'key': 'transport_point',
          'label': '传送点',
          'value': 'city',
          'choices': <Data>[
            {'value': 'city', 'label': '六分街'},
          ],
        },
        {'key': 'run_charge_plan_afterwards', 'value': true},
      ],
    };
    final coffee = <String, dynamic>{
      'id': 'coffee',
      'app': 'coffee',
      'name': '咖啡店',
      'fields': <Data>[
        {
          'key': 'run_charge_plan_afterwards',
          'label': '完成后执行体力计划',
          'value': false,
          'default': false,
        },
      ],
    };
    Future<Data> request(Data message) async {
      if (message['action'] == 'init') return model;
      if (message['action'] == 'status') return {...model['status'] as Data};
      calls.add(message);
      if (message['action'] == 'editor') return coffee;
      if (message['action'] == 'save') {
        expect(message['id'], daily);
        expect(message['scope'], 'task');
        for (final entry in (message['values'] as Data).entries) {
          field(task, entry.key)['value'] = entry.value;
        }
      }
      return model;
    }

    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    await tester.tap(find.text('一条龙日常').first);
    await tester.pumpAndSettle();
  }

  Finder keyed(String key) => find.byKey(ValueKey(key));

  testWidgets('Launch and close are independent of selection and order', (
    tester,
  ) async {
    await openDaily(tester);
    expect(find.text('结束后'), findsNothing);
    expect(find.text('传送点  六分街'), findsOneWidget);
    expect(find.text('接着刷本'), findsOneWidget);
    await tester.tap(find.text('启动游戏'));
    await tester.pumpAndSettle();
    await tester.tap(keyed('daily-check-关闭游戏'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('全选'));
    await tester.pumpAndSettle();
    expect(calls.map((m) => m['values']), [
      {'启动游戏': false},
      {'关闭游戏': true},
      {
        '执行顺序': ['邮件', '咖啡店'],
        '启用应用': ['邮件', '咖啡店'],
      },
    ]);
    expect(tester.widget<Checkbox>(keyed('daily-check-启动游戏')).checked, isFalse);
    expect(tester.widget<Checkbox>(keyed('daily-check-关闭游戏')).checked, isTrue);
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

  testWidgets('Daily selection follows drag order in both directions', (
    tester,
  ) async {
    await openDaily(tester);
    const initial = ['邮件', '咖啡店'];
    const reversed = ['咖啡店', '邮件'];
    void saved(List<String> order, List<String> enabled) {
      expect(calls.single['action'], 'save');
      expect(calls.single['values'], {'执行顺序': order, '启用应用': enabled});
      expect(find.text('已选 ${enabled.length} / 2'), findsOneWidget);
      calls.clear();
    }

    await tester.tap(keyed('daily-check-咖啡店'));
    await tester.pumpAndSettle();
    saved(initial, initial);
    final handle = keyed('daily-drag-邮件');
    final delta =
        tester.getCenter(keyed('daily-drag-咖啡店')) - tester.getCenter(handle);
    Future<void> drag(Offset distance) async {
      final gesture = await tester.startGesture(tester.getCenter(handle));
      for (var i = 0; i < 5; i++) {
        await gesture.moveBy(distance / 5);
        await tester.pump(const Duration(milliseconds: 40));
      }
      await gesture.up();
      await tester.pumpAndSettle();
    }

    await drag(delta);
    saved(reversed, reversed);
    await tester.tap(find.text('取消全选'));
    await tester.pumpAndSettle();
    saved(reversed, []);
    expect(
      tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
      isNull,
    );
    await tester.tap(find.text('全选'));
    await tester.pumpAndSettle();
    saved(reversed, reversed);
    expect(
      tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
      isNotNull,
    );
    await drag(-delta);
    saved(initial, initial);
    await tester.tap(find.text('邮件'));
    await tester.pumpAndSettle();
    saved(initial, ['咖啡店']);
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

  testWidgets('Daily row actions stay separate and lock while running', (
    tester,
  ) async {
    await openDaily(tester);
    tester.view.physicalSize = const Size(586, 920);
    await tester.pumpAndSettle();
    for (final target in [
      find.text('咖啡店'),
      keyed('daily-row-咖啡店'),
      keyed('daily-edit-咖啡店'),
    ]) {
      await tester.tap(target);
      await tester.pumpAndSettle();
      expect(calls.single, {'action': 'editor', 'id': 'coffee'});
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      calls.clear();
    }
    expect(find.text('重置今日'), findsNothing);
    await tester.tap(find.text('咖啡店'));
    await tester.pumpAndSettle();
    expect(calls.removeLast()['action'], 'editor');
    await tester.tap(keyed('reset-coffee-today'));
    await tester.pumpAndSettle();
    expect(find.textContaining('当前账号「咖啡店」'), findsOneWidget);
    await tester.tap(find.text('取消').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(calls, isEmpty);

    model['status']['current'] = daily;
    model['status']['states'][daily] = {'enabled': true, 'running': true};
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    final check = tester.widget<Checkbox>(keyed('daily-check-咖啡店'));
    final drag = tester.widget<ReorderableDragStartListener>(
      keyed('daily-drag-咖啡店'),
    );
    expect(check.onChanged, isNull);
    expect(drag.enabled, isFalse);
    await tester.tap(find.text('咖啡店'));
    await tester.tap(find.text('全选'));
    await tester.pumpAndSettle();
    expect(calls, isEmpty);
    tester.view.physicalSize = const Size(586, 442);
    await tester.pumpAndSettle();
    expect(find.text('运行日志').hitTestable(), findsOneWidget);
    expect(keyed('daily-check-邮件').hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  }, skip: full);
}
