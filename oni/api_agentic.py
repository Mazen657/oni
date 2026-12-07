"""REST API for the agentic layer: goals, tools, multi-agent conversations, notification center/rules, integrations (AI providers, mail), usage, AI-session monitor."""
import html, json, os, platform, shutil, sys
from typing import Optional
from fastapi import HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from . import providers_cfg, __version__
from .db import now
from .aimon import DEFAULT_RULES as AIMON_RULES
from .mail import MailError
from .llm import ProviderError
from .oauth import PROVIDERS

class GoalIn(BaseModel):
    text: str = Field(min_length=3, max_length=4000); priority: int = Field(3, ge=1, le=5); device_id: Optional[str] = None
    sensitive: bool = False; constraints: dict = {}
class AnswerIn(BaseModel): text: str = Field(min_length=1, max_length=4000)
class AskIn(BaseModel): conversation: str; prompt: str; provider: Optional[str] = None; sensitive: bool = False
class ProviderIn(BaseModel):
    kind: str; key: Optional[str] = None; model: Optional[str] = None; url: Optional[str] = None; enabled: bool = True; cloud_enabled: Optional[bool] = None; prefer: Optional[str] = None
class MailAcctIn(BaseModel): name: str; kind: str = "imap"; username: str; password: Optional[str] = None; host: Optional[str] = None; port: int = 993; ssl: bool = True; folder: str = "INBOX"
class OAuthStartIn(BaseModel): name: str; kind: str; username: str; client_id: str; client_secret: Optional[str] = None; redirect_uri: Optional[str] = None

