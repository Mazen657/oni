import json, os, sqlite3, pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from oni.app import create_app
from oni.db import Database, Audit
from oni.persistence import LATEST_VERSION
from oni.tasks import TaskService, TaskError
from oni.planning import Planner
from oni.memory import MemoryService
from oni.authz import AuthorizationService, Policy
from oni.llm import ModelRouter, Provider, ProviderError
from oni.agent import Agent, parse_deadline
from oni.skills import def_hash, SkillService, SkillError, validate_definition
from oni.events import EventBus

NOW = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)

@pytest.fixture
def env(tmp_path):
    db = Database(); a = Audit(db)
    ts = TaskService(db, a); pl = Planner(ts); mem = MemoryService(db, a)
    az = AuthorizationService(db, a, Policy(allowed_roots=[str(tmp_path)]))
    return dict(db=db, a=a, ts=ts, pl=pl, mem=mem, az=az, sk=SkillService(db, a, az), ws=tmp_path)

# ---- tasks & planning ----
def test_dependency_cycle_rejected(env):
    ts = env["ts"]; a = ts.create_task("a"); b = ts.create_task("b")
    ts.add_dependency(a["id"], b["id"])
    with pytest.raises(TaskError): ts.add_dependency(b["id"], a["id"])
    with pytest.raises(TaskError): ts.add_dependency(a["id"], a["id"])

def test_cannot_complete_with_unmet_dependency(env):
    ts = env["ts"]; a = ts.create_task("a", status="ready"); b = ts.create_task("b", status="ready")
    ts.add_dependency(a["id"], b["id"])
    with pytest.raises(TaskError): ts.complete(a["id"])
    ts.complete(b["id"]); ts.complete(a["id"])

def test_terminal_status_is_final(env):
    t = env["ts"].create_task("a", status="ready"); env["ts"].complete(t["id"])
    with pytest.raises(TaskError): env["ts"].set_status(t["id"], "ready")

def test_planner_hard_constraints_and_ranking(env):
    ts, pl = env["ts"], env["pl"]
    base = ts.create_task("base", priority=2, status="ready")
    blocked = ts.create_task("needs base", priority=5, status="ready"); ts.add_dependency(blocked["id"], base["id"])
    urgent = ts.create_task("urgent", priority=3, deadline=(NOW + timedelta(hours=5)).isoformat(), status="ready")
    deferred = ts.create_task("later", priority=5, status="deferred")
    future = ts.create_task("future", priority=5, status="ready", start_date=(NOW + timedelta(days=3)).isoformat())
    r = pl.recommend(ref=NOW)
    assert r["task"]["id"] == urgent["id"] and "deadline" in r["explanation"]
    ranked, post = pl.rank(ref=NOW)
    ids = [x["task"]["id"] for x in ranked]
    assert blocked["id"] not in ids and deferred["id"] not in ids and future["id"] not in ids
    assert {p["reason"] for p in post} >= {"unmet dependencies", "status deferred", "start date in the future"}

def test_manual_override_and_overdue_first(env):
    ts, pl = env["ts"], env["pl"]
    late = ts.create_task("late", deadline=(NOW - timedelta(days=1)).isoformat(), status="ready")
    other = ts.create_task("other", priority=5, status="ready")
    assert pl.recommend(ref=NOW)["task"]["id"] == late["id"]
    assert pl.recommend(ref=NOW, overrides=[other["id"]])["task"]["id"] == other["id"]

def test_daily_plan_respects_capacity(env):
    ts = env["ts"]
    for i in range(5): ts.create_task(f"t{i}", estimated_duration=100, status="ready")
    p = env["pl"].daily_plan(available_minutes=250, ref=NOW)
    assert p["minutes_planned"] <= 250 and len(p["plan"]) == 2

# ---- memory ----
def test_inference_never_silently_confirmed(env):
    m = env["mem"].add("profile", "probably likes tea", source="inference", confidence="confirmed")
    assert m["confidence"] == "inferred"
    assert env["mem"].confirm(m["id"])["confidence"] == "confirmed"

