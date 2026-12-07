# ONI as an autonomous agent (what is implemented)

**Give ONI a goal** (`POST /api/v1/goals`, mobile → More → Goals). The goal engine (`oni/goals.py`) asks a model for a validated plan (1–8 steps with dependencies and success criteria), then runs each step through a **tool-calling loop** (`oni/agentloop.py`): the model replies with one JSON object per turn (`{"tool", "args"}` or `{"final"}`), ONI executes the tool, feeds the result back, and repeats. The protocol is provider-agnostic, so it works the same with Ollama, Claude, OpenAI-compatible servers and Gemini.

| Concern | Implementation |
|---|---|
| Planning, dependencies, prioritisation | `GoalEngine._plan` + `validate_plan` (unknown/forward deps, duplicates, size are rejected; the model is asked to repair invalid plans). Priority orders the goal list; execution is first-in-first-out across two workers. |
| Evaluation | After each step a verifier model call checks the report against the step's success criteria; vague claims are rejected and retried. |
| Failure recovery | Retry with a different approach → re-plan once → otherwise **pause and ask you** (`waiting_human`). No model available ⇒ the goal fails visibly (never a canned reply). |
| State persistence & resume | Every loop iteration is checkpointed in the database. Goals pause for approvals, answers and sleep (`wait.sleep`, woken by the scheduler). After a restart running goals become `interrupted`; ONI **never replays a side-effecting call that may have run**: it asks you (optional `auto_resume` for safe cases). |
| Context management | Full history per step; old tool outputs are compacted when the context grows. Persistent named AI conversations (`ai.ask`, `/ai/ask`) send the full history to any provider every turn. |
| Multi-agent | Role agents (`researcher`, `coder`, `reviewer`, `monitor`) with restricted tool sets via `agents.delegate` (depth ≤ 2); mailboxes (`agents.message` / `agents.inbox`) exchange text and file paths. |
| Model routing | Privacy (sensitive ⇒ local only), complexity, availability (circuit breaker), budgets/cost (`UsageTracker`, 50/80/100 % events), user preference. Cloud only when enabled. |
| Limits | Iteration cap, time cap, per-call output cap, `max_minutes`, cancellation, emergency stop. |

## Tools (`GET /api/v1/tools` lists them with their risk)
Tasks, memory, notifications, workspace files, mail search/summary, other AIs, delegation, human questions, sleeping, **browser** (goto, full-page `snapshot`, structured `extract`, `wait_text`, click, fill, `upload`, download), **PC files**, **app launch**, **VS Code open**, **command execution** (`cmd.run`, argv only, no shell), **process list/stop**, and **AI-session inspection**.

## Permissions (enforced outside the model, `oni/authz.py`)
A = automatic · B = automatic only if you enabled "reversible actions" (otherwise approval) · C = always approval (bound to action+resource, expires) · D = never.
Commands are classified from argv: read-only/dev tools (`git status`, `pytest`, `npm test`…) are B; installs/pushes/deletes/unknown programs are C; shells, `rm -rf /`, format, registry, shutdown, `curl|sh`-style are refused. The PC additionally allows only executables you list, only inside folders you grant, with scrubbed environment (no keys/tokens), 64 KB output cap, timeouts, process-tree kill, POSIX memory limits. Everything is audited (append-only). Approvals appear in the app; approving **resumes the goal automatically**.

## Supervising Claude (or any AI chat) in a browser
`ai_session.inspect` takes a full page snapshot and classifies the session as `working`, `waiting_input`, `permission`, `error`, `limit`, `complete`, `stalled` or `unknown`, extracts the stage (files mentioned, code blocks, checklist, last message), tracks it across polls and raises `ai.limit_reached` / `ai.session_complete` / `ai.session_error` / `ai.waiting_input` / `ai.stalled` events on transitions. A goal such as *"Monitor Claude until it finishes"* loops inspect → sleep → inspect and notifies you. The phrase rules are editable (`/aimon/rules`). **They are generic and have not been verified against the live claude.ai UI** (it is tested against a faithful local chat page). Log in to the site yourself in ONI's browser profile; ONI never types credentials. Check the provider's terms before automating a consumer web UI.

## Notifications
Rules (`/notification-rules`) match events by name/wildcard, conditions (`eq ne gt gte lt lte contains in regex`), thresholds ("3 in 30 min"), schedules, cooldowns, priority, quiet hours (urgent can override), and channels: in-app, **push via ntfy** (HTTP to your ntfy server/topic; install the ntfy app on your phone), webhook. Persistent event history (`/events`) and a notification center (`/notification-center`). Defaults cover goals, AI limits/quotas, AI-session state, important mail, deadlines, overdue tasks, desktop offline, server health, long-running goals. Native FCM/APNs push is **not** implemented; ntfy is the supported way to get alerts while the app is closed.

## Email
IMAP (generic, Gmail, Outlook) with password/app-password or **OAuth2 (XOAUTH2)**; you must register your own Google/Microsoft OAuth client (ONI cannot ship one). Inbox monitoring, VIP sender/domain, keyword and mute rules, deadline detection (English/Arabic), importance scoring with reasons, optional local-LLM refinement for ambiguous mail, AI summaries on a **local model only**, events → notifications. Bodies are not stored (500-char snippet + summary), retention purge. Sending email is **not** implemented.
