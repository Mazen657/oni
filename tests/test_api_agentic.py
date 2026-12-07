"""API-level tests of the agentic layer wired into the real app (real app, scripted LLM only)."""
import json, time, threading, http.server
import pytest
from fastapi.testclient import TestClient
from oni.app import create_app
from oni.authz import Policy
from oni.llm import ModelRouter
from tests.rig import Scripted, J, PLAN1, is_plan, is_verify, n_results, last_result
from tests.test_notify_mail import IMAPServer, IMAPHandler, INBOX, mk

ADMIN = {"Authorization": "Bearer admin-token-0123456789"}

@pytest.fixture
def api(tmp_path):
    state = {"responder": lambda m, s, n: "plain reply"}
    prov = Scripted(lambda m, s, n: state["responder"](m, s, n))
    app = create_app(token="admin-token-0123456789", router=ModelRouter([prov]), artifacts_dir=str(tmp_path / "art"), rate_per_minute=100000, run_scheduler=False,
                     policy=Policy(allowed_roots=[str(tmp_path / "ws")], device_roots=[str(tmp_path)], allow_b_auto=True))
    with TestClient(app) as c: c.state, c.prov, c.app_ = state, prov, app; yield c

def wait(api, gid, st, t=15):
    end = time.time() + t
    while time.time() < end:
        g = api.get(f"/api/v1/goals/{gid}", headers=ADMIN).json()
        if g["status"] in st: return g
        time.sleep(0.05)
    raise AssertionError(api.get(f"/api/v1/goals/{gid}", headers=ADMIN).json()["status"])

def test_healthz_and_diagnostics(api):
    assert api.get("/healthz").json()["ok"] is True
    d = api.get("/api/v1/system/diagnostics", headers=ADMIN).json(); assert d["version"] == "2.0.0" and any(j["id"] == "goals_tick" for j in d["scheduler_jobs"]) and "secret_backend" in d
    assert api.get("/api/v1/system/diagnostics").status_code == 401

def test_host_guard_docs_disabled_and_integration_mutations_require_admin(api):
    assert api.get("/healthz", headers={"Host": "evil.example"}).status_code == 403
    assert api.get("/docs").status_code == 404 and api.get("/openapi.json").status_code == 404
    code = api.post("/api/v1/devices/pairing", json={"kind": "mobile"}, headers=ADMIN).json()["code"]
    tok = api.post("/api/v1/devices/register", json={"code": code, "name": "phone"}).json()["token"]
    mobile = {"Authorization": "Bearer " + tok}
    assert api.get("/api/v1/integrations/providers", headers=mobile).status_code == 200
    assert api.post("/api/v1/integrations/providers", json={"kind": "ollama", "url": "http://127.0.0.1:1"}, headers=mobile).status_code == 403
    assert api.post("/api/v1/notification-rules", json={}, headers=mobile).status_code == 403

def test_goal_lifecycle_via_api_with_approval_and_answer(api):
    def r(m, s, n):
        if is_plan(s): return PLAN1
        if is_verify(s): return J(ok=True)
        if any("USER_ANSWER" in x["content"] for x in m): return J(final={"status": "done", "summary": "used the answer"})
        k = n_results(m)
        if k == 0: return J(tool="fs.write", args={"path": "out.txt", "content": "hello"})
        if k == 1: return J(tool="human.ask", args={"question": "Proceed with publishing?"})
        return J(final={"status": "failed", "summary": "?"})
    api.state["responder"] = r
    g = api.post("/api/v1/goals", json={"text": "Write the file and ask me"}, headers=ADMIN).json(); g = wait(api, g["id"], {"waiting_human"})
    assert g["question"] == "Proceed with publishing?" and any(t["tool"] == "fs.write" for t in g["trace"])
    assert api.post(f"/api/v1/goals/{g['id']}/answer", json={"text": "yes"}, headers=ADMIN).status_code == 200; g = wait(api, g["id"], {"completed"}); assert g["progress"] == 100
    assert api.post(f"/api/v1/goals/{g['id']}/answer", json={"text": "x"}, headers=ADMIN).status_code == 409
    assert [x["id"] for x in api.get("/api/v1/goals", headers=ADMIN).json()] == [g["id"]] and api.post("/api/v1/goals", json={"text": "x"}, headers=ADMIN).status_code == 422
    assert any(t["name"] == "cmd.run" and t["risk"] == "C" for t in api.get("/api/v1/tools", headers=ADMIN).json())
    ev = {e["name"] for e in api.get("/api/v1/events", headers=ADMIN).json()}; assert "goal.completed" in ev
    nc = api.get("/api/v1/notification-center", headers=ADMIN).json(); assert any("Goal completed" == n["title"] for n in nc["notifications"]) and nc["unread"] >= 1
    assert api.post("/api/v1/notification-center/ack-all", headers=ADMIN).json()["acknowledged"] >= 1

