import 'dart:async';
import 'package:dio/dio.dart' show Dio;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'api.dart';
import 'backend.dart';
import 'notify.dart' as notify;
import 'realtime.dart';
import 'storage.dart';
import 'voice.dart';

final storeProvider = Provider((_) => SecureStore());
final notifierProvider = Provider((_) => notify.Notifier());
final voiceProvider = Provider((_) => VoiceService());
final localBackendProvider = Provider((ref) {
  final backend = LocalBackend(ref.read(storeProvider));
  ref.onDispose(backend.stop);
  return backend;
});

class Session {
  const Session(this.serverUrl, this.token);
  final String serverUrl;
  final String token;
}

class SessionNotifier extends StateNotifier<Session?> {
  SessionNotifier(this._store) : super(null);
  final SecureStore _store;
  bool loaded = false;

  Future<void> load() async {
    final u = await _store.get('server_url');
    final t = await _store.get('token');
    state = (u != null && t != null) ? Session(u, t) : null;
    loaded = true;
  }

  Future<void> pair(String url, String code, String deviceName,
      {Dio? dio}) async {
    final r = await ApiClient.register(url, code, deviceName);
    await _store.set('server_url', url);
    await _store.set('token', r['token'] as String);
    state = Session(url, r['token'] as String);
  }

  Future<void> adopt(String url, String token) async {
    await _store.set('server_url', url);
    await _store.set('token', token);
    state = Session(url, token);
    loaded = true;
  }

  Future<void> unpair() async {
    await _store.clear();
    state = null;
  }
}

final sessionProvider = StateNotifierProvider<SessionNotifier, Session?>(
    (ref) => SessionNotifier(ref.read(storeProvider)));

final apiProvider = Provider<ApiClient?>((ref) {
  final s = ref.watch(sessionProvider);
  return s == null ? null : ApiClient(ApiClient.buildDio(s.serverUrl, s.token));
});

final realtimeProvider = Provider<RealtimeClient?>((ref) {
  final s = ref.watch(sessionProvider);
  if (s == null) return null;
  final c = RealtimeClient(s.serverUrl, s.token)..start();
  ref.onDispose(c.close);
  return c;
});

final connectedProvider = StreamProvider<bool>(
    (ref) => ref.watch(realtimeProvider)?.status ?? const Stream<bool>.empty());

/// Pushes server events into UI state and local notifications; invalidates data providers so screens refresh.
final eventSinkProvider = Provider<void>((ref) {
  final rt = ref.watch(realtimeProvider);
  if (rt == null) return;
  final sub = rt.events.listen((e) {
    switch (e['type']) {
      case 'notification':
        ref.read(notifierProvider).show('${e['title']}', '${e['body']}',
            high: e['priority'] == 'high');
        ref.invalidate(dashboardProvider);
        ref.invalidate(notificationCenterProvider);
        break;
      case 'goal':
        ref.invalidate(goalsProvider);
        ref.invalidate(approvalsProvider);
        break;
      case 'execution':
      case 'step':
        ref.invalidate(executionsProvider);
        ref.invalidate(activityProvider);
        break;
      case 'event':
        ref.invalidate(approvalsProvider);
        ref.invalidate(statusProvider);
        break;
    }
  });
  ref.onDispose(sub.cancel);
});

FutureProvider<T> _api<T>(Future<T> Function(ApiClient) f) =>
    FutureProvider<T>((ref) => f(ref.watch(apiProvider)!));
final dashboardProvider = _api((a) => a.current());
final tasksProvider = _api((a) => a.tasks());
final skillsProvider = _api((a) => a.skills());
final approvalsProvider = _api((a) => a.approvals());
final activityProvider = _api((a) => a.activity());
final executionsProvider = _api((a) => a.executions());
final statusProvider = _api((a) => a.status());
final monitoringProvider = _api((a) => a.monitoring());
final sessionsProvider = _api((a) => a.sessions());
final goalsProvider = _api((a) => a.goals());
final notificationCenterProvider = _api((a) => a.notificationCenter());
final notificationRulesProvider = _api((a) => a.notificationRules());
final providersProvider = _api((a) => a.providers());
final usageProvider = _api((a) => a.usage());

final localeProvider = StateProvider<Locale>((_) => const Locale('en'));
