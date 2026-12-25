part of 'main.dart';

extension Pages on _Shell {
  Widget section(
    String title,
    Widget child, {
    Widget? end,
    bool tall = false,
  }) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      SizedBox(
        height: tall ? _controlHeight : 24,
        child: Row(
          children: [
            Text(
              title,
              style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
            ),
            if (end != null) ...[gap(12), Expanded(child: end)],
          ],
        ),
      ),
      gap(6),
      child,
    ],
  );

  Widget connection() {
    final path = status['path'] ?? '';
    final devices = rows(status['devices']);
    return LayoutBuilder(
      builder: (context, box) {
        final inline = box.maxWidth >= 1000;
        final narrow = box.maxWidth < 760;
        final compact = box.maxHeight < 278;
        final gutter = narrow ? 8.0 : 12.0;
        final selectorHeight = (box.maxHeight - (inline ? 174 : 208)).clamp(
          compact ? 118.0 : 186.0,
          240.0,
        );
        final inset = EdgeInsets.all(narrow || compact ? 4 : 8);
        Widget selector(String title, Widget child, {Widget? end}) => section(
          title,
          SizedBox(
            height: selectorHeight,
            child: Card(
              borderRadius: BorderRadius.circular(8),
              padding: inset,
              child: child,
            ),
          ),
          end: end,
          tall: inline,
        );
        final actions = Align(
          alignment: Alignment.centerRight,
          child: Wrap(
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: box.maxWidth < 560 ? 4 : 8,
            runSpacing: 6,
            children: [
              actionButton(
                WindowsIcons.camera,
                '截图',
                connected ? () => command('screenshot') : null,
              ),
              actionButton(
                WindowsIcons.refresh,
                '刷新',
                busy || starting ? null : () => command('refresh'),
              ),
              actionButton(
                active ? WindowsIcons.pause : WindowsIcons.play,
                starting
                    ? '正在启动'
                    : active
                    ? '暂停'
                    : connected
                    ? '开始'
                    : '启动游戏',
                busy || starting
                    ? null
                    : () => command(active ? 'toggle' : 'connect'),
                primary: true,
              ),
            ],
          ),
        );
        final windows = selector(
          '游戏窗口',
          Column(
            children: [
              Expanded(
                child: devices.isEmpty
                    ? Center(
                        child: Text(
                          '未发现游戏窗口',
                          style: TextStyle(color: muted(context)),
                        ),
                      )
                    : ListView(
                        padding: EdgeInsets.zero,
                        primary: false,
                        children: [
                          for (final device in devices)
                            modeTile(
                              device['id'],
                              device['name'] == 'ZenlessZoneZero.exe'
                                  ? '绝区零'
                                  : device['name'] ?? '绝区零',
                              device['detail'],
                              WindowsIcons.system,
                              'device',
                              connected: device['connected'] == true,
                              narrow: narrow,
                              compact: compact,
                            ),
                        ],
                      ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: Row(
                  children: [
                    Text(
                      '游戏路径',
                      style: TextStyle(color: muted(context), fontSize: 12),
                    ),
                    gap(12),
                    Expanded(
                      child: Tooltip(
                        message: path,
                        child: Text(
                          path.isEmpty ? '未选择游戏程序' : path,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontSize: 12, color: muted(context)),
                        ),
                      ),
                    ),
                    tool(
                      WindowsIcons.folder,
                      '更改游戏路径',
                      locked
                          ? null
                          : () => edit(
                              settings.firstWhere((s) => s['id'] == '游戏安装设置'),
                              scope: 'settings',
                            ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          end: Align(
            alignment: Alignment.centerRight,
            child: _GuideButton(onPressed: openGuide),
          ),
        );
        Widget modes(
          String title,
          String field,
          List<(String, String, String, IconData)> options, {
          Widget? end,
          Widget? footer,
        }) => selector(
          title,
          Column(
            children: [
              Expanded(
                child: ListView(
                  primary: false,
                  padding: EdgeInsets.zero,
                  children: [
                    for (final (id, name, description, icon) in options)
                      modeTile(
                        id,
                        name,
                        description,
                        icon,
                        field,
                        narrow: narrow,
                        compact: compact,
                      ),
                  ],
                ),
              ),
              if (footer != null) footer,
            ],
          ),
          end: end,
        );
        final captures = modes('截图方式', 'capture', [
          ('WGC', 'WGC', 'Windows 10 及以上', WindowsIcons.camera),
          (
            'BitBlt_RenderFull',
            'BitBlt_RenderFull',
            '兼容性优先',
            WindowsIcons.camera,
          ),
          ('BitBlt', 'BitBlt', '速度优先', WindowsIcons.camera),
        ]);
        final inputs = modes(
          '交互方式',
          'interaction',
          [
            (
              'BackgroundGamepad',
              '后台模式',
              _msg(context, '虚拟手柄'),
              WindowsIcons.game,
            ),
            (
              'Pynput',
              '前台模式',
              narrow ? '键鼠' : '键鼠 · 切换至游戏窗口',
              WindowsIcons.system,
            ),
          ],
          end: inline ? actions : null,
          footer:
              status['interaction'] == 'BackgroundGamepad' &&
                  status['vigemBus'] != null
              ? driverStatus(status['vigemBus'])
              : null,
        );
        return _PageList('游戏连接', [
          if (!inline) ...[actions, gap(compact ? 4 : 8)],
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(flex: inline ? 32 : 33, child: windows),
              gap(gutter),
              Expanded(flex: inline ? 31 : 34, child: captures),
              gap(gutter),
              Expanded(flex: inline ? 37 : 33, child: inputs),
            ],
          ),
          gap(12),
          section(
            '开发工具',
            Panel([
              Wrap(
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 8,
                runSpacing: 8,
                children: [
                  actionButton(
                    WindowsIcons.report_document,
                    '导出日志',
                    busy || status['exporting'] == true
                        ? null
                        : () => command('exportLogs'),
                  ),
                  for (final entry in const {
                    'root': '数据目录',
                    'screenshots': '截图目录',
                    'logs': '日志目录',
                  }.entries)
                    actionButton(
                      WindowsIcons.folder,
                      entry.value,
                      () => command('folder', id: entry.key),
                    ),
                  actionButton(WindowsIcons.list, '查看日志', viewLog),
                  actionButton(
                    WindowsIcons.search,
                    'OCR',
                    active &&
                            connected &&
                            !busy &&
                            !starting &&
                            (status['current'] ?? '') == ''
                        ? () => command('ocr')
                        : null,
                  ),
                  ToggleSwitch(
                    checked: status['boxes'] == true,
                    onChanged: busy
                        ? null
                        : (v) => command('boxes', args: {'enabled': v}),
                    content: Text(_msg(context, '游戏内识别框')),
                  ),
                ],
              ),
            ], padding: 12),
          ),
        ], top: compact ? 8 : 16);
      },
    );
  }

  Future<void> viewLog() async {
    try {
      final result = await widget.request({'action': 'log'});
      if (!mounted) return;
      await _showPanel<void>(
        context: context,
        builder: (c) => ContentDialog(
          constraints: const BoxConstraints(maxWidth: 840, maxHeight: 650),
          title: const Text('运行日志'),
          content: SingleChildScrollView(
            reverse: true,
            child: SelectableText(
              result['text'],
              style: const TextStyle(fontSize: 13),
            ),
          ),
          actions: [
            Button(onPressed: () => Navigator.pop(c), child: const Text('关闭')),
          ],
        ),
      );
    } catch (e) {
      if (mounted) showError(e);
    }
  }

  Widget driverStatus(String state) {
    final ready = state == 'running';
    final label = _msg(context, switch (state) {
      'running' => '已安装',
      'missing' => '未安装',
      'stopped' => '未运行',
      _ => '检测失败',
    });
    final guide = _msg(context, state == 'missing' ? '安装指引' : '排查指引');
    return LayoutBuilder(
      builder: (context, box) {
        final short = box.maxWidth < 224;
        final description = 'ViGEmBus $label';
        return Row(
          children: [
            Expanded(
              child: Align(
                alignment: Alignment.centerLeft,
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: ready
                      ? Status(description, true)
                      : HyperlinkButton(
                          onPressed: () => openGuide('ViGEmBus'),
                          child: Text(
                            '${short ? label : description} · $guide',
                          ),
                        ),
                ),
              ),
            ),
            tool(
              WindowsIcons.refresh,
              _msg(context, '重新检测 ViGEmBus'),
              busy ? null : () => command('checkVigemBus'),
            ),
          ],
        );
      },
    );
  }

  Widget modeTile(
    String id,
    String label,
    String? detail,
    IconData icon,
    String field, {
    bool? connected,
    required bool narrow,
    required bool compact,
  }) {
    final selected = status[field == 'device' ? 'selected' : field] == id;
    final change = locked || selected ? null : () => command(field, id: id);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: HoverButton(
        onPressed: change,
        builder: (c, states) => AnimatedContainer(
          duration: const Duration(milliseconds: 105),
          curve: Curves.easeOut,
          constraints: BoxConstraints(minHeight: compact ? 32 : 52),
          padding: EdgeInsets.symmetric(
            horizontal: narrow ? 5 : 10,
            vertical: compact ? 3 : 6,
          ),
          decoration: BoxDecoration(
            color: selected
                ? ink(c).withValues(alpha: .105)
                : states.isHovered
                ? muted(c).withValues(alpha: .07)
                : null,
            borderRadius: BorderRadius.circular(6),
          ),
          child: Row(
            children: [
              Container(
                width: 3,
                height: 26,
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(2),
                  color: selected ? ink(c) : Colors.transparent,
                ),
              ),
              gap(narrow ? 5 : 10),
              if (!narrow) ...[glyph(icon), gap(10)],
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Tooltip(
                      message: label,
                      child: Text(
                        label,
                        overflow: TextOverflow.ellipsis,
                        maxLines: 1,
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                    ),
                    if (!compact && detail != null && detail.isNotEmpty)
                      Text(
                        detail,
                        overflow: TextOverflow.ellipsis,
                        maxLines: 1,
                        style: TextStyle(fontSize: 12, color: muted(c)),
                      ),
                  ],
                ),
              ),
              gap(narrow ? 3 : 6),
              if (connected != null)
                Status(connected ? '已连接' : '未连接', connected)
              else if (selected)
                glyph(WindowsIcons.check_mark, size: 14),
            ],
          ),
        ),
      ),
    );
  }

  Widget taskActions(Data task, {bool canStart = true}) {
    final s = state(task);
    final recording = task['id'] == 'DiagnosticRecordingTask';
    final enabled = s['enabled'] == true;
    if (task['trigger'] == true && !recording) {
      return ToggleSwitch(
        checked: enabled,
        onChanged: busy ? null : (v) => taskAction(task, v ? 'start' : 'stop'),
      );
    }
    final paused = s['paused'] == true;
    if (!enabled)
      return actionButton(
        WindowsIcons.play,
        recording ? '录制' : '开始',
        busy || starting || !canStart ? null : () => taskAction(task, 'start'),
        primary: !recording,
      );
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (s['running'] == true || paused || recording)
          tool(
            paused ? WindowsIcons.play : WindowsIcons.pause,
            paused ? '继续' : '暂停',
            () => taskAction(task, paused ? 'resume' : 'pause'),
          ),
        tool(WindowsIcons.stop, '停止', () => taskAction(task, 'stop')),
      ],
    );
  }

  Widget taskCard(Data t) {
    final s = state(t);
    final icon =
        const {
          'charge_plan': WindowsIcons.lightning_bolt,
          'notorious_hunt': WindowsIcons.flag,
          'shiyu_defense': WindowsIcons.shield,
          'random_play': WindowsIcons.video,
          'lost_void': WindowsIcons.world,
          'world_patrol': WindowsIcons.map_pin,
          'suibian_temple': WindowsIcons.shop,
          'intel_board': WindowsIcons.check_list,
          'commission_assistant': WindowsIcons.contact,
          'bagel': WindowsIcons.tiles,
          'AutoCombatTask': WindowsIcons.game,
          'DodgeAssistantTriggerTask': WindowsIcons.shield,
          'AutoDialogueTriggerTask': WindowsIcons.action_center,
          'DiagnosticRecordingTask': WindowsIcons.video,
        }[t['app'] == '' ? t['id'] : t['app']] ??
        (t['debug'] ? WindowsIcons.bug : WindowsIcons.apps);
    final info = rows(
      t['fields'],
    ).where((f) => f['key'] == t['summaryKey']).firstOrNull;
    final value = info == null
        ? null
        : rows(info['choices'])
                  .where((x) => x['value'] == info['value'])
                  .firstOrNull?['label'] ??
              info['value'];
    final summary = value == null || value == ''
        ? null
        : info!['label'].toString() + '  ·  ' + value.toString();
    final current = status['current'] == t['id'];
    String? detail = summary;
    if (s['paused'] == true || (current && status['paused'] == true)) {
      detail = _msg(context, '已暂停');
    } else if (t['trigger'] == true && s['enabled'] == true) {
      detail = _msg(context, activity.assistants[t['name']] ?? '已启用');
    } else if (s['running'] == true) {
      detail = _msg(
        context,
        current && activity.step.isNotEmpty ? activity.step : '运行中',
      );
    } else if (s['enabled'] == true) {
      detail = _msg(context, '排队中');
    }
    final id = t['id'] as String;
    final expanded = expandedTasks.contains(id);
    void toggle() => expandTask(id, !expanded);
    final periods = resetPeriods(t['app']);
    final expandable =
        t['app'] != 'email' &&
        (rows(t['fields']).isNotEmpty || periods.isNotEmpty);
    const nameStart = 6.0 + 16 + 12;
    final header = Row(
      children: [
        SizedBox(
          width: nameStart,
          child: Padding(
            padding: const EdgeInsetsDirectional.only(start: 6, end: 12),
            child: glyph(icon),
          ),
        ),
        Expanded(
          child: LayoutBuilder(
            builder: (context, box) {
              final name = Text(
                t['name'],
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              );
              if (detail == null || box.maxWidth < 240) return name;
              return Row(
                children: [
                  SizedBox(width: box.maxWidth < 400 ? 120 : 152, child: name),
                  gap(12),
                  Expanded(
                    child: ValueListenableBuilder<Data>(
                      valueListenable: liveStatus,
                      builder: (context, live, _) {
                        final message = s['paused'] == true
                            ? detail!
                            : _msg(
                                context,
                                live['assistants']?[t['name']] ?? detail,
                              );
                        return Tooltip(
                          message: message,
                          child: Text(
                            message,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              color: muted(context),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                ],
              );
            },
          ),
        ),
        gap(10),
        ConstrainedBox(
          constraints: const BoxConstraints(minHeight: _controlHeight),
          child: Center(child: taskActions(t)),
        ),
        if (expandable) ...[
          gap(10),
          SizedBox(
            width: 32,
            child: Tooltip(
              message: '配置' + t['name'],
              child: IconButton(
                icon: AnimatedRotation(
                  turns: expanded ? .5 : 0,
                  duration: const Duration(milliseconds: 140),
                  child: glyph(WindowsIcons.chevron_down, size: 12),
                ),
                onPressed: toggle,
              ),
            ),
          ),
        ] else
          gap(42),
      ],
    );
    return Panel([
      if (expandable)
        Semantics(
          expanded: expanded,
          child: HoverButton(
            key: ValueKey('header-$id'),
            hitTestBehavior: HitTestBehavior.opaque,
            onPressed: toggle,
            builder: (context, states) => AnimatedContainer(
              duration: const Duration(milliseconds: 100),
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: states.isHovered
                    ? muted(context).withValues(alpha: .06)
                    : Colors.transparent,
                borderRadius: BorderRadius.circular(7),
              ),
              child: header,
            ),
          ),
        )
      else
        Padding(padding: const EdgeInsets.all(8), child: header),
      AnimatedSize(
        duration: const Duration(milliseconds: 150),
        curve: Curves.easeOutCubic,
        alignment: Alignment.topCenter,
        child: expanded
            ? Padding(
                padding: const EdgeInsets.fromLTRB(8, 0, 8, 8),
                child: Editor(
                  key: ValueKey(id),
                  inlineStart: nameStart,
                  task: t,
                  scope: 'task',
                  periods: periods,
                  canReset: canResetRecords,
                  onRecordChanged: update,
                  request: taskRequest,
                  onDone: savedTask,
                  onSaveError: showError,
                ),
              )
            : const SizedBox(width: double.infinity),
      ),
    ], padding: 0);
  }

  Widget assistants() => layout(
    '常驻助手',
    [spacing(tasks.where((t) => t['trigger'] && !t['debug']).map(taskCard))],
    pinned: true,
    commands: actionButton(
      active ? WindowsIcons.pause : WindowsIcons.play,
      active ? '暂停运行' : '开始运行',
      busy || starting ? null : () => command('toggle'),
      primary: true,
    ),
  );

  Widget taskList() {
    final visible = tasks.where(
      (t) => !t['trigger'] && !t['debug'] && t != daily,
    );
    return layout('任务', [spacing(visible.map(taskCard))], pinned: true);
  }

  Widget debug() {
    final live = status['live'] == true, owned = status['control'] == true;
    return layout('调试', [
      Panel([
        line(
          WindowsIcons.view,
          '实时监控',
          detail: status['captureError'] == null
              ? null
              : _msg(context, status['captureError']),
          end: actionButton(
            live ? WindowsIcons.stop : WindowsIcons.play,
            live ? '停止监控' : '开始监控',
            () => command(live ? 'endMonitor' : 'monitor'),
          ),
        ),
        if (live) ...[
          gap(12),
          // Keep the recording controls stationary while the first frame is in flight.
          SizedBox(
            width: 290 * 16 / 9,
            height: 290,
            child: status['frame'] == null
                ? const _WaitingFrame()
                : Image.memory(
                    base64Decode(status['frame']),
                    fit: BoxFit.contain,
                    gaplessPlayback: true,
                  ),
          ),
          gap(10),
          Wrap(
            spacing: 10,
            runSpacing: 8,
            children: [
              if (owned)
                commandButton('释放控制', () => command('release'))
              else
                for (final mode in ['gamepad', 'messages'])
                  commandButton(
                    mode == 'gamepad' ? '手柄接管' : '窗口消息接管',
                    () async {
                      if (await ask(context, '接管游戏', '停止自动任务并接管游戏控制？'))
                        await command(mode);
                    },
                  ),
            ],
          ),
        ],
      ]),
      group('错误报告'),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          actionButton(
            WindowsIcons.report_document,
            '生成错误报告',
            () => command('report'),
          ),
          actionButton(
            WindowsIcons.folder,
            '报告目录',
            () => command('folder', id: 'reports'),
          ),
        ],
      ),
      group('录制与诊断'),
      spacing([
        for (final t in tasks.where((t) => t['debug'] && t['trigger']))
          taskCard(t),
        for (final t in tasks.where((t) => t['debug'] && !t['trigger']))
          taskCard(t),
      ]),
    ]);
  }

  Widget updatePanel() {
    final data = status['update'] as Data? ?? {};
    final installed = model['updates'] == true;
    final ready = installed && data['ready'] == true;
    final waiting = data['busy'] == true || busy;
    final versions = List<String>.from(data['versions'] ?? const []);
    final current = data['current'] ?? model['version'];
    final target = versions.contains(updateTarget)
        ? updateTarget
        : data['latest'] ?? versions.where((v) => v != current).firstOrNull;
    final progress = data['progress'] as num?;
    Future<void> run(String action, {Data? args}) =>
        command('updates', id: action, args: args);
    return Panel([
      if (installed) ...[
        line(
          WindowsIcons.refresh,
          _msg(context, '自动检查更新'),
          end: _switch(
            data['enabled'] == true,
            waiting || ready ? null : (v) => run('enabled', args: {'value': v}),
          ),
        ),
        gap(16),
      ],
      line(
        WindowsIcons.list,
        _msg(context, '更新分支'),
        end: choice(
          [
            {'label': _msg(context, '正式版'), 'value': 'stable'},
            {'label': _msg(context, '开发版'), 'value': 'beta'},
          ],
          data['channel'] ?? 'stable',
          waiting || ready ? null : (v) => run('channel', args: {'value': v}),
          width: 152,
        ),
      ),
      gap(14),
      const Divider(),
      gap(14),
      Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 12,
        runSpacing: 8,
        children: [
          Text(
            '${_msg(context, '当前版本')} ${current ?? '—'}${installed ? '' : ' · ${_msg(context, "源码版")}'}',
            style: TextStyle(color: muted(context)),
          ),
          if (!ready)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                actionButton(
                  WindowsIcons.repair,
                  _msg(context, installed ? '修复安装' : '下载修复包'),
                  waiting
                      ? null
                      : () async {
                          if (await ask(
                            context,
                            _msg(context, installed ? '修复安装' : '下载修复包'),
                            _msg(
                              context,
                              installed
                                  ? '重新下载当前版本并保留用户配置？'
                                  : '下载当前版本的独立版压缩包？源码和配置会保留。',
                            ),
                          )) {
                            await run('repair');
                          }
                        },
                ),
                actionButton(
                  WindowsIcons.refresh,
                  _msg(context, '检查更新'),
                  waiting ? null : () => run('check'),
                  primary: true,
                ),
              ],
            ),
        ],
      ),
      if (data['text'] != null) ...[
        gap(12),
        Text(
          _msg(context, data['text']),
          style: TextStyle(
            color: data['error'] == true ? Colors.red : muted(context),
          ),
        ),
      ],
      if (data['busy'] == true) ...[
        gap(10),
        ProgressBar(value: progress == null ? null : progress.toDouble() * 100),
      ],
      if (data['exported'] == true)
        Align(
          alignment: Alignment.centerRight,
          child: commandButton(
            _msg(context, '打开目录'),
            () => command('folder', id: 'releases'),
          ),
        ),
      if (!ready) ...[
        gap(12),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(_msg(context, '版本切换与降级')),
            if (versions.isEmpty)
              commandButton(
                _msg(context, '获取版本列表'),
                waiting ? null : () => run('check'),
              )
            else
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  choice(
                    [
                      for (final version in versions)
                        {'label': version, 'value': version},
                    ],
                    target,
                    waiting ? null : selectUpdate,
                    width: 152,
                  ),
                  commandButton(
                    _msg(context, '下载版本'),
                    waiting || target == null || target == current
                        ? null
                        : () async {
                            if (await ask(
                              context,
                              _msg(context, '下载版本'),
                              '下载 $target？',
                            )) {
                              await run('download', args: {'version': target});
                            }
                          },
                    primary: true,
                  ),
                ],
              ),
          ],
        ),
      ],
      if (ready) ...[
        gap(10),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          alignment: WrapAlignment.end,
          children: [
            commandButton(
              _msg(context, '重新选择版本'),
              waiting
                  ? null
                  : () async {
                      if (await ask(
                        context,
                        _msg(context, '重新选择版本'),
                        _msg(context, '放弃已下载的待安装版本？'),
                      ))
                        await run('discard');
                    },
            ),
            commandButton(
              _msg(context, '重启并安装'),
              locked || waiting
                  ? null
                  : () async {
                      if (await ask(
                        context,
                        _msg(context, '安装更新'),
                        _msg(context, '关闭助手并安装，完成后自动重启？'),
                      )) {
                        await run('install');
                      }
                    },
              primary: true,
            ),
          ],
        ),
      ],
    ], padding: 16);
  }

  Widget about() => layout('关于', [
    Panel([
      Row(
        children: [
          const BrandMark(),
          gap(14),
          const Text(
            'ok-zzz',
            style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
          ),
        ],
      ),
    ]),
    group(_msg(context, '应用更新')),
    updatePanel(),
    group('项目与支持'),
    for (final pair in const {
      'github': '项目主页',
      'faq': '问题反馈',
      'ok-script': 'ok-script',
    }.entries)
      Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Panel([
          line(
            WindowsIcons.link,
            pair.value,
            end: commandButton('打开', () => command('link', id: pair.key)),
          ),
        ]),
      ),
  ]);
}
