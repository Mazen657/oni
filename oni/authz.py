"""Authorization engine. Enforced OUTSIDE the LLM: a model can request, never grant."""
from dataclasses import dataclass, field
from pathlib import Path
from .db import Database, Repo, Audit, now, new_id
from datetime import datetime, timedelta, timezone
import ntpath
from urllib.parse import urlparse

RISK = {  # action -> category
    "task.read": "A", "plan.generate": "A", "file.exists": "A", "file.read": "A", "var.set": "A", "assert": "A",
    "file.write": "B", "file.move": "B", "file.copy": "B", "task.modify": "B", "download": "B",
    "message.send": "C", "email.send": "C", "publish": "C", "settings.change": "C", "file.delete": "C",
    "software.install": "C", "privileged.exec": "C",
    "app.open": "A", "ui.read": "A", "ui.wait": "A", "screenshot": "A", "browser.goto": "A", "browser.read": "A",
    "dfile.exists": "A", "dfile.read": "A", "ui.click": "B", "ui.type": "B", "vision.click": "B",
    "browser.click": "B", "browser.fill": "B", "browser.download": "B", "dfile.write": "B", "dfile.move": "B",
    "dfile.copy": "B", "dfile.delete": "C",
    "file.list": "A", "browser.extract": "A", "browser.snapshot": "A", "browser.wait_text": "A", "browser.screenshot": "A",
    "browser.upload": "B", "proc.list": "A", "proc.stop": "C", "vscode.open": "B", "cmd.run": "C",
    "ai.ask": "A", "notify.send": "A", "human.ask": "A", "wait.sleep": "A", "mail.read": "A", "memory.read": "A", "memory.write": "B",
    "agents.delegate": "A", "agents.message": "A", "task.read": "A",
    "payment": "D", "credential.change": "D", "security.modify": "D", "destructive.irreversible": "D",
}

@dataclass
class Policy:
    allowed_roots: list = field(default_factory=list)   # server filesystem scope
    device_roots: list = field(default_factory=list)    # Windows folders skills may touch on desktop devices
    allowed_apps: list = field(default_factory=list)    # process names the agent may drive
    allowed_domains: list = field(default_factory=list) # browser domains the agent may use
    allow_b_auto: bool = False                          # user-configured policy for category B
    paused: bool = False                                # emergency pause

@dataclass
class Decision:
    allowed: bool
    risk: str
    reason: str
    needs_approval: bool = False
    approval_id: str | None = None

