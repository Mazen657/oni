"""Skill registry + execution engine.
Lifecycle, immutable versions, verification, retries, recovery, bounded loops, conditionals, idempotency,
cancellation, queueing, and dispatch of desktop/browser actions to a registered device through a bridge."""
import hashlib, json, re, shutil, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol
from .db import Database, Repo, Audit, now
from .authz import AuthorizationService, classify_command
from .security import is_sensitive_field

LIFECYCLE = ["draft", "analyzed", "reviewed", "tested", "approved", "published", "monitored"]
MAX_STEPS = 100; MAX_LOOP = 20; MAX_DEPTH = 2; MAX_TOTAL_RUNS = 500; MAX_RETRIES = 5
LOCAL = {"file.exists", "file.write", "file.move", "file.copy", "file.delete", "var.set", "assert"}
DEVICE = {"app.open", "ui.click", "ui.type", "ui.read", "ui.wait", "vision.click", "screenshot", "browser.goto",
          "browser.click", "browser.fill", "browser.download", "browser.read",
          "dfile.exists", "dfile.read", "dfile.write", "dfile.move", "dfile.copy", "dfile.delete",
          "browser.snapshot", "browser.extract", "browser.wait_text", "browser.upload", "browser.screenshot", "cmd.run", "proc.list", "proc.stop", "vscode.open"}
ACTIONS = LOCAL | DEVICE | {"repeat"}
SIDE_EFFECT = {"file.write", "file.move", "file.copy", "file.delete", "ui.click", "ui.type", "vision.click",
               "browser.click", "browser.fill", "browser.download", "dfile.write", "dfile.move", "dfile.copy", "dfile.delete", "browser.upload", "cmd.run", "proc.stop"}
_PH = re.compile(r"\{(\w+)\}")

class SkillError(ValueError): pass

class DeviceBridge(Protocol):
    def is_online(self, device_id: str) -> bool: ...
    def execute(self, device_id: str, action: str, params: dict, timeout: float) -> dict: ...
    def stop(self, device_id: str) -> None: ...

def def_hash(d) -> str:
    """Stable across processes (Python's hash() is randomized per run)."""
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()

def walk(steps):
    for s in steps:
        yield s
        for k in ("steps", "recovery"):
            if k in s: yield from walk(s[k])

def validate_definition(d: dict, depth=0):
    steps = d.get("steps")
    if not isinstance(steps, list) or not steps: raise SkillError("steps required")
    if len(steps) > MAX_STEPS: raise SkillError("too many steps")
    if depth > MAX_DEPTH: raise SkillError("loops nested too deeply")
    ids = set()
    for s in steps:
        for k in ("id", "action"):
            if k not in s: raise SkillError(f"step missing {k}")
        if s["id"] in ids: raise SkillError("duplicate step id")
        ids.add(s["id"])
        a = s["action"]
        if a not in ACTIONS: raise SkillError(f"unknown action {a}")
        if a in SIDE_EFFECT and not s.get("verify"): raise SkillError(f"step {s['id']} needs a verification rule")
        if int(s.get("retries", 0)) > MAX_RETRIES: raise SkillError(f"retry limit is {MAX_RETRIES}")
        p = s.get("params", {})
        if a in ("ui.type", "browser.fill") and (p.get("sensitive") or is_sensitive_field(p.get("field"), p.get("selector"), p.get("label"))):
            v = str(p.get("text", p.get("value", "")))
            if not _PH.fullmatch(v): raise SkillError(f"step {s['id']}: sensitive values must be runtime inputs, never literals")
        if a in ("app.open", "ui.click", "ui.type", "ui.read", "ui.wait", "vision.click") and not p.get("app"): raise SkillError(f"step {s['id']}: 'app' required")
        if a.startswith("browser.") and not (p.get("domain") or p.get("url")): raise SkillError(f"step {s['id']}: 'domain' required")
        if a == "repeat":
            c = s.get("count")
            if not isinstance(c, int) or not 1 <= c <= MAX_LOOP: raise SkillError(f"loop count must be 1..{MAX_LOOP}")
            validate_definition({"steps": s.get("steps", [])}, depth + 1)
        if "recovery" in s: validate_definition({"steps": s["recovery"]}, depth + 1)
    return True

