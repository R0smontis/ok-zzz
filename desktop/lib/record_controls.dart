part of 'main.dart';

extension _RecordAccess on _Shell {
  bool get canResetRecords =>
      !locked &&
      (status['current'] ?? '') == '' &&
      status['live'] != true &&
      !tasks.any((t) => state(t)['enabled'] == true);

  List<String> resetPeriods(String? app) {
    if (app == null || app.isEmpty) return const [];
    final periods = model['resetPeriods']?[app] as List?;
    if (periods != null) return periods.cast<String>();
    return (model['dailyReset'] as Data? ?? {}).containsValue(app)
        ? const ['today']
        : const [];
  }
}

String _resetAction(String period) =>
    period == 'week' ? 'resetWeek' : 'resetToday';

String _resetLabel(String period, bool counts) => counts
    ? '重置次数'
    : period == 'week'
    ? '重置本周'
    : '重置今日';

Future<bool> _confirmReset(
  BuildContext context,
  String name,
  String period, {
  bool direct = false,
  bool counts = false,
}) {
  final weekly = period == 'week';
  final title = _msg(context, name);
  final label = _msg(context, _resetLabel(period, counts));
  final target = counts
      ? '的计划次数'
      : weekly
      ? '本周的本地记录'
      : '今天的本地记录';
  final enTarget = counts
      ? 'plan counts'
      : weekly
      ? 'weekly record'
      : 'daily record';
  return ask(
    context,
    direct ? title : label,
    _english(context)
        ? 'Reset the local $enTarget for $title on the current account? This cannot be undone.'
        : '确认重置当前账号「$title」$target？此操作无法撤销。',
    confirmLabel: direct ? label : null,
  );
}

String _planResetLabel(dynamic each, dynamic daily) => each == true
    ? '每次运行重置'
    : daily == true
    ? '每天重置'
    : '手动重置';

extension _RecordControls on _Editor {
  bool get hasPlanPolicy =>
      widget.task['app'] == 'charge_plan' &&
      values.containsKey('reset_plan_times_each_run') &&
      values.containsKey('daily_reset_plan_times');

  List<String> get periods =>
      hasPlanPolicy && values['reset_plan_times_each_run'] == true
      ? const []
      : widget.periods;
  bool get countsOnly =>
      hasPlanPolicy && values['daily_reset_plan_times'] != true;

  List<Data> get policyOptions => [
    for (final mode in ['每次运行', '每日刷新', '仅手动'])
      {'label': _msg(context, mode), 'value': mode},
  ];

  // Keep both existing config keys. The engine gives per-run reset priority on older saves.
  Widget planPolicy(double? menuWidth) => Row(
    children: [
      Expanded(child: Text(_msg(context, '计划次数重置'))),
      gap(8),
      choice(
        policyOptions,
        values['reset_plan_times_each_run'] == true
            ? '每次运行'
            : values['daily_reset_plan_times'] == true
            ? '每日刷新'
            : '仅手动',
        saving ? null : selectPlanPolicy,
        width: menuWidth,
      ),
    ],
  );

  Widget recordButtons() => Padding(
    padding: const EdgeInsets.symmetric(vertical: 8),
    child: Row(
      children: [
        Expanded(
          child: Text(
            _msg(
              context,
              resetPeriod == null
                  ? '本地记录'
                  : resetPeriod == 'week'
                  ? '已重置本周状态'
                  : countsOnly
                  ? '已重置计划次数'
                  : '已重置今日状态',
            ),
            style: TextStyle(color: resetPeriod == null ? null : ink(context)),
          ),
        ),
        for (final period in periods)
          Padding(
            padding: const EdgeInsets.only(left: 8),
            child: KeyedSubtree(
              key: ValueKey('reset-${widget.task['app']}-$period'),
              child: commandButton(
                _msg(context, _resetLabel(period, countsOnly)),
                widget.canReset && !saving ? () => resetRecord(period) : null,
                icon: WindowsIcons.refresh,
              ),
            ),
          ),
      ],
    ),
  );
}
