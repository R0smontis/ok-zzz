part of 'main.dart';

Widget _dailyDialog({
  required Widget title,
  required Widget content,
  required List<Widget> actions,
}) => Padding(
  padding: const EdgeInsets.all(20),
  child: ContentDialog(
    constraints: const BoxConstraints.tightFor(width: 560, height: 480),
    title: title,
    content: _ScrollableForm(child: content),
    actions: [
      Wrap(
        alignment: WrapAlignment.end,
        spacing: 8,
        runSpacing: 8,
        children: actions,
      ),
    ],
  ),
);

class _ScrollableForm extends StatefulWidget {
  final Widget child;
  const _ScrollableForm({required this.child, super.key});
  @override
  State<_ScrollableForm> createState() => _ScrollableFormState();
}

class _ScrollableFormState extends State<_ScrollableForm> {
  final controller = _WheelController(keepScrollOffset: false);
  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox.expand(
    child: SingleChildScrollView(
      controller: controller,
      padding: const EdgeInsetsDirectional.only(end: 10),
      child: widget.child,
    ),
  );
}

class Editor extends StatefulWidget {
  final Data task;
  final String scope;
  final Request request;
  final ValueChanged<Data?>? onDone;
  final List<String> periods;
  final bool canReset;
  final ValueChanged<Data>? onRecordChanged;
  const Editor({
    this.onDone,
    this.periods = const [],
    this.canReset = false,
    this.onRecordChanged,
    super.key,
    required this.task,
    required this.scope,
    required this.request,
  });
  @override
  State<Editor> createState() => _Editor();
}

class _Editor extends State<Editor> {
  final values = <String, dynamic>{};
  final controllers = <String, TextEditingController>{};
  bool get instant =>
      widget.onDone != null &&
      (widget.scope == 'settings' || widget.task['id'] == 'OneDragonDailyTask');
  Data bagelChoices = {};

  void finish([Data? result]) {
    if (widget.onDone != null) {
      widget.onDone!(result);
    } else {
      Navigator.pop(context, result);
    }
  }

  Future<void> applySetting(Data f, dynamic value) async {
    final key = f['key'];
    if (value == null || value == values[key]) return;
    setState(() {
      values[key] = value;
      error = '';
    });
    try {
      final result = await widget.request({
        'action': 'save',
        'scope': widget.scope,
        'id': widget.task['id'],
        'values': {key: value},
      });
      if (mounted) {
        if (f['secret'] == true) {
          values[key] = '';
          controllers[key]?.clear();
        }
        finish(result);
      }
    } catch (e) {
      if (mounted && values[key] == value)
        setState(() {
          values[key] = f['value'];
          controllers[key]?.text = stringify(values[key]);
          error = e is FormatException ? e.message : e.toString();
        });
    }
  }

  bool loadingChoices = false;
  String error = '';
  bool saving = false;
  String? resetPeriod;
  bool countsCleared = false;

  void selectPlanPolicy(dynamic option) => setState(() {
    values['reset_plan_times_each_run'] = option == '每次运行';
    values['daily_reset_plan_times'] = option == '每日刷新';
    resetPeriod = null;
  });

