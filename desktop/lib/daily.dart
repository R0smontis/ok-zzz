part of 'main.dart';

extension _DailyPage on _Shell {
  Widget dailyPage() {
    final task = daily;
    final choices = field(task, '启用应用');
    final items = rows(choices['choices'])
        .map((d) => d['value'] as String)
        .toSet();
    final removed = List<String>.from(field(task, '已移除应用')['value'] ?? const [])
        .where(items.contains)
        .toSet();
    items.removeAll(removed);
    final order = {
      ...List<String>.from(field(task, '执行顺序')['value']),
      ...items,
    }.where(items.contains).toList();
    final enabled = List<String>.from(choices['value'])
        .where(items.contains)
        .toSet();
    final editors = model['daily'] as Data? ?? {};
    final resets = model['dailyReset'] as Data? ?? {};
    final byApp = {
      for (final t in tasks)
        if (t['app'] != '') t['app']: t,
    };
    bool editable() =>
        mounted &&
        !busy &&
        !starting &&
        status['current'] != task['id'] &&
        state(task)['enabled'] != true;
    final canEdit = editable();
    final all = order.isNotEmpty && enabled.length == order.length;
    final en = _english(context);
    void save({bool membership = false}) => saveDaily(
      order,
      order.where(enabled.contains).toList(),
      removed: membership ? removed.toList() : null,
    );
    void move(int from, int to) {
      if (!editable() || from == to || to < 0 || to >= order.length) return;
      order.insert(to, order.removeAt(from));
      save();
    }

    Future<void> remove(String name) async {
      final confirmed = await ask(
        context,
        _msg(context, '删除任务'),
        en
            ? 'Remove ${_msg(context, name)} from Task sequence? Its settings and records will be kept.'
            : '从序列任务中移除「$name」？配置和运行记录会保留。',
        confirmLabel: en ? 'Delete' : '删除',
      );
      if (!confirmed || !editable()) return;
      dailyEditors.remove(name);
      order.remove(name);
      enabled.remove(name);
      removed.add(name);
      save(membership: true);
    }

    Future<void> restore() async {
      final name = await restoreMenu.showFlyout<String>(
        builder: (menuContext) => MenuFlyout(
          items: [
            for (final item in removed)
              MenuFlyoutItem(
                text: Text(_msg(context, item)),
                closeAfterClick: false,
                onPressed: () => Navigator.pop(menuContext, item),
              ),
          ],
        ),
      );
      if (name == null || !editable()) return;
      removed.remove(name);
      order.add(name);
      save(membership: true);
    }

    final list = _DailyList(
      count: order.length,
      onMove: move,
      itemBuilder: (context, i) {
        final name = order[i];
        final app = name == '邮件'
            ? null
            : (editors[name] ?? resets[name]) as String?;
        final checked = enabled.contains(name);
        void toggle() {
          if (!editable()) return;
          if (!enabled.remove(name)) enabled.add(name);
          save();
        }

        final config = byApp[app];
        final options = dailyEditors[name];
        final data = options?.data;
        final expanded = options != null;
        final hasOptions =
            app != null &&
            (editors[name] != null || canResetRecords || expanded);
        void expand() {
          if (!editable() || app == null) return;
          // The bridge uses the same task instance for shared app settings.
          if (expanded) {
            setDailyEditor(name, null);
          } else if (editors[name] == null) {
            setDailyEditor(name, {'id': app, 'name': name, 'fields': <Data>[]});
          } else if (config != null) {
            setDailyEditor(name, {...config, 'id': app});
          } else {
            setDailyEditor(
              name,
              widget.request({'action': 'editor', 'id': app}),
            );
          }
        }

        void run(String mode) {
          if (editable()) taskAction(task, 'start', mode: mode, name: name);
        }

        Future<void> showMenu(TapUpDetails tap) async {
          if (!editable() || dailyMenu.isOpen) return;
          // Close the flyout before opening a confirmation dialog on this navigator.
          final action = await dailyMenu.showFlyout<VoidCallback>(
            position: tap.globalPosition,
            builder: (menuContext) => _dailyCommands(
              menuContext,
              checked: checked,
              expanded: expanded,
              runFrom: order.skip(i).any(enabled.contains)
                  ? () => run('from')
                  : null,
              runSingle: () => run('single'),
              toggle: toggle,
              expand: hasOptions ? expand : null,
              index: i,
              last: order.length - 1,
              move: (to) => move(i, to),
              remove: () => remove(name),
            ),
          );
          if (editable()) action?.call();
        }

        return _DailyEntry(
          key: ValueKey(name),
          header: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onSecondaryTapUp: canEdit ? showMenu : null,
            child: SizedBox(
              height: 46,
              child: _DailyRow(
                index: i,
                name: name,
                checked: checked,
                current:
                    status['current'] == task['id'] && activity.task == name,
                details: _dailySummary(
                  app,
                  rows(config?['fields'] ?? model['dailyDetails']?[app]),
                  config?['summaryKey'],
                ),
                onToggle: canEdit ? toggle : null,
                onEdit: hasOptions && canEdit ? expand : null,
                hasEditor: app != null,
                expanded: expanded,
              ),
            ),
          ),
          options: options == null || app == null
              ? null
              : FutureBuilder<Data>(
                  initialData: data is Data ? data : null,
                  future: data is Future<Data> ? data : null,
                  builder: (context, snapshot) {
                    if (snapshot.hasError) {
                      return InfoBar(
                        title: _errorLabel(context, message(snapshot.error!)),
                        severity: InfoBarSeverity.error,
                      );
                    }
                    if (!snapshot.hasData) return const SizedBox.shrink();
                    return AbsorbPointer(
                      absorbing: !canEdit,
                      child: LayoutBuilder(
                        builder: (context, box) => Editor(
                          key: ValueKey('daily-form-$app'),
                          inlineStart: _DailyRow.nameStart(box.maxWidth),
                          task: {...snapshot.data!, 'app': app},
                          request: taskRequest,
                          scope: 'app',
                          draft: options.draft,
                          periods: resetPeriods(app),
                          canReset: canResetRecords,
                          onRecordChanged: update,
                          onDone: savedTask,
                          onSaveError: showError,
                        ),
                      ),
                    );
                  },
                ),
        );
      },
    );
    final select = actionButton(
      WindowsIcons.multi_select,
      all ? (en ? 'Clear selection' : '取消全选') : _msg(context, '全选'),
      canEdit && order.isNotEmpty
          ? () => saveDaily(order, all ? [] : order)
          : null,
    );
    final launch = field(task, '启动游戏');
    final close = field(task, '关闭游戏');
    final count = Text(
      en
          ? '${enabled.length} ${enabled.length == 1 ? 'task' : 'tasks'} selected'
          : '已选 ${enabled.length} 个任务',
      style: TextStyle(color: muted(context), fontSize: 13),
    );
    Widget boundary(Data option, IconData icon, {bool compact = false}) {
      final key = option['key'] as String;
      final checked = option['value'] == true;
      void toggle() => command(
        'save',
        id: task['id'],
        args: {
          'scope': 'task',
          'values': {key: !checked},
        },
      );
      final row = HoverButton(
        onPressed: canEdit ? toggle : null,
        builder: (context, states) => AnimatedContainer(
          duration: const Duration(milliseconds: 100),
          height: compact ? 32 : 40,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(7),
            color: muted(context).withValues(alpha: states.isHovered ? .07 : 0),
          ),
          child: Row(
            children: [
              gap(_DailyRow.gripWidth),
              Checkbox(
                key: ValueKey('daily-check-$key'),
                checked: checked,
                onChanged: canEdit ? (_) => toggle() : null,
              ),
              gap(compact ? 10 : 16),
              if (!compact) ...[glyph(icon, color: muted(context)), gap(9)],
              Text(
                _msg(context, key),
                style: TextStyle(color: checked ? null : muted(context)),
              ),
              if (!compact && key == '启动游戏' && (connected || starting)) ...[
                const Spacer(),
                Status(_msg(context, starting ? '正在启动' : '已连接'), connected),
                gap(18),
              ],
            ],
          ),
        ),
      );
      return Card(
        padding: EdgeInsets.zero,
        borderRadius: BorderRadius.circular(8),
        child: row,
      );
    }

    return LayoutBuilder(
      builder: (context, box) {
        final small = box.maxWidth < 640;
        return Padding(
          padding: const EdgeInsets.fromLTRB(16, 6, 16, 6),
          child: Column(
            children: [
              Row(
                children: [
                  if (box.maxWidth > (en ? 690 : 480)) ...[
                    Text(
                      _msg(context, '序列任务'),
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    gap(14),
                  ],
                  Expanded(child: count),
                  if (removed.isNotEmpty) ...[
                    FlyoutTarget(
                      controller: restoreMenu,
                      child: KeyedSubtree(
                        key: const ValueKey('daily-add'),
                        child: tool(
                          WindowsIcons.add,
                          _msg(context, '添加任务'),
                          canEdit ? restore : null,
                        ),
                      ),
                    ),
                    gap(6),
                  ],
                  select,
                  gap(10),
                  taskActions(task, canStart: enabled.isNotEmpty),
                ],
              ),
              if (launch.isNotEmpty) ...[
                gap(4),
                boundary(launch, WindowsIcons.game, compact: small),
              ],
              gap(6),
              Expanded(
                child: FlyoutTarget(controller: dailyMenu, child: list),
              ),
              if (close.isNotEmpty) ...[
                gap(6),
                boundary(close, WindowsIcons.power_button, compact: small),
              ],
            ],
          ),
        );
      },
    );
  }
}

