import 'dart:async';

import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';

import 'widget_test.dart' show fixture, full;

void main() {
  final pane = find.byKey(const ValueKey('preview-pane'));
  final resize = find.byKey(const ValueKey('preview-resize'));
  late Data model;
  late List<Data> frames, saves;
  Completer<Data>? pending;
  Future<Data> request(Data msg) async {
    switch (msg['action']) {
      case 'init':
        return model;
      case 'thumbnail':
        frames.add(msg);
        return pending?.future ??
            Future.value(<String, dynamic>{'frame': null});
      case 'appearance':
        model['appearance'][msg['id']] = msg['value'];
        saves.add(msg);
        return {};
      default:
        return {...model['status'] as Data};
    }
  }

  Future<void> open(WidgetTester tester) async {
    tester.view.physicalSize = const Size(1200, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    frames = [];
    saves = [];
    model = fixture();
    model['status']['connected'] = true;
    await tester.pumpWidget(DesktopApp(request: request));
    await tester.pumpAndSettle();
  }

  Future<void> tap(WidgetTester tester, String action) async {
    await tester.tap(find.byKey(ValueKey('preview-$action')));
    await tester.pumpAndSettle();
  }

  testWidgets(
    'Preview moves within the right pane, keeps 16:9, locks and restores across starts',
    (tester) async {
      await open(tester);
      final initial = tester.getRect(pane);
      final divider = find.byKey(const ValueKey('log-divider'));
      expect(initial.top, greaterThan(tester.getCenter(divider).dy));
      expect(resize, findsNothing);
      await tester.drag(pane, const Offset(-80, -130));
      await tester.pumpAndSettle();
      expect(tester.getRect(pane), initial);
      expect(saves, isEmpty);
      await tap(tester, 'lock');
      final start = await tester.startGesture(tester.getCenter(pane));
      await start.moveBy(const Offset(-40, -45));
      await start.moveBy(const Offset(-140, -180));
      await start.moveBy(const Offset(-30, -55));
      await start.up();
      await tester.pumpAndSettle();
      final moved = tester.getRect(pane);
      expect(moved.left, lessThan(initial.left - 150));
      expect(moved.top, lessThan(initial.top - 200));
      expect(saves.length, 2);
      await tester.drag(resize, const Offset(115, 60));
      await tester.pumpAndSettle();
      final sized = tester.getRect(pane);
      expect(sized.width, greaterThan(moved.width));
      expect(sized.width / (sized.height - 32), closeTo(16 / 9, .001));
      await tap(tester, 'boxes');
      expect(frames.last['boxes'], isTrue);
      await tap(tester, 'lock');
      expect(resize, findsNothing);
      final saved = model['appearance']['preview'] as Data;
      expect(saved['locked'], isTrue);
      expect(saved['docked'], isFalse);
      expect(saved['boxes'], isTrue);
      expect(saved['width'], closeTo(sized.width, .001));
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(DesktopApp(request: request));
      await tester.pumpAndSettle();
      expect(tester.getRect(pane), sized);
      await tester.tap(find.text('一条龙日常').first);
      await tester.pumpAndSettle();
      expect(tester.getRect(pane), sized);
      tester.view.physicalSize = const Size(586, 442);
      await tester.pumpAndSettle();
      expect(
        tester.getRect(pane).left,
        greaterThanOrEqualTo(tester.getRect(divider).left),
      );
      expect(tester.getRect(pane).right, lessThan(586));
      expect(tester.getRect(pane).bottom, lessThan(442));
      tester.view.physicalSize = const Size(1200, 800);
      await tester.pumpAndSettle();
      expect(tester.getRect(pane), sized);
      await tap(tester, 'dock');
      expect(tester.getRect(pane), initial);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );

  testWidgets(
    'Hidden previews and stale responses stop fetching and leave logs available',
    (tester) async {
      pending = Completer<Data>();
      await open(tester);
      await tester.pump(const Duration(seconds: 2));
      expect(frames.length, 1);
      expect(frames.single['boxes'], isFalse);
      await tap(tester, 'hide');
      expect(pane, findsNothing);
      pending!.complete({'frame': 'expired'});
      pending = null;
      await tester.pump(const Duration(seconds: 1));
      expect(frames.length, 1);
      expect(find.text('运行日志').hitTestable(), findsOneWidget);
      await tester.tap(find.byTooltip('展开游戏预览'));
      await tester.pumpAndSettle();
      expect(pane, findsOneWidget);
      expect(frames.length, greaterThan(1));
      model['status']['connected'] = false;
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      expect(pane, findsNothing);
      final count = frames.length;
      await tester.pump(const Duration(seconds: 1));
      expect(frames.length, count);
      await tester.pumpWidget(const SizedBox());
    },
    skip: full,
  );
}
