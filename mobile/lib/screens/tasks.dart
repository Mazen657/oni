import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import 'common.dart';

class TasksScreen extends ConsumerStatefulWidget {
  const TasksScreen({super.key});
  @override
  ConsumerState<TasksScreen> createState() => _TasksState();
}

class _TasksState extends ConsumerState<TasksScreen> {
  String _q = '';
  bool _board = false;

  Future<void> _add() async {
    final l = L10n.of(context);
    final title = TextEditingController();
    int prio = 3;
    DateTime? due;
    await showModalBottomSheet(
        context: context,
        isScrollControlled: true,
        builder: (c) => StatefulBuilder(
            builder: (c, set) => Padding(
                padding: EdgeInsets.fromLTRB(
                    16, 16, 16, MediaQuery.of(c).viewInsets.bottom + 16),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  TextField(
                      controller: title,
                      autofocus: true,
                      decoration: InputDecoration(labelText: l.t('add_task'))),
                  Row(children: [
                    const Text('P'),
                    Expanded(
                        child: Slider(
                            value: prio.toDouble(),
                            min: 1,
                            max: 5,
                            divisions: 4,
                            label: '$prio',
                            onChanged: (v) => set(() => prio = v.round()))),
                    TextButton(
                        onPressed: () async {
                          final d = await showDatePicker(
                              context: c,
                              firstDate: DateTime.now(),
                              lastDate:
                                  DateTime.now().add(const Duration(days: 720)),
                              initialDate: DateTime.now());
                          if (d != null) set(() => due = d);
                        },
                        child: Text(due == null
                            ? '—'
                            : due!.toIso8601String().substring(0, 10)))
                  ]),
                  FilledButton(
                      onPressed: () async {
                        if (title.text.trim().isEmpty) return;
                        try {
                          await ref.read(apiProvider)!.createTask(
                              title.text.trim(),
                              priority: prio,
                              deadline: due?.toIso8601String());
                          ref.invalidate(tasksProvider);
                          if (c.mounted) Navigator.pop(c);
                        } catch (e) {
                          if (c.mounted) snack(c, '$e');
                        }
                      },
                      child: Text(l.t('add_task'))),
                ]))));
  }

  @override
  Widget build(BuildContext context) {
    final v = ref.watch(tasksProvider);
    return Scaffold(
      backgroundColor: Colors.transparent,
      floatingActionButton:
          FloatingActionButton(onPressed: _add, child: const Icon(Icons.add)),
      body: Column(children: [
        Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 12, 0),
            child: Row(children: [
              Expanded(
                  child: TextField(
                      onChanged: (s) => setState(() => _q = s.toLowerCase()),
                      decoration: const InputDecoration(
                          prefixIcon: Icon(Icons.search), isDense: true))),
              IconButton(
                  icon: Icon(_board ? Icons.view_list : Icons.view_kanban),
                  onPressed: () => setState(() => _board = !_board)),
            ])),
        Expanded(
            child: asyncBody(ref, v, tasksProvider, (list) {
          final tasks = list
              .where((t) => '${t['title']}'.toLowerCase().contains(_q))
              .toList();
          if (_board) {
            const cols = [
              'inbox',
              'ready',
              'in_progress',
              'blocked',
              'completed'
            ];
            return ListView(
                scrollDirection: Axis.horizontal,
                children: cols
                    .map((s) => SizedBox(
                        width: 260,
                        child: ListView(
                            padding: const EdgeInsets.all(8),
                            children: [
                              Text(s.toUpperCase(),
                                  style: const TextStyle(
                                      fontWeight: FontWeight.w700)),
                              ...tasks
                                  .where((t) => t['status'] == s)
                                  .map(_card),
                            ])))
                    .toList());
          }
          return ListView(children: tasks.map(_card).toList());
        })),
      ]),
    );
  }

  Widget _card(dynamic t) => Card(
          child: ListTile(
        title: Text('${t['title']}'),
        subtitle: Text(
            '${t['status']} · P${t['priority']}${t['deadline'] != null ? ' · ${'${t['deadline']}'.substring(0, 10)}' : ''}'),
        trailing: t['status'] == 'completed'
            ? const Icon(Icons.check_circle)
            : IconButton(
                icon: const Icon(Icons.check),
                onPressed: () async {
                  try {
                    if (t['status'] == 'inbox') {
                      await ref.read(apiProvider)!.dio.patch(
                          '/tasks/${t['id']}',
                          data: {'status': 'ready'});
                    }
                    await ref.read(apiProvider)!.completeTask('${t['id']}');
                    ref.invalidate(tasksProvider);
                  } catch (e) {
                    if (mounted) snack(context, '$e');
                  }
                }),
      ));
}