def test_chat_conversation_history_and_stream(api):
    api.state["responder"] = lambda m, s, n: "hello back"
    r = api.post("/api/v1/agent/chat", json={"message": "hello"}, headers=ADMIN).json(); cid = r["conversation_id"]
    convs = api.get("/api/v1/agent/conversations", headers=ADMIN).json()
    assert convs[0]["id"] == cid and convs[0]["title"] == "hello" and convs[0]["message_count"] == 2 and convs[0]["updated_at"]
    hist = api.get(f"/api/v1/agent/conversations/{cid}", headers=ADMIN).json(); assert [m["content"] for m in hist["messages"]] == ["hello", "hello back"]
    s = api.post("/api/v1/agent/chat/stream", json={"message": "again", "conversation_id": cid}, headers=ADMIN)
    assert s.status_code == 200 and s.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in s.text.splitlines() if line.startswith("data: ")]
    assert any(e["type"] == "chunk" for e in events) and events[-1]["type"] == "done" and events[-1]["conversation_id"] == cid
    assert len(api.get(f"/api/v1/agent/conversations/{cid}", headers=ADMIN).json()["messages"]) == 4
    assert api.delete(f"/api/v1/agent/conversations/{cid}", headers=ADMIN).json()["deleted"] is True
    assert api.get(f"/api/v1/agent/conversations/{cid}", headers=ADMIN).status_code == 404

def test_goal_approval_through_approvals_endpoint(api, tmp_path):
    dev = api.app_.state.s["devices"].devices.put({"id": "d1", "kind": "desktop", "name": "pc", "revoked": False, "online": True})
    hub = api.app_.state.s["hub"]; calls = []; hub.devices["d1"] = object()
    hub.execute = lambda d, a, p, t=30: (calls.append(a), {"ok": True, "data": {"exit_code": 0, "output": "done"}})[1]
    def r(m, s, n):
        if is_plan(s): return PLAN1
        if is_verify(s): return J(ok=True)
        if n_results(m) == 0: return J(tool="cmd.run", args={"argv": ["unknowntool"], "cwd": str(tmp_path)})
        return J(final={"status": "done", "summary": "ran: " + last_result(m)[-80:]})
    api.state["responder"] = r
    g = api.post("/api/v1/goals", json={"text": "run the tool"}, headers=ADMIN).json(); g = wait(api, g["id"], {"waiting_approval"}); assert not calls
    ap = api.get("/api/v1/approvals?status=pending", headers=ADMIN).json()[0]; assert ap["tool"] == "cmd.run" and "unknowntool" in ap["summary"] and ap["goal_id"] == g["id"]
    api.post(f"/api/v1/approvals/{ap['id']}/approve", headers=ADMIN); g = wait(api, g["id"], {"completed"}); assert calls == ["cmd.run"]

def test_notification_rules_and_settings_api(api):
    r = api.post("/api/v1/notification-rules", json={"name": "r", "event_types": ["custom.*"], "channels": ["inapp"], "title": "Hello {payload.x}", "priority": "high"}, headers=ADMIN).json()
    assert api.post("/api/v1/notification-rules", json={"name": "bad", "event_types": ["a"], "priority": "nope"}, headers=ADMIN).status_code == 400
    assert api.post("/api/v1/notification-rules/test", json={"event": "custom.ping", "payload": {"x": "there"}}, headers=ADMIN).json()["delivered"]
    assert any(n["title"] == "Hello there" for n in api.get("/api/v1/notification-center?priority=high", headers=ADMIN).json()["notifications"])
    s = api.patch("/api/v1/notification-settings", json={"quiet_start": "22:00", "quiet_end": "07:00", "ntfy": {"server": "https://ntfy.sh", "topic": "t", "token": "abc"}}, headers=ADMIN).json()
    assert s["quiet_start"] == "22:00" and s["ntfy"]["token_set"] and "abc" not in json.dumps(api.get("/api/v1/notification-settings", headers=ADMIN).json())
    assert api.delete(f"/api/v1/notification-rules/{r['id']}", headers=ADMIN).json()["deleted"]

