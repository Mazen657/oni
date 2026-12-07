# Branding Sources

## Original Assets

- `source/logo-light.jfif` — 1024x1024 colorful liquid-glass sphere on a light background.
- `source/logo-dark.jfif` — 1024x1024 colorful liquid-glass sphere on a dark background.

Both are unlettered. The required ONI wordmark is not present in the original assets and must be composed without changing the sphere identity.

## Temporary Windows Icon

`generated/oni.ico` is generated from `source/logo-dark.jfif` with a circular alpha mask and is currently embedded in the Flutter Windows runner. It is a temporary icon: the sphere is preserved, but no ONI lettering has been added yet. Replace it when the approved lettered master is available.

Generated derivatives:

- `generated/oni.ico` — Windows multi-size icon (16-256 px).
- `generated/oni-logo-dark-1024.png`, `-512.png`, `-256.png` — dark variants.
- `generated/oni-logo-light-1024.png` — light variant.

## Required Deliverables

- High-resolution master with white ONI lettering.
- Windows `.ico` with multiple sizes.
- Installer icon.
- Tray icon.
- Splash/app icon.
- Platform icons for Flutter desktop and mobile.
- Light and dark variants where needed.

## Constraints

- Preserve the original colorful liquid-glass sphere.
- Use white ONI lettering as the primary mark.
- Do not replace the brand with a generic icon.
- Keep source files and generated derivatives separate.
