"""Windows-launcher logic that is platform independent, tested for real: config recovery, process manager (real subprocesses), port conflicts,
orphan cleanup, upgrades (data + pairing preserved), permission validation/sync, updater, secrets, and the full launcher stack with the REAL backend and agent."""
import hashlib, http.server, json, os, socket, subprocess, sys, threading, time
import pytest, httpx
from oni.launcher.paths import Paths
from oni.launcher.config import ConfigStore, DEFAULT
from oni.launcher.logsetup import get_logger, tail
from oni.launcher.procman import ProcessManager, Service, port_state, find_free_port
from oni.launcher.autostart import Autostart, DictBackend
from oni.launcher.update import Updater, UpdateError, vtuple
from oni.launcher import setup as S
from oni.launcher.core import Launcher
from oni.secrets_store import MemoryStore, VaultFileStore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def free(): s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

# ---------- config / logging / paths ----------
def test_config_atomic_backup_corruption_recovery_and_migration(tmp_path):
    st = ConfigStore(str(tmp_path / "c" / "launcher.json")); c = st.load(); assert c["setup_complete"] is False and st.recovered is None
    c["port"] = 9001; st.save(c); c["port"] = 9002; st.save(c)
    open(st.path, "w").write("{ broken json"); st2 = ConfigStore(st.path); assert st2.load()["port"] == 9001 and "backup" in st2.recovered                       # restored from .bak
    open(st.path, "w").write("{ broken"); open(st.path + ".bak", "w").write("also broken"); st3 = ConfigStore(st.path); d = st3.load()
    assert d == DEFAULT and "reset" in st3.recovered and any(f.startswith("launcher.json.corrupt") for f in os.listdir(tmp_path / "c"))       # damaged copy kept
    open(st.path, "w").write(json.dumps({"port": 99, "permissions": {"apps": ["x"]}, "junk": 1})); m = ConfigStore(st.path).load(); assert m["port"] == 8765 and m["permissions"]["apps"] == ["x"] and "junk" not in m and m["permissions"]["domains"] == []

def test_logging_is_structured_rotating_and_scrubs_secrets(tmp_path):
    lg = get_logger(str(tmp_path), "t", max_bytes=500, backups=2)
    for i in range(30): lg.info(f"line {i} password: hunter2 and key sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789012", extra={"service": "backend"})
    rows = tail(str(tmp_path), "t", 5); assert rows and rows[0]["service"] == "backend" and "hunter2" not in json.dumps(rows) and "sk-ABCD" not in json.dumps(rows)
    assert len([f for f in os.listdir(tmp_path) if f.startswith("t.log")]) >= 2

def test_launcher_entrypoint_survives_missing_console(monkeypatch):
    from oni.launcher import main as M
    monkeypatch.setattr(M.sys, "stdout", None); monkeypatch.setattr(M.sys, "stderr", None)
    M._ensure_streams(); assert M.sys.stdout is not None and M.sys.stderr is not None
    class Bad:
        def write(self, *a): raise OSError(22, "invalid handle")
        def flush(self): raise OSError(22, "invalid handle")
    monkeypatch.setattr(M.sys, "stdout", Bad()); monkeypatch.setattr(M.sys, "stderr", Bad())
    M._ensure_streams(); assert M.sys.stdout is not Bad and M.sys.stderr is not Bad
    M.sys.stdout.write(""); M.sys.stdout.flush(); M.sys.stderr.write(""); M.sys.stderr.flush()

def test_paths_and_writable_check(tmp_path):
    p = Paths(str(tmp_path / "base")).ensure(); assert os.path.isdir(p.logs) and p.db.startswith(p.data)
    (tmp_path / "ro").write_text("a file, not a dir")
    with pytest.raises(Exception): Paths(str(tmp_path / "ro" / "sub")).ensure()

# ---------- guided permission validation ----------
def test_permission_validators_refuse_unsafe_grants(tmp_path):
    for bad in ("C:\\", "c:\\Windows", "C:\\Windows\\System32", "C:\\Program Files", "/", "/etc", "relative/path", os.path.expanduser("~")):
        with pytest.raises(ValueError): S.validate_folder(bad)
    assert S.validate_folder(str(tmp_path)) == os.path.normpath(str(tmp_path))
    assert S.validate_domain("https://Example.com/path") == "example.com" and S.validate_domain("localhost") == "localhost"
    for bad in ("not a domain", "-x.com", "a..b", "nodot"): 
        with pytest.raises(ValueError): S.validate_domain(bad)
    assert S.validate_app("Notepad.exe") == "notepad"
    for bad in ("bad;rm", "a|b", ""): 
        with pytest.raises(ValueError): S.validate_app(bad)
    assert S.validate_command("Git.exe") == "git"
    for bad in ("powershell", "cmd", "bash", "reg", "curl", "a b", "../x"):
        with pytest.raises(ValueError): S.validate_command(bad)

