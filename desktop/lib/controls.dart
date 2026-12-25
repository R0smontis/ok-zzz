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
const _controlHeight = 34.0;

Widget commandButton(
  String label,
  VoidCallback? tap, {
  bool primary = false,
  IconData? icon,
}) {
  final child = icon == null
      ? Text(label)
      : Row(
          mainAxisSize: MainAxisSize.min,
          mainAxisAlignment: MainAxisAlignment.center,
          children: [glyph(icon, size: 14), gap(8), Text(label)],
        );
  return ConstrainedBox(
    constraints: BoxConstraints(
      minHeight: _controlHeight,
      minWidth: icon == null ? 68 : 80,
    ),
    child: primary
        ? FilledButton(onPressed: tap, child: child)
        : Button(onPressed: tap, child: child),
  );
}

Widget actionButton(
  IconData icon,
  String label,
  VoidCallback? tap, {
  bool primary = false,
}) => commandButton(label, tap, primary: primary, icon: icon);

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

Widget layout(
  String title,
  List<Widget> children, {
  Widget? commands,
  bool pinned = false,
}) {
  final header = Wrap(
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
  );
  if (!pinned) return _PageList(title, [header, gap(12), ...children]);
  return Column(
    children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 12),
        child: SizedBox(width: double.infinity, child: header),
      ),
      Expanded(child: _PageList(title, children, top: 0)),
    ],
  );
}

class _PageList extends StatefulWidget {
  final String title;
  final List<Widget> children;
  final double top;
  const _PageList(this.title, this.children, {this.top = 16});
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
    padding: EdgeInsets.fromLTRB(16, widget.top, 16, 16),
    children: widget.children,
  );
}

