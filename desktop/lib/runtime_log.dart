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
    return _WorkspaceSplit(
      menu: menu,
      ratio: menuRatio,
      onSave: () async {
        try {
          await widget.request({
            'action': 'appearance',
            'id': 'menuRatio',
            'value': menuRatio.value,
          });
        } catch (e) {
          if (mounted) showError(e);
        }
      },
      log: Padding(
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
                builder: (context, box) => ValueListenableBuilder<List<Data>>(
                  valueListenable: log,
                  builder: (context, entries, _) =>
                      _LogTable(entries, box.maxHeight),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _WorkspaceSplit extends StatefulWidget {
  const _WorkspaceSplit({
    required this.menu,
    required this.log,
    required this.ratio,
    required this.onSave,
  });
  final Widget menu, log;
  final ValueNotifier<int> ratio;
  final VoidCallback onSave;

  @override
  State<_WorkspaceSplit> createState() => _WorkspaceSplitState();
}

class _WorkspaceSplitState extends State<_WorkspaceSplit> {
  bool hover = false;
  double? dragHeight;
  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) {
      final available = (box.maxHeight - 12).clamp(0.0, double.infinity);
      final minHeight = (available * .4).clamp(0.0, 132.0);
      final active = hover || dragHeight != null;
      return ValueListenableBuilder<int>(
        valueListenable: widget.ratio,
        builder: (context, ratio, _) {
          final height = (available * ratio / 1000).clamp(
            minHeight,
            available - minHeight,
          );
          void finish() {
            setState(() => dragHeight = null);
            widget.onSave();
          }

          return Column(
            children: [
              SizedBox(height: height, child: widget.menu),
              MouseRegion(
                cursor: SystemMouseCursors.resizeUpDown,
                onEnter: (_) => setState(() => hover = true),
                onExit: (_) => setState(() => hover = false),
                child: GestureDetector(
                  key: const ValueKey('log-divider'),
                  behavior: HitTestBehavior.opaque,
                  onDoubleTap: () {
                    widget.ratio.value = 500;
                    widget.onSave();
                  },
                  onVerticalDragStart: (_) =>
                      setState(() => dragHeight = height),
                  onVerticalDragUpdate: (event) {
                    if (available == 0) return;
                    dragHeight = ((dragHeight ?? height) + event.delta.dy)
                        .clamp(minHeight, available - minHeight);
                    widget.ratio.value = (dragHeight! * 1000 / available)
                        .round()
                        .clamp(150, 850);
                  },
                  onVerticalDragEnd: (_) => finish(),
                  onVerticalDragCancel: () {
                    if (dragHeight != null) finish();
                  },
                  child: SizedBox(
                    height: 12,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 16),
                      child: Stack(
                        alignment: Alignment.center,
                        children: [
                          Container(
                            height: 1,
                            color: muted(context).withValues(alpha: .16),
                          ),
                          Container(
                            width: 36,
                            height: 3,
                            decoration: BoxDecoration(
                              color: active
                                  ? ink(context)
                                  : muted(context).withValues(alpha: .48),
                              borderRadius: BorderRadius.circular(2),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              Expanded(child: widget.log),
            ],
          );
        },
      );
    },
  );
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
  final focus = FocusNode();
  final menu = FlyoutController();
  // Track the actual entries. Indices move every time the 500-row buffer rolls over.
  final selected = Set<Data>.identity();
  Data? anchor;
  bool copied = false;

  void select(Data entry) {
    focus.requestFocus();
    final keys = HardwareKeyboard.instance;
    final extend = keys.isShiftPressed && anchor != null;
    setState(() {
      copied = false;
      if (!keys.isControlPressed) selected.clear();
      if (extend) {
        final first = widget.entries.indexOf(anchor!);
        final last = widget.entries.indexOf(entry);
        selected.addAll(
          widget.entries.getRange(
            first < last ? first : last,
            (first > last ? first : last) + 1,
          ),
        );
      } else {
        if (!selected.add(entry)) selected.remove(entry);
        anchor = entry;
      }
    });
  }

  void selectAll() {
    focus.requestFocus();
    setState(() {
      copied = false;
      selected.addAll(widget.entries);
      anchor = widget.entries.firstOrNull;
    });
  }

  void clearSelection() => setState(() {
    selected.clear();
    copied = false;
    anchor = null;
  });

  Future<void> copy({bool contentOnly = false}) async {
    if (selected.isEmpty) return;
    final lines = widget.entries.where(selected.contains).map((e) {
      final text = _msg(context, e['text']);
      return contentOnly
          ? text
          : [e['time'], _msg(context, levelLabel(e['level'])), text].join('\t');
    });
    try {
      await Clipboard.setData(ClipboardData(text: lines.join('\r\n')));
      if (mounted) setState(() => copied = true);
    } catch (_) {
      if (mounted)
        displayInfoBar(
          context,
          builder: (c, close) => InfoBar(
            title: Text(_msg(context, '无法复制日志')),
            severity: InfoBarSeverity.error,
            onClose: close,
          ),
        );
    }
  }

  KeyEventResult keyEvent(FocusNode node, KeyEvent event) {
    if (event is! KeyDownEvent) return KeyEventResult.ignored;
    final ctrl = HardwareKeyboard.instance.isControlPressed;
    if (ctrl && event.logicalKey == LogicalKeyboardKey.keyA) {
      selectAll();
    } else if (ctrl &&
        event.logicalKey == LogicalKeyboardKey.keyC &&
        selected.isNotEmpty) {
      copy();
    } else if (event.logicalKey == LogicalKeyboardKey.escape &&
        selected.isNotEmpty) {
      clearSelection();
    } else {
      return KeyEventResult.ignored;
    }
    return KeyEventResult.handled;
  }

  void contextMenu(Data entry, Offset point) {
    focus.requestFocus();
    if (!selected.contains(entry)) {
      setState(() {
        selected
          ..clear()
          ..add(entry);
        anchor = entry;
        copied = false;
      });
    }
    menu.showFlyout<void>(
      position: point,
      builder: (_) => MenuFlyout(
        items: [
          MenuFlyoutItem(
            leading: glyph(WindowsIcons.copy),
            text: Text(_msg(context, '复制所选行')),
            onPressed: () => copy(),
          ),
          MenuFlyoutItem(
            text: Text(_msg(context, '仅复制内容')),
            onPressed: () => copy(contentOnly: true),
          ),
          MenuFlyoutSeparator(),
          MenuFlyoutItem(text: Text(_msg(context, '全选')), onPressed: selectAll),
          MenuFlyoutItem(
            text: Text(_msg(context, '取消选择')),
            onPressed: clearSelection,
          ),
        ],
      ),
    );
  }

  String levelLabel(int level) => switch (level) {
    >= 50 => '严重',
    >= 40 => '错误',
    >= 30 => '警告',
    _ => '信息',
  };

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
    if (removed != 0 && (selected.isNotEmpty || anchor != null)) {
      final retained = widget.entries.toSet();
      selected.retainAll(retained);
      if (!retained.contains(anchor)) anchor = null;
    }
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
    focus.dispose();
    menu.dispose();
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

    final selectedCount = selected.length;
    return Focus(
      focusNode: focus,
      onKeyEvent: keyEvent,
      child: FlyoutTarget(
        controller: menu,
        child: Card(
          borderRadius: BorderRadius.circular(8),
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              SizedBox(
                height: 32,
                child: Row(
                  children: [
                    Expanded(
                      child: row(
                        '时间',
                        '等级',
                        '内容',
                        muted(context),
                        heading: true,
                      ),
                    ),
                    if (selectedCount > 0) ...[
                      Text(
                        '${_msg(context, copied ? "已复制" : "已选择")} $selectedCount',
                        style: TextStyle(fontSize: 12, color: muted(context)),
                      ),
                      gap(6),
                      Tooltip(
                        message: _msg(context, '复制所选行'),
                        child: IconButton(
                          key: const ValueKey('copy-log'),
                          icon: glyph(WindowsIcons.copy, size: 14),
                          onPressed: () => copy(),
                        ),
                      ),
                      Tooltip(
                        message: _msg(context, '取消选择'),
                        child: IconButton(
                          key: const ValueKey('clear-log-selection'),
                          icon: glyph(WindowsIcons.cancel, size: 12),
                          onPressed: clearSelection,
                        ),
                      ),
                      gap(8),
                    ],
                  ],
                ),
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
                    final level = entry['level'] as int;
                    final color = switch (level) {
                      >= 50 =>
                        dark
                            ? const Color(0xffff87ac)
                            : const Color(0xffa71745),
                      >= 40 =>
                        dark
                            ? const Color(0xffff949c)
                            : const Color(0xffbd3039),
                      >= 30 =>
                        dark
                            ? const Color(0xffffca78)
                            : const Color(0xff995500),
                      _ => ink(c),
                    };
                    final chosen = selected.contains(entry);
                    return Semantics(
                      selected: chosen,
                      child: GestureDetector(
                        behavior: HitTestBehavior.opaque,
                        onSecondaryTapUp: (d) =>
                            contextMenu(entry, d.globalPosition),
                        child: HoverButton(
                          hitTestBehavior: HitTestBehavior.opaque,
                          onPressed: () => select(entry),
                          builder: (c, states) => ColoredBox(
                            color: chosen
                                ? ink(c).withValues(alpha: dark ? .20 : .10)
                                : states.isHovered
                                ? muted(c).withValues(alpha: .07)
                                : Colors.transparent,
                            child: row(
                              entry['time'],
                              levelLabel(level),
                              entry['text'],
                              color,
                            ),
                          ),
                        ),
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
