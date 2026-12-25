import 'dart:ui' show PointerDeviceKind;

import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';

import 'widget_test.dart' show daily, fixture, full;

void main() {
  late Data model;
  late List<Data> calls;

  Future<void> openDaily(
    WidgetTester tester, {
    void Function(Data)? prepare,
  }) async {
    tester.view.physicalSize = const Size(1100, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    model = fixture();
    calls = [];
    model['daily'] = <String, dynamic>{'咖啡店': 'coffee'};
    model['dailyReset'] = <String, dynamic>{'咖啡店': 'coffee', '邮件': 'email'};
    final task = rows(model['tasks']).firstWhere((t) => t['id'] == daily);
    rows(task['fields']).addAll([
      {'key': '启动游戏', 'value': true},
      {'key': '关闭游戏', 'value': false},
      {'key': '已移除应用', 'value': <String>[]},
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
        if (message['scope'] == 'app') {
          expect(message['id'], 'coffee');
          for (final entry in (message['values'] as Data).entries) {
            field(coffee, entry.key)['value'] = entry.value;
          }
          return {'savedTask': coffee};
        }
        expect(message['id'], daily);
        expect(message['scope'], 'task');
        for (final entry in (message['values'] as Data).entries) {
          field(task, entry.key)['value'] = entry.value;
        }
      }
      return model;
    }

    prepare?.call(task);
    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
    await tester.tap(find.text('序列任务').first);
    await tester.pumpAndSettle();
  }

  Finder keyed(String key) => find.byKey(ValueKey(key));

  Future<void> rightClick(WidgetTester tester, Finder finder) async {
    await tester.tap(finder, buttons: 2, kind: PointerDeviceKind.mouse);
    await tester.pumpAndSettle();
  }

  Future<void> action(WidgetTester tester, String name, String command) async {
    await rightClick(tester, keyed('daily-row-$name'));
    expect(find.byType(MenuFlyout), findsOneWidget);
    await tester.tap(find.text(command).hitTestable());
    await tester.pumpAndSettle();
  }

  testWidgets('Daily commands are scoped to editable daily item headers', (
    tester,
  ) async {
    await openDaily(tester);
    for (final target in [
      keyed('daily-check-启动游戏'),
      keyed('daily-check-关闭游戏'),
      find.text('已选 1 个任务'),
      find.text('运行日志'),
    ]) {
      await rightClick(tester, target);
      expect(find.text('单独运行'), findsNothing);
    }
    await rightClick(tester, keyed('daily-row-邮件'));
    expect(find.text('展开选项'), findsNothing);
    expect(find.text('复制任务'), findsNothing);
    expect(find.text('重命名任务'), findsNothing);
    final items = tester
        .widget<MenuFlyout>(find.byType(MenuFlyout))
        .items
        .whereType<MenuFlyoutItem>();
    for (final item in items) {
      expect(
        item.onPressed == null,
        ['上移', '置顶'].contains((item.text as Text).data),
      );
    }
    await tester.tap(find.text('从此处运行'));
    await tester.pumpAndSettle();
    expect(calls.single, {
      'action': 'start',
      'id': daily,
      'confirmed': true,
      'mode': 'from',
      'name': '邮件',
    });
    calls.clear();
    await action(tester, '咖啡店', '单独运行');
    expect(calls.single, {
      'action': 'start',
      'id': daily,
      'confirmed': true,
      'mode': 'single',
      'name': '咖啡店',
    });
    expect(find.text('已选 1 个任务'), findsOneWidget);
    await tester.tap(find.text('任务').first);
    await tester.pumpAndSettle();
    await rightClick(tester, find.text('体力刷本').first);
    expect(find.byType(MenuFlyout), findsNothing);
    await tester.tap(find.text('常驻助手').first);
    await tester.pumpAndSettle();
    await rightClick(tester, find.text('自动战斗').first);
    expect(find.byType(MenuFlyout), findsNothing);
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

  testWidgets(
    'Daily menu edits, reorders, removes and restores without changing settings',
    (tester) async {
      await openDaily(tester);
      await action(tester, '咖啡店', '展开选项');
      expect(keyed('daily-form-coffee'), findsOneWidget);
      await action(tester, '咖啡店', '收起选项');
      expect(keyed('daily-form-coffee'), findsNothing);
      await action(tester, '咖啡店', '启用任务');
      expect(find.text('已选 2 个任务'), findsOneWidget);
      for (final cmd in ['上移', '下移', '置顶', '置底']) {
        await action(tester, '咖啡店', cmd);
        final names = ['上移', '置顶'].contains(cmd)
            ? ['咖啡店', '邮件']
            : ['邮件', '咖啡店'];
        expect(calls.last['values'], {'执行顺序': names, '启用应用': names});
      }
      await action(tester, '咖啡店', '禁用任务');
      expect(find.text('已选 1 个任务'), findsOneWidget);
      await action(tester, '邮件', '删除任务');
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(keyed('daily-row-邮件'), findsOneWidget);
      await action(tester, '邮件', '删除任务');
      await tester.tap(find.text('删除'));
      await tester.pumpAndSettle();
      expect(keyed('daily-row-邮件'), findsNothing);
      expect(calls.last['values'], {
        '执行顺序': ['咖啡店'],
        '启用应用': [],
        '已移除应用': ['邮件'],
      });
      await tester.tap(keyed('daily-add'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('邮件'));
      await tester.pumpAndSettle();
      expect(keyed('daily-row-邮件'), findsOneWidget);
      expect(calls.last['values'], {
        '执行顺序': ['咖啡店', '邮件'],
        '启用应用': [],
        '已移除应用': [],
      });
      expect(keyed('daily-add'), findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets(
    'Moving an expanded row keeps the autosaved controls attached to the task',
    (tester) async {
      await openDaily(tester);
      await tester.tap(keyed('daily-row-咖啡店'));
      await tester.pumpAndSettle();
      final toggle = find.descendant(
        of: keyed('daily-form-coffee'),
        matching: find.byType(ToggleSwitch),
      );
      await tester.tap(toggle);
      await tester.pumpAndSettle();
      expect(tester.widget<ToggleSwitch>(toggle).checked, isTrue);
      await action(tester, '咖啡店', '置顶');
      expect(tester.widget<ToggleSwitch>(toggle).checked, isTrue);
      await tester.tap(keyed('daily-row-咖啡店'));
      await tester.pumpAndSettle();
      expect(calls.singleWhere((call) => call['scope'] == 'app')['values'], {
        'run_charge_plan_afterwards': true,
      });
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets('Last daily item can be added back on a narrow window', (
    tester,
  ) async {
    await openDaily(tester);
    for (final name in ['邮件', '咖啡店']) {
      await action(tester, name, '删除任务');
      await tester.tap(find.text('删除'));
      await tester.pumpAndSettle();
    }
    tester.view.physicalSize = const Size(586, 442);
    await tester.pumpAndSettle();
    expect(find.text('已选 0 个任务'), findsOneWidget);
    expect(keyed('daily-check-启动游戏').hitTestable(), findsOneWidget);
    expect(keyed('daily-check-关闭游戏').hitTestable(), findsOneWidget);
    await tester.tap(keyed('daily-add'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('咖啡店'));
    await tester.pumpAndSettle();
    expect(keyed('daily-row-咖啡店').hitTestable(), findsOneWidget);
    expect(find.text('已选 0 个任务'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

  testWidgets(
    'Scrolled daily fields start at the label edge and show digits immediately',
    (tester) async {
      await openDaily(
        tester,
        prepare: (task) {
          final names = [for (var i = 0; i < 16; i++) '示例$i', '体力刷本', '邮件'];
          field(task, '执行顺序')['value'] = names;
          field(task, '启用应用')['choices'] = <Data>[
            for (final n in names) {'value': n},
          ];
          model['daily']['体力刷本'] = 'charge_plan';
          final shared = rows(
            model['tasks'],
          ).firstWhere((t) => t['app'] == 'charge_plan');
          shared['fields'] = <Data>[
            {'key': 'count', 'label': '每日次数', 'value': 99, 'default': 1},
            {'key': 'interval', 'label': '间隔秒', 'value': 0.15, 'default': 0.1},
          ];
        },
      );
      await tester.drag(find.text('示例2'), const Offset(0, -900));
      await tester.pumpAndSettle();
      final row = keyed('daily-row-体力刷本');
      expect(row.hitTestable(), findsOneWidget);
      await tester.tap(row);
      await tester.pump();
      expect(calls, isEmpty);
      final fields = find.descendant(
        of: keyed('daily-form-charge_plan'),
        matching: find.byType(EditableText),
      );
      expect(
        tester.widgetList<EditableText>(fields).map((e) => e.controller.text),
        ['99', '0.15'],
      );
      final positions = find.descendant(
        of: keyed('daily-form-charge_plan'),
        matching: find.byType(Scrollable),
      );
      for (var i = 0; i < 8; i++) {
        expect(
          tester
              .stateList<ScrollableState>(positions)
              .map((s) => s.position.pixels),
          [0.0, 0.0],
        );
        await tester.pump(const Duration(milliseconds: 16));
      }
      await tester.pumpAndSettle();
      for (final width in [1100.0, 586.0]) {
        tester.view.physicalSize = Size(width, 760);
        await tester.pumpAndSettle();
        final start = tester.getTopLeft(find.text('体力刷本')).dx;
        expect(keyed('inline-panel-charge_plan'), findsNothing);
        expect(find.text('保存'), findsNothing);
        expect(tester.getTopLeft(find.text('每日次数')).dx, start);
        expect(tester.getTopLeft(find.text('间隔秒')).dx, start);
      }
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets('A coalesced pointer move still resizes the daily list', (
    tester,
  ) async {
    await openDaily(tester);
    final divider = keyed('log-divider');
    final start = tester.getCenter(divider);
    final drag = await tester.startGesture(
      start,
      kind: PointerDeviceKind.mouse,
    );
    await drag.moveBy(const Offset(0, 130));
    await drag.up();
    await tester.pumpAndSettle();
    expect(tester.getCenter(divider).dy, closeTo(start.dy + 130, 1));
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

  testWidgets('Daily controls stay still throughout a divider drag', (
    tester,
  ) async {
    await openDaily(tester);
    expect(keyed('daily-edit-邮件'), findsNothing);
    final keys = ['daily-check-启动游戏', 'daily-drag-邮件', 'daily-edit-咖啡店'];
    final positions = [for (final key in keys) tester.getCenter(keyed(key))];
    final divider = keyed('log-divider');
    final origin = tester.getCenter(divider);
    final close = keyed('daily-check-关闭游戏');
    final offset = origin - tester.getCenter(close);
    expect(tester.getCenter(close).dy, greaterThan(positions.last.dy));
    expect(positions.first.dy, lessThan(positions[1].dy));
    final drag = await tester.startGesture(origin);
    for (var i = 0; i < 12; i++) {
      await drag.moveBy(const Offset(0, -10));
      await tester.pump(const Duration(milliseconds: 16));
      expect(tester.getCenter(divider) - tester.getCenter(close), offset);
      for (final (index, key) in keys.indexed) {
        expect(tester.getCenter(keyed(key)), positions[index], reason: key);
      }
    }
    expect(tester.getCenter(divider).dy, lessThan(origin.dy - 80));
    await drag.up();
    await tester.pumpAndSettle();
    await tester.tap(keyed('daily-edit-咖啡店'));
    await tester.pumpAndSettle();
    expect(find.byType(ContentDialog), findsNothing);
    final toggle = find.byType(ToggleSwitch).first;
    await tester.ensureVisible(toggle);
    await tester.pumpAndSettle();
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(find.text('取消'), findsNothing);
    expect(find.byType(ContentDialog), findsNothing);
    expect(calls.singleWhere((call) => call['action'] == 'save')['values'], {
      'run_charge_plan_afterwards': true,
    });
    await tester.pumpWidget(const SizedBox());
  }, skip: full);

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
      expect(find.text('已选 ${enabled.length} 个任务'), findsOneWidget);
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
      await tester.tap(keyed('daily-row-咖啡店'));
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
    await tester.tap(keyed('daily-row-咖啡店'));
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
    await rightClick(tester, keyed('daily-row-咖啡店'));
    expect(find.byType(MenuFlyout), findsNothing);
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
