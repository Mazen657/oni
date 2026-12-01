"""Device pairing, per-device revocable tokens (stored hashed), expiry, heartbeat."""
from datetime import datetime, timedelta, timezone
from .db import Database, Repo, Audit, now
from .security import sha, new_token
import secrets

class DeviceError(ValueError): pass

class DeviceService:
    def __init__(self, db: Database, audit: Audit, token_days=90):
        self.devices, self.pairings, self.audit, self.days = Repo(db, "devices"), Repo(db, "pairings"), audit, token_days

    def create_pairing(self, kind="desktop", ttl_minutes=10):
        if kind not in ("desktop", "mobile"): raise DeviceError("kind must be desktop or mobile")
        code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
        self.pairings.put(dict(id=sha(code), kind=kind, used=False,
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat()))
        self.audit.log("admin", "device.pairing", "device", kind); return {"code": code, "kind": kind, "ttl_minutes": ttl_minutes}

    def register(self, code, name, platform=""):
        p = self.pairings.get(sha(code.strip().upper()))
        if not p or p["used"] or p["expires_at"] < now(): 
            self.audit.log("anon", "device.register", "device", "", "deny"); raise DeviceError("invalid or expired pairing code")
        p["used"] = True; self.pairings.put(p)
        token = new_token()
        d = self.devices.put(dict(name=name, kind=p["kind"], platform=platform, token_hash=sha(token), revoked=False,
            created_at=now(), token_expires_at=(datetime.now(timezone.utc) + timedelta(days=self.days)).isoformat(),
            last_seen=None, online=False))
        self.audit.log("admin", "device.register", "device", d["id"])
        return {"device_id": d["id"], "token": token, "kind": d["kind"]}   # token is shown exactly once

    def authenticate(self, token):
        if not token: return None
        h = sha(token)
        for d in self.devices.all():
            if d["token_hash"] == h:
                if d["revoked"] or d["token_expires_at"] < now(): return None
                return d
        return None

    def rotate(self, device_id):
        d = self.devices.get(device_id)
        if not d or d["revoked"]: raise DeviceError("unknown device")
        t = new_token(); d["token_hash"] = sha(t)
        d["token_expires_at"] = (datetime.now(timezone.utc) + timedelta(days=self.days)).isoformat()
        self.devices.put(d); self.audit.log("admin", "device.rotate", "device", device_id); return {"token": t}

    def revoke(self, device_id):
        d = self.devices.get(device_id)
        if not d: raise DeviceError("unknown device")
        d["revoked"] = True; d["online"] = False; self.devices.put(d)
        self.audit.log("admin", "device.revoke", "device", device_id); return d

    def touch(self, device_id, online=True):
        d = self.devices.get(device_id)
        if d: d["last_seen"] = now(); d["online"] = online; self.devices.put(d)

    def public(self, d): return {k: v for k, v in d.items() if k != "token_hash"}
    def list(self): return [self.public(d) for d in self.devices.all()]
