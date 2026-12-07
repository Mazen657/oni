import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';

class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    final locale = ref.watch(localeProvider);
    final s = ref.watch(sessionProvider);
    return Scaffold(
      appBar: AppBar(title: Text(l.t('settings'))),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        ListTile(
            title: Text(l.t('language')),
            trailing: SegmentedButton<String>(
                segments: const [
                  ButtonSegment(value: 'en', label: Text('EN')),
                  ButtonSegment(value: 'ar', label: Text('عربي'))
                ],
                selected: {
                  locale.languageCode
                },
                onSelectionChanged: (v) =>
                    ref.read(localeProvider.notifier).state = Locale(v.first))),
        ListTile(
            title: const Text('Server'), subtitle: Text(s?.serverUrl ?? '')),
        const SizedBox(height: 12),
        FilledButton.tonal(
            onPressed: () async {
              await ref.read(sessionProvider.notifier).unpair();
              if (context.mounted) {
                Navigator.of(context).popUntil((r) => r.isFirst);
              }
            },
            child: Text(l.t('unpair'))),
      ]),
    );
  }
}
