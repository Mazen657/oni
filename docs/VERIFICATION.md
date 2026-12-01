# Verification report

## A. Verified by automated tests in the build environment (Linux)
`pytest` → **84 passed, 5 skipped** (the 5 skipped are the Windows-only tests in `tests/windows/`).
Clean-install check: the final ZIP was unzipped, installed into a fresh virtualenv with `pip install ".[desktop,dev]"` and the suite passed twice (84 passed, 5 skipped). Run `python -m playwright install chromium` after installing so the browser build matches your Playwright version (a mismatch is the one environmental failure we hit).
Real components used (not mocks): the FastAPI server run under uvicorn, real WebSockets, SQLite, the scheduler, **real headless Chromium via Playwright**, real OpenCV template matching and **Tesseract OCR**, real encryption (Fernet), real zip backup/restore, real HTTP servers speaking the Ollama / Anthropic / OpenAI wire formats for adapter tests.

| Area | Evidence (test) |
|---|---|
| End-to-end product loop | `test_e2e_teach_analyze_skill_execute_verified`: Teach Mode → recorded in real browser → redaction → analyzer questions → resolve → skill → controlled test → approve → publish → real execution with download + verification → idempotent re-run → audit trail → failed step detected |
| Emergency stop independent of LLM; policy denial never reaches the browser | `test_e2e_emergency_stop_and_policy_denial_never_reach_browser`, `test_device_emergency_stop_pauses_server`, `test_stop_all_cancels_and_signals_device` |
| Desktop reconnection < 30 s after server recovery; revoked/invalid devices rejected | `test_client_reconnects_after_server_restart_within_30s`, `test_revoked_device_stops_retrying_and_bad_token_rejected`, `test_revoked_device_ws_rejected` |
| Per-device auth: pairing, single use, rotation, revocation, expiry, hashed storage, scopes | `test_pairing_register_revoke_rotate_expiry`, `test_token_expiry_and_hashing`, `test_desktop_token_cannot_use_rest_api` |
| WebSockets (/ws/agent streaming chat, /ws/device lifecycle, command round trip with expiry) | `test_ws_*`, `test_bridge_roundtrip_and_expiry_fields` |
| Persistent scheduler survives restart; one recovery run after outage; error isolation | `test_scheduler_*` |
| Passive observation minimization, exclusions, retention, pattern detection | `test_passive_*`, `test_retention_*`, `test_pattern_detection_*`, `test_observer_privacy` |
| Teach Mode: single session, redaction, encryption at rest, limit stops recording immediately, delete | `test_teach_lifecycle_*`, `test_recorder_indicator_limit_and_stop`, `test_browser_recording_redacts_and_has_no_keystrokes` |
| Analyzer: draft from recording, never invents objective/coordinates, optional steps, merging | `test_analyzer_*` |
| Skill engine: lifecycle, test-before-approve, immutable versions, loops/retries/recovery bounds, scopes, sensitive inputs never stored, no silent overwrite, idempotency, interrupted ≠ replayed | `test_*skill*`, `test_loops_bounded_*`, `test_sensitive_literals_*`, `test_interrupted_*` |
| Authorization matrix A–D, approvals bound to action+resource, scopes, prompt-injection cannot grant permission | `test_authz_*`, `test_approval_bound_*`, `test_injected_page_text_*` |
| Audit append-only | `test_audit_is_append_only` |
| Memory provenance, conflicts, inferred≠confirmed, expiry | `test_inference_never_*`, `test_memory_*` |
| Planner hard constraints, explanation, overrides, capacity; intelligence improves estimates (MAE), bounded feedback learning | `test_planner_*`, `test_daily_plan_*`, `test_estimation_improves_*` |
| Provider adapters: Ollama (generate/stream/structured), Anthropic, OpenAI-compatible, fallback, sensitive-stays-local, cloud opt-in | `tests/test_providers.py` |
| Backup/restore round trip, tamper detection | `test_api_backup_restore_roundtrip`, `test_backup_file_verify_and_tamper` |
| Voice pipeline logic (language, confirmation rules, authentication) | `test_voice_pipeline_*` |
| Performance targets: API p95 < 500 ms, recommendation < 5 s | `test_prd_performance_targets` |
| Vision fallback never blind-clicks (found & fixed a flat-template false match) | `test_vision_*`, `test_dispatcher_vision_click_*` |
| Recurring tasks, task breakdown, notification dedup, daily briefing, rate limiting, idempotent replay | `test_recurring_*`, `test_notification_dedup_*`, `test_rate_limit_*` |

## B. Written in full but NOT executed in the build environment — you must run these
| Item | Why it couldn't be run here | How to verify |
|---|---|---|
| Windows UI Automation (`desktop_agent/win_ui.py`), pynput click capture, focus-leave typing capture, foreground sampler, mss screenshot, tray, recording badge, global hotkey | Build environment is Linux | `pytest tests/windows -v`, then `docs/WINDOWS_VERIFICATION.md` |
| Flutter app (`mobile/`) incl. its unit tests, on-device STT/TTS, notifications | No Flutter/Dart SDK or device available | `cd mobile && flutter create . --platforms=android,ios && flutter pub get && flutter analyze && flutter test`, then run on a phone. **Expect to fix small compile errors**: this code has never been compiled. |
| Live Ollama (generate/stream/structured, Arabic), live cloud adapters | No Ollama server, no API keys, restricted network | `python scripts/verify_live_integrations.py` (adapters are verified against local servers speaking the same wire formats) |
| Voice engines (faster-whisper STT, Edge TTS, Egyptian Arabic quality) | No audio hardware, restricted network | same script (TTS→STT round trip in English and Arabic) |
| Docker image / compose, WireGuard | No Docker daemon | `docker compose up -d --build`; follow `docs/SETUP.md` §2 |
| Hardware benchmarks on the HP i5 / 8 GB server (PRD §17.10) | Different hardware | Try `ONI_LOCAL_MODEL` candidates and measure with the script |

## C. PRD §20 final acceptance (status)
1 persistent agent ✔ · 2 project/task context ✔ · 3 create/organize/prioritize/track ✔ · 4 recommend + explain ✔ · 5 daily briefing ✔ · 6 local+hybrid AI ✔ (adapters verified, live services = B) · 7 Windows + Flutter access ◐ (server/agent verified end-to-end; Windows UIA and Flutter = B) · 8 passive patterns ✔ (device sampler = B) · 9 Teach Mode ✔ browser (real Chromium) / ◐ Windows UI (B) · 10 analyzer ✔ · 11 review/approve ✔ · 12 execute validated workflows ✔ · 13 independent verification ✔ · 14 failures logged/handled ✔ · 15 authz outside LLM ✔ · 16 high-risk approval ✔ · 17 emergency stop ✔ (hotkey/tray = B) · 18 privacy/retention ✔ · 19 backup/recovery ✔ (restore tested on SQLite; run your own drill) · 20 critical tests pass ✔ (section A).
**Not complete until you have run section B.** Send me the failures and I will fix them.

## D. Known limitations
- Natural-language task extraction is rule-based (English/Arabic patterns); the LLM is used for chat, breakdown suggestions and objective *suggestions* only.
- The workflow analyzer is exact for browser recordings; Windows-UI recordings depend on UIA exposing automation ids/names (otherwise it asks you to re-record rather than guessing coordinates).
- Single-user by design (PRD non-goal: multi-user). One shared admin token for administration.
