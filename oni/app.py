"""ONI API: /api/v1 REST + /ws/agent, /ws/device, /ws/executions. Admin token + per-device revocable tokens."""
import asyncio, base64, hashlib, os, tempfile, uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, Request, Header, WebSocket, WebSocketDisconnect, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from .db import Database, Audit, Repo, now
from .tasks import TaskService, TaskError
from .planning import Planner
from .memory import MemoryService
from .authz import AuthorizationService, Policy
from .llm import ModelRouter, OllamaProvider, ProviderError, router_from_env
from .agent import Agent
from .skills import SkillService, SkillError
from .events import EventBus
from .devices import DeviceService, DeviceError
from .hub import Hub
from .scheduler import Scheduler
from .monitoring import MonitoringService, MonitoringError
from .analyzer import analyze, resolve, to_skill
from .intelligence import Intelligence
from .security import Vault, RateLimiter, safe_eq
from .backup import create_backup, verify_backup, extract_artifacts, BackupError
from .voice import VoicePipeline, VoiceError, voice_from_env
from . import __version__
from .secrets_store import MemoryStore, default_store
from .wiring import build_agentic, register_jobs
from .orchestrator import Orchestrator
from .mcp import McpManager, McpServerConfig
from . import providers_cfg
from .api.chat import build_chat_router
from .api.mcp import build_mcp_router
from .api_agentic import install as install_agentic

class ProjectIn(BaseModel): name: str; description: str = ""; priority: int = 3; deadline: Optional[str] = None
class TaskIn(BaseModel):
    title: str; project_id: Optional[str] = None; description: str = ""; priority: int = 3; deadline: Optional[str] = None
    estimated_duration: Optional[int] = None; recurrence: Optional[str] = None
class DepIn(BaseModel): depends_on_id: str
class MemIn(BaseModel): category: str; content: str; key: Optional[str] = None
class SkillIn(BaseModel): name: str; definition: dict; description: str = ""; permissions: list = []
class ExecIn(BaseModel):
    skill_id: Optional[str] = None; inputs: dict = {}; idempotency_key: Optional[str] = None; approvals: dict = {}
    device_id: Optional[str] = None; version: Optional[int] = None
class PairIn(BaseModel): kind: str = "desktop"
class RegisterIn(BaseModel): code: str; name: str; platform: str = ""
class TeachIn(BaseModel): device_id: str; name: str = ""; objective: str = ""
class AnalyzeIn(BaseModel): session_ids: list[str]; name: str = ""; objective: Optional[str] = None
class ScheduleIn(BaseModel): device_id: Optional[str] = None; every_seconds: Optional[int] = None; daily_at: Optional[str] = None; inputs: dict = {}
class VoiceConfirmIn(BaseModel): approval_id: str; spoken: str

