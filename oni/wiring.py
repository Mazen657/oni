"""Builds the agentic stack (tools, loop, multi-agent hub, goals, mail, notification center) and its scheduler jobs on top of the existing services."""
from types import SimpleNamespace as NS
from datetime import datetime, timezone
from .db import Repo
from .tools import ToolRegistry
from .toolset import build_tools, Services
from .agentloop import AgentLoop
from .agents import AgentHub
from .goals import GoalEngine
from .aimon import AiSessionTracker, DEFAULT_RULES as AIMON_RULES
from .mail import MailService
from .nrules import NotificationCenter
from .llm import UsageTracker

def build_agentic(db, audit, authz, router, tasks, planner, memory, hub, devices, bus, settings, secrets, workspace, clock=None, publish=None):
    center = NotificationCenter(db, bus, secrets, clock); bus.center = center
    router.usage = UsageTracker(Repo(db, "usage"), settings, bus.emit); router.on_event = bus.emit
    tracker = AiSessionTracker(db, on_event=bus.emit)
    mail = MailService(db, audit, secrets, router, bus.emit); agents = AgentHub(db, router, audit)
    S = Services(tasks=tasks, planner=planner, memory=memory, router=router, authz=authz, hub=hub, devices=devices, bus=bus, mail=mail, agents=agents, tracker=tracker, workspace=workspace,
                 aimon_rules=lambda: {**AIMON_RULES, **{k: v for k, v in (settings.get("aimon_rules") or {}).items() if k in AIMON_RULES}})
    reg = ToolRegistry(authz, audit); build_tools(reg, S)
    loop = AgentLoop(router, reg, on_event=publish); agents.loop = loop
    goals = GoalEngine(db, router, loop, reg, authz, audit, publish=publish, notify=bus.notify, emit=bus.emit)
    goals.auto_resume = bool((settings.get("agent_config") or {}).get("auto_resume"))
    return NS(center=center, tracker=tracker, mail=mail, agents=agents, S=S, reg=reg, loop=loop, goals=goals)

def register_jobs(sched, W, hub, devices, settings, db_path="", clock=None):
    import shutil
    def mail_poll(p):
        for a in W.mail.accounts():
            if a["enabled"]:
                try: W.mail.poll(a["name"])
                except Exception: pass                          # recorded on the account (last_error) and in the audit log
    def server_status(p):
        problems = []
        try: shutil.disk_usage(db_path or ".").free
        except Exception: pass
        free = shutil.disk_usage(db_path if db_path and db_path != ":memory:" else ".").free / 2**30
        if free < 1: problems.append(f"low disk space ({free:.1f} GB free)")
        bad = [a["name"] for a in W.mail.accounts() if a.get("last_error")]
        if bad: problems.append("mail accounts failing: " + ", ".join(bad))
        W.center.bus.emit("server.status", {"ok": not problems, "problems": "; ".join(problems) or "ok", "devices_online": len(hub.devices), "disk_free_gb": round(free, 1)})
    def long_running(p):
        ref = datetime.now(timezone.utc)
        for g in W.goals.goals.all():
            if g["status"] in ("running", "sleeping", "waiting_approval", "waiting_human"):
                mins = int((ref - datetime.fromisoformat(g["created_at"])).total_seconds() / 60)
                if mins >= 30: W.center.bus.emit("goal.long_running", {"goal": g["id"], "text": g["text"][:80], "minutes": mins, "status": g["status"]})
    sched.register("mail_poll", mail_poll); sched.register("goals_tick", lambda p: W.goals.tick()); sched.register("notify_flush", lambda p: W.center.flush_held())
    sched.register("server_status", server_status); sched.register("long_running", long_running)
    sched.ensure_interval("mail_poll", "mail_poll", 300); sched.ensure_interval("goals_tick", "goals_tick", 20); sched.ensure_interval("notify_flush", "notify_flush", 60)
    sched.ensure_interval("server_status", "server_status", 600); sched.ensure_interval("long_running", "long_running", 600)
