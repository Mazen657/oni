# ONI Phase 1 Architecture and Migration Design

Date: 2026-12-06  
Status: design baseline for reconstruction  
Canonical functional base: `D:\hard\Work\Project\ONI\oni-release\oni`  
Historical source: `D:\hard\Work\Project\ONI\oni`

## 1. Design Goals

ONI must become one coherent product rather than a collection of launcher pages, a mobile-only Flutter client, and a Python backend that happen to coexist.

Primary goals:

- Flutter becomes the primary frontend for Windows first, then mobile and other desktop platforms.
- The Python backend remains the authority for state, policy, tools, memory, providers, and audit.
- Providers, agents, tools, MCP servers, and devices share one orchestration model.
- Local-first behavior is the default; cloud providers are optional and policy-controlled.
- The repository is clean, reproducible, and safe to publish.
- Existing working backend behavior, user data, and protected release artifacts are preserved.

Non-goals for the first migration slice:

- Rewriting the backend in another language.
- Replacing SQLite before the domain boundaries are stable.
- Rebuilding every screen before the app shell and API contracts are proven.
- Deleting the historical source tree or protected release evidence.
- Shipping a public release without signing, license, and security cleanup.

## 2. Target Repository Layout

The physical move should be incremental. The target logical layout is:

```text
oni/
├─ apps/
│  ├─ desktop/                 # Flutter desktop shell, Windows first
│  └─ mobile/                  # Flutter mobile app
├─ packages/
│  ├─ oni_core/                # Dart shared domain, API/WS client, state
│  └─ oni_ui/                  # Dart shared theme and components
├─ services/
│  ├─ api/                     # Python FastAPI application
│  ├─ desktop_agent/           # Python Windows agent
│  └─ worker/                  # optional background workers later
├─ tools/
│  ├─ dev/                     # local developer scripts
│  └─ release/                 # release verification scripts
├─ packaging/
│  ├─ windows/                 # Inno Setup/MSIX inputs
│  └─ common/
├─ branding/                   # source logos, generated icons, licensed assets
├─ docs/
└─ tests/
```

Migration rule: do not move Python packages until imports and entry points are covered by tests. In the first slice, keep the existing `oni/`, `mobile/`, `desktop_agent/`, and `packaging/` directories and introduce the target boundaries through new modules and re-exports.

## 3. Backend Architecture

The backend remains a modular monolith with explicit boundaries:

```text
HTTP/WS API
   │
   ├─ API routers / schemas / auth dependencies
   │
   ├─ Orchestrator
   │    ├─ intent + planning
   │    ├─ agent delegation
   │    ├─ tool broker
   │    ├─ approvals
   │    └─ trace / audit
   │
   ├─ Domain services
   │    ├─ goals, tasks, projects
   │    ├─ conversations, memory
   │    ├─ skills, monitoring, notifications
   │    └─ devices, mail, voice
   │
   ├─ Infrastructure
   │    ├─ SQLite repositories + migrations
   │    ├─ provider adapters + registry
   │    ├─ MCP client manager
   │    ├─ secret store / vault
   │    └─ event bus / scheduler
   │
   └─ Desktop agent hub (WSS)
```

### Boundary rules

- Routers may call application services, never repositories directly.
- Domain services must not import FastAPI request objects.
- Providers return text/structured results and errors; they do not authorize actions.
- Tools execute only through `ToolBroker`; no direct model-to-handler execution.
- Policy and authorization are outside the model.
- All tool effects are audited with actor, action, resource, call key, decision, and result.
- All external content is marked untrusted and quoted as data.

### Incremental module extraction

Introduce these packages behind re-exports while keeping existing imports working:

```text
oni/core/           config, clock, errors, ids, events
oni/domain/         pure domain services and contracts
oni/providers/      registry, router, adapters
oni/tools/          registry, broker, builtin tools, MCP adapters
oni/orchestration/  orchestrator, agent runtime, delegation
oni/persistence/    repositories, migrations, backup
oni/security/       auth, authz, vault, redaction, rate limits
oni/api/            routers, schemas, dependencies
```

Existing modules such as `oni/app.py`, `oni/agent.py`, `oni/llm.py`, and `oni/tools.py` become compatibility facades during migration.

## 4. Provider Registry and Model Router

The current provider abstraction is useful but code-driven. Replace it with a descriptor-based registry.

### Core contracts