def install(app, W, CLIENT, ADMIN, settings, secrets, router, hub, devices, authz, db_path, port_hint=8000):
    P = "/api/v1"
    # ---------------- goals
    @app.post(P + "/goals", dependencies=CLIENT)
    def goal_submit(b: GoalIn): return W.goals.submit(b.text, b.priority, b.constraints, b.device_id, b.sensitive)
    @app.get(P + "/goals", dependencies=CLIENT)
    def goal_list(): return [{**g, "progress": W.goals.progress(g), "step_state": None} for g in W.goals.list()]
    @app.get(P + "/goals/{gid}", dependencies=CLIENT)
    def goal_get(gid: str):
        g = W.goals.get(gid)
        if not g: raise HTTPException(404, "not found")
        return {**g, "progress": W.goals.progress(g), "trace": (g.get("step_state") or {}).get("trace", [])}
    @app.post(P + "/goals/{gid}/answer", dependencies=CLIENT)
    def goal_answer(gid: str, b: AnswerIn):
        try: W.goals.answer(gid, b.text); return W.goals.get(gid)
        except ValueError as e: raise HTTPException(409, str(e))
    @app.post(P + "/goals/{gid}/cancel", dependencies=CLIENT)
    def goal_cancel(gid: str): return W.goals.cancel(gid)
    @app.post(P + "/goals/{gid}/resume", dependencies=CLIENT)
    def goal_resume(gid: str):
        try: return W.goals.resume(gid)
        except ValueError as e: raise HTTPException(409, str(e))
    @app.get(P + "/tools", dependencies=CLIENT)
    def tools(): return [{**s, "risk": authz.risk_of(W.reg.tools[s["name"]].action)} for s in W.reg.specs()]
    @app.patch(P + "/agent/config", dependencies=CLIENT)
    def agent_config(b: dict):
        c = {**(settings.get("agent_config") or {"id": "agent_config"}), **{k: v for k, v in b.items() if k in ("auto_resume",)}}; settings.put({"id": "agent_config", **c}); W.goals.auto_resume = bool(c.get("auto_resume")); return c
    # ---------------- multi-agent conversations
    @app.post(P + "/ai/ask", dependencies=CLIENT)
    def ai_ask(b: AskIn): return W.agents.ask(b.conversation, b.prompt, b.provider, b.sensitive)
    @app.get(P + "/ai/conversations/{name}", dependencies=CLIENT)
    def ai_hist(name: str): return W.agents.history(name)
    # ---------------- notification center
    @app.get(P + "/notification-rules", dependencies=CLIENT)
    def rules_list(): return W.center.rules.all()
    @app.post(P + "/notification-rules", dependencies=ADMIN)
    def rules_save(b: dict):
        try: return W.center.save_rule(b)
        except (ValueError, KeyError, Exception) as e: raise HTTPException(400, f"invalid rule: {e}")
    @app.delete(P + "/notification-rules/{rid}", dependencies=ADMIN)
    def rules_del(rid: str): return {"deleted": W.center.rules.delete(rid)}
    @app.post(P + "/notification-rules/test", dependencies=ADMIN)
    def rules_test(b: dict):
        return {"delivered": W.center.handle(b["event"], b.get("payload", {})), "note": "this really delivers through the configured channels"}
    @app.get(P + "/notification-settings", dependencies=CLIENT)
    def nset(): return W.center.public_config()
    @app.patch(P + "/notification-settings", dependencies=ADMIN)
    def nset_p(b: dict): return W.center.set_config(**b)
    @app.get(P + "/events", dependencies=CLIENT)
    def events(name: Optional[str] = None, since: Optional[str] = None, limit: int = 200): return W.center.history(name, since, min(limit, 1000))
    @app.get(P + "/notification-center", dependencies=CLIENT)
    def center(status: Optional[str] = None, priority: Optional[str] = None, q: Optional[str] = None, limit: int = 100):
        n = [x for x in W.center.bus.notes.all() if (not status or x["status"] == status) and (not priority or x["priority"] == priority) and (not q or q.lower() in (x["title"] + x["body"]).lower())]
        return {"notifications": sorted(n, key=lambda x: x["created_at"], reverse=True)[:limit], "unread": sum(1 for x in W.center.bus.notes.all() if x["status"] == "pending"), "held": len(W.center.held.all())}
    @app.post(P + "/notification-center/ack-all", dependencies=CLIENT)
    def ack_all():
        n = 0
        for x in W.center.bus.notes.all():
            if x["status"] == "pending": x.update(status="delivered", delivered_at=now()); W.center.bus.notes.put(x); n += 1
        return {"acknowledged": n}
    # ---------------- usage & AI-session monitor
    @app.get(P + "/usage", dependencies=CLIENT)
    def usage(): return {"months": sorted(router.usage.repo.all(), key=lambda u: u["id"], reverse=True)[:24], "config": settings.get("usage_config") or {}}
    @app.patch(P + "/usage", dependencies=CLIENT)
    def usage_p(b: dict): c = {**(settings.get("usage_config") or {}), **{k: v for k, v in b.items() if k in ("budgets", "prices")}}; settings.put({"id": "usage_config", **c}); return c
    @app.get(P + "/aimon/rules", dependencies=CLIENT)
    def aimon_rules(): return {**AIMON_RULES, **{k: v for k, v in (settings.get("aimon_rules") or {}).items() if k in AIMON_RULES}}
    @app.patch(P + "/aimon/rules", dependencies=CLIENT)
    def aimon_rules_p(b: dict):
        import re
        for k, v in b.items():
            if k not in AIMON_RULES or not isinstance(v, list): raise HTTPException(400, f"bad rule set {k}")
            try: [re.compile(x) for x in v]
            except re.error as e: raise HTTPException(400, f"invalid regular expression: {e}")
        settings.put({"id": "aimon_rules", **{**(settings.get("aimon_rules") or {}), **b}}); return aimon_rules()
    @app.get(P + "/aimon/sessions", dependencies=CLIENT)
    def aimon_sessions(): return [{k: v for k, v in s.items() if k != "hash"} for s in W.tracker.kv.all() if s["id"].startswith("aisess:")]
    # ---------------- integrations: AI providers
    @app.get(P + "/integrations/providers", dependencies=CLIENT)
    def prov_get(): return providers_cfg.public(settings, secrets)
    @app.post(P + "/integrations/providers/test", dependencies=ADMIN)
    def prov_test(b: ProviderIn):
        key = b.key or secrets.get(f"provider:{b.kind}:key")
        return providers_cfg.validate(b.kind, key, b.model, b.url)
    @app.post(P + "/integrations/providers", dependencies=ADMIN)
    def prov_save(b: ProviderIn):
        try: providers_cfg.save(settings, secrets, b.kind, b.key, b.model, b.url, b.enabled, b.cloud_enabled, b.prefer)
        except ProviderError as e: raise HTTPException(400, str(e))
        providers_cfg.apply(router, settings, secrets); return providers_cfg.public(settings, secrets)
    @app.delete(P + "/integrations/providers/{kind}", dependencies=ADMIN)
    def prov_del(kind: str):
        cfg = settings.get("providers") or {"id": "providers", "items": [], "cloud_enabled": False}
        cfg["items"] = [i for i in cfg["items"] if i["kind"] != kind]; settings.put(cfg); secrets.delete(f"provider:{kind}:key"); providers_cfg.apply(router, settings, secrets); return providers_cfg.public(settings, secrets)
    # ---------------- integrations: mail
    @app.get(P + "/integrations/mail", dependencies=CLIENT)
    def mail_accts(): return {"accounts": W.mail.accounts(), "rules": W.mail.rules(), "oauth_providers": list(PROVIDERS)}
    @app.post(P + "/integrations/mail", dependencies=ADMIN)
    def mail_add(b: MailAcctIn):
        try: return W.mail.add_account(**b.model_dump())
        except MailError as e: raise HTTPException(400, str(e))
    @app.delete(P + "/integrations/mail/{name}", dependencies=ADMIN)
    def mail_del(name: str): return {"removed": W.mail.remove_account(name)}
    @app.post(P + "/integrations/mail/{name}/test", dependencies=ADMIN)
    def mail_test(name: str):
        try: return W.mail.test_connection(name)
        except Exception as e: return {"ok": False, "error": str(e)[:200]}
    @app.post(P + "/integrations/mail/{name}/poll", dependencies=ADMIN)
    def mail_poll(name: str):
        try: return {"new": len(W.mail.poll(name))}
        except MailError as e: raise HTTPException(502, str(e))
    @app.patch(P + "/integrations/mail/rules", dependencies=ADMIN)
    def mail_rules(b: dict): return W.mail.set_rules(**b)
    @app.post(P + "/integrations/mail/oauth/start", dependencies=ADMIN)
    def mail_oauth(b: OAuthStartIn):
        redirect = b.redirect_uri or f"http://127.0.0.1:{port_hint}/api/v1/oauth/callback"
        try: return {"auth_url": W.mail.oauth_start(b.name, b.kind, b.username, b.client_id, b.client_secret, redirect), "redirect_uri": redirect}
        except Exception as e: raise HTTPException(400, str(e))
    @app.get(P + "/oauth/callback")                    # called by the browser after consent; protected by the single-use state value
    def oauth_cb(code: str = "", state: str = "", error: str = ""):
        if error: return HTMLResponse(f"<h3>Authorization failed: {html.escape(error[:300])}</h3>", 400)
        try: a = W.mail.oauth_callback(state, code)
        except Exception as e: return HTMLResponse(f"<h3>Could not connect: {html.escape(str(e)[:200])}</h3>", 400)
        return HTMLResponse(f"<h3>ONI connected {html.escape(str(a['name']))}. You can close this window.</h3>")
    @app.get(P + "/mail", dependencies=CLIENT)
    def mail_list(q: Optional[str] = None, important_only: bool = False, limit: int = 50): return W.mail.search(q, important_only, min(limit, 200))
    @app.post(P + "/mail/{mid}/summarize", dependencies=CLIENT)
    def mail_sum(mid: str):
        try: return {"summary": W.mail.summarize(mid)}
        except (MailError, ProviderError) as e: raise HTTPException(502, str(e))
    # ---------------- diagnostics
    @app.get(P + "/system/diagnostics", dependencies=ADMIN)
    def diagnostics():
        free = shutil.disk_usage(db_path if db_path != ":memory:" and os.path.exists(db_path) else ".").free / 2**30
        prov = []
        for p in router.local + router.cloud:
            try: m = p.metadata()
            except Exception: m = {"name": p.name}
            prov.append(m)
        return {"version": __version__, "python": sys.version.split()[0], "platform": platform.platform(), "disk_free_gb": round(free, 1), "providers": prov, "cloud_enabled": router.cloud_enabled,
                "secret_backend": secrets.backend, "devices_online": list(hub.devices), "scheduler_jobs": [{"id": j["id"], "last_run": j["last_run"], "last_error": j["last_error"]} for j in app.state.s["sched"].jobs.all()],
                "goals_active": sum(1 for g in W.goals.goals.all() if g["status"] in ("running", "waiting_approval", "waiting_human", "sleeping"))}
    @app.post(P + "/system/shutdown", dependencies=ADMIN)
    def shutdown():
        srv = getattr(app.state, "server", None)
        if not srv: raise HTTPException(501, "not running under the ONI launcher")
        srv.should_exit = True; return {"stopping": True}
    @app.get("/healthz")
    def healthz():
        try:
            with authz.audit.db.lock:            # the connection is shared by handler threads; never touch it unserialized
                authz.audit.db.conn.execute("select 1").fetchone()
            ok = True
        except Exception: ok = False
        return Response(json.dumps({"ok": ok, "version": __version__}), 200 if ok else 503, media_type="application/json")
