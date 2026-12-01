"""Restricted file operations on the device: every path is resolved and must sit inside an allowed root."""
import os, shutil

class ScopeError(PermissionError): pass

def _real(p): return os.path.realpath(os.path.abspath(os.path.expandvars(os.path.expanduser(str(p)))))
def _norm(p): return os.path.normcase(_real(p))

class SafeFiles:
    def __init__(self, roots): self.roots = [_norm(r) for r in roots]
    def check(self, path):
        p = _norm(path)
        if not any(p == r or p.startswith(r.rstrip(os.sep) + os.sep) for r in self.roots):
            raise ScopeError(f"path outside allowed roots: {path}")
        return _real(path)        # realpath: symlinks/.. cannot escape the root
    def exists(self, path): return os.path.exists(self.check(path))
    def read(self, path, max_bytes=1_000_000):
        with open(self.check(path), "rb") as f: return f.read(max_bytes).decode("utf-8", "replace")
    def write(self, path, content=""):
        p = self.check(path); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f: f.write(content)
        return p
    def move(self, src, dst):
        s, d = self.check(src), self.check(dst)
        if os.path.exists(d): raise FileExistsError("destination exists")      # never overwrite silently
        os.makedirs(os.path.dirname(d), exist_ok=True); shutil.move(s, d); return d
    def copy(self, src, dst):
        s, d = self.check(src), self.check(dst)
        if os.path.exists(d): raise FileExistsError("destination exists")
        os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(s, d); return d
    def delete(self, path):
        p = self.check(path)
        if os.path.isdir(p): raise IsADirectoryError("directories are never deleted")
        os.remove(p); return True
