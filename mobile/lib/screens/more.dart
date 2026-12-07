import 'package:flutter/material.dart';
import '../core/l10n.dart';
import 'activity.dart';
import 'approvals.dart';
import 'goals.dart';
import 'notifications.dart';
import 'monitoring.dart';
import 'settings.dart';

class MoreScreen extends StatelessWidget {
  const MoreScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final l = L10n.of(context);
    Widget tile(IconData i, String k, Widget page) => Card(
        child: ListTile(
            leading: Icon(i),
            title: Text(l.t(k)),
            trailing: const Icon(Icons.chevron_right),
            onTap: () => Navigator.push(
                context, MaterialPageRoute(builder: (_) => page))));
    return ListView(padding: const EdgeInsets.all(12), children: [
      tile(Icons.flag, 'goals', const GoalsScreen()),
      tile(Icons.notifications, 'notifications', const NotificationsScreen()),
      tile(Icons.verified_user, 'approvals', const ApprovalsScreen()),
      tile(Icons.timeline, 'activity', const ActivityScreen()),
      tile(Icons.fiber_manual_record, 'monitoring', const MonitoringScreen()),
      tile(Icons.settings, 'settings', const SettingsScreen()),
    ]);
  }
}
