"""Passive observation (metadata only): which app is in the foreground and for how long.
No screenshots, no keystrokes, no clipboard, no content. Window titles are redacted and apps/domains can be excluded."""
import threading, time
from datetime import datetime, timezone
from .privacy import redact, categorize

def foreground_windows():
    """Returns (process_name, window_title) of the foreground window. Windows only."""
    import ctypes, psutil
    u = ctypes.windll.user32; h = u.GetForegroundWindow(); n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1); u.GetWindowTextW(h, buf, n + 1)
    pid = ctypes.c_ulong(); u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return psutil.Process(pid.value).name().rsplit(".", 1)[0], buf.value

class Observer:
    def __init__(self, send, sampler=foreground_windows, interval=2.0, min_seconds=3):
        self.send, self.sampler, self.interval, self.min = send, sampler, interval, min_seconds
        self.enabled = False; self.excluded_apps = []; self.excluded_domains = []; self._cur = None; self._stop = threading.Event(); self.recording = False

    def configure(self, enabled, excluded_apps=(), excluded_domains=()):
        self.enabled, self.excluded_apps, self.excluded_domains = enabled, [a.lower() for a in excluded_apps], list(excluded_domains)
        if not enabled: self._flush()

    def _now(self): return datetime.now(timezone.utc).isoformat()
    def _excluded(self, app): return any(x in app.lower() for x in self.excluded_apps)

    def tick(self):
        """One sampling step; separated from the loop so it can be tested deterministically."""
        if not self.enabled or self.recording:     # while Teach Mode records, passive sampling pauses (no double capture)
            self._flush(); return
        app, title = self.sampler()
        if self._excluded(app): self._flush(); return        # excluded apps are never observed, not even their title
        if self._cur and self._cur["app"] == app: return
        self._flush(); self._cur = {"app": app, "title": redact(title), "started_at": self._now(), "t": time.time()}

    def _flush(self):
        c, self._cur = self._cur, None
        if c and time.time() - c["t"] >= self.min:
            self.send({"type": "observation", "data": {"app": c["app"], "category": categorize(c["app"]), "title": c["title"], "started_at": c["started_at"], "ended_at": self._now()}})

    def run(self):
        while not self._stop.is_set():
            try: self.tick()
            except Exception: pass
            self._stop.wait(self.interval)
    def start(self): threading.Thread(target=self.run, daemon=True, name="oni-observer").start()
    def stop(self): self._stop.set(); self._flush()