def test_memory_conflict_search_delete_and_sensitive(env):
    mem = env["mem"]; mem.add("profile", "wake time 6am", key="wake"); b = mem.add("profile", "wake time 8am", key="wake")
    assert b["conflicts"]
    mem.add("profile", "bank pin hint", sensitivity="high")
    assert not mem.search("bank pin") and mem.search("wake")
    assert mem.delete(b["id"]) and not mem.repo.get(b["id"])

# ---- authz ----
def test_authz_risk_matrix(env):
    az, ws = env["az"], env["ws"]
    assert az.check("file.exists", ws / "x").allowed
    d = az.check("file.move", ws / "x"); assert d.needs_approval and not d.allowed       # B without policy
    assert not az.check("payment").allowed                                                # D never
    assert not az.check("totally.unknown").allowed                                        # unknown => critical
    assert not az.check("file.write", "/etc/passwd").allowed                              # scope
    az.policy.allow_b_auto = True; assert az.check("file.write", ws / "x").allowed
    az.pause(); assert not az.check("file.exists", ws / "x").allowed

def test_approval_bound_to_action_and_resource(env):
    az, ws = env["az"], env["ws"]
    d = az.check("file.delete", ws / "x"); assert d.needs_approval
    assert not az.check("file.delete", ws / "x", approval_id=d.approval_id).allowed      # still pending
    az.resolve(d.approval_id, True)
    assert az.check("file.delete", ws / "x", approval_id=d.approval_id).allowed
    assert not az.check("file.delete", ws / "other", approval_id=d.approval_id).allowed  # different resource

def test_audit_is_append_only(env):
    env["a"].log("x", "e")
    with pytest.raises(sqlite3.DatabaseError): env["db"].conn.execute("DELETE FROM audit")
    with pytest.raises(sqlite3.DatabaseError): env["db"].conn.execute("UPDATE audit SET actor='y'")

def test_database_v1_upgrade_preserves_rows_and_rejects_newer(tmp_path):
    path = str(tmp_path / "v1.db"); c = sqlite3.connect(path)
    c.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    c.execute("INSERT INTO tasks VALUES('t1', ?)", (json.dumps({"id": "t1", "title": "old task"}),)); c.commit(); c.close()
    db = Database(path)
    row = db.conn.execute("SELECT data FROM tasks WHERE id='t1'").fetchone()
    assert json.loads(row["data"])["title"] == "old task"
    assert db.conn.execute("SELECT v FROM schema_info WHERE k='version'").fetchone()["v"] == str(LATEST_VERSION)
    db.conn.close()
    c = sqlite3.connect(path); c.execute("UPDATE schema_info SET v='99' WHERE k='version'"); c.commit(); c.close()
    with pytest.raises(RuntimeError, match="newer"): Database(path)

# ---- llm ----
class Boom(Provider):
    name = "boom"; local = False
    def generate(self, *a, **k): raise ProviderError("down")
class Ok(Provider):
    name = "ok"; local = True
    def generate(self, p, s="", timeout=30): return "hi"
class Cloud(Ok):
    name = "cloud"; local = False

def test_router_policies():
    r = ModelRouter([Boom()], [Cloud()], cloud_enabled=False)
    assert r.generate("x")["provider"] == "offline"                      # cloud not enabled, local down -> offline
    r = ModelRouter([Ok()], [Cloud()], cloud_enabled=True)
    assert r.generate("x", sensitive=True)["provider"] == "ok"           # sensitive stays local
    assert r.generate("x", complex=True)["provider"] == "cloud"
    r = ModelRouter([Boom()], [Cloud()], cloud_enabled=True)
    o = r.generate("x"); assert o["provider"] == "cloud" and o["errors"]
    assert r.generate("x")["errors"] == []          # circuit breaker: the failed provider is skipped during its cooldown

def test_structured_output_validated():
    class J(Ok):
        def generate(self, p, s="", timeout=30): return 'junk {"a":1} tail'
    assert J().generate_structured("x", ["a"]) == {"a": 1}
    with pytest.raises(ProviderError): J().generate_structured("x", ["b"])

