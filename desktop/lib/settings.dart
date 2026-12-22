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
    final theme = model['appearance']?['theme'] ?? 'Auto';
    final language = model['appearance']?['language'] ?? 'Auto';
    void change(String id, String value) =>
        command('appearance', id: id, args: {'value': value});
    return layout('软件设置', [
      spacing([
        Expander(
          key: const PageStorageKey('theme'),
          leading: const Icon(FluentIcons.brush, size: 16),
          header: const SizedBox(
            height: 50,
            child: Align(alignment: Alignment.centerLeft, child: Text('应用主题')),
          ),
          trailing: Text(_themes[theme]!),
          animationDuration: const Duration(milliseconds: 200),
          content: RadioGroup<String>(
            groupValue: theme,
            onChanged: (v) {
              if (v != null && !busy) change('theme', v);
            },
            child: Wrap(
              spacing: 28,
              runSpacing: 10,
              children: [
                for (final entry in _themes.entries)
                  RadioButton<String>(
                    value: entry.key,
                    content: Text(entry.value),
                  ),
              ],
            ),
          ),
        ),
        Card(
          borderRadius: BorderRadius.circular(6),
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 11),
          child: Row(
            children: [
              glyph(WindowsIcons.locale_language),
              gap(10),
              const Expanded(child: Text('语言')),
              choice(
                [
                  for (final entry in _languages.entries)
                    {'value': entry.key, 'label': entry.value},
                ],
                language,
                busy ? null : (v) => change('language', v),
                width: 160,
              ),
            ],
          ),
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
