"""The Windows-app experience driven through its real UI in real Chromium: first-run wizard -> dashboard -> settings/diagnostics,
backed by the real launcher with real backend and agent processes."""
import io, json, os, socket, sys, threading, time, http.server, zipfile
import pytest, httpx, uvicorn
from playwright.sync_api import sync_playwright
from oni.launcher.control import build_control_app
from tests.test_launcher import real_launcher, wait_for, free

class FakeOllama(http.server.BaseHTTPRequestHandler):
    PLAN = json.dumps({"steps": [{"id": "s1", "title": "Complete the goal", "objective": "Do the requested outcome", "depends_on": [], "success_criteria": ""}]})
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(json.dumps({"models": [{"name": "llama3.2:1b"}, {"name": "qwen2.5:3b"}]}).encode())
    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0")); body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        system = next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")
        if "ONI's planner" in system: text = self.PLAN
        elif "strict verifier" in system: text = json.dumps({"ok": True, "reason": "done"})
        elif "execution engine" in system: text = json.dumps({"final": {"status": "done", "summary": "completed the requested goal"}})
        else: text = "hello from fake ollama"
        if body.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
            self.wfile.write((json.dumps({"message": {"content": text}, "done": False}) + "\n").encode())
            self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())
        else:
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": text}, "done": True}).encode())

@pytest.fixture
def ollama():
    try: srv = http.server.ThreadingHTTPServer(("127.0.0.1", 11434), FakeOllama)
    except OSError: pytest.skip("port 11434 is in use on this machine")
    threading.Thread(target=srv.serve_forever, daemon=True).start(); yield; srv.shutdown(); srv.server_close()

@pytest.fixture
def fake_ollama_ephemeral():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start(); yield f"http://127.0.0.1:{srv.server_port}"; srv.shutdown(); srv.server_close()

def test_first_run_wizard_dashboard_settings_diagnostics(tmp_path, ollama):
    l = real_launcher(tmp_path / "home"); proj = tmp_path / "myproj"; proj.mkdir(); cport = free()
    prev_autostart = l.autostart.b.get(l.autostart.NAME); l.autostart.disable()      # never inherit/leave a real Run key behind
    app = build_control_app(l); srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cport, log_level="error")); threading.Thread(target=srv.run, daemon=True).start()
    assert wait_for(lambda: srv.started, 10); base = f"http://127.0.0.1:{cport}"
    try:
        # --- control API is locked down; bootstrap token is exchanged for an HttpOnly cookie
        assert httpx.get(base + "/api/state").status_code == 401 and httpx.get(base + "/api/state", headers={"X-ONI-Control": "wrong"}).status_code == 401
        assert httpx.get(base + "/api/state?t=" + l.control_token).status_code == 401                                                            # query token is not accepted
        assert httpx.post(base + "/api/session", json={"token": "wrong"}).status_code == 401
        c = httpx.Client(base_url=base); r = c.post("/api/session", json={"token": l.control_token}); assert r.status_code == 200
        sc = r.headers["set-cookie"].lower(); assert "httponly" in sc and "samesite=strict" in sc
        assert c.get("/api/state").status_code == 401                                                                                           # cookie alone is not enough (CSRF header required)
        assert c.get("/api/state", headers={"X-ONI-Request": "1"}).status_code == 200; c.close()
        assert httpx.post(base + "/api/show").status_code == 403 and httpx.post(base + "/api/show", headers={"X-ONI-Show": "1"}).status_code == 200
        assert httpx.get(base + "/api/state", headers={"X-ONI-Control": l.control_token, "Host": "evil.example.com"}).status_code == 403          # DNS-rebinding guard
        assert httpx.post(base + "/api/backend/tasks", headers={"X-ONI-Control": l.control_token}).status_code in (403, 503)                     # proxy only allows known prefixes
        with sync_playwright() as pw:
            b = pw.chromium.launch(); pg = b.new_page(); dialogs = []; pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept())); pg.goto(f"{base}/#t={l.control_token}")
            pg.wait_for_selector("text=System check"); assert l.control_token not in pg.url and pg.evaluate("sessionStorage.getItem('t')") is None
            # 1. system check
            pg.wait_for_selector("text=System check"); pg.wait_for_selector("text=Ollama (optional)"); assert "Welcome to ONI" in pg.inner_text("main") and "optional" in pg.inner_text("main").lower()
            pg.click("#next:not([disabled])"); pg.wait_for_selector("text=AI providers", timeout=60000)
            assert l.pm.services["backend"].state == "running"                                                   # wizard really started the backend
            # 2. providers: optional, honest requirements, real connection test
            pg.wait_for_selector("[data-kind=ollama]"); oll = pg.locator("[data-kind=ollama]"); assert "Ollama is running" in oll.inner_text() and "No account or key" in oll.inner_text()
            ant = pg.locator("[data-kind=anthropic]"); assert "separate from a claude.ai chat subscription" in ant.inner_text()
            ant.locator(".test").click(); pg.wait_for_function("document.querySelector('[data-kind=anthropic] .res').textContent.includes('API key')"); 
            oll.locator(".test").click(); pg.wait_for_function("document.querySelector('[data-kind=ollama] .res').textContent.includes('connected')")
            assert oll.locator(".model option").all_inner_texts() == ["llama3.2:1b", "qwen2.5:3b"]; oll.locator(".model").select_option("qwen2.5:3b"); oll.locator(".save").click()
            assert wait_for(lambda: any(i["kind"] == "ollama" and i["model"] == "qwen2.5:3b" for i in l.api("GET", "integrations/providers").json()["items"]), 20)
            prov = l.api("GET", "integrations/providers").json(); assert prov["items"][0]["kind"] == "ollama" and prov["items"][0]["model"] == "qwen2.5:3b"
            pg.click("#next:not([disabled])"); pg.wait_for_selector("text=Applications ONI may open")
            # 3. guided permissions: validation + explicit grants only
            assert "none granted" in pg.inner_text("main")
            pg.fill("[data-in=domains]", "https://Example.com/x"); pg.click(".add[data-k=domains]"); pg.wait_for_selector(".tag:has-text('example.com')")
            pg.fill("[data-in=folders]", "C:\\"); pg.click(".add[data-k=folders]"); pg.wait_for_timeout(400); assert dialogs and "cannot be granted" in dialogs[-1]
            pg.fill("[data-in=folders]", str(proj)); pg.click(".add[data-k=folders]"); pg.wait_for_selector(f".tag:has-text('{proj.name}')")
            pg.fill("[data-in=commands]", "powershell"); pg.click(".add[data-k=commands]"); pg.wait_for_timeout(400); assert "cannot be allowed" in dialogs[-1]
            pg.click("#psave"); pg.wait_for_selector("text=Applied."); pol = l.api("GET", "permissions").json(); assert pol["allowed_domains"] == ["example.com"] and pol["allow_b_auto"] is False
            pg.click("#next:not([disabled])"); pg.wait_for_selector("text=Optional: let ONI watch an inbox"); pg.click("#next:not([disabled])"); pg.wait_for_selector("text=Ready to start the desktop agent")
            pg.click("#next:not([disabled])"); pg.wait_for_selector("#main h2:has-text('Dashboard')", timeout=60000)
            # 4. dashboard: honest live status
            pg.wait_for_function("document.querySelector('#hstat').textContent.includes('All services running')", timeout=60000); assert wait_for(l.agent_connected)
            txt = pg.inner_text("main"); assert "qwen2.5:3b" in txt and "Cloud use is OFF" in txt and "connected" in txt
            assert l.cfg["setup_complete"] and l.cfg["permissions"]["domains"] == ["example.com"]
            # 5. stop/start from the dashboard
            pg.click("[data-a=stop]"); pg.wait_for_function("document.querySelector('#hstat').textContent.includes('stopped')", timeout=30000); assert l.pm.services["backend"].state == "stopped"
            pg.click("[data-a=start]"); pg.wait_for_function("document.querySelector('#hstat').textContent.includes('All services running')", timeout=60000)
            # 6. settings: opt-in autostart
            pg.click("a[href='#settings']"); pg.wait_for_selector("#as"); assert not pg.is_checked("#as") and not l.autostart.is_enabled()
            pg.check("#as"); pg.click("#ss"); pg.wait_for_selector("text=Saved."); assert l.autostart.is_enabled() and l.cfg["autostart"]
            # 7. diagnostics: logs + secret-free bundle
            pg.click("a[href='#diagnostics']"); pg.wait_for_selector("text=System checks"); assert "backend is healthy" in pg.inner_text("main")
            z = zipfile.ZipFile(io.BytesIO(httpx.get(base + "/api/diagnostics/bundle", headers={"X-ONI-Control": l.control_token}).content)); blob = b"".join(z.read(n) for n in z.namelist())
            assert {"config.json", "status.json", "system.json"} <= set(z.namelist()) and l.secrets.get("admin_token").encode() not in blob and l.secrets.get("device_token").encode() not in blob
            b.close()
    finally:
        l.stop(); srv.should_exit = True
        l.autostart.disable()
        if prev_autostart: l.autostart.b.set(l.autostart.NAME, prev_autostart)

