# ONI for Windows: installer, launcher, first run

> **Reconstruction note:** the Flutter desktop shell is now the primary Windows frontend. Build it with `packaging\build_flutter_windows.ps1`; it produces `dist\ONI-Flutter\ONI.exe` and `dist\ONI-Flutter-Setup-<version>.exe`. That pipeline bundles `ONI-backend.exe` and the Flutter app auto-starts it with a per-user token, falling back to manual pairing if the sidecar is unavailable. The original PyInstaller launcher pipeline below is retained as the rollback baseline.

## What you get
`ONI-Setup-<version>.exe` (Inno Setup, per-user, **no admin rights**) installs `ONI.exe` to `%LOCALAPPDATA%\Programs\ONI`. `ONI.exe` is a single executable that is the launcher, the backend service and the desktop agent (it starts itself with `--service backend|agent`). No Python, no PowerShell, no environment variables.
Data lives in `%LOCALAPPDATA%\ONI` (outside the install folder): `data\oni.db`, `config\launcher.json` (no secrets), `logs\`, `artifacts\` (encrypted recordings), `workspace\`, `backups\`. Secrets (admin token, device token, AI keys, mail passwords, ntfy token) are in **Windows Credential Manager**.

## First launch (setup wizard, in the app window)
1. **System check**: Windows, free disk, writable folders, port (auto-picks a free one if busy), RAM/GPU with a recommended local model, Ollama (optional), Microsoft Edge (used for browser automation, no download), Tesseract (optional).
2. **AI providers (all optional)**: Ollama (detects it, lists models, tests, default model), Anthropic Claude API, OpenAI, Google Gemini, any OpenAI-compatible server. Each card states what it needs (API key / local install / URL), validates with a real model-list call, and can be skipped. ONI uses **API keys**; it cannot log in to consumer chat apps. Nothing blocks basic ONI if no provider is configured.
3. **Permissions**: you add the apps, websites, folders and programs ONI may use. System folders/drives, shells and dangerous tools are refused; reversible-action auto-approval is off by default.
4. **Email (optional)**.
5. **Finish**: starts the desktop agent (paired automatically; token rotated before it expires) and opens the dashboard.

## Everyday use
Tray menu: Open ONI · Start · Stop · Restart · Settings · Integrations · Diagnostics · Check for Updates · Exit. Closing the window keeps ONI running in the tray (setting). **Start with Windows is off unless you turn it on** (installer checkbox or Settings; per-user Run key). The dashboard shows backend, agent connection, providers/model, integrations and problems with repair hints.
Robustness: ordered start with health checks; automatic restart with back-off (gives up after 5 crashes/5 min and says why); graceful shutdown; orphan cleanup after a crash; port-conflict handling; corrupted-config recovery (restores `.bak` or resets and keeps the damaged copy); database backup before an upgrade; structured rotating JSON logs with secrets scrubbed; diagnostics bundle (Settings → Diagnostics).
Upgrades: run a newer installer over the old one; data, settings, pairing and credentials are untouched. Uninstall keeps your data unless you answer "Yes" to the removal prompt.
Updates: set an HTTPS manifest URL `{"version","url","sha256","notes"}` in Settings; ONI verifies the SHA-256 before running the installer, only after you confirm.

## Build it yourself (on Windows 10/11 x64)
```powershell
# Primary Flutter shell + Python backend sidecar
pwsh packaging\build_flutter_windows.ps1 -Version 2.0.0   # dist\ONI-Flutter\ONI.exe ; dist\ONI-Flutter-Setup-2.0.0.exe

# Legacy rollback launcher
pwsh packaging\build_windows.ps1 -Version 2.0.0           # dist\ONI\ONI.exe ; dist\ONI-Setup-2.0.0.exe
pwsh packaging\smoke_windows.ps1 -Installer dist\ONI-Setup-2.0.0.exe
pytest tests\windows -v
```
Needs Python 3.12, Inno Setup 6 (`choco install innosetup`). `.github/workflows/windows-installer.yml` does all of this on a `windows-latest` runner; run it on GitHub to get a tested `ONI-Setup.exe`. The folder build is large (several hundred MB: browser-automation, OpenCV); excluding unused libraries in `packaging/oni.spec` shrinks it.
