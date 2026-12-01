"""Desktop agent tests: everything platform-independent runs for real here (real Chromium via Playwright, real OpenCV/Tesseract,
real WebSocket connection to a real server). Windows-only adapters (pywinauto, pynput, tray) are exercised by tests/windows/."""
import asyncio, base64, os, socket, threading, time, http.server, json
from datetime import datetime, timedelta, timezone
import numpy as np, pytest, httpx, uvicorn
from desktop_agent.files import SafeFiles, ScopeError
from desktop_agent.config import Config
from desktop_agent.dispatcher import Dispatcher
from desktop_agent.browser import BrowserAdapter, BrowserError
from desktop_agent.observer import Observer
from desktop_agent.recorder import Recorder
from desktop_agent.client import AgentClient
from desktop_agent import vision
from oni.app import create_app
from oni.authz import Policy
from oni.llm import ModelRouter, Provider

TOKEN = "admin-token-0123456789"; ADMIN = {"Authorization": "Bearer " + TOKEN}
class Echo(Provider):
    name = "echo"
    def generate(self, p, s="", timeout=30): return "ok"

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def exp(sec=60): return (datetime.now(timezone.utc) + timedelta(seconds=sec)).isoformat()

PAGE = b"""<html><body><input id=q name=q><input id=pw type=password name=password>
<button id=go onclick="document.getElementById('out').innerText='Result: '+document.getElementById('q').value">Go</button>
<div id=out></div><a id=dl href="/report.csv" download>Download</a></body></html>"""
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/report.csv"):
            self.send_response(200); self.send_header("Content-Type", "text/csv"); self.send_header("Content-Disposition", 'attachment; filename="report.csv"'); self.end_headers(); self.wfile.write(b"a,b\n1,2\n")
        else: self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(PAGE)

@pytest.fixture(scope="module")
def site():
    port = free_port(); srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}/"; srv.shutdown()

@pytest.fixture
def browser(tmp_path):
    root = tmp_path / "dl"; root.mkdir()
    b = BrowserAdapter(str(tmp_path / "profile"), str(root), ["127.0.0.1", "example.com"], headless=True, files=SafeFiles([str(tmp_path)])); yield b; b.close()

# ---------- files ----------
def test_safefiles_scope_traversal_symlink_overwrite(tmp_path):
    root = tmp_path / "r"; root.mkdir(); out = tmp_path / "outside"; out.mkdir(); (out / "s.txt").write_text("secret")
    f = SafeFiles([str(root)]); f.write(str(root / "a.txt"), "hi"); assert f.read(str(root / "a.txt")) == "hi"
    for bad in (str(out / "s.txt"), str(root / ".." / "outside" / "s.txt")):
        with pytest.raises(ScopeError): f.read(bad)
    os.symlink(str(out), str(root / "link"))
    with pytest.raises(ScopeError): f.read(str(root / "link" / "s.txt"))                    # symlink escape
    f.write(str(root / "b.txt"), "x")
    with pytest.raises(FileExistsError): f.move(str(root / "a.txt"), str(root / "b.txt"))
    assert f.read(str(root / "b.txt")) == "x"
    (root / "d").mkdir()
    with pytest.raises(IsADirectoryError): f.delete(str(root / "d"))
    assert f.delete(str(root / "a.txt")) and not f.exists(str(root / "a.txt"))

# ---------- dispatcher ----------
def disp(tmp_path, **kw):
    cfg = Config(allowed_apps=["notepad"], allowed_domains=["127.0.0.1"], device_roots=[str(tmp_path)]); return Dispatcher(cfg, **kw), cfg
def cmd(action, params=None, **k): return {"id": "c1", "action": action, "params": params or {}, "expires_at": k.get("exp", exp()), "timeout": k.get("timeout", 5)}

