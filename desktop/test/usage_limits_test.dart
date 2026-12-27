import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ok_zzz/channel.dart';
import 'package:ok_zzz/main.dart';

void main() {
  testWidgets('随便观的用量控件保留零额度和每轮上限', (tester) async {
    await tester.pumpWidget(
      FluentApp(
        home: Editor(
          task: {
            'app': 'suibian_temple',
            'id': 'App_SuibianTemple',
            'name': '随便观',
            'fields': <Data>[
              {
                'key': 'good_goods_quantity_limit',
                'label': '好物铺每轮兑换上限',
                'default': 0,
                'value': 0,
                'min': 0,
                'max': 300,
              },
            ],
          },
          scope: 'task',
          request: (_) async => <String, dynamic>{},
        ),
      ),
    );
    await tester.pumpAndSettle();
    final box = tester.widget<NumberBox<int>>(find.byType(NumberBox<int>));
    expect(box.value, 0);
    expect(box.min, 0);
    expect(box.max, 300);
  });
}
