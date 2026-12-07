import 'dart:math';
import 'package:dio/dio.dart';

class ApiException implements Exception {
  ApiException(this.message, [this.status]);
  final String message;
  final int? status;
  @override
  String toString() => message;
}

String newRequestId() {
  final r = Random.secure();
  return List.generate(
      16, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join();
}

/// REST client. Mutating requests carry X-Request-Id so retries across flaky mobile networks are de-duplicated by the server.
class ApiClient {
  ApiClient(this.dio);
  final Dio dio;

  static Dio buildDio(String serverUrl, String? token) {
    final d = Dio(BaseOptions(
      baseUrl: '${serverUrl.replaceAll(RegExp(r'/+$'), '')}/api/v1',
      connectTimeout: const Duration(seconds: 10),
      receiveTimeout: const Duration(seconds: 40),
      headers: {if (token != null) 'Authorization': 'Bearer $token'},
    ));
    d.interceptors.add(InterceptorsWrapper(onRequest: (o, h) {
      if (const ['POST', 'PATCH', 'DELETE', 'PUT'].contains(o.method)) {
        o.headers['X-Request-Id'] ??= newRequestId();
      }
      h.next(o);
    }));
    return d;
  }

  /// One-time pairing: exchanges the code for a per-device, revocable token. The token is returned exactly once.
  static Future<Map<String, dynamic>> register(
      String serverUrl, String code, String name,
      {Dio? dio}) async {
    final d = dio ?? buildDio(serverUrl, null);
    final r = await _wrap(() => d.post('/devices/register', data: {
          'code': code.trim().toUpperCase(),
          'name': name,
          'platform': 'mobile'
        }));
    return Map<String, dynamic>.from(r.data as Map);
  }

  static Future<Response<dynamic>> _wrap(
      Future<Response<dynamic>> Function() f) async {
    try {
      return await f();
    } on DioException catch (e) {
      final data = e.response?.data;
      String msg = e.message ?? 'Network error';
      if (data is Map && data['error'] is Map) {
        msg = '${data['error']['message']}';
      }
      if (data is Map && data['detail'] != null) msg = '${data['detail']}';
      throw ApiException(msg, e.response?.statusCode);
    }
  }

  Future<dynamic> get(String p, {Map<String, dynamic>? q}) async =>
      (await _wrap(() => dio.get(p, queryParameters: q))).data;
  Future<dynamic> post(String p, [Object? body]) async =>
      (await _wrap(() => dio.post(p, data: body ?? {}))).data;
  Future<dynamic> patch(String p, Object body) async =>
      (await _wrap(() => dio.patch(p, data: body))).data;
  Future<dynamic> delete(String p) async =>
      (await _wrap(() => dio.delete(p))).data;

  // ---- domain helpers
  Future<List<dynamic>> tasks({String? status}) async =>
      await get('/tasks', q: {if (status != null) 'status': status}) as List;
  Future<Map<String, dynamic>> createTask(String title,
          {int priority = 3, String? deadline, int? minutes}) async =>
      Map<String, dynamic>.from(await post('/tasks', {
        'title': title,
        'priority': priority,
        'deadline': deadline,
        'estimated_duration': minutes
      }));
  Future<void> completeTask(String id) => post('/tasks/$id/complete');
  Future<void> deferTask(String id) => post('/tasks/$id/defer');
  Future<Map<String, dynamic>> current() async =>
      Map<String, dynamic>.from(await get('/planning/current'));
  Future<Map<String, dynamic>> chat(String m, {String? conversationId}) async =>
      Map<String, dynamic>.from(await post(
          '/agent/chat', {'message': m, 'conversation_id': conversationId}));
  Future<List<dynamic>> skills() async => await get('/skills') as List;
  Future<List<dynamic>> approvals({String? status = 'pending'}) async =>
      await get('/approvals', q: {if (status != null) 'status': status})
          as List;
  Future<void> approve(String id) => post('/approvals/$id/approve');
  Future<void> reject(String id) => post('/approvals/$id/reject');
  Future<List<dynamic>> activity() async =>
      await get('/agent/activity', q: {'limit': 100}) as List;
  Future<List<dynamic>> executions() async => await get('/executions') as List;
  Future<void> stopAll() => post('/agent/stop-all');
  Future<void> resume() => post('/agent/resume');
  Future<Map<String, dynamic>> status() async =>
      Map<String, dynamic>.from(await get('/agent/status'));
  Future<Map<String, dynamic>> monitoring() async =>
      Map<String, dynamic>.from(await get('/monitoring/status'));
  Future<void> passive(bool on) =>
      post(on ? '/monitoring/passive/start' : '/monitoring/passive/stop');
  Future<Map<String, dynamic>> teachStart(String deviceId, String name) async =>
      Map<String, dynamic>.from(await post(
          '/monitoring/teach/start', {'device_id': deviceId, 'name': name}));
  Future<void> teachStop(String sessionId) =>
      post('/monitoring/teach/stop', {'session_id': sessionId});
  Future<List<dynamic>> sessions() async =>
      await get('/monitoring/sessions') as List;
  Future<void> deleteSession(String id) => delete('/monitoring/sessions/$id');
  Future<List<dynamic>> notifications() async =>
      await get('/notifications') as List;
  Future<Map<String, dynamic>> runSkill(String id, String deviceId,
          {Map<String, dynamic> inputs = const {}, bool test = false}) async =>
      Map<String, dynamic>.from(await post(
          '/skills/$id/${test ? 'test' : 'execute'}',
          {'device_id': deviceId, 'inputs': inputs}));
  Future<void> skillAction(String id, String action) =>
      post('/skills/$id/$action');
  Future<Map<String, dynamic>> voiceConfirm(
          String approvalId, String spoken) async =>
      Map<String, dynamic>.from(await post(
          '/voice/confirm', {'approval_id': approvalId, 'spoken': spoken}));

  // ---- autonomous goals, notification center, integrations
  Future<List<dynamic>> goals() async => await get('/goals') as List;
  Future<Map<String, dynamic>> goal(String id) async =>
      Map<String, dynamic>.from(await get('/goals/$id'));
  Future<Map<String, dynamic>> submitGoal(String text,
          {int priority = 3, bool sensitive = false}) async =>
      Map<String, dynamic>.from(await post('/goals',
          {'text': text, 'priority': priority, 'sensitive': sensitive}));
  Future<void> answerGoal(String id, String text) =>
      post('/goals/$id/answer', {'text': text});
  Future<void> cancelGoal(String id) => post('/goals/$id/cancel');
  Future<void> resumeGoal(String id) => post('/goals/$id/resume');
  Future<Map<String, dynamic>> notificationCenter({String? priority}) async =>
      Map<String, dynamic>.from(await get('/notification-center',
          q: {if (priority != null) 'priority': priority}));
  Future<void> ackAll() => post('/notification-center/ack-all');
  Future<List<dynamic>> notificationRules() async =>
      await get('/notification-rules') as List;
  Future<void> saveRule(Map<String, dynamic> rule) =>
      post('/notification-rules', rule);
  Future<Map<String, dynamic>> notificationSettings() async =>
      Map<String, dynamic>.from(await get('/notification-settings'));
  Future<Map<String, dynamic>> providers() async =>
      Map<String, dynamic>.from(await get('/integrations/providers'));
  Future<Map<String, dynamic>> usage() async =>
      Map<String, dynamic>.from(await get('/usage'));
}
