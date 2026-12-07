"""Backup/restore: consistent SQLite snapshot + artifacts + manifest with SHA-256, in one zip."""
import hashlib, io, json, os, shutil, sqlite3, tempfile, zipfile, zlib
from datetime import datetime, timezone

class BackupError(Exception): pass

def _sha(b): return hashlib.sha256(b).hexdigest()

def _safe_name(name: str) -> str:
    """Return a canonical archive-relative path or raise on traversal/absolute/Windows-drive names."""
    if not isinstance(name, str) or not name or "\x00" in name: raise BackupError("invalid archive path")
    n = name.replace("\\", "/")
    if n.startswith("/") or n.startswith("//") or (len(n) > 1 and n[1] == ":"): raise BackupError("unsafe path")
    parts = n.split("/")
    if any(p in ("", ".", "..") for p in parts): raise BackupError("unsafe path")
    return "/".join(parts)

def _artifact_target(artifacts_dir: str, name: str) -> str | None:
    """Map an 'artifacts/...' entry to a path strictly inside artifacts_dir. Vault keys are never restored."""
    n = _safe_name(name)
    if not n.startswith("artifacts/"): return None
    rel = n[len("artifacts/"):]
    if rel == ".key" or rel.endswith("/.key"): return None
    root = os.path.realpath(artifacts_dir)
    target = os.path.realpath(os.path.join(root, *rel.split("/")))
    if target == root or os.path.commonpath([root, target]) != root: raise BackupError("unsafe artifact path")
    return target

def create_backup(db, out_path, artifacts_dir=None):
    tmp = tempfile.mktemp(suffix=".db")
    dst = sqlite3.connect(tmp)
    with db.lock: db.conn.backup(dst)       # online-consistent snapshot
    dst.close()
    files = {"oni.db": open(tmp, "rb").read()}; os.remove(tmp)
    if artifacts_dir and os.path.isdir(artifacts_dir):
        for root, _, names in os.walk(artifacts_dir):
            for n in names:
                if n == ".key": continue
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
            safe = _safe_name(name)
            if safe not in z.namelist() or _sha(z.read(safe)) != h: raise BackupError(f"checksum mismatch: {name}")
        extra = set(z.namelist()) - set(m["files"]) - {"manifest.json"}
        if extra: raise BackupError(f"unexpected files: {sorted(extra)}")
        for n in z.namelist(): _safe_name(n)
    return m

def extract_artifacts(z: zipfile.ZipFile, artifacts_dir: str):
    """Extract only safe artifact entries; skip vault keys and directory entries."""
    os.makedirs(artifacts_dir, exist_ok=True)
    for n in z.namelist():
        if n.endswith("/"): continue
        t = _artifact_target(artifacts_dir, n)
        if not t: continue
        os.makedirs(os.path.dirname(t), exist_ok=True)
        open(t, "wb").write(z.read(n))

def restore_backup(path, db_path, artifacts_dir=None):
    """Offline restore: verify first, keep the previous DB as .pre-restore, then swap."""
    verify_backup(path)
    with zipfile.ZipFile(path) as z:
        if os.path.exists(db_path): shutil.copy2(db_path, db_path + ".pre-restore")
        open(db_path, "wb").write(z.read("oni.db"))
        if artifacts_dir: extract_artifacts(z, artifacts_dir)
    return True
