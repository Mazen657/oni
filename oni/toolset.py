"""The concrete tools ONI's agents can call. Each is mapped to an authorization action; none bypasses authz."""
import json, os
from pathlib import Path
from .tools import Tool, ToolRegistry
from .authz import classify_command
from .aimon import classify as aimon_classify

class Services:
    """Plain container wired by the app (tasks, planner, memory, router, authz, hub, bus, mail, agents, tracker, goals, workspace...)."""
    def __init__(self, **kw): self.__dict__.update(kw)

def build_tools(reg: ToolRegistry, S: Services):
    R = reg.register
    def dev(ctx, action, params, timeout=30):
        r = S.hub.execute(ctx["device_id"], action, params, timeout)
        if not r.get("ok"): raise RuntimeError(r.get("error") or "device action failed")
        return r.get("data")
    reg.device_picker = lambda: next((d["id"] for d in S.devices.devices.all() if d["kind"] == "desktop" and S.hub.is_online(d["id"])), None)
    ws = lambda: S.workspace
    def safe(path):
        p = Path(path); p = p if p.is_absolute() else Path(ws()) / p
        return str(p)

    # ---- planning / tasks / memory / notifications
    R(Tool("task.create", "Create a task in ONI.", {"title": "string", "priority": "integer?", "deadline": "string?"}, lambda a, c: S.tasks.create_task(a["title"], None, priority=a.get("priority", 3), deadline=a.get("deadline"), source="agent", status="ready"), "task.modify"))
    R(Tool("task.list", "List ONI tasks (optional status filter).", {"status": "string?"}, lambda a, c: [{"id": t["id"], "title": t["title"], "status": t["status"], "deadline": t["deadline"]} for t in S.tasks.tasks.all() if not a.get("status") or t["status"] == a["status"]][:50], "task.read"))
    R(Tool("task.complete", "Mark a task completed.", {"id": "string"}, lambda a, c: S.tasks.complete(a["id"]), "task.modify"))
    R(Tool("plan.recommend", "Which task should the user do next, and why.", {}, lambda a, c: S.planner.recommend()["explanation"], "plan.generate"))
    R(Tool("memory.search", "Search ONI's memory.", {"query": "string"}, lambda a, c: [m["content"] for m in S.memory.search(a["query"], 5)], "memory.read"))
    R(Tool("memory.add", "Remember a fact (stored as INFERRED, never as confirmed).", {"content": "string"}, lambda a, c: S.memory.add("episodic", a["content"], source="agent", confidence="inferred")["id"], "memory.write"))
    R(Tool("notify.send", "Send the user a notification.", {"title": "string", "body": "string", "priority": "string?"},
           lambda a, c: "notification sent" if S.bus.notify(f"agent:{c.get('goal_id')}:{a['title'][:40]}:{__import__('time').time():.0f}", a["title"], a["body"], a.get("priority", "normal")) else "notification suppressed (duplicate)", "notify.send"))
    # ---- server workspace files
    R(Tool("fs.read", "Read a text file in ONI's workspace. Paths are relative to the workspace root.", {"path": "string"}, lambda a, c: Path(safe(a["path"])).read_text(errors="replace")[:100000], "file.read", lambda a: safe(a["path"])))
    R(Tool("fs.write", "Write a text file in ONI's workspace. Paths are relative to the workspace root.", {"path": "string", "content": "string"}, lambda a, c: (Path(safe(a["path"])).parent.mkdir(parents=True, exist_ok=True), Path(safe(a["path"])).write_text(a["content"]), "written")[2], "file.write", lambda a: safe(a["path"]), side_effect=True))
    R(Tool("fs.list", "List a folder in ONI's workspace. Paths are relative to the workspace root; use '.' for the root.", {"path": "string?"}, lambda a, c: sorted(os.listdir(safe(a.get("path", ".")))), "file.list", lambda a: safe(a.get("path", "."))))
    # ---- other AIs / agents
    R(Tool("ai.ask", "Send a message to a named persistent AI conversation (any provider) and get the reply. History is preserved.",
           {"conversation": "string", "prompt": "string", "provider": "string?", "sensitive": "boolean?"},
           lambda a, c: S.agents.ask(a["conversation"], a["prompt"], a.get("provider"), bool(a.get("sensitive", c.get("sensitive", False))))["text"], "ai.ask", untrusted=True))
    R(Tool("agents.delegate", "Delegate a sub-task to a role agent (researcher, coder, reviewer, monitor). Returns its summary.", {"role": "string", "task": "string"},
           lambda a, c: S.agents.delegate(a["role"], a["task"], c, sensitive=bool(c.get("sensitive"))), "agents.delegate", untrusted=True))
    R(Tool("agents.message", "Leave a message (and optional file paths) in another agent's mailbox.", {"to": "string", "content": "string", "files": "array?"},
           lambda a, c: S.agents.send(f"goal:{c.get('goal_id')}", a["to"], a["content"], a.get("files")), "agents.message"))
    R(Tool("agents.inbox", "Read and clear this agent's mailbox.", {"name": "string"}, lambda a, c: S.agents.receive(a["name"]), "agents.message", untrusted=True))
    R(Tool("human.ask", "Ask the user a question or for a decision; the goal pauses until they answer.", {"question": "string"}, lambda a, c: "asked", "human.ask"))
    R(Tool("wait.sleep", "Pause this goal for N minutes (1-720) and resume later, e.g. to wait for an external process.", {"minutes": "integer"}, lambda a, c: "sleeping", "wait.sleep"))
    # ---- mail
    R(Tool("mail.search", "Search stored email metadata/summaries.", {"query": "string?", "important_only": "boolean?", "limit": "integer?"},
           lambda a, c: S.mail.search(a.get("query"), bool(a.get("important_only")), a.get("limit", 10)), "mail.read", untrusted=True))
    R(Tool("mail.summarize", "AI summary of one stored email (local model only).", {"id": "string"}, lambda a, c: S.mail.summarize(a["id"]), "mail.read", untrusted=True))
    # ---- device: browser
    def D(name, desc, args, action, resource, **kw): R(Tool(name, desc, args, (lambda n: lambda a, c: dev(c, n, a, 60))(action), action, resource, device=True, **kw))
    dom = lambda a: a.get("url") or a.get("domain")
    D("browser.goto", "Open a URL (domain must be allow-listed).", {"url": "string", "domain": "string"}, "browser.goto", dom)
    D("browser.snapshot", "Full-page snapshot: visible text, headings, buttons, alerts, inputs, code blocks, chat messages.", {"domain": "string"}, "browser.snapshot", dom, untrusted=True)
    D("browser.extract", "Structured extraction: spec maps names to CSS selectors or {selector, attr, all}.", {"domain": "string", "spec": "object"}, "browser.extract", dom, untrusted=True)
    D("browser.wait_text", "Wait until text appears on the page.", {"domain": "string", "text": "string", "timeout": "integer?"}, "browser.wait_text", dom)
    D("browser.click", "Click an element by CSS selector.", {"domain": "string", "selector": "string"}, "browser.click", dom, side_effect=True)
    D("browser.fill", "Type text into a field by CSS selector (not for passwords).", {"domain": "string", "selector": "string", "value": "string"}, "browser.fill", dom, side_effect=True)
    D("browser.upload", "Upload a local file through a file input.", {"domain": "string", "selector": "string", "path": "string"}, "browser.upload", dom, side_effect=True)
    D("browser.download", "Click a download link and save the file.", {"domain": "string", "selector": "string", "save_as": "string"}, "browser.download", dom, side_effect=True)
    # ---- device: files, apps, commands
    D("dfile.read", "Read a file on the user's PC (allowed folders only).", {"path": "string"}, "dfile.read", lambda a: a["path"], untrusted=True)
    D("dfile.write", "Write a file on the user's PC (allowed folders only).", {"path": "string", "content": "string"}, "dfile.write", lambda a: a["path"], side_effect=True)
    D("dfile.exists", "Does a path exist on the PC?", {"path": "string"}, "dfile.exists", lambda a: a["path"])
    D("app.open", "Open an allow-listed application.", {"app": "string"}, "app.open", lambda a: a["app"], side_effect=True)
    D("vscode.open", "Open a file or folder in VS Code.", {"path": "string", "line": "integer?"}, "vscode.open", lambda a: a["path"], side_effect=True)
    R(Tool("cmd.run", "Run a command (argv list, no shell) in a project folder. Risk is classified from the command; unknown or dangerous commands need approval or are refused.",
           {"argv": "array", "cwd": "string", "timeout": "integer?"}, lambda a, c: dev(c, "cmd.run", a, min(a.get("timeout", 120), 900) + 10), "cmd.run", lambda a: a["cwd"],
           risk=lambda a: classify_command(a["argv"]), untrusted=True, side_effect=True, device=True))
    D("proc.list", "List running processes.", {}, "proc.list", lambda a: None)
    D("proc.stop", "Stop a process started by ONI (others need explicit approval).", {"pid": "integer", "any": "boolean?"}, "proc.stop", lambda a: None, side_effect=True)
    # ---- AI-session supervision
    def inspect(a, c):
        snap = dev(c, "browser.snapshot", {"domain": a["domain"]}, 60)
        res = S.tracker.observe(a.get("session", a["domain"]), snap, S.aimon_rules())
        res["stage"]["last_message_tail"] = res["stage"]["last_message_tail"]
        return res
    R(Tool("ai_session.inspect", "Inspect an AI chat session open in the browser (e.g. claude.ai): state (working/waiting_input/awaiting permission/error/limit/complete/stalled), stage, idle time, evidence.",
           {"domain": "string", "session": "string?"}, inspect, "browser.snapshot", lambda a: a["domain"], untrusted=True, device=True))
    return reg
