part of 'main.dart';

extension Pages on _Shell {
  Widget section(String title, List<Widget> content, {Widget? end}) => Panel([
    Row(
      children: [
        Expanded(
          child: Text(
            title,
            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
          ),
        ),
        if (end != null) end,
      ],
    ),
    gap(10),
    const Divider(),
    gap(6),
    ...content,
  ], padding: 12);

  Widget connection() {
    final path = status['path'] ?? '';
    final devices = rows(status['devices']);
    final current = tasks
        .where((t) => t['id'] == status['current'])
        .firstOrNull;
    final captures = section('截图方式', [
      modeTile('WGC', 'WGC', 'Windows 10 及以上', WindowsIcons.view, 'capture'),
      modeTile(
        'BitBlt_RenderFull',
        'BitBlt 完整渲染',
        null,
        WindowsIcons.tiles,
        'capture',
      ),
      modeTile('BitBlt', 'BitBlt', null, WindowsIcons.camera, 'capture'),
    ]);
    final inputs = section('交互方式', [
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
    ]);
    return ListView(
      key: const PageStorageKey('游戏连接'),
      padding: const EdgeInsets.fromLTRB(20, 18, 20, 20),
      children: [
        Panel([
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            runSpacing: 10,
            spacing: 12,
            children: [
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  glyph(WindowsIcons.game, size: 22, color: ink(context)),
                  gap(12),
                  const Text(
                    '游戏连接',
                    style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
                  ),
                ],
              ),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  if (status['isolated'] == true)
                    Button(
                      onPressed: locked
                          ? null
                          : () async {
                              if (await ask(
                                context,
                                '关闭后台游戏',
                                '确认退出当前后台运行的绝区零？',
                              ))
                                await command('closeGame');
                            },
                      child: const Text('关闭游戏'),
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
                        ? '暂停运行'
                        : connected
                        ? '开始运行'
                        : '启动游戏',
                    busy || starting
                        ? null
                        : () => command(active ? 'toggle' : 'connect'),
                    primary: true,
                  ),
                ],
              ),
            ],
          ),
        ], padding: 16),
        if (active || starting || current != null) ...[
          gap(10),
          Panel([
            line(
              WindowsIcons.play,
              current?['name'] ?? (starting ? '正在连接游戏' : '常驻助手'),
              end: Status(
                starting
                    ? '正在启动'
                    : active
                    ? '运行中'
                    : '已暂停',
                active,
              ),
            ),
            if (current != null) taskInfo(current),
          ]),
        ],
        gap(16),
        section('游戏窗口', [
          if (devices.isEmpty)
            Padding(
              padding: const EdgeInsets.all(12),
              child: Center(
                child: Text('未发现游戏窗口', style: TextStyle(color: muted(context))),
              ),
            ),
          for (final d in devices)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
              child: line(
                WindowsIcons.system,
                d['name'] ?? '绝区零',
                detail: d['detail'],
                end: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Status(
                      d['connected'] == true ? '已连接' : '未连接',
                      d['connected'] == true,
                    ),
                    if (devices.length > 1) ...[
                      gap(10),
                      Button(
                        onPressed: locked || d['id'] == status['selected']
                            ? null
                            : () => command('device', id: d['id']),
                        child: Text(
                          d['id'] == status['selected'] ? '已选择' : '选择',
                        ),
                      ),
                    ],
                  ],
                ),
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
        ]),
        gap(16),
        LayoutBuilder(
          builder: (c, b) {
            if (b.maxWidth < 470) return spacing([captures, inputs]);
            return IntrinsicHeight(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Expanded(child: captures),
                  gap(16),
                  Expanded(child: inputs),
                ],
              ),
            );
          },
        ),
        gap(16),
        section('调试', [
          gap(4),
          Wrap(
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
        ]),
      ],
    );
  }

  Future<void> viewLog() async {
    try {
      final result = await widget.request({'action': 'log'});
      if (!mounted) return;
      await showDialog<void>(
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
    String field,
  ) {
    final selected = status[field] == id;
    final change = locked || selected ? null : () => command(field, id: id);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: HoverButton(
        onPressed: change,
        builder: (c, states) => Container(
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
          child: line(
            icon,
            label,
            detail: detail,
            end: selected
                ? glyph(WindowsIcons.check_mark, color: ink(c))
                : null,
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
        primary: task['id'] == daily['id'],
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

  Widget taskInfo(Data t) {
    final data = state(t)['info'] as Data? ?? {};
    if (data.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Divider(),
          gap(8),
          for (final e in data.entries)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  SizedBox(
                    width: 110,
                    child: Text(e.key, style: TextStyle(color: muted(context))),
                  ),
                  Expanded(child: Text(e.value.toString())),
                ],
              ),
            ),
        ],
      ),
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
    return Panel([
      line(
        icon,
        t['name'],
        detail: detail,
        end: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            taskActions(t),
            if (rows(t['fields']).isNotEmpty) ...[
              gap(10),
              tool(WindowsIcons.chevron_down, '配置' + t['name'], () => edit(t)),
            ],
          ],
        ),
      ),
      taskInfo(t),
    ], padding: 11);
  }

  Widget assistants() => layout(
    '常驻助手',
    [spacing(tasks.where((t) => t['trigger'] && !t['debug']).map(taskCard))],
    commands: actionButton(
      active ? WindowsIcons.pause : WindowsIcons.play,
      active ? '暂停运行' : '开始运行',
      busy || starting ? null : () => command('toggle'),
      primary: true,
    ),
  );

  Widget taskList() {
    const groups = {
      '战斗': ['charge_plan', 'notorious_hunt', 'shiyu_defense', 'life_on_line'],
      '探索': ['withered_domain', 'lost_void', 'world_patrol', 'bagel'],
      '日常': [
        'suibian_temple',
        'intel_board',
        'commission_assistant',
        'random_play',
      ],
      '工具': ['drive_disc_dismantle', 'redemption_code'],
    };
    final visible = tasks
        .where(
          (t) =>
              !t['trigger'] &&
              !t['debug'] &&
              t != daily &&
              (state(t)['enabled'] == true ||
                  ((filter == '全部' || groups[filter]!.contains(t['app'])) &&
                      (t['name'].toString().toLowerCase().contains(
                            query.toLowerCase(),
                          ) ||
                          t['app'].toString().toLowerCase().contains(
                            query.toLowerCase(),
                          )))),
        )
        .toList();
    return layout(
      '任务',
      [
        if (visible.isEmpty)
          const Center(child: Text('没有匹配的任务'))
        else
          spacing(visible.map(taskCard)),
      ],
      commands: Wrap(
        spacing: 10,
        runSpacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            visible.length.toString() + ' 项',
            style: TextStyle(color: muted(context)),
          ),
          choice(
            [
              {'value': '全部', 'label': '全部分类'},
              for (final g in groups.keys) {'value': g, 'label': g},
            ],
            filter,
            (v) => filterTasks(category: v),
            width: 116,
          ),
          SizedBox(
            width: 220,
            child: TextBox(
              placeholder: '搜索任务',
              prefix: Padding(
                padding: const EdgeInsets.only(left: 10),
                child: glyph(WindowsIcons.search),
              ),
              onChanged: (s) => filterTasks(text: s.trim()),
            ),
          ),
        ],
      ),
    );
  }

  Widget dailyPage() {
    final enabled = List<String>.from(field(daily, '启用应用')['value']);
    final items = rows(
      field(daily, '启用应用')['choices'],
    ).map((d) => d['value'] as String).toList();
    final order = {
      ...List<String>.from(field(daily, '执行顺序')['value']),
      ...items,
    }.where(items.contains).toList();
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
    return layout('一条龙日常', [
      if ((state(daily)['info'] as Map? ?? {}).isNotEmpty)
        Panel([taskInfo(daily)]),
      Panel([
        Row(
          children: [
            Expanded(
              child: Text(
                '已启用 ' +
                    enabled.length.toString() +
                    ' / ' +
                    order.length.toString(),
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
            ),
            Button(
              onPressed: canEdit
                  ? () => saveDaily(
                      order,
                      enabled.length == order.length ? [] : order,
                    )
                  : null,
              child: Text(enabled.length == order.length ? '取消全选' : '全选'),
            ),
            gap(8),
            tool(WindowsIcons.settings, '完成后操作', () => edit(daily)),
          ],
        ),
        gap(10),
        DecoratedBox(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: muted(context).withValues(alpha: .2)),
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
                    cell(100, const Text('设置')),
                  ],
                ),
              ),
              const Divider(),
              SizedBox(
                height: 42.0 * order.length.clamp(1, 10),
                child: ReorderableList(
                  itemExtent: 42,
                  primary: false,
                  itemCount: order.length,
                  onReorderItem: (i, j) {
                    if (canEdit) move(i, j);
                  },
                  itemBuilder: (c, i) {
                    final name = order[i], checked = enabled.contains(name);
                    void toggle() {
                      if (checked) {
                        enabled.remove(name);
                      } else {
                        enabled.add(name);
                      }
                      saveDaily(order, order.where(enabled.contains).toList());
                    }

                    return Container(
                      key: ValueKey(name),
                      color: i.isEven ? muted(c).withValues(alpha: .045) : null,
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
                                onChanged: canEdit ? (_) => toggle() : null,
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
                                  Text(
                                    (i + 1).toString() + '.  ',
                                    style: TextStyle(color: muted(c)),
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
                          cell(
                            100,
                            model['daily'][name] != null
                                ? actionButton(
                                    WindowsIcons.edit,
                                    '编辑',
                                    canEdit ? () => editDaily(name) : null,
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
      ]),
    ], commands: taskActions(daily));
  }

  Widget debug() {
    final live = status['live'] == true, owned = status['control'] == true;
    return layout('调试', [
      Panel([
        line(
          WindowsIcons.view,
          '实时监控',
          detail: status['captureError'],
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
                Button(
                  onPressed: () => command('release'),
                  child: const Text('释放控制'),
                )
              else
                for (final mode in ['gamepad', 'messages'])
                  Button(
                    onPressed: () async {
                      if (await ask(context, '接管游戏', '停止自动任务并接管游戏控制？'))
                        await command(mode);
                    },
                    child: Text(mode == 'gamepad' ? '手柄接管' : '窗口消息接管'),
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

  Widget notifications() => layout(
    '通知',
    [
      for (final s in settings.where((s) => s['id'] == 'Notification')) ...[
        Panel([
          line(
            WindowsIcons.ringer,
            '通知渠道',
            end: Button(
              onPressed: () => edit(s, scope: 'settings'),
              child: const Text('编辑'),
            ),
          ),
        ]),
        gap(12),
      ],
      if (rows(status['messages']).isEmpty)
        const Panel([Center(child: Text('暂无通知'))]),
      for (final m in rows(status['messages']))
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Panel([
            line(
              m['error'] ? WindowsIcons.bug : WindowsIcons.info,
              m['title'],
              end: Text(m['time']),
            ),
            gap(8),
            Text(m['text']),
          ]),
        ),
    ],
    commands: Button(
      onPressed: () => command('clear'),
      child: const Text('清空'),
    ),
  );
  Widget preferences() => layout('设置', [
    spacing(
      settings
          .where((s) => s['id'] != 'Notification')
          .map(
            (s) => Panel([
              line(
                const {
                      'Game Hotkey Config': WindowsIcons.game,
                      'Notification': WindowsIcons.ringer,
                      '游戏安装设置': WindowsIcons.folder,
                      '识别计算设置': WindowsIcons.system,
                      '阶段超时检测': WindowsIcons.shield,
                    }[s['id']] ??
                    WindowsIcons.settings,
                s['name'],
                end: Button(
                  onPressed: () => edit(s, scope: 'settings'),
                  child: const Text('编辑'),
                ),
              ),
            ]),
          ),
    ),
  ]);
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
          const Spacer(),
          if (model['launcher'] == true)
            Button(
              onPressed: locked ? null : () => command('launcher'),
              child: const Text('打开启动器'),
            ),
        ],
      ),
    ]),
    if (model['updates'] == true) ...[
      group('检查更新'),
      Panel([
        line(
          WindowsIcons.refresh,
          status['update']?['text'] ?? '当前版本 ' + model['version'],
          end: Wrap(
            spacing: 8,
            children: [
              for (final beta in [false, true])
                Button(
                  onPressed: status['update']?['busy'] == true
                      ? null
                      : () => command('updates', args: {'prerelease': beta}),
                  child: Text(beta ? '含预发布版' : '正式版'),
                ),
            ],
          ),
        ),
        if ((status['update']?['notes'] ?? '').isNotEmpty) ...[
          gap(12),
          Text(status['update']['notes']),
        ],
      ]),
    ],
    group('项目与支持'),
    for (final pair in const {
      'github': '项目主页',
      'download': '下载更新',
      'faq': '问题反馈',
      'ok-script': 'ok-script',
    }.entries)
      Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Panel([
          line(
            WindowsIcons.link,
            pair.value,
            end: Button(
              onPressed: () => command('link', id: pair.key),
              child: const Text('打开'),
            ),
          ),
        ]),
      ),
  ]);
}
