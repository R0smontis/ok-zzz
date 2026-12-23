import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui show Image;

import 'package:file_selector/file_selector.dart';
import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter/gestures.dart' show kDoubleTapTimeout, kPrimaryButton;
import 'package:flutter/rendering.dart' show RenderParagraph;
import 'package:flutter/services.dart'
    show
        MethodChannel,
        Clipboard,
        ClipboardData,
        HardwareKeyboard,
        LogicalKeyboardKey,
        KeyDownEvent,
        KeyEvent;

import 'channel.dart';

part 'controls.dart';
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
      child: widget.showCaption
          ? Column(
              children: [
                const _WindowCaption(),
                Expanded(child: child!),
              ],
            )
          : child!,
    ),
    home: Shell(request: widget.request, onAppearance: setAppearance),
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
  String? updateTarget;
  void selectUpdate(dynamic version) => setState(() => updateTarget = version);
  String error = '';
  bool busy = false, polling = false;
  final preview = _PreviewLayout();
  final expandedTasks = <String>{};
  final menuRatio = ValueNotifier<int>(500);
  final activity = ActivityLog();
  final log = ValueNotifier<List<Data>>([]);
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
    menuRatio.dispose();
    log.dispose();
    super.dispose();
  }

  void update(Data response) {
    if (!mounted) return;
    if (model.isEmpty && response['appearance']?['preview'] is Data) {
      preview.restore(response['appearance']['preview']);
    }
    if (model.isEmpty && response['appearance']?['menuRatio'] is int) {
      menuRatio.value = response['appearance']['menuRatio'];
    }
    if (response['appearance'] != null)
      widget.onAppearance(response['appearance']);
    final next = response['status'] as Data? ?? response;
    final prior = (activity.task, activity.step);
    final current = next['current'] as String? ?? '';
    if (current.isNotEmpty) activity.changeTask(current);
    final added = activity.format(rows(response['logs']));
    // The final batch can carry the previous task's last result.
    if (current.isEmpty) activity.changeTask('');
    if (added.isNotEmpty) {
      final all = [...log.value, ...added];
      log.value = all.length > 500 ? all.sublist(all.length - 500) : all;
    }
    // Skip rebuilding all navigation and task widgets on idle status polls.
    final snapshot = next.containsKey('frame')
        ? null
        : jsonEncode(Map.of(next)..remove('logs'));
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

  String message(Object e) => e is FormatException ? e.message : e.toString();
  void showError(Object e) => setState(() => error = message(e));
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

  Future<void> taskAction(Data task, String action) async {
    final alert = task['alert'];
    if (action == 'start' && alert != null && alert != '') {
      if (!await ask(context, task['name'], alert)) return;
    }
    await command(action, id: task['id'], args: {'confirmed': true});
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

  Future<void> editDaily(String name, String app) async {
    try {
      if (model['daily']?[name] == null) {
        final periods = resetPeriods(app);
        if (!canResetRecords || periods.isEmpty) return;
        if (periods.length > 1) {
          await edit({
            'id': app,
            'name': name,
            'app': app,
            'fields': <Data>[],
          }, scope: 'app');
          return;
        }
        final period = periods.first;
        if (await _confirmReset(context, name, period, direct: true) &&
            mounted &&
            canResetRecords) {
          await command(
            _resetAction(period),
            id: app,
            args: {'confirmed': true},
          );
        }
        return;
      }
      final data = await widget.request({'action': 'editor', 'id': app});
      if (mounted) await edit({...data, 'app': app}, scope: 'app');
    } catch (e) {
      if (mounted) setState(() => error = message(e));
    }
  }

  void saveDaily(List<String> order, List<String> enabled) => command(
    'save',
    id: daily['id'],
    args: {
      'scope': 'task',
      'values': {'启用应用': enabled, '执行顺序': order},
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
    final wide = MediaQuery.sizeOf(context).width >= 870;
    final titles = ['游戏连接', '常驻助手', '任务', '一条龙日常', '调试', '设置', '关于'];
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
                  ],
                ),
              )
            : const SizedBox.shrink(),
      ),
    );
    return NavigationView(
      contentShape: const RoundedRectangleBorder(),
      pane: NavigationPane(
        selected: index,
        onChanged: (i) => setState(() {
          index = i;
          error = '';
        }),
        size: const NavigationPaneSize(openWidth: 150),
        displayMode: wide ? PaneDisplayMode.expanded : PaneDisplayMode.compact,
        items: [for (int i = 0; i < 5; i++) item(i)],
        footerItems: [for (int i = 5; i < titles.length; i++) item(i)],
      ),
    );
  }
}
