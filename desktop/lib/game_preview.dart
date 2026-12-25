part of 'main.dart';

// x and y are fractions of the *remaining* travel, so the bottom-right corner
// stays anchored when the navigation pane or the window changes size.
class _PreviewLayout {
  double x = 1, y = 1, width = 340;
  bool docked = true, locked = true, open = true, boxes = false;
  static const aspect = 16 / 9, header = 32.0, minWidth = 232.0;

  void restore(Data prefs) {
    x = prefs['x'].toDouble();
    y = prefs['y'].toDouble();
    width = prefs['width'].toDouble();
    docked = prefs['docked'];
    locked = prefs['locked'];
    open = prefs['open'];
    boxes = prefs['boxes'];
  }

  Data serialize() => {
    'x': x,
    'y': y,
    'width': width,
    'locked': locked,
    'docked': docked,
    'open': open,
    'boxes': boxes,
  };

  double _limit(Rect area) => ((area.height - header) * aspect).clamp(
    0.0,
    area.width.clamp(0.0, 1000.0),
  );
  bool fits(Rect area) => _limit(area) >= minWidth;

  Rect? rect(Rect area, double logTop) {
    if (docked) {
      final available = area.bottom - logTop - header;
      final reserve = (available - minWidth / aspect).clamp(0.0, 90.0);
      final room = (available - reserve) * aspect;
      if (area.width < 460 + minWidth || room < minWidth) return null;
      final w = room.clamp(minWidth, (area.width * .38).clamp(minWidth, 448.0));
      return Rect.fromLTWH(area.right - w, logTop, w, header + w / aspect);
    }
    final w = width.clamp(minWidth, _limit(area));
    final h = header + w / aspect;
    return Rect.fromLTWH(
      area.left + x * (area.width - w),
      area.top + y * (area.height - h),
      w,
      h,
    );
  }

  void drag(Rect area, Rect current, Offset delta, bool resize) {
    docked = false;
    // Project the pointer movement onto the fixed-aspect diagonal.
    final shift = (delta.dx + delta.dy / aspect) / (1 + 1 / (aspect * aspect));
    width = (current.width + (resize ? shift : 0)).clamp(
      minWidth,
      _limit(area),
    );
    final position =
        current.topLeft - area.topLeft + (resize ? Offset.zero : delta);
    final dx = area.width - width, dy = area.height - header - width / aspect;
    if (dx > 0) x = (position.dx / dx).clamp(0.0, 1.0);
    if (dy > 0) y = (position.dy / dy).clamp(0.0, 1.0);
  }
}

class _PreviewPane extends StatelessWidget {
  const _PreviewPane({
    required this.layout,
    required this.source,
    required this.request,
    required this.onChange,
    required this.onDrag,
    required this.onEnd,
  });
  final _PreviewLayout layout;
  final (dynamic, dynamic)? source;
  final Request request;
  final ValueChanged<VoidCallback> onChange;
  final void Function(Offset delta, bool resize) onDrag;
  final VoidCallback onEnd;

