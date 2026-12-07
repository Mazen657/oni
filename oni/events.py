"""Event bus with persistent notification dedup and a persistent daily-briefing trigger."""
from datetime import datetime, timezone, timedelta
from .db import Database, Repo, now
from .tasks import TaskService
from .planning import Planner

class EventBus:
    def __init__(self, db: Database, tasks: TaskService, planner: Planner, min_interval_minutes=60, sink=None):
        self.sink = sink or (lambda e: None); self.center = None
        self.notes, self.kv = Repo(db, "notifications"), Repo(db, "kv")
        self.tasks, self.planner, self.interval = tasks, planner, min_interval_minutes
        self.handlers = {}

    def on(self, event, fn): self.handlers.setdefault(event, []).append(fn)
    def emit(self, event, payload=None):
        self.sink({"type": "event", "name": event, "payload": payload or {}})
        if self.center:
            try: self.center.handle(event, payload or {})      # user-configured notification rules
            except Exception: pass
        for fn in self.handlers.get(event, []): fn(payload or {})

    def notify(self, dedup_key, title, body, priority="normal", ref=None):
        """Deduplicated: same key within the interval is suppressed. State is persisted, so it survives restart."""
        ref = ref or datetime.now(timezone.utc)
        for n in self.notes.all():
            if n["dedup_key"] == dedup_key and datetime.fromisoformat(n["created_at"]) > ref - timedelta(minutes=self.interval):
                return None
        n = self.notes.put(dict(dedup_key=dedup_key, title=title, body=body, priority=priority, status="pending", created_at=ref.isoformat()))
        self.sink({"type": "notification", **n}); return n

    def scan(self, ref=None):
        ref = ref or datetime.now(timezone.utc); out = []
        for t in self.tasks.overdue(ref):
            n = self.notify(f"overdue:{t['id']}", "Task overdue", t["title"], "high", ref)
            if n: out.append(n); self.emit("TASK_OVERDUE", t)
        for t in self.tasks.tasks.all():
            if t["deadline"] and t["status"] not in ("completed", "cancelled"):
                dl = datetime.fromisoformat(t["deadline"]); dl = dl if dl.tzinfo else dl.replace(tzinfo=timezone.utc)
                if ref <= dl <= ref + timedelta(hours=48):
                    n = self.notify(f"soon:{t['id']}", "Deadline approaching", t["title"], "normal", ref)
                    if n: out.append(n); self.emit("DEADLINE_APPROACHING", t)
        return out

    def daily_briefing(self, ref=None):
        ref = ref or datetime.now(timezone.utc)
        plan = self.planner.daily_plan(ref=ref); over = self.tasks.overdue(ref)
        body = f"{len(plan['plan'])} planned, {len(over)} overdue. First: " + (plan["plan"][0]["task"] if plan["plan"] else "none")
        return self.notify(f"briefing:{ref.date()}", "Daily briefing", body, "normal", ref)
