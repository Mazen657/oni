"""Passive observation (minimized metadata only) and Teach Mode (explicit, time-limited, encrypted recordings)."""
import json, os
from datetime import datetime, timedelta, timezone
from .db import Database, Repo, Audit, now, new_id
from .security import Vault, redact, is_sensitive_field

DEFAULT_CONFIG = dict(passive_enabled=False, excluded_apps=["keepass", "keepassxc", "1password", "bitwarden", "lastpass", "authenticator"],
                      excluded_domains=[], retention_days=14, teach_max_minutes=30, min_pattern_repeats=3)
OBS_ALLOWED = {"app", "category", "title", "domain", "started_at", "ended_at"}   # nothing else is ever stored
EVENT_TYPES = {"click", "type", "key", "navigate", "download", "app_switch", "app_open", "scroll", "mouse_move", "select", "checkpoint"}

class MonitoringError(ValueError): pass
def _dt(s):
    d = datetime.fromisoformat(s); return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

class MonitoringService:
    def __init__(self, db: Database, audit: Audit, vault: Vault, artifacts_dir: str, clock=None):
        self.obs, self.rec, self.settings = Repo(db, "observations"), Repo(db, "recordings"), Repo(db, "settings")
        self.audit, self.vault, self.dir = audit, vault, artifacts_dir
        self.clock = clock or (lambda: datetime.now(timezone.utc)); os.makedirs(artifacts_dir, exist_ok=True)

    # ---------- configuration ----------
    def config(self):
        c = self.settings.get("monitoring") or {}
        return {**DEFAULT_CONFIG, **{k: v for k, v in c.items() if k in DEFAULT_CONFIG}}
    def set_config(self, **kw):
        c = self.config()
        for k, v in kw.items():
            if k not in DEFAULT_CONFIG: raise MonitoringError(f"unknown setting {k}")
            c[k] = v
        self.settings.put({"id": "monitoring", **c}); self.audit.log("user", "monitoring.config", "settings", "monitoring"); return c
    def excluded(self, app=None, domain=None):
        c = self.config()
        if app and any(x.lower() in app.lower() for x in c["excluded_apps"]): return True
        if domain and any(domain.lower() == d.lower() or domain.lower().endswith("." + d.lower()) for d in c["excluded_domains"]): return True
        return False
    def start_passive(self): self.set_config(passive_enabled=True)
    def stop_passive(self): self.set_config(passive_enabled=False)

    # ---------- passive observation ----------
    def ingest_observation(self, device_id, o: dict):
        c = self.config()
        if not c["passive_enabled"]: return None
        extra = set(o) - OBS_ALLOWED
        if extra: raise MonitoringError(f"disallowed observation fields: {sorted(extra)}")   # e.g. keystrokes, clipboard, screenshot
        if self.excluded(o.get("app"), o.get("domain")): return None
        t0 = o.get("started_at") or self.clock().isoformat()
        r = self.obs.put(dict(device_id=device_id, app=(o.get("app") or "")[:80], category=o.get("category", "other"),
                title=redact(o.get("title", ""))[:120], domain=o.get("domain"), started_at=t0, ended_at=o.get("ended_at"),
                retention_expires_at=(_dt(t0) + timedelta(days=c["retention_days"])).isoformat()))
        return r

    def purge_expired(self, ref=None):
        ref = (ref or self.clock()).isoformat(); n = 0
        for o in self.obs.all():
            if o["retention_expires_at"] < ref: self.obs.delete(o["id"]); n += 1
        if n: self.audit.log("system", "monitoring.purge", "observation", "", detail=str(n))
        return n

    def apply_exclusions_retroactively(self):
        n = 0
        for o in self.obs.all():
            if self.excluded(o["app"], o.get("domain")): self.obs.delete(o["id"]); n += 1
        return n

    def detect_patterns(self, min_len=2, max_len=4):
        """Repeated app-transition sequences, computed from permitted metadata only."""
        c = self.config(); seq = [o["app"] for o in sorted(self.obs.all(), key=lambda o: o["started_at"]) if o["app"]]
        compact = [a for i, a in enumerate(seq) if i == 0 or a != seq[i - 1]]
        found = {}
        for L in range(min_len, max_len + 1):
            for i in range(len(compact) - L + 1):
                key = tuple(compact[i:i + L])
                if len(set(key)) < 2: continue
                found[key] = found.get(key, 0) + 1
        out = [{"sequence": list(k), "count": n} for k, n in found.items() if n >= c["min_pattern_repeats"]]
        # prefer the longest pattern; drop sub-patterns with the same count
        out = [p for p in out if not any(q is not p and len(q["sequence"]) > len(p["sequence"]) and q["count"] >= p["count"]
               and " ".join(p["sequence"]) in " ".join(q["sequence"]) for q in out)]
        return sorted(out, key=lambda p: (-p["count"], -len(p["sequence"])))

    def app_time(self):
        t = {}
        for o in self.obs.all():
            if o.get("ended_at"):
                t[o["app"]] = t.get(o["app"], 0) + (_dt(o["ended_at"]) - _dt(o["started_at"])).total_seconds()
        return t

    # ---------- Teach Mode ----------
    def _path(self, sid, kind): return os.path.join(self.dir, f"{sid}.{kind}")

    def start_teach(self, device_id, name="", objective=""):
        for s in self.rec.all():
            if s["device_id"] == device_id and s["status"] == "recording": raise MonitoringError("a recording is already active on this device")
        t = self.clock(); mx = self.config()["teach_max_minutes"]
        s = self.rec.put(dict(device_id=device_id, name=name, objective=objective, status="recording", indicator_visible=True,
                started_at=t.isoformat(), deadline=(t + timedelta(minutes=mx)).isoformat(), ended_at=None, event_count=0,
                screenshots=[], capture_policy="ui-automation+dom+checkpoints; sensitive fields redacted", artifact_location=None))
        s["artifact_location"] = self._path(s["id"], "events.enc"); self.rec.put(s)
        self.audit.log("user", "teach.start", "recording", s["id"]); return s

    def _sanitize(self, e: dict):
        if e.get("type") not in EVENT_TYPES: raise MonitoringError(f"unknown event type {e.get('type')}")
        e = {k: v for k, v in e.items() if k not in ("clipboard", "keystrokes", "screenshot")}
        t = e.get("target") or {}
        if is_sensitive_field(t.get("name"), t.get("automation_id"), t.get("label"), t.get("selector"), e.get("field")) \
                or e.get("input_type") == "password" or t.get("is_password"):
            if "value" in e: e["value"] = None
            e["redacted"] = True
            e["field"] = e.get("field") or t.get("name") or t.get("automation_id") or "secret"
        if e.get("value"): e["value"] = redact(str(e["value"])) if not e.get("redacted") else None
        return e

    def _owned(self, session_id, device_id=None):
        s = self.rec.get(session_id)
        if not s: raise MonitoringError("unknown session")
        if device_id is not None and s["device_id"] != device_id: raise MonitoringError("session belongs to another device")
        return s

    def add_event(self, session_id, event: dict, device_id=None):
        s = self._owned(session_id, device_id)
        if s["status"] == "recording" and self.clock() >= _dt(s["deadline"]):
            self.stop_teach(session_id, "limit_reached")
            s = self.rec.get(session_id)
        if s["status"] != "recording": raise MonitoringError("session is not recording")
        e = self._sanitize(event)
        if self.excluded((e.get("target") or {}).get("app") or e.get("app"), e.get("domain")): return None
        with open(s["artifact_location"], "ab") as f: f.write(self.vault.encrypt(json.dumps(e).encode()) + b"\n")
        s["event_count"] += 1; self.rec.put(s); return e

    def add_screenshot(self, session_id, png: bytes, label="checkpoint", device_id=None):
        s = self._owned(session_id, device_id)
        if s["status"] != "recording": raise MonitoringError("session is not recording")
        name = f"{session_id}.shot{len(s['screenshots'])}.enc"
        open(os.path.join(self.dir, name), "wb").write(self.vault.encrypt(png))
        s["screenshots"].append({"file": name, "label": label, "at": self.clock().isoformat()}); self.rec.put(s)

    def stop_teach(self, session_id, reason="user", device_id=None):
        s = self._owned(session_id, device_id)
        if s["status"] == "recording":
            s.update(status="stopped" if reason == "user" else reason, ended_at=self.clock().isoformat(), indicator_visible=False)
            self.rec.put(s); self.audit.log("user" if reason == "user" else "system", "teach.stop", "recording", session_id, detail=reason)
        return s

    def enforce_limits(self):
        """Called by the scheduler: sessions past their deadline stop even if the device went silent."""
        n = 0
        for s in self.rec.all():
            if s["status"] == "recording" and self.clock() >= _dt(s["deadline"]): self.stop_teach(s["id"], "limit_reached"); n += 1
        return n

    def events(self, session_id):
        s = self.rec.get(session_id)
        if not s: raise MonitoringError("unknown session")
        if not os.path.exists(s["artifact_location"]): return []
        return [json.loads(self.vault.decrypt(l)) for l in open(s["artifact_location"], "rb").read().splitlines() if l]

    def screenshot(self, session_id, index):
        s = self.rec.get(session_id); return self.vault.decrypt(open(os.path.join(self.dir, s["screenshots"][index]["file"]), "rb").read())

    def delete_session(self, session_id):
        s = self.rec.get(session_id)
        if not s: return False
        if s["status"] == "recording": self.stop_teach(session_id)
        for f in [s["artifact_location"]] + [os.path.join(self.dir, x["file"]) for x in s["screenshots"]]:
            if f and os.path.exists(f): os.remove(f)
        self.rec.delete(session_id); self.audit.log("user", "teach.delete", "recording", session_id); return True