class SkillService:
    def __init__(self, db: Database, audit: Audit, authz: AuthorizationService, bridge: DeviceBridge | None = None, on_event=None, workers=2):
        self.skills, self.versions, self.execs = Repo(db, "skills"), Repo(db, "skill_versions"), Repo(db, "executions")
        self.audit, self.authz, self.bridge, self.on_event = audit, authz, bridge, on_event or (lambda e: None)
        self.cancel_flags: dict[str, threading.Event] = {}; self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="oni-exec")

    # ---------- registry ----------
    def create(self, name, definition, description="", permissions=None, source="manual", workflow_id=None):
        validate_definition(definition)
        s = self.skills.put(dict(name=name, description=description, status="draft", version=0, source=source, workflow_id=workflow_id,
                                 definition=definition, permissions=permissions or [], created_at=now(), updated_at=now()))
        self.audit.log("user", "skill.create", "skill", s["id"]); return s

    def advance(self, skill_id, to):
        s = self.skills.get(skill_id)
        if not s: raise SkillError("not found")
        if s["status"] == "disabled": raise SkillError("skill is disabled")
        if to not in LIFECYCLE or LIFECYCLE.index(to) != LIFECYCLE.index(s["status"]) + 1:
            raise SkillError(f"illegal transition {s['status']} -> {to}")
        if to == "tested" and not any(e["skill_id"] == skill_id and e.get("dry_test") and e["status"] == "completed" and
                                      e["definition_hash"] == def_hash(s["definition"]) for e in self.execs.all()):
            raise SkillError("a successful controlled test of the current definition is required")
        if to == "published":
            s["version"] += 1
            self.versions.put(dict(id=f"{skill_id}:v{s['version']}", skill_id=skill_id, version=s["version"],
                                   definition=s["definition"], permissions=s["permissions"], published_at=now()))
        s["status"] = to; s["updated_at"] = now(); self.skills.put(s)
        self.audit.log("user", f"skill.{to}", "skill", skill_id); return s

    def update_definition(self, skill_id, definition):
        validate_definition(definition)
        s = self.skills.get(skill_id); s["definition"] = definition; s["status"] = "draft"; s["updated_at"] = now()
        return self.skills.put(s)

    def disable(self, skill_id):
        s = self.skills.get(skill_id); s["status"] = "disabled"; self.skills.put(s)
        self.audit.log("user", "skill.disable", "skill", skill_id); return s

    def rollback(self, skill_id, version):
        v = self.versions.get(f"{skill_id}:v{version}")
        if not v: raise SkillError("version not found")
        s = self.skills.get(skill_id); s["definition"] = v["definition"]; s["permissions"] = v["permissions"]
        s["status"] = "approved"; self.skills.put(s); return self.advance(skill_id, "published")

    # ---------- control ----------
    def cancel(self, execution_id):
        f = self.cancel_flags.get(execution_id)
        if f: f.set()
        e = self.execs.get(execution_id)
        if e and e.get("device_id") and self.bridge:
            try: self.bridge.stop(e["device_id"])
            except Exception: pass

    def stop_all(self):
        for f in list(self.cancel_flags.values()): f.set()
        for e in self.execs.all():
            if e["status"] in ("running", "queued") and e.get("device_id") and self.bridge:
                try: self.bridge.stop(e["device_id"])
                except Exception: pass
        self.audit.log("user", "emergency.stop_all")

    def recover_interrupted(self):
        """After a restart, running work is marked interrupted and is NEVER replayed automatically."""
        n = 0
        for e in self.execs.all():
            if e["status"] in ("running", "queued"):
                e.update(status="interrupted", completed_at=now(), error_summary="server restarted", verification="interrupted")
                self.execs.put(e); n += 1
        return n

    # ---------- execution ----------
    def prepare(self, skill_id, inputs=None, idempotency_key=None, requested_by="user", version=None, dry_test=False, device_id=None):
        with self.lock:
            s = self.skills.get(skill_id)
            if not s: raise SkillError("not found")
            if s["status"] == "disabled": raise SkillError("skill disabled")
            if not dry_test and s["status"] not in ("published", "monitored"): raise SkillError("skill not published")
            if idempotency_key:
                for e in self.execs.all():
                    if e.get("idempotency_key") == idempotency_key and e["skill_id"] == skill_id: return e, False
            if dry_test: v = dict(version=0, definition=s["definition"], permissions=s["permissions"])
            else:
                v = self.versions.get(f"{skill_id}:v{version or s['version']}")
                if not v: raise SkillError("version not found")
            needs_dev = any(x["action"] in DEVICE for x in walk(v["definition"]["steps"]))
            if needs_dev:
                if not device_id: raise SkillError("device_id required for desktop/browser actions")
                if not self.bridge or not self.bridge.is_online(device_id): raise SkillError("device offline")
            ex = self.execs.put(dict(skill_id=skill_id, skill_version=v["version"], requested_by=requested_by, device_id=device_id,
                idempotency_key=idempotency_key, dry_test=dry_test, definition_hash=def_hash(v["definition"]), started_at=now(),
                status="queued", steps=[], result=None, error_summary=None, _inputs=None))
            self.cancel_flags[ex["id"]] = threading.Event()
            ex["_def"] = v; return ex, True

    def execute(self, skill_id, inputs=None, idempotency_key=None, requested_by="user", approvals=None, version=None,
                dry_test=False, device_id=None):
        ex, fresh = self.prepare(skill_id, inputs, idempotency_key, requested_by, version, dry_test, device_id)
        if not fresh: return ex
        return self._run(ex, inputs or {}, approvals or {})

    def enqueue(self, skill_id, inputs=None, idempotency_key=None, requested_by="user", approvals=None, version=None,
                dry_test=False, device_id=None):
        ex, fresh = self.prepare(skill_id, inputs, idempotency_key, requested_by, version, dry_test, device_id)
        if fresh: self.pool.submit(self._run, ex, inputs or {}, approvals or {})
        return {k: v for k, v in ex.items() if k != "_def"}

    def _run(self, ex, inputs, approvals):
        v = ex.pop("_def"); flag = self.cancel_flags[ex["id"]]
        vars_ = dict(inputs); hidden = {n for st in walk(v["definition"]["steps"])
                                       if st.get("params", {}).get("sensitive") for n in _PH.findall(str(st["params"]))}
        ctx = dict(ex=ex, flag=flag, v=v, approvals=approvals, budget=[0])
        ex["status"] = "running"; self.execs.put(ex); self.on_event({"type": "execution", "id": ex["id"], "status": "running"})
        self.audit.log(ex["requested_by"], "skill.execute", "execution", ex["id"], correlation_id=ex["id"])
        try:
            ok = self._seq(v["definition"]["steps"], vars_, ctx, "")
            ex["status"] = "cancelled" if flag.is_set() else ("completed" if ok else "failed")
        except Exception as e:
            ex["status"] = "failed"; ex["error_summary"] = f"engine error: {e}"
        finally:
            ex["completed_at"] = now()
            ex["result"] = {k: x for k, x in vars_.items() if k not in hidden and k not in (inputs if False else {})}
            ex["verification"] = "verified" if ex["status"] == "completed" and all(
                r["verification"] in ("passed", "n/a") for r in ex["steps"] if r["status"] != "skipped") else ex["status"]
            self.execs.put(ex); self.cancel_flags.pop(ex["id"], None)
            self.audit.log(ex["requested_by"], "skill.finish", "execution", ex["id"], ex["status"], ex["id"])
            self.on_event({"type": "execution", "id": ex["id"], "status": ex["status"], "verification": ex["verification"]})
        return ex

    def _seq(self, steps, vars_, ctx, prefix):
        ex, flag = ctx["ex"], ctx["flag"]
        for step in steps:
            if flag.is_set(): return False
            if step["action"] == "repeat":
                for i in range(step["count"]):
                    vars_["i"] = i
                    if not self._seq(step["steps"], vars_, ctx, f"{prefix}{step['id']}[{i}]."): return False
                continue
            ctx["budget"][0] += 1
            if ctx["budget"][0] > MAX_TOTAL_RUNS: raise SkillError("execution step budget exceeded")
            rec = self._step(step, len(ex["steps"]) + 1, vars_, ctx, prefix)
            ex["steps"].append(rec); self.execs.put(ex)
            self.on_event({"type": "step", "execution_id": ex["id"], "step": rec["id"], "status": rec["status"]})
            if rec["status"] in ("ok", "skipped"): continue
            if rec["status"] == "cancelled": return False
            if step.get("on_failure", "abort") == "abort":
                ex["error_summary"] = f"step {rec['id']}: {rec['error']}"; return False
        return True

    def _fmt(self, v, vars_):
        return _PH.sub(lambda m: str(vars_.get(m.group(1), m.group(0))), v) if isinstance(v, str) else v

    def _resources(self, action, p):
        if action in ("file.move", "file.copy", "dfile.move", "dfile.copy"): return [p.get("src"), p.get("dst")]
        if action.startswith("browser."): return [p.get("url") or p.get("domain")]
        if action in ("app.open", "ui.click", "ui.type", "ui.read", "ui.wait", "vision.click"): return [p.get("app")]
        if action in ("cmd.run",): return [p.get("cwd")]
        if action == "vscode.open": return [p.get("path")]
        if action in ("proc.list", "proc.stop"): return [None]
        if action == "screenshot": return [p.get("app")] if p.get("app") else [None]
        return [p.get("path") or p.get("src")]

    def _step(self, step, n, vars_, ctx, prefix):
        ex, flag, v = ctx["ex"], ctx["flag"], ctx["v"]
        rec = dict(step_number=n, id=prefix + step["id"], action=step["action"], status="ok", error=None, verification="n/a",
                   attempts=0, expected=step.get("expected"), started_at=now())
        cond = step.get("when")
        if cond and vars_.get(cond["var"]) != cond.get("equals"): rec["status"] = "skipped"; return rec
        for i in range(1 + int(step.get("retries", 0))):
            if flag.is_set(): rec.update(status="cancelled", error="cancelled"); return rec
            rec["attempts"] = i + 1
            try:
                p = {k: self._fmt(x, vars_) for k, x in step.get("params", {}).items()}
                a = step["action"]
                perm_ok = (not v["permissions"]) or a in v["permissions"] or a in ("var.set", "assert")
                res_list = self._resources(a, p)
                for extra in res_list[1:]:     # secondary resources (e.g. destination): scope only
                    why = self.authz.scope_violation(a, extra)
                    if why: rec.update(status="denied", error=why); return rec
                for res in res_list[:1]:
                    d = self.authz.check(a, res, actor=f"skill:{ex['id']}", skill_allows=perm_ok,
                                         approval_id=ctx["approvals"].get(step["id"]), reversible=a not in ("file.delete", "dfile.delete"),
                                         risk=(classify_command(p.get("argv"))[0] if a == "cmd.run" else None))
                    if not d.allowed:
                        rec.update(status="denied", error=d.reason, approval_id=d.approval_id); return rec  # denials are never retried
                self._do(a, p, vars_, step, ex)
                if step.get("verify"):
                    rec["verification"] = "passed" if self._verify(step["verify"], vars_, ex) else "failed"
                    if rec["verification"] == "failed": raise RuntimeError("verification failed")
                rec.update(status="ok", error=None, completed_at=now()); return rec
            except Exception as e:
                rec.update(status="failed", error=str(e)[:500])
                if step.get("recovery") and i < int(step.get("retries", 0)):   # recovery actions between attempts
                    self._seq(step["recovery"], vars_, ctx, rec["id"] + ".recovery.")
                time.sleep(step.get("backoff", 0))
        return rec

    def _dev(self, ex, action, p, step):
        r = self.bridge.execute(ex["device_id"], action, p, float(step.get("timeout", 30)))
        if not r.get("ok"): raise RuntimeError(r.get("error") or "device action failed")
        return r.get("data")

    def _do(self, action, p, vars_, step, ex):
        if action in DEVICE:
            data = self._dev(ex, action, p, step)
            if step.get("save_as"): vars_[step["save_as"]] = data
            return
        if action == "file.exists": vars_[step.get("save_as", "exists")] = Path(p["path"]).exists()
        elif action == "file.write": Path(p["path"]).write_text(p.get("content", ""))
        elif action == "file.move":
            if Path(p["dst"]).exists(): raise RuntimeError("destination exists")
            shutil.move(p["src"], p["dst"])
        elif action == "file.copy":
            if Path(p["dst"]).exists(): raise RuntimeError("destination exists")
            shutil.copy2(p["src"], p["dst"])
        elif action == "file.delete": Path(p["path"]).unlink()
        elif action == "var.set": vars_[p["name"]] = p["value"]
        elif action == "assert":
            if not p.get("condition_var") or not vars_.get(p["condition_var"]): raise RuntimeError("assertion failed")

    def _verify(self, v, vars_, ex):
        t = v["type"]
        if t == "device":
            p = {k: self._fmt(x, vars_) for k, x in v.get("params", {}).items()}
            r = self.bridge.execute(ex["device_id"], "verify:" + v["check"], p, float(v.get("timeout", 15)))
            return bool(r.get("ok") and r.get("data"))
        path = self._fmt(v.get("path", ""), vars_)
        if t == "file_exists": return Path(path).exists()
        if t == "file_missing": return not Path(path).exists()
        if t == "file_contains": return Path(path).exists() and v["text"] in Path(path).read_text()
        if t == "var_equals": return vars_.get(v["var"]) == v["value"]
        raise RuntimeError("unknown verification type")