Future<bool> ask(
  BuildContext c,
  String title,
  String body, {
  String? confirmLabel,
}) async =>
    await _showPanel<bool>(
      context: c,
      builder: (context) => ContentDialog(
        title: Text(title),
        content: SingleChildScrollView(child: Text(body)),
        actions: [
          Button(
            onPressed: () => Navigator.pop(context, false),
            child: Text(_english(c) ? 'Cancel' : '取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(confirmLabel ?? (_english(c) ? 'Confirm' : '确认')),
          ),
        ],
      ),
    ) ??
    false;

// Measure the whole list so switching values never shifts the form.
double _choiceWidth(
  BuildContext context,
  Iterable<String> labels,
  double limit,
) {
  final style = FluentTheme.of(context).typography.body;
  final painter = TextPainter(
    textDirection: Directionality.of(context),
    textScaler: MediaQuery.textScalerOf(context),
    maxLines: 1,
  );
  var width = 88.0;
  for (final label in labels) {
    painter.text = TextSpan(text: label, style: style);
    painter.layout();
    // Button padding, chevron and a small gap before the icon.
    final needed = painter.width + 48;
    if (needed > width) width = needed;
    if (width >= limit) break;
  }
  painter.dispose();
  return ((width / 8).ceil() * 8.0).clamp(0.0, limit);
}

bool? _binaryOption(Data item) {
  bool? parse(dynamic v) => switch (v.toString().trim().toLowerCase()) {
    'yes' || 'true' || '是' || '启用' || '开' => true,
    'no' || 'false' || '否' || '禁用' || '关' => false,
    _ => null,
  };
  return parse(item['value']) ?? parse(item['label']);
}

Widget _switch(
  bool checked,
  ValueChanged<bool>? onChanged, {
  bool showState = false,
}) => Row(
  mainAxisSize: MainAxisSize.min,
  children: [
    if (showState) ...[Text(checked ? '是' : '否'), gap(10)],
    ToggleSwitch(checked: checked, onChanged: onChanged),
  ],
);

double? _formMenuWidth(BuildContext context, Iterable<List<Data>> menus) {
  final groups = menus
      .where(
        (m) =>
            m.isNotEmpty &&
            !(m.length == 2 &&
                _binaryOption(m.first) != null &&
                _binaryOption(m.last) == !_binaryOption(m.first)!),
      )
      .toList();
  if (groups.length < 2) return null;
  final labels = groups.expand((m) => m.map((e) => e['label'].toString()));
  return _choiceWidth(context, labels, 192).clamp(112.0, 192.0);
}

Widget choice(
  List<Data> items,
  dynamic value,
  ValueChanged<dynamic>? onChanged, {
  double maxWidth = 232,
  double? width,
  bool showState = false,
}) {
  final selected = items.indexWhere((e) => e['value'] == value);
  if (items.length == 2 && selected != -1) {
    final checked = _binaryOption(items[selected]);
    final other = items[1 - selected];
    if (checked != null && _binaryOption(other) == !checked) {
      return _switch(
        checked,
        onChanged == null ? null : (_) => onChanged(other['value']),
        showState: showState,
      );
    }
  }
  final placeholder = value?.toString() ?? '请选择';
  final labels = [for (final item in items) item['label'].toString()];
  return Builder(
    builder: (context) => SizedBox(
      width:
          width ??
          _choiceWidth(context, [
            ...labels,
            if (selected < 0) placeholder,
          ], maxWidth),
      height: _controlHeight,
      child: ChoiceMenu(
        labels: labels,
        selected: selected,
        placeholder: placeholder,
        onChanged: onChanged == null
            ? null
            : (i) => onChanged(items[i]['value']),
      ),
    ),
  );
}

// A tap outside dismisses the old popup and reaches the next control in the
// same gesture. A modal ComboBox barrier used to swallow that tap.
class ChoiceMenu extends StatefulWidget {
  const ChoiceMenu({
    super.key,
    required this.labels,
    required this.selected,
    required this.placeholder,
    required this.onChanged,
  });
  final List<String> labels;
  final int selected;
  final String placeholder;
  final ValueChanged<int>? onChanged;

  @override
  State<ChoiceMenu> createState() => _ChoiceMenuState();
}

class _ChoiceMenuState extends State<ChoiceMenu> {
  final button = FocusNode();
  final current = FocusNode();

  @override
  void dispose() {
    button.dispose();
    current.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = FluentTheme.of(context);
    final enabled = widget.onChanged != null && widget.labels.isNotEmpty;
    final label = widget.selected < 0
        ? widget.placeholder
        : widget.labels[widget.selected];
    final width = _choiceWidth(context, widget.labels, 360);
    final normal = material.MenuItemButton.styleFrom(
      foregroundColor: theme.typography.body!.color,
      textStyle: theme.typography.body,
      padding: EdgeInsets.zero,
      visualDensity: material.VisualDensity.standard,
      minimumSize: const Size(0, 38),
      tapTargetSize: material.MaterialTapTargetSize.shrinkWrap,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(4)),
    );
    return LayoutBuilder(
      builder: (context, box) => material.MenuAnchor(
        childFocusNode: button,
        consumeOutsideTap: false,
        onOpen: () => WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || current.context == null) return;
          current.requestFocus();
          Scrollable.ensureVisible(current.context!, alignment: .5);
        }),
        style: material.MenuStyle(
          backgroundColor: WidgetStatePropertyAll(
            theme.scaffoldBackgroundColor,
          ),
          surfaceTintColor: const WidgetStatePropertyAll(Colors.transparent),
          minimumSize: WidgetStatePropertyAll(Size(box.maxWidth, 0)),
          maximumSize: WidgetStatePropertyAll(
            Size(width < box.maxWidth ? box.maxWidth : width, 340),
          ),
          padding: const WidgetStatePropertyAll(EdgeInsets.all(4)),
          shape: WidgetStatePropertyAll(
            RoundedRectangleBorder(borderRadius: BorderRadius.circular(7)),
          ),
        ),
        menuChildren: [
          for (var i = 0; i < widget.labels.length; i++)
            material.MenuItemButton(
              focusNode: i == (widget.selected < 0 ? 0 : widget.selected)
                  ? current
                  : null,
              style: widget.selected == i
                  ? normal.copyWith(
                      backgroundColor: WidgetStatePropertyAll(
                        ink(context).withValues(alpha: .12),
                      ),
                    )
                  : normal,
              onPressed: enabled ? () => widget.onChanged!(i) : null,
              child: SizedBox(
                width: (box.maxWidth > width ? box.maxWidth : width) - 8,
                child: Row(
                  children: [
                    SizedBox(
                      width: 14,
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: widget.selected == i
                            ? Container(
                                key: const ValueKey('choice-selected-bar'),
                                height: 18,
                                width: 3,
                                decoration: BoxDecoration(
                                  color: ink(context),
                                  borderRadius: BorderRadius.circular(2),
                                ),
                              )
                            : null,
                      ),
                    ),
                    Expanded(
                      child: Text(
                        widget.labels[i],
                        textAlign: TextAlign.start,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    gap(12),
                  ],
                ),
              ),
            ),
        ],
        builder: (context, menu, _) => Semantics(
          expanded: menu.isOpen,
          child: Button(
            focusNode: button,
            onPressed: !enabled
                ? null
                : () => menu.isOpen ? menu.close() : menu.open(),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    label,
                    textAlign: TextAlign.start,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                gap(6),
                glyph(
                  WindowsIcons.chevron_down,
                  size: 10,
                  color: muted(context),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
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

class _PaneBody extends StatelessWidget {
  const _PaneBody({required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) {
      final width = context
          .dependOnInheritedWidgetOfExactType<_DesktopScope>()!
          .paneWidth;
      final inset = MediaQuery.sizeOf(context).width - box.maxWidth;
      if (width.value != inset) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (context.mounted && width.value != inset) width.value = inset;
        });
      }
      return child;
    },
  );
}

Future<T?> _showPanel<T>({
  required BuildContext context,
  required WidgetBuilder builder,
}) {
  // The navigator also covers the sidebar. Inset only the panel, not its barrier.
  final scope = context.getInheritedWidgetOfExactType<_DesktopScope>();
  final pane = scope?.paneWidth;
  final caption = scope?.showCaption == true ? _captionHeight : 0.0;
  return showDialog<T>(
    context: context,
    barrierDismissible: true,
    builder: builder,
    transitionDuration: MediaQuery.disableAnimationsOf(context)
        ? Duration.zero
        : const Duration(milliseconds: 165),
    transitionBuilder: (context, animation, secondary, child) {
      final panel = FadeTransition(
        opacity: animation.drive(CurveTween(curve: Curves.easeOut)),
        child: SlideTransition(
          position: Tween(
            begin: const Offset(0, .035),
            end: Offset.zero,
          ).chain(CurveTween(curve: Curves.easeOutCubic)).animate(animation),
          child: child,
        ),
      );
      if (pane == null) return panel;
      return ValueListenableBuilder<double>(
        valueListenable: pane,
        child: panel,
        builder: (c, inset, body) => Padding(
          key: const ValueKey('panel-inset'),
          padding: EdgeInsets.only(left: inset, top: caption),
          child: body,
        ),
      );
    },
  );
}
