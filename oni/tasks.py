"""Projects, tasks, dependencies (cycle-safe), status transitions."""
from datetime import datetime, timedelta, timezone
from .db import Database, Repo, Audit, now

STATUSES = {"inbox", "planned", "ready", "in_progress", "blocked", "waiting", "completed", "cancelled", "deferred"}
TERMINAL = {"completed", "cancelled"}
TRANSITIONS = {
    "inbox": STATUSES - {"inbox"}, "planned": STATUSES - {"planned"}, "ready": STATUSES - {"ready"},
    "in_progress": STATUSES - {"in_progress", "inbox"}, "blocked": STATUSES - {"blocked", "inbox"},
    "waiting": STATUSES - {"waiting", "inbox"}, "deferred": STATUSES - {"deferred", "inbox"},
    "completed": set(), "cancelled": set(),
}

class TaskError(ValueError): pass

class TaskService:
    def __init__(self, db: Database, audit: Audit):
        self.projects, self.tasks, self.audit = Repo(db, "projects"), Repo(db, "tasks"), audit

    def create_project(self, name, description="", priority=3, deadline=None, status="active"):
        if not 1 <= priority <= 5: raise TaskError("priority must be 1..5")
        p = self.projects.put(dict(name=name, description=description, priority=priority,
                                   deadline=deadline, status=status, created_at=now(), updated_at=now()))
        self.audit.log("system", "project.create", "project", p["id"]); return p

    def find_project(self, name):
        n = (name or "").strip().lower()
        for p in self.projects.all():
            if p["name"].lower() == n: return p
        return None

    def create_task(self, title, project_id=None, description="", priority=3, deadline=None,
                    estimated_duration=None, completion_criteria="", source="user", status="inbox", start_date=None, tags=None, recurrence=None):
        if recurrence not in (None, "daily", "weekly", "monthly"): raise TaskError("bad recurrence")
        if not title.strip(): raise TaskError("title required")
        if not 1 <= priority <= 5: raise TaskError("priority must be 1..5")
        if project_id and not self.projects.get(project_id): raise TaskError("unknown project")
        if deadline: datetime.fromisoformat(deadline)
        t = self.tasks.put(dict(title=title.strip(), project_id=project_id, description=description,
            priority=priority, deadline=deadline, estimated_duration=estimated_duration, actual_duration=None,
            completion_criteria=completion_criteria, source=source, status=status, start_date=start_date,
            tags=tags or [], depends_on=[], recurrence=recurrence, created_at=now(), updated_at=now()))
        self.audit.log("system", "task.create", "task", t["id"]); return t

    def update_task(self, id, **fields):
        t = self.tasks.get(id)
        if not t: raise TaskError("not found")
        if "status" in fields: return self.set_status(id, fields.pop("status"), **fields)
        for k, v in fields.items():
            if k not in t or k in ("id", "depends_on"): raise TaskError(f"cannot set {k}")
            t[k] = v
        t["updated_at"] = now(); self.tasks.put(t); self.audit.log("user", "task.update", "task", id); return t

    def set_status(self, id, status, **extra):
        t = self.tasks.get(id)
        if not t: raise TaskError("not found")
        if status not in STATUSES: raise TaskError("bad status")
        if status not in TRANSITIONS[t["status"]]: raise TaskError(f"{t['status']} -> {status} not allowed")
        if status in ("in_progress", "completed") and self.unmet_dependencies(t):
            raise TaskError("unmet dependencies")
        t["status"] = status; t.update(extra); t["updated_at"] = now()
        self.tasks.put(t); self.audit.log("user", f"task.{status}", "task", id); return t

    def complete(self, id, actual_duration=None):
        t = self.set_status(id, "completed", actual_duration=actual_duration)
        if t.get("recurrence"):
            step = {"daily": timedelta(days=1), "weekly": timedelta(weeks=1), "monthly": timedelta(days=30)}[t["recurrence"]]
            dl = (datetime.fromisoformat(t["deadline"]) + step).isoformat() if t["deadline"] else None
            nxt = self.create_task(t["title"], t["project_id"], t["description"], t["priority"], dl, t["estimated_duration"],
                                   t["completion_criteria"], "recurrence", "ready", None, t["tags"], t["recurrence"])
            t["next_occurrence"] = nxt["id"]
        return t

    def defer(self, id): return self.set_status(id, "deferred")

    def unmet_dependencies(self, t):
        out = []
        for d in t["depends_on"]:
            dt = self.tasks.get(d)
            if dt and dt["status"] != "completed": out.append(d)
        return out

    def add_dependency(self, task_id, depends_on_id):
        t, d = self.tasks.get(task_id), self.tasks.get(depends_on_id)
        if not t or not d: raise TaskError("unknown task")
        if task_id == depends_on_id: raise TaskError("self dependency")
        if self._reaches(depends_on_id, task_id): raise TaskError("dependency cycle")
        if depends_on_id not in t["depends_on"]:
            t["depends_on"].append(depends_on_id); self.tasks.put(t)
        self.audit.log("user", "task.dependency", "task", task_id); return t

    def _reaches(self, start, target, seen=None):
        seen = seen or set()
        if start == target: return True
        if start in seen: return False
        seen.add(start)
        st = self.tasks.get(start)
        return bool(st) and any(self._reaches(n, target, seen) for n in st["depends_on"])

    def overdue(self, ref=None):
        ref = ref or datetime.now(timezone.utc)
        out = []
        for t in self.tasks.all():
            if t["deadline"] and t["status"] not in TERMINAL:
                dl = datetime.fromisoformat(t["deadline"])
                if dl.tzinfo is None: dl = dl.replace(tzinfo=timezone.utc)
                if dl < ref: out.append(t)
        return out

    def blocked(self):
        return [t for t in self.tasks.all() if t["status"] not in TERMINAL and
                (t["status"] == "blocked" or self.unmet_dependencies(t))]
