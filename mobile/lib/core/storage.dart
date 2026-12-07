import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// The device token lives only in the platform keystore (Keychain / EncryptedSharedPreferences).
class SecureStore {
  SecureStore([FlutterSecureStorage? s])
      : _s = s ?? const FlutterSecureStorage();
  final FlutterSecureStorage _s;
  Future<String?> get(String k) => _s.read(key: k);
  Future<void> set(String k, String v) => _s.write(key: k, value: v);
  Future<void> clear() => _s.deleteAll();
}
