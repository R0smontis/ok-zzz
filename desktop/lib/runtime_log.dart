part of 'main.dart';

// Use the normal scrollable for touch, keyboard, scrollbar and edge propagation.
// Coalesce discrete wheel ticks without queuing one animation per tick.
class _WheelController extends ScrollController {
  _WheelController({super.keepScrollOffset});

  @override
  ScrollPosition createScrollPosition(
    ScrollPhysics physics,
    ScrollContext context,
    ScrollPosition? oldPosition,
  ) => _WheelPosition(
    physics: physics,
    context: context,
    oldPosition: oldPosition,
    keepScrollOffset: keepScrollOffset,
  );
}

class _WheelPosition extends ScrollPositionWithSingleContext {
  _WheelPosition({
    required super.physics,
    required super.context,
    super.oldPosition,
    super.keepScrollOffset,
  });
  double? target;

  @override
  void pointerScroll(double delta) {
    if (delta.abs() < 12 ||
        WidgetsBinding
            .instance
            .platformDispatcher
            .accessibilityFeatures
            .disableAnimations) {
      target = null;
      super.pointerScroll(delta);
      return;
    }
    final previous = target ?? pixels;
    final start = (previous - pixels) * delta < 0 ? pixels : previous;
    final end = (start + delta)
        .clamp(minScrollExtent, maxScrollExtent)
        .toDouble();
    target = end;
    animateTo(
      end,
      duration: const Duration(milliseconds: 125),
      curve: Curves.easeOutCubic,
    ).whenComplete(() {
      if (target == end) target = null;
    });
  }
}

extension Workspace on _Shell {
  Widget workspace(Widget menu) {
    final activeTask = tasks
        .where((t) => t['id'] == status['current'])
        .firstOrNull;
    final progress = status['progress'] as Data?;
    final showProgress =
        activeTask != null && activeTask['trigger'] != true && progress != null;
    return Column(
      children: [
        Expanded(child: menu),
        Expanded(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                SizedBox(
                  height: 26,
                  child: Row(
                    children: [
                      Text(
                        _msg(context, '运行日志'),
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (showProgress) ...[
                        gap(18),
                        Expanded(child: _TaskProgress(activeTask, progress)),
                      ],
                    ],
                  ),
                ),
                gap(6),
                Expanded(
                  child: LayoutBuilder(
                    builder: (context, box) =>
                        ValueListenableBuilder<List<Data>>(
                          valueListenable: log,
                          builder: (context, entries, _) =>
                              _LogTable(entries, box.maxHeight),
                        ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _TaskProgress extends StatelessWidget {
  final Data task, progress;
  const _TaskProgress(this.task, this.progress);
  @override
  Widget build(BuildContext context) {
    final int total = progress['total'] ?? 0;
    final int done = progress['done'] ?? 0;
    return Row(
      mainAxisAlignment: MainAxisAlignment.end,
      children: [
        Flexible(
          child: Text(
            _msg(context, task['name']),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(color: muted(context), fontSize: 13),
          ),
        ),
        gap(12),
        Flexible(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 260),
            child: ProgressBar(
              key: const ValueKey('task-progress'),
              value: total > 0 ? (done / total * 100).clamp(0.0, 100.0) : null,
            ),
          ),
        ),
        if (total > 0) ...[
          gap(10),
          Text('$done / $total', style: const TextStyle(fontSize: 13)),
        ],
      ],
    );
  }
}

class _LogTable extends StatefulWidget {
  const _LogTable(this.entries, this.height);
  final double height;
  final List<Data> entries;

  @override
  State<_LogTable> createState() => _LogTableState();
}

class _LogTableState extends State<_LogTable> {
  static const rowHeight = 28.0;
  final controller = _WheelController(keepScrollOffset: false);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && controller.hasClients)
        controller.jumpTo(controller.position.maxScrollExtent);
    });
  }

  @override
  void didUpdateWidget(_LogTable oldWidget) {
    super.didUpdateWidget(oldWidget);
    final resized = oldWidget.height != widget.height;
    if ((!resized && oldWidget.entries == widget.entries) ||
        !controller.hasClients)
      return;
    final position = controller.position;
    final atEnd = position.extentAfter < 1;
    // Preserve the row being read when old records fall out of the buffer.
    final first = widget.entries.firstOrNull;
    final removed = first == null ? 0 : oldWidget.entries.indexOf(first);
    final offset = position.pixels;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !controller.hasClients) return;
      if (atEnd) {
        final end = controller.position.maxScrollExtent;
        if (end == offset) return;
        if (resized ||
            end - offset > controller.position.viewportDimension ||
            MediaQuery.disableAnimationsOf(context)) {
          controller.jumpTo(end);
        } else {
          controller.animateTo(
            end,
            duration: const Duration(milliseconds: 110),
            curve: Curves.easeOutCubic,
          );
        }
      } else if (removed != 0) {
        controller.jumpTo(
          removed < 0
              ? 0
              : (offset - removed * rowHeight).clamp(
                  0.0,
                  controller.position.maxScrollExtent,
                ),
        );
      }
    });
  }

  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final dark = FluentTheme.of(context).brightness == Brightness.dark;
    Widget row(
      String time,
      String level,
      String text,
      Color color, {
      bool heading = false,
    }) {
      final style = TextStyle(
        fontSize: 13,
        color: muted(context),
        fontWeight: heading ? FontWeight.w600 : FontWeight.normal,
      );
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: Row(
          children: [
            SizedBox(
              width: 96,
              child: Text(heading ? _msg(context, time) : time, style: style),
            ),
            SizedBox(
              width: 66,
              child: Text(
                _msg(context, level),
                style: style.copyWith(color: color),
              ),
            ),
            Expanded(
              child: heading
                  ? Text(_msg(context, text), style: style)
                  : Tooltip(
                      message: runtimeMessage(
                        text,
                        english: !_english(context),
                      ),
                      child: Text(
                        _msg(context, text),
                        style: const TextStyle(fontSize: 13),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
            ),
          ],
        ),
      );
    }

    return Card(
      borderRadius: BorderRadius.circular(8),
      padding: EdgeInsets.zero,
      child: Column(
        children: [
          SizedBox(
            height: 32,
            child: row('时间', '等级', '内容', muted(context), heading: true),
          ),
          const Divider(),
          Expanded(
            child: ListView.builder(
              controller: controller,
              padding: EdgeInsets.zero,
              itemExtent: rowHeight,
              itemCount: widget.entries.length,
              itemBuilder: (c, i) {
                final entry = widget.entries[i];
                final (label, color) = switch (entry['level'] as int) {
                  >= 50 => (
                    '严重',
                    dark ? const Color(0xffff87ac) : const Color(0xffa71745),
                  ),
                  >= 40 => (
                    '错误',
                    dark ? const Color(0xffff949c) : const Color(0xffbd3039),
                  ),
                  >= 30 => (
                    '警告',
                    dark ? const Color(0xffffca78) : const Color(0xff995500),
                  ),
                  _ => ('信息', ink(c)),
                };
                return row(entry['time'], label, entry['text'], color);
              },
            ),
          ),
        ],
      ),
    );
  }
}
