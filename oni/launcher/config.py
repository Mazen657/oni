"""Launcher configuration: atomic writes, backup copy, schema migration and recovery from corruption. Contains NO secrets."""
import json, os, shutil, time
from copy import deepcopy

CONFIG_VERSION = 2
DEFAULT = {
    "version": CONFIG_VERSION, "setup_complete": False, "port": 8765, "run_in_background": True, "autostart": False, "update_url": "",
    "permissions": {"apps": [], "app_paths": {}, "domains": [], "folders": [], "commands": []},
    "providers_chosen": [], "notes": {},
}

class ConfigStore:
    def __init__(self, path): self.path = path; self.recovered = None
    def load(self):
        for src, tag in ((self.path, None), (self.path + ".bak", "restored from backup")):
            try:
                d = json.load(open(src)); self.recovered = tag; return self._migrate(d)
            except FileNotFoundError: continue
            except (ValueError, OSError):
                if src == self.path:
                    bad = self.path + f".corrupt-{int(time.time())}"
                    try: shutil.move(self.path, bad)
                    except OSError: pass
                continue
        if os.path.exists(self.path + ".bak") or self.recovered is None and os.path.exists(os.path.dirname(self.path)) and any(f.startswith("launcher.json.corrupt") for f in os.listdir(os.path.dirname(self.path))):
            self.recovered = "reset to defaults (the configuration file was damaged; the damaged copy was kept)"
        return deepcopy(DEFAULT)
    def _migrate(self, d):
        out = deepcopy(DEFAULT); out.update({k: v for k, v in d.items() if k in DEFAULT})
        out["permissions"] = {**DEFAULT["permissions"], **(d.get("permissions") or {})}; out["version"] = CONFIG_VERSION
        if not isinstance(out["port"], int) or not 1024 <= out["port"] <= 65535: out["port"] = DEFAULT["port"]
        return out
    def save(self, cfg):
        os.makedirs(os.path.dirname(self.path), exist_ok=True); tmp = self.path + ".tmp"
        with open(tmp, "w") as f: json.dump(cfg, f, indent=2); f.flush(); os.fsync(f.fileno())
        if os.path.exists(self.path): shutil.copy2(self.path, self.path + ".bak")
        os.replace(tmp, self.path)
