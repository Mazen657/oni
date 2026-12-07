"""Multi-agent layer: persistent named AI conversations (any provider, full history), mailboxes, delegation to role agents."""
import json
from .db import Repo, now

ROLES = {
    "researcher": ("You research on the web and in files and report findings with evidence. You never modify files.",
                   {"browser.goto", "browser.extract", "browser.snapshot", "browser.wait_text", "fs.read", "fs.list", "dfile.read", "memory.search", "ai.ask", "human.ask"}),
    "coder": ("You are a careful software engineer: inspect, edit, run tests, fix, repeat. Keep changes small and verify with tests.",
              {"fs.read", "fs.write", "fs.list", "dfile.read", "dfile.write", "dfile.exists", "cmd.run", "vscode.open", "proc.list", "human.ask", "ai.ask"}),
    "reviewer": ("You review work critically against the stated requirements and report concrete problems.",
                 {"fs.read", "fs.list", "dfile.read", "cmd.run", "browser.snapshot", "browser.extract", "ai.ask"}),
    "monitor": ("You observe an AI session or process and report its exact state and what should happen next.",
                {"ai_session.inspect", "browser.snapshot", "browser.extract", "wait.sleep", "notify.send", "human.ask"}),
}

class AgentHub:
    def __init__(self, db, router, audit):
        self.convs, self.kv, self.router, self.audit = Repo(db, "conversations"), Repo(db, "kv"), router, audit
        self.loop = None        # set by the app (AgentLoop) so delegation can run nested loops

    # ---- persistent conversations with any provider (history is sent every turn)
    def ask(self, name, prompt, provider=None, sensitive=False, system="", max_history=40, complexity=None):
        cid = f"agentconv:{name}"
        c = self.convs.get(cid) or {"id": cid, "name": name, "messages": [], "provider": provider, "created_at": now()}
        sensitive = bool(sensitive or c.get("sensitive") or any(m.get("sensitive") for m in c["messages"]))
        c["messages"].append({"role": "user", "content": prompt, "at": now(), "sensitive": sensitive})
        c["sensitive"] = sensitive
        hist = [{"role": m["role"], "content": m["content"]} for m in c["messages"]][-max_history:]
        if hist and hist[0]["role"] != "user": hist = hist[1:]
        r = self.router.chat(hist, system or "You are a collaborating AI agent working with ONI.", sensitive=sensitive, complexity=complexity,
                             allow_offline=False, prefer=provider or c.get("provider"))
        c["messages"].append({"role": "assistant", "content": r["text"], "at": now(), "provider": r["provider"], "sensitive": sensitive}); c["updated_at"] = now()
        self.convs.put(c); self.audit.log("agent", "ai.ask", "conversation", cid, r["provider"]); return r

    def history(self, name): return (self.convs.get(f"agentconv:{name}") or {}).get("messages", [])

    # ---- mailboxes (messages + file paths exchanged between agents)
    def send(self, frm, to, content, files=None):
        box = self.kv.get(f"mbox:{to}") or {"id": f"mbox:{to}", "items": []}
        box["items"].append({"from": frm, "content": content, "files": files or [], "at": now()}); self.kv.put(box); return len(box["items"])
    def receive(self, name, clear=True):
        box = self.kv.get(f"mbox:{name}") or {"id": f"mbox:{name}", "items": []}; items = box["items"]
        if clear: box["items"] = []; self.kv.put(box)
        return items

    # ---- delegation: a role agent runs its own tool loop with a restricted tool set
    def delegate(self, role, task, ctx, max_iters=8, sensitive=False):
        if role not in ROLES: raise ValueError(f"unknown agent role '{role}' (have: {sorted(ROLES)})")
        depth = ctx.get("depth", 0)
        if depth >= 2: raise RuntimeError("delegation depth limit reached")
        prompt, allowed = ROLES[role]
        sensitive = bool(sensitive or ctx.get("sensitive"))
        sub = {k: v for k, v in ctx.items() if k in ("goal_id", "device_id", "approvals")}; sub.update(depth=depth + 1, trace=[], sensitive=sensitive)
        r = self.loop.run(task, sub, max_iters=max_iters, allowed=allowed - ({"agents.delegate"}), role_prompt=f"ROLE: {role}. {prompt}", sensitive=sensitive)
        self.audit.log("agent", "agents.delegate", "agent", role, r["status"])
        return {"status": r["status"], "summary": r["summary"], "role": role, "steps": len(r["trace"])}
