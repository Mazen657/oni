# ONI — your personal digital partner

*Your goals. Your priorities. Our progress.*

Self-hosted, local-first personal agent implementing the PRD end to end:

| Component | Where | Tech |
|---|---|---|
| Backend (agent, memory, tasks, planner, proactive engine, authorization, skills, monitoring, analyzer, voice, backup, API + WebSockets) | `oni/` | Python 3.12, FastAPI, SQLite |
| Windows desktop agent (UI Automation, browser automation, vision fallback, Teach Mode recorder, passive observer, tray, emergency stop) | `desktop_agent/` | Python, pywinauto, Playwright, OpenCV, Tesseract |
| Mobile app (Arabic/English, voice, approvals, emergency stop) | `mobile/` | Flutter, Riverpod, Dio |
| Persona / identity | `config/identity.json` | |
| Tests | `tests/` (+ `tests/windows/`, `mobile/test/`) | pytest, flutter_test |
| Live verification scripts | `scripts/` | |

**Read `docs/VERIFICATION.md` first** — it states exactly what was verified by automated tests in the build environment and what you must run on your own machines (Windows UI Automation, Flutter, live Ollama/cloud, speech).

## Quick start
```bash
python -m venv .venv && . .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e .[dev]
python -m oni.cli token                                  # generate the admin token
export ONI_API_TOKEN=<token> ONI_WORKSPACE=./workspace
python -m oni.app                                        # http://127.0.0.1:8000/docs
python -m oni.cli pair desktop                           # 8-character one-time code for the Windows PC
python -m oni.cli pair mobile                            # ... and for the phone
```
Full instructions (Ollama, cloud models, Docker, WireGuard, Windows agent, Flutter, voice, backup/restore): `docs/SETUP.md`.
