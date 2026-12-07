import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Renders an AsyncValue with consistent loading/error/refresh behaviour.
Widget asyncBody<T>(WidgetRef ref, AsyncValue<T> v,
        ProviderBase<AsyncValue<T>> p, Widget Function(T) build) =>
    v.when(
      data: (d) => RefreshIndicator(
          onRefresh: () async => ref.invalidate(p as ProviderOrFamily),
          child: build(d)),
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Center(
          child: Padding(
              padding: const EdgeInsets.all(24),
              child: Text('$e', textAlign: TextAlign.center))),
    );

void snack(BuildContext c, String m) =>
    ScaffoldMessenger.of(c).showSnackBar(SnackBar(content: Text(m)));
