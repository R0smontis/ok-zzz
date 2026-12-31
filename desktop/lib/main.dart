import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui show Image;

import 'package:file_selector/file_selector.dart';
import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter/gestures.dart'
    show
        DragStartBehavior,
        PointerDeviceKind,
        PointerScrollEvent,
        PointerSignalEvent,
        kDoubleTapTimeout,
        kPrimaryButton;
import 'package:material_ui/material_ui.dart'
    as material
    show
        MenuAnchor,
        MenuItemButton,
        MenuStyle,
        MaterialTapTargetSize,
        VisualDensity;
import 'package:flutter/rendering.dart' show RenderParagraph;
import 'package:flutter/services.dart'
    show
        MethodChannel,
        MissingPluginException,
        PlatformException,
        Clipboard,
        ClipboardData,
        HardwareKeyboard,
        LogicalKeyboardKey,
        KeyDownEvent,
        KeyEvent;

import 'channel.dart';

part 'controls.dart';
part 'scroll_edge.dart';
part 'window_caption.dart';
part 'pages.dart';
part 'guide.dart';
part 'daily.dart';
part 'runtime_log.dart';
part 'game_preview.dart';
part 'activity_log.dart';
part 'messages.dart';
part 'editor.dart';
part 'record_controls.dart';
part 'settings.dart';
part 'first_setup.dart';
part 'key_binding.dart';

const _dialogTheme = ContentDialogThemeData(
  titleStyle: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
);

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(
    DesktopApp(request: Engine().request, showCaption: Platform.isWindows),
  );
}

class DesktopApp extends StatefulWidget {
  final Request request;
  final bool showCaption;
  const DesktopApp({
    super.key,
    required this.request,
    this.showCaption = false,
  });
  @override
  State<DesktopApp> createState() => _DesktopApp();
}

class _DesktopApp extends State<DesktopApp> {
  String theme = 'Auto', language = 'Auto';

  final paneWidth = ValueNotifier<double>(0);
  @override
  void dispose() {
    paneWidth.dispose();
    super.dispose();
  }

  void setAppearance(Data prefs) {
    if (!mounted || (prefs['theme'] == theme && prefs['language'] == language))
      return;
    setState(() {
      theme = prefs['theme'] ?? 'Auto';
      language = prefs['language'] ?? 'Auto';
    });
    if (Platform.isWindows &&
        Platform.environment.containsKey('OKZZZ_UI_PORT')) {
      unawaited(
        const MethodChannel(
          'ok_zzz/window',
        ).invokeMethod<void>('theme', theme == 'Auto' ? null : theme == 'Dark'),
      );
    }
  }

  @override
  Widget build(BuildContext context) => FluentApp(
    debugShowCheckedModeBanner: false,
    scrollBehavior: const _DesktopScrollBehavior(),
    title: 'ok-zzz',
    locale: language == 'Auto'
        ? null
        : Locale(language.split('_').first, language.split('_').last),
    themeMode: switch (theme) {
      'Light' => ThemeMode.light,
      'Dark' => ThemeMode.dark,
      _ => ThemeMode.system,
    },
    theme: FluentThemeData(
      dialogTheme: _dialogTheme,
      scaffoldBackgroundColor: const Color(0xfff6f6f6),
      navigationPaneTheme: const NavigationPaneThemeData(
        backgroundColor: Color(0xfff6f6f6),
      ),
      accentColor: Colors.blue,
      fastAnimationDuration: const Duration(milliseconds: 130),
      mediumAnimationDuration: const Duration(milliseconds: 160),
      slowAnimationDuration: const Duration(milliseconds: 190),
      fontFamily: 'Microsoft YaHei UI',
    ),
    darkTheme: FluentThemeData(
      dialogTheme: _dialogTheme,
      scaffoldBackgroundColor: const Color(0xff282828),
      navigationPaneTheme: const NavigationPaneThemeData(
        backgroundColor: Color(0xff282828),
      ),
      brightness: Brightness.dark,
      accentColor: Colors.blue,
      fastAnimationDuration: const Duration(milliseconds: 130),
      mediumAnimationDuration: const Duration(milliseconds: 160),
      slowAnimationDuration: const Duration(milliseconds: 190),
      fontFamily: 'Microsoft YaHei UI',
    ),
    builder: (context, child) => _DesktopScope(
      paneWidth,
      (language == 'Auto' ? Platform.localeName : language).startsWith('en'),
      showCaption: widget.showCaption,
      child: child!,
    ),
    home: Column(
      children: [
        if (widget.showCaption) const _WindowCaption(),
        Expanded(
          child: Shell(request: widget.request, onAppearance: setAppearance),
        ),
      ],
    ),
  );
}

