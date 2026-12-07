#!/usr/bin/env python3
"""Run ON YOUR MACHINE against YOUR configured model(s): does a real LLM follow ONI's tool-calling protocol and finish goals?
The automated tests script the LLM; this script is the check that a REAL model (Ollama / Claude / OpenAI / Gemini) can drive the agent.
Usage: python scripts/verify_agent_live.py [--ollama-model llama3.2:3b]    (or set ONI_CLOUD_PROVIDER/ONI_CLOUD_API_KEY/ONI_CLOUD_MODEL and ONI_CLOUD_ENABLED=true)
Note: very small models (1B) often fail JSON protocols; 3B+ or a cloud model is recommended for goals."""
import argparse, os, sys, tempfile, time, pathlib
try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception: pass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from oni.db import Database, Audit
from oni.tasks import TaskService
from oni.planning import Planner
from oni.memory import MemoryService
from oni.authz import AuthorizationService, Policy
from oni.llm import router_from_env, OllamaProvider, ModelRouter
from oni.tools import ToolRegistry
from oni.toolset import build_tools, Services
from oni.agentloop import AgentLoop
from oni.agents import AgentHub
from oni.goals import GoalEngine
from oni.events import EventBus
from oni.devices import DeviceService

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--ollama-model", default=os.environ.get("ONI_LOCAL_MODEL", "llama3.2:3b")); ap.add_argument("--timeout", type=float, default=1800, help="max seconds to wait for the goal (CPU models can be slow)"); a = ap.parse_args()
    tmp = pathlib.Path(tempfile.mkdtemp()); ws = tmp / "ws"; ws.mkdir()
    router = router_from_env({**os.environ, "ONI_LOCAL_MODEL": a.ollama_model}); db = Database(); audit = Audit(db)
    authz = AuthorizationService(db, audit, Policy(allowed_roots=[str(ws)], allow_b_auto=True)); reg = ToolRegistry(audit=audit, authz=authz)
    ts = TaskService(db, audit); pl = Planner(ts); bus = EventBus(db, ts, pl)
    class NoHub: devices = {}; 
    S = Services(tasks=ts, planner=pl, memory=MemoryService(db, audit), router=router, authz=authz, hub=NoHub(), devices=DeviceService(db, audit), bus=bus, mail=None, agents=AgentHub(db, router, audit), tracker=None, aimon_rules=lambda: None, workspace=str(ws))
    build_tools(reg, S); loop = AgentLoop(router, reg); S.agents.loop = loop; eng = GoalEngine(db, router, loop, reg, authz, audit, notify=bus.notify, emit=bus.emit)
    goal = "Create a file named hello.txt in the workspace containing exactly the text: hi from ONI. Then read it back to confirm and report."
    g = eng.submit(goal); t0 = time.time(); last = None
    while time.time() - t0 < a.timeout and eng.get(g["id"])["status"] not in ("completed", "failed", "waiting_human", "waiting_approval"):
        cur = eng.get(g["id"])
        if cur["status"] != last:
            print(f"status: {cur['status']}" + (f" | step: {cur.get('current')}" if cur.get("current") else ""), flush=True); last = cur["status"]
        time.sleep(2)
    g = eng.get(g["id"]); ok = g["status"] == "completed" and (ws / "hello.txt").exists() and "hi from ONI" in (ws / "hello.txt").read_text()
    print("plan:", [s["title"] for s in g["plan"]]); print("status:", g["status"], "| error:", g["error"] or g["question"]); print("file:", (ws / "hello.txt").read_text() if (ws / "hello.txt").exists() else "(missing)")
    print("elapsed:", round(time.time() - t0, 1))
    if not ok:
        print("last log:", [e.get("msg") for e in (g.get("log") or [])[-12:]])
        for e in ((g.get("step_state") or {}).get("trace") or [])[-12:]: print("trace:", e.get("tool"), e.get("state"), e.get("status"), e.get("preview"))
    print("RESULT:", "PASS" if ok else "FAIL (the model did not complete the goal; try a larger model)"); sys.exit(0 if ok else 1)
if __name__ == "__main__": main()
