import 'package:flutter/widgets.dart';

/// Arabic (Egyptian-friendly) and English strings. Arabic renders right-to-left automatically.
class L10n {
  L10n(this.locale);
  final Locale locale;
  static const supported = [Locale('en'), Locale('ar')];
  static const _t = <String, Map<String, String>>{
    'en': {
      'greeting_morning': 'Good morning', 'greeting_afternoon': 'Good afternoon', 'greeting_evening': 'Good evening',
      'dashboard': 'Home', 'tasks': 'Tasks', 'chat': 'ONI', 'skills': 'Skills', 'more': 'More',
      'next_task': 'Next best action', 'why': 'Why', 'overdue': 'Overdue', 'plan': "Today's plan", 'nothing': 'Nothing ready',
      'emergency_stop': 'EMERGENCY STOP', 'stop_confirm': 'Stop everything and pause autonomy?', 'cancel': 'Cancel', 'stop': 'Stop',
      'pair_title': 'Connect to your ONI server', 'server_url': 'Server URL', 'pair_code': 'Pairing code', 'pair': 'Pair',
      'approvals': 'Approvals', 'activity': 'Activity', 'monitoring': 'Monitoring & Teach Mode', 'settings': 'Settings',
      'approve': 'Approve', 'reject': 'Reject', 'run': 'Run', 'test': 'Test', 'disable': 'Disable', 'publish': 'Publish',
      'send': 'Send', 'type_message': 'Message ONI…', 'listening': 'Listening…', 'add_task': 'Add task',
      'passive': 'Passive observation', 'teach_start': 'Start Teach Mode', 'teach_stop': 'Stop recording', 'recording': 'RECORDING',
      'language': 'Language', 'unpair': 'Disconnect this device', 'connected': 'Connected', 'offline': 'Offline',
    },
    'ar': {
      'greeting_morning': 'صباح الخير', 'greeting_afternoon': 'مساء الخير', 'greeting_evening': 'مساء النور',
      'dashboard': 'الرئيسية', 'tasks': 'المهام', 'chat': 'أوني', 'skills': 'المهارات', 'more': 'المزيد',
      'next_task': 'أفضل خطوة الآن', 'why': 'السبب', 'overdue': 'متأخر', 'plan': 'خطة النهارده', 'nothing': 'مفيش حاجة جاهزة',
      'emergency_stop': 'إيقاف طوارئ', 'stop_confirm': 'أوقف كل حاجة وأوقف التشغيل التلقائي؟', 'cancel': 'إلغاء', 'stop': 'إيقاف',
      'pair_title': 'اتصل بسيرفر أوني بتاعك', 'server_url': 'عنوان السيرفر', 'pair_code': 'كود الربط', 'pair': 'اربط',
      'approvals': 'الموافقات', 'activity': 'النشاط', 'monitoring': 'المراقبة ووضع التعليم', 'settings': 'الإعدادات',
      'approve': 'موافقة', 'reject': 'رفض', 'run': 'شغّل', 'test': 'جرّب', 'disable': 'عطّل', 'publish': 'انشر',
      'send': 'إرسال', 'type_message': 'اكتب لأوني…', 'listening': 'بسمعك…', 'add_task': 'أضف مهمة',
      'passive': 'المراقبة السلبية', 'teach_start': 'ابدأ وضع التعليم', 'teach_stop': 'أوقف التسجيل', 'recording': 'جاري التسجيل',
      'language': 'اللغة', 'unpair': 'افصل الجهاز ده', 'connected': 'متصل', 'offline': 'غير متصل',
    },
  };
  String t(String key) => _t[locale.languageCode]?[key] ?? _t['en']![key] ?? key;
  String greeting(DateTime now) =>
      t(now.hour < 12 ? 'greeting_morning' : now.hour < 18 ? 'greeting_afternoon' : 'greeting_evening');
  static L10n of(BuildContext c) => L10n(Localizations.localeOf(c));
}
