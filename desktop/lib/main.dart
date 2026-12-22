import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:file_selector/file_selector.dart';
import 'package:fluent_ui/fluent_ui.dart';
import 'package:flutter/services.dart' show MethodChannel;

import 'channel.dart';

part 'controls.dart';
part 'pages.dart';
part 'editor.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(DesktopApp(request: Engine().request));
}

class DesktopApp extends StatelessWidget {
  final Request request;
  const DesktopApp({super.key, required this.request});
  @override
  Widget build(BuildContext context) => FluentApp(
    debugShowCheckedModeBanner: false,
    title: 'ok-zzz',
    locale: const Locale('zh', 'CN'),
    supportedLocales: const [Locale('zh', 'CN'), Locale('en')],

    themeMode: ThemeMode.system,
    theme: FluentThemeData(
      accentColor: Colors.blue,
      fontFamily: 'Microsoft YaHei UI',
    ),
    darkTheme: FluentThemeData(
      brightness: Brightness.dark,
      accentColor: Colors.blue,
      fontFamily: 'Microsoft YaHei UI',
    ),
    home: Shell(request: request),
  );
}

class Shell extends StatefulWidget {
  final Request request;
  const Shell({super.key, required this.request});
  @override
  State<Shell> createState() => _Shell();
}

class _Shell extends State<Shell> {
  Data model = {}, status = {};
  int index = 0;
  String error = '', filter = '全部', query = '';
  bool busy = false, polling = false;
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
    super.dispose();
  }

  void update(Data response) {
    if (!mounted) return;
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

  void filterTasks({String? text, String? category}) => setState(() {
    if (text != null) query = text;
    if (category != null) filter = category;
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
    final response = await showDialog<Data>(
      context: context,
      builder: (c) => Editor(task: task, scope: scope, request: widget.request),
    );
    if (response != null) update(response);
  }

  Future<void> editDaily(String name) async {
    try {
      final data = await widget.request({
        'action': 'editor',
        'id': model['daily'][name],
      });
      if (mounted) await edit(data, scope: 'app');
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
                    Text(error),
                    gap(16),
                    Button(onPressed: load, child: const Text('重试')),
                  ],
                ),
        ),
      );
    final wide = MediaQuery.sizeOf(context).width >= 870;
    final titles = ['游戏连接', '常驻助手', '任务', '一条龙日常', '调试', '通知', '设置', '关于'];
    const icons = [
      WindowsIcons.game,
      WindowsIcons.shield,
      WindowsIcons.all_apps,
      WindowsIcons.calendar,
      WindowsIcons.developer_tools,
      WindowsIcons.ringer,
      WindowsIcons.settings,
      WindowsIcons.info,
    ];
    final pages = [
      connection,
      assistants,
      taskList,
      dailyPage,
      debug,
      notifications,
      preferences,
      about,
    ];
    PaneItem item(int i) => PaneItem(
      icon: WindowsIcon(icons[i]),
      title: Text(titles[i]),
      body: KeyedSubtree(
        key: ValueKey(i),
        child: i == index
            ? Column(
                children: [
                  if (busy || starting) const ProgressBar(),
                  if (error.isNotEmpty)
                    InfoBar(
                      title: Text(error),
                      severity: InfoBarSeverity.error,
                      onClose: () => setState(() => error = ''),
                    ),
                  Expanded(child: pages[i]()),
                ],
              )
            : const SizedBox.shrink(),
      ),
    );
    return NavigationView(
      pane: NavigationPane(
        selected: index,
        onChanged: (i) => setState(() {
          if (i != 2) query = '';
          index = i;
          error = '';
        }),
        size: const NavigationPaneSize(openWidth: 168),
        displayMode: wide ? PaneDisplayMode.expanded : PaneDisplayMode.compact,
        header: !wide
            ? null
            : Padding(
                padding: const EdgeInsets.fromLTRB(8, 2, 6, 2),
                child: Row(
                  children: [
                    const SizedBox.square(
                      dimension: 26,
                      child: FittedBox(child: BrandMark()),
                    ),
                    gap(11),
                    const Text(
                      'ok-zzz',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
              ),
        items: [for (int i = 0; i < 5; i++) item(i)],
        footerItems: [for (int i = 5; i < 8; i++) item(i)],
      ),
    );
  }
}