MenuFlyout _dailyCommands(
  BuildContext context, {
  required bool checked,
  required bool expanded,
  required VoidCallback? runFrom,
  required VoidCallback runSingle,
  required VoidCallback toggle,
  required VoidCallback? expand,
  required int index,
  required int last,
  required ValueChanged<int> move,
  required VoidCallback remove,
}) {
  MenuFlyoutItem item(
    Widget icon,
    String label,
    VoidCallback? action, {
    Color? color,
  }) => MenuFlyoutItem(
    leading: SizedBox.square(dimension: 16, child: Center(child: icon)),
    text: Text(
      _msg(context, label),
      style: color == null ? null : TextStyle(color: color),
    ),
    closeAfterClick: false,
    onPressed: action == null ? null : () => Navigator.pop(context, action),
  );
  return MenuFlyout(
    constraints: const BoxConstraints(minWidth: 172, maxWidth: 260),
    items: [
      item(const Icon(FluentIcons.play_resume, size: 16), '从此处运行', runFrom),
      item(glyph(WindowsIcons.play), '单独运行', runSingle),
      MenuFlyoutSeparator(),
      item(
        glyph(checked ? WindowsIcons.toggle_right : WindowsIcons.toggle_left),
        checked ? '禁用任务' : '启用任务',
        toggle,
      ),
      if (expand != null)
        item(
          glyph(
            expanded ? WindowsIcons.chevron_up : WindowsIcons.chevron_down,
            size: 12,
          ),
          expanded ? '收起选项' : '展开选项',
          expand,
        ),
      MenuFlyoutSeparator(),
      item(
        glyph(WindowsIcons.chevron_up, size: 12),
        '上移',
        index > 0 ? () => move(index - 1) : null,
      ),
      item(
        glyph(WindowsIcons.chevron_down, size: 12),
        '下移',
        index < last ? () => move(index + 1) : null,
      ),
      item(
        const Icon(FluentIcons.double_chevron_up, size: 14),
        '置顶',
        index > 0 ? () => move(0) : null,
      ),
      item(
        const Icon(FluentIcons.double_chevron_down, size: 14),
        '置底',
        index < last ? () => move(last) : null,
      ),
      MenuFlyoutSeparator(),
      item(
        glyph(WindowsIcons.delete, color: Colors.red),
        '删除任务',
        remove,
        color: Colors.red,
      ),
    ],
  );
}