def test_dispatcher_expiry_halt_scope_and_files(tmp_path):
    d, _ = disp(tmp_path)
    assert d.handle(cmd("dfile.write", {"path": str(tmp_path / "a.txt"), "content": "x"}))["ok"]
    assert d.handle(cmd("verify:file_contains", {"path": str(tmp_path / "a.txt"), "text": "x"}))["data"] is True
    assert "expired" in d.handle(cmd("dfile.exists", {"path": "x"}, exp=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()))["error"]
    assert "outside" in d.handle(cmd("dfile.read", {"path": "/etc/passwd"}))["error"]
    assert "not allowed" in d.handle(cmd("ui.click", {"app": "calc", "name": "x"}))["error"]
    assert "not available" in d.handle(cmd("ui.click", {"app": "notepad", "name": "x"}))["error"]
    assert "unsupported" in d.handle(cmd("rm.everything"))["error"]
    d.halt(); r = d.handle(cmd("dfile.exists", {"path": str(tmp_path)})); assert not r["ok"] and "halted" in r["error"]
    d.resume(); assert d.handle(cmd("dfile.exists", {"path": str(tmp_path)}))["ok"]

def test_dispatcher_timeout_returns_failure(tmp_path):
    class Slow:
        def open_app(self, *a): time.sleep(3)
    d, _ = disp(tmp_path, ui=Slow()); r = d.handle(cmd("app.open", {"app": "notepad"}, timeout=0.3)); assert not r["ok"] and r["error"] == "timeout"

