"""Local control server (127.0.0.1 only, per-session token, Host-header check) serving the ONI app window and its control API; plus tray + window + single-instance logic."""
import hmac, json, os, secrets, subprocess, sys, threading, time, webbrowser
import httpx
from fastapi import FastAPI, Request, HTTPException, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from . import APP_VERSION, setup as S
from .core import Launcher
from .logsetup import tail
from .procman import find_free_port
from .update import Updater, UpdateError

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
PROXY_PREFIXES = ("integrations/", "notification-", "goals", "agent/status", "agent/chat", "agent/activity", "agent/conversations", "usage", "mail", "system/diagnostics", "monitoring/status", "permissions", "approvals", "devices", "events", "tools")

def proxy_allowed(path):
    """Exact or path-boundary prefix match, so 'goals-x' cannot ride on 'goals'."""
    return any(path == p or path.startswith(p if p.endswith(("/", "-")) else p + "/") for p in PROXY_PREFIXES)

def build_control_app(l: Launcher, on_quit=lambda: None, open_window=lambda: None) -> FastAPI:
    app = FastAPI(title="ONI control", docs_url=None, redoc_url=None, openapi_url=None); app.state.port = None
    session = secrets.token_urlsafe(32)
    def token_ok(v): return bool(v) and hmac.compare_digest(str(v), l.control_token)
    def cookie_ok(request): return hmac.compare_digest(request.cookies.get("oni_control", ""), session)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"): return Response("forbidden host", 403)          # DNS-rebinding protection
        path = request.url.path
        if path == "/" or (path == "/api/session" and request.method == "POST"): return await call_next(request)
        if path == "/api/show" and request.method == "POST":
            if request.headers.get("x-oni-show") != "1": return Response('{"detail":"missing show header"}', 403, media_type="application/json")
            return await call_next(request)
        if path.startswith("/api/"):
            if token_ok(request.headers.get("x-oni-control")): return await call_next(request)
            if cookie_ok(request) and request.headers.get("x-oni-request") == "1": return await call_next(request)
            return Response('{"detail":"invalid control token"}', 401, media_type="application/json")
        return await call_next(request)

    @app.get("/")
    def index():
        r = HTMLResponse(open(os.path.join(UI_DIR, "index.html"), encoding="utf-8").read()); r.headers["Cache-Control"] = "no-store"; return r

    @app.post("/api/session")
    def session_exchange(b: dict = None):
        """Exchange the one-time bootstrap token from the URL fragment for an HttpOnly cookie."""
        if not token_ok((b or {}).get("token")): raise HTTPException(401, "invalid control token")
        r = JSONResponse({"ok": True}); r.set_cookie("oni_control", session, httponly=True, samesite="strict", secure=False, path="/")
        r.headers["Cache-Control"] = "no-store"; return r

    @app.post("/api/show")
    def show_window(): open_window(); return {"ok": True}

    @app.get("/api/state")
    def state():
        return {"version": APP_VERSION, "setup_complete": l.cfg["setup_complete"], "status": l.status(), "config": {k: v for k, v in l.cfg.items()}, "autostart": l.autostart.is_enabled(), "secret_backend": l.secrets.backend}
    @app.get("/api/check")
    def check(ollama_url: str = "http://127.0.0.1:11434"): return S.system_check(l.paths, l.cfg["port"], ollama_url)
    @app.get("/api/ollama")
    def ollama(url: str = "http://127.0.0.1:11434"): return S.detect_ollama(url)

    @app.post("/api/setup/initialize")
    def initialize():
        l.paths.ensure(); ok = l.pm.start("backend"); l.apply_permissions() if ok == "running" else None
        return {"ok": ok == "running", "status": l.status()}
    @app.post("/api/setup/finish")
    def finish(b: dict = None):
        l.cfg["setup_complete"] = True; l.save(); ok = l.start(); return {"ok": ok, "status": l.status()}

    @app.post("/api/service/{action}/{name}")
    def service(action: str, name: str):
        names = ["backend", "agent"] if name == "all" else [name]
        if action not in ("start", "stop", "restart") or any(n not in l.pm.services for n in names): raise HTTPException(400, "bad request")
        for n in (names if action != "stop" else reversed(names)):
            if action == "start":
                l.pm.start(n, wait=n == "backend")
                if n == "backend" and l.pm.services["backend"].state == "running": l.apply_permissions()
            elif action == "stop": l.pm.stop(n)
            else: l.pm.restart(n)
        return l.status()
    @app.get("/api/logs")
    def logs(n: int = 200): return tail(l.paths.logs, "oni", min(n, 1000))
    @app.get("/api/diagnostics/bundle")
    def bundle(): return Response(l.diagnostics_bundle(), media_type="application/zip", headers={"content-disposition": "attachment; filename=oni-diagnostics.zip"})

    @app.get("/api/permissions")
    def perms_get(): return l.cfg["permissions"]
    @app.post("/api/permissions")
    def perms_set(b: dict):
        try: p = l.set_permissions(b.get("apps", []), b.get("domains", []), b.get("folders", []), b.get("commands", []), b.get("app_paths"), b.get("auto_approve_reversible", False))
        except ValueError as e: raise HTTPException(400, str(e))
        try: l.apply_permissions()
        except Exception as e: return {"saved": p, "applied": False, "warning": f"saved, but could not apply until the backend runs: {e}"}
        return {"saved": p, "applied": True}
    @app.post("/api/permissions/validate")
    def perms_validate(b: dict):
        fn = {"app": S.validate_app, "domain": S.validate_domain, "folder": S.validate_folder, "command": S.validate_command}.get(b.get("kind"))
        if not fn: raise HTTPException(400, "bad kind")
        try: return {"ok": True, "value": fn(b["value"])}
        except ValueError as e: return {"ok": False, "error": str(e)}
    @app.post("/api/pick-folder")
    def pick_folder():
        try:
            import tkinter; from tkinter import filedialog
            r = tkinter.Tk(); r.withdraw(); r.attributes("-topmost", True); p = filedialog.askdirectory(); r.destroy(); return {"path": p}
        except Exception as e: raise HTTPException(501, f"folder picker unavailable: {e}")

    @app.api_route("/api/backend/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request):
        if not proxy_allowed(path): raise HTTPException(403, "not allowed")
        if l.pm.services["backend"].state != "running": raise HTTPException(503, "ONI backend is not running")
        body = await request.body()
        if path == "agent/chat/stream":
            client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))
            req = client.build_request(request.method, f"{l.base_url}/api/v1/{path}", params=dict(request.query_params), content=body or None,
                                       headers={"Authorization": f"Bearer {l.admin_token()}", "Content-Type": "application/json"})
            try: r = await client.send(req, stream=True)
            except Exception:
                await client.aclose(); raise
            async def stream():
                try:
                    async for chunk in r.aiter_raw(): yield chunk
                finally:
                    await r.aclose(); await client.aclose()
            return StreamingResponse(stream(), status_code=r.status_code, media_type=r.headers.get("content-type", "text/event-stream"),
                                     headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        r = httpx.request(request.method, f"{l.base_url}/api/v1/{path}", params=dict(request.query_params), content=body or None,
                          headers={"Authorization": f"Bearer {l.admin_token()}", "Content-Type": "application/json"}, timeout=60)
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @app.post("/api/settings")
    def settings(b: dict):
        if "autostart" in b:
            exe = sys.executable if getattr(sys, "frozen", False) else sys.executable
            (l.autostart.enable if b["autostart"] else l.autostart.disable)(*([exe] if b["autostart"] else [])); l.cfg["autostart"] = bool(b["autostart"])
        if "run_in_background" in b: l.cfg["run_in_background"] = bool(b["run_in_background"])
        if "update_url" in b: l.cfg["update_url"] = str(b["update_url"]).strip()
        if "port" in b:
            if not isinstance(b["port"], int) or not 1024 <= b["port"] <= 65535: raise HTTPException(400, "port must be 1024-65535")
            l.cfg["port"] = b["port"]
        l.save(); return {"ok": True, "autostart": l.autostart.is_enabled(), "restart_needed": "port" in b}
    @app.post("/api/update/check")
    def upd_check():
        try: r = Updater(l.cfg["update_url"], APP_VERSION, l.paths.updates).check(); r.pop("manifest", None) if not r.get("available") else None; return r
        except UpdateError as e: raise HTTPException(502, str(e))
    @app.post("/api/update/install")
    def upd_install():
        u = Updater(l.cfg["update_url"], APP_VERSION, l.paths.updates)
        try:
            info = u.check()
            if not info.get("available"): return {"installed": False, "message": "already up to date"}
            path = u.download(info["manifest"]); l.stop(); u.install(path); return {"installed": True}
        except UpdateError as e: raise HTTPException(502, str(e))
    @app.post("/api/open-window")
    def ow(): open_window(); return {"ok": True}
    @app.post("/api/quit")
    def quit_(): threading.Timer(0.3, on_quit).start(); return {"quitting": True}
    return app

def find_browser_app():
    if sys.platform == "win32":
        for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                p = os.path.join(os.environ.get(v, ""), rel)
                if os.path.exists(p): return p
    return None

def open_app_window(url):
    b = find_browser_app()      # Edge/Chrome in --app mode = a chromeless native-looking window; falls back to the default browser
    try:
        if b: subprocess.Popen([b, f"--app={url}", "--window-size=1100,760"]); return
    except Exception: pass
    webbrowser.open(url)

def run_app(base=None, headless=False, background=False):
    import uvicorn, psutil
    l = Launcher(base); info_file = os.path.join(l.paths.base, "control.json")
    try:                                              # single instance: if another ONI is alive, just show its window
        info = json.load(open(info_file)); base_url = f"http://127.0.0.1:{info['port']}/"
        if psutil.pid_exists(info["pid"]) and httpx.get(base_url, timeout=1.5).status_code == 200:
            if not headless: httpx.post(base_url + "api/show", headers={"X-ONI-Show": "1"}, timeout=1.5)
            return 0
    except Exception: pass
    port = find_free_port(48000, 200); stop = threading.Event(); url = f"http://127.0.0.1:{port}/"
    def open_window(page=""): open_app_window(url + "#t=" + l.control_token + ("&page=" + page if page else ""))
    app = build_control_app(l, stop.set, open_window)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")); threading.Thread(target=srv.run, daemon=True).start()
    json.dump({"pid": os.getpid(), "url": url, "port": port}, open(info_file, "w"))
    for _ in range(100):
        if srv.started: break
        time.sleep(0.1)
    l.log.info(f"ONI {APP_VERSION} started; control UI on port {port}")
    if l.cfg["setup_complete"]: threading.Thread(target=l.start, daemon=True).start()
    tray = None
    if not headless:
        try:
            from .tray import start_tray; tray = start_tray(l, open_window, stop.set)
        except Exception as e: l.log.warning(f"tray unavailable: {e}")
        if not background or not l.cfg["setup_complete"]: open_window()
    try:
        while not stop.is_set(): stop.wait(1)
    finally:
        l.log.info("ONI exiting"); l.stop()
        if tray: tray.stop()
        srv.should_exit = True
        try: os.remove(info_file)
        except OSError: pass
    return 0
