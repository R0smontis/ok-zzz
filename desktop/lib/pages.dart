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
        final inline =
            box.maxWidth >= (status['isolated'] == true ? 1040 : 810);
        final selectorHeight = (box.maxHeight - (inline ? 174 : 260)).clamp(
          136.0,
          240.0,
        );
        final captureMenu = Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text('截图方式', style: TextStyle(fontSize: 13)),
            gap(8),
            KeyedSubtree(
              key: const ValueKey('capture-menu'),
              child: choice(
                [
                  for (final method in const [
                    'WGC',
                    'BitBlt_RenderFull',
                    'BitBlt',
                  ])
                    {'value': method, 'label': method},
                ],
                status['capture'],
                locked ? null : (id) => command('capture', id: id),
                width: box.maxWidth < 560 ? 148 : 164,
              ),
            ),
          ],
        );
        final actions = Align(
          alignment: Alignment.centerRight,
          child: Wrap(
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 6,
            children: [
              if (status['isolated'] == true)
                commandButton(
                  '关闭游戏',
                  locked
                      ? null
                      : () async {
                          if (await ask(
                            context,
                            _msg(context, '关闭后台游戏'),
                            _msg(context, '确认退出当前后台运行的绝区零？'),
                          ))
                            await command('closeGame');
                        },
                ),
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
        final windows = section(
          '游戏窗口',
          SizedBox(
            height: selectorHeight,
            child: Card(
              borderRadius: BorderRadius.circular(8),
              padding: const EdgeInsets.all(8),
              child: Column(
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
                              style: TextStyle(
                                fontSize: 12,
                                color: muted(context),
                              ),
                            ),
                          ),
                        ),
                        tool(
                          WindowsIcons.folder,
                          '更改游戏路径',
                          locked
                              ? null
                              : () => edit(
                                  settings.firstWhere(
                                    (s) => s['id'] == '游戏安装设置',
                                  ),
                                  scope: 'settings',
                                ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
          end: inline
              ? Align(alignment: Alignment.centerRight, child: captureMenu)
              : null,
          tall: inline,
        );
        final inputs = section(
          '交互方式',
          SizedBox(
            height: selectorHeight,
            child: Card(
              borderRadius: BorderRadius.circular(8),
              padding: const EdgeInsets.all(8),
              child: ListView(
                primary: false,
                padding: EdgeInsets.zero,
                children: [
                  modeTile(
                    'BackgroundGamepad',
                    '后台模式',
                    '虚拟手柄 · ViGEmBus',
                    WindowsIcons.game,
                    'interaction',
                  ),
                  modeTile(
                    'Pynput',
                    '前台模式',
                    '键鼠 · 切换至游戏窗口',
                    WindowsIcons.system,
                    'interaction',
                  ),
                ],
              ),
            ),
          ),
          end: inline ? actions : null,
          tall: inline,
        );
        return _PageList('游戏连接', [
          if (!inline) ...[
            if (box.maxWidth >= 532 && status['isolated'] != true)
              Row(
                children: [
                  captureMenu,
                  gap(8),
                  Expanded(child: actions),
                ],
              )
            else ...[
              Align(alignment: Alignment.centerLeft, child: captureMenu),
              gap(6),
              actions,
            ],
            gap(8),
          ],
          if (box.maxWidth >= 500)
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(child: windows),
                gap(12),
                Expanded(child: inputs),
              ],
            )
          else ...[
            windows,
            gap(12),
            inputs,
          ],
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
                    busy ? null : () => command('exportLogs'),
                  ),
                  for (final entry in const {
                    'root': '安装目录',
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
                    active && connected ? () => command('ocr') : null,
                  ),
                  ToggleSwitch(
                    checked: status['boxes'] == true,
                    onChanged: busy
                        ? null
                        : (v) => command('boxes', args: {'enabled': v}),
                    content: const Text('识别框'),
                  ),
                ],
              ),
            ], padding: 12),
          ),
        ]);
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

  Widget modeTile(
    String id,
    String label,
    String? detail,
    IconData icon,
    String field, {
    bool? connected,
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
          constraints: const BoxConstraints(minHeight: 52),
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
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
              gap(10),
              glyph(icon),
              gap(10),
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
                    if (detail != null && detail.isNotEmpty)
                      Text(
                        detail,
                        overflow: TextOverflow.ellipsis,
                        maxLines: 1,
                        style: TextStyle(fontSize: 12, color: muted(c)),
                      ),
                  ],
                ),
              ),
              gap(6),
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

  Widget taskActions(Data task) {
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
        busy || starting ? null : () => taskAction(task, 'start'),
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
    final detail = s['paused'] == true
        ? '已暂停'
        : s['running'] == true
        ? '运行中'
        : s['enabled'] == true
        ? (t['trigger'] ? '已启用' : '排队中')
        : summary;
    final id = t['id'] as String;
    final expanded = expandedTasks.contains(id);
    void toggle() => expandTask(id, !expanded);
    final expandable = rows(t['fields']).isNotEmpty;
    final header = Row(
      children: [
        gap(6),
        glyph(icon),
        gap(12),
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
                    child: Tooltip(
                      message: detail,
                      child: Text(
                        detail,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 12, color: muted(context)),
                      ),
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
      if (expanded &&
          (model['dailyReset'] as Data? ?? {}).containsValue(t['app']))
        Padding(
          padding: const EdgeInsets.fromLTRB(18, 8, 18, 4),
          child: line(
            WindowsIcons.refresh,
            _msg(context, '重置今日状态'),
            end: resetSwitch(t['app'], t['name']),
          ),
        ),
      AnimatedSize(
        duration: const Duration(milliseconds: 150),
        curve: Curves.easeOutCubic,
        alignment: Alignment.topCenter,
        child: expanded
            ? Padding(
                padding: const EdgeInsets.fromLTRB(8, 0, 8, 8),
                child: Editor(
                  key: ValueKey(id),
                  task: t,
                  scope: 'task',
                  request: widget.request,
                  onDone: (result) {
                    if (result != null) update(result);
                    if (mounted) expandTask(id, false);
                  },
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

  Widget resetSwitch(String app, String name) => _ResetToday(
    key: ValueKey('reset-$app'),
    name: name,
    enabled:
        !locked &&
        (status['current'] ?? '') == '' &&
        status['live'] != true &&
        !tasks.any((t) => state(t)['enabled'] == true),
    reset: () => command('resetToday', id: app, args: {'confirmed': true}),
  );

  Widget dailyPage() {
    final items = rows(
      field(daily, '启用应用')['choices'],
    ).map((d) => d['value'] as String).toList();
    final enabled = List<String>.from(
      field(daily, '启用应用')['value'],
    ).where(items.contains).toSet().toList();
    final order = {
      ...List<String>.from(field(daily, '执行顺序')['value']),
      ...items,
    }.where(items.contains).toList();
    final resets = model['dailyReset'] as Data? ?? {};
    final canEdit = !busy && state(daily)['enabled'] != true;
    void move(int i, int j) {
      final item = order.removeAt(i);
      order.insert(j, item);
      saveDaily(order, enabled);
    }

    Widget cell(double w, Widget child) => SizedBox(
      width: w,
      child: Center(child: child),
    );
    return LayoutBuilder(
      builder: (context, box) {
        final listHeight =
            ((box.maxHeight - 200) / 42).floor().clamp(
              box.maxHeight < 240 ? 2 : 3,
              10,
            ) *
            42.0;
        return layout(
          '一条龙日常',
          [
            Panel([
              DecoratedBox(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(
                    color: muted(context).withValues(alpha: .2),
                  ),
                ),
                child: Column(
                  children: [
                    SizedBox(
                      height: 36,
                      child: Row(
                        children: [
                          cell(56, const Text('排序')),
                          cell(64, const Text('启用')),
                          gap(8),
                          const Expanded(child: Text('执行顺序')),
                          if (resets.isNotEmpty)
                            cell(
                              116,
                              Text(
                                _english(context) ? 'Reset today' : '重置今日状态',
                              ),
                            ),
                          cell(100, const Text('设置')),
                        ],
                      ),
                    ),
                    const Divider(),
                    SizedBox(
                      height: listHeight.clamp(
                        42.0,
                        42.0 * order.length.clamp(1, 10),
                      ),
                      child: ReorderableList(
                        itemExtent: 42,
                        primary: false,
                        itemCount: order.length,
                        onReorderItem: (i, j) {
                          if (canEdit) move(i, j);
                        },
                        itemBuilder: (c, i) {
                          final name = order[i],
                              checked = enabled.contains(name);
                          void toggle() {
                            if (checked) {
                              enabled.remove(name);
                            } else {
                              enabled.add(name);
                            }
                            saveDaily(
                              order,
                              order.where(enabled.contains).toList(),
                            );
                          }

                          return Container(
                            key: ValueKey(name),
                            color: i.isEven
                                ? muted(c).withValues(alpha: .045)
                                : null,
                            child: Row(
                              children: [
                                cell(
                                  56,
                                  ReorderableDragStartListener(
                                    index: i,
                                    enabled: canEdit,
                                    child: MouseRegion(
                                      cursor: SystemMouseCursors.grab,
                                      child: Padding(
                                        padding: const EdgeInsets.all(9),
                                        child: glyph(
                                          WindowsIcons.list,
                                          color: muted(c),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                                cell(
                                  64,
                                  Semantics(
                                    label: '启用' + name,
                                    child: Checkbox(
                                      checked: checked,
                                      onChanged: canEdit
                                          ? (_) => toggle()
                                          : null,
                                    ),
                                  ),
                                ),
                                gap(8),
                                Expanded(
                                  child: GestureDetector(
                                    behavior: HitTestBehavior.opaque,
                                    onTap: canEdit ? toggle : null,
                                    child: Row(
                                      children: [
                                        SizedBox(
                                          width: 30,
                                          child: Text(
                                            (i + 1).toString() + '.',
                                            style: TextStyle(color: muted(c)),
                                          ),
                                        ),
                                        Expanded(
                                          child: Text(
                                            name,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                                if (resets.isNotEmpty)
                                  cell(
                                    116,
                                    resets[name] == null
                                        ? const SizedBox.shrink()
                                        : resetSwitch(resets[name], name),
                                  ),
                                cell(
                                  100,
                                  model['daily'][name] != null
                                      ? actionButton(
                                          WindowsIcons.edit,
                                          '编辑',
                                          canEdit
                                              ? () => editDaily(name)
                                              : null,
                                        )
                                      : const SizedBox.shrink(),
                                ),
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                  ],
                ),
              ),
              gap(8),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 10),
                child: AbsorbPointer(
                  absorbing: !canEdit,
                  child: Editor(
                    task: daily,
                    scope: 'task',
                    request: widget.request,
                    onDone: (result) {
                      if (result != null) update(result);
                    },
                  ),
                ),
              ),
            ]),
          ],
          pinned: true,
          commands: Wrap(
            spacing: 10,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                '已启用 ${enabled.length} / ${order.length}',
                style: TextStyle(color: muted(context)),
              ),
              commandButton(
                enabled.length == order.length ? '取消全选' : '全选',
                canEdit
                    ? () => saveDaily(
                        order,
                        enabled.length == order.length ? [] : order,
                      )
                    : null,
              ),
              taskActions(daily),
            ],
          ),
        );
      },
    );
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
          if (status['frame'] != null)
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 290),
              child: Image.memory(
                base64Decode(status['frame']),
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
    final ready = data['ready'] == true;
    final waiting = data['busy'] == true || busy;
    final versions = List<String>.from(data['versions'] ?? const []);
    final current = data['current'] ?? model['version'];
    final target = versions.contains(updateTarget)
        ? updateTarget
        : data['latest'];
    final progress = data['progress'] as num?;
    Future<void> run(String action, {Data? args}) =>
        command('updates', id: action, args: args);
    return Panel([
      line(
        WindowsIcons.refresh,
        _msg(context, '检查更新'),
        end: _switch(
          data['enabled'] == true,
          waiting || ready ? null : (v) => run('enabled', args: {'value': v}),
        ),
      ),
      gap(16),
      line(
        WindowsIcons.list,
        _msg(context, '更新分支'),
        end: choice(
          [
            {'label': _msg(context, '正式版'), 'value': 'stable'},
            {'label': _msg(context, '开发版'), 'value': 'beta'},
          ],
          data['channel'],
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
            '${_msg(context, '当前版本')} $current',
            style: TextStyle(color: muted(context)),
          ),
          if (!ready)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                actionButton(
                  WindowsIcons.repair,
                  _msg(context, '修复安装'),
                  waiting
                      ? null
                      : () async {
                          if (await ask(
                            context,
                            _msg(context, '修复安装'),
                            _msg(context, '重新下载当前版本并保留用户配置？'),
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
      if (!ready && versions.isNotEmpty) ...[
        gap(12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          alignment: WrapAlignment.end,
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
      if (ready) ...[
        gap(10),
        Align(
          alignment: Alignment.centerRight,
          child: commandButton(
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
    if (model['updates'] == true) ...[
      group(_msg(context, '应用更新')),
      updatePanel(),
    ],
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

class _ResetToday extends StatefulWidget {
  final String name;
  final bool enabled;
  final Future<void> Function() reset;
  const _ResetToday({
    super.key,
    required this.name,
    required this.enabled,
    required this.reset,
  });
  @override
  State<_ResetToday> createState() => _ResetTodayState();
}

class _ResetTodayState extends State<_ResetToday> {
  bool pending = false;
  Future<void> confirm(bool value) async {
    if (!value || pending) return;
    setState(() => pending = true);
    try {
      final name = _msg(context, widget.name);
      final confirmed = await ask(
        context,
        _msg(context, '重置今日状态'),
        _english(context)
            ? "Reset today's local record for $name on the current account? This cannot be undone."
            : '确认重置当前账号「$name」今天的本地记录？此操作无法撤销。',
      );
      if (mounted && confirmed && widget.enabled) await widget.reset();
    } finally {
      if (mounted) setState(() => pending = false);
    }
  }

  @override
  Widget build(BuildContext context) => Semantics(
    label: '${_msg(context, widget.name)} · ${_msg(context, "重置今日状态")}',
    child: ToggleSwitch(
      checked: pending,
      onChanged: widget.enabled && !pending ? confirm : null,
    ),
  );
}