def test_control_proxy_allowlist_covers_chat_goals_and_activity():
    from oni.launcher.control import proxy_allowed
    for p in ("goals", "goals/x", "agent/chat", "agent/chat/stream", "agent/activity", "agent/conversations", "agent/conversations/x"):
        assert proxy_allowed(p)
    for p in ("tasks", "agent/execute", "agent/chatx", "agent/conversationsx", "permissionsx"):
        assert not proxy_allowed(p)

def test_system_check_and_hardware(tmp_path):
    r = S.system_check(Paths(str(tmp_path / "b")), free()); ids = {c["id"] for c in r["checks"]}; assert {"os", "disk", "dirs", "port", "hardware", "ollama", "browser", "tesseract"} <= ids
    assert next(c for c in r["checks"] if c["id"] == "ollama")["status"] in ("ok", "info") and r["hardware"]["ram_gb"] > 0 and r["hardware"]["recommended_local_model"]
    assert S.detect_ollama("http://127.0.0.1:1")["running"] is False                                                                              # optional: absence is not an error

# ---------- autostart / updater ----------
def test_autostart_is_opt_in_and_reversible():
    b = DictBackend(); a = Autostart(b); assert not a.is_enabled(); a.enable(r"C:\ONI\ONI.exe"); assert a.is_enabled() and b.d["ONI"] == '"C:\\ONI\\ONI.exe" --background'; a.disable(); assert not a.is_enabled(); a.disable()

class Rel(http.server.BaseHTTPRequestHandler):
    payload = b"MZ fake installer bytes" * 100
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/m.json": body = json.dumps({"version": "9.9.9", "url": f"http://127.0.0.1:{self.server.server_port}/setup.exe", "sha256": Rel.sha, "notes": "new"}).encode()
        elif self.path == "/bad.json": body = json.dumps({"version": "9.9.9", "url": f"http://127.0.0.1:{self.server.server_port}/setup.exe", "sha256": "0" * 64}).encode()
        elif self.path == "/old.json": body = json.dumps({"version": "0.0.1", "url": "x", "sha256": "x"}).encode()
        else: body = Rel.payload
        self.send_response(200); self.end_headers(); self.wfile.write(body)
def test_updater_verifies_hash_and_enforces_https(tmp_path):
    Rel.sha = hashlib.sha256(Rel.payload).hexdigest(); srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Rel); threading.Thread(target=srv.serve_forever, daemon=True).start(); base = f"http://127.0.0.1:{srv.server_port}"; ran = []
    u = Updater(base + "/m.json", "2.0.0", str(tmp_path), runner=ran.append); info = u.check(); assert info["available"] and info["latest"] == "9.9.9"
    path = u.download(info["manifest"]); assert open(path, "rb").read() == Rel.payload and u.install(path) and ran[0][1:] == ["/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"]
    bad = Updater(base + "/bad.json", "2.0.0", str(tmp_path)); 
    with pytest.raises(UpdateError, match="integrity"): bad.download(bad.check()["manifest"])
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".part")] and Updater(base + "/old.json", "2.0.0", str(tmp_path)).check()["available"] is False
    with pytest.raises(UpdateError, match="HTTPS"): Updater("http://evil.example.com/m.json", "1", str(tmp_path)).check()
    assert Updater("", "1", str(tmp_path)).check() == {"configured": False, "available": False} and vtuple("v2.10.1") > vtuple("2.9.9"); srv.shutdown()

