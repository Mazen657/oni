import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import 'chat.dart';
import 'dashboard.dart';
import 'more.dart';
import 'skills.dart';
import 'tasks.dart';

class Shell extends ConsumerStatefulWidget {
  const Shell({super.key});
  @override
  ConsumerState<Shell> createState() => _ShellState();
}

class _ShellState extends ConsumerState<Shell> {
  int _i = 0;

  Future<void> _stop() async {
    final l = L10n.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
          title: Text(l.t('emergency_stop')),
          content: Text(l.t('stop_confirm')),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(c, false),
                child: Text(l.t('cancel'))),
            FilledButton(
                style:
                    FilledButton.styleFrom(backgroundColor: OniColors.danger),
                onPressed: () => Navigator.pop(c, true),
                child: Text(l.t('stop')))
          ]),
    );
    if (ok == true) {
      ref.read(realtimeProvider)?.emergencyStop(); // instant over the socket
      await ref
          .read(apiProvider)!
          .stopAll(); // and over REST, whichever gets through
      ref.invalidate(statusProvider);
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.watch(eventSinkProvider);
    final l = L10n.of(context);
    final connected = ref.watch(connectedProvider).valueOrNull ?? false;
    final paused = ref.watch(statusProvider).valueOrNull?['paused'] == true;
    const pages = [
      DashboardScreen(),
      TasksScreen(),
      ChatScreen(),
      SkillsScreen(),
      MoreScreen()
    ];
    return Scaffold(
      appBar: AppBar(
        title: Row(children: [
          const Icon(Icons.blur_on, color: OniColors.cyan),
          const SizedBox(width: 8),
          const Text('ONI'),
          const SizedBox(width: 10),
          Icon(Icons.circle,
              size: 10, color: connected ? OniColors.cyan : Colors.grey)
        ]),
        actions: [
          if (paused)
            TextButton(
                onPressed: () async {
                  await ref.read(apiProvider)!.resume();
                  ref.invalidate(statusProvider);
                },
                child: const Text('PAUSED · resume')),
          IconButton(
              tooltip: l.t('emergency_stop'),
              icon: const Icon(Icons.stop_circle,
                  color: OniColors.danger, size: 30),
              onPressed: _stop),
        ],
      ),
      body: pages[_i],
      bottomNavigationBar: NavigationBar(
        selectedIndex: _i,
        onDestinationSelected: (v) => setState(() => _i = v),
        destinations: [
          NavigationDestination(
              icon: const Icon(Icons.home_outlined), label: l.t('dashboard')),
          NavigationDestination(
              icon: const Icon(Icons.checklist), label: l.t('tasks')),
          NavigationDestination(
              icon: const Icon(Icons.chat_bubble_outline), label: l.t('chat')),
          NavigationDestination(
              icon: const Icon(Icons.auto_awesome), label: l.t('skills')),
          NavigationDestination(
              icon: const Icon(Icons.more_horiz), label: l.t('more')),
        ],
      ),
    );
  }
}
