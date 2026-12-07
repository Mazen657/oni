"""The Launcher: owns configuration, secrets, the process manager, agent pairing, permissions sync, upgrades and diagnostics."""
import io, json, os, secrets as pysecrets, shutil, socket, sys, time, zipfile
from datetime import datetime, timezone
import httpx
from . import APP_VERSION
from .paths import Paths
from .config import ConfigStore
from .logsetup import get_logger, tail
from .procman import ProcessManager, Service
from .autostart import Autostart
from .update import Updater
from . import setup as S
from ..secrets_store import default_store
from ..security import redact

class Launcher:
    def __init__(self, base=None, self_cmd=None, secret_store=None, autostart=None, health_timeout=60):
        self.paths = Paths(base).ensure(); self.store = ConfigStore(self.paths.cfg_file); self.cfg = self.store.load(); self.recovered = self.store.recovered
        self.log = get_logger(self.paths.logs); self.secrets = secret_store or default_store(self.paths.data); self.autostart = autostart or Autostart()
        if self.recovered: self.log.warning(f"configuration {self.recovered}")
        self.self_cmd = self_cmd or ([sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "oni.launcher.main"])
        self.pm = ProcessManager(self.log, self.paths, lambda: self.cfg["port"], self.self_cmd, self.admin_token, health_timeout)
        self.pm.add(Service("backend", self.self_cmd, self._backend_env, self._backend_healthy)); self.pm.add(Service("agent", self.self_cmd, self._agent_env))
        self.pm.before_agent = self.prepare_agent; self.pm.on_port_change = self.set_port; self.control_token = pysecrets.token_urlsafe(24); self._pre_upgrade()

    # ---- secrets / env
    def admin_token(self):
        t = self.secrets.get("admin_token")
        if not t: t = pysecrets.token_urlsafe(32); self.secrets.set("admin_token", t)
        return t
    @property
    def base_url(self): return f"http://127.0.0.1:{self.cfg['port']}"
    def _backend_env(self):
        env = {"ONI_API_TOKEN": self.admin_token(), "ONI_DB": self.paths.db, "ONI_ARTIFACTS": self.paths.artifacts, "ONI_WORKSPACE": self.paths.workspace, "ONI_PORT": str(self.cfg["port"]),
               "ONI_HOST": "127.0.0.1", "ONI_HOME": self.paths.base, "ONI_SECRET_DIR": self.paths.data}
        for k in ("ONI_VOICE", "ONI_STT_MODEL", "ONI_KEYRING_SERVICE"):
            if os.environ.get(k): env[k] = os.environ[k]
        return env
    def _agent_env(self): return {"ONI_HOME": self.paths.base, "ONI_DEVICE_TOKEN": self.secrets.get("device_token") or ""}
    def _backend_healthy(self):
        try: return httpx.get(self.base_url + "/healthz", timeout=2).json().get("ok") is True
        except Exception: return False

    # ---- config / upgrades
    def save(self): self.store.save(self.cfg)
    def set_port(self, p): self.cfg["port"] = p; self.save(); self.log.info(f"port changed to {p}")
    def _pre_upgrade(self):
        vf = os.path.join(self.paths.data, "version.txt"); old = open(vf).read().strip() if os.path.exists(vf) else None
        if old and old != APP_VERSION and os.path.exists(self.paths.db):
            dst = os.path.join(self.paths.backups, f"oni-before-{old}-to-{APP_VERSION}.db"); shutil.copy2(self.paths.db, dst); self.log.info(f"upgrade {old} -> {APP_VERSION}: database backed up to {dst}")
        open(vf, "w").write(APP_VERSION)

    # ---- backend API (admin)
    def api(self, method, path, **kw):
        return httpx.request(method, f"{self.base_url}/api/v1/{path.lstrip('/')}", headers={"Authorization": f"Bearer {self.admin_token()}"}, timeout=kw.pop("timeout", 30), **kw)

    # ---- agent pairing + config
    def prepare_agent(self):
        did, tok = self.secrets.get("device_id"), self.secrets.get("device_token"); ok = False
        if did and tok:
            d = next((x for x in self.api("GET", "devices").json() if x["id"] == did), None)
            if d and not d["revoked"]:
                ok = True
                if d["token_expires_at"] < datetime.fromtimestamp(time.time() + 7 * 86400, timezone.utc).isoformat():      # rotate before the 90-day token expires
                    self.secrets.set("device_token", self.api("POST", f"devices/{did}/rotate").json()["token"]); self.log.info("device token rotated")
        if not ok:
            code = self.api("POST", "devices/pairing", json={"kind": "desktop"}).json()["code"]
            r = httpx.post(f"{self.base_url}/api/v1/devices/register", json={"code": code, "name": socket.gethostname(), "platform": sys.platform}, timeout=15); r.raise_for_status(); j = r.json()
            self.secrets.set("device_id", j["device_id"]); self.secrets.set("device_token", j["token"]); did = j["device_id"]; self.log.info("desktop agent paired")
        self.write_agent_config(did)
    def write_agent_config(self, device_id=None):
        from desktop_agent.config import Config
        p = self.cfg["permissions"]; dl = os.path.join(self.paths.workspace, "downloads"); os.makedirs(dl, exist_ok=True)
        c = Config(server_url=self.base_url, device_id=device_id or self.secrets.get("device_id") or "", allowed_apps=p["apps"], app_paths=p["app_paths"], allowed_domains=p["domains"],
                   device_roots=list(dict.fromkeys(p["folders"] + [self.paths.workspace])), allowed_commands=p["commands"], downloads_dir=dl, headless=False, browser_channel="msedge" if sys.platform == "win32" else "")
        c.save(os.path.join(self.paths.agent, "config.json"))

    # ---- permissions (explicit grants only)
    def set_permissions(self, apps=(), domains=(), folders=(), commands=(), app_paths=None, auto_approve_reversible=False):
        p = {"apps": sorted({S.validate_app(a) for a in apps}), "domains": sorted({S.validate_domain(d) for d in domains}), "folders": [S.validate_folder(f) for f in folders],
             "commands": sorted({S.validate_command(c) for c in commands}), "app_paths": {S.validate_app(k): v for k, v in (app_paths or {}).items()}, "auto_approve_reversible": bool(auto_approve_reversible)}
        self.cfg["permissions"] = p; self.save(); self.log.info(f"permissions updated: {len(p['apps'])} apps, {len(p['domains'])} domains, {len(p['folders'])} folders, {len(p['commands'])} commands"); return p
    def apply_permissions(self):
        p = self.cfg["permissions"]
        if self.pm.services["backend"].state == "running":
            self.api("PATCH", "permissions", json={"allowed_apps": p["apps"], "allowed_domains": p["domains"], "device_roots": list(dict.fromkeys(p["folders"] + [self.paths.workspace])),
                                                   "allowed_roots": [self.paths.workspace], "allow_b_auto": bool(p.get("auto_approve_reversible"))})
        self.write_agent_config()
        if self.pm.services["agent"].state in ("running", "backoff"): self.pm.restart("agent")

    # ---- lifecycle
    def start(self):
        ok = self.pm.start_all()
        if ok: self.apply_permissions()
        self.pm.monitor(); return ok
    def stop(self): self.pm.shutdown()
    def agent_connected(self):
        try: d = next((x for x in self.api("GET", "devices", timeout=3).json() if x["id"] == self.secrets.get("device_id")), None); return bool(d and d.get("connected"))
        except Exception: return False

    def status(self):
        st = self.pm.status(); out = {"version": APP_VERSION, "services": st, "agent_connected": self.agent_connected() if st["backend"]["state"] == "running" else False, "port": self.cfg["port"], "problems": []}
        try:
            if st["backend"]["state"] == "running":
                pv = self.api("GET", "integrations/providers", timeout=5).json(); out["providers"] = [{"kind": i["kind"], "model": i.get("model"), "key_set": i["key_set"]} for i in pv["items"]]; out["cloud_enabled"] = pv["cloud_enabled"]
                out["mail_accounts"] = len(self.api("GET", "integrations/mail", timeout=5).json()["accounts"])
        except Exception as e: out["problems"].append(f"backend query failed: {e}")
        for n, s in st.items():
            if s["error"]: out["problems"].append({"service": n, "message": s["error"], "fix": s["hint"]})
        if self.recovered: out["problems"].append({"service": "config", "message": f"Configuration {self.recovered}", "fix": "Review your permissions and settings."})
        return out

    def diagnostics_bundle(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(os.listdir(self.paths.logs)):
                if f.endswith((".log", ".1", ".2")): z.writestr("logs/" + f, redact(open(os.path.join(self.paths.logs, f), encoding="utf-8", errors="replace").read()))
            z.writestr("config.json", json.dumps({**self.cfg}, indent=2)); z.writestr("status.json", json.dumps(self.status(), indent=2, default=str))
            z.writestr("system.json", json.dumps({"version": APP_VERSION, "platform": sys.platform, "python": sys.version, "secret_backend": self.secrets.backend, "checks": S.system_check(self.paths, self.cfg["port"])["checks"]}, indent=2, default=str))
        return buf.getvalue()
    def purge_credentials(self):
        for k in ("admin_token", "device_id", "device_token"): self.secrets.delete(k)
        for k in ("ntfy:token",) + tuple(f"provider:{p}:key" for p in ("anthropic", "openai", "gemini", "openai-compat")): self.secrets.delete(k)
