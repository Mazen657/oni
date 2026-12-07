"""Persistent scheduler: job definitions live in the database, so they survive restarts.
Missed runs are recovered once on startup (no catch-up storms). Time is injectable for tests."""
import threading, time
from datetime import datetime, timedelta, timezone
from .db import Database, Repo, new_id

def _iso(d): return d.isoformat()
def _dt(s):
    d = datetime.fromisoformat(s); return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

class Scheduler:
    def __init__(self, db: Database, handlers: dict | None = None, clock=None):
        self.jobs, self.handlers = Repo(db, "jobs"), handlers or {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._stop = threading.Event(); self._thread = None; self.lock = threading.Lock()

    def register(self, kind, fn): self.handlers[kind] = fn

    def ensure_interval(self, job_id, kind, seconds, payload=None):
        j = self.jobs.get(job_id)
        if j and j["interval"] == seconds: return j
        return self.jobs.put(dict(id=job_id, kind=kind, interval=seconds, daily_at=None, payload=payload or {},
            next_run=_iso(self.clock() + timedelta(seconds=seconds)), last_run=None, last_error=None, enabled=True))

    def ensure_daily(self, job_id, kind, hhmm, tz_offset_minutes=0, payload=None):
        j = self.jobs.get(job_id)
        if j and j["daily_at"] == hhmm and j.get("tz") == tz_offset_minutes: return j
        job = dict(id=job_id, kind=kind, interval=None, daily_at=hhmm, tz=tz_offset_minutes, payload=payload or {},
                   last_run=None, last_error=None, enabled=True)
        job["next_run"] = _iso(self._next_daily(hhmm, tz_offset_minutes, self.clock()))
        return self.jobs.put(job)

    @staticmethod
    def _next_daily(hhmm, tz_min, ref):
        h, m = map(int, hhmm.split(":"))
        local = ref + timedelta(minutes=tz_min)
        cand = local.replace(hour=h, minute=m, second=0, microsecond=0)
        if cand <= local: cand += timedelta(days=1)
        return cand - timedelta(minutes=tz_min)

    def one_shot(self, kind, run_at: datetime, payload=None):
        return self.jobs.put(dict(id=new_id(), kind=kind, interval=None, daily_at=None, payload=payload or {},
                                  next_run=_iso(run_at), last_run=None, last_error=None, enabled=True))

    def remove(self, job_id): return self.jobs.delete(job_id)

    def tick(self):
        """Run every due job once. Next run is computed from NOW, so a long outage causes one recovery run, not many."""
        ran = []
        with self.lock:
            now = self.clock()
            for j in self.jobs.all():
                if not j["enabled"] or _dt(j["next_run"]) > now: continue
                fn = self.handlers.get(j["kind"])
                try:
                    if fn: fn(j["payload"])
                    j["last_error"] = None
                except Exception as e:
                    j["last_error"] = str(e)
                j["last_run"] = _iso(now); ran.append(j["id"])
                if j["interval"]: j["next_run"] = _iso(now + timedelta(seconds=j["interval"]))
                elif j["daily_at"]: j["next_run"] = _iso(self._next_daily(j["daily_at"], j.get("tz", 0), now))
                else: self.jobs.delete(j["id"]); continue
                self.jobs.put(j)
        return ran

    def start(self, poll=1.0):
        def loop():
            while not self._stop.is_set():
                try: self.tick()
                except Exception: pass
                self._stop.wait(poll)
        self._thread = threading.Thread(target=loop, daemon=True, name="oni-scheduler"); self._thread.start()
    def stop(self):
        self._stop.set()
        if self._thread: self._thread.join(2)
