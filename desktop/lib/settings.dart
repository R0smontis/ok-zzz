part of 'main.dart';

const _themes = {'Light': '浅色', 'Dark': '深色', 'Auto': '使用系统设置'};

const _languages = {
  'Auto': '使用系统设置',
  'zh_CN': '简体中文',
  'zh_TW': '繁體中文',
  'en_US': 'English',
  'es_ES': 'Español',
  'ja_JP': '日本語',
  'ko_KR': '한국어',
};

extension Preferences on _Shell {
  Widget preferences() {
    final menuWidth = _choiceWidth(context, [
      ..._themes.values,
      ..._languages.values,
    ], 160);
    Widget preference(
      String id,
      String label,
      Widget icon,
      Map<String, String> items,
    ) => Card(
      key: ValueKey(id),
      borderRadius: BorderRadius.circular(6),
      padding: const EdgeInsets.fromLTRB(16, 8, 20, 8),
      child: Row(
        children: [
          icon,
          gap(10),
          Expanded(child: Text(label)),
          choice(
            [
              for (final entry in items.entries)
                {'value': entry.key, 'label': entry.value},
            ],
            model['appearance']?[id] ?? 'Auto',
            busy
                ? null
                : (v) => command('appearance', id: id, args: {'value': v}),
            width: menuWidth,
          ),
        ],
      ),
    );

    return layout('软件设置', [
      spacing([
        preference(
          'theme',
          '应用主题',
          const Icon(FluentIcons.brush, size: 16),
          _themes,
        ),
        preference(
          'language',
          '语言',
          glyph(WindowsIcons.locale_language),
          _languages,
        ),
        for (final group in settings.where((s) => s['id'] != 'Notification'))
          settingGroup(group),
      ]),
    ]);
  }

  Widget settingGroup(Data group) => Expander(
    key: PageStorageKey('settings-${group['id']}'),
    initiallyExpanded: group['id'] == 'Basic Options',
    animationDuration: const Duration(milliseconds: 200),
    leading: glyph(
      const {
            'Basic Options': WindowsIcons.game,
            'Game Hotkey Config': WindowsIcons.locale_language,
            'Notification': WindowsIcons.ringer,
            '游戏安装设置': WindowsIcons.folder,
            '识别计算设置': WindowsIcons.system,
            '阶段超时检测': WindowsIcons.shield,
          }[group['id']] ??
          WindowsIcons.settings,
    ),
    header: SizedBox(
      height: 50,
      child: Align(alignment: Alignment.centerLeft, child: Text(group['name'])),
    ),
    contentPadding: const EdgeInsets.symmetric(horizontal: 20, vertical: 4),
    content: Editor(
      task: group,
      scope: 'settings',
      request: widget.request,
      onDone: (result) {
        if (result != null) update(result);
      },
    ),
  );
}
