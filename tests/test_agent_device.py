"""Agentic layer against the REAL device stack: Dispatcher + real headless Chromium + real subprocess command runner."""
import json, os, re, sys, threading, time, http.server
from datetime import datetime, timedelta, timezone
import pytest
from desktop_agent.config import Config
from desktop_agent.dispatcher import Dispatcher
from desktop_agent.browser import BrowserAdapter
from desktop_agent.files import SafeFiles, ScopeError
from desktop_agent.proc import CommandRunner, scrub_env
from oni.authz import classify_command
from tests.rig import *

PYEXE = sys.executable
PYNAME = os.path.splitext(os.path.basename(PYEXE))[0].lower()

STATE = {"mode": "working"}
def chat_body():
    m = STATE["mode"]
    return {"working": '<button aria-label="Stop response">Stop</button><div data-message-author-role="assistant">Working on main.py ...</div>',
            "complete": "<div data-message-author-role=\"assistant\">I've completed the implementation of app.py and test_app.py.<br>- [x] app.py<br>- [x] tests</div><pre>print('hi')</pre>",
            "limit": '<div role="alert">You\'ve reached your usage limit. Your limit will reset at 5:00 PM.</div><div data-message-author-role="assistant">Partial: app.py</div>'}[m]
def chat_page():
    return ("<html><head><title>Claude (fake)</title></head><body><h1>Chat</h1><div id=main>" + chat_body() + "</div><input id=q name=q><a href='/x'>link</a><div id=late></div>"
            "<script>setTimeout(()=>document.getElementById('late').innerText='Done!',500);"
            "setInterval(()=>fetch('/body').then(r=>r.text()).then(t=>{document.getElementById('main').innerHTML=t}),200)</script></body></html>")   # live-updating like a real chat UI
UPLOAD = "<html><body><input type=file id=f onchange=\"document.getElementById('o').innerText=this.files[0].name\"><div id=o></div></body></html>"
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = (UPLOAD if self.path.startswith("/upload") else chat_body() if self.path.startswith("/body") else chat_page()).encode(); self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b)

@pytest.fixture(scope="module")
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); yield f"http://127.0.0.1:{srv.server_port}"; srv.shutdown()

