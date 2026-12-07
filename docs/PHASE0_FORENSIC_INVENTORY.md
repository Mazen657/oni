# ONI Phase 0 Forensic Inventory

Date: 2026-12-06  
Scope: `D:\hard\Work\Project\ONI`  
Status vocabulary: PASS, FAIL, SKIPPED, BLOCKED, NOT VERIFIED.

## Executive Verdict

- The latest functional source is `D:\hard\Work\Project\ONI\oni-release\oni` (project version `2.0.0`).
- The git-backed tree `D:\hard\Work\Project\ONI\oni` is older (`oni/__init__.py` = `0.1.0`) but contains the only local git history and remote.
- Do not delete either tree yet. Preserve both, preserve `verified-artifacts`, and preserve the original logo files.
- The release tree is not a git repository. The git tree has exactly one commit (`431d58c`, 2026-12-01) and no tags.
- Current automated suite is **1 failed, 164 passed**; the failure is the newly added Chat/Goals launcher UI test.
- The Flutter app cannot currently resolve dependencies and has no platform runner directories, so it is not buildable.
- The git tree tracks a real encryption key file at `artifacts/.key`; treat it as compromised and remove/rotate before publishing.

## Workspace Map

| Path | Role | Current state |
|---|---|---|
| `D:\hard\Work\Project\ONI\Logo` | Branding source | Two 1024x1024 `.jfif` sphere renders; no ONI lettering asset |
| `D:\hard\Work\Project\ONI\oni` | Git-backed historical source | 317 files; 23 modified, 32 untracked; contains local token, DB, vault key |
| `D:\hard\Work\Project\ONI\oni-release` | Release evidence/root | 2.05 GB; logs, run homes, protected artifacts, report files |
| `...\oni-release\oni` | Latest working source | 27,415 files / 1.83 GB, mostly `.venv`, `.build-venv`, `dist`, `build` |
| `...\oni-release\verified-artifacts` | Protected release evidence | 7 files / 266.4 MB; two protected builds |

## Canonical Source Assessment

The release tree is the current source of truth for functionality.

- Release `oni/__init__.py`: `2.0.0`.
- Historical tree `oni/__init__.py`: `0.1.0`.
- Code comparison excluding generated directories:
  - Source files: 131
  - Release files: 128
  - Files only in source: 5 (`.oni_local_token`, `oni.db`, `RUN_ONI.md`, two launch scripts)
  - Files only in release: 2 (`.venv-install.log`, `packaging/version_info.txt`)
  - Changed shared files: 40, including `app.py`, `agent.py`, `llm.py`, `api_agentic.py`, `launcher/*`, `pyproject.toml`, and tests.
- The release tree contains the later 2.0.0 implementation and the final verified build.
- The historical tree is still valuable for git provenance and original commit history, but its code is older and it contains committed secrets.

Recommended canonical strategy:

1. Use `oni-release\oni` as the base for the reconstructed repository.
2. Preserve `D:\hard\Work\Project\ONI\oni` as a historical/archive tree, not as the active base.
3. Preserve the existing remote/history reference, but do not push or publish without explicit authorization.
4. Create a fresh clean repository from the selected canonical files rather than rewriting either tree in place.

## Existing Architecture

- Backend: Python/FastAPI modular monolith in `oni/`, SQLite document repositories.
- API: 88 route decorators in `app.py` plus 41 in `api_agentic.py` (129 total endpoints).
- Authorization: external to the model in `oni/authz.py`; tool calls pass through `ToolRegistry` and audit.
- Agent runtime: `oni/agent.py`, `oni/agentloop.py`, `oni/goals.py`.
- Multi-agent layer: `oni/agents.py` with persistent conversations, mailboxes, role delegation.
- Provider layer: `oni/llm.py` plus `providers_cfg.py` for Ollama, Anthropic, OpenAI-compatible, Gemini, and offline fallback.
- Tools: 36 tool registrations in `oni/toolset.py`, including filesystem, browser, desktop, command, mail, memory, notifications, delegation, and AI-session inspection.
- Desktop agent: `desktop_agent/` using WebSocket, UI Automation, Playwright, vision, recorder, tray, and emergency stop.
- Windows packaging: PyInstaller + Inno Setup in `packaging/`; per-user install.
- Old desktop UI: HTML/JS inside `oni/launcher/ui/index.html`, displayed through Edge/Chrome app mode.
- Flutter app: `mobile/` with Riverpod, Dio, WebSocket, secure storage, speech, notifications, and screens for chat, goals, tasks, skills, activity, approvals, monitoring, and settings.

