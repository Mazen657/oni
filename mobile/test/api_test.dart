import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http_mock_adapter/http_mock_adapter.dart';
import 'package:oni_mobile/core/api.dart';
import 'package:oni_mobile/core/l10n.dart';
import 'package:oni_mobile/core/realtime.dart';
import 'package:oni_mobile/core/voice.dart';
import 'package:flutter/widgets.dart';

void main() {
  test('adds bearer token and X-Request-Id on mutating requests only', () async {
    final dio = ApiClient.buildDio('http://srv:8000/', 'tok');
    final adapter = DioAdapter(dio: dio);
    adapter.onPost('/tasks', (s) => s.reply(200, {'id': '1'}), data: Matchers.any);
    adapter.onGet('/tasks', (s) => s.reply(200, []));
    final api = ApiClient(dio);
    expect(dio.options.baseUrl, 'http://srv:8000/api/v1');
    expect(dio.options.headers['Authorization'], 'Bearer tok');
    final ids = <String?>[];
    dio.interceptors.add(InterceptorsWrapper(onRequest: (o, h) { ids.add(o.headers['X-Request-Id'] as String?); h.next(o); }));
    await api.createTask('x');
    await api.tasks();
    expect(ids.first, isNotNull);
    expect(ids.first!.length, 32);
    expect(ids.last, isNull);
  });

  test('maps server errors to ApiException with the server message', () async {
    final dio = ApiClient.buildDio('http://srv', 't');
    DioAdapter(dio: dio).onPost('/tasks', (s) => s.reply(400, {'error': {'code': 'bad_request', 'message': 'priority must be 1..5'}}), data: Matchers.any);
    expect(() => ApiClient(dio).createTask('x', priority: 9), throwsA(isA<ApiException>().having((e) => e.message, 'message', 'priority must be 1..5')));
  });

  test('pairing exchanges the one-time code (upper-cased) for a token', () async {
    final dio = ApiClient.buildDio('http://srv', null);
    DioAdapter(dio: dio).onPost('/devices/register', (s) => s.reply(200, {'device_id': 'd', 'token': 'secret', 'kind': 'mobile'}),
        data: {'code': 'ABCD2345', 'name': 'phone', 'platform': 'mobile'});
    final r = await ApiClient.register('http://srv', 'abcd2345', 'phone', dio: dio);
    expect(r['token'], 'secret');
  });

  test('websocket URL mapping', () {
    expect(RealtimeClient.wsUri('https://oni.example.com/').toString(), 'wss://oni.example.com/ws/agent');
    expect(RealtimeClient.wsUri('http://192.168.1.5:8000').toString(), 'ws://192.168.1.5:8000/ws/agent');
  });

  test('Arabic and English strings, greeting, and fallback', () {
    final ar = L10n(const Locale('ar')); final en = L10n(const Locale('en'));
    expect(ar.t('emergency_stop'), 'إيقاف طوارئ');
    expect(en.t('tasks'), 'Tasks');
    expect(en.t('missing_key'), 'missing_key');
    expect(en.greeting(DateTime(2026, 1, 1, 9)), 'Good morning');
    expect(ar.greeting(DateTime(2026, 1, 1, 20)), 'مساء النور');
    for (final k in L10n.supported) { expect(L10n(k).t('pair_title'), isNotEmpty); }
  });

  test('language detection for voice replies', () {
    expect(VoiceService.looksArabic('ازيك يا صاحبي'), true);
    expect(VoiceService.looksArabic('hello there'), false);
  });
  test('goal endpoints and request ids', () async {
    final dio = ApiClient.buildDio('http://srv', 't');
    final a = DioAdapter(dio: dio);
    a.onPost('/goals', (s) => s.reply(200, {'id': 'g1', 'status': 'planning'}), data: {'text': 'Monitor Claude', 'priority': 3, 'sensitive': true});
    a.onPost('/goals/g1/answer', (s) => s.reply(200, {}), data: {'text': 'yes'});
    final api = ApiClient(dio);
    expect((await api.submitGoal('Monitor Claude', sensitive: true))['id'], 'g1');
    await api.answerGoal('g1', 'yes');
  });

  test('new strings exist in both languages', () {
    for (final k in ['goals', 'notifications', 'new_goal', 'answer', 'rules']) {
      expect(L10n(const Locale('en')).t(k), isNot(k));
      expect(L10n(const Locale('ar')).t(k), isNot(k));
    }
  });
}
