part of 'main.dart';

extension _DailyPage on _Shell {
  Widget dailyPage() {
    final task = daily;
    final choices = field(task, '启用应用');
    final items = rows(
      choices['choices'],
    ).map((d) => d['value'] as String).toSet();
    final order = {
      ...List<String>.from(field(task, '执行顺序')['value']),
      ...items,
    }.where(items.contains).toList();
    final enabled = List<String>.from(
      choices['value'],
    ).where(items.contains).toSet();
    final editors = model['daily'] as Data? ?? {};
    final resets = model['dailyReset'] as Data? ?? {};
    final byApp = {
      for (final t in tasks)
        if (t['app'] != '') t['app']: t,
    };
    final canEdit =
        !busy &&
        !starting &&
        status['current'] != task['id'] &&
        state(task)['enabled'] != true;
    final all = enabled.length == order.length;
    final en = _english(context);
    void save() => saveDaily(order, order.where(enabled.contains).toList());
    void move(int from, int to) {
      if (!canEdit || from == to) return;
      order.insert(to, order.removeAt(from));
      save();
    }

    final list = _DailyList(
      count: order.length,
      onMove: move,
      itemBuilder: (context, i) {
        final name = order[i];
        final app = (editors[name] ?? resets[name]) as String?;
        final checked = enabled.contains(name);
        void toggle() {
          if (!enabled.remove(name)) enabled.add(name);
          save();
        }

        final config = byApp[app];
        return _DailyRow(
          key: ValueKey(name),
          index: i,
          name: name,
          checked: checked,
          current: status['current'] == task['id'] && activity.task == name,
          details: _dailySummary(
            app,
            rows(config?['fields'] ?? model['dailyDetails']?[app]),
            config?['summaryKey'],
          ),
          onToggle: canEdit ? toggle : null,
          onEdit: app != null && (editors[name] != null || canResetRecords)
              ? () => editDaily(name, app)
              : null,
          hasEditor: app != null,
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
      '${en ? 'Selected' : '已选'} ${enabled.length} / ${order.length}',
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
            mainAxisSize: compact ? MainAxisSize.min : MainAxisSize.max,
            children: [
              if (!compact) gap(38),
              Checkbox(
                key: ValueKey('daily-check-$key'),
                checked: checked,
                onChanged: canEdit ? (_) => toggle() : null,
              ),
              gap(compact ? 8 : 16),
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
      return compact
          ? row
          : Card(
              padding: EdgeInsets.zero,
              borderRadius: BorderRadius.circular(8),
              child: row,
            );
    }

    return LayoutBuilder(
      builder: (context, box) {
        final small = box.maxHeight < 302 || box.maxWidth < 640;
        final short = box.maxHeight < 164;
        final controls = [
          if (launch.isNotEmpty)
            boundary(launch, WindowsIcons.game, compact: small),
          if (close.isNotEmpty)
            boundary(close, WindowsIcons.power_button, compact: small),
        ];
        return Padding(
          padding: EdgeInsets.fromLTRB(16, short ? 4 : 12, 16, 6),
          child: Column(
            children: [
              Row(
                children: [
                  if (!short && box.maxWidth > (en ? 690 : 480)) ...[
                    Text(
                      _msg(context, '一条龙日常'),
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    gap(14),
                  ],
                  Expanded(child: count),
                  select,
                  gap(10),
                  taskActions(task, canStart: enabled.isNotEmpty),
                ],
              ),
              gap(short ? 4 : 10),
              if (!small && launch.isNotEmpty) ...[controls.first, gap(6)],
              Expanded(child: list),
              if (!small && close.isNotEmpty) ...[gap(6), controls.last],
              if (small && controls.isNotEmpty) ...[
                gap(short ? 0 : 4),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: controls,
                ),
              ],
            ],
          ),
        );
      },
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
      child: LayoutBuilder(
        builder: (context, box) {
          final lines = (box.maxHeight / 45).round().clamp(
            1,
            widget.count.clamp(1, 1000),
          );
          return ReorderableList(
            key: const PageStorageKey('daily-list'),
            controller: controller,
            primary: false,
            padding: EdgeInsets.zero,
            itemExtent: (box.maxHeight / lines).clamp(42.0, 50.0),
            itemCount: widget.count,
            onReorderItem: widget.onMove,
            proxyDecorator: (child, index, animation) => Card(
              padding: EdgeInsets.zero,
              backgroundColor: FluentTheme.of(context).scaffoldBackgroundColor,
              borderColor: ink(context),
              child: child,
            ),
            itemBuilder: widget.itemBuilder,
          );
        },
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
    'suibian_temple' => ['adventure_duration', 'auto_manage_enabled'],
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
        rows(
          f['choices'],
        ).where((c) => c['value'] == value).firstOrNull?['label'] ??
        (value is num ? value : null);
    if (display != null && display != '')
      result.add(('$label  $display', null));
  }
  return result;
}

class _DailyRow extends StatelessWidget {
  const _DailyRow({
    super.key,
    required this.index,
    required this.name,
    required this.checked,
    required this.current,
    required this.details,
    required this.onToggle,
    required this.onEdit,
    required this.hasEditor,
  });
  final int index;
  final String name;
  final bool checked, current, hasEditor;
  final List<(String, bool?)> details;
  final VoidCallback? onToggle, onEdit;

  static const icons = {
    '兑换码': WindowsIcons.tag,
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
          width: 38,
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
        final compact = box.maxWidth < 600;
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
                      message: en ? 'Edit $title' : '编辑$title',
                      child: glyph(
                        WindowsIcons.chevron_right,
                        size: 12,
                        color: secondary,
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