```text
ProviderKind
  id, label, local, requires_key, default_url,
  capabilities, auth_style, discovery, factory

ProviderInstance
  id, kind, display_name, base_url, model, enabled,
  local, secret_ref, options, health

ModelDescriptor
  id, provider_id, display_name, context_window,
  supports_streaming, supports_tools, supports_vision,
  supports_embeddings, supports_structured_output,
  cost_tier, latency_class, local

ModelRouter
  route(request) -> ordered provider chain
  health, circuit breaker, preference, sensitivity policy,
  complexity policy, budget policy, fallback policy
```

### Required provider capabilities

- Ollama local models.
- OpenAI-compatible servers, including LM Studio/vLLM/OpenRouter.
- Anthropic.
- Gemini.
- Offline deterministic fallback.
- Future adapters through the same registry without editing router internals.

### Routing policy

Routing order is determined by:

1. Sensitivity: sensitive content never goes to cloud unless explicitly allowed by policy.
2. Availability and health.
3. Capability match: chat, streaming, tools, vision, structured output.
4. User preference.
5. Complexity and cost tier.
6. Budget exhaustion.
7. Offline fallback.

Every routing decision should be observable in traces without exposing prompts or secrets.

### Secrets

- Provider keys live only in the OS keyring or an explicitly configured server secret store.
- Keys are bound to provider host, not just provider kind.
- Changing a provider host requires re-entering the key.
- Provider configuration in SQLite stores only `secret_ref` and non-secret metadata.
- Never place API keys in URLs, logs, client storage, or release artifacts.

## 5. Master Orchestrator

The orchestrator is the single authority for turning a user request into a bounded sequence of model calls, agent delegation, tool calls, approvals, and a response.

### Contracts

```text
UserRequest
  text, conversation_id, attachments, sensitivity, locale, source

OrchestrationPlan
  steps, budget, required_approvals, trace_id

AgentTask
  goal, role, allowed_tools, context, deadline, budget

ToolCall
  name, args, call_key, risk, resource, reversible

ToolResult
  status, result, error, untrusted, audit_id

ApprovalRequest
  call_key, tool, summary, risk, resource, expires_at

OrchestrationResult
  reply, data, conversation_id, provider, degraded,
  approvals, trace_id
```

### Request lifecycle

```text
request
  -> normalize and authorize
  -> classify intent
  -> build plan within budget
  -> select agent/provider
  -> execute steps
  -> tool broker: validate, authorize, approve, audit
  -> update memory/conversation
  -> emit events
  -> return result
```

### Safety rules

- The model proposes; the orchestrator and policy decide.
- Tool calls are schema-validated before authorization.
- Approvals are bound to the exact call key and expire.
- No unbounded recursive agent loops.
- Every plan has a step and time budget.
- Failures degrade to a structured explanation, not a silent hang.
- The offline provider remains a valid fallback.

## 6. Tool and MCP Ecosystem

Unify built-in tools, device tools, and MCP tools under one broker.

### Tool sources

- `builtin:*` for filesystem, browser, commands, mail, memory, notifications.
- `device:*` for desktop agent capabilities.
- `mcp:<server>:<tool>` for MCP servers.

### MCP client manager

Responsibilities:

- Register stdio and HTTP/SSE MCP servers.
- Discover tools, resources, and prompts.
- Namespace and validate schemas.
- Apply per-server trust and permission policy.
- Enforce timeouts, result-size limits, and cancellation.
- Mark MCP output untrusted.
- Audit every invocation.
- Keep server config in SQLite and secrets in the keyring.

### MCP server facade

Optional later: expose ONI's own safe tools as an MCP server for external clients. Do not expose desktop control or secrets by default.

### Permission model

Each MCP server has:

- trust level,
- allowed tool patterns,
- allowed resources,
- risk ceiling,
- approval policy,
- network/filesystem policy.

Unknown or unclassified tools are denied by default.

## 7. Flutter Application Architecture

Use one shared Flutter core and two shells: desktop and mobile.

```text
packages/oni_core/
  api/            typed HTTP client, error mapping
  realtime/       WebSocket/SSE events
  auth/           session, pairing, secure token storage
  models/         domain DTOs
  repositories/   goals, tasks, chat, activity, devices, settings
  state/          Riverpod providers/notifiers
  platform/       interfaces for windows, tray, notifications, voice

packages/oni_ui/
  theme/
  components/
  layouts/

apps/desktop/
  windows runner
  desktop shell: navigation rail, tray, single instance, auto-start

apps/mobile/
  mobile shell: bottom navigation, pairing, voice
```

