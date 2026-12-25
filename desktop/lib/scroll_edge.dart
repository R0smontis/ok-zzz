part of 'main.dart';

class _DesktopScrollBehavior extends FluentScrollBehavior {
  const _DesktopScrollBehavior();

  @override
  Widget buildOverscrollIndicator(
    BuildContext context,
    Widget child,
    ScrollableDetails details,
  ) {
    final controller = details.controller;
    if (controller == null) return child;
    return _ScrollEdge(controller: controller, child: child);
  }
}

class _ScrollEdge extends StatefulWidget {
  const _ScrollEdge({required this.controller, required this.child});
  final ScrollController controller;
  final Widget child;

  @override
  State<_ScrollEdge> createState() => _ScrollEdgeState();
}

class _ScrollEdgeState extends State<_ScrollEdge>
    with SingleTickerProviderStateMixin {
  late final amount = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 85),
    reverseDuration: const Duration(milliseconds: 220),
  );
  AxisDirection edge = AxisDirection.up;
  Timer? release;
  double distance = 0;
  static const maxDistance = 420.0;

  @override
  void dispose() {
    release?.cancel();
    amount.dispose();
    super.dispose();
  }

  void pulse(ScrollMetrics metrics, bool pastEnd, double delta) {
    if (metrics.maxScrollExtent <= metrics.minScrollExtent) return;
    final side = pastEnd
        ? metrics.axisDirection
        : flipAxisDirection(metrics.axisDirection);
    // A mouse often reports identical steps. Treat closely spaced steps and
    // small trackpad/drag updates towards the same edge as one push.
    final pushing = edge == side && release?.isActive == true;
    final carry = pushing ? distance * .9 : 0.0;
    distance = (carry + delta.abs()).clamp(0.0, maxDistance);
    final target = .16 + .84 * Curves.easeOut.transform(distance / maxDistance);
    if (edge != side) setState(() => edge = side);
    release?.cancel();
    // A trackpad can restart the animation before its first non-zero tick
    // on every frame. Advance partway immediately when retargeting it.
    if (pushing && amount.isAnimating) {
      amount.value += (target - amount.value) * .25;
    }
    amount.animateTo(target, duration: amount.duration, curve: Curves.easeOut);
    release = Timer(const Duration(milliseconds: 105), fade);
  }

  void fade() {
    release?.cancel();
    amount.animateBack(
      0,
      duration: amount.reverseDuration,
      curve: Curves.easeOut,
    );
  }

  static bool blocked(ScrollPosition position, double delta) {
    if (!position.hasContentDimensions ||
        position.maxScrollExtent <= position.minScrollExtent) {
      return false;
    }
    final pastEnd =
        (delta > 0) != axisDirectionIsReversed(position.axisDirection);
    return pastEnd ? position.extentAfter == 0 : position.extentBefore == 0;
  }

  // A wheel tick at the limit doesn't generate an OverscrollNotification.
  // Leave it to a scrollable ancestor when that ancestor can still move.
  void wheel(PointerSignalEvent event) {
    if (event is! PointerScrollEvent || widget.controller.positions.length != 1)
      return;
    final position = widget.controller.position;
    final axis = position.axis;
    final flip =
        event.kind == PointerDeviceKind.mouse &&
        HardwareKeyboard.instance.isShiftPressed;
    final delta = (axis == Axis.vertical) != flip
        ? event.scrollDelta.dy
        : event.scrollDelta.dx;
    if (delta == 0 || !blocked(position, delta)) return;
    var parent = Scrollable.maybeOf(context, axis: axis);
    while (parent != null) {
      final ancestor = parent.position;
      if (ancestor.hasContentDimensions &&
          ancestor.maxScrollExtent > ancestor.minScrollExtent &&
          !blocked(ancestor, delta))
        return;
      parent = Scrollable.maybeOf(parent.context, axis: axis);
    }
    WidgetsBinding.instance.pointerSignalResolver.register(event, (_) {
      if (mounted)
        pulse(
          position,
          (delta > 0) != axisDirectionIsReversed(position.axisDirection),
          delta,
        );
    });
  }

  @override
  Widget build(BuildContext context) {
    return NotificationListener<ScrollNotification>(
      onNotification: (event) {
        if (event.depth != 0) return false;
        if (event is OverscrollNotification && event.dragDetails != null) {
          pulse(event.metrics, event.overscroll > 0, event.overscroll);
        } else if (event is ScrollUpdateNotification &&
            release?.isActive == true) {
          fade();
        }
        return false;
      },
      child: Listener(
        onPointerSignal: wheel,
        child: CustomPaint(
          foregroundPainter: _EdgeArc(edge, amount),
          child: widget.child,
        ),
      ),
    );
  }
}

class _EdgeArc extends CustomPainter {
  _EdgeArc(this.edge, this.amount) : super(repaint: amount);
  final AxisDirection edge;
  final Animation<double> amount;

  @override
  void paint(Canvas canvas, Size size) {
    if (amount.value == 0 || size.isEmpty) return;
    final strength = amount.value;
    final vertical = axisDirectionToAxis(edge) == Axis.vertical;
    final span = vertical ? size.width : size.height;
    final thickness = 30 * strength;
    final opacity = .48 * (strength * 4).clamp(0.0, 1.0);
    final center = switch (edge) {
      AxisDirection.up => Offset(size.width / 2, 0),
      AxisDirection.down => Offset(size.width / 2, size.height),
      AxisDirection.left => Offset(0, size.height / 2),
      AxisDirection.right => Offset(size.width, size.height / 2),
    };
    canvas.save();
    canvas.clipRect(Offset.zero & size);
    canvas.drawOval(
      Rect.fromCenter(
        center: center,
        width: vertical ? span : thickness,
        height: vertical ? thickness : span,
      ),
      Paint()..color = const Color(0xffb3b3b3).withValues(alpha: opacity),
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(_EdgeArc oldDelegate) =>
      oldDelegate.edge != edge || oldDelegate.amount != amount;
}