Architecture gaps against the new target:

- No MCP integration in ONI source. MCP references found only inside third-party packages in `.build-venv`.
- No universal plugin-style provider registry; provider construction is still centralized and code-driven.
- No single cross-platform Flutter frontend for Windows; the Windows UI is still the old HTML launcher.
- No shared Flutter domain layer/desktop shell; mobile app is UI-specific and incomplete.
- No documented master-orchestrator contract spanning providers, agents, tools, MCP, and devices.

## Flutter Assessment

- Flutter is installed: `3.47.5`, Dart `3.13.4`.
- Windows desktop support and Visual Studio 2022 + Windows 10 SDK are present.
- Android toolchain is present but Android licenses are not accepted.
- `mobile/` contains only `lib/`, `test/`, `pubspec.yaml`, `analysis_options.yaml`, and `README.md`.
- No `android/`, `ios/`, `windows/`, `linux/`, `macos/`, or `web/` platform directories exist.
- `flutter pub get` currently fails:
  - `flutter_secure_storage ^9.2.2` requires `flutter_secure_storage_web` with `js ^0.6.3`.
  - `speech_to_text ^6.6.2` requires `js ^0.7.1`.
  - Version solving fails.
- Suggested direction to evaluate: upgrade `flutter_secure_storage` to a compatible release or downgrade `speech_to_text`; do not choose blindly, verify all platforms and secure storage behavior.
- The app has never been compiled as a desktop application.
- Existing Flutter screens already cover chat and goals; do not build another separate UI without first deciding how the Windows launcher and Flutter app converge.

## Branding Findings

- Only these image assets exist outside generated bundles:
  - `Logo\Gemini_Generated_Image_aqffczaqffczaqff.jfif` — light background sphere, 1024x1024, SHA-256 `D21A19BC...D49B404`.
  - `Logo\Gemini_Generated_Image_erouzverouzverou.jfif` — dark background sphere, 1024x1024, SHA-256 `F4B05629...6815BC`.
- Both are colorful liquid-glass sphere renders without ONI lettering.
- No ONI-branded app icon exists.
- `packaging/oni.spec` looks for `packaging/oni.ico` but that file is missing, so the executable is built without a custom ONI icon.
- The installer also does not reference a custom `SetupIconFile`.
- Brand work must preserve the original sphere identity and add the white ONI lettering deliberately.

## Security and Privacy Findings

- `D:\hard\Work\Project\ONI\oni\artifacts\.key` is tracked by git in commit `431d58c`.
  - It is a 44-byte base64 value that decodes to 32 bytes.
  - `oni/security.py` uses this kind of value as a Fernet encryption key for recordings/screenshots.
  - Treat this key as compromised because it is in git history.
- `D:\hard\Work\Project\ONI\oni\.oni_local_token` is a 44-byte local token file.
  - It is currently untracked, but `.gitignore` does not exclude it.
- `D:\hard\Work\Project\ONI\oni\oni.db` is a local SQLite database.
  - It is ignored by `*.db`, but it contains user/test state and must not be published.
- Current `.gitignore` is only:

  ```text
  __pycache__/
  *.db
  .env
  workspace/
  ```

- No hardcoded provider API keys were found in source config files. `docker-compose.yml` uses environment placeholders.
- Release test homes contain test `control.json`, `launcher.json`, and `oni.db` files. `control.json` contains only `pid`, `port`, and `url`; no control token was found there.
- Before GitHub publication:
  1. Remove `artifacts/.key` from the index and history.
  2. Rotate any key that may have protected real data.
  3. Ignore `.oni_local_token`, local databases, vault keys, workspace data, logs, and test homes.
  4. Re-run a secret scan after cleanup.

## Verification State

Final protected release evidence remains valid:

