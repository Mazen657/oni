"""Update check/download/verify. The installer is only ever started after SHA-256 verification and an explicit user action."""
import hashlib, os, re, subprocess
from urllib.parse import urlparse
import httpx

def vtuple(v):
    parts = re.findall(r"\d+", str(v).strip().lstrip("v"))[:4]
    return tuple(int(x) for x in parts)
def _safe_version(v):
    s = str(v).strip().lstrip("v")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", s): raise UpdateError("unsafe update version string")
    return s
class UpdateError(Exception): pass

class Updater:
    def __init__(self, url, current, updates_dir, runner=None):
        self.url, self.current, self.dir, self.runner = url, current, updates_dir, runner or (lambda argv: subprocess.Popen(argv, close_fds=True))
    def _ok_url(self, u):
        p = urlparse(u)
        if p.username or p.password or not p.hostname: raise UpdateError("invalid update URL")
        if p.hostname in ("169.254.169.254", "metadata.google.internal"): raise UpdateError("update URL host is not permitted")
        if p.scheme == "https" or (p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1")): return True
        raise UpdateError("update URLs must use HTTPS")
    def check(self):
        if not self.url: return {"configured": False, "available": False}
        self._ok_url(self.url)
        try: r = httpx.get(self.url, timeout=10); r.raise_for_status(); m = r.json()
        except Exception as e: raise UpdateError(f"could not check for updates: {e}")
        for k in ("version", "url", "sha256"):
            if k not in m: raise UpdateError(f"update manifest is missing '{k}'")
        ver = _safe_version(m["version"]); available = vtuple(ver) > vtuple(self.current)
        if available:
            self._ok_url(m["url"])
            if not re.fullmatch(r"[0-9a-fA-F]{64}", str(m["sha256"])): raise UpdateError("update manifest has an invalid SHA-256")
        return {"configured": True, "available": available, "current": self.current, "latest": ver, "notes": m.get("notes", ""), "manifest": m}
    def download(self, m):
        ver = _safe_version(m["version"]); self._ok_url(m["url"]); os.makedirs(self.dir, exist_ok=True)
        dest = os.path.join(self.dir, f"ONI-Setup-{ver}.exe"); h = hashlib.sha256()
        with httpx.stream("GET", m["url"], timeout=60, follow_redirects=True) as r:
            r.raise_for_status(); self._ok_url(str(r.url))
            with open(dest + ".part", "wb") as f:
                for ch in r.iter_bytes(65536): h.update(ch); f.write(ch)
        if h.hexdigest().lower() != m["sha256"].lower():
            os.remove(dest + ".part"); raise UpdateError("downloaded file failed integrity verification (SHA-256 mismatch); it was deleted")
        os.replace(dest + ".part", dest); return dest
    def install(self, path):
        if not os.path.exists(path): raise UpdateError("installer file missing")
        self.runner([path, "/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"]); return True
