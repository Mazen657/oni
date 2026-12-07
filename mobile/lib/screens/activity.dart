import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import 'common.dart';

class ActivityScreen extends ConsumerWidget {
  const ActivityScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final v = ref.watch(activityProvider);
    return Scaffold(
      appBar: AppBar(title: Text(L10n.of(context).t('activity'))),
      body: asyncBody(
          ref,
          v,
          activityProvider,
          (list) => ListView(
              children: list
                  .map((a) => ListTile(
                      dense: true,
                      leading: Icon(
                          a['result'] == 'deny'
                              ? Icons.block
                              : a['result'] == 'ok' || a['result'] == 'allow'
                                  ? Icons.check_circle_outline
                                  : Icons.error_outline,
                          size: 18),
                      title: Text('${a['event_type']}'),
                      subtitle: Text(
                          '${a['actor']} · ${'${a['timestamp']}'.substring(0, 19)} ${a['detail'] ?? ''}')))
                  .toList())),
    );
  }
}