# ---------- process manager with real child processes ----------
def mgr(tmp_path, mode="ok", port=None, health_timeout=8, shutdown_wait=3):
    port = port or free(); paths = Paths(str(tmp_path / "pm")).ensure(); lg = get_logger(paths.logs, "pm")
    cmd = [sys.executable, os.path.join(ROOT, "tests", "fake_service.py")]; state = {"port": port}
    pm = ProcessManager(lg, paths, lambda: state["port"], cmd, lambda: "tok", health_timeout, shutdown_wait); pm.state = state
    health = lambda: httpx.get(f"http://127.0.0.1:{state['port']}/healthz", timeout=1).json().get("ok") is True
    pm.add(Service("backend", cmd, lambda: {"FAKE_MODE": mode, "FAKE_PORT": str(state["port"])}, health)); pm.add(Service("agent", cmd, lambda: {"FAKE_MODE": "ok"}))
    pm.on_port_change = lambda p: state.update(port=p); return pm, paths

def test_procman_start_order_health_graceful_stop_and_logs(tmp_path):
    pm, paths = mgr(tmp_path); assert pm.start_all() and pm.services["backend"].state == "running" and pm.services["agent"].state == "running"
    st = pm.status(); assert st["backend"]["pid"] and st["agent"]["pid"]; pid = st["backend"]["pid"]; pm.stop_all()
    assert pm.status()["backend"]["state"] == "stopped" and not os.path.exists(os.path.join(paths.data, "backend.pid"))
    import psutil; assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    rows = tail(paths.logs, "pm", 50); assert any("backend is healthy" in r["msg"] for r in rows) and all("sk-ABCD" not in r["msg"] for r in rows) and any("[redacted]" in r["msg"] for r in rows)

def test_procman_startup_failures_have_actionable_errors(tmp_path):
    pm, _ = mgr(tmp_path, "exitnow"); assert pm.start_all() is False; s = pm.status()["backend"]; assert s["state"] == "failed" and "exited during startup" in s["error"] and s["hint"] and pm.services["agent"].state == "stopped"   # agent not started without backend
    pm2, _ = mgr(tmp_path / "b", "hang", health_timeout=2); assert pm2.start("backend") == "failed" and "did not become healthy" in pm2.status()["backend"]["error"] and pm2.services["backend"].proc.poll() is not None

def test_procman_auto_recovery_backoff_and_give_up(tmp_path):
    pm, _ = mgr(tmp_path, "crash"); assert pm.start("backend") == "running"; time.sleep(1.6); pm.monitor_once(); s = pm.services["backend"]
    assert s.state == "backoff" and "stopped unexpectedly" in s.error
    t = time.time(); pm.monitor_once(t + 100); assert s.state == "running" or s.proc.poll() is None                                   # restarted after the back-off delay
    for i in range(8):
        time.sleep(0.2); 
        if s.proc and s.proc.poll() is None: s.proc.kill(); s.proc.wait()
        pm.monitor_once(time.time() + 200 + i * 50); pm.monitor_once(time.time() + 300 + i * 50)
        if s.state == "failed": break
    assert s.state == "failed" and "giving up" in s.error; pm.shutdown()

def test_procman_port_conflict_other_program_and_other_oni(tmp_path):
    busy = socket.socket(); busy.bind(("127.0.0.1", 0)); busy.listen(1); p = busy.getsockname()[1]
    try:
        assert port_state(p) == "other"; pm, _ = mgr(tmp_path, port=p); assert pm.start("backend") == "running" and pm.state["port"] != p           # moved to a free port automatically
        assert port_state(pm.state["port"]) == "oni"; port2 = pm.state["port"]
        pm2, _ = mgr(tmp_path / "x", port=port2); assert pm2.start("backend") == "failed" and "already running" in pm2.status()["backend"]["error"]       # does not start a duplicate
        pm.shutdown(); assert find_free_port(p) != p
    finally: busy.close()

def test_procman_reaps_orphans_from_a_crashed_previous_run(tmp_path):
    pm, paths = mgr(tmp_path); pm.start("backend"); pid = pm.services["backend"].proc.pid
    pm_new, _ = mgr(tmp_path); pm_new.reap_orphans()                      # simulates a new launcher finding the old pid file
    import psutil; time.sleep(0.5); assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE; pm.shutdown()

# ---------- the real launcher stack: real backend + real agent processes ----------
def real_launcher(base, **kw):
    os.environ["PYTHONPATH"] = ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")
    l = Launcher(str(base), self_cmd=[sys.executable, "-m", "oni.launcher.main"], health_timeout=60, **kw); l.cfg["port"] = free(); l.save(); return l
def wait_for(fn, t=40):
    end = time.time() + t
    while time.time() < end:
        if fn(): return True
        time.sleep(0.4)
    return False

