import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import 'common.dart';

class SkillsScreen extends ConsumerWidget {
  const SkillsScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final v = ref.watch(skillsProvider);
    return asyncBody(
        ref,
        v,
        skillsProvider,
        (list) => ListView(
            children: list
                .map((s) => Card(
                        child: ListTile(
                      title: Text('${s['name']}'),
                      subtitle: Text('${s['status']} · v${s['version']}'),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => Navigator.push(
                          context,
                          MaterialPageRoute(
                              builder: (_) => SkillDetail(
                                  skill: Map<String, dynamic>.from(s as Map)))),
                    )))
                .toList()));
  }
}

class SkillDetail extends ConsumerStatefulWidget {
  const SkillDetail({super.key, required this.skill});
  final Map<String, dynamic> skill;
  @override
  ConsumerState<SkillDetail> createState() => _SkillDetailState();
}

class _SkillDetailState extends ConsumerState<SkillDetail> {
  late Map<String, dynamic> s = widget.skill;
  Map<String, dynamic>? exec;

  Future<void> _do(Future<dynamic> Function() f) async {
    try {
      await f();
      final fresh = await ref.read(apiProvider)!.get('/skills/${s['id']}');
      setState(() => s = Map<String, dynamic>.from(fresh as Map));
      ref.invalidate(skillsProvider);
    } catch (e) {
      if (mounted) snack(context, '$e');
    }
  }

  Future<String?> _device() async {
    final st = await ref.read(apiProvider)!.status();
    final ids = (st['devices_online'] as List).cast<String>();
    if (ids.isEmpty) {
      if (mounted) snack(context, 'No desktop is connected');
      return null;
    }
    return ids.first;
  }

  Future<void> _run(bool test) async {
    final d = await _device();
    if (d == null || !mounted) return;
    // sensitive inputs (passwords etc.) are asked at run time and never stored
    final needed = ((s['definition']['inputs'] ?? []) as List).cast<Map>();
    final inputs = <String, dynamic>{};
    for (final i in needed) {
      final ctl = TextEditingController(text: '${i['default'] ?? ''}');
      final ok = await showDialog<bool>(
          context: context,
          builder: (c) => AlertDialog(
                  title: Text('${i['name']}'),
                  content: TextField(
                      controller: ctl, obscureText: i['sensitive'] == true),
                  actions: [
                    TextButton(
                        onPressed: () => Navigator.pop(c, false),
                        child: Text(L10n.of(c).t('cancel'))),
                    FilledButton(
                        onPressed: () => Navigator.pop(c, true),
                        child: const Text('OK'))
                  ]));
      if (ok != true) return;
      inputs['${i['name']}'] = ctl.text;
    }
    final e = await ref
        .read(apiProvider)!
        .runSkill('${s['id']}', d, inputs: inputs, test: test);
    setState(() => exec = e);
    for (var n = 0; n < 120; n++) {
      await Future.delayed(const Duration(seconds: 1));
      final cur = Map<String, dynamic>.from(
          await ref.read(apiProvider)!.get('/executions/${e['id']}') as Map);
      if (!mounted) return;
      setState(() => exec = cur);
      if (!['queued', 'running'].contains(cur['status'])) break;
    }
    ref.invalidate(approvalsProvider);
  }

  @override
  Widget build(BuildContext context) {
    final l = L10n.of(context);
    final versions = (s['versions'] ?? []) as List;
    final status = '${s['status']}';
    final next = {
      'draft': 'analyzed',
      'analyzed': 'reviewed',
      'reviewed': 'tested',
      'tested': 'approved',
      'approved': 'published'
    }[status];
    return Scaffold(
      appBar: AppBar(title: Text('${s['name']}')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text('${s['description'] ?? ''}'),
        Text(
            'Status: $status · Version: ${s['version']} · Source: ${s['source']}'),
        const SizedBox(height: 12),
        Wrap(spacing: 8, children: [
          if (next != null && next != 'tested')
            FilledButton.tonal(
                onPressed: () => _do(() => ref
                    .read(apiProvider)!
                    .post('/skills/${s['id']}/advance/$next')),
                child: Text(next)),
          if (status == 'reviewed' || status == 'analyzed' || status == 'draft')
            FilledButton.tonal(
                onPressed: () => _run(true), child: Text(l.t('test'))),
          if (status == 'tested')
            FilledButton.tonal(
                onPressed: () => _do(() => ref
                    .read(apiProvider)!
                    .post('/skills/${s['id']}/advance/tested')),
                child: const Text('tested')),
          if (status == 'published' || status == 'monitored')
            FilledButton(onPressed: () => _run(false), child: Text(l.t('run'))),
          if (status != 'disabled')
            OutlinedButton(
                onPressed: () => _do(() => ref
                    .read(apiProvider)!
                    .skillAction('${s['id']}', 'disable')),
                child: Text(l.t('disable'))),
        ]),
        const Divider(height: 32),
        const Text('Steps', style: TextStyle(fontWeight: FontWeight.w700)),
        ...((s['definition']['steps'] ?? []) as List).map((st) => ListTile(
            dense: true,
            title: Text('${st['id']} · ${st['action']}'),
            subtitle: Text('${st['expected'] ?? ''}'))),
        if (exec != null) ...[
          const Divider(height: 32),
          Text('Execution: ${exec!['status']} · ${exec!['verification'] ?? ''}',
              style: const TextStyle(fontWeight: FontWeight.w700)),
          ...((exec!['steps'] ?? []) as List).map((r) => ListTile(
              dense: true,
              title: Text('${r['id']} · ${r['status']}'),
              subtitle:
                  Text('verify: ${r['verification']} ${r['error'] ?? ''}'))),
          if (exec!['error_summary'] != null) Text('${exec!['error_summary']}')
        ],
        if (versions.isNotEmpty) ...[
          const Divider(height: 32),
          const Text('Versions', style: TextStyle(fontWeight: FontWeight.w700)),
          ...versions.map((v) => ListTile(
              dense: true,
              title: Text('v${v['version']}'),
              subtitle: Text('${v['published_at']}'),
              trailing: TextButton(
                  onPressed: () => _do(() => ref
                      .read(apiProvider)!
                      .post('/skills/${s['id']}/rollback/${v['version']}')),
                  child: const Text('Rollback'))))
        ],
      ]),
    );
  }
}