# ---- agent ----
def test_nl_task_creation_and_intents(env):
    ts = env["ts"]; ts.create_project("Movo")
    ag = Agent(ts, env["pl"], env["mem"], ModelRouter([Ok()]), env["db"])
    r = ag.chat("I need to finish the Movo upload module before Thursday.")
    t = ts.tasks.get(r["data"]["task_id"])
    assert t["title"] == "finish the Movo upload module" and t["deadline"] and t["project_id"]
    assert ag.chat("what should I work on?")["intent"] == "recommend"
    c = ag.chat("hello"); assert c["reply"] == "hi"
    assert ag.chat("again", c["conversation_id"])["conversation_id"] == c["conversation_id"]

def test_deadline_parsing_ar_en():
    ref = datetime(2026, 12, 1, tzinfo=timezone.utc)  # Tuesday
    assert parse_deadline("by Thursday", ref)[:10] == "2026-12-03"
    assert parse_deadline("لازم اخلص بكرة", ref)[:10] == "2026-12-02"
    assert parse_deadline("nothing here", ref) is None

# ---- skills ----
def mk(env, name="mv"):
    ws = env["ws"]
    (ws / "in.txt").write_text("report")
    d = {"steps": [
        {"id": "m", "action": "file.move", "params": {"src": str(ws / "in.txt"), "dst": str(ws / "out.txt")},
         "verify": {"type": "file_exists", "path": str(ws / "out.txt")}}]}
    return env["sk"].create(name, d, permissions=["file.move"])

def publish(sk, s):
    for st in ["analyzed", "reviewed", "tested", "approved", "published"]:
        if st == "tested":   # record a passed controlled test of the *current* definition (white-box shortcut)
            sk.execs.put(dict(skill_id=s["id"], dry_test=True, status="completed", definition_hash=def_hash(sk.skills.get(s["id"])["definition"]), steps=[]))
        s = sk.advance(s["id"], st)
    return s

def test_cannot_mark_tested_without_passing_test(env):
    s = mk(env); sk = env["sk"]
    sk.advance(s["id"], "analyzed"); sk.advance(s["id"], "reviewed")
    with pytest.raises(SkillError): sk.advance(s["id"], "tested")

def test_skill_validation():
    with pytest.raises(SkillError): validate_definition({"steps": [{"id": "a", "action": "file.write", "params": {}}]})  # no verify
    with pytest.raises(SkillError): validate_definition({"steps": [{"id": "a", "action": "rm -rf"}]})
    with pytest.raises(SkillError): validate_definition({"steps": [{"id": "a", "action": "var.set"}] * 101})

def test_lifecycle_cannot_skip_and_unpublished_cannot_run(env):
    s = mk(env)
    with pytest.raises(SkillError): env["sk"].advance(s["id"], "published")
    with pytest.raises(SkillError): env["sk"].execute(s["id"])

def test_skill_needs_approval_then_runs_verified(env):
    sk, s = env["sk"], publish(env["sk"], mk(env))
    ex = sk.execute(s["id"])
    assert ex["status"] == "failed" and ex["steps"][0]["status"] == "denied"
    appr = ex["steps"][0]["approval_id"]; env["az"].resolve(appr, True)
    ex = sk.execute(s["id"], approvals={"m": appr})
    assert ex["status"] == "completed" and ex["verification"] == "verified" and ex["skill_version"] == 1
    assert (env["ws"] / "out.txt").exists()

def test_idempotency_prevents_duplicate_execution(env):
    env["az"].policy.allow_b_auto = True
    sk, s = env["sk"], publish(env["sk"], mk(env))
    e1 = sk.execute(s["id"], idempotency_key="k1"); e2 = sk.execute(s["id"], idempotency_key="k1")
    assert e1["id"] == e2["id"] and len([e for e in sk.execs.all() if not e.get('dry_test')]) == 1

def test_published_version_immutable_and_edit_resets(env):
    sk, s = env["sk"], publish(env["sk"], mk(env))
    before = sk.versions.get(f"{s['id']}:v1")["definition"]
    sk.update_definition(s["id"], {"steps": [{"id": "v", "action": "var.set", "params": {"name": "a", "value": 1}}]})
    assert sk.skills.get(s["id"])["status"] == "draft" and sk.versions.get(f"{s['id']}:v1")["definition"] == before