class _DailyEntry extends StatefulWidget {
  const _DailyEntry({required super.key, required this.header, this.options});
  final Widget header;
  final Widget? options;
  @override
  State<_DailyEntry> createState() => _DailyEntryState();
}

class _DailyEntryState extends State<_DailyEntry>
    with AutomaticKeepAliveClientMixin {
  bool reveal = false;
  @override
  bool get wantKeepAlive => widget.options != null;

  @override
  void didUpdateWidget(_DailyEntry oldWidget) {
    super.didUpdateWidget(oldWidget);
    if ((oldWidget.options == null) != (widget.options == null)) {
      reveal = wantKeepAlive;
      updateKeepAlive();
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        widget.header,
        AnimatedSize(
          duration: const Duration(milliseconds: 150),
          curve: Curves.easeOutCubic,
          alignment: Alignment.topCenter,
          onEnd: () {
            if (!reveal) return;
            reveal = false;
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (!mounted || !wantKeepAlive) return;
              final tall =
                  context.size!.height >
                  Scrollable.of(context).position.viewportDimension;
              Scrollable.ensureVisible(
                context,
                alignmentPolicy: tall
                    ? ScrollPositionAlignmentPolicy.explicit
                    : ScrollPositionAlignmentPolicy.keepVisibleAtEnd,
                duration: const Duration(milliseconds: 150),
                curve: Curves.easeOutCubic,
              );
            });
          },
          child: widget.options ?? const SizedBox.shrink(),
        ),
      ],
    );
  }
}

class _DailyList extends StatefulWidget {
  const _DailyList({
    required this.count,
    required this.onMove,
    required this.itemBuilder,
  });
  final int count;
  final ReorderCallback onMove;
  final IndexedWidgetBuilder itemBuilder;
  @override
  State<_DailyList> createState() => _DailyListState();
}

