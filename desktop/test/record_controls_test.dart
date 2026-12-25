import 'dart:convert';

import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';

const each = 'reset_plan_times_each_run';
const daily = 'daily_reset_plan_times';

Data flag(String key, bool value) => {
  'key': key,
  'label': key == 'loop' ? '循环执行' : key,
  'value': value,
  'default': false,
};

Future<List<Data>> openEditor(
  WidgetTester tester, {
  String app = 'charge_plan',
  bool everyRun = true,
  bool everyDay = true,
  List<Data> plans = const [],
}) async {
  final charge = app == 'charge_plan';
  final calls = <Data>[];
  await tester.pumpWidget(
    FluentApp(
      home: Editor(
        task: {
          'id': charge ? 'App_ChargePlan' : 'App_LostVoid',
          'app': app,
          'name': charge ? '体力刷本' : '迷失之地',
          'fields': <Data>[
            if (charge) ...[
              flag(daily, everyDay),
              flag('loop', true),
              flag(each, everyRun),
            ],
            if (plans.isNotEmpty)
              {
                'key': 'plan_list',
                'label': '刷本计划',
                'type': 'charge_plans',
                'value': jsonEncode(plans),
                'default': '[]',
              },
          ],
        },
        scope: 'task',
        periods: ['today', if (!charge) 'week'],
        canReset: true,
        onDone: (_) {},
        request: (message) async {
          calls.add(message);
          return {};
        },
      ),
    ),
  );
  await tester.pumpAndSettle();
  return calls;
}

Future<void> tap(WidgetTester tester, String label) async {
  await tester.tap(find.text(label).hitTestable());
  await tester.pumpAndSettle();
}

Future<void> selectPolicy(WidgetTester tester, String label) async {
  await tester.tap(find.byType(ChoiceMenu));
  await tester.pumpAndSettle();
  await tap(tester, label);
  expect(find.text(label).hitTestable(), findsOneWidget);
}

void main() {
  testWidgets('Legacy double reset uses per-run priority and preserves loop', (
    tester,
  ) async {
    final calls = await openEditor(tester);
    expect(find.text('每次运行').hitTestable(), findsOneWidget);
    expect(find.text('计划次数重置'), findsOneWidget);
    expect(find.text('本地记录'), findsNothing);
    expect(
      tester.widget<ToggleSwitch>(find.byType(ToggleSwitch)).checked,
      isTrue,
    );
    await selectPolicy(tester, '每日刷新');
    expect(find.text('重置今日'), findsOneWidget);
    expect(find.text('重置次数'), findsNothing);
    await selectPolicy(tester, '仅手动');
    expect(find.text('重置今日'), findsNothing);
    await tap(tester, '重置次数');
    expect(find.textContaining('「体力刷本」的计划次数'), findsOneWidget);
    await tap(tester, '取消');
    expect(calls.map((m) => m['values']), [
      {daily: true, each: false},
      {daily: false, each: false},
    ]);
    calls.clear();
    expect(find.text('已重置计划次数'), findsNothing);
    await tap(tester, '重置次数');
    await tap(tester, '确认');
    expect(calls.single, {
      'action': 'resetToday',
      'id': 'charge_plan',
      'confirmed': true,
    });
    expect(find.text('已重置计划次数'), findsOneWidget);
    expect(find.text('保存'), findsNothing);
  });

  testWidgets('Daily and per-run policies save complementary flags', (
    tester,
  ) async {
    final calls = await openEditor(tester, everyDay: false);
    await selectPolicy(tester, '每日刷新');
    expect(find.text('保存'), findsNothing);
    expect(calls.single['values'], {daily: true, each: false});
    await tester.pumpWidget(const SizedBox());
    final reverse = await openEditor(tester, everyRun: false);
    await selectPolicy(tester, '每次运行');
    expect(find.text('重置今日'), findsNothing);
    expect(find.text('保存'), findsNothing);
    expect(reverse.single['values'], {daily: false, each: true});
  });

  testWidgets('Saving an edited plan cannot undo a confirmed reset', (
    tester,
  ) async {
    final plan = <String, dynamic>{
      'mission_type_name': '代理人技能',
      'plan_times': 5,
      'run_times': 2,
      'fallback_single_runs': 1,
    };
    final calls = await openEditor(
      tester,
      everyRun: false,
      everyDay: false,
      plans: [
        {...plan, 'mission_type_name': '基础材料'},
        plan,
      ],
    );
    await tap(tester, '重置次数');
    await tap(tester, '确认');
    await tester.tap(find.byIcon(WindowsIcons.delete).first);
    await tester.pumpAndSettle();
    expect(calls.map((m) => m['action']), ['resetToday', 'save']);
    expect(jsonDecode(calls.last['values']['plan_list']), [
      {...plan, 'run_times': 0, 'fallback_single_runs': 0},
    ]);
  });

  testWidgets('Daily and weekly actions target the requested record only', (
    tester,
  ) async {
    final calls = await openEditor(tester, app: 'lost_void');
    for (final (label, target, action, feedback) in [
      ('重置今日', '今天的本地记录', 'resetToday', '已重置今日状态'),
      ('重置本周', '本周的本地记录', 'resetWeek', '已重置本周状态'),
    ]) {
      await tap(tester, label);
      expect(find.textContaining(target), findsOneWidget);
      expect(calls, isEmpty);
      await tap(tester, '确认');
      expect(calls.single, {
        'action': action,
        'id': 'lost_void',
        'confirmed': true,
      });
      expect(find.text(feedback), findsOneWidget);
      calls.clear();
    }
  });
}
