"""User-configurable notification rules: event types, conditions, thresholds, schedules, quiet hours, priorities, cooldowns, channels
(in-app, ntfy push, webhook), persistent event history and a held-queue for quiet hours."""
import fnmatch, json, re
from datetime import datetime, timedelta, timezone
import httpx
from .db import Database, Repo, now, new_id

PRIORITIES = ["low", "normal", "high", "urgent"]
OPS = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "gt": lambda a, b: a > b, "gte": lambda a, b: a >= b, "lt": lambda a, b: a < b, "lte": lambda a, b: a <= b,
       "contains": lambda a, b: str(b).lower() in str(a).lower(), "in": lambda a, b: a in b, "regex": lambda a, b: re.search(b, str(a), re.I) is not None}
LEGACY = {"TASK_OVERDUE": "task.overdue", "DEADLINE_APPROACHING": "deadline.approaching", "DESKTOP_DISCONNECTED": "device.disconnected", "DESKTOP_CONNECTED": "device.connected",
          "SKILL_EXECUTION_FAILED": "skill.failed", "WORKFLOW_PATTERN_DETECTED": "pattern.detected", "EMERGENCY_STOP": "emergency.stop"}
DEFAULT_RULES = [
    dict(name="Goal needs your approval", event_types=["goal.waiting_approval"], priority="high", channels=["inapp", "push"], title="ONI needs approval", body="A goal is waiting for your approval."),
    dict(name="Goal failed", event_types=["goal.failed"], priority="high", channels=["inapp", "push"], title="Goal failed", body="{payload.text}: {payload.error}"),
    dict(name="Goal completed", event_types=["goal.completed"], priority="normal", channels=["inapp", "push"], title="Goal completed", body="{payload.text}"),
    dict(name="Claude / AI usage limit reached", event_types=["ai.limit_reached"], priority="high", channels=["inapp", "push"], title="AI usage limit reached", body="{payload.provider}{payload.session} — resets: {payload.limit_reset_hint}"),
    dict(name="AI quota at 80%+", event_types=["ai.quota_threshold"], conditions=[{"field": "payload.percent", "op": "gte", "value": 80}], priority="high", channels=["inapp", "push"], title="AI quota", body="{payload.provider} used {payload.percent}% of budget"),
    dict(name="AI session finished", event_types=["ai.session_complete"], priority="normal", channels=["inapp", "push"], title="AI session complete", body="{payload.session}: {payload.evidence}"),
    dict(name="AI session error or stalled", event_types=["ai.session_error", "ai.stalled"], priority="high", channels=["inapp", "push"], title="AI session problem", body="{payload.session}: {payload.evidence}"),
    dict(name="Important email", event_types=["mail.important"], priority="high", channels=["inapp", "push"], title="Important email", body="{payload.from}: {payload.subject}"),
    dict(name="Deadline in an email", event_types=["mail.deadline"], priority="high", channels=["inapp"], title="Deadline mentioned", body="{payload.subject} — {payload.deadlines}"),
    dict(name="Task overdue (push)", event_types=["task.overdue"], priority="high", channels=["push"], title="Task overdue", body="{payload.title}"),
    dict(name="Desktop disconnected", event_types=["device.disconnected"], priority="low", channels=["inapp"], title="Desktop disconnected", body="The desktop agent went offline."),
    dict(name="Server unhealthy", event_types=["server.status"], conditions=[{"field": "payload.ok", "op": "eq", "value": False}], priority="urgent", channels=["inapp", "push"], title="ONI server problem", body="{payload.problems}"),
    dict(name="Long-running work", event_types=["goal.long_running"], conditions=[{"field": "payload.minutes", "op": "gte", "value": 60}], priority="normal", channels=["inapp"], title="Goal still running", body="{payload.text} — {payload.minutes} min", cooldown_minutes=60),
]

def _get(d, path):
    for part in path.split("."):
        if isinstance(d, dict) and part in d: d = d[part]
        else: return None
    return d
