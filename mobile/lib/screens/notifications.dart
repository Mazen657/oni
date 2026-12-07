import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import 'common.dart';

IconData _prio(String p) => switch (p) {
      'urgent' => Icons.priority_high,
      'high' => Icons.notification_important,
      'low' => Icons.notifications_none,
      _ => Icons.notifications
    };

/// Notification center: persistent history + rule management. Push delivery to the phone while the app is closed uses the
/// ntfy channel configured on the server (install the ntfy app and subscribe to your topic); this screen shows everything in-app.
class NotificationsScreen extends ConsumerWidget {
  const NotificationsScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    return DefaultTabController(
        length: 2,
        child: Scaffold(
          appBar: AppBar(
              title: Text(l.t('notifications')),
              bottom: TabBar(tabs: [
                Tab(text: l.t('notifications')),
                Tab(text: l.t('rules'))
              ]),
              actions: [
                IconButton(
                    tooltip: l.t('ack_all'),
                    icon: const Icon(Icons.done_all),
                    onPressed: () async {
                      await ref.read(apiProvider)!.ackAll();
                      ref.invalidate(notificationCenterProvider);
                    })
              ]),
          body: TabBarView(children: [
            asyncBody(ref, ref.watch(notificationCenterProvider),
                notificationCenterProvider, (d) {
              final list = (d['notifications'] as List);
              return list.isEmpty
                  ? Center(child: Text(l.t('nothing')))
                  : ListView(
                      children: list
                          .map((n) => ListTile(
                              leading: Icon(_prio('${n['priority']}'),
                                  color: n['status'] == 'pending'
                                      ? OniColors.cyan
                                      : Colors.white38),
                              title: Text('${n['title']}',
                                  style: TextStyle(
                                      fontWeight: n['status'] == 'pending'
                                          ? FontWeight.w700
                                          : FontWeight.w400)),
                              subtitle: Text(
                                  '${n['body']}\n${'${n['created_at']}'.substring(0, 16)} · ${n['priority']}'),
                              isThreeLine: true))
                          .toList());
            }),
            asyncBody(
                ref,
                ref.watch(notificationRulesProvider),
                notificationRulesProvider,
                (rules) => ListView(
                    children: rules
                        .map((r) => SwitchListTile(
                              title: Text('${r['name']}'),
                              subtitle: Text(
                                  '${(r['event_types'] as List).join(', ')} · ${r['priority']} · ${(r['channels'] as List).join('+')}'),
                              value: r['enabled'] == true,
                              onChanged: (v) async {
                                await ref.read(apiProvider)!.saveRule({
                                  ...Map<String, dynamic>.from(r as Map),
                                  'enabled': v
                                });
                                ref.invalidate(notificationRulesProvider);
                              },
                            ))
                        .toList())),
          ]),
        ));
  }
}
