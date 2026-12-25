part of 'main.dart';

extension GuideAccess on _Shell {
  void openGuide([String query = '']) => _showPanel<void>(
    context: context,
    builder: (_) => _Guide(
      initialQuery: query,
      openDriverPage: () => command('link', id: 'vigembus'),
    ),
  );
}

class _GuideButton extends StatelessWidget {
  final VoidCallback onPressed;
  const _GuideButton({required this.onPressed});

  @override
  Widget build(BuildContext context) {
    final label = _msg(context, '使用说明');
    return KeyedSubtree(
      key: const ValueKey('open-guide'),
      child: LayoutBuilder(
        builder: (context, box) =>
            box.maxWidth < _choiceWidth(context, [label], 220)
            ? tool(WindowsIcons.reading_mode, label, onPressed)
            : HyperlinkButton(
                onPressed: onPressed,
                style: const ButtonStyle(
                  padding: WidgetStatePropertyAll(
                    EdgeInsets.symmetric(horizontal: 5),
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    glyph(
                      WindowsIcons.reading_mode,
                      size: 15,
                      color: ink(context),
                    ),
                    gap(6),
                    Text(label, style: const TextStyle(fontSize: 13)),
                  ],
                ),
              ),
      ),
    );
  }
}

// One Markdown source for the repository and the offline reader. Each H2 is a topic.
class _Topic {
  _Topic(this.group, this.title, this.body);
  final String group, title, body;
  late final searchable = '$group $title $body'
      .replaceAll('**', '')
      .replaceAll('`', '')
      .toLowerCase();

  static Future<List<_Topic>> load(AssetBundle bundle) async {
    final files = await Future.wait([
      for (final name in ['home', 'tasks', 'assistants', 'settings'])
        bundle.loadString('assets/guide/$name.md'),
    ]);
    final sections = <_Topic>[];
    for (final file in files) {
      final parts = file.replaceAll('\r\n', '\n').trim().split('\n## ');
      final group = parts.first.split('\n').first.substring(2).trim();
      for (final part in parts.skip(1)) {
        final split = part.indexOf('\n');
        sections.add(
          _Topic(
            group,
            part.substring(0, split).trim(),
            part.substring(split).trim(),
          ),
        );
      }
    }
    return sections;
  }
}

class _Guide extends StatefulWidget {
  final String initialQuery;
  final VoidCallback openDriverPage;
  const _Guide({required this.initialQuery, required this.openDriverPage});
  @override
  State<_Guide> createState() => _GuideState();
}

class _GuideState extends State<_Guide> {
  late final search = TextEditingController(text: widget.initialQuery);
  final navigation = _WheelController(keepScrollOffset: false);
  late final topics = _Topic.load(DefaultAssetBundle.of(context));
  _Topic? selected;
  late String query = widget.initialQuery.toLowerCase();

  @override
  void dispose() {
    search.dispose();
    navigation.dispose();
    super.dispose();
  }

