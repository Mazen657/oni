"""ONI entry point (becomes ONI.exe when frozen).
   ONI.exe                    open the app (tray + control window)      ONI.exe --background   start minimised to the tray
   ONI.exe --headless         services only (CI / servers)              ONI.exe --service backend|agent   (internal; used by the launcher)
   ONI.exe --selftest         start, verify health, stop (installer/CI) ONI.exe --stop-all / --purge-credentials / --diagnostics"""
import argparse, os, sys, threading, time

def _stream_usable(s):
    try:
        s.write(""); s.flush(); return True
    except Exception:
        return False

def _ensure_streams():
    """A windowed exe has no usable stdout/stderr; libraries such as uvicorn call isatty() on them."""
    for name in ("stdout", "stderr"):
        if not _stream_usable(getattr(sys, name, None)): setattr(sys, name, open(os.devnull, "w"))

def run_backend():
    import uvicorn
    from ..app import create_app
    db = os.environ["ONI_DB"]; app = create_app(db)
    server = uvicorn.Server(uvicorn.Config(app, host=os.environ.get("ONI_HOST", "127.0.0.1"), port=int(os.environ["ONI_PORT"]), log_level="warning", ws_ping_interval=None)); app.state.server = server
    try: print(f'{{"event": "backend listening", "port": {os.environ["ONI_PORT"]}}}', flush=True)
    except OSError: pass
    server.run()

def run_agent():
    from desktop_agent.__main__ import run
    import argparse as ap; run(ap.Namespace(no_tray=True))

def selftest(base=None):
    from .core import Launcher
    from .procman import find_free_port
    l = Launcher(base); l.cfg["port"] = find_free_port(l.cfg["port"]); ok = l.pm.start("backend")
    try:
        if ok != "running": print("SELFTEST FAIL: backend", l.pm.status()["backend"]); return 1
        h = l._backend_healthy(); l.prepare_agent(); l.pm.start("agent", wait=False); deadline = time.time() + 30
        while time.time() < deadline and not l.agent_connected(): time.sleep(0.5)
        ok = h and l.agent_connected()
        print("SELFTEST", "OK" if ok else "FAIL", {"healthy": h, "agent_connected": ok, "port": l.cfg["port"], "device_id": l.secrets.get("device_id"), "secret_backend": l.secrets.backend}); return 0 if ok else 1
    finally: l.pm.stop_all()

def main(argv=None):
    _ensure_streams()
    ap = argparse.ArgumentParser("ONI"); ap.add_argument("--service", choices=["backend", "agent"]); ap.add_argument("--headless", action="store_true"); ap.add_argument("--background", action="store_true")
    ap.add_argument("--selftest", action="store_true"); ap.add_argument("--stop-all", action="store_true"); ap.add_argument("--purge-credentials", action="store_true"); ap.add_argument("--diagnostics"); ap.add_argument("--base")
    a = ap.parse_args(argv)
    if a.service == "backend": return run_backend()
    if a.service == "agent": return run_agent()
    if a.selftest: return selftest(a.base)
    from .core import Launcher
    if a.purge_credentials: Launcher(a.base).purge_credentials(); return 0
    if a.stop_all:
        l = Launcher(a.base); l.pm.reap_orphans()
        try: l.api("POST", "system/shutdown", timeout=3)
        except Exception: pass
        return 0
    if a.diagnostics: open(a.diagnostics, "wb").write(Launcher(a.base).diagnostics_bundle()); return 0
    from .control import run_app
    return run_app(a.base, headless=a.headless, background=a.background)

if __name__ == "__main__": sys.exit(main())
