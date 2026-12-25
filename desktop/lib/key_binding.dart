part of 'main.dart';

class _KeyBinding extends StatefulWidget {
  const _KeyBinding(this.value, this.changed, this.capture);
  final ValueChanged<bool>? capture;
  final String value;
  final ValueChanged<String> changed;

  @override
  State<_KeyBinding> createState() => _KeyBindingState();
}

class _KeyBindingState extends State<_KeyBinding> with WidgetsBindingObserver {
  final node = FocusNode();
  bool listening = false;
  static const mouse = {
    1: 'mouse_left',
    2: 'mouse_right',
    4: 'mouse_middle',
    8: 'mouse_x1',
    16: 'mouse_x2',
  };
  static final names = {
    LogicalKeyboardKey.shiftLeft: 'shift',
    LogicalKeyboardKey.shiftRight: 'shift_r',
    LogicalKeyboardKey.controlLeft: 'ctrl',
    LogicalKeyboardKey.controlRight: 'ctrl_r',
    LogicalKeyboardKey.altLeft: 'alt',
    LogicalKeyboardKey.altRight: 'alt_r',
    LogicalKeyboardKey.enter: 'enter',
    LogicalKeyboardKey.numpadEnter: 'enter',
    LogicalKeyboardKey.space: 'space',
    LogicalKeyboardKey.tab: 'tab',
    LogicalKeyboardKey.backspace: 'backspace',
    LogicalKeyboardKey.delete: 'delete',
    LogicalKeyboardKey.insert: 'insert',
    LogicalKeyboardKey.capsLock: 'caps_lock',
    LogicalKeyboardKey.home: 'home',
    LogicalKeyboardKey.end: 'end',
    LogicalKeyboardKey.pageUp: 'page_up',
    LogicalKeyboardKey.pageDown: 'page_down',
    LogicalKeyboardKey.arrowUp: 'up',
    LogicalKeyboardKey.arrowDown: 'down',
    LogicalKeyboardKey.arrowLeft: 'left',
    LogicalKeyboardKey.arrowRight: 'right',
    LogicalKeyboardKey.numpadAdd: '+',
    LogicalKeyboardKey.numpadSubtract: '-',
    LogicalKeyboardKey.numpadDivide: '/',
    LogicalKeyboardKey.numpadMultiply: '*',
    LogicalKeyboardKey.numpadDecimal: '.',
  };
  String? binding(LogicalKeyboardKey key) {
    if (names.containsKey(key)) return names[key];
    final id = key.keyId;
    final digit = id - LogicalKeyboardKey.numpad0.keyId;
    if (digit >= 0 && digit <= 9) return 'numpad_$digit';
    final label = key.keyLabel.toLowerCase();
    if (label.length == 1 || RegExp(r'^f(?:[1-9]|1[0-9]|20)$').hasMatch(label))
      return label;
    return null;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) end();
  }

  void end([String? value]) {
    if (!listening) return;
    setState(() => listening = false);
    widget.capture?.call(false);
    node.unfocus();
    if (value != null) widget.changed(value);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (listening) widget.capture?.call(false);
    node.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final en = _english(context);
    final label = const {
      'mouse_left': '鼠标左键',
      'mouse_right': '鼠标右键',
      'mouse_middle': '鼠标中键',
      'mouse_x1': '鼠标侧键 1',
      'mouse_x2': '鼠标侧键 2',
      'space': '空格',
      'up': '↑',
      'down': '↓',
      'left': '←',
      'right': '→',
    }[widget.value];
    final value = !en && label != null
        ? label
        : widget.value
              .replaceAll('_', ' ')
              .split(' ')
              .map((s) => s.isEmpty ? '' : s[0].toUpperCase() + s.substring(1))
              .join(' ');
    return Focus(
      focusNode: node,
      skipTraversal: true,
      onFocusChange: (focused) {
        if (!focused) end();
      },
      onKeyEvent: (_, event) {
        if (!listening) return KeyEventResult.ignored;
        if (event is KeyDownEvent) {
          if (event.logicalKey == LogicalKeyboardKey.escape) {
            end();
          } else {
            final key = binding(event.logicalKey);
            if (key != null) end(key);
          }
        }
        return KeyEventResult.handled;
      },
      child: TapRegion(
        onTapOutside: listening ? (_) => end() : null,
        child: SizedBox(
          width: 170,
          height: _controlHeight,
          child: listening
              ? Listener(
                  behavior: HitTestBehavior.opaque,
                  onPointerDown: (e) {
                    final key = mouse[e.buttons];
                    if (key != null) end(key);
                  },
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: ink(context).withValues(alpha: .08),
                      border: Border.all(color: ink(context)),
                      borderRadius: BorderRadius.circular(5),
                    ),
                    child: Center(
                      child: Text(
                        en ? 'Press a key' : '请按键',
                        style: TextStyle(color: ink(context)),
                      ),
                    ),
                  ),
                )
              : Button(
                  onPressed: () {
                    setState(() => listening = true);
                    widget.capture?.call(true);
                    node.requestFocus();
                  },
                  child: Text(value),
                ),
        ),
      ),
    );
  }
}
