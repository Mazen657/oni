import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/l10n.dart';
import '../core/providers.dart';
import '../core/theme.dart';
import '../core/voice.dart';
import 'common.dart';

class Msg {
  Msg(this.mine, this.text);
  final bool mine;
  String text;
}

class ChatScreen extends ConsumerStatefulWidget {
  const ChatScreen({super.key});
  @override
  ConsumerState<ChatScreen> createState() => _ChatState();
}

class _ChatState extends ConsumerState<ChatScreen> {
  final _msgs = <Msg>[];
  final _c = TextEditingController();
  final _scroll = ScrollController();
  String? _conv;
  bool _listening = false, _busy = false;

  Future<void> _send(String text, {bool speak = false}) async {
    if (text.trim().isEmpty || _busy) return;
    setState(() {
      _msgs.add(Msg(true, text));
      _msgs.add(Msg(false, ''));
      _busy = true;
      _c.clear();
    });
    final out = _msgs.last;
    try {
      await for (final chunk
          in ref.read(realtimeProvider)!.chat(text, conversationId: _conv)) {
        // streamed tokens
        setState(() => out.text += chunk);
        _scroll.jumpTo(_scroll.position.maxScrollExtent);
      }
      if (out.text.isEmpty) {
        out.text = (await ref
            .read(apiProvider)!
            .chat(text, conversationId: _conv))['reply'] as String;
      }
      if (speak) {
        await ref
            .read(voiceProvider)
            .speak(out.text, arabic: VoiceService.looksArabic(out.text));
      }
      await _confirmByVoiceIfPending(speak);
    } catch (e) {
      setState(() => out.text = '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// A spoken "confirm" only reaches the authenticated /voice/confirm endpoint for ONE specific pending approval.
  Future<void> _confirmByVoiceIfPending(bool voiceMode) async {
    if (!voiceMode) return;
    final pending = await ref.read(apiProvider)!.approvals();
    if (pending.isEmpty || !mounted) return;
    final a = pending.first;
    final l = L10n.of(context);
    final ar = Localizations.localeOf(context).languageCode == 'ar';
    await ref.read(voiceProvider).speak(
        ar
            ? 'في موافقة مطلوبة: ${a['action']}. قول تأكيد للموافقة.'
            : 'Approval needed for ${a['action']}. Say confirm to approve.',
        arabic: ar);
    await ref.read(voiceProvider).listen((text, done) async {
      if (!done) return;
      try {
        await ref.read(apiProvider)!.voiceConfirm('${a['id']}', text);
        ref.invalidate(approvalsProvider);
        if (mounted) snack(context, l.t('approve'));
      } catch (e) {
        if (mounted) snack(context, '$e');
      }
    }, arabic: ar);
  }

  Future<void> _mic() async {
    final v = ref.read(voiceProvider);
    if (_listening) {
      await v.stopListening();
      setState(() => _listening = false);
      return;
    }
    if (!v.ready && !await v.init()) {
      if (mounted) snack(context, 'Speech recognition unavailable');
      return;
    }
    if (!mounted) return;
    setState(() => _listening = true);
    final ar = Localizations.localeOf(context).languageCode == 'ar';
    await v.listen((t, done) {
      setState(() => _c.text = t);
      if (done) {
        setState(() => _listening = false);
        _send(t, speak: true);
      }
    }, arabic: ar);
  }

  @override
  Widget build(BuildContext context) {
    final l = L10n.of(context);
    return Column(children: [
      Expanded(
          child: ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.all(12),
              itemCount: _msgs.length,
              itemBuilder: (c, i) {
                final m = _msgs[i];
                return Align(
                    alignment: m.mine
                        ? AlignmentDirectional.centerEnd
                        : AlignmentDirectional.centerStart,
                    child: Container(
                        margin: const EdgeInsets.symmetric(vertical: 4),
                        padding: const EdgeInsets.all(12),
                        constraints: const BoxConstraints(maxWidth: 300),
                        decoration: BoxDecoration(
                            color:
                                m.mine ? OniColors.violet : OniColors.surface,
                            borderRadius: BorderRadius.circular(16)),
                        child: SelectableText(m.text.isEmpty ? '…' : m.text)));
              })),
      SafeArea(
          child: Padding(
              padding: const EdgeInsets.all(8),
              child: Row(children: [
                IconButton(
                    icon: Icon(_listening ? Icons.mic : Icons.mic_none,
                        color: _listening ? OniColors.danger : OniColors.cyan),
                    onPressed: _mic,
                    tooltip: _listening ? l.t('listening') : null),
                Expanded(
                    child: TextField(
                        controller: _c,
                        onSubmitted: _send,
                        decoration: InputDecoration(
                            hintText: l.t('type_message'), isDense: true))),
                IconButton(
                    icon: const Icon(Icons.send),
                    onPressed: () => _send(_c.text)),
              ]))),
    ]);
  }
}