class _DailyListState extends State<_DailyList> {
  final controller = _WheelController();
  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Card(
    borderRadius: BorderRadius.circular(8),
    padding: EdgeInsets.zero,
    child: ClipRRect(
      borderRadius: BorderRadius.circular(8),
      child: ReorderableList(
        key: const PageStorageKey('daily-list'),
        controller: controller,
        primary: false,
        padding: EdgeInsets.zero,
        itemCount: widget.count,
        onReorderItem: widget.onMove,
        proxyDecorator: (child, index, animation) => Card(
          padding: EdgeInsets.zero,
          backgroundColor: FluentTheme.of(context).scaffoldBackgroundColor,
          borderColor: ink(context),
          child: child,
        ),
        itemBuilder: widget.itemBuilder,
      ),
    ),
  );
}

// Only show display choices and scalar settings, never free text or serialized plans.
List<(String, bool?)> _dailySummary(
  String? app,
  List<Data> fields,
  String? primary,
) {
  final keys = switch (app) {
    'daily_signin' => ['selected_sign'],
    'coffee' => ['transport_point', 'run_charge_plan_afterwards'],
    'charge_plan' => ['restore_charge', 'loop', 'reset_plan_times_each_run'],
    'notorious_hunt' => ['weekly_challenge_start_weekday', 'loop'],
    'withered_domain' ||
    'lost_void' => ['mission_name', 'daily_plan_times', 'weekly_plan_times'],
    'drive_disc_dismantle' => ['dismantle_level', 'dismantle_abandon'],
    'suibian_temple' => [
      'adventure_duration',
      'craft_quantity_limit',
      'auto_manage_enabled',
    ],
    'shiyu_defense' => [
      'critical_max_node_idx',
      'critical_team_1',
      'critical_team_2',
    ],
    'intel_board' => ['auto_battle_config', 'exp_grind_mode'],
    _ => [if (primary != null) primary],
  };
  final result = <(String, bool?)>[];
  for (final key in keys) {
    final f = fields.where((f) => f['key'] == key).firstOrNull;
    if (f == null || f['secret'] == true) continue;
    if (key == 'reset_plan_times_each_run') {
      final daily = fields
          .where((item) => item['key'] == 'daily_reset_plan_times')
          .firstOrNull;
      result.add((_planResetLabel(f['value'], daily?['value']), null));
      continue;
    }
    final label =
        const {
          'selected_sign': '签到地点',
          'restore_charge': '体力恢复',
          'critical_max_node_idx': '最大节点',
          'critical_team_1': '第一队',
          'critical_team_2': '第二队',
          'craft_quantity_limit': '制造上限',
          'weekly_challenge_start_weekday': '开始日',
          'run_charge_plan_afterwards': '接着刷本',
          'daily_plan_times': '每日次数',
          'weekly_plan_times': '每周次数',
          'dismantle_abandon': '拆解已弃置',
        }[key] ??
        f['label'];
    if (label == null || label == key) continue;
    final value = f['value'];
    if (value is bool) {
      result.add((label, value));
      continue;
    }
    final display =
        rows(f['choices'])
            .where((c) => c['value'] == value)
            .firstOrNull?['label'] ??
        (value is num ? value : null);
    if (display != null && display != '')
      result.add(('$label  $display', null));
  }
  return result;
}

class _DailyRow extends StatelessWidget {
  const _DailyRow({
    required this.index,
    required this.name,
    required this.checked,
    required this.current,
    required this.details,
    required this.onToggle,
    required this.onEdit,
    required this.hasEditor,
    required this.expanded,
  });
  final int index;
  final String name;
  final bool checked, current, hasEditor, expanded;
  final List<(String, bool?)> details;
  final VoidCallback? onToggle, onEdit;

  static const gripWidth = 38.0, checkWidth = 20.0;
  static bool compactAt(double width) => width < 600;
  static double nameStart(double width) =>
      gripWidth + checkWidth + (compactAt(width) ? 10 : 16 + 16 + 9);

  static const icons = {
    '邮件': WindowsIcons.mail,
    '每日签到': WindowsIcons.calendar_day,
    '录像店营业': WindowsIcons.video,
    '咖啡店': WindowsIcons.cafe,
    '体力刷本': WindowsIcons.lightning_bolt,
    '活跃度奖励': WindowsIcons.favorite_star,
    '丽都城募': WindowsIcons.city_next,
    '丽都周纪 (领奖励)': WindowsIcons.calendar,
    '恶名狩猎': WindowsIcons.flag,
    '迷失之地': WindowsIcons.world,
    '枯萎之都': WindowsIcons.globe,
    '式舆防卫战': WindowsIcons.shield,
    '情报板': WindowsIcons.check_list,
    '随便观': WindowsIcons.shop,
    '锄大地': WindowsIcons.map_pin,
    '真·拿命验收': WindowsIcons.game,
    '驱动盘拆解': WindowsIcons.repair,
  };

