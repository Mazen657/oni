"""Tool registry: every tool call is validated, authorized (outside the model), approval-gated, size-limited and audited."""
import hashlib, json
from dataclasses import dataclass, field
from typing import Callable
from .authz import AuthorizationService, classify_command
from .db import Audit
from .security import redact, quote_untrusted

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
MAX_RESULT = 20000

@dataclass
class Tool:
    name: str; description: str; args: dict          # arg -> "type" or "type?" (optional)
    handler: Callable; action: str                   # authorization action
    resource: Callable = lambda a: None              # resource for scope checks
    risk: Callable = None                            # optional dynamic risk (args -> (risk, reason))
    untrusted: bool = False                          # output comes from outside (web page, mail, another AI) -> quoted as data
    reversible: bool = True; side_effect: bool = False; device: bool = False

def call_key(name, args): return hashlib.sha256((name + json.dumps(args, sort_keys=True, default=str)).encode()).hexdigest()[:20]
_SECRET_KEYS = ("password", "secret", "token", "key", "value", "content", "text")
def redact_args(a):
    out = {}
    for k, v in (a or {}).items():
        if any(x in k.lower() for x in _SECRET_KEYS) and isinstance(v, str): out[k] = f"<{len(v)} chars>"
        elif isinstance(v, str): out[k] = redact(v)[:200]
        else: out[k] = v if len(json.dumps(v, default=str)) < 300 else "<large>"
    return out

class ToolRegistry:
    def __init__(self, authz: AuthorizationService, audit: Audit):
        self.tools: dict[str, Tool] = {}; self.authz, self.audit = authz, audit; self.device_picker = lambda: None
    def register(self, t: Tool): self.tools[t.name] = t; return t
    def unregister(self, prefix: str | None = None):
        for name in list(self.tools):
            if prefix is None or name.startswith(prefix):
                del self.tools[name]
    def specs(self, allowed=None):
        return [{"name": t.name, "description": t.description, "args": t.args} for t in self.tools.values() if allowed is None or t.name in allowed]

    def _validate(self, t: Tool, args):
        if not isinstance(args, dict): raise ValueError("args must be an object")
        for k, ty in t.args.items():
            opt = ty.endswith("?"); ty = ty.rstrip("?")
            if k not in args or args[k] is None:
                if opt: continue
                raise ValueError(f"missing argument '{k}'")
            if ty == "number" and isinstance(args[k], bool) or not isinstance(args[k], TYPES[ty]) or (ty == "integer" and isinstance(args[k], bool)):
                raise ValueError(f"argument '{k}' must be {ty}")
        extra = set(args) - set(k for k in t.args)
        if extra: raise ValueError(f"unknown arguments: {sorted(extra)}")

    def call(self, name, args, ctx: dict) -> dict:
        t = self.tools.get(name); actor = f"goal:{ctx.get('goal_id', '-')}"
        if not t or (ctx.get("allowed") is not None and name not in ctx["allowed"]):
            return {"status": "error", "error": f"unknown or unavailable tool '{name}'"}
        try: self._validate(t, args)
        except ValueError as e: return {"status": "error", "error": str(e)}
        key = call_key(name, args); risk = None
        try:
            action = t.action; res = t.resource(args)
            if t.risk: risk, why = t.risk(args)
            if t.device and not ctx.get("device_id"):
                ctx["device_id"] = self.device_picker()
                if not ctx["device_id"]: return {"status": "error", "error": "no desktop device is connected"}
            d = self.authz.check(action, res, actor=actor, approval_id=(ctx.get("approvals") or {}).get(key), reversible=t.reversible, risk=risk)
        except Exception as e: return {"status": "error", "error": f"authorization error: {e}"}
        if not d.allowed:
            if d.needs_approval:
                a = self.authz.approvals.get(d.approval_id); a.update(summary=f"{name} {json.dumps(redact_args(args))}", tool=name, goal_id=ctx.get("goal_id"), call_key=key); self.authz.approvals.put(a)
                return {"status": "approval_required", "approval_id": d.approval_id, "call_key": key, "reason": d.reason}
            return {"status": "denied", "error": d.reason}
        self.audit.log(actor, "tool." + name, "tool", key, "start", ctx.get("goal_id", ""), json.dumps(redact_args(args))[:500])
        try: out = t.handler(args, ctx)
        except Exception as e:
            self.audit.log(actor, "tool." + name, "tool", key, "error", ctx.get("goal_id", ""), str(e)[:300]); return {"status": "error", "error": str(e)[:500]}
        s = out if isinstance(out, str) else json.dumps(out, default=str)
        if len(s) > MAX_RESULT: s = s[:MAX_RESULT] + f"\n...[truncated {len(s) - MAX_RESULT} chars]"
        self.audit.log(actor, "tool." + name, "tool", key, "ok", ctx.get("goal_id", ""))
        return {"status": "ok", "result": quote_untrusted(s, name) if t.untrusted else s, "untrusted": t.untrusted}