def render(t, ctx): return re.sub(r"\{([\w.]+)\}", lambda m: "" if _get(ctx, m.group(1)) is None else str(_get(ctx, m.group(1))), t or "")
def _hm(s): h, m = s.split(":"); return int(h) * 60 + int(m)
def in_window(start, end, minutes):          # supports windows crossing midnight
    a, b = _hm(start), _hm(end)
    return a <= minutes < b if a <= b else (minutes >= a or minutes < b)

class NotificationCenter:
    def __init__(self, db: Database, bus, secrets=None, clock=None, http=None):
        self.rules, self.events, self.held, self.settings = Repo(db, "rules"), Repo(db, "events"), Repo(db, "held"), Repo(db, "settings")
        self.bus, self.secrets, self.http = bus, secrets, http or httpx
        self.clock = clock or (lambda: datetime.now(timezone.utc)); self.recent: dict = {}
        if not self.settings.get("rules_seeded"):
            for r in DEFAULT_RULES: self.save_rule(r)
            self.settings.put({"id": "rules_seeded", "v": True})

    # ---- config
    def config(self): return {"quiet_start": None, "quiet_end": None, "tz_offset_minutes": 0, "override_urgent": True, "ntfy": {}, "webhook": {}, **(self.settings.get("notify_config") or {})}
    def set_config(self, **kw):
        c = self.config(); tok = (kw.get("ntfy") or {}).pop("token", None)
        if tok and self.secrets: self.secrets.set("ntfy:token", tok)
        c.update({k: v for k, v in kw.items() if k in c}); self.settings.put({"id": "notify_config", **c}); return self.public_config()
    def public_config(self):
        c = self.config(); c["ntfy"] = {**c["ntfy"], "token_set": bool(self.secrets and self.secrets.get("ntfy:token"))}; c.pop("id", None); return c

    def save_rule(self, r):
        r = dict(r)
        if r.get("priority", "normal") not in PRIORITIES: raise ValueError("bad priority")
        for c in r.get("conditions", []):
            if c.get("op") not in OPS: raise ValueError(f"bad operator {c.get('op')}")
            if c["op"] == "regex": re.compile(c["value"])
        for ch in r.get("channels", ["inapp"]):
            if ch not in ("inapp", "push", "webhook"): raise ValueError(f"unknown channel {ch}")
        r.setdefault("enabled", True); r.setdefault("conditions", []); r.setdefault("channels", ["inapp"]); r.setdefault("priority", "normal")
        r.setdefault("threshold", None); r.setdefault("schedule", None); r.setdefault("cooldown_minutes", 0); r.setdefault("quiet_hours", True)
        return self.rules.put(r)

    # ---- event intake
    def handle(self, name, payload=None, ref=None):
        name = LEGACY.get(name, name); payload = payload or {}; ref = ref or self.clock()
        ev = self.events.put({"name": name, "payload": json.loads(json.dumps(payload, default=str)), "at": ref.isoformat()}); out = []
        for r in self.rules.all():
            if not r["enabled"] or not any(fnmatch.fnmatch(name, p) for p in r["event_types"]): continue
            ctx = {"event": name, "payload": ev["payload"]}
            if not all(OPS[c["op"]](_get(ctx, c["field"]), c["value"]) if _get(ctx, c["field"]) is not None else False for c in r["conditions"]): continue
            if r["threshold"] and not self._threshold(r, ref): continue
            if r["cooldown_minutes"] and (ref - self.recent.get(r["id"], datetime.min.replace(tzinfo=timezone.utc))).total_seconds() < r["cooldown_minutes"] * 60: continue
            n = self._dispatch(r, ev, ctx, ref); 
            if n is not None: self.recent[r["id"]] = ref; out.append(n)
        return out

    def _threshold(self, r, ref):
        t = r["threshold"]; since = ref - timedelta(minutes=t["window_minutes"])
        n = sum(1 for e in self.events.all() if any(fnmatch.fnmatch(e["name"], p) for p in r["event_types"]) and datetime.fromisoformat(e["at"]) >= since)
        return n >= t["count"]

    def _local_minutes(self, ref): l = ref + timedelta(minutes=self.config()["tz_offset_minutes"]); return l.weekday(), l.hour * 60 + l.minute
    def _hold_reason(self, r, ref):
        wd, mins = self._local_minutes(ref); c = self.config()
        if r["schedule"]:
            s = r["schedule"]
            if (s.get("days") and wd not in s["days"]) or not in_window(s.get("start", "00:00"), s.get("end", "23:59"), mins): return "outside schedule"
        if r["quiet_hours"] and c["quiet_start"] and c["quiet_end"] and in_window(c["quiet_start"], c["quiet_end"], mins):
            if not (c["override_urgent"] and r["priority"] == "urgent"): return "quiet hours"
        return None

    def _dispatch(self, r, ev, ctx, ref):
        title, body = render(r.get("title") or r["name"], ctx), render(r.get("body", ""), ctx)
        why = self._hold_reason(r, ref)
        if why: return self.held.put({"rule_id": r["id"], "event_id": ev["id"], "title": title, "body": body, "priority": r["priority"], "channels": r["channels"], "reason": why, "held_at": ref.isoformat(), "event": ev["name"]})
        return self._deliver(r["channels"], title, body, r["priority"], ev["name"], ev["payload"], f"rule:{r['id']}:{ev['id']}")

    def flush_held(self, ref=None):
        ref = ref or self.clock(); n = 0
        for h in self.held.all():
            r = self.rules.get(h["rule_id"])
            if r and not self._hold_reason(r, ref):
                self._deliver(h["channels"], h["title"], h["body"] + f" (held: {h['reason']})", h["priority"], h["event"], {}, f"held:{h['id']}"); self.held.delete(h["id"]); n += 1
            elif not r: self.held.delete(h["id"])
        return n

    # ---- channels
    def _deliver(self, channels, title, body, priority, event, payload, key):
        res = {}
        for ch in channels:
            try:
                if ch == "inapp": res[ch] = bool(self.bus.notify(key, title, body, priority))
                elif ch == "push": res[ch] = self._ntfy(title, body, priority)
                elif ch == "webhook": res[ch] = self._webhook(title, body, priority, event, payload)
            except Exception as e: res[ch] = f"error: {str(e)[:120]}"
        self.events.put({"name": "notification.delivered", "payload": {"title": title, "channels": res, "priority": priority}, "at": now()}); return res

    def _ntfy(self, title, body, priority):
        c = self.config()["ntfy"]
        if not c.get("server") or not c.get("topic"): return "not configured"
        h = {"Title": title.encode("utf-8").decode("latin-1", "ignore") or "ONI", "Priority": {"low": "2", "normal": "3", "high": "4", "urgent": "5"}[priority]}
        tok = self.secrets.get("ntfy:token") if self.secrets else None
        if tok: h["Authorization"] = f"Bearer {tok}"
        r = self.http.post(c["server"].rstrip("/") + "/" + c["topic"], content=body.encode("utf-8"), headers=h, timeout=10); r.raise_for_status(); return True
    def _webhook(self, title, body, priority, event, payload):
        u = self.config()["webhook"].get("url")
        if not u: return "not configured"
        if not u.startswith(("http://", "https://")): raise ValueError("webhook must be http(s)")
        r = self.http.post(u, json={"title": title, "body": body, "priority": priority, "event": event, "payload": payload}, timeout=10); r.raise_for_status(); return True

    def history(self, name=None, since=None, limit=200):
        ev = [e for e in self.events.all() if (not name or fnmatch.fnmatch(e["name"], name)) and (not since or e["at"] >= since)]
        return sorted(ev, key=lambda e: e["at"], reverse=True)[:limit]