  @override
  Widget build(BuildContext context) {
    final secondary = muted(context);
    final accent = ink(context);
    final en = _english(context);
    final title = _msg(context, name);
    final editable = onToggle != null;
    final grip = ReorderableDragStartListener(
      key: ValueKey('daily-drag-$name'),
      index: index,
      enabled: editable,
      child: MouseRegion(
        cursor: editable ? SystemMouseCursors.grab : SystemMouseCursors.basic,
        child: SizedBox(
          width: gripWidth,
          height: double.infinity,
          child: Tooltip(
            message: en ? 'Drag to reorder' : '拖动排序',
            child: Icon(
              FluentIcons.gripper_dots_vertical,
              size: 14,
              color: secondary,
            ),
          ),
        ),
      ),
    );
    return LayoutBuilder(
      builder: (context, box) {
        final compact = compactAt(box.maxWidth);
        final body = Row(
          children: [
            grip,
            Semantics(
              label: en ? 'Enable $title' : '启用$title',
              child: Checkbox(
                key: ValueKey('daily-check-$name'),
                checked: checked,
                onChanged: editable ? (_) => onToggle!() : null,
              ),
            ),
            gap(compact ? 10 : 16),
            if (!compact) ...[
              glyph(
                icons[name] ?? WindowsIcons.apps,
                color: current ? accent : secondary,
              ),
              gap(9),
            ],
            Expanded(
              child: LayoutBuilder(
                builder: (context, inner) {
                  final nameText = Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: current
                          ? accent
                          : checked
                          ? null
                          : secondary,
                      fontWeight: current ? FontWeight.w600 : FontWeight.w400,
                    ),
                  );
                  final column = en
                      ? 178.0
                      : compact
                      ? 114.0
                      : 148.0;
                  if (details.isEmpty || inner.maxWidth < column + 84)
                    return nameText;
                  final count = ((inner.maxWidth - column) / 150).floor().clamp(
                    1,
                    details.length,
                  );
                  return Row(
                    children: [
                      SizedBox(width: column, child: nameText),
                      for (final (label, flag) in details.take(count))
                        Flexible(
                          child: Padding(
                            padding: const EdgeInsets.only(right: 18),
                            child: Tooltip(
                              message:
                                  _msg(context, label) +
                                  (flag == null
                                      ? ''
                                      : flag
                                      ? (en ? ' · On' : ' · 开')
                                      : (en ? ' · Off' : ' · 关')),
                              child: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  if (flag != null) ...[
                                    Container(
                                      width: 6,
                                      height: 6,
                                      decoration: BoxDecoration(
                                        shape: BoxShape.circle,
                                        color: flag
                                            ? const Color(0xff0aae78)
                                            : secondary.withValues(alpha: .52),
                                      ),
                                    ),
                                    gap(6),
                                  ],
                                  Flexible(
                                    child: Text(
                                      _msg(context, label),
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: TextStyle(
                                        fontSize: 12,
                                        color: secondary,
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                    ],
                  );
                },
              ),
            ),
            SizedBox(
              width: compact ? 38 : 52,
              child: !hasEditor || onEdit == null
                  ? null
                  : Tooltip(
                      key: ValueKey('daily-edit-$name'),
                      message: _msg(context, expanded ? '收起选项' : '展开选项'),
                      child: AnimatedRotation(
                        turns: expanded ? .5 : 0,
                        duration: const Duration(milliseconds: 150),
                        child: glyph(
                          WindowsIcons.chevron_down,
                          size: 12,
                          color: secondary,
                        ),
                      ),
                    ),
            ),
          ],
        );
        return HoverButton(
          key: ValueKey('daily-row-$name'),
          onPressed: editable && hasEditor ? onEdit : onToggle,
          builder: (context, states) => AnimatedContainer(
            duration: const Duration(milliseconds: 100),
            curve: Curves.easeOut,
            decoration: BoxDecoration(
              color: current
                  ? accent.withValues(alpha: .09)
                  : secondary.withValues(
                      alpha: states.isPressed
                          ? .12
                          : states.isHovered || states.isFocused
                          ? .07
                          : 0,
                    ),
              border: index == 0
                  ? null
                  : Border(
                      top: BorderSide(color: secondary.withValues(alpha: .15)),
                    ),
            ),
            child: body,
          ),
        );
      },
    );
  }
}
