import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import 'common.dart';

class DashboardScreen extends ConsumerWidget {
  const DashboardScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    final v = ref.watch(dashboardProvider);
    final execs = ref.watch(executionsProvider).valueOrNull ?? const [];
    final connected = ref.watch(connectedProvider).valueOrNull ?? false;
    return asyncBody(ref, v, dashboardProvider, (d) {
      final rec = Map<String, dynamic>.from(d['recommendation'] as Map);
      final task = rec['task'] as Map?;
      final plan = (d['plan']['plan'] as List);
      final overdue = d['overdue'] as List;
      return ListView(padding: const EdgeInsets.all(16), children: [
        Text('${l.greeting(DateTime.now())} 👋',
            style: Theme.of(context).textTheme.headlineSmall),
        Text(
            '${MaterialLocalizations.of(context).formatFullDate(DateTime.now())} · ${connected ? l.t('connected') : l.t('offline')}'),
        const SizedBox(height: 16),
        Card(
            child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(l.t('next_task'),
                          style: const TextStyle(
                              color: OniColors.cyan,
                              fontWeight: FontWeight.w700)),
                      const SizedBox(height: 6),
                      Text(task == null ? l.t('nothing') : '${task['title']}',
                          style: Theme.of(context).textTheme.titleLarge),
                      if (task != null) ...[
                        const SizedBox(height: 6),
                        Text('${l.t('why')}: ${rec['explanation']}')
                      ],
                      if (task != null)
                        Row(children: [
                          TextButton(
                              onPressed: () async {
                                await ref
                                    .read(apiProvider)!
                                    .completeTask('${task['id']}');
                                ref.invalidate(dashboardProvider);
                              },
                              child: const Icon(Icons.check)),
                          TextButton(
                              onPressed: () async {
                                await ref
                                    .read(apiProvider)!
                                    .deferTask('${task['id']}');
                                ref.invalidate(dashboardProvider);
                              },
                              child: const Icon(Icons.schedule)),
                        ]),
                    ]))),
        if (overdue.isNotEmpty)
          Card(
              child: ListTile(
                  leading:
                      const Icon(Icons.warning_amber, color: OniColors.danger),
                  title: Text('${l.t('overdue')}: ${overdue.length}'),
                  subtitle: Text(
                      overdue.map((t) => t['title']).take(3).join(' · ')))),
        const SizedBox(height: 8),
        Text(l.t('plan'), style: Theme.of(context).textTheme.titleMedium),
        ...plan.map((p) => ListTile(
            dense: true,
            leading: const Icon(Icons.play_arrow, size: 18),
            title: Text('${p['task']}'),
            trailing: Text('${p['minutes']}m'))),
        const SizedBox(height: 8),
        Text(l.t('activity'), style: Theme.of(context).textTheme.titleMedium),
        ...execs.take(4).map((e) => ListTile(
            dense: true,
            leading: Icon(
                e['status'] == 'completed'
                    ? Icons.verified
                    : e['status'] == 'failed'
                        ? Icons.error_outline
                        : Icons.sync,
                size: 18,
                color: e['status'] == 'completed' ? OniColors.cyan : null),
            title: Text('${e['status']} · ${e['verification'] ?? ''}'),
            subtitle: Text('${e['error_summary'] ?? e['skill_id']}',
                maxLines: 1, overflow: TextOverflow.ellipsis))),
      ]);
    });
  }
}
