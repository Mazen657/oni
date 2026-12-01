"""Backup/restore: consistent SQLite snapshot + artifacts + manifest with SHA-256, in one zip."""
import hashlib, io, json, os, shutil, sqlite3, tempfile, zipfile, zlib
from datetime import datetime, timezone

class BackupError(Exception): pass

def _sha(b): return hashlib.sha256(b).hexdigest()

def create_backup(db, out_path, artifacts_dir=None):
    tmp = tempfile.mktemp(suffix=".db")
    dst = sqlite3.connect(tmp)
    with db.lock: db.conn.backup(dst)       # online-consistent snapshot
    dst.close()
    files = {"oni.db": open(tmp, "rb").read()}; os.remove(tmp)
    if artifacts_dir and os.path.isdir(artifacts_dir):
        for root, _, names in os.walk(artifacts_dir):
            for n in names:
                full = os.path.join(root, n); files["artifacts/" + os.path.relpath(full, artifacts_dir).replace(os.sep, "/")] = open(full, "rb").read()
    manifest = {"created": datetime.now(timezone.utc).isoformat(), "version": 1,
                "files": {k: _sha(v) for k, v in files.items()}}
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for k, v in files.items(): z.writestr(k, v)
    return manifest

def verify_backup(path):
    try: return _verify(path)
    except BackupError: raise
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, ValueError, OSError, RuntimeError) as e: raise BackupError(f"corrupt backup: {e}")

def _verify(path):
    with zipfile.ZipFile(path) as z:
        try: m = json.loads(z.read("manifest.json"))
        except KeyError: raise BackupError("manifest missing")
        for name, h in m["files"].items():
            if name not in z.namelist() or _sha(z.read(name)) != h: raise BackupError(f"checksum mismatch: {name}")
        extra = set(z.namelist()) - set(m["files"]) - {"manifest.json"}
        if extra: raise BackupError(f"unexpected files: {sorted(extra)}")
        for n in z.namelist():
            if n.startswith("/") or ".." in n.split("/"): raise BackupError("unsafe path")
    return m

def restore_backup(path, db_path, artifacts_dir=None):
    """Offline restore: verify first, keep the previous DB as .pre-restore, then swap."""
    verify_backup(path)
    with zipfile.ZipFile(path) as z:
        if os.path.exists(db_path): shutil.copy2(db_path, db_path + ".pre-restore")
        open(db_path, "wb").write(z.read("oni.db"))
        if artifacts_dir:
            os.makedirs(artifacts_dir, exist_ok=True)
            for n in z.namelist():
                if n.startswith("artifacts/") and not n.endswith("/"):
                    t = os.path.join(artifacts_dir, n[len("artifacts/"):]); os.makedirs(os.path.dirname(t), exist_ok=True)
                    open(t, "wb").write(z.read(n))
    return True
