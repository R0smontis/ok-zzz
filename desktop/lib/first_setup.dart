part of 'main.dart';

extension _FirstSetup on _Shell {
  Future<void> firstSetup(bool offerAdmin) async {
    final en = _english(context);
    var driver = status['vigemBus'] ?? 'unknown';
    var pending = false;
    var failure = '';
    await _showPanel<void>(
      context: context,
      builder: (dialog) => StatefulBuilder(
        builder: (c, refresh) {
          Future<void> submit({bool check = false, bool admin = false}) async {
            if (pending) return;
            refresh(() {
              pending = true;
              failure = '';
            });
            try {
              final result = await widget.request(
                check
                    ? {'action': 'checkVigemBus'}
                    : {'action': 'finishSetup', 'enableAdmin': admin},
              );
              if (check) {
                update(result);
                driver = result['vigemBus'] ?? 'unknown';
              } else if (c.mounted) {
                if (admin && result['restarting'] != true && mounted) {
                  model['appearance']['runAsAdmin'] = true;
                }
                Navigator.pop(c);
              }
            } catch (e) {
              failure = message(e);
            } finally {
              if (c.mounted) refresh(() => pending = false);
            }
          }

          final missing = driver == 'missing';
          final ready = driver == 'running';
          return ContentDialog(
            key: const ValueKey('first-setup'),
            title: Text(en ? 'First launch' : '首次启动'),
            content: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (offerAdmin) ...[
                    Row(
                      children: [
                        glyph(WindowsIcons.shield),
                        gap(9),
                        Expanded(
                          child: Text(
                            en ? 'Always run as administrator' : '始终以管理员权限运行',
                            style: const TextStyle(fontWeight: FontWeight.w600),
                          ),
                        ),
                      ],
                    ),
                    gap(8),
                    Text(
                      en
                          ? 'If the game runs as administrator, ok-zzz may need the same permission. Enable it and restart now? Windows will ask for confirmation each time you start the app.'
                          : '游戏以管理员身份运行时，助手可能需要相同权限。是否开启并重启？以后每次手动启动时，Windows 都会请求确认。',
                    ),
                    gap(16),
                    const Divider(),
                    gap(14),
                  ],
                  Text(
                    en
                        ? 'ViGEmBus · Optional gamepad driver'
                        : 'ViGEmBus · 虚拟手柄驱动（选装）',
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  gap(6),
                  Row(
                    children: [
                      Expanded(
                        child: Status(
                          _msg(context, switch (driver) {
                            'running' => '已安装',
                            'stopped' => '未运行',
                            'missing' => '未安装',
                            _ => '检测失败',
                          }),
                          ready,
                        ),
                      ),
                      if (!ready)
                        HyperlinkButton(
                          onPressed: pending
                              ? null
                              : () => openGuide('ViGEmBus'),
                          child: Text(_msg(context, missing ? '安装指引' : '排查指引')),
                        ),
                      tool(
                        WindowsIcons.refresh,
                        _msg(context, '重新检测 ViGEmBus'),
                        pending ? null : () => submit(check: true),
                      ),
                    ],
                  ),
                  if (missing)
                    Text(
                      en
                          ? 'Only needed for background gamepad input.'
                          : '仅后台手柄模式需要，使用前台键鼠可跳过。',
                      style: TextStyle(color: muted(context), fontSize: 12),
                    ),
                  if (failure.isNotEmpty) ...[
                    gap(8),
                    _errorLabel(context, failure),
                  ],
                ],
              ),
            ),
            actions: [
              if (offerAdmin)
                Button(
                  onPressed: pending ? null : () => submit(),
                  child: Text(en ? 'Not now' : '暂不开启'),
                ),
              FilledButton(
                onPressed: pending ? null : () => submit(admin: offerAdmin),
                child: Text(
                  offerAdmin
                      ? (en ? 'Enable and restart' : '开启并重启')
                      : (en ? 'Continue' : '继续'),
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}
