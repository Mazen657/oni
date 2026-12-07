"""Personal intelligence: duration estimation, productivity patterns, feedback learning, recommendation evaluation.
Learned values are stored as *inferred*, bounded, and never override hard constraints or user corrections."""
from datetime import datetime, timezone
from statistics import median
from .db import Database, Repo, now
from .planning import Weights, Planner
from .tasks import TaskService

class Intelligence:
    def __init__(self, db: Database, tasks: TaskService, planner: Planner):
        self.tasks, self.planner, self.fb, self.kv = tasks, planner, Repo(db, "feedback"), Repo(db, "kv")

    # --- duration estimation: ratio of actual/estimated per project, shrunk toward 1.0 with few samples
    def _history(self, project_id=None):
        return [t for t in self.tasks.tasks.all() if t["status"] == "completed" and t.get("actual_duration") and t.get("estimated_duration")
                and (project_id is None or t["project_id"] == project_id)]
    def correction_factor(self, project_id=None, min_samples=3):
        h = self._history(project_id) or (self._history() if project_id else [])
        if len(h) < min_samples: return 1.0
        r = median(t["actual_duration"] / t["estimated_duration"] for t in h)
        w = min(1.0, len(h) / 10)            # shrinkage: trust grows with sample size
        return round(1 + (r - 1) * w, 3)
    def estimate(self, task):
        base = task.get("estimated_duration")
        if base:
            f = self.correction_factor(task.get("project_id"))
            return dict(minutes=round(base * f), basis="your estimate adjusted by past accuracy" if f != 1.0 else "your estimate", factor=f, inferred=f != 1.0)
        pool = self._history(task.get("project_id")) or self._history()
        acts = [t["actual_duration"] for t in pool]
        if len(acts) >= 3: return dict(minutes=round(median(acts)), basis="median of similar completed tasks", factor=None, inferred=True)
        return dict(minutes=None, basis="not enough history", factor=None, inferred=False)
    def estimation_error(self):
        """Mean absolute error of raw estimates vs corrected estimates, evaluated leave-one-out on history."""
        h = sorted(self._history(), key=lambda t: t["updated_at"]); raw, adj = [], []
        for i, t in enumerate(h):
            past = h[:i]
            if len(past) < 3: continue
            f = 1 + (median(p["actual_duration"] / p["estimated_duration"] for p in past) - 1) * min(1, len(past) / 10)
            raw.append(abs(t["estimated_duration"] - t["actual_duration"])); adj.append(abs(t["estimated_duration"] * f - t["actual_duration"]))
        if not raw: return None
        return dict(baseline_mae=sum(raw) / len(raw), improved_mae=sum(adj) / len(adj), samples=len(raw))

    # --- productivity patterns
    def productivity_hours(self):
        hist = {}
        for t in self.tasks.tasks.all():
            if t["status"] == "completed":
                h = datetime.fromisoformat(t["updated_at"]).astimezone(timezone.utc).hour; hist[h] = hist.get(h, 0) + 1
        best = sorted(hist.items(), key=lambda x: -x[1])[:3]
        return dict(histogram=hist, best_hours=[h for h, _ in best], inferred=True)

    # --- feedback learning (bounded weight adaptation)
    def record_feedback(self, task_id, accepted: bool, chosen_task_id=None):
        return self.fb.put(dict(task_id=task_id, accepted=accepted, chosen=chosen_task_id, at=now()))
    def acceptance_rate(self):
        f = self.fb.all(); return None if not f else sum(1 for x in f if x["accepted"]) / len(f)
    def learned_weights(self, base: Weights | None = None, step=0.05, bound=0.5):
        """When the user keeps choosing a different task, nudge the weights toward what that task had more of. Bounded to ±50%."""
        base = base or Weights(); w = Weights(**vars(base)); drift = {k: 0.0 for k in vars(base)}
        for f in self.fb.all():
            if f["accepted"] or not f.get("chosen"): continue
            a, b = self.tasks.tasks.get(f["task_id"]), self.tasks.tasks.get(f["chosen"])
            if not a or not b: continue
            ref = datetime.now(timezone.utc); dep = {}
            sa = self.planner.score(a, ref, None, None, dep)[1]; sb = self.planner.score(b, ref, None, None, dep)[1]
            for k in ("deadline", "importance", "priority", "dependency"):
                if sb[k] > sa[k]: drift[k] += step
                elif sb[k] < sa[k]: drift[k] -= step
        for k, d in drift.items():
            d = max(-bound, min(bound, d)); setattr(w, k, getattr(base, k) * (1 + d))
        return w
    def apply_learned_weights(self):
        self.planner.w = self.learned_weights(); return self.planner.w