  void filter(String text) {
    if (navigation.hasClients) navigation.jumpTo(0);
    setState(() {
      query = text.trim().toLowerCase();
      selected = null;
    });
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(16),
    child: ContentDialog(
      constraints: const BoxConstraints.tightFor(width: 914, height: 642),
      title: Row(
        children: [
          Text(_msg(context, '使用说明')),
          gap(20),
          Expanded(
            child: Align(
              alignment: Alignment.centerRight,
              child: SizedBox(
                width: 224,
                height: _controlHeight,
                child: TextBox(
                  key: const ValueKey('guide-query'),
                  controller: search,
                  placeholder: _msg(context, '查找说明'),
                  prefix: Padding(
                    padding: const EdgeInsets.only(left: 10),
                    child: glyph(WindowsIcons.search, size: 14),
                  ),
                  suffix: search.text.isEmpty
                      ? null
                      : tool(WindowsIcons.clear, _msg(context, '清空'), () {
                          search.clear();
                          filter('');
                        }),
                  onChanged: filter,
                ),
              ),
            ),
          ),
          gap(12),
          tool(
            WindowsIcons.chrome_close,
            _msg(context, '关闭'),
            () => Navigator.of(context).pop(),
          ),
        ],
      ),
      content: FutureBuilder<List<_Topic>>(
        future: topics,
        builder: (context, snapshot) {
          if (snapshot.hasError)
            return Center(child: _errorLabel(context, '无法读取使用说明'));
          if (!snapshot.hasData) return const Center(child: ProgressRing());
          final results = snapshot.requireData
              .where((t) => t.searchable.contains(query))
              .toList();
          if (results.isEmpty)
            return Center(child: Text(_msg(context, '没有匹配的章节')));
          final current =
              selected ??
              results.firstWhere(
                (topic) => topic.title.toLowerCase().contains(query),
                orElse: () => results.first,
              );
          void select(_Topic topic) => setState(() => selected = topic);
          return LayoutBuilder(
            builder: (context, box) {
              final small = box.maxWidth < 600;
              final article = Expanded(
                child: _ScrollableForm(
                  key: ObjectKey(current),
                  child: SelectionArea(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (!small) ...[
                          Text(
                            current.title,
                            style: const TextStyle(
                              fontSize: 19,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                          gap(12),
                        ],
                        if (current.title == 'ViGEmBus 安装与排查') ...[
                          Align(
                            alignment: Alignment.centerLeft,
                            child: actionButton(
                              WindowsIcons.link,
                              _msg(context, '打开官方发布页'),
                              widget.openDriverPage,
                            ),
                          ),
                          gap(12),
                        ],
                        for (final line in const LineSplitter().convert(
                          current.body,
                        ))
                          if (line.trim().isNotEmpty) paragraph(line.trim()),
                      ],
                    ),
                  ),
                ),
              );
              if (small)
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    choice(
                      [
                        for (final topic in results)
                          {'label': topic.title, 'value': topic},
                      ],
                      current,
                      (v) => select(v),
                    ),
                    gap(12),
                    article,
                  ],
                );
              return Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  SizedBox(
                    width: 208,
                    child: ListView(
                      controller: navigation,
                      primary: false,
                      padding: const EdgeInsets.only(right: 12),
                      children: [
                        for (final (index, topic) in results.indexed) ...[
                          if (index == 0 ||
                              results[index - 1].group != topic.group)
                            Padding(
                              padding: EdgeInsets.fromLTRB(
                                10,
                                index == 0 ? 2 : 16,
                                0,
                                5,
                              ),
                              child: Text(
                                topic.group,
                                style: TextStyle(
                                  fontSize: 12,
                                  color: muted(context),
                                ),
                              ),
                            ),
                          HoverButton(
                            key: ValueKey('guide-' + topic.title),
                            onPressed: () => select(topic),
                            builder: (context, states) => Container(
                              padding: const EdgeInsets.symmetric(
                                vertical: 8,
                                horizontal: 10,
                              ),
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(6),
                                color: topic == current
                                    ? ink(context).withValues(alpha: .1)
                                    : states.isHovered || states.isFocused
                                    ? muted(context).withValues(alpha: .07)
                                    : null,
                              ),
                              child: Text(
                                topic.title,
                                style: TextStyle(
                                  fontSize: 14,
                                  color: topic == current ? ink(context) : null,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  Container(
                    width: 1,
                    color: muted(context).withValues(alpha: .18),
                  ),
                  gap(22),
                  article,
                ],
              );
            },
          );
        },
      ),
    ),
  );

  static final marks = RegExp(r'\*\*(.+?)\*\*|`([^`]+)`');
  Widget paragraph(String line) {
    if (line.startsWith('### '))
      return Padding(
        padding: const EdgeInsets.only(top: 6, bottom: 8),
        child: Text(
          line.substring(4),
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
        ),
      );
    final bullet = line.startsWith('- ');
    final text = bullet ? line.substring(2) : line;
    final spans = <TextSpan>[];
    int start = 0;
    for (final match in marks.allMatches(text)) {
      spans.add(TextSpan(text: text.substring(start, match.start)));
      spans.add(
        TextSpan(
          text: match[1] ?? match[2],
          style: match[1] != null
              ? const TextStyle(fontWeight: FontWeight.w600)
              : TextStyle(color: ink(context), fontFamily: 'Consolas'),
        ),
      );
      start = match.end;
    }
    spans.add(TextSpan(text: text.substring(start)));
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (bullet)
            Text('•  ', style: TextStyle(height: 1.65, color: ink(context))),
          Expanded(
            child: Text.rich(
              TextSpan(children: spans),
              style: const TextStyle(height: 1.65, fontSize: 14),
            ),
          ),
        ],
      ),
    );
  }
}