def test_full_stack_start_pair_permissions_upgrade_and_stop(tmp_path, monkeypatch):
    base = tmp_path / "oni-home"; proj = tmp_path / "proj"; proj.mkdir()
    l = real_launcher(base); assert l.start() and l.pm.services["backend"].state == "running"
    try:
        assert wait_for(l.agent_connected), l.status()                                                  # agent paired automatically and connected over a real WebSocket
        did = l.secrets.get("device_id"); assert did and l.secrets.get("device_token") and l.secrets.get("admin_token")
        for f in (l.paths.cfg_file, os.path.join(l.paths.agent, "config.json")): assert l.secrets.get("admin_token") not in open(f).read() and l.secrets.get("device_token") not in open(f).read()   # no secrets in config files
        assert not any(l.secrets.get("admin_token") in " ".join(__import__("psutil").Process(p.proc.pid).cmdline()) for p in l.pm.services.values() if p.proc)                                       # nothing on command lines
        l.set_permissions(apps=["notepad"], domains=["example.com"], folders=[str(proj)], commands=["git"]); l.apply_permissions()
        pol = l.api("GET", "permissions").json(); assert pol["allowed_apps"] == ["notepad"] and pol["allowed_domains"] == ["example.com"] and os.path.normpath(str(proj)) in pol["device_roots"] and pol["allow_b_auto"] is False
        ac = json.load(open(os.path.join(l.paths.agent, "config.json"))); assert ac["allowed_commands"] == ["git"] and ac["allowed_domains"] == ["example.com"] and ac["device_id"] == did
        assert wait_for(l.agent_connected)                                                              # agent restarted with new config and reconnected
        l.api("POST", "tasks", json={"title": "survives upgrade"}); s = l.status(); assert s["agent_connected"] and not s["problems"] and s["services"]["backend"]["uptime"] >= 0
    finally: l.stop()
    assert l.pm.status()["backend"]["state"] == "stopped" and port_state(l.cfg["port"]) == "free"
    # ---- upgrade: a new launcher version on the same data dir keeps data AND the device pairing
    monkeypatch.setattr("oni.launcher.core.APP_VERSION", "2.0.1"); open(os.path.join(l.paths.data, "version.txt"), "w").write("1.9.0")
    l2 = real_launcher(base); l2.cfg["port"] = l.cfg["port"]; assert any(f.startswith("oni-before-1.9.0") for f in os.listdir(l2.paths.backups))        # DB backed up before an upgrade
    try:
        assert l2.start() and wait_for(l2.agent_connected); assert l2.secrets.get("device_id") == did                                # same device, no re-pairing
        assert [t["title"] for t in l2.api("GET", "tasks").json()] == ["survives upgrade"] and l2.cfg["permissions"]["apps"] == ["notepad"]
    finally: l2.stop()

def test_full_stack_revoked_device_is_repaired_and_launcher_recovers_from_bad_config(tmp_path):
    base = tmp_path / "h"; l = real_launcher(base)
    try:
        assert l.start() and wait_for(l.agent_connected); old = l.secrets.get("device_id"); l.api("DELETE", f"devices/{old}")
        l.pm.restart("agent"); assert wait_for(l.agent_connected) and l.secrets.get("device_id") != old                                  # revoked device is detected and re-paired automatically
    finally: l.stop()
    open(l.paths.cfg_file, "w").write("{ not json"); l3 = Launcher(str(base), self_cmd=[sys.executable], secret_store=l.secrets); assert l3.recovered
    assert any("configuration" in r["msg"] for r in tail(l3.paths.logs, "oni", 20))

def test_selftest_entrypoint(tmp_path, monkeypatch):
    env = {**os.environ, "PYTHONPATH": ROOT, "ONI_HOME": str(tmp_path / "st")}
    r = subprocess.run([sys.executable, "-m", "oni.launcher.main", "--selftest", "--base", str(tmp_path / "st")], env=env, capture_output=True, text=True, timeout=120, cwd=ROOT); assert "SELFTEST OK" in r.stdout, r.stdout + r.stderr

def test_start_all_never_kills_its_own_running_services(tmp_path):
    pm, _ = mgr(tmp_path); pm.start("backend"); pid = pm.services["backend"].proc.pid
    assert pm.start_all() and pm.services["backend"].proc.pid == pid and pm.services["backend"].state == "running" and pm.services["agent"].state == "running"; pm.shutdown()
