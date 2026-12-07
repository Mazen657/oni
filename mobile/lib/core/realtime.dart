import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:web_socket_channel/io.dart';

/// Authenticated WebSocket to /ws/agent with automatic reconnection (exponential backoff, capped at 20 s).
/// Streams chat tokens, execution progress, notifications and system events.
class RealtimeClient {
  RealtimeClient(this.serverUrl, this.token);
  final String serverUrl;
  final String token;
  final _events = StreamController<Map<String, dynamic>>.broadcast();
  final _status = StreamController<bool>.broadcast();
  IOWebSocketChannel? _ch;
  bool _closed = false;
  bool connected = false;
  Stream<Map<String, dynamic>> get events => _events.stream;
  Stream<bool> get status => _status.stream;

  static Uri wsUri(String serverUrl) {
    final u = Uri.parse(serverUrl.replaceAll(RegExp(r'/+$'), ''));
    return u.replace(
        scheme: u.scheme == 'https' ? 'wss' : 'ws', path: '/ws/agent');
  }

  Future<void> start() async {
    var delay = 1;
    while (!_closed) {
      try {
        _ch = IOWebSocketChannel.connect(wsUri(serverUrl),
            headers: {'Authorization': 'Bearer $token'},
            pingInterval: const Duration(seconds: 20));
        await _ch!.ready;
        connected = true;
        _status.add(true);
        delay = 1;
        await for (final raw in _ch!.stream) {
          final m = jsonDecode(raw as String);
          if (m is Map<String, dynamic>) _events.add(m);
        }
      } on WebSocketException catch (_) {
        // unauthorized / refused: fall through to backoff (a revoked token keeps failing; the UI shows Offline)
      } catch (_) {}
      connected = false;
      _status.add(false);
      if (_closed) break;
      await Future.delayed(Duration(seconds: delay));
      delay = delay >= 20 ? 20 : delay * 2;
    }
  }

  /// Streams a chat answer; yields text chunks and completes on the 'done' event.
  Stream<String> chat(String message,
      {String? conversationId, bool sensitive = false}) async* {
    final id = DateTime.now().microsecondsSinceEpoch.toString();
    _ch?.sink.add(jsonEncode({
      'type': 'chat',
      'message': message,
      'conversation_id': conversationId,
      'sensitive': sensitive,
      'request_id': id
    }));
    await for (final e in events) {
      if (e['request_id'] != id) continue;
      if (e['type'] == 'chunk') yield e['text'] as String;
      if (e['type'] == 'done' || e['type'] == 'error') return;
    }
  }

  void emergencyStop() => _ch?.sink.add(jsonEncode({'type': 'stop_all'}));
  void close() {
    _closed = true;
    _ch?.sink.close();
    _events.close();
    _status.close();
  }
}
