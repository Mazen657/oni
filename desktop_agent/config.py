"""Local configuration. The device token lives in the OS credential store (Windows Credential Manager), never in the JSON file."""
import json, os
from dataclasses import dataclass, field, asdict

def config_dir():
    if os.environ.get("ONI_HOME"): return os.path.join(os.environ["ONI_HOME"], "agent")        # set by the ONI launcher
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/.config"), "ONI")

@dataclass
class Config:
    server_url: str = "http://127.0.0.1:8000"
    device_id: str = ""
    allowed_apps: list = field(default_factory=list)       # process names, e.g. ["notepad", "excel"]
    app_paths: dict = field(default_factory=dict)          # {"notepad": "C:\\Windows\\notepad.exe"}
    allowed_domains: list = field(default_factory=list)
    device_roots: list = field(default_factory=list)       # folders file actions may touch
    allowed_commands: list = field(default_factory=list)   # executable names cmd.run may start (empty = none)
    downloads_dir: str = ""
    headless: bool = False
    browser_channel: str = ""                              # e.g. "msedge" to use the installed Edge (no browser download)
    teach_max_minutes: int = 30
    heartbeat_seconds: int = 10
    @classmethod
    def load(cls, path=None):
        path = path or os.path.join(config_dir(), "config.json")
        if os.path.exists(path):
            d = json.load(open(path)); return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        return cls()
    def save(self, path=None):
        path = path or os.path.join(config_dir(), "config.json"); os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(asdict(self), open(path, "w"), indent=2)

SERVICE = "ONI-desktop-agent"
def get_token(device_id):
    if os.environ.get("ONI_DEVICE_TOKEN"): return os.environ["ONI_DEVICE_TOKEN"]
    import keyring; return keyring.get_password(SERVICE, device_id)
def set_token(device_id, token):
    import keyring; keyring.set_password(SERVICE, device_id, token)
