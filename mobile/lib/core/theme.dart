import 'package:flutter/material.dart';

/// ONI visual identity: Obsidian Black, Electric Cyan accent, Deep Violet secondary.
class OniColors {
  static const obsidian = Color(0xFF0B0B0F);
  static const surface = Color(0xFF14141C);
  static const cyan = Color(0xFF00E5FF);
  static const violet = Color(0xFF4B1FA8);
  static const danger = Color(0xFFFF5252);
}

ThemeData oniTheme() {
  const scheme = ColorScheme.dark(
    primary: OniColors.cyan,
    secondary: OniColors.violet,
    surface: OniColors.surface,
    onPrimary: OniColors.obsidian,
    error: OniColors.danger,
  );
  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: OniColors.obsidian,
    appBarTheme:
        const AppBarTheme(backgroundColor: OniColors.obsidian, elevation: 0),
    cardTheme: CardThemeData(
        color: OniColors.surface,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16))),
    navigationBarTheme: const NavigationBarThemeData(
        backgroundColor: OniColors.surface, indicatorColor: OniColors.violet),
    inputDecorationTheme: InputDecorationTheme(
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12))),
  );
}
