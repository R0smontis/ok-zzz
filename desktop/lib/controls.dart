part of 'main.dart';

Widget gap(double size) => SizedBox(width: size, height: size);
Color muted(BuildContext c) => FluentTheme.of(c).brightness == Brightness.dark
    ? const Color(0xffbdc5ce)
    : const Color(0xff58616b);
Color ink(BuildContext c) => FluentTheme.of(c).brightness == Brightness.dark
    ? const Color(0xff75c7ff)
    : const Color(0xff0067c0);

class BrandMark extends StatelessWidget {
  const BrandMark({super.key});
  @override
  Widget build(BuildContext context) => Container(
    width: 34,
    height: 34,
    decoration: BoxDecoration(
      borderRadius: BorderRadius.circular(9),
      gradient: const LinearGradient(
        colors: [Color(0xff16ceae), Color(0xff007f7a)],
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
      ),
    ),
    child: const Center(
      child: Text(
        'Z',
        style: TextStyle(
          fontSize: 23,
          fontWeight: FontWeight.w900,
          color: Colors.white,
          fontStyle: FontStyle.italic,
        ),
      ),
    ),
  );
}

Widget glyph(IconData icon, {double size = 16, Color? color}) =>
    WindowsIcon(icon, size: size, color: color);
Widget tool(IconData icon, String label, VoidCallback? onTap) => Tooltip(
  message: label,
  child: IconButton(icon: glyph(icon), onPressed: onTap),
);
Widget actionButton(
  IconData icon,
  String label,
  VoidCallback? tap, {
  bool primary = false,
}) {
  final child = Row(
    mainAxisSize: MainAxisSize.min,
    children: [glyph(icon, size: 14), gap(8), Text(label)],
  );
  return ConstrainedBox(
    constraints: const BoxConstraints(minHeight: 32, minWidth: 76),
    child: primary
        ? FilledButton(onPressed: tap, child: child)
        : Button(onPressed: tap, child: child),
  );
}

class Status extends StatelessWidget {
  final String label;
  final bool ready;
  const Status(this.label, this.ready, {super.key});
  @override
  Widget build(BuildContext context) => Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      Container(
        width: 8,
        height: 8,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: ready ? const Color(0xff0aae78) : muted(context),
        ),
      ),
      gap(8),
      Text(label, style: TextStyle(fontSize: 13, color: muted(context))),
    ],
  );
}

class Panel extends StatelessWidget {
  final List<Widget> children;
  final double padding;
  const Panel(this.children, {this.padding = 10, super.key});
  @override
  Widget build(BuildContext context) => Card(
    borderRadius: BorderRadius.circular(8),
    padding: EdgeInsets.all(padding),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: children,
    ),
  );
}

Widget group(String label) => Padding(
  padding: const EdgeInsets.only(top: 16, bottom: 10),
  child: Text(
    label,
    style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
  ),
);

Widget line(IconData icon, String name, {Widget? end, String? detail}) =>
    Builder(
      builder: (c) => Row(
        children: [
          glyph(icon, size: 16),
          gap(12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  name,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w500,
                  ),
                ),
                if (detail != null && detail.isNotEmpty) ...[
                  gap(4),
                  Text(
                    detail,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 12, color: muted(c)),
                  ),
                ],
              ],
            ),
          ),
          if (end != null) ...[gap(10), end],
        ],
      ),
    );

Widget layout(String title, List<Widget> children, {Widget? commands}) =>
    _PageList(title, [
      Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        runSpacing: 12,
        spacing: 15,
        children: [
          Text(
            title,
            style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
          ),
          if (commands != null) commands,
        ],
      ),
      gap(12),
      ...children,
    ]);

class _PageList extends StatefulWidget {
  final String title;
  final List<Widget> children;
  const _PageList(this.title, this.children);
  @override
  State<_PageList> createState() => _PageListState();
}

class _PageListState extends State<_PageList> {
  final controller = _WheelController();
  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListView(
    key: PageStorageKey(widget.title),
    controller: controller,
    padding: const EdgeInsets.all(16),
    children: widget.children,
  );
}

Future<bool> ask(BuildContext c, String title, String body) async =>
    await showDialog<bool>(
      context: c,
      builder: (context) => ContentDialog(
        title: Text(title),
        content: SingleChildScrollView(child: Text(body)),
        actions: [
          Button(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('确认'),
          ),
        ],
      ),
    ) ??
    false;

Widget choice(
  List<Data> items,
  dynamic value,
  ValueChanged<dynamic>? onChanged, {
  double width = 210,
}) {
  final selected = items.indexWhere((e) => e['value'] == value);
  return SizedBox(
    width: width,
    child: ComboBox<int>(
      isExpanded: true,
      popupConstraints: const BoxConstraints(maxHeight: 340),
      placeholder: Text(
        value?.toString() ?? '请选择',
        overflow: TextOverflow.ellipsis,
      ),
      value: selected == -1 ? null : selected,
      items: [
        for (int i = 0; i < items.length; i++)
          ComboBoxItem(
            value: i,
            child: Text(
              items[i]['label'].toString(),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
      ],
      onChanged: onChanged == null
          ? null
          : (i) {
              if (i != null) onChanged(items[i]['value']);
            },
    ),
  );
}

Data field(Data item, String key) =>
    rows(item['fields']).firstWhere((f) => f['key'] == key, orElse: () => {});
Widget spacing(Iterable<Widget> children, {double space = 8}) => Column(
  crossAxisAlignment: CrossAxisAlignment.stretch,
  children: [
    for (final w in children)
      Padding(
        padding: EdgeInsets.only(bottom: space),
        child: w,
      ),
  ],
);
