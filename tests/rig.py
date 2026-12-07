"""Shared test rig for the agentic layer. Only the LLM is scripted (deterministic); tools, authorization, persistence,
planner/executor, scheduler hooks, browser, device dispatcher and command runner are the real implementations."""
import json, threading, time
from oni.db import Database, Audit, Repo
from oni.tasks import TaskService
from oni.planning import Planner
from oni.memory import MemoryService
from oni.authz import AuthorizationService, Policy
from oni.llm import ModelRouter, Provider, ProviderError
from oni.tools import ToolRegistry
from oni.toolset import build_tools, Services
from oni.agentloop import AgentLoop
from oni.agents import AgentHub
from oni.goals import GoalEngine
from oni.events import EventBus
from oni.devices import DeviceService
from oni.aimon import AiSessionTracker

def J(**kw): return json.dumps(kw)
PLAN1 = J(steps=[{"id": "s1", "title": "Do it", "objective": "do the thing", "depends_on": [], "success_criteria": ""}])

class Scripted(Provider):
    name = "scripted"; local = True
    def __init__(self, responder): self.responder, self.calls = responder, []
    def chat(self, messages, system="", timeout=30):
        self.calls.append((list(messages), system)); r = self.responder(messages, system, len(self.calls))
        if isinstance(r, Exception): raise r
        return r
    def generate(self, prompt, system="", timeout=30): return self.chat([{"role": "user", "content": prompt}], system, timeout)

def n_results(messages): return sum(1 for m in messages if m["role"] == "user" and m["content"].startswith("TOOL_RESULT"))
def last_result(messages):
    for m in reversed(messages):
        if m["content"].startswith("TOOL_RESULT"): return m["content"]
    return ""
def is_exec(system): return "execution engine" in system
def is_plan(system): return "ONI's planner" in system
def is_verify(system): return "strict verifier" in system

class FakeHub:
    def __init__(self, handler=None): self.handler = handler or (lambda a, p: {"ok": True, "data": "ok"}); self.calls = []
    def is_online(self, d): return True
    def execute(self, d, a, p, t=30): self.calls.append((a, p)); return self.handler(a, p)
    def publish(self, e): pass
    def stop(self, d): pass

class Rig:
    def __init__(self, tmp, responder, hub=None, policy=None, providers=None, events=None):
        self.db = Database(); self.audit = Audit(self.db); self.tmp = tmp; (tmp / "ws").mkdir(exist_ok=True)
        self.policy = policy or Policy(allowed_roots=[str(tmp / "ws")], device_roots=[str(tmp)], allowed_domains=["127.0.0.1"], allowed_apps=[], allow_b_auto=True)
        self.authz = AuthorizationService(self.db, self.audit, self.policy); self.reg = ToolRegistry(self.authz, self.audit)
        self.provider = Scripted(responder); self.router = ModelRouter(providers if providers is not None else [self.provider])
        self.tasks = TaskService(self.db, self.audit); self.planner = Planner(self.tasks); self.memory = MemoryService(self.db, self.audit)
        self.hub = hub or FakeHub(); self.devices = DeviceService(self.db, self.audit)
        self.devices.devices.put({"id": "dev1", "kind": "desktop", "name": "pc", "revoked": False, "online": True})
        self.events = events if events is not None else []
        self.bus = EventBus(self.db, self.tasks, self.planner); orig = self.bus.emit
        self.bus.emit = lambda n, p=None: (self.events.append((n, p or {})), orig(n, p))[1]
        self.agents = AgentHub(self.db, self.router, self.audit)
        self.tracker = AiSessionTracker(self.db, on_event=lambda n, p: self.bus.emit(n, p), stall_minutes=10)
        self.S = Services(tasks=self.tasks, planner=self.planner, memory=self.memory, router=self.router, authz=self.authz, hub=self.hub, devices=self.devices,
                          bus=self.bus, mail=None, agents=self.agents, tracker=self.tracker, aimon_rules=lambda: None, workspace=str(tmp / "ws"))
        build_tools(self.reg, self.S); self.loop = AgentLoop(self.router, self.reg); self.agents.loop = self.loop
        self.eng = GoalEngine(self.db, self.router, self.loop, self.reg, self.authz, self.audit, notify=self.bus.notify, emit=self.bus.emit)
    def engine2(self): return GoalEngine(self.db, self.router, self.loop, self.reg, self.authz, self.audit, notify=self.bus.notify, emit=self.bus.emit)
    def wait(self, gid, statuses, timeout=20, eng=None):
        eng = eng or self.eng; end = time.time() + timeout
        while time.time() < end:
            g = eng.get(gid)
            if g["status"] in statuses and gid not in eng.running: return g
            time.sleep(0.03)
        raise AssertionError(f"goal stuck in {eng.get(gid)['status']} (wanted {statuses}); log={eng.get(gid)['log'][-4:]}")
