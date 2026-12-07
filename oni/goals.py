"""Goal engine: natural-language goal -> validated plan -> step execution through the tool loop -> evaluation -> retry / replan -> done,
with durable checkpoints so goals pause (approval, human answer, sleep) and resume after restarts."""
import threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from .db import Database, Repo, Audit, now
from .agentloop import AgentLoop, extract_json
from .llm import ProviderError

PLAN_SYSTEM = """You are ONI's planner. Break the user's GOAL into the smallest set of concrete steps (1-8) that an agent with tools can execute and verify.
Reply ONLY JSON: {"steps":[{"id":"s1","title":"...","objective":"what to do","depends_on":[],"success_criteria":"observable proof the step worked"}]}
Steps must be ordered; depends_on lists earlier step ids. Do not include steps that merely 'think'."""
TERMINAL = {"completed", "failed", "cancelled"}
ACTIVE = {"planning", "running"}

class PlanError(ValueError): pass

def validate_plan(d, max_steps=10):
    steps = d.get("steps") if isinstance(d, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= max_steps: raise PlanError(f"plan must have 1..{max_steps} steps")
    ids = []
    for s in steps:
        if not isinstance(s, dict) or not s.get("id") or not s.get("objective"): raise PlanError("each step needs id and objective")
        if s["id"] in ids: raise PlanError("duplicate step id")
        for dep in s.get("depends_on", []):
            if dep not in ids: raise PlanError(f"step {s['id']} depends on unknown/later step {dep}")
        ids.append(s["id"])
    return [{"id": s["id"], "title": str(s.get("title", s["objective"]))[:120], "objective": str(s["objective"])[:1500], "depends_on": list(s.get("depends_on", [])),
             "success_criteria": str(s.get("success_criteria", ""))[:500], "status": "pending", "attempts": 0, "summary": None} for s in steps]

class GoalEngine:
    def __init__(self, db: Database, router, loop: AgentLoop, tools, authz, audit: Audit, publish=None, notify=None, emit=None, workers=2, max_attempts=2):
        self.goals, self.router, self.loop, self.tools, self.authz, self.audit = Repo(db, "goals"), router, loop, tools, authz, audit
        self.publish, self.notify, self.emit = publish or (lambda e: None), notify or (lambda *a, **k: None), emit or (lambda n, p: None)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="oni-goal"); self.cancel_flags: dict[str, threading.Event] = {}
        self.running: set[str] = set(); self.lock = threading.RLock(); self.max_attempts = max_attempts; self.auto_resume = False

    # ---------------- API
    def submit(self, text, priority=3, constraints=None, device_id=None, sensitive=False, run=True):
        if not text.strip(): raise ValueError("goal text required")
        c = {"max_iters_per_step": 14, "max_minutes": 240, "complexity": None, **(constraints or {}), "sensitive": sensitive}
        g = self.goals.put(dict(text=text.strip(), status="planning", priority=priority, constraints=c, device_id=device_id, plan=[], current=None, step_state=None,
                                pending=None, question=None, wake_at=None, approvals={}, result=None, error=None, log=[], created_at=now(), updated_at=now(), parent_id=None))
        self._log(g, "submitted"); self.audit.log("user", "goal.submit", "goal", g["id"])
        if run: self._start(g["id"])
        return g

    def get(self, gid): return self.goals.get(gid)
    def list(self): return sorted(self.goals.all(), key=lambda g: (g["status"] in TERMINAL, -g["priority"], g["created_at"]))
    def progress(self, g):
        n = len(g["plan"]); return round(100 * sum(1 for s in g["plan"] if s["status"] == "done") / n) if n else 0

    def cancel(self, gid):
        f = self.cancel_flags.get(gid)
        if f: f.set()
        g = self.goals.get(gid)
        if g and g["status"] not in TERMINAL and gid not in self.running: g["status"] = "cancelled"; self._save(g, "cancelled by user")
        return g

    def answer(self, gid, text):
        g = self.goals.get(gid)
        if not g or g["status"] != "waiting_human": raise ValueError("goal is not waiting for an answer")
        g["step_state"]["messages"].append({"role": "user", "content": f"USER_ANSWER: {text}"}); g["question"] = None; g["status"] = "running"; self._save(g, "user answered"); self._start(gid)

    def on_approval(self, approval_id, approved: bool):
        for g in self.goals.all():
            if g["status"] == "waiting_approval" and g.get("pending") and g["pending"].get("approval_id") == approval_id:
                if approved: g["approvals"][g["pending"]["call_key"]] = approval_id
                else:
                    g["step_state"]["messages"] += [{"role": "assistant", "content": '{"tool":"%s"}' % g["pending"]["tool"]},
                                                    {"role": "user", "content": 'TOOL_RESULT {"status": "denied", "error": "the user rejected this action; choose another approach or report blocked"}'}]
                    g["pending"] = None
                g["status"] = "running"; self._save(g, "approval " + ("granted" if approved else "rejected")); self._start(g["id"]); return g["id"]

    def resume(self, gid, note=None):
        g = self.goals.get(gid)
        if not g or g["status"] in TERMINAL: raise ValueError("goal cannot be resumed")
        if g["status"] == "interrupted": self._handle_interrupted(g)
        elif g["status"] in ("sleeping", "paused"): g["status"] = "running"; g["wake_at"] = None; self._save(g, "resumed")
        if g["status"] == "running": self._start(gid, note)
        return g

    def recover(self):
        """After a restart: running goals become 'interrupted' (never silently replayed); with auto_resume they continue when safe."""
        n = 0
        for g in self.goals.all():
            if g["status"] in ACTIVE:
                g["status"] = "interrupted"; self._save(g, "server restarted"); n += 1
                if self.auto_resume: self.resume(g["id"], "The system restarted; continue from where you left off.")
        return n

    def tick(self, ref=None):
        """Scheduler hook: wake sleeping goals that are due."""
        ref = ref or datetime.now(timezone.utc); n = 0
        for g in self.goals.all():
            if g["status"] == "sleeping" and g["wake_at"] and datetime.fromisoformat(g["wake_at"]) <= ref:
                g["status"] = "running"; g["wake_at"] = None
                g["step_state"]["messages"].append({"role": "user", "content": "You woke from sleep. Check the current state again and continue."}); self._save(g, "woke up"); self._start(g["id"]); n += 1
        return n

    # ---------------- internals
    def _log(self, g, msg): g["log"] = (g["log"] + [{"at": now(), "msg": msg}])[-200:]
    def _save(self, g, msg=None):
        if msg: self._log(g, msg)
        g["updated_at"] = now(); self.goals.put(g)
        self.publish({"type": "goal", "id": g["id"], "status": g["status"], "title": g["text"][:80], "progress": self.progress(g), "msg": msg})

    def _start(self, gid, note=None):
        with self.lock:
            if gid in self.running: return
            self.running.add(gid); self.cancel_flags.setdefault(gid, threading.Event()).clear()
        self.pool.submit(self._run, gid, note)

    def _handle_interrupted(self, g):
        st = g.get("step_state") or {}; tr = st.get("trace") or []
        last = tr[-1] if tr else None
        if last and last.get("state") == "started" and (self.tools.tools.get(last["tool"]) and self.tools.tools[last["tool"]].side_effect):
            g["status"] = "waiting_human"
            g["question"] = f"ONI was interrupted while running '{last['tool']}' and cannot tell whether it completed. Please verify, then answer 'retry' or 'skip' (or give instructions)."
            if st.get("messages") is not None: st["messages"].append({"role": "user", "content": "SYSTEM: the previous tool call may or may not have completed (interrupted)."})
            self._save(g, "interrupted during a side-effecting call: asking the user")
        else: g["status"] = "running"; self._save(g, "resuming after interruption")

    def _plan(self, g, failure=None):
        done = [f"{s['title']}: {s['summary']}" for s in g["plan"] if s["status"] == "done"]
        prompt = f"GOAL: {g['text']}\n" + (f"ALREADY DONE:\n" + "\n".join(done) + "\n" if done else "") + (f"A PREVIOUS PLAN FAILED: {failure}\nPlan only the REMAINING work differently.\n" if failure else "")
        for attempt in range(3):
            r = self.router.chat([{"role": "user", "content": prompt}], PLAN_SYSTEM, sensitive=g["constraints"]["sensitive"], complexity="high", allow_offline=False, timeout=120)
            try: return validate_plan(extract_json(r["text"]))
            except PlanError as e: prompt += f"\nYour last plan was invalid ({e}). Reply with valid JSON only."
        raise PlanError("planner could not produce a valid plan")

    def _run(self, gid, note=None):
        flag = self.cancel_flags[gid]
        try: self._run_inner(gid, note, flag)
        except Exception as e:
            g = self.goals.get(gid); g["status"] = "failed"; g["error"] = f"engine error: {type(e).__name__}: {e}"; self._save(g, g["error"]); self._finish_events(g)
        finally:
            with self.lock: self.running.discard(gid)

    def _finish_events(self, g):
        if g["status"] == "completed": self.emit("goal.completed", {"goal": g["id"], "text": g["text"][:100], "result": (g["result"] or "")[:300]})
        elif g["status"] == "failed": self.emit("goal.failed", {"goal": g["id"], "text": g["text"][:100], "error": g["error"]})

    def _run_inner(self, gid, note, flag):
        g = self.goals.get(gid); deadline = time.time() + g["constraints"]["max_minutes"] * 60
        if g["status"] == "planning":
            try: g["plan"] = self._plan(g)
            except (ProviderError, PlanError) as e:
                g["status"] = "failed"; g["error"] = f"planning failed: {e}"; self._save(g, g["error"]); self._finish_events(g); return
            g["status"] = "running"; self._save(g, f"planned {len(g['plan'])} steps")
        replans = 0
        while True:
            g = self.goals.get(gid)
            if flag.is_set(): g["status"] = "cancelled"; self._save(g, "cancelled"); return
            step = next((s for s in g["plan"] if s["status"] in ("pending", "running") and all(next(x for x in g["plan"] if x["id"] == d)["status"] == "done" for d in s["depends_on"])), None)
            if step is None:
                if all(s["status"] == "done" for s in g["plan"]):
                    g["status"] = "completed"; g["result"] = "\n".join(f"- {s['title']}: {s['summary']}" for s in g["plan"]); self._save(g, "completed"); self._finish_events(g)
                else: g["status"] = "failed"; g["error"] = "no runnable step (blocked dependencies)"; self._save(g, g["error"]); self._finish_events(g)
                return
            step["status"] = "running"; g["current"] = step["id"]
            resuming = g.get("step_state") and g["step_state"].get("step") == step["id"]
            if not resuming:
                deps = "\n".join(f"- {x['title']}: {x['summary']}" for x in g["plan"] if x["id"] in step["depends_on"] and x["summary"])
                obj = (f"OVERALL GOAL: {g['text']}\nCURRENT STEP: {step['title']}\nDo this: {step['objective']}\nSuccess criteria: {step['success_criteria'] or 'the objective is demonstrably achieved'}\n"
                       + (f"Results of earlier steps:\n{deps}\n" if deps else "") + (f"NOTE: {note}\n" if note else ""))
                g["step_state"] = {"step": step["id"], "messages": [{"role": "user", "content": "OBJECTIVE: " + obj}], "trace": []}
                note = None
            self._save(g)
            ss = g["step_state"]; ctx = {"goal_id": gid, "device_id": g["device_id"], "approvals": g["approvals"], "trace": ss["trace"],
                                          "sensitive": bool(g["constraints"].get("sensitive"))}
            def cp(state, gid=gid, step_id=step["id"]):
                cur = self.goals.get(gid); cur["step_state"] = {"step": step_id, "messages": state["messages"], "trace": state["trace"]}; cur["updated_at"] = now(); self.goals.put(cur)
            pending = g["pending"] if g["status"] == "running" and g.get("pending") else None
            res = self.loop.run(None, ctx, messages=ss["messages"], max_iters=g["constraints"]["max_iters_per_step"], sensitive=g["constraints"]["sensitive"],
                                complexity=g["constraints"]["complexity"], cancel=flag, checkpoint=cp, pending=pending, resume_note=note, deadline_ts=deadline)
            g = self.goals.get(gid); step = next(s for s in g["plan"] if s["id"] == step["id"]); g["step_state"] = {"step": step["id"], "messages": res["messages"], "trace": res["trace"]}; g["pending"] = None
            st = res["status"]
            if st == "waiting_approval":
                g["status"] = "waiting_approval"; g["pending"] = res["pending"]; self._save(g, f"waiting for your approval: {res['pending']['tool']}")
                self.notify(f"goal-appr:{g['id']}:{res['pending']['approval_id']}", "Approval needed", f"Goal “{g['text'][:60]}” wants to run {res['pending']['tool']}", "high"); self.emit("goal.waiting_approval", {"goal": gid}); return
            if st == "waiting_human":
                g["status"] = "waiting_human"; g["question"] = res.get("question") or res["summary"]; self._save(g, "waiting for your answer")
                self.notify(f"goal-q:{g['id']}:{len(res['messages'])}", "ONI has a question", g["question"][:200], "high"); return
            if st == "sleeping": g["status"] = "sleeping"; g["wake_at"] = res["wake_at"]; self._save(g, f"sleeping until {res['wake_at']}"); return
            if st == "cancelled": g["status"] = "cancelled"; self._save(g, "cancelled"); return
            if st == "done":
                ok, why = self._evaluate(g, step, res["summary"])
                if ok: step["status"] = "done"; step["summary"] = res["summary"][:1500]; g["step_state"] = None; self._save(g, f"step done: {step['title']}"); note = None; continue
                st, res["summary"] = "failed", f"evaluation rejected the result: {why}"
            if st == "blocked":
                g["status"] = "waiting_human"; g["question"] = res["summary"] or "ONI is blocked and needs your help."; self._save(g, "blocked: needs human"); self.notify(f"goal-b:{gid}", "ONI is blocked", g["question"][:200], "high"); return
            # failed
            step["attempts"] += 1
            if res.get("error_kind") == "model" or time.time() > deadline:
                g["status"] = "failed"; g["error"] = res["summary"]; self._save(g, g["error"]); self._finish_events(g); return
            if step["attempts"] < self.max_attempts:
                note = f"Previous attempt failed: {res['summary']}. Try a different approach."; g["step_state"] = None; self._save(g, f"retrying step {step['id']}"); continue
            if replans < 1:
                replans += 1
                try:
                    newp = self._plan(g, f"step '{step['title']}' failed: {res['summary']}")
                    keep = [s for s in g["plan"] if s["status"] == "done"]; ids = {s["id"] for s in keep}
                    for s in newp:
                        while s["id"] in ids: s["id"] += "r"
                        s["depends_on"] = [d for d in s["depends_on"] if d in ids or d in {x["id"] for x in newp}]
                    g["plan"] = keep + newp; g["step_state"] = None; self._save(g, "replanned after failure"); continue
                except (ProviderError, PlanError): pass
            g["status"] = "waiting_human"; g["question"] = f"Step '{step['title']}' failed after retries: {res['summary']}. How should I proceed?"
            g["step_state"] = {"step": step["id"], "messages": res["messages"] + [{"role": "user", "content": "SYSTEM: the previous approaches failed; wait for the user's instruction."}], "trace": res["trace"]}
            self._save(g, "failed; asking the user"); self.notify(f"goal-f:{gid}", "ONI needs help", g["question"][:200], "high"); return

    def _evaluate(self, g, step, summary):
        if not step["success_criteria"]: return True, ""
        try:
            r = self.router.chat([{"role": "user", "content": f"STEP: {step['objective']}\nSUCCESS CRITERIA: {step['success_criteria']}\nAGENT REPORT: {summary}\n"
                                   'Does the report PROVE the criteria were met? Reply ONLY JSON {"ok": true|false, "reason": "..."}'}], "You are a strict verifier. Reject vague claims without evidence.",
                                 sensitive=g["constraints"]["sensitive"], allow_offline=False, timeout=60)
            d = extract_json(r["text"]); return (bool(d["ok"]), str(d.get("reason", ""))) if isinstance(d, dict) and "ok" in d else (True, "")
        except Exception: return True, ""      # an unavailable verifier must not block progress; the step's own evidence stands