class Shell extends StatefulWidget {
  final Request request;
  final ValueChanged<Data> onAppearance;
  const Shell({super.key, required this.request, required this.onAppearance});
  @override
  State<Shell> createState() => _Shell();
}

class _Shell extends State<Shell> {
  Data model = {}, status = {};
  int index = 0;
  bool? paneExpanded;
  String? updateTarget;
  void selectUpdate(dynamic version) => setState(() => updateTarget = version);
  String error = '';
  bool busy = false, polling = false;
  final preview = _PreviewLayout();
  final expandedTasks = <String>{};
  final dailyEditors = <String, ({FutureOr<Data> data, EditorDraft draft})>{};
  final dailyMenu = FlyoutController();
  final restoreMenu = FlyoutController();
  final menuRatio = ValueNotifier<int>(500);
  final paneAnchor = GlobalKey();
  final indicatorTop = ValueNotifier<double?>(null);
  final activity = ActivityLog();
  final log = ValueNotifier<List<Data>>([]);
  final liveStatus = ValueNotifier<Data>({});
  String lastLiveStatus = '{}';
  String? lastStatus;
  Timer? timer;
  List<Data> get tasks => rows(model['tasks']);
  List<Data> get settings => rows(model['settings']);
  Data get daily => tasks.firstWhere((t) => t['id'] == 'OneDragonDailyTask');
  Data state(Data t) => status['states'][t['id']] ?? <String, dynamic>{};
  bool get active => status['paused'] == false;
  bool get starting => status['starting'] == true;
  bool get connected => status['connected'] == true;
  bool get locked => busy || starting || active;

  @override
  void initState() {
    super.initState();
    load();
    timer = Timer.periodic(const Duration(milliseconds: 750), (_) => poll());
  }

  @override
  void dispose() {
    timer?.cancel();
    dailyMenu.dispose();
    restoreMenu.dispose();
    menuRatio.dispose();
    indicatorTop.dispose();
    log.dispose();
    liveStatus.dispose();
    super.dispose();
  }

  Future<Data> taskRequest(Data message) => widget.request(
    message['action'] == 'save' && message['scope'] != 'routes'
        ? {...message, 'partial': true}
        : message,
  );

  void savedTask(Data? result) {
    if (!mounted || result == null) return;
    final saved = result['savedTask'] as Data?;
    if (saved == null) {
      if (result.containsKey('tasks')) update(result);
      return;
    }
    setState(() {
      final app = saved['app'];
      for (final t in tasks) {
        if (t['id'] == saved['id']) t['fields'] = saved['fields'];
      }
      if (app is String && app.isNotEmpty) {
        (model['dailyDetails'] ??= <String, dynamic>{})[app] = saved['fields'];
      }
    });
  }

