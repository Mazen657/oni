import pytest

from oni.orchestrator import Orchestrator, OrchestrationRequest


class FakeAgent:
    def chat(self, text, conversation_id=None, sensitive=False):
        return {"reply": f"chat:{text}", "conversation_id": conversation_id or "c1", "sensitive": sensitive}

    def chat_stream(self, text, conversation_id=None, sensitive=False):
        yield {"type": "chunk", "text": text}
        yield {"type": "done", "reply": text, "conversation_id": conversation_id or "c1"}


class FakeGoals:
    def submit(self, text, priority=3, constraints=None, device_id=None, sensitive=False):
        return {"id": "g1", "text": text, "priority": priority, "device_id": device_id, "sensitive": sensitive}


class FakeLoop:
    def run(self, objective, ctx, **kwargs):
        return {"status": "done", "summary": objective, "ctx": ctx, "kwargs": kwargs}


class FakeAgents:
    def delegate(self, role, task, ctx, **kwargs):
        return {"status": "done", "role": role, "summary": task, "ctx": ctx}


class FakeProvider:
    def __init__(self, name):
        self.name = name

    def metadata(self):
        return {"name": self.name, "local": self.name == "local"}


class FakeRouter:
    def __init__(self):
        self.local = [FakeProvider("local")]
        self.cloud = [FakeProvider("cloud")]
        self.offline = FakeProvider("offline")


class FakeTools:
    def specs(self):
        return [{"name": "fs.read"}, {"name": "human.ask"}]


def make_orchestrator():
    return Orchestrator(
        agent=FakeAgent(),
        goals=FakeGoals(),
        agents=FakeAgents(),
        loop=FakeLoop(),
        router=FakeRouter(),
        tools=FakeTools(),
    )


def test_chat_and_stream_delegate_to_agent():
    o = make_orchestrator()
    assert o.chat("hello", "c1", True)["reply"] == "chat:hello"
    assert "".join(e.get("text", "") for e in o.chat_stream("hi")) == "hi"


def test_handle_dispatches_each_mode():
    o = make_orchestrator()
    assert o.handle(OrchestrationRequest("hi", mode="chat"))["reply"] == "chat:hi"
    goal = o.handle(OrchestrationRequest("plan", mode="goal", objective="ship", priority=5, device_id="d1"))
    assert goal["id"] == "g1" and goal["text"] == "ship" and goal["priority"] == 5
    ex = o.handle(OrchestrationRequest("do it", mode="execute", max_iters=3))
    assert ex["kwargs"]["max_iters"] == 3 and ex["ctx"]["sensitive"] is False
    de = o.handle(OrchestrationRequest("research", mode="delegate", role="researcher"))
    assert de["role"] == "researcher"
    assert o.handle(OrchestrationRequest("hi", mode="auto"))["reply"] == "chat:hi"


def test_delegate_requires_role_and_unknown_mode_fails():
    o = make_orchestrator()
    with pytest.raises(ValueError, match="requires a role"):
        o.handle(OrchestrationRequest("x", mode="delegate"))
    with pytest.raises(ValueError, match="unknown orchestration mode"):
        o.handle(OrchestrationRequest("x", mode="nope"))


def test_describe_exposes_providers_tools_and_roles():
    d = make_orchestrator().describe()
    assert [p["name"] for p in d["providers"]] == ["local", "cloud", "offline"]
    assert [t["name"] for t in d["tools"]] == ["fs.read", "human.ask"]
    assert "researcher" in d["agent_roles"]
    assert "delegate" in d["modes"]
