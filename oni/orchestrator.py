"""Master orchestration boundary.

The orchestrator is deliberately thin: it routes a request to the existing
chat runtime, goal engine, tool loop, or role-agent delegation. It does not
execute tools itself, and it does not bypass authorization or approvals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass(frozen=True)
class OrchestrationRequest:
    text: str
    mode: str = "auto"
    conversation_id: str | None = None
    sensitive: bool = False
    objective: str | None = None
    role: str | None = None
    device_id: str | None = None
    priority: int = 3
    constraints: dict[str, Any] = field(default_factory=dict)
    max_iters: int = 12


@dataclass(frozen=True)
class OrchestrationResult:
    status: str
    reply: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    conversation_id: str | None = None
    trace: list[Any] = field(default_factory=list)
    pending: dict[str, Any] | None = None
    error: str | None = None


class Orchestrator:
    def __init__(self, *, agent=None, goals=None, agents=None, loop=None, router=None, tools=None, authz=None, events=None):
        self.agent = agent
        self.goals = goals
        self.agents = agents
        self.loop = loop
        self.router = router
        self.tools = tools
        self.authz = authz
        self.events = events

    def chat(self, text: str, conversation_id: str | None = None, sensitive: bool = False) -> dict[str, Any]:
        if self.agent is None:
            raise RuntimeError("chat runtime is not configured")
        return self.agent.chat(text, conversation_id, sensitive)

    def chat_stream(self, text: str, conversation_id: str | None = None, sensitive: bool = False) -> Iterator[dict[str, Any]]:
        if self.agent is None:
            raise RuntimeError("chat runtime is not configured")
        yield from self.agent.chat_stream(text, conversation_id, sensitive)

    def submit_goal(self, text: str, priority: int = 3, constraints: dict | None = None, device_id: str | None = None, sensitive: bool = False) -> dict[str, Any]:
        if self.goals is None:
            raise RuntimeError("goal engine is not configured")
        return self.goals.submit(text, priority, constraints, device_id, sensitive)

    def execute(self, objective: str, ctx: dict[str, Any] | None = None, **kwargs) -> dict[str, Any]:
        if self.loop is None:
            raise RuntimeError("agent loop is not configured")
        return self.loop.run(objective, ctx or {}, **kwargs)

    def delegate(self, role: str, task: str, ctx: dict[str, Any] | None = None, **kwargs) -> dict[str, Any]:
        if self.agents is None:
            raise RuntimeError("agent hub is not configured")
        return self.agents.delegate(role, task, ctx or {}, **kwargs)

    def describe(self) -> dict[str, Any]:
        providers = []
        if self.router is not None:
            for provider in [*getattr(self.router, "local", []), *getattr(self.router, "cloud", [])]:
                meta = getattr(provider, "metadata", None)
                if callable(meta):
                    providers.append(meta())
            offline = getattr(self.router, "offline", None)
            if offline is not None and callable(getattr(offline, "metadata", None)):
                providers.append(offline.metadata())
        try:
            from .agents import ROLES
            roles = sorted(ROLES)
        except Exception:
            roles = []
        return {
            "providers": providers,
            "tools": self.tools.specs() if self.tools is not None else [],
            "agent_roles": roles,
            "modes": ["auto", "chat", "goal", "execute", "delegate"],
        }

    def handle(self, request: OrchestrationRequest) -> dict[str, Any]:
        mode = request.mode or "auto"
        if mode == "auto":
            mode = "chat"
        if mode == "chat":
            return self.chat(request.text, request.conversation_id, request.sensitive)
        if mode == "goal":
            return self.submit_goal(
                request.objective or request.text,
                request.priority,
                request.constraints,
                request.device_id,
                request.sensitive,
            )
        if mode == "execute":
            return self.execute(
                request.objective or request.text,
                {"device_id": request.device_id, "sensitive": request.sensitive},
                max_iters=request.max_iters,
            )
        if mode == "delegate":
            if not request.role:
                raise ValueError("delegate mode requires a role")
            return self.delegate(
                request.role,
                request.objective or request.text,
                {"device_id": request.device_id, "sensitive": request.sensitive},
            )
        raise ValueError(f"unknown orchestration mode '{mode}'")
