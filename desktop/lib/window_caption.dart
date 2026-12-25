part of 'main.dart';

const _captionHeight = 36.0;

class _WindowCaption extends StatefulWidget {
  const _WindowCaption();
  @override
  State<_WindowCaption> createState() => _WindowCaptionState();
}

class _WindowCaptionState extends State<_WindowCaption>
    with WidgetsBindingObserver {
  bool covered = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final next = ModalRoute.isCurrentOf(context) == false;
    if (next != covered) {
      covered = next;
      unawaited(channel.invokeMethod<void>('captionCovered', covered));
    }
  }

  static const channel = MethodChannel('ok_zzz/window');
  bool maximized = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    didChangeMetrics();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeMetrics() async {
    final value = await channel.invokeMethod<bool>('isMaximized') ?? false;
    if (mounted && maximized != value) setState(() => maximized = value);
  }

  @override
  Widget build(BuildContext context) {
    final theme = FluentTheme.of(context);
    final en = _english(context);
    Widget button(String command, IconData icon, String label) {
      return Semantics(
        label: label,
        button: true,
        child: HoverButton(
          key: ValueKey('window-$command'),
          onPressed: () => channel.invokeMethod<void>(command),
          builder: (c, states) {
            final hot = states.isHovered || states.isPressed;
            final close = hot && command == 'close';
            return ColoredBox(
              color: close
                  ? const Color(0xffc42b1c)
                  : hot
                  ? muted(
                      context,
                    ).withValues(alpha: states.isPressed ? .20 : .12)
                  : Colors.transparent,
              child: SizedBox(
                width: 46,
                height: _captionHeight,
                child: Center(
                  child: glyph(
                    icon,
                    size: 10,
                    color: close ? Colors.white : null,
                  ),
                ),
              ),
            );
          },
        ),
      );
    }

    return ColoredBox(
      key: const ValueKey('window-caption'),
      color: theme.scaffoldBackgroundColor,
      child: Row(
        children: [
          gap(14),
          const SizedBox.square(
            dimension: 19,
            child: FittedBox(child: BrandMark()),
          ),
          gap(9),
          const Text(
            'ok-zzz',
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
          ),
          const Spacer(),
          button(
            'minimize',
            WindowsIcons.chrome_minimize,
            en ? 'Minimize' : '最小化',
          ),
          button(
            'maximize',
            maximized
                ? WindowsIcons.chrome_restore
                : WindowsIcons.chrome_maximize,
            maximized ? (en ? 'Restore' : '还原') : (en ? 'Maximize' : '最大化'),
          ),
          button('close', WindowsIcons.chrome_close, en ? 'Close' : '关闭'),
        ],
      ),
    );
  }
}
