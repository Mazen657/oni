"""Process manager: ordered start, health checks, graceful shutdown, bounded automatic recovery, orphan cleanup, port-conflict handling."""
import json, os, signal, socket, subprocess, sys, threading, time
import httpx
from ..security import redact

def port_state(port, host="127.0.0.1"):
    """'free' | 'oni' (an ONI backend already answers) | 'other' (something else owns the port). Uses bind() so a busy-but-unresponsive listener is still detected."""
    s = socket.socket()
    try: s.bind((host, port)); return "free"
    except OSError: pass
    finally: s.close()
    try:
        r = httpx.get(f"http://{host}:{port}/healthz", timeout=1.5); return "oni" if "version" in r.json() else "other"
    except Exception: return "other"

def find_free_port(start=8765, span=60):
    for p in range(start, start + span):
        if port_state(p) == "free": return p
    raise RuntimeError("no free port found")

HINTS = {"backend": "Open Diagnostics → check the log for the error. Common fixes: free the port, restore a backup from the backups folder, or reset the configuration.",
         "agent": "Check that the backend is running, re-pair the desktop agent from Settings, and make sure Microsoft Edge is installed."}

class Service:
    def __init__(self, name, argv, env_fn, health_fn=None):
        self.name, self.argv, self.env_fn, self.health_fn = name, argv, env_fn, health_fn
        self.proc = None; self.state = "stopped"; self.error = None; self.started = None; self.restarts = []; self.backoff = 1; self.next_try = 0; self.manual_stop = False; self.pid_file = None

