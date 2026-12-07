import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import 'common.dart';

Color _statusColor(String s) => switch (s) {
      'completed' => OniColors.cyan,
      'failed' || 'cancelled' => OniColors.danger,
      'waiting_approval' || 'waiting_human' => Colors.amber,
      _ => Colors.white70,
    };

class GoalsScreen extends ConsumerWidget {
  const GoalsScreen({super.key});

  Future<void> _new(BuildContext context, WidgetRef ref) async {
    final l = L10n.of(context);
    final ctl = TextEditingController();
    var private = false;
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      builder: (c) => StatefulBuilder(
          builder: (c, set) => Padding(
                padding: EdgeInsets.fromLTRB(
                    16, 16, 16, MediaQuery.of(c).viewInsets.bottom + 16),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  TextField(
                      controller: ctl,
                      autofocus: true,
                      minLines: 2,
                      maxLines: 5,
                      decoration: InputDecoration(
                          labelText: l.t('new_goal'),
                          hintText: l.t('goal_hint'))),
                  SwitchListTile(
                      title: Text(l.t('private_only')),
                      value: private,
                      onChanged: (v) => set(() => private = v)),
                  FilledButton(
                      onPressed: () async {
                        if (ctl.text.trim().length < 3) return;
                        try {
                          await ref
                              .read(apiProvider)!
                              .submitGoal(ctl.text.trim(), sensitive: private);
                          ref.invalidate(goalsProvider);
                          if (c.mounted) Navigator.pop(c);
                        } catch (e) {
                          if (c.mounted) snack(c, '$e');
                        }
                      },
                      child: Text(l.t('send'))),
                ]),
              )),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l = L10n.of(context);
    final v = ref.watch(goalsProvider);
    return Scaffold(
      appBar: AppBar(title: Text(l.t('goals'))),
      floatingActionButton: FloatingActionButton.extended(
          onPressed: () => _new(context, ref),
          icon: const Icon(Icons.add),
          label: Text(l.t('new_goal'))),
      body: asyncBody(
          ref,
          v,
          goalsProvider,
          (list) => list.isEmpty
              ? Center(child: Text(l.t('nothing')))
              : ListView(
                  children: list
                      .map((g) => Card(
                              child: ListTile(
                            title: Text('${g['text']}',
                                maxLines: 2, overflow: TextOverflow.ellipsis),
                            subtitle: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text('${g['status']}',
                                      style: TextStyle(
                                          color:
                                              _statusColor('${g['status']}'))),
                                  const SizedBox(height: 4),
                                  LinearProgressIndicator(
                                      value:
                                          ((g['progress'] ?? 0) as num) / 100),
                                ]),
                            isThreeLine: true,
                            trailing: const Icon(Icons.chevron_right),
                            onTap: () => Navigator.push(
                                context,
                                MaterialPageRoute(
                                    builder: (_) =>
                                        GoalDetail(id: '${g['id']}'))),
                          )))
                      .toList())),
    );
  }
}

class GoalDetail extends ConsumerStatefulWidget {
  const GoalDetail({super.key, required this.id});
  final String id;
  @override
  ConsumerState<GoalDetail> createState() => _GoalDetailState();
}

class _GoalDetailState extends ConsumerState<GoalDetail> {
  Map<String, dynamic>? g;
  final _answer = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
    ref.listenManual(goalsProvider,
        (_, __) => _load()); // live updates pushed over the WebSocket
  }

  Future<void> _load() async {
    final r = await ref.read(apiProvider)!.goal(widget.id);
    if (mounted) setState(() => g = r);
  }

  @override
  Widget build(BuildContext context) {
    final l = L10n.of(context);
    final goal = g;
    if (goal == null) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    final status = '${goal['status']}';
    final plan = (goal['plan'] as List? ?? []);
    final trace = (goal['trace'] as List? ?? []);
    final api = ref.read(apiProvider)!;
    return Scaffold(
      appBar: AppBar(title: Text(status)),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text('${goal['text']}', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        LinearProgressIndicator(value: ((goal['progress'] ?? 0) as num) / 100),
        if (status == 'waiting_human')
          Card(
              color: OniColors.violet,
              child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(children: [
                    Text('${goal['question']}'),
                    TextField(
                        controller: _answer,
                        decoration: InputDecoration(labelText: l.t('answer'))),
                    FilledButton(
                        onPressed: () async {
                          await api.answerGoal(widget.id, _answer.text);
                          _answer.clear();
                          _load();
                        },
                        child: Text(l.t('answer'))),
                  ]))),
        if (status == 'waiting_approval')
          Card(
              color: Colors.amber.shade900,
              child: ListTile(
                  title: Text(l.t('approvals')),
                  subtitle: Text('${goal['pending']?['tool'] ?? ''}'),
                  leading: const Icon(Icons.verified_user))),
        if (goal['error'] != null)
          Text('${goal['error']}',
              style: const TextStyle(color: OniColors.danger)),
        if (goal['result'] != null) ...[
          const SizedBox(height: 8),
          Text('${goal['result']}')
        ],
        const Divider(height: 28),
        ...plan.map((s) => ListTile(
            dense: true,
            leading: Icon(
                s['status'] == 'done'
                    ? Icons.check_circle
                    : s['status'] == 'running'
                        ? Icons.play_circle
                        : Icons.radio_button_unchecked,
                color: s['status'] == 'done' ? OniColors.cyan : null),
            title: Text('${s['title']}'),
            subtitle: s['summary'] != null
                ? Text('${s['summary']}',
                    maxLines: 3, overflow: TextOverflow.ellipsis)
                : null)),
        if (trace.isNotEmpty) ...[
          const Divider(height: 28),
          ...trace.reversed.take(12).map((t) => ListTile(
              dense: true,
              leading: const Icon(Icons.build, size: 16),
              title: Text('${t['tool']} · ${t['status'] ?? t['state']}'),
              subtitle: Text('${t['preview'] ?? t['thought'] ?? ''}',
                  maxLines: 2, overflow: TextOverflow.ellipsis)))
        ],
        const SizedBox(height: 12),
        Wrap(spacing: 8, children: [
          if (!['completed', 'failed', 'cancelled'].contains(status))
            OutlinedButton(
                onPressed: () async {
                  await api.cancelGoal(widget.id);
                  _load();
                },
                child: Text(l.t('cancel'))),
          if (['interrupted', 'sleeping'].contains(status))
            FilledButton(
                onPressed: () async {
                  await api.resumeGoal(widget.id);
                  _load();
                },
                child: Text(l.t('resume'))),
        ]),
      ]),
    );
  }
}
