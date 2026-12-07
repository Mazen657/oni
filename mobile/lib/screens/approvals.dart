import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import 'common.dart';

class ApprovalsScreen extends ConsumerWidget {
  const ApprovalsScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    final v = ref.watch(approvalsProvider);
    return Scaffold(
      appBar: AppBar(title: Text(l.t('approvals'))),
      body: asyncBody(
          ref,
          v,
          approvalsProvider,
          (list) => list.isEmpty
              ? Center(child: Text(l.t('nothing')))
              : ListView(
                  children: list
                      .map((a) => Card(
                          child: ListTile(
                              leading: CircleAvatar(
                                  child: Text('${a['risk_level']}')),
                              title: Text('${a['action']}'),
                              subtitle: Text(
                                  '${a['resource']}\nexpires ${'${a['expires_at']}'.substring(0, 16)}'),
                              isThreeLine: true,
                              trailing: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    IconButton(
                                        icon: const Icon(Icons.close),
                                        tooltip: l.t('reject'),
                                        onPressed: () async {
                                          await ref
                                              .read(apiProvider)!
                                              .reject('${a['id']}');
                                          ref.invalidate(approvalsProvider);
                                        }),
                                    IconButton(
                                        icon: const Icon(Icons.check),
                                        tooltip: l.t('approve'),
                                        onPressed: () async {
                                          await ref
                                              .read(apiProvider)!
                                              .approve('${a['id']}');
                                          ref.invalidate(approvalsProvider);
                                        }),
                                  ]))))
                      .toList())),
    );
  }
}
