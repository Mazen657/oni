import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_to_text.dart';

/// On-device speech. Arabic uses the Egyptian locale when the device offers it. Voice never bypasses authorization:
/// spoken "confirm" for an approval is sent to the server's authenticated /voice/confirm endpoint.
class VoiceService {
  final _stt = SpeechToText();
  final _tts = FlutterTts();
  bool ready = false;

  Future<bool> init() async => ready = await _stt.initialize();

  Future<String> pickLocale(bool arabic) async {
    final locales = await _stt.locales();
    final want = arabic ? ['ar_EG', 'ar-EG', 'ar'] : ['en_US', 'en-US', 'en'];
    for (final w in want) {
      for (final l in locales) {
        if (l.localeId.startsWith(w)) return l.localeId;
      }
    }
    return arabic ? 'ar_EG' : 'en_US';
  }

  Future<void> listen(void Function(String text, bool done) onResult,
      {required bool arabic}) async {
    final id = await pickLocale(arabic);
    await _stt.listen(
        localeId: id,
        onResult: (r) => onResult(r.recognizedWords, r.finalResult),
        listenFor: const Duration(seconds: 30),
        pauseFor: const Duration(seconds: 3));
  }

  Future<void> stopListening() => _stt.stop();

  Future<void> speak(String text, {required bool arabic}) async {
    await _tts.setLanguage(arabic ? 'ar-EG' : 'en-US');
    try {
      final voices = (await _tts.getVoices) as List?;
      final f = voices?.cast<Map>().firstWhere(
          (v) =>
              '${v['locale']}'.startsWith(arabic ? 'ar' : 'en') &&
              '${v['name']}'.toLowerCase().contains('female'),
          orElse: () => {});
      if (f != null && f.isNotEmpty) {
        await _tts
            .setVoice({'name': '${f['name']}', 'locale': '${f['locale']}'});
      }
    } catch (_) {}
    await _tts.setSpeechRate(0.5);
    await _tts.speak(text);
  }

  static bool looksArabic(String s) {
    final ar = RegExp(r'[\u0600-\u06FF]').allMatches(s).length;
    final letters = RegExp(r'[A-Za-z\u0600-\u06FF]').allMatches(s).length;
    return letters > 0 && ar / letters > 0.3;
  }
}
