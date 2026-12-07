import 'package:flutter_local_notifications/flutter_local_notifications.dart';

class Notifier {
  final _p = FlutterLocalNotificationsPlugin();
  var _id = 0;
  Future<void> init() async {
    await _p.initialize(const InitializationSettings(
        android: AndroidInitializationSettings('@mipmap/ic_launcher'),
        iOS: DarwinInitializationSettings()));
    await _p
        .resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>()
        ?.requestNotificationsPermission();
  }

  Future<void> show(String title, String body, {bool high = false}) => _p.show(
      _id++,
      title,
      body,
      NotificationDetails(
          android: AndroidNotificationDetails('oni', 'ONI',
              importance:
                  high ? Importance.high : Importance.defaultImportance),
          iOS: const DarwinNotificationDetails()));
}
