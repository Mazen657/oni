import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'storage.dart';

typedef LocalSession = ({String serverUrl, String token});

/// Starts a bundled local backend on desktop and returns a session for it.
/// If no executable is available or health checks fail, returns null so the
/// caller can fall back to manual pairing.
class LocalBackend {
  LocalBackend(this._store);

  final SecureStore _store;
  Process? _process;

  bool get running => _process != null;

  Future<LocalSession?> start() async {
    if (!Platform.isWindows && !Platform.isLinux && !Platform.isMacOS) {
      return null;
    }
    final exe = _findExecutable();
    if (exe == null) return null;

    final token = await _store.get('desktop_token') ?? _newToken();
    await _store.set('desktop_token', token);
    final port = await _freePort();
    final data = _dataDir();
    await data.create(recursive: true);
    final env = {
      ...Platform.environment,
      'ONI_API_TOKEN': token,
      'ONI_HOST': '127.0.0.1',
      'ONI_PORT': '$port',
      'ONI_DB': _join(data.path, 'oni.db'),
      'ONI_ARTIFACTS': _join(data.path, 'artifacts'),
      'ONI_WORKSPACE': _join(data.path, 'workspace'),
    };

    try {
      _process = await Process.start(exe, _args(),
          environment: env, workingDirectory: File(exe).parent.path);
      unawaited(_process!.stdout.drain<void>());
      unawaited(_process!.stderr.drain<void>());
    } catch (_) {
      _process = null;
      return null;
    }

    if (!await _waitHealthy(port)) {
      stop();
      return null;
    }

    final url = 'http://127.0.0.1:$port';
    await _store.set('server_url', url);
    await _store.set('token', token);
    return (serverUrl: url, token: token);
  }

  void stop() {
    _process?.kill();
    _process = null;
  }

  String? _findExecutable() {
    final override = Platform.environment['ONI_BACKEND_EXE'];
    if (override != null &&
        override.isNotEmpty &&
        File(override).existsSync()) {
      return override;
    }
    final dir = File(Platform.resolvedExecutable).parent.path;
    for (final name in [
      'ONI-backend.exe',
      'oni-backend.exe',
      'backend/ONI-backend.exe'
    ]) {
      final candidate = _join(dir, name);
      if (File(candidate).existsSync()) return candidate;
    }
    return null;
  }

  List<String> _args() {
    final raw = Platform.environment['ONI_BACKEND_ARGS'];
    if (raw == null || raw.trim().isEmpty) return const [];
    return raw.trim().split(RegExp(r'\s+'));
  }

  Future<int> _freePort() async {
    final socket = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
    final port = socket.port;
    await socket.close();
    return port;
  }

  Future<bool> _waitHealthy(int port) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 2);
    try {
      for (var i = 0; i < 100; i++) {
        if (_process == null) return false;
        try {
          final request =
              await client.getUrl(Uri.parse('http://127.0.0.1:$port/healthz'));
          final response = await request.close();
          await response.drain<void>();
          if (response.statusCode == 200) return true;
        } catch (_) {}
        await Future<void>.delayed(const Duration(milliseconds: 200));
      }
      return false;
    } finally {
      client.close(force: true);
    }
  }

  Directory _dataDir() {
    final base = Platform.environment['LOCALAPPDATA'] ??
        Platform.environment['APPDATA'] ??
        Platform.environment['HOME'] ??
        Directory.current.path;
    return Directory(_join(base, 'ONI'));
  }

  String _join(String a, String b) =>
      '$a${Platform.pathSeparator}${b.replaceAll('/', Platform.pathSeparator)}';

  String _newToken() {
    final random = Random.secure();
    return List.generate(
            32, (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'))
        .join();
  }
}