  void update(Data response) {
    if (!mounted) return;
    if (Platform.isWindows && response['notification'] is String) {
      unawaited(notifyWindows(_msg(context, response['notification'])));
    }
    if (model.isEmpty && response['firstSetup'] != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) firstSetup(response['firstSetup'] == 'admin');
      });
    }
    if (model.isEmpty && response['appearance']?['preview'] is Data) {
      preview.restore(response['appearance']['preview']);
    }
    if (model.isEmpty && response['appearance']?['menuRatio'] is int) {
      menuRatio.value = response['appearance']['menuRatio'];
    }
    if (response['appearance'] != null)
      widget.onAppearance(response['appearance']);
    final next = response['status'] as Data? ?? response;
    final live = next['liveStatus'] as Data? ?? const <String, dynamic>{};
    final liveKey = jsonEncode(live);
    if (liveKey != lastLiveStatus) {
      lastLiveStatus = liveKey;
      liveStatus.value = live;
    }
    final prior = (activity.task, activity.step);
    final current = next['current'] as String? ?? '';
    if (current.isNotEmpty) activity.changeTask(current);
    final added = activity.format(
      rows(response['logs']),
      connected: next['connected'] == true,
    );
    // The final batch can carry the previous task's last result.
    if (current.isEmpty) activity.changeTask('');
    if (added.isNotEmpty) {
      final all = [...log.value, ...added];
      log.value = all.length > 500 ? all.sublist(all.length - 500) : all;
    }
    // Skip rebuilding all navigation and task widgets on idle status polls.
    final snapshot = next.containsKey('frame')
        ? null
        : jsonEncode(
            Map.of(next)
              ..remove('logs')
              ..remove('notification')
              ..remove('liveStatus'),
          );
    if (!response.containsKey('tasks') &&
        snapshot != null &&
        lastStatus == snapshot &&
        prior == (activity.task, activity.step) &&
        !added.any((e) => e['assistant'] == true))
      return;
    lastStatus = snapshot;
    setState(() {
      if (response.containsKey('tasks')) {
        model = response;
        status = response['status'];
        if (Platform.isWindows &&
            Platform.environment.containsKey('OKZZZ_UI_PORT')) {
          final basic = settings
              .where((s) => s['id'] == 'Basic Options')
              .firstOrNull;
          final tray = rows(basic?['fields']).any(
            (f) =>
                f['key'] == 'Minimize Window to System Tray when Closing' &&
                f['value'] == true,
          );
          unawaited(
            const MethodChannel(
              'ok_zzz/window',
            ).invokeMethod<void>('tray', tray),
          );
        }
      } else {
        status = response;
      }
    });
  }

  Future<void> notifyWindows(String message) async {
    try {
      await _WindowCaptionState.channel.invokeMethod<void>('notify', message);
    } on MissingPluginException {
      // The Windows runner may still be from an earlier source build.
    } on PlatformException catch (e) {
      debugPrint('Windows notification failed: $e');
    }
  }

  String message(Object e) => e is FormatException ? e.message : e.toString();
  void showError(Object e) {
    if (mounted) setState(() => error = message(e));
  }

  Future<void> poll() async {
    if (!mounted || model.isEmpty || busy || polling) return;
    polling = true;
    try {
      update(await widget.request({'action': 'status', 'preview': index == 4}));
    } on SocketException {
      timer?.cancel();
      if (mounted) setState(() => error = '已与任务引擎断开连接');
    } catch (e) {
      if (mounted) setState(() => error = message(e));
    } finally {
      polling = false;
    }
  }

  void expandTask(String id, bool expanded) => setState(() {
    if (expanded) {
      expandedTasks.add(id);
    } else {
      expandedTasks.remove(id);
    }
  });

  void setDailyEditor(String name, FutureOr<Data>? options) => setState(() {
    if (options == null) {
      dailyEditors.remove(name);
    } else {
      dailyEditors[name] = (data: options, draft: EditorDraft());
    }
  });

  Future<void> load() => command('init');
  Future<void> command(String action, {String? id, Data? args}) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = '';
    });
    try {
      update(await widget.request({'action': action, 'id': id, ...?args}));
    } catch (e) {
      if (mounted) setState(() => error = message(e));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> taskAction(
    Data task,
    String action, {
    String? mode,
    String? name,
  }) async {
    final alert = task['alert'];
    if (action == 'start' && alert != null && alert != '') {
      if (!await ask(context, task['name'], alert)) return;
    }
    if (!mounted) return;
    await command(
      action,
      id: task['id'],
      args: {
        'confirmed': true,
        if (mode != null) 'mode': mode,
        if (name != null) 'name': name,
      },
    );
  }

  Future<void> edit(Data task, {String scope = 'task'}) async {
    final response = await _showPanel<Data>(
      context: context,
      builder: (c) => Editor(
        task: task,
        scope: scope,
        request: widget.request,
        periods: resetPeriods(task['app']),
        onRecordChanged: update,
        canReset: canResetRecords,
      ),
    );
    if (response != null) update(response);
  }

  void saveDaily(
    List<String> order,
    List<String> enabled, {
    List<String>? removed,
  }) => command(
    'save',
    id: daily['id'],
    args: {
      'scope': 'task',
      'values': {
        '启用应用': enabled,
        '执行顺序': order,
        if (removed != null) '已移除应用': removed,
      },
    },
  );

  @override
  Widget build(BuildContext context) {
    if (model.isEmpty)
      return ColoredBox(
        color: FluentTheme.of(context).scaffoldBackgroundColor,
        child: Center(
          child: error.isEmpty
              ? const ProgressRing()
              : Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _errorLabel(context, error),
                    gap(16),
                    Button(onPressed: load, child: Text(_msg(context, '重试'))),
                  ],
                ),
        ),
      );
    final wide = paneExpanded ?? MediaQuery.sizeOf(context).width >= 870;
    final titles = ['游戏连接', '常驻助手', '任务', '序列任务', '调试', '设置', '关于'];
    const icons = [
      WindowsIcons.game,
      WindowsIcons.shield,
      WindowsIcons.all_apps,
      WindowsIcons.calendar,
      WindowsIcons.developer_tools,
      WindowsIcons.settings,
      WindowsIcons.info,
    ];
    final pages = [
      connection,
      assistants,
      taskList,
      dailyPage,
      debug,
      preferences,
      about,
    ];
    PaneItem item(int i) => PaneItem(
      icon: WindowsIcon(icons[i]),
      title: Text(titles[i]),
      body: KeyedSubtree(
        key: ValueKey(i),
        child: i == index
            ? _PaneBody(
                child: Column(
                  children: [
                    if (error.isNotEmpty)
                      InfoBar(
                        title: _errorLabel(context, error),
                        severity: InfoBarSeverity.error,
                        onClose: () => setState(() => error = ''),
                      ),
                    Expanded(
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          if (i < 4) workspace(pages[i]()) else pages[i](),
                          if (busy || starting)
                            const Positioned(
                              top: 0,
                              left: 0,
                              right: 0,
                              child: ProgressBar(),
                            ),
                        ],
                      ),
                    ),
                    if (i >= 4)
                      ValueListenableBuilder<Data>(
                        valueListenable: liveStatus,
                        builder: (context, live, _) => _LiveStatusBar(live),
                      ),
                  ],
                ),
              )
            : const SizedBox.shrink(),
      ),
    );
    WidgetsBinding.instance.addPostFrameCallback((_) => alignIndicator());
    final view = NavigationView(
      contentShape: const RoundedRectangleBorder(),
      pane: NavigationPane(
        indicator: _PaneAnchor(paneAnchor),
        selected: index,
        onChanged: (i) => setState(() {
          if (i != index) dailyEditors.clear();
          index = i;
          error = '';
        }),
        size: const NavigationPaneSize(openWidth: 150),
        displayMode: wide ? PaneDisplayMode.expanded : PaneDisplayMode.compact,
        toggleButton: PaneToggleButton(
          key: const ValueKey('pane-toggle'),
          onPressed: () => setState(() => paneExpanded = !wide),
        ),
        items: [for (int i = 0; i < 4; i++) item(i)],
        footerItems: [for (int i = 4; i < titles.length; i++) item(i)],
      ),
    );
    return Stack(
      fit: StackFit.expand,
      children: [
        NotificationListener<ScrollNotification>(
          onNotification: (event) {
            if (event.depth == 0) alignIndicator();
            return false;
          },
          child: view,
        ),
        ValueListenableBuilder<double?>(
          valueListenable: indicatorTop,
          builder: (context, top, child) => top == null
              ? const SizedBox.shrink()
              : Positioned(
                  top: 0,
                  left: 6,
                  child: TweenAnimationBuilder<double>(
                    tween: Tween(begin: top, end: top),
                    duration: MediaQuery.disableAnimationsOf(context)
                        ? Duration.zero
                        : const Duration(milliseconds: 200),
                    curve: Curves.easeOutCubic,
                    builder: (context, y, bar) =>
                        Transform.translate(offset: Offset(0, y), child: bar),
                    child: child,
                  ),
                ),
          child: IgnorePointer(
            child: Container(
              key: const ValueKey('pane-indicator'),
              width: 3,
              height: 16,
              decoration: BoxDecoration(
                color: FluentTheme.of(context).accentColor.defaultBrushFor(
                  FluentTheme.of(context).brightness,
                ),
                borderRadius: BorderRadius.circular(2),
              ),
            ),
          ),
        ),
      ],
    );
  }

  void alignIndicator() {
    if (!mounted) return;
    final icon = paneAnchor.currentContext?.findRenderObject() as RenderBox?;
    if (icon == null || !icon.hasSize) {
      indicatorTop.value = null;
      return;
    }
    final center = icon.localToGlobal(
      icon.size.center(Offset.zero),
      ancestor: context.findRenderObject(),
    );
    indicatorTop.value = center.dy - 8;
  }
}

class _PaneAnchor extends NavigationIndicator {
  const _PaneAnchor(this.anchor);
  final GlobalKey anchor;

  @override
  NavigationIndicatorState<_PaneAnchor> createState() => _PaneAnchorState();
}

class _PaneAnchorState extends NavigationIndicatorState<_PaneAnchor> {
  @override
  Widget build(BuildContext context) => isSelected
      ? SizedBox.expand(key: widget.anchor)
      : const SizedBox.shrink();
}