- Installer: `150,518,435` bytes, SHA-256 `C6003AE232F86C45E43493C216748F1F07D737C8CFE9B395655C6A9BED71AFCF`.
- Executable: `18,163,373` bytes, SHA-256 `3A3FE878D15F09E64AF685CCEB17636746FB1C69DB2BFAF510AEB90C1282501C`.
- Both `NotSigned`.
- Current `dist` hashes match the protected `C6003AE2` build exactly.
- The packaged launcher UI differs from the current source UI because the Chat/Goals edits were made after the final build.

Current suite after the new Chat/Goals work:

- `164 passed, 1 failed, 4 warnings in 364.34s`.
- Failure: `tests/test_launcher_ui.py::test_chat_and_goals_pages_use_real_backend` times out waiting for `hello from fake ollama`.
- Per the new directive, do not keep patching the old desktop UI. Freeze this work and replace it with the Flutter direction after architecture decisions.
- Historical failed logs exist (`final-suite-1.log`, `stream-retest.log`, `voice-av-fix.log`, `live-agent.log`), but the final gate report records the later successful reruns. Do not treat old failures as current without re-running.

Documented blockers remain:

- Code signing certificate unavailable.
- No live cloud-provider credentials.
- No Windows 11 verification host.
- No real prior-version installer/source for upgrade testing.
- Non-admin environment prevents machine-wide install verification.
- Offline TTS is not verified; EdgeTTS requires network.

## Repository Hygiene

Current disk use:

- `oni-release`: 2.05 GB.
- `oni-release\oni`: 1.83 GB.
- `dist`: 698.9 MB (2,465 files).
- `.build-venv`: 658.4 MB (14,054 files).
- `.venv`: 408.7 MB (10,595 files).
- `build`: 59 MB.
- `verified-artifacts`: 266.4 MB (7 files, protected, keep).
- Timestamped run directories: 15, mostly under 0.5 MB each.

Generated or non-source material to exclude from the new repository:

- `.venv`, `.build-venv`, `build`, `dist`, `.pytest_cache`, `__pycache__`, `oni.egg-info`.
- Timestamped test homes and logs under `oni-release`.
- Local databases, tokens, encryption keys, workspace data, recordings.

Do not delete the protected artifacts or release evidence. Archive or quarantine them outside the clean source repository.

## Repository Gaps

- No `LICENSE` file at project root.
- No package lock/constraints file for reproducible Python installs.
- CI uses Python 3.12; this host runs 3.13.5.
- No Flutter platform runners and no desktop build configuration.
- No app icon or installer icon.
- No MCP client/server implementation.
- No architecture documentation matching the new Flutter-first design.
- No documented canonical-source decision yet beyond this report.
- README and some docs contain corrupted-looking non-ASCII text in console output; verify UTF-8 encoding before publishing.

## Protected and Must-Preserve Items

- `oni-release\verified-artifacts\2026-12-05-C6003AE2\` — final protected build.
- `oni-release\verified-artifacts\2026-12-05-5DC67B2A\` — prior protected build.
- `Logo\*.jfif` — original branding source.
- `oni-release\FINAL_RELEASE_GATE_REPORT.md`.
- `oni-release\PRODUCTION_RELEASE_REPORT.md`.
- `oni-release\PRODUCTION_READINESS_PLAN.md`.
- Existing release logs and test evidence until the new architecture is verified.
- Historical git tree `D:\hard\Work\Project\ONI\oni` until a clean repository and archive are established.

## Phase 1 Recommended Sequence

1. Freeze the old UI work and record it in a patch/archive; do not add more HTML launcher features.
2. Create a clean staging repository from the release tree, excluding generated files, test homes, local secrets, and build outputs.
3. Remove and rotate the committed encryption key; add a complete `.gitignore` and secret scan.
4. Resolve Flutter dependency compatibility and scaffold Windows/mobile platform runners.
5. Define the shared Flutter architecture: app shell, domain models, API/WebSocket client, state management, and platform adapters.
6. Define the provider registry, tool registry, MCP adapter boundary, and master-orchestrator interfaces before implementation.
7. Re-run the full suite and build pipelines from the clean tree; preserve the protected 2.0.0 artifacts as the rollback baseline.

## Phase 0 Conclusion

Phase 0 is complete enough to choose the release tree as the canonical functional base and to proceed with architecture design, subject to the security cleanup and Flutter dependency work above. No deletion, move, or rewrite should happen until a clean staging tree and a verified rollback path exist.