def test_retry_limit_failure_and_no_overwrite(env):
    env["az"].policy.allow_b_auto = True; ws = env["ws"]
    (ws / "a").write_text("1"); (ws / "b").write_text("2")
    d = {"steps": [{"id": "m", "action": "file.move", "retries": 2, "params": {"src": str(ws / "a"), "dst": str(ws / "b")},
                    "verify": {"type": "file_exists", "path": str(ws / "b")}}]}
    s = publish(env["sk"], env["sk"].create("x", d, permissions=["file.move"]))
    ex = env["sk"].execute(s["id"])
    assert ex["status"] == "failed" and ex["steps"][0]["attempts"] == 3 and (ws / "b").read_text() == "2"

def test_scope_blocks_outside_workspace_and_conditionals(env):
    env["az"].policy.allow_b_auto = True
    d = {"steps": [{"id": "w", "action": "file.write", "params": {"path": "/tmp/evil.txt", "content": "x"},
                    "verify": {"type": "file_exists", "path": "/tmp/evil.txt"}}]}
    s = publish(env["sk"], env["sk"].create("x", d, permissions=["file.write"]))
    assert env["sk"].execute(s["id"])["steps"][0]["status"] == "denied"
    d2 = {"steps": [{"id": "s", "action": "var.set", "params": {"name": "go", "value": "no"}},
                    {"id": "c", "action": "file.write", "when": {"var": "go", "equals": "yes"},
                     "params": {"path": str(env["ws"] / "z"), "content": "x"}, "verify": {"type": "file_exists", "path": str(env["ws"] / "z")}}]}
    ex = env["sk"].execute(env["sk"].create("y", d2)["id"], dry_test=True)
    assert ex["steps"][1]["status"] == "skipped" and not (env["ws"] / "z").exists()

def test_pause_stops_execution(env):
    s = publish(env["sk"], mk(env)); env["az"].pause()
    assert env["sk"].execute(s["id"])["steps"][0]["error"] == "autonomous execution paused"

# ---- events ----
def test_notification_dedup_and_briefing(env):
    ts = env["ts"]; ts.create_task("late", deadline=(NOW - timedelta(days=1)).isoformat(), status="ready")
    bus = EventBus(env["db"], ts, env["pl"])
    assert len(bus.scan(NOW)) == 1 and bus.scan(NOW) == []
    assert len(bus.scan(NOW + timedelta(hours=2))) == 1
    assert bus.daily_briefing(NOW) and bus.daily_briefing(NOW) is None

# ---- API ----
@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(token="t0k-0123456789abcdef", router=ModelRouter([Ok()]), policy=Policy(allowed_roots=[str(tmp_path)])))
H = {"Authorization": "Bearer t0k-0123456789abcdef"}

def test_api_requires_auth_and_has_correlation_id(client):
    assert client.get("/api/v1/tasks").status_code == 401
    r = client.get("/api/v1/tasks", headers={**H, "x-correlation-id": "abc"})
    assert r.status_code == 200 and r.headers["x-correlation-id"] == "abc"

def test_api_flow(client):
    p = client.post("/api/v1/projects", json={"name": "Movo"}, headers=H).json()
    t = client.post("/api/v1/tasks", json={"title": "x", "project_id": p["id"], "priority": 4}, headers=H).json()
    assert client.post("/api/v1/tasks", json={"title": "x", "priority": 9}, headers=H).status_code == 400
    assert client.post(f"/api/v1/tasks/{t['id']}/dependencies", json={"depends_on_id": t["id"]}, headers=H).status_code == 400
    assert client.patch(f"/api/v1/tasks/{t['id']}", json={"status": "ready"}, headers=H).json()["status"] == "ready"
    assert client.get("/api/v1/planning/recommendation", headers=H).json()["task"]["id"] == t["id"]
    assert client.post(f"/api/v1/tasks/{t['id']}/complete", headers=H).json()["status"] == "completed"
    assert client.post("/api/v1/agent/chat", json={"message": "hello"}, headers=H).json()["reply"] == "hi"
    assert client.post("/api/v1/agent/pause", headers=H).json()["paused"] is True
    assert client.get("/api/v1/agent/activity", headers=H).json()

def test_app_refuses_to_start_without_token(monkeypatch):
    monkeypatch.delenv("ONI_API_TOKEN", raising=False)
    with pytest.raises(RuntimeError): create_app()