def create_app(db_path=":memory:", token=None, router=None, policy=None, artifacts_dir=None, stt=None, tts=None,
               rate_per_minute=240, run_scheduler=True, clock=None) -> FastAPI:
    admin_token = token or os.environ.get("ONI_API_TOKEN")
    if not admin_token or len(admin_token) < 16: raise RuntimeError("Set ONI_API_TOKEN to a random value of at least 16 characters (python -m oni.cli token).")
    db = Database(db_path); audit = Audit(db); settings = Repo(db, "settings")
    artifacts_dir = artifacts_dir or os.environ.get("ONI_ARTIFACTS", "artifacts"); os.makedirs(artifacts_dir, exist_ok=True)
    use_keyring = db_path != ":memory:"
    vault = Vault(key_file=os.path.join(artifacts_dir, ".key") if use_keyring else None, use_keyring=use_keyring)
    hub = Hub()
    tasks = TaskService(db, audit); planner = Planner(tasks); memory = MemoryService(db, audit)
    pol = policy or Policy(allowed_roots=[os.environ.get("ONI_WORKSPACE", "./workspace")])
    stored = settings.get("policy") or {}
    for k in ("allowed_roots", "device_roots", "allowed_apps", "allowed_domains", "allow_b_auto"):
        if k in stored: setattr(pol, k, stored[k])
    authz = AuthorizationService(db, audit, pol)
    router = router or router_from_env()
    agent = Agent(tasks, planner, memory, router, db)
    skills = SkillService(db, audit, authz, bridge=hub, on_event=lambda e: (hub.publish(e), on_exec_event(e)))
    bus = EventBus(db, tasks, planner, sink=hub.publish)
    devices = DeviceService(db, audit); monitoring = MonitoringService(db, audit, vault, os.path.join(artifacts_dir, "recordings"), clock=clock)
    intel = Intelligence(db, tasks, planner); workflows = Repo(db, "workflows")
    sched = Scheduler(db, clock=clock)
    voice_error = None
    if not (stt and tts):
        try:
            env_stt, env_tts = voice_from_env()
            if env_stt and env_tts: stt, tts = env_stt, env_tts
        except Exception as e: voice_error = str(e)
    voice = VoicePipeline(stt, tts, agent, authz) if stt and tts else None
    limiter = RateLimiter(rate_per_minute); idem = Repo(db, "idem")
    secrets_store = MemoryStore() if db_path == ":memory:" else default_store(os.path.dirname(os.path.abspath(db_path)))
    W = build_agentic(db, audit, authz, router, tasks, planner, memory, hub, devices, bus, settings, secrets_store, pol.allowed_roots[0] if pol.allowed_roots else "./workspace", clock, hub.publish)
    register_jobs(sched, W, hub, devices, settings, db_path); providers_cfg.apply(router, settings, secrets_store)

    def on_exec_event(e):
        if e.get("type") == "execution" and e.get("status") in ("failed", "interrupted"):
            ex = skills.execs.get(e["id"])
            if ex and ex.get("requested_by") != "user":
                bus.notify(f"execfail:{e['id']}", "Skill execution failed", ex.get("error_summary") or "see activity", "high"); bus.emit("SKILL_EXECUTION_FAILED", {"id": e["id"]})
    agent.skills = skills

    def run_skill_from_chat(sk):
        online = [d for d in devices.devices.all() if d["id"] in hub.devices and d["kind"] == "desktop"]
        if not online: return f"I found the skill '{sk['name']}', but no desktop is connected."
        try: ex = skills.enqueue(sk["id"], requested_by="agent", device_id=online[0]["id"])
        except SkillError as e: return f"I can't run '{sk['name']}': {e}"
        return f"Started '{sk['name']}' on {online[0]['name']}. I'll report the verified result."
    agent.runner = run_skill_from_chat
    orchestrator = Orchestrator(agent=agent, goals=W.goals, agents=W.agents, loop=W.loop, router=router, tools=W.reg, authz=authz, events=bus)
    mcp = McpManager()
    mcp_store = Repo(db, "mcp_servers")

    # ---- scheduled jobs
    gen = settings.get("general") or {"id": "general", "briefing_time": "08:00", "tz_offset_minutes": 0}
    sched.register("scan", lambda p: bus.scan())
    sched.register("briefing", lambda p: bus.daily_briefing())
    def housekeeping(p):
        monitoring.purge_expired(); memory.purge_expired(); n = monitoring.enforce_limits()
        for s in monitoring.rec.all():
            if s["status"] == "limit_reached" and s["device_id"] in hub.devices:
                try: hub.send_device(s["device_id"], {"type": "recording", "op": "stop", "session_id": s["id"]})
                except Exception: pass
    sched.register("housekeeping", housekeeping)
    def devcheck(p):
        for d in devices.devices.all():
            if d["online"] and d["id"] not in hub.devices:
                devices.touch(d["id"], False); bus.emit("DESKTOP_DISCONNECTED", {"id": d["id"]})
    sched.register("devcheck", devcheck)
    def patterns(p):
        for pt in monitoring.detect_patterns():
            bus.notify("pattern:" + ">".join(pt["sequence"]), "Repeated workflow detected",
                       f"You repeated {' → '.join(pt['sequence'])} {pt['count']} times. Want me to learn it in Teach Mode? (Nothing will be recorded without your approval.)", "low", None)
            bus.emit("WORKFLOW_PATTERN_DETECTED", pt)
    sched.register("patterns", patterns)
    def run_skill_job(p):
        ex = skills.enqueue(p["skill_id"], p.get("inputs"), f"{p['skill_id']}:{now()[:16]}", "scheduler", device_id=p.get("device_id"))
    sched.register("run_skill", run_skill_job)
    def setup_jobs():
        sched.ensure_interval("scan", "scan", 300); sched.ensure_daily("briefing", "briefing", gen["briefing_time"], gen["tz_offset_minutes"])
        sched.ensure_interval("housekeeping", "housekeeping", 30); sched.ensure_interval("devcheck", "devcheck", 20); sched.ensure_interval("patterns", "patterns", 1800)
    setup_jobs()

    @asynccontextmanager
    async def lifespan(app):
        hub.loop = asyncio.get_running_loop()
        skills.recover_interrupted(); monitoring.enforce_limits(); W.goals.recover()
        for d in devices.devices.all():
            if d["online"]: devices.touch(d["id"], False)
        for doc in mcp_store.all():
            name = doc.get("name") or doc.get("id") or "unknown"
            try:
                cfg = McpServerConfig.from_dict(doc)
                if cfg.enabled:
                    mcp.start(cfg)
            except Exception as e:
                mcp.fail(str(name), str(e))
        mcp.register_tools(W.reg)
        if run_scheduler: sched.start()
        yield
        sched.stop(); mcp.close(); skills.pool.shutdown(wait=False, cancel_futures=True)

    dev_mode = os.environ.get("ONI_DEV", "").lower() in ("1", "true", "yes")
    app = FastAPI(title="ONI", version=__version__, docs_url="/docs" if dev_mode else None, redoc_url=None,
                  openapi_url="/openapi.json" if dev_mode else None, lifespan=lifespan)
    app.state.s = dict(db=db, tasks=tasks, planner=planner, memory=memory, authz=authz, agent=agent, skills=skills, bus=bus, audit=audit,
                       devices=devices, hub=hub, monitoring=monitoring, sched=sched, intel=intel, vault=vault, router=router,
                       orchestrator=orchestrator, mcp=mcp, mcp_store=mcp_store, voice_error=voice_error)
    allowed_hosts = {h.strip().lower() for h in os.environ.get("ONI_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",") if h.strip()}

    # ---------- auth ----------
    def principal_from(authorization: str):
        if not authorization.startswith("Bearer "): return None
        t = authorization[7:]
        if safe_eq(t, admin_token): return {"kind": "admin"}
        d = devices.authenticate(t)
        return {"kind": d["kind"], "device": d} if d else None
    def need(*kinds):
        def dep(authorization: str = Header(default="")):
            p = principal_from(authorization)
            if not p: raise HTTPException(401, "invalid or expired token")
            if p["kind"] not in kinds: raise HTTPException(403, "not permitted for this credential")
            return p
        return dep
    CLIENT = [Depends(need("admin", "mobile"))]; ADMIN = [Depends(need("admin"))]

    @app.middleware("http")
    async def guards(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0].lower()
        if allowed_hosts and "*" not in allowed_hosts and host not in allowed_hosts:
            return JSONResponse({"error": {"code": "forbidden_host", "message": "unrecognised Host header"}}, 403)
        auth = request.headers.get("authorization", "")
        key = request.client.host if request.client else "anon"
        if not limiter.allow(key): return JSONResponse({"error": {"code": "rate_limited", "message": "too many requests"}}, 429)
        cid = request.headers.get("x-correlation-id", uuid.uuid4().hex)
        rid = request.headers.get("x-request-id")
        mutating = request.method in ("POST", "PATCH", "DELETE", "PUT")
        principal = principal_from(auth) if auth else None
        k = None
        if rid and mutating and principal:
            k = hashlib.sha256((auth + request.url.path + rid).encode()).hexdigest()
            hit = idem.get(k)
            if hit: return Response(hit["body"], hit["status"], media_type="application/json", headers={"x-correlation-id": cid, "x-idempotent-replay": "1"})
        resp = await call_next(request)
        ctype = resp.headers.get("content-type", "")
        if k and resp.status_code < 500 and "application/json" in ctype:
            body = b"".join([c async for c in resp.body_iterator])
            try:
                idem.put({"id": k, "status": resp.status_code, "body": body.decode()})
                resp = Response(body, resp.status_code, dict(resp.headers), resp.media_type)
            except UnicodeDecodeError:
                resp = Response(body, resp.status_code, dict(resp.headers), resp.media_type)
        resp.headers["x-correlation-id"] = cid; return resp

    @app.exception_handler(TaskError)
    @app.exception_handler(SkillError)
    @app.exception_handler(MonitoringError)
    @app.exception_handler(DeviceError)
    @app.exception_handler(BackupError)
    @app.exception_handler(VoiceError)
    @app.exception_handler(ProviderError)
    async def bad(_, e): return JSONResponse({"error": {"code": "bad_request", "message": str(e)}}, 400)

    P = "/api/v1"
    app.include_router(build_chat_router(orchestrator, CLIENT))
    app.include_router(build_mcp_router(mcp, W.reg, mcp_store, CLIENT, ADMIN))
    # ---------- agent ----------
    @app.get(P + "/agent/status", dependencies=CLIENT)
    def status(): return {"status": "ok", "paused": authz.policy.paused, "devices_online": list(hub.devices), "version": __version__}
    @app.get(P + "/agent/conversations", dependencies=CLIENT)
    def conversations(): return agent.conversations()
    @app.get(P + "/agent/conversations/{cid}", dependencies=CLIENT)
    def conversation(cid: str):
        c = agent.conversation(cid)
        if not c: raise HTTPException(404, "not found")
        return c
    @app.delete(P + "/agent/conversations/{cid}", dependencies=CLIENT)
    def delete_conversation(cid: str): return {"deleted": agent.delete_conversation(cid)}
    @app.post(P + "/agent/plan", dependencies=CLIENT)
    def plan(available_minutes: int = 480): return planner.daily_plan(available_minutes=available_minutes)
    @app.post(P + "/agent/execute", dependencies=CLIENT)
    def execute(b: ExecIn):
        if not b.skill_id: raise HTTPException(422, "skill_id required")
        return skills.enqueue(b.skill_id, b.inputs, b.idempotency_key, "user", b.approvals, b.version, False, b.device_id)
    @app.post(P + "/agent/cancel", dependencies=CLIENT)
    def cancel(b: dict): skills.cancel(b["execution_id"]); return {"cancelling": b["execution_id"]}
    @app.post(P + "/agent/stop-all", dependencies=CLIENT)
    def stop_all(): authz.pause(); skills.stop_all(); return {"paused": True, "stopped": True}
    @app.get(P + "/agent/activity", dependencies=CLIENT)
    def activity(limit: int = 50): return audit.list(limit)
    @app.post(P + "/agent/pause", dependencies=CLIENT)
    def pause(): authz.pause(); return {"paused": True}
    @app.post(P + "/agent/resume", dependencies=CLIENT)
    def resume(): authz.resume(); return {"paused": False}
    @app.post(P + "/agent/tasks/{id}/breakdown", dependencies=CLIENT)
    def breakdown(id: str): return agent.suggest_breakdown(id)
    @app.get(P + "/executions", dependencies=CLIENT)
    def executions(): return sorted(skills.execs.all(), key=lambda e: e.get("started_at") or "", reverse=True)[:100]
    @app.get(P + "/executions/{id}", dependencies=CLIENT)
    def execution(id: str):
        e = skills.execs.get(id)
        if not e: raise HTTPException(404, "not found")
        return e

    # ---------- projects / tasks ----------
    @app.get(P + "/projects", dependencies=CLIENT)
    def lp(): return tasks.projects.all()
    @app.post(P + "/projects", dependencies=CLIENT)
    def cp(b: ProjectIn): return tasks.create_project(**b.model_dump())
    @app.get(P + "/projects/{id}", dependencies=CLIENT)
    def gp(id: str):
        p = tasks.projects.get(id)
        if not p: raise HTTPException(404, "not found")
        return p
    @app.patch(P + "/projects/{id}", dependencies=CLIENT)
    def pp(id: str, b: dict):
        p = tasks.projects.get(id)
        if not p: raise HTTPException(404, "not found")
        for k, v in b.items():
            if k in ("name", "description", "priority", "deadline", "status"): p[k] = v
        p["updated_at"] = now(); return tasks.projects.put(p)
    @app.get(P + "/tasks", dependencies=CLIENT)
    def lt(status: Optional[str] = None, project_id: Optional[str] = None, q: Optional[str] = None):
        r = tasks.tasks.all()
        if status: r = [t for t in r if t["status"] == status]
        if project_id: r = [t for t in r if t["project_id"] == project_id]
        if q: r = [t for t in r if q.lower() in (t["title"] + " " + t["description"]).lower()]
        return r
    @app.post(P + "/tasks", dependencies=CLIENT)
    def ct(b: TaskIn): return tasks.create_task(**b.model_dump())
    @app.get(P + "/tasks/{id}", dependencies=CLIENT)
    def gt(id: str):
        t = tasks.tasks.get(id)
        if not t: raise HTTPException(404, "not found")
        return t
    @app.patch(P + "/tasks/{id}", dependencies=CLIENT)
    def pt(id: str, b: dict): return tasks.update_task(id, **b)
    @app.post(P + "/tasks/{id}/complete", dependencies=CLIENT)
    def comp(id: str, actual_duration: Optional[int] = None): return tasks.complete(id, actual_duration)
    @app.post(P + "/tasks/{id}/defer", dependencies=CLIENT)
    def dfr(id: str): return tasks.defer(id)
    @app.post(P + "/tasks/{id}/dependencies", dependencies=CLIENT)
    def dep(id: str, b: DepIn): return tasks.add_dependency(id, b.depends_on_id)

    # ---------- planning / intelligence ----------
    @app.get(P + "/planning/recommendation", dependencies=CLIENT)
    def rec(): return planner.recommend()
    @app.get(P + "/planning/current", dependencies=CLIENT)
    def current(): return {"recommendation": planner.recommend(), "plan": planner.daily_plan(), "overdue": tasks.overdue(), "blocked": tasks.blocked()}
    @app.post(P + "/planning/daily", dependencies=CLIENT)
    def daily(available_minutes: int = 480): return planner.daily_plan(available_minutes=available_minutes)
    @app.post(P + "/planning/recalculate", dependencies=CLIENT)
    def recalc(): intel.apply_learned_weights(); bus.scan(); return current()
    @app.post(P + "/planning/feedback", dependencies=CLIENT)
    def feedback(b: dict): return intel.record_feedback(b["task_id"], bool(b["accepted"]), b.get("chosen_task_id"))
    @app.get(P + "/intelligence/estimate/{id}", dependencies=CLIENT)
    def estimate(id: str):
        t = tasks.tasks.get(id)
        if not t: raise HTTPException(404, "not found")
        return intel.estimate(t)
    @app.get(P + "/intelligence/summary", dependencies=CLIENT)
    def isum(): return dict(productivity=intel.productivity_hours(), estimation=intel.estimation_error(), acceptance_rate=intel.acceptance_rate())

    # ---------- memory ----------
    @app.get(P + "/memory", dependencies=CLIENT)
    def lm(q: str = ""): return memory.search(q, 20, include_sensitive=True) if q else memory.repo.all()
    @app.post(P + "/memory", dependencies=CLIENT)
    def cm(b: MemIn): return memory.add(b.category, b.content, key=b.key)
    @app.patch(P + "/memory/{id}", dependencies=CLIENT)
    def um(id: str, b: dict): return memory.update(id, b["content"])
    @app.post(P + "/memory/{id}/confirm", dependencies=CLIENT)
    def confm(id: str): return memory.confirm(id)
    @app.delete(P + "/memory/{id}", dependencies=CLIENT)
    def dm(id: str): return {"deleted": memory.delete(id)}

    # ---------- skills ----------
    @app.get(P + "/skills", dependencies=CLIENT)
    def ls(): return skills.skills.all()
    @app.post(P + "/skills", dependencies=CLIENT)
    def cs(b: SkillIn): return skills.create(b.name, b.definition, b.description, b.permissions)
    @app.get(P + "/skills/{id}", dependencies=CLIENT)
    def gs(id: str):
        s = skills.skills.get(id)
        if not s: raise HTTPException(404, "not found")
        return {**s, "versions": sorted([v for v in skills.versions.all() if v["skill_id"] == id], key=lambda v: v["version"])}
    @app.patch(P + "/skills/{id}", dependencies=CLIENT)
    def ps(id: str, b: dict): return skills.update_definition(id, b["definition"])
    @app.post(P + "/skills/{id}/advance/{to}", dependencies=CLIENT)
    def adv(id: str, to: str): return skills.advance(id, to)
    @app.post(P + "/skills/{id}/approve", dependencies=CLIENT)
    def approve_skill(id: str): return skills.advance(id, "approved")
    @app.post(P + "/skills/{id}/test", dependencies=CLIENT)
    def tst(id: str, b: ExecIn): return skills.enqueue(id, b.inputs, None, "user", b.approvals, None, True, b.device_id)
    @app.post(P + "/skills/{id}/execute", dependencies=CLIENT)
    def exe(id: str, b: ExecIn): return skills.enqueue(id, b.inputs, b.idempotency_key, "user", b.approvals, b.version, False, b.device_id)
    @app.post(P + "/skills/{id}/disable", dependencies=CLIENT)
    def dis(id: str): return skills.disable(id)
    @app.post(P + "/skills/{id}/rollback/{version}", dependencies=CLIENT)
    def rb(id: str, version: int): return skills.rollback(id, version)
    @app.get(P + "/skills/{id}/executions", dependencies=CLIENT)
    def sx(id: str): return [e for e in skills.execs.all() if e["skill_id"] == id]
    @app.post(P + "/skills/{id}/schedule", dependencies=CLIENT)
    def schedule(id: str, b: ScheduleIn):
        s = skills.skills.get(id)
        if not s or s["status"] not in ("published", "monitored"): raise SkillError("only published skills can be scheduled")
        jid = f"skill:{id}"; pl = dict(skill_id=id, device_id=b.device_id, inputs=b.inputs)
        if b.daily_at: sched.jobs.delete(jid); return sched.ensure_daily(jid, "run_skill", b.daily_at, gen["tz_offset_minutes"], pl)
        if b.every_seconds and b.every_seconds >= 60: sched.jobs.delete(jid); return sched.ensure_interval(jid, "run_skill", b.every_seconds, pl)
        raise SkillError("provide daily_at or every_seconds >= 60")
    @app.delete(P + "/skills/{id}/schedule", dependencies=CLIENT)
    def unschedule(id: str): return {"removed": sched.remove(f"skill:{id}")}

    # ---------- permissions / approvals ----------
    @app.get(P + "/permissions", dependencies=CLIENT)
    def gperm(): return {**asdict(authz.policy)}
    @app.patch(P + "/permissions", dependencies=ADMIN)
    def pperm(b: dict):
        for k in ("allowed_roots", "device_roots", "allowed_apps", "allowed_domains", "allow_b_auto"):
            if k in b: setattr(authz.policy, k, b[k])
        settings.put({"id": "policy", **{k: getattr(authz.policy, k) for k in ("allowed_roots", "device_roots", "allowed_apps", "allowed_domains", "allow_b_auto")}})
        audit.log("user", "permissions.update", "policy", "policy"); return gperm()
    @app.get(P + "/approvals", dependencies=CLIENT)
    def la(status: Optional[str] = None): return [a for a in authz.approvals.all() if not status or a["status"] == status]
    @app.post(P + "/approvals/{id}/approve", dependencies=CLIENT)
    def ap(id: str):
        a = authz.resolve(id, True); W.goals.on_approval(id, True); return a
    @app.post(P + "/approvals/{id}/reject", dependencies=CLIENT)
    def rj(id: str):
        a = authz.resolve(id, False); W.goals.on_approval(id, False); return a

    # ---------- notifications / settings ----------
    @app.get(P + "/notifications", dependencies=CLIENT)
    def notes(): return sorted(bus.notes.all(), key=lambda n: n["created_at"], reverse=True)[:100]
    @app.post(P + "/notifications/{id}/ack", dependencies=CLIENT)
    def ack(id: str):
        n = bus.notes.get(id)
        if not n: raise HTTPException(404, "not found")
        n.update(status="delivered", delivered_at=now()); return bus.notes.put(n)
    @app.patch(P + "/settings", dependencies=CLIENT)
    def psettings(b: dict):
        for k in ("briefing_time", "tz_offset_minutes"):
            if k in b: gen[k] = b[k]
        settings.put(gen); sched.remove("briefing"); setup_jobs(); return gen

    # ---------- devices ----------
    @app.post(P + "/devices/pairing", dependencies=ADMIN)
    def pairing(b: PairIn): return devices.create_pairing(b.kind)
    @app.post(P + "/devices/register")
    def register(b: RegisterIn): return devices.register(b.code, b.name, b.platform)      # the one-time code is the credential
    @app.get(P + "/devices", dependencies=ADMIN)
    def ldev(): return [{**d, "connected": d["id"] in hub.devices} for d in devices.list()]
    @app.delete(P + "/devices/{id}", dependencies=ADMIN)
    def revoke(id: str):
        d = devices.revoke(id); ws = hub.devices.get(id)
        if ws and hub.loop: asyncio.run_coroutine_threadsafe(ws.close(4403), hub.loop)
        return devices.public(d)
    @app.post(P + "/devices/{id}/rotate", dependencies=ADMIN)
    def rotate(id: str): return devices.rotate(id)
    @app.get(P + "/devices/me")
    def me(p=Depends(need("desktop", "mobile"))): return devices.public(p["device"])

    # ---------- monitoring / teach mode / workflows ----------
    @app.get(P + "/monitoring/status", dependencies=CLIENT)
    def mstatus(): return {"config": monitoring.config(), "active_recordings": [s for s in monitoring.rec.all() if s["status"] == "recording"],
                           "observation_count": len(monitoring.obs.all())}
    @app.patch(P + "/monitoring/config", dependencies=CLIENT)
    def mconfig(b: dict):
        c = monitoring.set_config(**b); monitoring.apply_exclusions_retroactively(); return c
    @app.post(P + "/monitoring/passive/start", dependencies=CLIENT)
    def pstart(): monitoring.start_passive(); _push_monitoring(); return monitoring.config()
    @app.post(P + "/monitoring/passive/stop", dependencies=CLIENT)
    def pstop(): monitoring.stop_passive(); _push_monitoring(); return monitoring.config()
    def _push_monitoring():
        c = monitoring.config()
        for did in list(hub.devices):
            try: hub.send_device(did, {"type": "monitoring", "passive_enabled": c["passive_enabled"], "excluded_apps": c["excluded_apps"], "excluded_domains": c["excluded_domains"]})
            except Exception: pass
    @app.get(P + "/monitoring/patterns", dependencies=CLIENT)
    def mpat(): return monitoring.detect_patterns()
    @app.post(P + "/monitoring/teach/start", dependencies=CLIENT)
    def tstart(b: TeachIn):
        if b.device_id not in hub.devices: raise MonitoringError("device is offline")
        s = monitoring.start_teach(b.device_id, b.name, b.objective)
        try: hub.send_device(b.device_id, {"type": "recording", "op": "start", "session_id": s["id"], "deadline": s["deadline"]})
        except Exception as e:
            monitoring.stop_teach(s["id"], "failed_to_start"); raise MonitoringError(f"could not reach device: {e}")
        return s
    @app.post(P + "/monitoring/teach/stop", dependencies=CLIENT)
    def tstop(b: dict):
        s = monitoring.stop_teach(b["session_id"])
        if s["device_id"] in hub.devices:
            try: hub.send_device(s["device_id"], {"type": "recording", "op": "stop", "session_id": s["id"]})
            except Exception: pass
        return s
    @app.get(P + "/monitoring/sessions", dependencies=CLIENT)
    def msessions(): return monitoring.rec.all()
    @app.get(P + "/monitoring/sessions/{id}", dependencies=CLIENT)
    def msession(id: str):
        s = monitoring.rec.get(id)
        if not s: raise HTTPException(404, "not found")
        return {**s, "events": monitoring.events(id)}
    @app.delete(P + "/monitoring/sessions/{id}", dependencies=CLIENT)
    def mdel(id: str): return {"deleted": monitoring.delete_session(id)}
    @app.post(P + "/workflows/analyze", dependencies=CLIENT)
    def wanalyze(b: AnalyzeIn):
        evs = [monitoring.events(s) for s in b.session_ids]
        sug = None
        if not b.objective:
            try: sug = router.generate("In one short sentence, what workflow does this sequence of actions perform? " +
                  "; ".join(f"{e['type']}:{(e.get('target') or {}).get('name') or e.get('domain') or e.get('app') or ''}" for e in evs[0][:40]), sensitive=True, timeout=15)["text"][:200]
            except Exception: sug = None
        a = analyze(evs, b.name, b.objective, sug); a["source_session_id"] = b.session_ids[0]; a["created_at"] = now()
        return workflows.put(a)
    @app.get(P + "/workflows", dependencies=CLIENT)
    def lw(): return workflows.all()
    @app.get(P + "/workflows/{id}", dependencies=CLIENT)
    def gw(id: str):
        w = workflows.get(id)
        if not w: raise HTTPException(404, "not found")
        return w
    @app.post(P + "/workflows/{id}/resolve", dependencies=CLIENT)
    def wres(id: str, b: dict):
        w = workflows.get(id); r = resolve(w, b); r["id"] = id; return workflows.put(r)
    @app.post(P + "/workflows/{id}/skill", dependencies=CLIENT)
    def wskill(id: str):
        w = workflows.get(id); s = to_skill(w, skills); s["workflow_id"] = id; skills.skills.put(s)
        w["skill_id"] = s["id"]; workflows.put(w); return s

    # ---------- backup / restore ----------
    @app.post(P + "/backup", dependencies=ADMIN)
    def backup():
        out = tempfile.mktemp(suffix=".zip"); m = create_backup(db, out, artifacts_dir)
        data = open(out, "rb").read(); os.remove(out)
        audit.log("admin", "backup.create", "backup", m["created"]); return Response(data, media_type="application/zip", headers={"content-disposition": "attachment; filename=oni-backup.zip"})
    @app.post(P + "/backup/restore", dependencies=ADMIN)
    async def restore(request: Request):
        import sqlite3, zipfile, io
        data = await request.body(); tmp = tempfile.mktemp(suffix=".zip"); open(tmp, "wb").write(data)
        try:
            verify_backup(tmp)
            with zipfile.ZipFile(tmp) as z:
                dbf = tempfile.mktemp(suffix=".db"); open(dbf, "wb").write(z.read("oni.db"))
                extract_artifacts(z, artifacts_dir)
            snap = sqlite3.connect(dbf)
            with db.lock: snap.backup(db.conn)          # overwrite live database in place
            snap.close(); os.remove(dbf)
        finally: os.remove(tmp)
        audit.log("admin", "backup.restore", "backup", ""); return {"restored": True}

    # ---------- voice ----------
    @app.post(P + "/voice/chat", dependencies=CLIENT)
    async def vchat(request: Request, conversation_id: Optional[str] = None, sensitive: bool = True):
        if not voice: raise HTTPException(501, f"voice providers not configured{(': ' + voice_error) if voice_error else ' (see docs/VOICE.md)'}")
        audio = await request.body()
        if not audio or len(audio) > 10_000_000: raise HTTPException(413, "audio missing or too large")
        r = await asyncio.get_running_loop().run_in_executor(None, lambda: voice.handle(audio, conversation_id, sensitive))
        r["audio_b64"] = base64.b64encode(r.pop("audio")).decode(); return r
    @app.post(P + "/voice/confirm", dependencies=CLIENT)
    def vconfirm(b: VoiceConfirmIn):
        if not voice: raise HTTPException(501, "voice providers not configured")
        return voice.confirm_approval(b.approval_id, b.spoken, authenticated=True)

    # ---------- websockets ----------
    async def _auth_ws(ws: WebSocket, kinds):
        host = (ws.headers.get("host") or "").split(":")[0].lower()
        if allowed_hosts and "*" not in allowed_hosts and host not in allowed_hosts: await ws.close(code=4403); return None
        p = principal_from(ws.headers.get("authorization", ""))
        if not p or p["kind"] not in kinds: await ws.close(code=4401); return None
        return p
    @app.websocket("/ws/agent")
    async def ws_agent(ws: WebSocket):
        p = await _auth_ws(ws, ("admin", "mobile"))
        if not p: return
        await ws.accept(); hub.clients[ws] = {"agent"}
        try:
            while True:
                m = await ws.receive_json()
                if m.get("type") == "chat":
                    loop = asyncio.get_running_loop(); q: asyncio.Queue = asyncio.Queue()
                    def work():
                        try:
                            for ev in agent.chat_stream(m["message"], m.get("conversation_id"), bool(m.get("sensitive"))): loop.call_soon_threadsafe(q.put_nowait, ev)
                        except Exception as e: loop.call_soon_threadsafe(q.put_nowait, {"type": "error", "message": str(e)})
                        loop.call_soon_threadsafe(q.put_nowait, None)
                    loop.run_in_executor(None, work)
                    while (ev := await q.get()) is not None: await ws.send_json({**ev, "request_id": m.get("request_id")})
                elif m.get("type") == "ping": await ws.send_json({"type": "pong"})
                elif m.get("type") == "stop_all": authz.pause(); skills.stop_all(); await ws.send_json({"type": "stopped"})
        except WebSocketDisconnect: pass
        finally: hub.clients.pop(ws, None)
    @app.websocket("/ws/executions")
    async def ws_exec(ws: WebSocket):
        if not await _auth_ws(ws, ("admin", "mobile")): return
        await ws.accept(); hub.clients[ws] = {"executions"}
        try:
            while True: await ws.receive_text()
        except WebSocketDisconnect: pass
        finally: hub.clients.pop(ws, None)
    @app.websocket("/ws/device")
    async def ws_device(ws: WebSocket):
        p = await _auth_ws(ws, ("desktop",))
        if not p: return
        did = p["device"]["id"]; await ws.accept()
        old = hub.devices.get(did)
        if old:
            try: await old.close(4409)
            except Exception: pass
        hub.devices[did] = ws; devices.touch(did, True); bus.emit("DESKTOP_CONNECTED", {"id": did})
        c = monitoring.config()
        await ws.send_json({"type": "welcome", "device_id": did, "monitoring": {"passive_enabled": c["passive_enabled"], "excluded_apps": c["excluded_apps"], "excluded_domains": c["excluded_domains"]},
                            "paused": authz.policy.paused})
        try:
            while True:
                m = await ws.receive_json(); t = m.get("type")
                if t == "heartbeat": devices.touch(did, True); await ws.send_json({"type": "heartbeat_ack", "paused": authz.policy.paused})
                elif t == "result": hub.resolve(m["id"], m, did)
                elif t == "observation":
                    try: monitoring.ingest_observation(did, m["data"])
                    except MonitoringError as e: await ws.send_json({"type": "observation_rejected", "reason": str(e)})
                elif t == "recording_event":
                    try: monitoring.add_event(m["session_id"], m["event"], did)
                    except MonitoringError as e: await ws.send_json({"type": "recording", "op": "stop", "session_id": m["session_id"], "reason": str(e)})
                elif t == "recording_screenshot":
                    try: monitoring.add_screenshot(m["session_id"], base64.b64decode(m["png_b64"]), m.get("label", "checkpoint"), did)
                    except MonitoringError: pass
                elif t == "recording_stopped": monitoring.stop_teach(m["session_id"], m.get("reason", "user"), did)
                elif t == "emergency_stop":          # local emergency stop on the device pauses all autonomy server-side too
                    authz.pause(); skills.stop_all(); hub.publish({"type": "event", "name": "EMERGENCY_STOP", "payload": {"device_id": did}})
                    bus.notify(f"estop:{did}:{now()[:16]}", "Emergency stop", "Autonomous execution is paused. Resume from the app when ready.", "high")
                elif t == "teach_request":
                    try:
                        s = monitoring.start_teach(did, m.get("name", ""), "")
                        await ws.send_json({"type": "recording", "op": "start", "session_id": s["id"], "deadline": s["deadline"]})
                    except MonitoringError as e: await ws.send_json({"type": "teach_rejected", "reason": str(e)})
        except WebSocketDisconnect: pass
        finally:
            if hub.devices.get(did) is ws:
                hub.drop_device(did); devices.touch(did, False); bus.emit("DESKTOP_DISCONNECTED", {"id": did})
    install_agentic(app, W, CLIENT, ADMIN, settings, secrets_store, router, hub, devices, authz, db_path, int(os.environ.get("ONI_PORT", "8000")))
    app.state.s.update(W=W, secrets=secrets_store)
    return app

if __name__ == "__main__":
    import uvicorn
    app = create_app(os.environ.get("ONI_DB", "oni.db"))     # ONI_VOICE is handled inside create_app
    uvicorn.run(app, host=os.environ.get("ONI_HOST", "127.0.0.1"), port=int(os.environ.get("ONI_PORT", "8000")))
