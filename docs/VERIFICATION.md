# Verification report (v2.0)

## A. Verified by automated tests in the current Windows build environment
`python -m pytest -q` → **195 passed** (352.50s) on Windows 10 with Python 3.13.5, including `tests/windows/`. `flutter analyze` → **no issues**; `flutter test` → **8 passed**. Real components used: the real FastAPI backend and desktop-agent **processes**, real WebSockets, SQLite, the persistent scheduler, **headless Chromium (Playwright)** for browser intelligence and for driving the launcher UI, Windows Credential Manager, real subprocess command execution, real OpenCV/Tesseract, real encryption, real zip backup/restore, local servers speaking the IMAP, OAuth token, Ollama/Anthropic/OpenAI/Gemini and ntfy/webhook wire formats. **Only the LLM is scripted** in the agent tests.

| Area | What is proven |
|---|---|
| Tool-calling loop | iterative tool use with results, permission denial, approval-required pause, dangerous commands refused, JSON repair/limits, untrusted-content quoting, audit entries |
| Goal engine | plan validation, dependency ordering, step results passed on, retry → replan → ask-human, verifier rejection, cancel, model outage is a visible failure, **persist/resume after restart**, interrupted side-effects are never replayed, sleep/wake via scheduler, approvals via API resume the goal |
| Multi-agent / conversations | full history sent every turn, role agents with restricted tools, depth limit, mailboxes |
| Routing | privacy (sensitive never cloud), complexity, circuit breaker, budgets/quotas (50/80/100 % events), rate-limit event, degraded flag |
| Browser intelligence (real Chromium) | full-page snapshot, structured extraction, wait-for-text, file upload (folder-scoped), screenshot, host guard |
| **Claude-style session monitor (against a local chat page, not claude.ai)** | working → complete transition across a sleep/wake, limit banner with reset time, events, notifications |
| Dev loop (real commands) | read file → run tests (fail) → edit → run tests (pass) with the real command runner; sandbox limits (allow-list, cwd scope, env scrub, timeout, output cap, cancel, tree kill, dangerous refused even if allow-listed) |
| Notification center | rules, conditions, thresholds, cooldowns, quiet hours + held queue, schedules, ntfy/webhook delivery, secrets never in config, history |
| Email | IMAP incl. XOAUTH2 against a protocol-level fake server, incremental polling, classification and reasons, deadlines, local-LLM refinement, summaries never reach a cloud model, OAuth PKCE exchange/refresh, state single-use |
| Providers | Ollama (chat/stream), Anthropic, OpenAI-compatible, Gemini request shapes; model listing; runtime reconfiguration through the API |
| Launcher | config corruption recovery, per-directory logs with secret scrubbing, process manager with real children (health, graceful stop, back-off/give-up, port conflicts, orphan reaping, never kills its own children), permission validators, updater (SHA-256, HTTPS), opt-in autostart logic |
| **Artifact key management** | `ONI_ENCRYPTION_KEY` precedence; OS-keyring generation without a key file; legacy key-file import with decryption preserved; keyring-before-file precedence; invalid-key rejection; encrypted-file fallback; persistent apps request keyring, memory apps stay ephemeral |
| **Windows integration** | Windows Credential Manager backend, HKCU autostart round trip, installed Edge/Playwright automation, tray icon build, real Windows UI automation, screenshot capture, full launcher selftest with the real Windows backend |
| **Full launcher stack, real processes** | start → auto-pair → agent connects → permissions synced to backend and agent config → no secrets in config files or command lines → stop → **upgrade keeps data and device pairing** → revoked device re-paired automatically |
| **First-run wizard through the real UI (Chromium)** | system check → start backend → provider test/save → guided permissions with refusals → finish → live dashboard → stop/start → opt-in autostart → secret-free diagnostics bundle; control API token/Host-header protection |
| **Frozen build** | PyInstaller (same spec) built a binary on Linux; `ONI --selftest` ran backend + agent as child processes, paired and connected, twice, with the pairing preserved |
| Earlier suites | all v1 tests (backend, desktop agent E2E, providers, security, backup, scheduler) still pass |

## B. Written but NOT verified here: you must run these (exact commands)
| Item | Why not verified | How |
|---|---|---|
| **The Windows installer and `ONI.exe`** (PyInstaller on Windows, Inno Setup script, install/upgrade/uninstall) | Not rebuilt in this pass; Inno Setup is not available here | `pwsh packaging\build_windows.ps1` then `pwsh packaging\smoke_windows.ps1 -Installer dist\ONI-Setup-2.0.0.exe`, or run the `windows-installer` GitHub workflow |
| **Real LLMs driving the agent** (does your model follow the JSON protocol and finish goals?) | No live model used in this pass | `python scripts/verify_agent_live.py` (try 3B+ local models or a cloud model; 1B models usually fail) |
| Real Ollama, Anthropic, OpenAI, Gemini calls | No keys/servers/network | `python scripts/verify_live_integrations.py` |
| **claude.ai UI monitoring** | Phrase rules/selectors are generic; site and terms can change | Open claude.ai in ONI's browser profile, run a *Monitor* goal, adjust `/aimon/rules` |
| Gmail/Outlook OAuth and real IMAP servers | Needs your OAuth client / accounts | Add an IMAP account with an app password first; OAuth via `/integrations/mail/oauth/start` |
| Flutter release build on a device, voice engines, Docker | Analyze and widget tests pass; release device run and voice/Docker environments were not exercised here | `mobile/README.md`, `docs/VOICE.md`, `docker compose up` |
| Push while the app is closed | ntfy only (tested against a fake server); FCM/APNs not built | Configure ntfy in Notifications, install the ntfy app |
| Publication from this git history | The compromised key remains in the current git history, including `HEAD` and `431d58c`; the working tree deletion does not remove history | Rebuild a clean history from the sanitized tree, then verify the key path is absent from all reachable commits |

## C. Known limitations
Goal quality depends on the model. Agent tests script the LLM. Windows job-object resource limits for commands are not implemented (POSIX rlimits are). Sending email is not implemented. ONI cannot log in to consumer chat products (API keys only). The frozen folder is large (~600 MB on Linux). The control window uses Edge/Chrome `--app` mode rather than an embedded WebView. The historical git history still contains the compromised `artifacts/.key`; do not publish it until a clean history has been built and verified.