class AuthorizationService:
    def __init__(self, db: Database, audit: Audit, policy: Policy | None = None):
        self.policy, self.audit, self.approvals = policy or Policy(), audit, Repo(db, "approvals")

    def risk_of(self, action: str) -> str:
        return RISK.get(action, "D")   # unknown actions are treated as critical (fail safe)

    def _in_scope(self, path: str) -> bool:
        p = Path(path).resolve()
        return any(p == Path(r).resolve() or Path(r).resolve() in p.parents for r in self.policy.allowed_roots)

    def _in_device_scope(self, path: str) -> bool:
        p = ntpath.normcase(ntpath.normpath(str(path)))
        for r in self.policy.device_roots:
            r = ntpath.normcase(ntpath.normpath(r))
            if p == r or p.startswith(r.rstrip("\\") + "\\"): return True
        return False

    @staticmethod
    def host_of(v: str) -> str:
        v = str(v or ""); h = urlparse(v if "://" in v else "//" + v).hostname or ""
        return h.lower()

    def _domain_ok(self, v) -> bool:
        h = self.host_of(v)
        return bool(h) and any(h == d.lower() or h.endswith("." + d.lower()) for d in self.policy.allowed_domains)

    def scope_violation(self, action, resource):
        """Returns a reason string if the resource is outside the allowed scope, else None."""
        if resource is not None and action.startswith("file.") and not self._in_scope(str(resource)):
            return "resource outside allowed scope"
        if (action.startswith("dfile.") or action in ("cmd.run", "vscode.open")) and not self._in_device_scope(resource or ""): return "device path outside allowed scope"
        if action in ("app.open", "ui.click", "ui.type", "ui.read", "ui.wait", "vision.click") and \
                str(resource or "").lower() not in [a.lower() for a in self.policy.allowed_apps]:
            return "application not in allowlist"
        if action.startswith("browser.") and not self._domain_ok(resource): return "domain not in allowlist"
        return None

    def check(self, action, resource=None, actor="agent", skill_allows=True, approval_id=None, reversible=True, risk=None) -> Decision:
        risk = risk or self.risk_of(action)
        def done(d):
            self.audit.log(actor, "authz." + action, "resource", str(resource or ""), "allow" if d.allowed else "deny", detail=d.reason)
            return d
        if self.policy.paused: return done(Decision(False, risk, "autonomous execution paused"))
        if not skill_allows: return done(Decision(False, risk, "skill lacks permission"))
        why = self.scope_violation(action, resource)
        if why: return done(Decision(False, risk, why))
        if risk == "D": return done(Decision(False, risk, "critical actions are never autonomous"))
        if risk == "A": return done(Decision(True, risk, "low risk"))
        if risk == "B" and self.policy.allow_b_auto and reversible:
            return done(Decision(True, risk, "category B allowed by policy"))
        if approval_id:
            a = self.approvals.get(approval_id)
            if (a and a["status"] == "approved" and a["action"] == action and a["resource"] == str(resource)
                    and a["expires_at"] > now()):
                return done(Decision(True, risk, "approved", approval_id=approval_id))
            return done(Decision(False, risk, "approval missing, rejected, mismatched or expired"))
        a = self.request_approval(action, resource, risk)
        return done(Decision(False, risk, "approval required", True, a["id"]))

    def request_approval(self, action, resource, risk, ttl_minutes=30):
        a = self.approvals.put(dict(action=action, resource=str(resource), risk_level=risk, status="pending",
                requested_at=now(), expires_at=(datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat(),
                approved_at=None))
        self.audit.log("agent", "approval.request", "approval", a["id"]); return a

    def resolve(self, approval_id, approve: bool):
        a = self.approvals.get(approval_id)
        if not a or a["status"] != "pending": raise ValueError("not pending")
        a["status"] = "approved" if approve else "rejected"; a["approved_at"] = now() if approve else None
        self.approvals.put(a); self.audit.log("user", "approval." + a["status"], "approval", approval_id); return a

    # emergency controls
    def pause(self): self.policy.paused = True; self.audit.log("user", "emergency.pause")
    def resume(self): self.policy.paused = False; self.audit.log("user", "emergency.resume")


# ---------------- command classification (used for cmd.run risk) ----------------
import os as _os, re as _re
_D_EXES = {"format", "diskpart", "shutdown", "reboot", "halt", "poweroff", "mkfs", "dd", "bcdedit", "vssadmin", "cipher", "takeown", "icacls", "net", "netsh",
           "sc", "reg", "regedit", "schtasks", "wmic", "chmod", "chown", "sudo", "su", "runas", "mimikatz", "nc", "ncat"}
_SHELLS = {"cmd", "powershell", "pwsh", "bash", "sh", "zsh", "wsl", "wscript", "cscript", "mshta"}
_B_EXES = {"git", "python", "python3", "py", "pytest", "node", "dotnet", "cargo", "go", "mvn", "gradle", "make", "tsc", "eslint", "prettier", "ruff", "mypy",
           "pylint", "black", "npm", "yarn", "pnpm", "npx", "flutter", "dart", "code", "pip", "pip3", "uv", "poetry"}
_A_EXES = {"ls", "dir", "type", "cat", "echo", "where", "which", "findstr", "grep", "head", "tail", "wc", "pwd", "whoami", "hostname", "tree", "more"}
_NEEDS_APPROVAL_SUB = {"git": {"push", "reset", "clean", "rebase", "remote", "config"}, "pip": {"install", "uninstall", "download"}, "pip3": {"install", "uninstall"},
                       "npm": {"install", "i", "add", "publish", "uninstall", "ci", "exec"}, "yarn": {"add", "install", "publish"}, "pnpm": {"add", "install", "publish"},
                       "npx": None, "cargo": {"install", "publish"}, "go": {"install", "get"}, "dotnet": {"nuget", "tool"}, "poetry": {"add", "install", "publish"}, "uv": {"pip", "add"}}
_ROOTS = {"/", "\\", "~", "*", "c:", "c:\\", "c:/"}

def classify_command(argv) -> tuple[str, str]:
    """Returns (risk letter, reason). Arguments are never run through a shell, so this classification is about argv only."""
    if not argv or not isinstance(argv, (list, tuple)) or not all(isinstance(a, str) for a in argv): return "D", "argv must be a non-empty list of strings"
    exe = _os.path.basename(argv[0]).lower(); exe = _re.sub(r"\.(exe|cmd|bat|com)$", "", exe); args = [a.lower() for a in argv[1:]]
    if exe in _D_EXES or exe.startswith("mkfs"): return "D", f"{exe} is a dangerous system command"
    if exe in ("rm", "del", "erase", "rmdir", "rd", "remove-item"):
        if any(a.strip("\"'") in _ROOTS or a.strip("\"'").endswith((":\\", ":/")) for a in args): return "D", "destructive operation on a root path"
        return "C", "file deletion requires approval"
    if exe in _SHELLS: return ("D" if any(k in " ".join(args) for k in ("-enc", "-encodedcommand", "invoke-expression", "iex ", "downloadstring", "rm -rf /", "format ")) else "C"), "shell interpreters need approval"
    if exe == "curl" or exe == "wget" or exe in ("ssh", "scp", "ftp", "telnet", "docker", "kubectl"): return "C", f"{exe} reaches outside the sandbox"
    if exe in _NEEDS_APPROVAL_SUB:
        subs = _NEEDS_APPROVAL_SUB[exe]
        if subs is None or (args and args[0] in subs) or (exe in ("pip", "pip3") and "install" in args) or (exe == "python" and args[:3] == ["-m", "pip", "install"]) or (exe in ("python", "python3", "py") and args[:2] == ["-m", "pip"] and "install" in args):
            return "C", f"{exe} {' '.join(args[:1])} installs or publishes software / rewrites history"
    if exe in ("python", "python3", "py") and args[:2] == ["-m", "pip"] and "install" in args: return "C", "pip install needs approval"
    if exe in ("python", "python3", "py"):
        if "-c" in args: return "C", "inline code evaluation needs approval"
        if "-m" in args:
            i = args.index("-m"); mod = args[i + 1] if i + 1 < len(args) else ""
            if mod not in ("pytest", "unittest", "compileall", "py_compile", "json.tool"): return "C", f"arbitrary module '{mod}' needs approval"
    if exe in ("node", "nodejs", "deno", "bun") and any(a in ("-e", "--eval", "-p", "--print") for a in args):
        return "C", "inline code evaluation needs approval"
    if exe in _A_EXES: return "A", "read-only"
    if exe in _B_EXES: return "B", "development tool in the project workspace"
    return "C", "unknown executable needs approval"