  @override
  Widget build(BuildContext context) {
    final floating = !layout.docked;
    final locked = layout.locked;
    final theme = FluentTheme.of(context);
    Widget control(
      String key,
      IconData icon,
      String text,
      VoidCallback toggle,
    ) => Tooltip(
      message: _msg(context, text),
      child: SizedBox.square(
        dimension: 26,
        child: IconButton(
          key: ValueKey(key),
          icon: glyph(icon, size: 14),
          onPressed: () => onChange(toggle),
        ),
      ),
    );
    return DecoratedBox(
      key: const ValueKey('preview-pane'),
      decoration: floating
          ? BoxDecoration(
              color: theme.scaffoldBackgroundColor,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: muted(context).withValues(alpha: .30)),
              boxShadow: const [
                BoxShadow(
                  color: Color(0x32000000),
                  blurRadius: 15,
                  offset: Offset(0, 4),
                ),
              ],
            )
          : const BoxDecoration(),
      child: Stack(
        fit: StackFit.expand,
        children: [
          MouseRegion(
            cursor: locked ? MouseCursor.defer : SystemMouseCursors.move,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onPanUpdate: locked
                  ? null
                  : (event) => onDrag(event.delta, false),
              onPanEnd: locked ? null : (_) => onEnd(),
              onPanCancel: locked ? null : onEnd,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  SizedBox(
                    height: _PreviewLayout.header,
                    child: Padding(
                      padding: EdgeInsets.fromLTRB(
                        floating ? 9 : 0,
                        0,
                        floating ? 4 : 0,
                        floating ? 0 : 6,
                      ),
                      child: Row(
                        children: [
                          Expanded(
                            child: FittedBox(
                              fit: BoxFit.scaleDown,
                              alignment: Alignment.centerLeft,
                              child: Text(
                                _msg(context, '游戏预览'),
                                style: const TextStyle(
                                  fontSize: 15,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ),
                          gap(5),
                          ToggleSwitch(
                            key: const ValueKey('preview-boxes'),
                            checked: layout.boxes,
                            onChanged: (value) =>
                                onChange(() => layout.boxes = value),
                            content: Text(
                              _msg(context, '识别框'),
                              style: const TextStyle(fontSize: 13),
                            ),
                          ),
                          gap(6),
                          control(
                            'preview-lock',
                            locked ? WindowsIcons.lock : WindowsIcons.unlock,
                            locked ? '解锁位置' : '锁定位置',
                            () => layout.locked = !locked,
                          ),
                          if (floating)
                            control(
                              'preview-dock',
                              WindowsIcons.dock_right,
                              '回到日志右侧',
                              () => layout.docked = true,
                            ),
                          control(
                            'preview-hide',
                            WindowsIcons.chrome_minimize,
                            '收起游戏预览',
                            () => layout.open = false,
                          ),
                        ],
                      ),
                    ),
                  ),
                  Expanded(
                    child: source == null
                        ? const _WaitingFrame()
                        : _GamePreview(
                            key: ValueKey(source),
                            request: request,
                            boxes: layout.boxes,
                          ),
                  ),
                ],
              ),
            ),
          ),
          if (!locked)
            Positioned(
              right: 0,
              bottom: 0,
              child: MouseRegion(
                cursor: SystemMouseCursors.resizeDownRight,
                child: GestureDetector(
                  key: const ValueKey('preview-resize'),
                  behavior: HitTestBehavior.opaque,
                  onPanUpdate: (event) => onDrag(event.delta, true),
                  onPanEnd: (_) => onEnd(),
                  onPanCancel: onEnd,
                  child: Tooltip(
                    message: _msg(context, '调整预览大小'),
                    child: Container(
                      width: 26,
                      height: 26,
                      decoration: const BoxDecoration(
                        color: Color(0x99000000),
                        borderRadius: BorderRadius.only(
                          topLeft: Radius.circular(8),
                          bottomRight: Radius.circular(8),
                        ),
                      ),
                      alignment: Alignment.center,
                      child: const Icon(
                        FluentIcons.mini_expand_mirrored,
                        size: 13,
                        color: Color(0xffffffff),
                      ),
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _WaitingFrame extends StatelessWidget {
  const _WaitingFrame();
  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color: muted(context).withValues(alpha: .07),
      borderRadius: BorderRadius.circular(8),
    ),
    child: Center(
      child: Text(
        _msg(context, '等待画面'),
        style: TextStyle(color: muted(context), fontSize: 13),
      ),
    ),
  );
}

class _GamePreview extends StatefulWidget {
  const _GamePreview({super.key, required this.request, required this.boxes});
  final Request request;
  final bool boxes;

  @override
  State<_GamePreview> createState() => _GamePreviewState();
}

class _GamePreviewState extends State<_GamePreview>
    with WidgetsBindingObserver {
  Timer? timer;
  Timer? expiry;
  ui.Image? frame;
  String? displayed;
  int generation = 0;
  bool fetching = false;
  bool get visible => switch (WidgetsBinding.instance.lifecycleState) {
    AppLifecycleState.hidden ||
    AppLifecycleState.paused ||
    AppLifecycleState.detached => false,
    _ => true,
  };

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    fetch();
  }

  @override
  void didUpdateWidget(_GamePreview oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.boxes != widget.boxes) {
      generation++;
      timer?.cancel();
      fetch();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    generation++;
    timer?.cancel();
    if (visible) {
      fetch();
    } else {
      clear();
    }
  }

  void clear() {
    expiry?.cancel();
    displayed = null;
    if (frame == null) return;
    frame?.dispose();
    setState(() => frame = null);
  }

  // Schedule from completion so a slow capture cannot queue up behind commands.
  Future<void> fetch() async {
    if (fetching || !visible) return;
    fetching = true;
    final start = generation;
    bool current() => mounted && visible && start == generation;
    try {
      final data = await widget.request({
        'action': 'thumbnail',
        'boxes': widget.boxes,
      });
      if (!current()) return;
      final String? encoded = data['frame'];
      if (encoded == null) {
        // The backend explicitly invalidates sensitive, disconnected or stale frames.
        clear();
        return;
      }
      if (displayed != encoded) {
        final next = await decodeImageFromList(base64Decode(encoded));
        if (!current()) {
          next.dispose();
          return;
        }
        displayed = encoded;
        frame?.dispose();
        setState(() => frame = next);
      }
      // Keep the displayed image through one bad decode or a slow request, never indefinitely.
      expiry?.cancel();
      expiry = Timer(const Duration(seconds: 2), clear);
    } catch (_) {
      // The regular status poll reports connection failures to the user.
    } finally {
      fetching = false;
      if (mounted && visible) {
        final delay = start != generation ? 0 : (frame == null ? 250 : 125);
        timer = Timer(Duration(milliseconds: delay), fetch);
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    timer?.cancel();
    expiry?.cancel();
    frame?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => RepaintBoundary(
    child: frame == null
        ? const _WaitingFrame()
        : ClipRRect(
            borderRadius: BorderRadius.circular(8),
            child: ColoredBox(
              color: const Color(0xff17191c),
              child: RawImage(image: frame, fit: BoxFit.contain),
            ),
          ),
  );
}
