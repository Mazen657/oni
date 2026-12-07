# ONI mobile (Flutter)

```bash
cd mobile
flutter create . --platforms=android,ios --org com.oni --project-name oni_mobile   # generates android/ and ios/ (once)
flutter pub get
flutter analyze && flutter test
flutter run
```
Android: add to `android/app/src/main/AndroidManifest.xml` → `INTERNET`, `RECORD_AUDIO`, `POST_NOTIFICATIONS`, and (for a plain-HTTP LAN server) `android:usesCleartextTraffic="true"`; prefer WireGuard + HTTPS.
iOS: add `NSMicrophoneUsageDescription`, `NSSpeechRecognitionUsageDescription` to `Info.plist` (and an ATS exception for a plain-HTTP LAN server).
Pair: on the server run `python -m oni.cli pair mobile`, then enter the server URL and the 8-character code in the app.