def test_chat_and_goals_pages_use_real_backend(tmp_path, fake_ollama_ephemeral):
    l = real_launcher(tmp_path / "home"); cport = free()
    l.cfg["setup_complete"] = True; l.save()
    app = build_control_app(l); srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cport, log_level="error")); threading.Thread(target=srv.run, daemon=True).start()
    assert wait_for(lambda: srv.started, 10); base = f"http://127.0.0.1:{cport}"
    try:
        assert l.start() and wait_for(lambda: l.pm.services["backend"].state == "running", 60)
        r = l.api("POST", "integrations/providers", json={"kind": "ollama", "url": fake_ollama_ephemeral, "model": "qwen2.5:3b"}); assert r.status_code == 200
        with sync_playwright() as pw:
            b = pw.chromium.launch(); pg = b.new_page(); pg.goto(f"{base}/#t={l.control_token}")
            pg.wait_for_selector("#main h2:has-text('Dashboard')", timeout=60000)
            pg.click("a[href='#chat']"); pg.wait_for_selector("#cin")
            pg.fill("#cin", "hello"); pg.click("#csend"); pg.wait_for_selector("text=hello from fake ollama", timeout=30000)
            assert pg.locator(".conv").count() >= 1
            pg.reload(); pg.wait_for_selector("#cin"); pg.wait_for_selector(".conv", timeout=30000); pg.click(".conv")
            pg.wait_for_selector("text=hello from fake ollama", timeout=30000)
            pg.click("a[href='#goals']"); pg.wait_for_selector("#gtext")
            pg.fill("#gtext", "say hello"); pg.click("#gcreate"); pg.wait_for_selector("text=say hello", timeout=30000)
            pg.wait_for_function("document.querySelector('#glist').innerText.includes('completed')", timeout=60000)
            pg.click("[data-open]"); pg.wait_for_selector("text=completed the requested goal", timeout=30000)
            b.close()
    finally:
        l.stop(); srv.should_exit = True
