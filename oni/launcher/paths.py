"""Where ONI keeps things. Data lives OUTSIDE the install folder, so upgrades/reinstalls never touch it."""
import os, sys

def home():
    h = os.environ.get("ONI_HOME")
    if h: return h
    if sys.platform == "win32": return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local"), "ONI")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "oni")

class Paths:
    def __init__(self, base=None):
        self.base = base or home()
        self.config = os.path.join(self.base, "config"); self.data = os.path.join(self.base, "data"); self.logs = os.path.join(self.base, "logs")
        self.artifacts = os.path.join(self.base, "artifacts"); self.workspace = os.path.join(self.base, "workspace"); self.backups = os.path.join(self.base, "backups")
        self.agent = os.path.join(self.base, "agent"); self.updates = os.path.join(self.base, "updates")
        self.db = os.path.join(self.data, "oni.db"); self.cfg_file = os.path.join(self.config, "launcher.json"); self.lock = os.path.join(self.base, "launcher.lock")
    def ensure(self):
        for d in (self.config, self.data, self.logs, self.artifacts, self.workspace, self.backups, self.agent, self.updates): os.makedirs(d, exist_ok=True)
        probe = os.path.join(self.data, ".w"); open(probe, "w").write("x"); os.remove(probe)      # raises if not writable
        return self