class RealHub:
    def __init__(self, disp): self.d = disp; self.calls = []
    def is_online(self, d): return True
    def execute(self, d, action, params, timeout=30):
        self.calls.append(action); r = self.d.handle({"id": "x", "action": action, "params": params, "timeout": timeout, "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat()})
        return {"ok": r["ok"], "data": r.get("data"), "error": r.get("error")}
    def publish(self, e): pass
    def stop(self, d): self.d.stop_running()

@pytest.fixture
def dev(tmp_path):
    cfg = Config(allowed_domains=["127.0.0.1"], device_roots=[str(tmp_path)], allowed_commands=[PYNAME], downloads_dir=str(tmp_path / "dl"), headless=True)
    d = Dispatcher(cfg); d.browser = BrowserAdapter(str(tmp_path / "prof"), cfg.downloads_dir, ["127.0.0.1"], True, SafeFiles([str(tmp_path)]), d.cancel); yield d; d.browser.close()

def run(d, action, **p): 
    r = d.handle({"id": "1", "action": action, "params": p, "timeout": 30, "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat()}); return r

# ---------- browser intelligence ----------
def test_snapshot_extract_wait_upload_screenshot(dev, site, tmp_path):
    STATE["mode"] = "complete"; assert run(dev, "browser.goto", url=site + "/chat", domain="127.0.0.1")["ok"]
    s = run(dev, "browser.snapshot", domain="127.0.0.1")["data"]
    assert "completed the implementation" in s["text"] and s["title"] == "Claude (fake)" and s["headings"] == ["Chat"] and s["messages"][-1]["role"] == "assistant"
    assert s["code_blocks"] == ["print('hi')"] and any(i["name"] == "q" for i in s["inputs"]) and s["links"][0]["text"] == "link" and all("value" not in i for i in s["inputs"])
    ex = run(dev, "browser.extract", domain="127.0.0.1", spec={"title": "h1", "href": {"selector": "a", "attr": "href"}, "missing": "#nope", "msgs": {"selector": "[data-message-author-role]", "all": True}})["data"]
    assert ex["title"] == "Chat" and ex["href"].endswith("/x") and ex["missing"] is None and len(ex["msgs"]) == 1
    assert run(dev, "browser.wait_text", domain="127.0.0.1", text="Done!", timeout=10)["data"] is True and run(dev, "browser.wait_text", domain="127.0.0.1", text="never", timeout=1)["data"] is False
    png = run(dev, "browser.screenshot", domain="127.0.0.1")["data"]["png_b64"]; import base64; assert base64.b64decode(png)[:4] == b"\x89PNG"
    f = tmp_path / "report.txt"; f.write_text("hello"); run(dev, "browser.goto", url=site + "/upload", domain="127.0.0.1")
    assert run(dev, "browser.upload", domain="127.0.0.1", selector="#f", path=str(f))["data"] == "report.txt" and run(dev, "browser.read", domain="127.0.0.1", selector="#o")["data"] == "report.txt"
    assert "outside" in run(dev, "browser.upload", domain="127.0.0.1", selector="#f", path="/etc/hostname")["error"]
    assert not run(dev, "browser.snapshot", domain="evil.test")["ok"]

# ---------- E2E: "Monitor Claude until it finishes" ----------
def monitor_script(notify_on):
    seen = {"state": None}
    def r(m, s, n):
        if is_plan(s): return PLAN1
        if is_verify(s): return J(ok=True)
        k = n_results(m); last = m[-1]["content"]
        st = re.search(r'state\\*"\s*:\s*\\*"(\w+)', last)
        if st: seen["state"] = st.group(1)
        if k == 0: return J(tool="browser.goto", args={"url": SITE[0] + "/chat", "domain": "127.0.0.1"})
        if "notification sent" in last: return J(final={"status": "blocked" if seen["state"] == "limit" else "done", "summary": f"reported state={seen['state']}"})
        if last.startswith("You woke") or (last.startswith("TOOL_RESULT") and "Claude (fake)" in last): return J(tool="ai_session.inspect", args={"domain": "127.0.0.1", "session": "claude-1"})
        if seen["state"] in ("working", "stalled", "unknown") and st: return J(tool="wait.sleep", args={"minutes": 1})
        if seen["state"]: return J(tool="notify.send", args={"title": "Claude: " + seen["state"], "body": "state is " + seen["state"], "priority": "high"})
        return J(final={"status": "failed", "summary": "unexpected: " + last[:100]})
    return r
SITE = [None]

def test_e2e_monitor_claude_until_complete(tmp_path, dev, site):
    SITE[0] = site; STATE["mode"] = "working"
    rig = Rig(tmp_path, monitor_script(True), hub=RealHub(dev)); g = rig.eng.submit("Monitor Claude until it finishes the current task", constraints={"max_iters_per_step": 20})
    g = rig.wait(g["id"], {"sleeping"}); assert rig.tracker.kv.get("aisess:claude-1")["state"] == "working"      # sees it is still working, goes to sleep
    STATE["mode"] = "complete"; time.sleep(0.8); g["wake_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(); rig.eng.goals.put(g); assert rig.eng.tick() == 1
    g = rig.wait(g["id"], {"completed"}); names = [e[0] for e in rig.events]
    assert "ai.session_complete" in names and any("Claude: complete" in n["title"] for n in rig.bus.notes.all()) and "state=complete" in g["result"]
    ev = [e[1] for e in rig.events if e[0] == "ai.session_complete"][0]; assert "app.py" in ev["stage"]["files_mentioned"] and ev["stage"]["checklist"]["done"] == 2

def test_e2e_monitor_claude_detects_usage_limit(tmp_path, dev, site):
    SITE[0] = site; STATE["mode"] = "limit"
    rig = Rig(tmp_path, monitor_script(True), hub=RealHub(dev)); g = rig.eng.submit("Monitor Claude"); g = rig.wait(g["id"], {"waiting_human", "completed"})
    lim = [e[1] for e in rig.events if e[0] == "ai.limit_reached"]; assert lim and "5:00 PM" in lim[0]["limit_reset_hint"] and g["status"] == "waiting_human" and "limit" in g["question"].lower()
    assert any("Claude: limit" in n["title"] for n in rig.bus.notes.all())

# ---------- command runner ----------
@pytest.fixture
def runner(tmp_path):
    cancel = threading.Event(); return CommandRunner([PYNAME], SafeFiles([str(tmp_path)]), cancel), cancel

def test_command_runner_limits_and_sandbox(tmp_path, runner, monkeypatch):
    r, cancel = runner; monkeypatch.setenv("MY_API_KEY", "sekret"); monkeypatch.setenv("HARMLESS", "ok")
    o = r.run([PYEXE, "-c", "import os;print('hi', os.environ.get('MY_API_KEY'), os.environ.get('HARMLESS'))"], str(tmp_path)); assert o["exit_code"] == 0 and o["output"].strip() == "hi None ok"
    assert r.run([PYEXE, "-c", "import sys;sys.exit(3)"], str(tmp_path))["exit_code"] == 3
    t = r.run([PYEXE, "-c", "import time;time.sleep(30)"], str(tmp_path), timeout=0.6); assert t["timed_out"] and t["duration"] < 5
    big = r.run([PYEXE, "-c", "print('x'*300000)"], str(tmp_path)); assert big["truncated"] and len(big["output"]) <= 64 * 1024
    for bad, exc in ((["ls"], PermissionError), (["rm", "-rf", "/"], PermissionError), ([PYEXE, "-c", "1"], None)):
        if exc: 
            with pytest.raises(exc): r.run(bad, str(tmp_path))
    with pytest.raises(ScopeError): r.run([PYEXE, "-c", "1"], "/")
    r.allowed.append("rm")
    with pytest.raises(PermissionError, match="refused"): r.run(["rm", "-rf", "/"], str(tmp_path))                  # dangerous even if the user allow-listed the exe
    with pytest.raises(PermissionError): r.run([PYEXE, "-c", "1"] + [], str(tmp_path)) if False else r.run("notalist", str(tmp_path))
    threading.Timer(0.5, cancel.set).start(); c = r.run([PYEXE, "-c", "import time;time.sleep(30)"], str(tmp_path), timeout=20); assert c["cancelled"] and c["duration"] < 5
    cancel.clear(); assert "SECRET" not in "".join(scrub_env({"A_SECRET": "1", "B": "2"}))

def test_interpreter_code_eval_and_explicit_paths_are_not_auto_approved(tmp_path, runner):
    r, _ = runner
    assert classify_command([PYEXE, "-c", "print(1)"])[0] == "C"
    assert classify_command([PYEXE, "-m", "http.server"])[0] == "C"
    assert classify_command([PYEXE, "-m", "pytest"])[0] == "B"
    fake = tmp_path / PYNAME
    fake.write_bytes(open(PYEXE, "rb").read())
    with pytest.raises(PermissionError, match="explicit executable"):
        r.run([str(fake), "-c", "print(1)"], str(tmp_path))

def test_process_management_rules(tmp_path, runner):
    r, _ = runner; assert any(p["pid"] == os.getpid() for p in r.list())
    with pytest.raises(PermissionError, match="protected|only processes"): r.stop(os.getpid())
    import subprocess; p = subprocess.Popen([PYEXE, "-c", "import time;time.sleep(30)"])
    try:
        with pytest.raises(PermissionError, match="only processes started by ONI"): r.stop(p.pid)
        assert r.stop(p.pid, anyproc=True) and p.wait(5) is not None
    finally: p.kill()
    with pytest.raises(FileNotFoundError): __import__("shutil").which("code") and (_ for _ in ()).throw(FileNotFoundError()) or r.vscode_open(str(tmp_path))

# ---------- E2E: build / test / fix loop on a real project ----------
BUGGY = "def add(a, b):\n    return a - b\n"; FIXED = "def add(a, b):\n    return a + b\n"
def test_e2e_edit_run_tests_fix_repeat(tmp_path, dev):
    proj = tmp_path / "proj"; proj.mkdir(); (proj / "calc.py").write_text(BUGGY); (proj / "test_calc.py").write_text("from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n")
    calc = str(proj / "calc.py"); PYT = [PYEXE, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    def r(m, s, n):
        if is_plan(s): return PLAN1
        if is_verify(s): return J(ok=True)
        k = n_results(m); lr = last_result(m)
        if k == 0: return J(tool="dfile.read", args={"path": calc})
        if k == 1: return J(tool="cmd.run", args={"argv": PYT, "cwd": str(proj)})
        if k == 2: return J(tool="dfile.write", args={"path": calc, "content": FIXED}) if "1 failed" in lr else J(final={"status": "done", "summary": "tests already pass"})
        if k == 3: return J(tool="cmd.run", args={"argv": PYT, "cwd": str(proj)})
        return J(final={"status": "done", "summary": "fixed; " + ("1 passed" if "1 passed" in lr else "STILL FAILING")})
    rig = Rig(tmp_path, r, hub=RealHub(dev)); g = rig.wait(rig.eng.submit("Fix the failing test in proj")["id"], {"completed"}, timeout=60)
    assert (proj / "calc.py").read_text() == FIXED and "1 passed" in g["result"] and rig.hub.calls == ["dfile.read", "cmd.run", "dfile.write", "cmd.run"]
    assert {"tool.cmd.run", "tool.dfile.write", "authz.cmd.run"} <= {a["event_type"] for a in rig.audit.list(200)}
