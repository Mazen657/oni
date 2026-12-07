import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';

class PairScreen extends ConsumerStatefulWidget {
  const PairScreen({super.key});
  @override
  ConsumerState<PairScreen> createState() => _PairState();
}

class _PairState extends ConsumerState<PairScreen> {
  final _url = TextEditingController(text: 'http://');
  final _code = TextEditingController();
  String? _error;
  bool _busy = false;

  Future<void> _pair() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(sessionProvider.notifier)
          .pair(_url.text.trim(), _code.text, 'ONI mobile');
    } catch (e) {
      setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = L10n.of(context);
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Icon(Icons.blur_on, size: 72, color: OniColors.cyan),
                const SizedBox(height: 8),
                const Text('ONI',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                        fontSize: 34,
                        fontWeight: FontWeight.w800,
                        letterSpacing: 6)),
                const SizedBox(height: 4),
                const Text('Your goals. Your priorities. Our progress.',
                    textAlign: TextAlign.center),
                const SizedBox(height: 32),
                Text(l.t('pair_title'),
                    style: Theme.of(context).textTheme.titleMedium),
                const SizedBox(height: 12),
                TextField(
                    controller: _url,
                    keyboardType: TextInputType.url,
                    decoration: InputDecoration(labelText: l.t('server_url'))),
                const SizedBox(height: 12),
                TextField(
                    controller: _code,
                    textCapitalization: TextCapitalization.characters,
                    decoration: InputDecoration(labelText: l.t('pair_code'))),
                if (_error != null)
                  Padding(
                      padding: const EdgeInsets.only(top: 12),
                      child: Text(_error!,
                          style: const TextStyle(color: OniColors.danger))),
                const SizedBox(height: 20),
                FilledButton(
                    onPressed: _busy ? null : _pair,
                    child: _busy
                        ? const SizedBox(
                            height: 18,
                            width: 18,
                            child: CircularProgressIndicator(strokeWidth: 2))
                        : Text(l.t('pair'))),
                const SizedBox(height: 12),
                Align(
                    alignment: Alignment.center,
                    child: TextButton(
                        onPressed: () => ref
                                .read(localeProvider.notifier)
                                .state =
                            Localizations.localeOf(context).languageCode == 'en'
                                ? const Locale('ar')
                                : const Locale('en'),
                        child: const Text('العربية / English'))),
              ]),
        ),
      ),
    );
  }
}