### Feature modules

```text
features/
  onboarding/
  chat/
  goals/
  tasks/
  activity/
  approvals/
  devices/
  providers/
  monitoring/
  notifications/
  settings/
```

Each feature owns its presentation, state, and repository usage. Widgets do not call HTTP directly.

### Desktop-first requirements

- Windows runner and installer.
- Single-instance behavior.
- System tray and background service status.
- Local backend health and reconnect UX.
- Approvals and emergency stop always reachable.
- Window size/position persistence.
- Clear offline/degraded states.
- No webview dependency for the main UI.

### Security

- Tokens stored in platform secure storage.
- No control tokens in URLs, logs, or screenshots.
- Pairing uses one-time codes and device scopes.
- Local-only default; remote access requires explicit configuration.
- Sensitive content never goes to cloud unless policy allows it.

## 8. Persistence and Migration

- Keep SQLite for the first migration slice.
- Add a schema-version table and a migration runner with idempotent steps.
- Preserve existing document collections and IDs.
- Never drop user data during upgrade.
- Back up before migration and provide restore.
- Add repository interfaces so a later PostgreSQL adapter is possible.
- Encrypt sensitive artifacts with a key from the OS keyring.
- Remove the committed key from source and rotate affected data.

## 9. Desktop Agent and Device Boundary

- Keep the desktop agent as a separate process.
- Use a versioned command/event envelope with correlation IDs and idempotency keys.
- Pairing tokens are scoped to device and capabilities.
- The hub tracks capabilities, health, and last-seen state.
- Device tools execute through the same tool broker and audit path.
- Emergency stop is independent of the model and must remain reachable.
- TLS/WSS is required for non-loopback connections.

## 10. Packaging and Branding

### Windows package

The target package contains:

- Flutter desktop frontend,
- packaged Python backend,
- desktop agent,
- tray/launcher lifecycle,
- installer with per-user install,
- icon and branding assets.

The current PyInstaller/Inno Setup pipeline remains the rollback baseline until the Flutter package is verified.

### Branding

- Preserve the original colorful sphere renders.
- Create a high-resolution ONI-lettered master from the sphere assets.
- Generate `.ico` and platform icon sizes.
- Use the same mark in installer, executable, tray, splash, and app shell.
- Do not substitute a generic icon.

### Release integrity

- Record hashes for every artifact.
- Sign when a certificate is available; otherwise record `NotSigned`.
- Keep protected prior artifacts for rollback.
- Separate test homes, databases, tokens, and logs from release payloads.

## 11. Testing Strategy

Test layers:

1. Pure domain unit tests.
2. Repository and migration tests.
3. Provider contract tests with fake servers.
4. Orchestrator tests with fake agents/tools/providers.
5. MCP adapter tests with fake stdio and HTTP servers.
6. API contract tests.
7. Flutter widget and repository tests.
8. Windows desktop integration tests.
9. Installer lifecycle and upgrade tests.
10. Security tests: authz, approvals, secret redaction, key handling.

Every phase must leave the suite green or explicitly document a frozen failing test. The current frozen Chat/Goals launcher test must not block Flutter work; it should be retired with the old UI.

## 12. Phase Plan

| Phase | Outcome |
|---|---|
| 0 | Forensic inventory and canonical-source report |
| 1 | This architecture and migration design |
| 2 | Clean staging repo, secret removal, ignore/archive policy |
| 3 | Flutter dependency repair and Windows-first app shell |
| 4 | Provider registry and model routing |
| 5 | Orchestrator, agents, and tool broker |
| 6 | MCP client manager and unified tool ecosystem |
| 7 | Backend modularization and migrations |
| 8 | Branding, packaging, installer |
| 9 | Full test matrix and Windows verification |
| 10 | Release build, reports, GitHub-ready handoff |

## 13. Immediate Phase 2 Requirements

1. Create a clean staging tree from the release source, excluding generated/build/test-home data.
2. Preserve the historical git tree and protected artifacts.
3. Remove `artifacts/.key` from the index and history; rotate it.
4. Add ignore rules for tokens, keys, databases, vault data, logs, test homes, and build outputs.
5. Add `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, and reproducible dependency constraints.
6. Keep the current release build as the rollback baseline until the Flutter build passes.