  Future<void> resetRecord(String period) async {
    if (saving || !widget.canReset) return;
    final confirmed = await _confirmReset(
      context,
      widget.task['name'],
      period,
      counts: countsOnly,
    );
    if (!mounted || !confirmed || !widget.canReset) return;
    setState(() {
      saving = true;
      error = '';
    });
    try {
      final result = await widget.request({
        'action': _resetAction(period),
        'id': widget.task['app'],
        'confirmed': true,
      });
      if (!mounted) return;
      countsCleared = values.containsKey('plan_list');
      resetPeriod = period;
      widget.onRecordChanged?.call(result);
    } catch (e) {
      if (mounted) error = e is FormatException ? e.message : e.toString();
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  List<Data> get fields => rows(widget.task['fields']);
  @override
  void initState() {
    super.initState();
    for (final f in fields) {
      values[f['key']] = f['value'];
    }
    if (widget.task['app'] == 'bagel') refreshChoices();
  }

  Future<void> refreshChoices({bool changed = false}) async {
    setState(() => loadingChoices = true);
    try {
      final choices = await widget.request({
        'action': 'bagelChoices',
        'map': values['map'],
        'mode': values['mode'],
      });
      if (!mounted) return;
      setState(() {
        bagelChoices = choices;
        if (changed) {
          for (final key in ['difficulty', 'route_override', 'keycard_room']) {
            final options = rows(choices[key]);
            if (options.isNotEmpty &&
                !options.any((o) => o['value'] == values[key])) {
              values[key] = options.first['value'];
            }
          }
        }
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loadingChoices = false);
    }
  }

  @override
  void dispose() {
    for (final c in controllers.values) {
      c.dispose();
    }
    super.dispose();
  }

  bool visible(Data f) {
    if (['启用应用', '执行顺序'].contains(f['key'])) return false;
    if (widget.scope == 'app' && ['结束后', '关机延迟秒'].contains(f['key']))
      return false;
    if (hasPlanPolicy && f['key'] == 'daily_reset_plan_times') return false;
    for (final item in fields) {
      final conditions = rows(item['conditions']);
      if (conditions.any((o) => o['keys'].contains(f['key'])) &&
          (!conditions.any(
                (o) =>
                    o['value'] == values[item['key']] &&
                    o['keys'].contains(f['key']),
              ) ||
              !visible(item)))
        return false;
    }
    return true;
  }

  Future<void> save() async {
    setState(() {
      saving = true;
      error = '';
    });
    try {
      final changes = <String, dynamic>{};
      for (final f in fields) {
        final k = f['key'];
        dynamic v = values[k];
        if (controllers.containsKey(k)) {
          final text = controllers[k]!.text;
          if (f['default'] is int) {
            v = int.tryParse(text);
          } else if (f['default'] is double) {
            v = double.tryParse(text);
          } else if (f['default'] is List || f['default'] is Map) {
            v = jsonDecode(text);
          } else {
            v = text;
          }
          if (v == null) throw FormatException('请检查' + f['label']);
        }
        if (v != f['value']) {
          // Plan edits can predate the confirmed reset. Never re-save old counts.
          if (countsCleared && k == 'plan_list' && v != '') {
            final plans = jsonDecode(v) as List;
            for (final plan in plans.whereType<Data>()) {
              plan['run_times'] = 0;
              if (plan.containsKey('fallback_single_runs'))
                plan['fallback_single_runs'] = 0;
            }
            v = jsonEncode(plans);
          }
          changes[k] = v;
        }
      }
      if (changes.isEmpty) {
        finish();
        return;
      }
      final result = await widget.request({
        'action': 'save',
        'scope': widget.scope,
        'id': widget.task['id'],
        'values': changes,
      });
      if (mounted) finish(result);
    } catch (e) {
      if (mounted)
        setState(() {
          saving = false;
          error = e is FormatException ? e.message : e.toString();
        });
    }
  }

  bool canReset(Data field) =>
      field['secret'] != true &&
      !(widget.scope == 'app' && ['结束后', '关机延迟秒'].contains(field['key'])) &&
      field.containsKey('default') &&
      !['执行顺序', '启用应用'].contains(field['key']);

  Future<void> restoreDefaults() async {
    final changes = <String, dynamic>{
      for (final f in fields.where(canReset))
        if (values[f['key']] != f['default']) f['key']: f['default'],
    };
    if (changes.isEmpty ||
        !await ask(context, '恢复默认', '确认恢复本组的默认设置？') ||
        !mounted)
      return;
    setState(() {
      saving = true;
      error = '';
    });
    try {
      final result = await widget.request({
        'action': 'save',
        'scope': widget.scope,
        'id': widget.task['id'],
        'values': changes,
      });
      if (!mounted) return;
      setState(() {
        values.addAll(changes);
        for (final entry in changes.entries) {
          controllers[entry.key]?.text = stringify(entry.value);
        }
      });
      finish(result);
    } catch (e) {
      if (mounted)
        setState(() => error = e is FormatException ? e.message : e.toString());
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  void reset() {
    setState(() {
      resetPeriod = null;
      for (final f in fields) {
        final key = f['key'];
        if (!canReset(f)) continue;
        values[key] = f['default'];
        controllers[key]?.text = stringify(values[key]);
      }
    });
    if (widget.task['app'] == 'bagel') refreshChoices(changed: true);
  }

  String stringify(dynamic v) =>
      v is List || v is Map ? jsonEncode(v) : v?.toString() ?? '';

  Widget control(Data f, double? menuWidth) {
    final key = f['key'] as String;
    final value = values[key], items = rows(bagelChoices[key] ?? f['choices']);
    void update(dynamic v) {
      if (instant) {
        applySetting(f, v);
        return;
      }
      setState(() => values[key] = v);
      if (widget.task['app'] == 'bagel' && (key == 'map' || key == 'mode'))
        refreshChoices(changed: true);
    }

    if (value is bool && items.isEmpty)
      return _switch(value, update, showState: instant);
    if (items.isNotEmpty)
      return choice(
        items,
        value,
        loadingChoices ? null : update,
        showState: instant,
        width: instant ? (menuWidth ?? 136.0).clamp(136.0, 192.0) : menuWidth,
      );
    if (value is num)
      return SizedBox(
        width: 136,
        height: _controlHeight,
        child: value is int
            ? NumberBox<int>(
                value: value,
                mode: SpinButtonPlacementMode.inline,
                clearButton: false,
                onChanged: (v) {
                  if (v != null) update(v);
                },
              )
            : NumberBox<double>(
                value: value.toDouble(),
                smallChange: 0.1,
                mode: SpinButtonPlacementMode.inline,
                clearButton: false,
                onChanged: (v) {
                  if (v != null) update(v);
                },
              ),
      );
    final multiline =
        f['type'] == 'bagel_record_keys' || value is List || value is Map;
    final c = controllers.putIfAbsent(
      key,
      () => TextEditingController(text: stringify(value)),
    );
    void commitText() {
      if (!instant || !mounted) return;
      try {
        update(value is List || value is Map ? jsonDecode(c.text) : c.text);
      } on FormatException {
        setState(() => error = '请检查' + f['label']);
      }
    }

    return SizedBox(
      height: multiline ? null : _controlHeight,
      width: multiline
          ? double.infinity
          : instant && key != '游戏路径'
          ? 180
          : 246,
      child: Row(
        children: [
          Expanded(
            child: Focus(
              onFocusChange: (focused) {
                if (!focused) commitText();
              },
              child: TextBox(
                onSubmitted: (_) => commitText(),
                controller: c,
                obscureText: f['secret'] == true,
                placeholder: f['configured'] == true ? '已配置，留空保留' : null,
                minLines: multiline ? 3 : 1,
                maxLines: multiline ? 7 : 1,
              ),
            ),
          ),
          if (key == '游戏路径')
            tool(WindowsIcons.folder, '选择游戏程序', () async {
              final file = await openFile(
                acceptedTypeGroups: [
                  const XTypeGroup(
                    label: 'ZenlessZoneZero.exe',
                    extensions: ['exe'],
                  ),
                ],
              );
              if (file != null && mounted) {
                c.text = file.path;
                commitText();
              }
            }),
        ],
      ),
    );
  }

  List<dynamic> list(String key) {
    try {
      return jsonDecode(values[key]) as List;
    } catch (_) {
      return [];
    }
  }

  Widget collection(Data f) {
    final k = f['key'],
        entries = list(k),
        plans = f['type'] == 'charge_plans',
        ordered = f['type'] == 'ordered_choices';
    final choices = rows(f['choices']);
    void apply() => setState(() => values[k] = jsonEncode(entries));
    void move(int i, int dst) {
      entries.insert(dst, entries.removeAt(i));
      apply();
    }

    Future<void> editPlan(int i) async {
      final data = await _showPanel<Data>(
        context: context,
        builder: (c) => PlanEditor(
          request: widget.request,
          hunt: widget.task['app'] == 'notorious_hunt',
          initial: i < 0 ? null : entries[i],
        ),
      );
      if (data != null && mounted) {
        if (i < 0) {
          entries.add(data);
        } else {
          entries[i] = data;
        }
        apply();
      }
    }

    String label(int i) {
      final entry = entries[i];
      if (plans)
        return entry['mission_type_name'].toString() +
            ' · ' +
            entry['plan_times'].toString() +
            ' 次';
      if (ordered)
        return choices
                .where((c) => c['value'] == entry)
                .firstOrNull?['label'] ??
            entry.toString();
      return '第 ' + (i + 1).toString() + ' 步';
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(f['label'], style: const TextStyle(fontWeight: FontWeight.w600)),
        gap(8),
        for (int i = 0; i < entries.length; i++)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Panel([
              Row(
                children: [
                  Expanded(child: Text(label(i))),
                  if (plans) tool(WindowsIcons.edit, '编辑计划', () => editPlan(i)),
                  tool(
                    WindowsIcons.chevron_up,
                    '上移',
                    i == 0 ? null : () => move(i, i - 1),
                  ),
                  tool(
                    WindowsIcons.chevron_down,
                    '下移',
                    i + 1 == entries.length ? null : () => move(i, i + 1),
                  ),
                  tool(WindowsIcons.delete, '移除', () {
                    entries.removeAt(i);
                    apply();
                  }),
                ],
              ),
              if (!plans && !ordered)
                for (final group in ['types', 'qualities'])
                  Wrap(
                    spacing: 10,
                    runSpacing: 5,
                    children: [
                      for (final name in f[group])
                        Checkbox(
                          checked: entries[i][group].contains(name),
                          content: Text(name),
                          onChanged: (on) {
                            final a = entries[i][group];
                            if (on == true) {
                              a.add(name);
                            } else {
                              a.remove(name);
                            }
                            apply();
                          },
                        ),
                    ],
                  ),
            ], padding: 10),
          ),
        if (ordered)
          Align(
            alignment: Alignment.centerLeft,
            child: choice(
              choices.where((c) => !entries.contains(c['value'])).toList(),
              null,
              (v) {
                entries.add(v);
                apply();
              },
            ),
          )
        else
          Align(
            alignment: Alignment.centerLeft,
            child: actionButton(WindowsIcons.add, plans ? '添加计划' : '添加步骤', () {
              if (plans) {
                editPlan(-1);
              } else {
                entries.add({'types': [], 'qualities': []});
                apply();
              }
            }),
          ),
      ],
    );
  }

  Future<void> routes() async {
    try {
      setState(() => error = '');
      final data = await widget.request({
        'action': 'routes',
        'map': values['map'],
        'mode': values['mode'],
      });
      if (!mounted) return;
      await _showPanel<Data>(
        context: context,
        builder: (_) =>
            Editor(task: data, scope: 'routes', request: widget.request),
      );
    } catch (e) {
      if (mounted)
        setState(() => error = e is FormatException ? e.message : e.toString());
    }
  }

  Widget option(Data f, double? menuWidth) {
    if (hasPlanPolicy && f['key'] == 'reset_plan_times_each_run')
      return planPolicy(menuWidth);
    if ([
      'charge_plans',
      'ordered_choices',
      'bagel_clean_steps',
    ].contains(f['type']))
      return collection(f);
    final multiline =
        f['type'] == 'bagel_record_keys' ||
        f['value'] is List ||
        f['value'] is Map;
    if (multiline)
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [Text(f['label']), gap(6), control(f, menuWidth)],
      );
    return Row(
      children: [
        Expanded(child: Text(f['label'])),
        gap(8),
        control(f, menuWidth),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final shown = fields.where(visible).toList();
    final menuWidth = _formMenuWidth(
      context,
      shown
          .where(
            (f) => ![
              'ordered_choices',
              'bagel_clean_steps',
              'charge_plans',
            ].contains(f['type']),
          )
          .map(
            (f) => hasPlanPolicy && f['key'] == 'reset_plan_times_each_run'
                ? policyOptions
                : rows(bagelChoices[f['key']] ?? f['choices']),
          ),
    );
    final form = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (widget.task['app'] == 'bagel')
          Padding(
            padding: const EdgeInsets.only(bottom: 14),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                if (fields.any((f) => f['key'] == 'route_override' && visible(f)))
                  Button(
                    onPressed: saving || loadingChoices || values['route_override'] != ''
                        ? null : routes,
                    child: const Text('出生点路线'),
                  ),
                const SizedBox(width: 10),
                Button(
                  onPressed: saving ? null : () async {
                    try {
                      await widget.request({'action': 'bagelEditor'});
                    } catch (e) {
                      if (mounted) setState(() => error = e.toString());
                    }
                  },
                  child: const Text('可视化路线编辑器'),
                ),
              ],
            ),
          ),
        for (final f in shown)
          Container(
            key: ValueKey(f['key']),
            constraints: BoxConstraints(minHeight: instant ? 56 : 48),
            alignment: Alignment.centerLeft,
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: option(f, menuWidth),
          ),
        if (periods.isNotEmpty) recordButtons(),
        if (error.isNotEmpty)
          InfoBar(
            title: _errorLabel(context, error),
            severity: InfoBarSeverity.error,
          ),
      ],
    );
    if (instant) {
      final changed = fields
          .where(canReset)
          .any((f) => values[f['key']] != f['default']);
      return AbsorbPointer(
        absorbing: saving,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            form,
            if (changed)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Align(
                  alignment: Alignment.centerRight,
                  child: commandButton('恢复默认', saving ? null : restoreDefaults),
                ),
              ),
          ],
        ),
      );
    }
    final actions = [
      if (shown.isNotEmpty) commandButton('恢复默认', saving ? null : reset),
      commandButton('取消', saving ? null : () => finish()),
      if (shown.isNotEmpty)
        commandButton(
          saving ? '保存中' : '保存',
          saving || loadingChoices ? null : save,
          primary: true,
        ),
    ];
    if (widget.onDone != null) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(10, 8, 10, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Divider(),
            gap(8),
            form,
            if (shown.isNotEmpty) gap(12),
            if (shown.isNotEmpty)
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 8,
                children: actions,
              ),
          ],
        ),
      );
    }
    if (widget.scope == 'app') {
      return _dailyDialog(
        title: Text(widget.task['name']),
        content: form,
        actions: actions,
      );
    }
    return ContentDialog(
      constraints: const BoxConstraints(maxWidth: 650, maxHeight: 770),
      title: Text(widget.task['name']),
      content: SingleChildScrollView(child: form),
      actions: actions,
    );
  }
}