# ---------- vision (real OpenCV + Tesseract) ----------
def test_vision_template_match_and_ocr():
    import cv2
    screen = np.full((300, 500, 3), 255, np.uint8); cv2.rectangle(screen, (200, 100), (260, 140), (0, 0, 200), -1); cv2.putText(screen, "OK", (205, 130), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
    tmpl = screen[100:141, 200:261].copy(); hit = vision.find_template(screen, tmpl); assert hit and abs(hit[0] - 230) <= 2 and abs(hit[1] - 120) <= 2
    assert vision.find_template(np.full((300, 500, 3), 255, np.uint8), tmpl) is None                   # absent -> no blind click
    t = np.full((120, 480, 3), 255, np.uint8); cv2.putText(t, "Submit", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
    assert vision.ocr_find_text(t, "Submit", lang="eng") is not None

def test_dispatcher_vision_click_uses_live_match(tmp_path):
    import cv2
    screen = np.full((200, 300, 3), 255, np.uint8); cv2.circle(screen, (150, 100), 20, (0, 0, 0), -1)
    png = cv2.imencode(".png", screen)[1].tobytes(); tmpl = cv2.imencode(".png", screen[70:131, 120:181])[1].tobytes()
    class Scr:
        def capture(self, app=None): return png
    clicks = []
    class UI:
        def click_at(self, app, x, y): clicks.append((x, y))
    d, _ = disp(tmp_path, ui=UI(), screen=Scr(), vision=vision)
    r = d.handle(cmd("vision.click", {"app": "notepad", "template_b64": base64.b64encode(tmpl).decode()})); assert r["ok"] and abs(clicks[0][0] - 150) <= 2
    miss = cv2.imencode(".png", np.full((30, 30, 3), 128, np.uint8))[1].tobytes()
    assert not d.handle(cmd("vision.click", {"app": "notepad", "template_b64": base64.b64encode(miss).decode()}, timeout=1))["ok"]

# ---------- browser (real Chromium) ----------
def test_browser_actions_guards_and_download(browser, site, tmp_path):
    assert browser.goto(site, "127.0.0.1")["url"] == site
    browser.fill("127.0.0.1", "#q", "hello"); browser.click("127.0.0.1", "#go")
    assert browser.read("127.0.0.1", "#out") == "Result: hello" and browser.text_equals("127.0.0.1", "#q", "hello")
    assert browser.element_exists("127.0.0.1", "#go") and not browser.element_exists("127.0.0.1", "#nope", timeout=0.5)
    with pytest.raises(Exception, match="password"): browser.fill("127.0.0.1", "#pw", "x")             # refuses un-flagged secrets
    browser.fill("127.0.0.1", "#pw", "x", sensitive=True)
    with pytest.raises(BrowserError, match="does not match"): browser.click("example.com", "#go")       # page host != claimed domain
    with pytest.raises(BrowserError, match="not allowed"): browser.goto("https://evil.test/", "evil.test")
    target = str(tmp_path / "dl" / "report.csv"); assert browser.download("127.0.0.1", "#dl", target) == os.path.realpath(target) and open(target).read().startswith("a,b")
    with pytest.raises(BrowserError, match="exists"): browser.download("127.0.0.1", "#dl", target)       # no silent overwrite
    with pytest.raises(ScopeError): browser.download("127.0.0.1", "#dl", "/tmp/elsewhere/report.csv")

def test_browser_recording_redacts_and_has_no_keystrokes(browser, site):
    events = []; browser.goto(site, "127.0.0.1"); browser.start_recording(events.append)
    def user():
        pg = browser._page; pg.fill("#q", "cairo"); pg.locator("#q").dispatch_event("change"); pg.fill("#pw", "hunter2-secret"); pg.locator("#pw").dispatch_event("change"); pg.click("#go")
    browser._run(user); time.sleep(0.3); browser.stop_recording()
    types = [(e["type"], (e.get("target") or {}).get("selector")) for e in events]
    assert ("type", "#q") in types and ("click", "#go") in types
    pw = [e for e in events if e["type"] == "type" and e["target"]["selector"] == "#pw"][0]; assert pw["value"] is None and pw["redacted"]
    assert "hunter2" not in json.dumps(events) and not any(e["type"] == "key" for e in events)

# ---------- observer / recorder ----------
def test_observer_privacy():
    sent = []; apps = iter([("chrome", "Mail bob@x.com"), ("keepassxc", "vault"), ("chrome", "Mail"), ("excel", "Sheet")])
    o = Observer(sent.append, sampler=lambda: next(apps), min_seconds=0); o.configure(False)
    o.tick(); assert sent == []                                                          # disabled: nothing captured
    o.configure(True, ["keepass"]); o.tick(); o.tick(); o.tick(); o.tick()
    assert [s["data"]["app"] for s in sent] == ["chrome", "chrome"] and all("bob@" not in s["data"]["title"] for s in sent) and not any("vault" in json.dumps(s) for s in sent)
    assert all(set(s["data"]) == {"app", "category", "title", "started_at", "ended_at"} for s in sent)
    o.recording = True; o.tick(); n = len(sent); o.sampler = lambda: ("x", "y"); o.tick(); o.tick(); assert len(sent) == n   # paused while Teach Mode records

def test_recorder_indicator_limit_and_stop(browser, site):
    sent = []; shown = []
    class Ind:
        def show(self): shown.append("show")
        def hide(self): shown.append("hide")
    browser.goto(site, "127.0.0.1"); r = Recorder(sent.append, None, browser, None, Ind(), checkpoints if False else (), screenshot_checkpoints=False) if False else Recorder(sent.append, None, browser, None, Ind(), screenshot_checkpoints=False)
    r.start("s1", deadline_ts=time.time() + 1.0); assert shown == ["show"]
    browser._run(lambda: browser._page.click("#go")); time.sleep(0.4)
    assert any(m["type"] == "recording_event" for m in sent)
    time.sleep(1.5); assert not r.active and shown == ["show", "hide"] and sent[-1] == {"type": "recording_stopped", "session_id": "s1", "reason": "limit_reached"}
    n = len(sent); browser._run(lambda: browser._page.click("#go")); time.sleep(0.3); assert len(sent) == n   # nothing leaks after stop

# ---------- real server + real client ----------
class Live:
    def __init__(self, tmp, port=None, db=None):
        self.port = port or free_port(); self.tmp = tmp
        self.app = create_app(db or str(tmp / "oni.db"), TOKEN, ModelRouter([Echo()]), artifacts_dir=str(tmp / "art"),
            policy=Policy(allowed_roots=[str(tmp)], device_roots=[str(tmp)], allowed_domains=["127.0.0.1"], allow_b_auto=True), rate_per_minute=100000)
        self.srv = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error", ws_ping_interval=None))
        self.t = threading.Thread(target=self.srv.run, daemon=True); self.t.start()
        for _ in range(100):
            try: httpx.get(self.url + "/api/v1/agent/status", headers=ADMIN, timeout=1); break
            except Exception: time.sleep(0.1)
    @property
    def url(self): return f"http://127.0.0.1:{self.port}"
    def stop(self): self.srv.should_exit = True; self.t.join(10)
    def api(self, m, path, **kw): return httpx.request(m, self.url + "/api/v1" + path, headers=ADMIN, timeout=30, **kw)
    def pair_desktop(self):
        code = self.api("POST", "/devices/pairing", json={"kind": "desktop"}).json()["code"]
        return httpx.post(self.url + "/api/v1/devices/register", json={"code": code, "name": "pc"}).json()

class Agent:
    def __init__(self, live, tmp, with_browser=True, max_backoff=2):
        self.reg = live.pair_desktop(); self.cfg = Config(server_url=live.url, device_id=self.reg["device_id"], allowed_domains=["127.0.0.1"], device_roots=[str(tmp)],
                                                          downloads_dir=str(tmp / "downloads"), headless=True, heartbeat_seconds=1)
        self.d = Dispatcher(self.cfg); self.b = None
        if with_browser:
            self.b = BrowserAdapter(str(tmp / "prof"), self.cfg.downloads_dir, ["127.0.0.1"], True, SafeFiles([str(tmp)]), self.d.cancel); self.d.browser = self.b
        self.rec = Recorder(None, None, self.b, None, None, screenshot_checkpoints=False); self.obs = Observer(None)
        self.c = AgentClient(self.cfg, self.reg["token"], self.d, self.rec, self.obs, max_backoff=max_backoff)
        self.t = threading.Thread(target=lambda: asyncio.run(self.c.run()), daemon=True); self.t.start()
    def wait_connected(self, timeout=15):
        end = time.time() + timeout
        while time.time() < end and not self.c.connected: time.sleep(0.05)
        assert self.c.connected
    def close(self):
        self.c.stop()
        if self.b: self.b.close()

def wait_exec(live, eid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        e = live.api("GET", f"/executions/{eid}").json()
        if e["status"] not in ("queued", "running"): return e
        time.sleep(0.2)
    raise AssertionError("execution did not finish")

def test_client_reconnects_after_server_restart_within_30s(tmp_path):
    live = Live(tmp_path); ag = Agent(live, tmp_path, with_browser=False); ag.wait_connected()
    port, db = live.port, str(tmp_path / "oni.db"); live.stop(); time.sleep(0.5); assert not ag.c.connected
    t0 = time.time(); live2 = Live(tmp_path, port, db)
    try:
        ag.wait_connected(30); assert time.time() - t0 < 30
        assert live2.api("GET", "/devices").json()[0]["connected"]
    finally: ag.close(); live2.stop()

def test_revoked_device_stops_retrying_and_bad_token_rejected(tmp_path):
    live = Live(tmp_path)
    try:
        ag = Agent(live, tmp_path, with_browser=False); ag.wait_connected(); live.api("DELETE", f"/devices/{ag.reg['device_id']}")
        end = time.time() + 10
        while time.time() < end and not ag.c.unauthorized: time.sleep(0.1)
        assert not ag.c.connected and (ag.c.unauthorized or ag.c.attempts >= 1)
        bad = AgentClient(ag.cfg, "not-a-real-token", Dispatcher(ag.cfg)); t = threading.Thread(target=lambda: asyncio.run(bad.run()), daemon=True); t.start(); t.join(10)
        assert bad.unauthorized and not t.is_alive()
    finally: live.stop()

def test_e2e_teach_analyze_skill_execute_verified(tmp_path, site):
    """The whole product loop on real components: Teach Mode -> analyzer -> skill -> test -> approve -> publish -> execute -> verify."""
    live = Live(tmp_path); ag = Agent(live, tmp_path); 
    try:
        ag.wait_connected(); did = ag.reg["device_id"]
        # 1) user starts Teach Mode from the app and demonstrates in the browser
        s = live.api("POST", "/monitoring/teach/start", json={"device_id": did, "name": "Report", "objective": ""}).json()
        for _ in range(100):
            if ag.rec.active: break
            time.sleep(0.05)
        assert ag.rec.active
        ag.b.goto(site, "127.0.0.1"); time.sleep(0.2)
        def user():
            pg = ag.b._page; pg.fill("#q", "daily"); pg.locator("#q").dispatch_event("change"); pg.fill("#pw", "demo-pass"); pg.locator("#pw").dispatch_event("change")
            pg.click("#go")
            with pg.expect_download() as di: pg.click("#dl")
        ag.b._run(user); time.sleep(0.5)
        live.api("POST", "/monitoring/teach/stop", json={"session_id": s["id"]}); time.sleep(0.3)
        assert not ag.rec.active
        ev = live.api("GET", f"/monitoring/sessions/{s['id']}").json()["events"]; assert "demo-pass" not in json.dumps(ev)
        # 2) analyze -> clarify -> skill
        w = live.api("POST", "/workflows/analyze", json={"session_ids": [s["id"]], "name": "Daily report"}).json(); assert w["status"] == "needs_clarification"
        w = live.api("POST", f"/workflows/{w['id']}/resolve", json={"objective": "Search and download the daily report"}).json(); assert w["status"] == "draft", w["questions"]
        assert [x["action"] for x in w["steps"]][-1] == "browser.download" and any(i["sensitive"] for i in w["inputs"])
        sk = live.api("POST", f"/workflows/{w['id']}/skill").json(); sid = sk["id"]
        dl = str(tmp_path / "downloads" / "report.csv"); assert not os.path.exists(dl)
        # 3) review -> controlled test -> approve -> publish
        for st in ("analyzed", "reviewed"): assert live.api("POST", f"/skills/{sid}/advance/{st}").status_code == 200
        pw_input = [i["name"] for i in w["inputs"] if i["sensitive"]][0]
        t = live.api("POST", f"/skills/{sid}/test", json={"device_id": did, "inputs": {pw_input: "run-time-secret"}}).json(); te = wait_exec(live, t["id"])
        assert te["status"] == "completed" and te["verification"] == "verified", te
        assert os.path.exists(dl) and "run-time-secret" not in json.dumps(te)
        os.remove(dl)
        for st in ("tested", "approved", "published"): assert live.api("POST", f"/skills/{sid}/advance/{st}").status_code == 200
        # 4) real execution of the published, immutable version; idempotency prevents a duplicate run
        body = {"device_id": did, "inputs": {pw_input: "run-time-secret"}, "idempotency_key": "run-1"}
        e1 = live.api("POST", f"/skills/{sid}/execute", json=body).json(); done = wait_exec(live, e1["id"])
        assert done["status"] == "completed" and done["verification"] == "verified" and done["skill_version"] == 1 and os.path.exists(dl)
        e2 = live.api("POST", f"/skills/{sid}/execute", json=body).json(); assert e2["id"] == e1["id"]
        assert all(r["verification"] in ("passed", "n/a") for r in done["steps"])
        # 5) audit trail covers agent-initiated actions
        types = {a["event_type"] for a in live.api("GET", "/agent/activity", params={"limit": 500}).json()}; assert {"skill.execute", "teach.start", "authz.browser.click", "skill.finish"} <= types
        # 6) a failed step is detected and reported (site element missing), not assumed successful
        os.remove(dl); d = {"steps": [{"id": "g", "action": "browser.goto", "params": {"url": site, "domain": "127.0.0.1"}},
            {"id": "c", "action": "browser.click", "timeout": 1, "params": {"domain": "127.0.0.1", "selector": "#does-not-exist"}, "verify": {"type": "device", "check": "element_exists", "params": {"domain": "127.0.0.1", "selector": "#go"}}}]}
        bad = live.api("POST", "/skills", json={"name": "bad", "definition": d}).json()
        r = live.api("POST", f"/skills/{bad['id']}/test", json={"device_id": did}).json(); fe = wait_exec(live, r["id"]); assert fe["status"] == "failed" and "c" in fe["error_summary"]
    finally: ag.close(); live.stop()

def test_e2e_emergency_stop_and_policy_denial_never_reach_browser(tmp_path, site):
    live = Live(tmp_path); ag = Agent(live, tmp_path)
    try:
        ag.wait_connected(); did = ag.reg["device_id"]
        d = {"steps": [{"id": "g", "action": "browser.goto", "params": {"url": "https://evil.test/", "domain": "evil.test"}}]}
        s = live.api("POST", "/skills", json={"name": "evil", "definition": d}).json(); r = live.api("POST", f"/skills/{s['id']}/test", json={"device_id": did}).json()
        e = wait_exec(live, r["id"]); assert e["steps"][0]["status"] == "denied" and ag.b._page is None            # server policy denied; browser never even started
        ag.c.emergency_stop(); time.sleep(0.5)
        assert live.api("GET", "/agent/status").json()["paused"] is True and ag.d.halted
        ok = {"steps": [{"id": "g", "action": "browser.goto", "params": {"url": site, "domain": "127.0.0.1"}}]}
        s2 = live.api("POST", "/skills", json={"name": "ok", "definition": ok}).json(); r2 = live.api("POST", f"/skills/{s2['id']}/test", json={"device_id": did}).json()
        e2 = wait_exec(live, r2["id"]); assert e2["status"] == "failed" and "paused" in e2["steps"][0]["error"]
    finally: ag.close(); live.stop()