def test_provider_integrations_validate_save_and_route(api, tmp_path):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            ok = self.path.startswith("/api/tags") or self.headers.get("x-goog-api-key") == "gk"
            self.send_response(200 if ok else 401); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"models": [{"name": "llama3.2:1b"}, {"name": "qwen2.5:3b"}]} if self.path.startswith("/api/tags") else {"models": [{"name": "models/gemini-x", "supportedGenerationMethods": ["generateContent"]}]}).encode())
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"])); self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "hello from ollama"}, "done": True}).encode())
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); url = f"http://127.0.0.1:{srv.server_port}"
    kinds = api.get("/api/v1/integrations/providers", headers=ADMIN).json()["kinds"]; assert kinds["ollama"]["needs_key"] is False and kinds["anthropic"]["needs_key"] and "claude.ai" in kinds["anthropic"]["requirement"]
    t = api.post("/api/v1/integrations/providers/test", json={"kind": "ollama", "url": url}, headers=ADMIN).json(); assert t["ok"] and t["models"] == ["llama3.2:1b", "qwen2.5:3b"]
    assert not api.post("/api/v1/integrations/providers/test", json={"kind": "ollama", "url": "http://127.0.0.1:1"}, headers=ADMIN).json()["ok"]                       # missing Ollama is an error message, not a crash
    assert not api.post("/api/v1/integrations/providers/test", json={"kind": "anthropic"}, headers=ADMIN).json()["ok"]                                                 # key required
    g = api.post("/api/v1/integrations/providers/test", json={"kind": "gemini", "key": "gk", "url": url + "/v1beta"}, headers=ADMIN).json(); assert g["ok"] and g["models"] == ["gemini-x"]
    assert not api.post("/api/v1/integrations/providers/test", json={"kind": "gemini", "key": "wrong", "url": url + "/v1beta"}, headers=ADMIN).json()["ok"]
    saved = api.post("/api/v1/integrations/providers", json={"kind": "ollama", "url": url, "model": "llama3.2:1b"}, headers=ADMIN).json(); assert saved["items"][0]["kind"] == "ollama"
    api.state["responder"] = lambda *a: (_ for _ in ()).throw(AssertionError("replaced provider must not be used"))
    assert api.post("/api/v1/agent/chat", json={"message": "hi there"}, headers=ADMIN).json()["reply"] == "hello from ollama"            # router now uses the configured Ollama
    api.post("/api/v1/integrations/providers", json={"kind": "gemini", "key": "gk", "model": "gemini-x", "url": url + "/v1beta", "cloud_enabled": True}, headers=ADMIN)
    pub = api.get("/api/v1/integrations/providers", headers=ADMIN).json(); assert [i["key_set"] for i in pub["items"] if i["kind"] == "gemini"] == [True] and "gk" not in json.dumps(pub) and pub["cloud_enabled"]
    assert api.delete("/api/v1/integrations/providers/gemini", headers=ADMIN).json()["items"][0]["kind"] == "ollama"
    srv.shutdown()

def test_mail_api_end_to_end(api):
    s = IMAPServer(("127.0.0.1", 0), IMAPHandler); s.inbox = list(INBOX); s.creds = ("me@example.com", "app-pass"); s.valid_tokens = set(); s.tokens_seen = []; s.fetches = []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        api.patch("/api/v1/integrations/mail/rules", json={"vip_senders": ["boss@corp.com"]}, headers=ADMIN)
        assert api.post("/api/v1/integrations/mail", json={"name": "w", "username": "me@example.com", "password": "app-pass", "host": "127.0.0.1", "port": s.server_address[1], "ssl": False}, headers=ADMIN).status_code == 200
        assert api.post("/api/v1/integrations/mail/w/test", headers=ADMIN).json()["ok"] and api.post("/api/v1/integrations/mail/w/poll", headers=ADMIN).json()["new"] == 5
        imp = api.get("/api/v1/mail?important_only=true", headers=ADMIN).json(); assert imp and imp[0]["from_addr"] == "boss@corp.com"
        nc = api.get("/api/v1/notification-center", headers=ADMIN).json()["notifications"]; assert any(n["title"] == "Important email" and "Please review the plan" in n["body"] for n in nc)    # default rule fired
        api.state["responder"] = lambda *a: "Summary: sign off by Dec 5."; assert "Dec 5" in api.post(f"/api/v1/mail/{imp[0]['id']}/summarize", headers=ADMIN).json()["summary"]
        assert "app-pass" not in json.dumps(api.get("/api/v1/integrations/mail", headers=ADMIN).json())
        o = api.post("/api/v1/integrations/mail/oauth/start", json={"name": "g", "kind": "gmail", "username": "me@gmail.com", "client_id": "cid"}, headers=ADMIN).json(); assert "accounts.google.com" in o["auth_url"]
        assert api.get("/api/v1/oauth/callback?state=bogus&code=x").status_code == 400
    finally: s.shutdown()

def test_aimon_rules_api_and_usage(api):
    assert "limit" in api.get("/api/v1/aimon/rules", headers=ADMIN).json()
    assert api.patch("/api/v1/aimon/rules", json={"limit": ["my custom limit text"]}, headers=ADMIN).json()["limit"] == ["my custom limit text"]
    assert api.patch("/api/v1/aimon/rules", json={"limit": ["("]}, headers=ADMIN).status_code == 400
    api.patch("/api/v1/usage", json={"budgets": {"scripted": 5}}, headers=ADMIN); assert api.get("/api/v1/usage", headers=ADMIN).json()["config"]["budgets"] == {"scripted": 5}
    c = api.post("/api/v1/ai/ask", json={"conversation": "claude-a", "prompt": "hello"}, headers=ADMIN).json(); api.post("/api/v1/ai/ask", json={"conversation": "claude-a", "prompt": "again"}, headers=ADMIN)
    assert len(api.get("/api/v1/ai/conversations/claude-a", headers=ADMIN).json()) == 4 and any(len(m) == 3 for m, _ in api.prov.calls)
