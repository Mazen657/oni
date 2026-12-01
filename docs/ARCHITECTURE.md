# Architecture (modular monolith, PRD §7)

```
Flutter mobile ──HTTPS/WSS──┐                      ┌── Ollama / cloud adapters (Model Router)
Windows desktop agent ─WSS──┼─►  FastAPI (oni.app) ┼── SQLite (repositories) + encrypted artifacts
                            │   │ authz (outside LLM)└── Persistent scheduler
                            │   ├ agent / planner / memory / intelligence
                            │   ├ skills engine ──► Hub (device bridge) ──► desktop agent ──► UIA · Playwright · files · vision
                            │   └ monitoring (passive + Teach Mode) ► analyzer ► skills
```
| PRD component | Module |
|---|---|
| API Gateway | `oni/app.py` (auth, rate limits, correlation IDs, idempotent replay, WS) |
| Agent Runtime | `oni/agent.py` |
| LLM Provider Manager / Model Router | `oni/llm.py` |
| Personal Memory Service | `oni/memory.py` |
| Task Management / Planning Engine | `oni/tasks.py`, `oni/planning.py` |
| Proactive Event Engine / Notifications | `oni/events.py`, `oni/scheduler.py` |
| Monitoring Service / Workflow Recorder | `oni/monitoring.py` + `desktop_agent/observer.py`, `recorder.py` |
| Workflow Analyzer | `oni/analyzer.py` |
| Skill Registry / Execution Engine | `oni/skills.py` |
| Authorization Service | `oni/authz.py` |
| Device auth | `oni/devices.py`, `oni/hub.py` |
| Desktop Agent | `desktop_agent/` |
| Mobile Application | `mobile/` |
| Audit & Observability | `oni/db.py` (append-only audit), `/agent/activity`, `/executions` |
| Personal intelligence (Phase 15) | `oni/intelligence.py` |
| Voice (Phase 14) | `oni/voice.py`, `mobile/lib/core/voice.dart` |
| Backup/restore | `oni/backup.py`, `oni/cli.py` |

Key decisions (deviations from the PRD's suggestions, all behind interfaces): stdlib `sqlite3` repositories instead of SQLAlchemy/Alembic (the document-per-entity schema needs no migrations; swap the `Repo` class for PostgreSQL later); own persistent scheduler (`jobs` table; "APScheduler or an equivalent persistent scheduling solution"); rule-based NL extraction with optional LLM breakdown instead of a mandatory LLM.
Autonomy: A auto · B auto only under policy `allow_b_auto` and reversible, otherwise approval · C always approval (bound to action+resource, expires) · D never · unknown actions are D.
