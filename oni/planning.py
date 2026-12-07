"""Deterministic, explainable scoring engine. The LLM never overrides hard constraints."""
from dataclasses import dataclass
from datetime import datetime, timezone
from .tasks import TaskService, TERMINAL

@dataclass
class Weights:
    deadline: float = 4.0; importance: float = 1.5; dependency: float = 1.5
    priority: float = 2.5; fit: float = 1.0; context_switch: float = 0.5

def _dt(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

class Planner:
    def __init__(self, svc: TaskService, weights: Weights | None = None):
        self.svc, self.w = svc, weights or Weights()

    def _excluded(self, t, ref):
        if t["status"] in TERMINAL | {"deferred", "waiting", "blocked"}: return "status " + t["status"]
        if self.svc.unmet_dependencies(t): return "unmet dependencies"
        if t.get("start_date") and _dt(t["start_date"]) > ref: return "start date in the future"
        return None

    def score(self, t, ref, available_minutes, current_project, dependents):
        days = None
        if t["deadline"]:
            days = (_dt(t["deadline"]) - ref).total_seconds() / 86400
        urgency = 0.0 if days is None else (1.0 if days <= 0 else 1.0 / (1.0 + days))
        proj = self.svc.projects.get(t["project_id"]) if t["project_id"] else None
        importance = (proj["priority"] if proj else 3) / 5
        maxdep = max(dependents.values(), default=0)
        dep = dependents.get(t["id"], 0) / maxdep if maxdep else 0.0
        prio = t["priority"] / 5
        est = t["estimated_duration"]
        fit = 1.0 if (est is None or available_minutes is None or est <= available_minutes) else 0.3
        sw = 1.0 if (current_project and t["project_id"] and t["project_id"] != current_project) else 0.0
        parts = dict(deadline=self.w.deadline * urgency, importance=self.w.importance * importance,
                     dependency=self.w.dependency * dep, priority=self.w.priority * prio,
                     fit=self.w.fit * fit, context_switch=-self.w.context_switch * sw)
        return sum(parts.values()), parts, days

    def rank(self, ref=None, available_minutes=None, current_project=None, overrides=None):
        ref = ref or datetime.now(timezone.utc)
        tasks = self.svc.tasks.all()
        dependents = {}
        for t in tasks:
            if t["status"] not in TERMINAL:
                for d in t["depends_on"]: dependents[d] = dependents.get(d, 0) + 1
        ranked, postponed = [], []
        for t in tasks:
            why = self._excluded(t, ref)
            if why:
                if t["status"] not in TERMINAL: postponed.append({"task": t, "reason": why})
                continue
            s, parts, days = self.score(t, ref, available_minutes, current_project, dependents)
            ranked.append({"task": t, "score": round(s, 4), "parts": parts, "days_to_deadline": days})
        pin = overrides or []
        ranked.sort(key=lambda r: (0 if r["task"]["id"] in pin else 1, -r["score"], r["task"]["created_at"]))
        return ranked, postponed

    def recommend(self, **kw):
        ranked, postponed = self.rank(**kw)
        if not ranked: return {"task": None, "explanation": "No ready tasks.", "postponed": postponed}
        top = ranked[0]; t = top["task"]
        bits = []
        if top["days_to_deadline"] is not None:
            d = top["days_to_deadline"]
            bits.append("it is overdue" if d <= 0 else f"its deadline is in {d:.1f} days")
        bits.append(f"priority {t['priority']}/5")
        if top["parts"]["dependency"] > 0: bits.append("other tasks depend on it")
        if t["id"] in (kw.get("overrides") or []): bits = ["you pinned it manually"]
        return {"task": t, "score": top["score"], "parts": top["parts"],
                "explanation": f"'{t['title']}' is next because " + ", ".join(bits) + ".",
                "postponed": postponed, "alternatives": [r["task"]["title"] for r in ranked[1:4]]}

    def daily_plan(self, available_minutes=480, **kw):
        ranked, postponed = self.rank(available_minutes=available_minutes, **kw)
        plan, used = [], 0
        for r in ranked:
            est = r["task"]["estimated_duration"] or 30
            if used + est <= available_minutes:
                plan.append({"task": r["task"]["title"], "id": r["task"]["id"], "minutes": est}); used += est
        return {"plan": plan, "minutes_planned": used, "postponed": [(p["task"]["title"], p["reason"]) for p in postponed]}
