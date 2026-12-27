part of 'main.dart';

class _LiveStatusBar extends StatelessWidget {
  const _LiveStatusBar(this.live, {this.docked = false, this.method = ''});
  final bool docked;
  final String method;
  final Data live;

  @override
  Widget build(BuildContext context) {
    if (!docked && live.isEmpty) return const SizedBox.shrink();
    final en = _english(context);
    final record = live['recording'] as Data?;
    final guard = live['gamepad'] as Data?;
    final waitLabel = guard == null
        ? ''
        : '${_msg(context, '手柄已暂停')} · ${_msg(context, guard['reason'])}';
    final details = <String>[];
    var elapsedLabel = '';
    var countEnd = 0;
    if (record != null) {
      String clock(num seconds) {
        final d = Duration(seconds: seconds.toInt());
        String two(int v) => v.toString().padLeft(2, '0');
        return [
          if (d.inHours > 0) two(d.inHours),
          two(d.inMinutes % 60),
          two(d.inSeconds % 60),
        ].join(':');
      }

      final total = record['duration'] ?? 0;
      final elapsed = clock(record['elapsed'] ?? 0);
      final state = _msg(context, record['state']);
      elapsedLabel = '$elapsed${total > 0 ? ' / ${clock(total)}' : ''}';
      details.add('$state  $elapsedLabel');
      void count(String key, String cn, String english) {
        if ((record[key] ?? 0) > 0) {
          details.add(en ? '${record[key]} $english' : '$cn ${record[key]}');
        }
      }

      count('video_frames', '帧数', 'frames');
      count('images', '截图', 'images');
      count('events', '事件', 'events');
      count('user_inputs', '输入', 'inputs');
      count('dropped', '丢帧', 'dropped');
      countEnd = details.length;
    }
    if (live['bagel'] is String) {
      details.add(runtimeMessage(live['bagel'], english: en));
    }
    final assistants = live['assistants'] as Data?;
    assistants?.forEach((name, state) {
      details.add(runtimeMessage('$name · $state', english: en));
    });
    if (docked) {
      final capture = live['capture'] as Data?;
      final resolution = capture == null
          ? ''
          : "${capture['width']} × ${capture['height']}";
      final idle = capture?['idleFps'] as num?;
      final rate = (capture?['fps'] as num?) ?? idle;
      final fps = rate?.toStringAsFixed(1) ?? '—';
      const digits = TextStyle(
        fontSize: 12,
        fontFeatures: [FontFeature.tabularFigures()],
      );
      Widget pair(String label, String value, {bool recording = false}) =>
          SizedBox(
            height: 22,
            child: Row(
              children: [
                if (recording) ...[
                  Icon(
                    WindowsIcons.record,
                    size: 10,
                    color: record?['state'] == '录制中'
                        ? Colors.red
                        : muted(context),
                  ),
                  gap(6),
                ],
                Expanded(
                  child: Text(
                    label,
                    style: digits.copyWith(color: muted(context)),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                gap(6),
                Text(value, style: digits),
              ],
            ),
          );
      final rows = <Widget>[
        if (guard != null) pair(waitLabel, '${guard['seconds']} s'),
        pair(
          [method, resolution].where((v) => v.isNotEmpty).join('  ·  '),
          idle == null ? '$fps FPS' : '${en ? 'Preview' : '预览'}  $fps FPS',
        ),
        if (record != null) ...[
          pair(_msg(context, record['state']), elapsedLabel, recording: true),
          if (countEnd > 1)
            SizedBox(
              height: 22,
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  for (final text in details.sublist(1, countEnd))
                    Flexible(
                      child: FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text(text, style: digits),
                      ),
                    ),
                ],
              ),
            ),
        ],
        for (final text in details.skip(countEnd))
          SizedBox(
            height: 22,
            child: Align(
              alignment: Alignment.centerLeft,
              child: Text(
                text,
                style: digits,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ),
      ];
      return LayoutBuilder(
        builder: (c, box) => Padding(
          key: const ValueKey('preview-metrics'),
          padding: const EdgeInsets.only(top: 7, left: 2, right: 2),
          child: Column(
            key: details.isEmpty && guard == null
                ? null
                : const ValueKey('live-status'),
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: rows
                .take(((box.maxHeight - 7) / 22).floor().clamp(0, rows.length))
                .toList(),
          ),
        ),
      );
    }
    if (guard != null) details.insert(0, '$waitLabel  ${guard['seconds']} s');
    if (details.isEmpty) return const SizedBox.shrink();
    final text = details.join('   ·   ');
    final theme = FluentTheme.of(context);
    return Container(
      key: const ValueKey('live-status'),
      height: 26,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: BoxDecoration(
        color: theme.scaffoldBackgroundColor,
        border: Border(
          top: BorderSide(color: muted(context).withValues(alpha: .15)),
        ),
      ),
      child: Row(
        children: [
          Icon(
            record == null ? WindowsIcons.sync : WindowsIcons.record,
            size: 11,
            color: record?['state'] == '录制中' ? Colors.red : muted(context),
          ),
          gap(8),
          Expanded(
            child: Text(
              text,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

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
    final method = status['activeCapture'] ?? status['capture'] ?? '';
    final showProgress =
        activeTask != null && activeTask['trigger'] != true && progress != null;
    return _WorkspaceSplit(
      menu: menu,
      daily: index == 3,
      live: liveStatus,
      method: method,
      ratio: menuRatio,
      preview: preview,
      request: widget.request,
      source: connected ? (status['selected'], method) : null,
      onSave: (id, value) async {
        try {
          await widget.request({
            'action': 'appearance',
            'id': id,
            'value': value,
          });
        } catch (e) {
          if (mounted) showError(e);
        }
      },
      log: (showPreview) => Column(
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
                  Expanded(
                    child: _TaskProgress(
                      activity.caption(
                        activeTask['name'],
                        paused:
                            status['paused'] == true ||
                            state(activeTask)['paused'] == true,
                      ),
                      progress,
                    ),
                  ),
                ] else
                  const Spacer(),
                if (showPreview != null)
                  tool(WindowsIcons.view, _msg(context, '展开游戏预览'), showPreview),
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
    );
  }
}

class _WorkspaceSplit extends StatefulWidget {
  const _WorkspaceSplit({
    required this.menu,
    required this.daily,
    required this.log,
    required this.ratio,
    required this.preview,
    required this.request,
    required this.source,
    required this.live,
    required this.method,
    required this.onSave,
  });
  final Widget menu;
  final bool daily;
  final Widget Function(VoidCallback? showPreview) log;
  final _PreviewLayout preview;
  final Request request;
  final (dynamic, dynamic)? source;
  final ValueNotifier<Data> live;
  final String method;
  final ValueNotifier<int> ratio;
  final void Function(String, Object) onSave;

  @override
  State<_WorkspaceSplit> createState() => _WorkspaceSplitState();
}

class _WorkspaceSplitState extends State<_WorkspaceSplit> {
  bool hover = false;
  bool previewMoved = false;
  double? dragHeight;
  void savePreview() => widget.onSave('preview', widget.preview.serialize());
  void changePreview(VoidCallback fn) {
    setState(fn);
    savePreview();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) {
      final available = (box.maxHeight - 12).clamp(0.0, double.infinity);
      final minHeight = (available * .4).clamp(0.0, 132.0);
      // Allow room for both fixed rows and a complete task row.
      final minMenu = widget.daily
          ? 196.0.clamp(minHeight, available - minHeight)
          : minHeight;
      final active = hover || dragHeight != null;
      return ValueListenableBuilder<int>(
        valueListenable: widget.ratio,
        builder: (context, ratio, _) {
          final height = (available * ratio / 1000).clamp(
            minMenu,
            available - minHeight,
          );
          void finish() {
            setState(() => dragHeight = null);
            widget.onSave('menuRatio', widget.ratio.value);
          }

          final preview = widget.preview;
          final area = Rect.fromLTRB(
            16,
            8,
            box.maxWidth - 16,
            box.maxHeight - 16,
          );
          final logTop = height + 12;
          final canShow = preview.fits(area);
          final rect = canShow && preview.open
              ? preview.rect(area, logTop)
              : null;
          final docked = rect != null && preview.docked;
          final metrics = docked && area.bottom - rect.bottom >= 30;
          final sideStatus = metrics && area.bottom - rect.bottom >= 73;
          void open() => changePreview(() {
            preview.open = true;
            if (preview.rect(area, logTop) == null) preview.docked = false;
          });
          return Stack(
            fit: StackFit.expand,
            children: [
              Column(
                children: [
                  SizedBox(height: height, child: widget.menu),
                  MouseRegion(
                    cursor: SystemMouseCursors.resizeUpDown,
                    onEnter: (_) => setState(() => hover = true),
                    onExit: (_) => setState(() => hover = false),
                    child: GestureDetector(
                      key: const ValueKey('log-divider'),
                      dragStartBehavior: DragStartBehavior.down,
                      behavior: HitTestBehavior.opaque,
                      onDoubleTap: () {
                        widget.ratio.value = 500;
                        widget.onSave('menuRatio', widget.ratio.value);
                      },
                      onVerticalDragStart: (_) =>
                          setState(() => dragHeight = height),
                      onVerticalDragUpdate: (event) {
                        if (available == 0) return;
                        dragHeight = ((dragHeight ?? height) + event.delta.dy)
                            .clamp(minMenu, available - minHeight);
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
                  Expanded(
                    child: Padding(
                      padding: EdgeInsets.fromLTRB(
                        16,
                        0,
                        16 +
                            (rect != null && preview.docked
                                ? rect.width + 14
                                : 0),
                        16,
                      ),
                      child: Column(
                        children: [
                          Expanded(
                            child: widget.log(
                              canShow && rect == null ? open : null,
                            ),
                          ),
                          if (!sideStatus)
                            ValueListenableBuilder<Data>(
                              valueListenable: widget.live,
                              builder: (context, live, _) =>
                                  _LiveStatusBar(live),
                            ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
              if (metrics)
                Positioned(
                  left: rect.left,
                  width: rect.width,
                  top: rect.bottom,
                  bottom: 16,
                  child: ValueListenableBuilder<Data>(
                    valueListenable: widget.live,
                    builder: (context, live, _) => _LiveStatusBar(
                      sideStatus ? live : {'capture': live['capture']},
                      docked: true,
                      method: widget.method,
                    ),
                  ),
                ),
              if (rect != null)
                Positioned.fromRect(
                  rect: rect,
                  child: _PreviewPane(
                    layout: preview,
                    source: widget.source,
                    request: widget.request,
                    onChange: changePreview,
                    onDrag: (delta, resize) => setState(() {
                      previewMoved = true;
                      preview.drag(
                        area,
                        preview.rect(area, logTop) ?? rect,
                        delta,
                        resize,
                      );
                    }),
                    onEnd: () {
                      if (previewMoved) savePreview();
                      previewMoved = false;
                    },
                  ),
                ),
            ],
          );
        },
      );
    },
  );
}

class _TaskProgress extends StatelessWidget {
  final String caption;
  final Data progress;
  const _TaskProgress(this.caption, this.progress);
  @override
  Widget build(BuildContext context) {
    final int total = progress['total'] ?? 0;
    final int done = progress['done'] ?? 0;
    return Row(
      mainAxisAlignment: MainAxisAlignment.end,
      children: [
        Flexible(
          flex: 2,
          child: Text(
            _msg(context, caption),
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

// Offsets include the two tab separators of a copied log line. Keep them tied
// to the record as rows move through the rolling buffer and off screen.
class _LogLine {
  _LogLine(this.fields) : text = fields.join('\t');
  final List<String> fields;
  final String text;
  late final keys = List.generate(3, (_) => GlobalKey());
  int start(int column) => switch (column) {
    0 => 0,
    1 => fields[0].length + 1,
    _ => fields[0].length + fields[1].length + 2,
  };

  TextRange get full => TextRange(start: 0, end: text.length);
  double? width;
  double height = 28;

  // Measure wrapping once per width, including for rows that haven't been
  // built yet. This keeps scrolling to the end and buffer eviction exact.
  double extent(double available, TextPainter painter) {
    if (width != available) {
      width = available;
      painter.text = TextSpan(text: fields.last, style: painter.text!.style);
      painter.layout(maxWidth: available);
      height = (painter.height + 8).clamp(28.0, double.infinity);
    }
    return height;
  }

  RenderParagraph? paragraph(int column) =>
      keys[column].currentContext?.findRenderObject() as RenderParagraph?;

  // Use actual glyph boundaries (including CJK, ligatures and surrogate pairs).
  TextRange hit(Offset point, {bool word = false}) {
    for (var i = 2; i >= 0; --i) {
      final box = paragraph(i)!;
      final local = box.globalToLocal(point);
      if (i > 0 && local.dx < 0) continue;
      final pos = box.getPositionForOffset(
        Offset(local.dx, local.dy.clamp(0.0, box.size.height - .01)),
      );
      final offset = start(i);
      if (word) {
        final range = box.getWordBoundary(pos);
        return TextRange(start: offset + range.start, end: offset + range.end);
      }
      return TextRange.collapsed(offset + pos.offset);
    }
    return const TextRange.collapsed(0);
  }
}

// A burst of long messages can be much taller than the visible short rows.
// Give the scroll position the measured total before it follows the last row.
class _LogRows extends SliverChildBuilderDelegate {
  _LogRows(super.builder, {required super.childCount, required this.height});

  final double height;

  @override
  double estimateMaxScrollOffset(
    int firstIndex,
    int lastIndex,
    double leadingScrollOffset,
    double trailingScrollOffset,
  ) => height;
}

class _LogTableState extends State<_LogTable> {
  final focus = FocusNode();
  final menu = FlyoutController();
  final lines = Map<Data, _LogLine>.identity();
  final selected = Map<Data, TextRange>.identity();
  final beforeDrag = Map<Data, TextRange>.identity();
  final controller = _WheelController(keepScrollOffset: false);
  final viewport = GlobalKey();
  final measure = TextPainter(textDirection: TextDirection.ltr);
  bool? english;
  Data? anchor;
  int anchorOffset = 0;
  bool copied = false;
  int? pointer;
  Offset? dragPoint;
  EdgeDraggingAutoScroller? autoScroll;
  PointerDownEvent? lastClick;
  int clicks = 0;

  String _logText(Data e, bool english) => english && e['translation'] != null
      ? e['translation']
      : runtimeMessage(e['text'], english: english);

  _LogLine line(Data e) => lines.putIfAbsent(
    e,
    () => _LogLine([
      e['time'],
      _msg(context, e['tag'] ?? levelLabel(e['level'])),
      _logText(e, _english(context)),
    ]),
  );

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final locale = _english(context);
    final style = DefaultTextStyle.of(context).style.copyWith(fontSize: 13);
    final scaler = MediaQuery.textScalerOf(context);
    if (english != locale) {
      endDrag();
      lines.clear();
      selected.clear();
      anchor = null;
      english = locale;
    }
    if (measure.text?.style != style || measure.textScaler != scaler) {
      measure.text = TextSpan(style: style);
      measure.textScaler = scaler;
      for (final item in lines.values) {
        item.width = null;
      }
    }
  }

  void begin(Data entry, BuildContext row, PointerDownEvent event) {
    if (event.buttons != kPrimaryButton || pointer != null) return;
    focus.requestFocus();
    final keys = HardwareKeyboard.instance;
    final ctrl = keys.isControlPressed;
    final extend = keys.isShiftPressed && anchor != null;
    final previous = lastClick;
    clicks =
        !ctrl &&
            !extend &&
            previous != null &&
            event.timeStamp - previous.timeStamp < kDoubleTapTimeout &&
            (previous.position - event.position).distance < 4
        ? clicks % 3 + 1
        : 1;
    lastClick = ctrl || extend ? null : event;
    final item = line(entry);
    final hit = item.hit(event.position, word: clicks == 2);
    pointer = event.pointer;
    dragPoint = event.position;
    autoScroll = EdgeDraggingAutoScroller(
      Scrollable.of(row),
      velocityScalar: 25,
      onScrollViewScrolled: updateDrag,
    );
    setState(() {
      copied = false;
      if (!ctrl) selected.clear();
      beforeDrag
        ..clear()
        ..addAll(selected);
      if (extend) {
        selectThrough(entry, hit.start, wholeRows: true);
        return;
      }
      if (ctrl && selected.isEmpty && anchor != null && anchor != entry) {
        selected[anchor!] = line(anchor!).full;
      }
      anchor = entry;
      anchorOffset = hit.start;
      if (ctrl) {
        if (selected.remove(entry) == null) selected[entry] = item.full;
      } else if (clicks == 3) {
        selected[entry] = item.full;
      } else if (!hit.isCollapsed) {
        selected[entry] = hit;
      }
    });
  }

  void selectThrough(Data end, int offset, {bool wholeRows = false}) {
    final a = widget.entries.indexOf(anchor!);
    final b = widget.entries.indexOf(end);
    final reverse = a > b || (a == b && anchorOffset > offset);
    final first = reverse ? b : a;
    final last = reverse ? a : b;
    selected
      ..clear()
      ..addAll(beforeDrag);
    for (int i = first; i <= last; i++) {
      final entry = widget.entries[i];
      final start = i == first && !wholeRows
          ? (reverse ? offset : anchorOffset)
          : 0;
      final finish = i == last && !wholeRows
          ? (reverse ? anchorOffset : offset)
          : line(entry).text.length;
      if (finish > start) {
        selected[entry] = TextRange(start: start, end: finish);
      }
    }
  }

  void updateDrag() {
    final point = dragPoint;
    if (point == null || anchor == null || !mounted) return;
    final box = viewport.currentContext!.findRenderObject() as RenderBox;
    final local = box.globalToLocal(point);
    final clamped = Offset(
      local.dx,
      local.dy.clamp(0.0, box.size.height - .01),
    );
    final global = box.localToGlobal(clamped);
    autoScroll!.startAutoScrollIfNecessary(
      Rect.fromCenter(center: clamped, width: 1, height: 20),
    );
    var y = clamped.dy + controller.offset;
    for (final entry in widget.entries) {
      final item = line(entry);
      y -= item.height;
      if (y >= 0 && entry != widget.entries.last) continue;
      final body = item.paragraph(2);
      if (body == null || !body.attached) return;
      final end = y > 0 ? item.text.length : item.hit(global).start;
      setState(() => selectThrough(entry, end));
      return;
    }
  }

  void endDrag() {
    autoScroll?.stopAutoScroll();
    autoScroll = null;
    beforeDrag.clear();
    pointer = null;
    dragPoint = null;
  }

  void selectAll() {
    focus.requestFocus();
    setState(() {
      copied = false;
      for (final e in widget.entries) {
        selected[e] = line(e).full;
      }
      anchor = widget.entries.firstOrNull;
      anchorOffset = 0;
    });
  }

  void clearSelection() => setState(() {
    endDrag();
    selected.clear();
    copied = false;
    anchor = null;
  });

  Future<void> copy({bool contentOnly = false}) async {
    if (selected.isEmpty) return;
    final output = <String>[];
    for (final entry in widget.entries) {
      final range = selected[entry];
      if (range == null) continue;
      final item = line(entry);
      final start = contentOnly && range.start < item.start(2)
          ? item.start(2)
          : range.start;
      if (start < range.end) output.add(item.text.substring(start, range.end));
    }
    if (output.isEmpty) return;
    try {
      await Clipboard.setData(ClipboardData(text: output.join('\r\n')));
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
    if (!selected.containsKey(entry)) {
      setState(() {
        selected
          ..clear()
          ..[entry] = line(entry).full;
        anchor = entry;
        anchorOffset = 0;
        copied = false;
      });
    }
    menu.showFlyout<void>(
      position: point,
      builder: (_) => MenuFlyout(
        items: [
          MenuFlyoutItem(
            leading: glyph(WindowsIcons.copy),
            text: Text(_msg(context, '复制所选文字')),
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
    final atEnd =
        position.extentAfter < 1 && pointer == null && selected.isEmpty;
    // Preserve the row being read when old records fall out of the buffer.
    final first = widget.entries.firstOrNull;
    final removed = first == null ? -1 : oldWidget.entries.indexOf(first);
    var removedHeight = 0.0;
    if (removed != 0) {
      final retained = widget.entries.toSet();
      for (final entry in oldWidget.entries) {
        if (retained.contains(entry)) continue;
        removedHeight += lines.remove(entry)?.height ?? 28;
        selected.remove(entry);
        beforeDrag.remove(entry);
        if (anchor == entry) {
          anchor = null;
          endDrag();
        }
      }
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
              : (offset - removedHeight).clamp(
                  0.0,
                  controller.position.maxScrollExtent,
                ),
        );
      }
    });
  }

  @override
  void dispose() {
    endDrag();
    measure.dispose();
    focus.dispose();
    menu.dispose();
    controller.dispose();
    super.dispose();
  }

  Widget cell(Data entry, int column, TextStyle style) {
    final item = line(entry);
    final value = item.fields[column];
    final range = selected[entry];
    final offset = item.start(column);
    final start = ((range?.start ?? 0) - offset).clamp(0, value.length);
    final end = ((range?.end ?? 0) - offset).clamp(0, value.length);
    return Text.rich(
      start == end
          ? TextSpan(text: value)
          : TextSpan(
              children: [
                TextSpan(text: value.substring(0, start)),
                TextSpan(
                  text: value.substring(start, end),
                  style: TextStyle(
                    backgroundColor: ink(context).withValues(alpha: .28),
                  ),
                ),
                TextSpan(text: value.substring(end)),
              ],
            ),
      key: item.keys[column],
      style: style,
    );
  }

  @override
  Widget build(BuildContext context) {
    final dark = FluentTheme.of(context).brightness == Brightness.dark;
    Widget row({Data? entry, Color? color}) {
      final style = TextStyle(
        fontSize: 13,
        color: muted(context),
        fontWeight: entry == null ? FontWeight.w600 : FontWeight.normal,
      );
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: Row(
          children: [
            SizedBox(
              width: 96,
              child: entry == null
                  ? Text(_msg(context, '时间'), style: style)
                  : cell(entry, 0, style),
            ),
            SizedBox(
              width: 66,
              child: entry == null
                  ? Text(_msg(context, '等级'), style: style)
                  : cell(entry, 1, style.copyWith(color: color)),
            ),
            Expanded(
              child: entry == null
                  ? Text(_msg(context, '内容'), style: style)
                  : cell(entry, 2, const TextStyle(fontSize: 13)),
            ),
          ],
        ),
      );
    }

    final selectedCount = selected.length;
    final wholeRows = selected.entries.every(
      (e) => e.value == line(e.key).full,
    );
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
                    Expanded(child: row()),
                    if (selectedCount > 0) ...[
                      if (wholeRows || copied)
                        Text(
                          wholeRows
                              ? '${_msg(context, copied ? "已复制" : "已选择")} $selectedCount'
                              : _msg(context, '已复制'),
                          style: TextStyle(fontSize: 12, color: muted(context)),
                        ),
                      gap(6),
                      Tooltip(
                        message: _msg(context, '复制所选文字'),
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
                child: LayoutBuilder(
                  builder: (c, constraints) {
                    const paddingAndLabels = 32.0 + 96 + 66;
                    final width = (constraints.maxWidth - paddingAndLabels)
                        .clamp(1.0, double.infinity);
                    var height = 0.0;
                    for (final entry in widget.entries) {
                      height += line(entry).extent(width, measure);
                    }
                    return Listener(
                      key: viewport,
                      onPointerMove: (event) {
                        if (event.pointer != pointer) return;
                        if (lastClick != null &&
                            (event.position - lastClick!.position).distance < 2)
                          return;
                        lastClick = null;
                        dragPoint = event.position;
                        updateDrag();
                      },
                      onPointerUp: (e) {
                        if (e.pointer == pointer) setState(endDrag);
                      },
                      onPointerCancel: (e) {
                        if (e.pointer == pointer) setState(endDrag);
                      },
                      child: ListView.custom(
                        controller: controller,
                        padding: EdgeInsets.zero,
                        semanticChildCount: widget.entries.length,
                        itemExtentBuilder: (i, _) => i >= widget.entries.length
                            ? null
                            : line(widget.entries[i]).height,
                        childrenDelegate: _LogRows(
                          (c, i) {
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
                              _ when entry['tag'] == '完成' =>
                                dark
                                    ? const Color(0xff72d9aa)
                                    : const Color(0xff08774d),
                              _
                                  when entry['tag'] == '跳过' ||
                                      entry['tag'] == '重试' =>
                                dark
                                    ? const Color(0xffffca78)
                                    : const Color(0xff925700),
                              _ when entry['tag'] == null => muted(c),
                              _ => ink(c),
                            };
                            return Semantics(
                              selected: selected.containsKey(entry),
                              child: MouseRegion(
                                cursor: SystemMouseCursors.text,
                                child: GestureDetector(
                                  behavior: HitTestBehavior.opaque,
                                  onSecondaryTapUp: (d) =>
                                      contextMenu(entry, d.globalPosition),
                                  child: Listener(
                                    behavior: HitTestBehavior.opaque,
                                    onPointerDown: (e) => begin(entry, c, e),
                                    child: row(entry: entry, color: color),
                                  ),
                                ),
                              ),
                            );
                          },
                          childCount: widget.entries.length,
                          height: height,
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
