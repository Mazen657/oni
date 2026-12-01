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
        if action.startswith("dfile.") and not self._in_device_scope(resource or ""): return "device path outside allowed scope"
        if action in ("app.open", "ui.click", "ui.type", "ui.read", "ui.wait", "vision.click") and \
                str(resource or "").lower() not in [a.lower() for a in self.policy.allowed_apps]:
            return "application not in allowlist"
        if action.startswith("browser.") and not self._domain_ok(resource): return "domain not in allowlist"
        return None

    def check(self, action, resource=None, actor="agent", skill_allows=True, approval_id=None, reversible=True) -> Decision:
        risk = self.risk_of(action)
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
