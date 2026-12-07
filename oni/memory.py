"""Personal memory with provenance, confirmed-vs-inferred distinction, conflict detection."""
import re
from .db import Database, Repo, Audit, now

CATEGORIES = {"profile", "project", "task", "procedural", "episodic"}

class MemoryService:
    def __init__(self, db: Database, audit: Audit):
        self.repo, self.audit = Repo(db, "memories"), audit

    def add(self, category, content, source="user", confidence="confirmed", sensitivity="normal",
            key=None, expires_at=None):
        if category not in CATEGORIES: raise ValueError("bad category")
        if confidence not in ("confirmed", "inferred"): raise ValueError("bad confidence")
        # An inference may never be stored as confirmed unless the user is the source.
        if confidence == "confirmed" and source not in ("user", "user_correction"):
            confidence = "inferred"
        conflicts = [m["id"] for m in self.repo.all()
                     if key and m.get("key") == key and m["content"] != content]
        m = self.repo.put(dict(category=category, content=content, source=source, confidence=confidence,
                               sensitivity=sensitivity, key=key, expires_at=expires_at, conflicts=conflicts,
                               created_at=now(), updated_at=now()))
        self.audit.log(source, "memory.add", "memory", m["id"]); return m

    def update(self, id, content, source="user_correction"):
        m = self.repo.get(id)
        if not m: raise KeyError(id)
        m.update(content=content, source=source, confidence="confirmed" if source.startswith("user") else "inferred",
                 updated_at=now(), conflicts=[])
        self.repo.put(m); self.audit.log(source, "memory.update", "memory", id); return m

    def confirm(self, id):
        m = self.repo.get(id); m["confidence"] = "confirmed"; m["source"] = "user"
        self.repo.put(m); self.audit.log("user", "memory.confirm", "memory", id); return m

    def delete(self, id):
        ok = self.repo.delete(id); self.audit.log("user", "memory.delete", "memory", id, "ok" if ok else "missing"); return ok

    def purge_expired(self, ref=None):
        ref = ref or now(); n = 0
        for m in self.repo.all():
            if m.get("expires_at") and m["expires_at"] < ref: self.repo.delete(m["id"]); n += 1
        return n

    def search(self, query, limit=5, include_sensitive=False):
        q = set(re.findall(r"\w+", query.lower()))
        scored = []
        for m in self.repo.all():
            if m["sensitivity"] == "high" and not include_sensitive: continue
            words = set(re.findall(r"\w+", m["content"].lower()))
            s = len(q & words)
            if s: scored.append((s + (0.5 if m["confidence"] == "confirmed" else 0), m))
        return [m for _, m in sorted(scored, key=lambda x: -x[0])[:limit]]
