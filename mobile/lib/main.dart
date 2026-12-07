import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/l10n.dart';
import 'core/providers.dart';
import 'core/theme.dart';
import 'screens/pair.dart';
import 'screens/shell.dart';

void main() => runApp(const ProviderScope(child: OniApp()));

class OniApp extends ConsumerStatefulWidget {
  const OniApp({super.key});
  @override
  ConsumerState<OniApp> createState() => _OniAppState();
}

class _OniAppState extends ConsumerState<OniApp> {
  late final Future<void> _boot = _init();
  Future<void> _init() async {
    await ref.read(notifierProvider).init();
    final local = await ref.read(localBackendProvider).start();
    if (local != null) {
      await ref
          .read(sessionProvider.notifier)
          .adopt(local.serverUrl, local.token);
    } else {
      await ref.read(sessionProvider.notifier).load();
    }
  }

  @override
  Widget build(BuildContext context) {
    final session = ref.watch(sessionProvider);
    final locale = ref.watch(localeProvider);
    return MaterialApp(
      title: 'ONI',
      theme: oniTheme(),
      locale: locale,
      supportedLocales: L10n.supported,
      localizationsDelegates: const [
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate
      ],
      home: FutureBuilder(
        future: _boot,
        builder: (c, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const Scaffold(
                body: Center(child: CircularProgressIndicator()));
          }
          return session == null ? const PairScreen() : const Shell();
        },
      ),
    );
  }
}
