import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import 'common.dart';

class MonitoringScreen extends ConsumerWidget {
  const MonitoringScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    final m = ref.watch(monitoringProvider);
    final sessions = ref.watch(sessionsProvider).valueOrNull ?? const [];
    return Scaffold(
      appBar: AppBar(title: Text(l.t('monitoring'))),
      body: asyncBody(ref, m, monitoringProvider, (d) {
        final cfg = Map<String, dynamic>.from(d['config'] as Map);
        final active = (d['active_recordings'] as List);
        return ListView(padding: const EdgeInsets.all(12), children: [
          SwitchListTile(
              title: Text(l.t('passive')),
              subtitle: const Text(
                  'App names + time only. No screenshots, keystrokes, clipboard or content. Window titles are redacted.'),
              value: cfg['passive_enabled'] == true,
              onChanged: (v) async {
                await ref.read(apiProvider)!.passive(v);
                ref.invalidate(monitoringProvider);
              }),
          Text('Excluded apps: ${(cfg['excluded_apps'] as List).join(', ')}'),
          Text(
              'Retention: ${cfg['retention_days']} days · Observations stored: ${d['observation_count']}'),
          const Divider(height: 32),
          if (active.isNotEmpty)
            Card(
                color: OniColors.danger,
                child: ListTile(
                    leading: const Icon(Icons.fiber_manual_record),
                    title: Text(l.t('recording')),
                    trailing: FilledButton(
                        onPressed: () async {
                          await ref
                              .read(apiProvider)!
                              .teachStop('${active.first['id']}');
                          ref.invalidate(monitoringProvider);
                          ref.invalidate(sessionsProvider);
                        },
                        child: Text(l.t('teach_stop'))))),
          if (active.isEmpty)
            FilledButton.icon(
                icon: const Icon(Icons.school),
                label: Text(l.t('teach_start')),
                onPressed: () async {
                  try {
                    final st = await ref.read(apiProvider)!.status();
                    if (!context.mounted) return;
                    final ids = (st['devices_online'] as List).cast<String>();
                    if (ids.isEmpty) {
                      snack(context, 'No desktop is connected');
                      return;
                    }
                    await ref
                        .read(apiProvider)!
                        .teachStart(ids.first, 'Recorded from mobile');
                    ref.invalidate(monitoringProvider);
                    ref.invalidate(sessionsProvider);
                  } catch (e) {
                    if (context.mounted) snack(context, '$e');
                  }
                }),
          const SizedBox(height: 12),
          ...sessions.map((s) => ListTile(
              title: Text('${s['name'] ?? 'Recording'} · ${s['status']}'),
              subtitle: Text(
                  '${s['event_count']} events · ${'${s['started_at']}'.substring(0, 16)}'),
              trailing: IconButton(
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () async {
                    await ref.read(apiProvider)!.deleteSession('${s['id']}');
                    ref.invalidate(sessionsProvider);
                  }))),
        ]);
      }),
    );
  }
}