class ProcessManager:
    def __init__(self, logger, paths, get_port, self_cmd, get_admin_token, health_timeout=60, shutdown_wait=8):
        self.log, self.paths, self.get_port, self.self_cmd, self.admin_token = logger, paths, get_port, list(self_cmd), get_admin_token
        self.health_timeout, self.shutdown_wait = health_timeout, shutdown_wait; self.services: dict[str, Service] = {}; self.lock = threading.RLock()
        self._stop = threading.Event(); self._thread = None; self.before_agent = lambda: None; self.on_port_change = lambda p: None

    def add(self, svc: Service): svc.pid_file = os.path.join(self.paths.data, f"{svc.name}.pid"); self.services[svc.name] = svc
    def _l(self, svc, level, msg): getattr(self.log, level)(msg, extra={"service": svc.name})

    # ---- orphan cleanup (interrupted previous run / crashed launcher)
    def reap_orphans(self):
        import psutil
        for svc in self.services.values():
            try: pid = int(open(svc.pid_file).read().strip())
            except Exception: continue
            if svc.proc and svc.proc.poll() is None and svc.proc.pid == pid: continue          # never reap our own live child
            try:
                p = psutil.Process(pid)
                if "--service" in " ".join(p.cmdline()) and svc.name in " ".join(p.cmdline()):
                    self._l(svc, "warning", f"killing orphaned {svc.name} process {pid}"); [c.kill() for c in p.children(recursive=True)]; p.kill()
            except Exception: pass
            try: os.remove(svc.pid_file)
            except OSError: pass

    # ---- start / stop
    def _spawn(self, svc):
        env = {**os.environ, **svc.env_fn()}; kw = {}
        if sys.platform == "win32": kw["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        svc.proc = subprocess.Popen(self.self_cmd + ["--service", svc.name], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
        open(svc.pid_file, "w").write(str(svc.proc.pid)); svc.started = time.time()
        threading.Thread(target=self._pump, args=(svc, svc.proc), daemon=True).start()
    def _pump(self, svc, proc):
        for line in iter(proc.stdout.readline, b""):
            t = line.decode("utf-8", "replace").rstrip()
            if t: self.log.info(redact(t), extra={"service": svc.name})

    def start(self, name, wait=True):
        with self.lock:
            svc = self.services[name]
            if svc.proc and svc.proc.poll() is None: return svc.state
            svc.manual_stop = False; svc.error = None
            if name == "backend":
                port = self.get_port(); st = port_state(port)
                if st == "oni": svc.state, svc.error = "failed", f"Another ONI backend is already running on port {port}. Close the other ONI window/tray first."; self._l(svc, "error", svc.error); return svc.state
                if st == "other":
                    new = find_free_port(port + 1); self._l(svc, "warning", f"port {port} is in use by another program; switching to {new}"); self.on_port_change(new)
            svc.state = "starting"
            try: self._spawn(svc)
            except Exception as e: svc.state, svc.error = "failed", f"could not start: {e}"; self._l(svc, "error", svc.error); return svc.state
        if wait and svc.health_fn: self._wait_healthy(svc)
        else: svc.state = "running"
        return svc.state

    def _wait_healthy(self, svc):
        end = time.time() + self.health_timeout
        while time.time() < end:
            if svc.proc.poll() is not None: svc.state, svc.error = "failed", f"{svc.name} exited during startup (code {svc.proc.returncode}). {HINTS[svc.name]}"; self._l(svc, "error", svc.error); return False
            try:
                if svc.health_fn(): svc.state = "running"; self._l(svc, "info", f"{svc.name} is healthy"); return True
            except Exception: pass
            time.sleep(0.4)
        svc.state, svc.error = "failed", f"{svc.name} did not become healthy within {self.health_timeout}s. {HINTS[svc.name]}"; self._l(svc, "error", svc.error); self._kill(svc); return False

    def _kill(self, svc):
        import psutil
        if svc.proc and svc.proc.poll() is None:
            try:
                for c in psutil.Process(svc.proc.pid).children(recursive=True): c.kill()
            except Exception: pass
            svc.proc.kill()
        try: svc.proc.wait(5)
        except Exception: pass

    def stop(self, name, graceful=True):
        svc = self.services[name]; svc.manual_stop = True
        if svc.proc and svc.proc.poll() is None:
            if name == "backend" and graceful:
                try: httpx.post(f"http://127.0.0.1:{self.get_port()}/api/v1/system/shutdown", headers={"Authorization": f"Bearer {self.admin_token()}"}, timeout=3)
                except Exception: pass
                try: svc.proc.wait(self.shutdown_wait)
                except subprocess.TimeoutExpired: pass
            if svc.proc.poll() is None:
                try: svc.proc.terminate(); svc.proc.wait(self.shutdown_wait)
                except Exception: pass
            if svc.proc.poll() is None: self._kill(svc)
        svc.state = "stopped"; svc.proc = None
        try: os.remove(svc.pid_file)
        except OSError: pass

    def start_all(self):
        self.reap_orphans()
        if self.start("backend") != "running": return False
        try: self.before_agent()            # pairing / agent config
        except Exception as e: self._l(self.services["agent"], "error", f"agent preparation failed: {e}"); self.services["agent"].state = "failed"; self.services["agent"].error = f"could not prepare the desktop agent: {e}"; return True
        self.start("agent", wait=False); return True
    def stop_all(self):
        for n in ("agent", "backend"):
            if n in self.services: self.stop(n)
    def restart(self, name):
        self.stop(name); 
        if name == "agent": self.before_agent()
        self.services[name].restarts.clear(); self.services[name].backoff = 1; return self.start(name, wait=name == "backend")

    # ---- monitoring / automatic recovery
    def monitor_once(self, now=None):
        now = now or time.time()
        for svc in self.services.values():
            if svc.manual_stop or svc.state in ("stopped", "failed") and not (svc.state == "backoff"): continue
            if svc.proc and svc.proc.poll() is not None and svc.state in ("running", "starting", "backoff"):
                if svc.state != "backoff":
                    svc.error = f"{svc.name} stopped unexpectedly (exit code {svc.proc.returncode})"; self._l(svc, "error", svc.error)
                    svc.restarts = [t for t in svc.restarts if now - t < 300] + [now]
                    if len(svc.restarts) > 5: svc.state = "failed"; svc.error += f". Restarted {len(svc.restarts)-1} times in 5 minutes; giving up. {HINTS[svc.name]}"; self._l(svc, "error", svc.error); continue
                    svc.state = "backoff"; svc.next_try = now + svc.backoff; svc.backoff = min(svc.backoff * 2, 30)
                elif now >= svc.next_try:
                    if svc.name == "agent": 
                        try: self.before_agent()
                        except Exception: pass
                    self._l(svc, "info", f"restarting {svc.name}"); svc.state = "stopped"; svc.proc = None; self.start(svc.name, wait=False)
            elif svc.state == "running" and svc.health_fn and svc.proc and svc.proc.poll() is None:
                try: ok = svc.health_fn()
                except Exception: ok = False
                svc.unhealthy = 0 if ok else getattr(svc, "unhealthy", 0) + 1
                if svc.unhealthy >= 5: self._l(svc, "error", f"{svc.name} stopped answering health checks; restarting"); self._kill(svc)
    def monitor(self, interval=3):
        def loop():
            while not self._stop.is_set():
                try: self.monitor_once()
                except Exception as e: self.log.error(f"monitor error: {e}")
                self._stop.wait(interval)
        self._thread = threading.Thread(target=loop, daemon=True, name="oni-procmon"); self._thread.start()
    def shutdown(self): self._stop.set(); self.stop_all()

    def status(self):
        return {n: {"state": s.state, "pid": s.proc.pid if s.proc and s.proc.poll() is None else None, "error": s.error, "restarts": len(s.restarts),
                    "uptime": int(time.time() - s.started) if s.started and s.state == "running" else 0, "hint": HINTS[n] if s.state in ("failed", "backoff") else None} for n, s in self.services.items()}