class PlanEditor extends StatefulWidget {
  final bool hunt;
  final Data? initial;
  final Request request;
  const PlanEditor({
    super.key,
    required this.hunt,
    required this.request,
    this.initial,
  });
  @override
  State<PlanEditor> createState() => _PlanEditor();
}

class _PlanEditor extends State<PlanEditor> {
  Data row = {}, choices = {};
  bool dual = false, loading = true;
  String error = '';
  @override
  void initState() {
    super.initState();
    load(widget.initial);
  }

  Future<void> load(Data? item, [String? changed]) async {
    setState(() {
      loading = true;
      error = '';
    });
    try {
      final data = await widget.request({
        'action': 'plan',
        'hunt': widget.hunt,
        'row': item,
        'changed': changed,
      });
      if (mounted)
        setState(() {
          row = data['row'];
          choices = data['choices'];
          dual = data['double'];
        });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final labels = {
      if (!widget.hunt) 'category_name': '副本类别',
      'mission_type_name': widget.hunt ? '狩猎目标' : '副本类型',
      if (!widget.hunt && rows(choices['mission_name']).isNotEmpty)
        'mission_name': '副本名称',
      if (rows(choices['level']).isNotEmpty) 'level': '副本等级',
      'auto_battle_config': '战斗模板',
      'predefined_team_idx': '预备编队',
      if (!widget.hunt) 'card_num': '卡片数量',
      if (dual) ...{
        'double_times': '双倍次数',
        'single_times': '单倍次数',
        'double_fallback': '无双倍时',
      } else
        'plan_times': '计划次数',
      if (rows(choices['level']).isNotEmpty)
        'notorious_hunt_buff_num': '狩猎增益编号',
    };
    final menuWidth = _formMenuWidth(
      context,
      labels.keys.map((key) => rows(choices[key])),
    );
    return _dailyDialog(
      title: Text(widget.hunt ? '狩猎计划' : '刷本计划'),
      content: Column(
        children: [
          if (loading)
            const ProgressRing()
          else if (error.isNotEmpty)
            _errorLabel(context, error)
          else
            for (final e in labels.entries)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Row(
                  children: [
                    Expanded(child: Text(e.value)),
                    if (rows(choices[e.key]).isNotEmpty)
                      choice(
                        rows(choices[e.key]),
                        row[e.key],
                        (v) {
                          row[e.key] = v;
                          if (e.key == 'double_fallback' && v != '等体力单倍') {
                            row['fallback_single_runs'] = 0;
                          }
                          if ([
                            'category_name',
                            'mission_type_name',
                          ].contains(e.key)) {
                            load(row, e.key);
                          } else {
                            setState(() {});
                          }
                        },
                        width: menuWidth,
                        maxWidth: 248,
                      )
                    else
                      SizedBox(
                        width: 136,
                        height: _controlHeight,
                        child: NumberBox<int>(
                          value: row[e.key] ?? 0,
                          mode: SpinButtonPlacementMode.inline,
                          clearButton: false,
                          min: dual ? 0 : 1,
                          max: e.key == 'notorious_hunt_buff_num' ? 3 : 99999,
                          onChanged: (v) {
                            if (v != null) setState(() => row[e.key] = v);
                          },
                        ),
                      ),
                  ],
                ),
              ),
        ],
      ),
      actions: [
        commandButton('取消', () => Navigator.pop(context)),
        commandButton(
          '确定',
          loading || error.isNotEmpty
              ? null
              : () {
                  if (dual)
                    row['plan_times'] =
                        (row['single_times'] ?? 0) + (row['double_times'] ?? 0);
                  Navigator.pop(context, row);
                },
          primary: true,
        ),
      ],
    );
  }
}
