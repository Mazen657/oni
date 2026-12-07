"""Platform-independent command dispatcher: expiry, halt/emergency stop, local scope enforcement, routing to adapters."""
import base64, threading, time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FTimeout
from .files import SafeFiles, ScopeError
from .config import Config
from .proc import CommandRunner

class Halted(RuntimeError): pass

class Dispatcher:
    def __init__(self, cfg: Config, ui=None, browser=None, screen=None, vision=None, on_progress=None):
        self.cfg, self.ui, self.browser, self.screen, self.vision = cfg, ui, browser, screen, vision
        self.files = SafeFiles(cfg.device_roots); self.cancel = threading.Event(); self.halted = False
        self.on_progress = on_progress or (lambda s: None); self.pool = ThreadPoolExecutor(4, thread_name_prefix="oni-cmd")
        self.current = None; self.cmd = CommandRunner(cfg.allowed_commands, self.files, self.cancel)

    # ----- emergency controls (independent of the server and of any LLM)
    def stop_running(self): self.cancel.set()
    def halt(self): self.halted = True; self.cancel.set()           # emergency stop: refuse everything until resumed locally
    def resume(self): self.halted = False; self.cancel.clear()
    def clear_cancel(self): self.cancel.clear()

    def _app_ok(self, app): return str(app or "").lower() in [a.lower() for a in self.cfg.allowed_apps]

    def handle(self, msg: dict) -> dict:
        cid = msg["id"]
        def fail(e): return {"type": "result", "id": cid, "ok": False, "error": str(e)}
        if self.halted: return fail("device is halted (emergency stop)")
        try:
            exp = datetime.fromisoformat(msg["expires_at"])
            if exp < datetime.now(timezone.utc): return fail("command expired (not replayed)")
        except Exception: return fail("command missing a valid expiry")
        self.cancel.clear(); self.current = msg["action"]; self.on_progress(msg["action"])
        fut = self.pool.submit(self._run, msg["action"], msg.get("params", {}), float(msg.get("timeout", 30)))
        try:
            data = fut.result(float(msg.get("timeout", 30)) + 1)
            return {"type": "result", "id": cid, "ok": True, "data": data}
        except FTimeout:
            self.cancel.set(); return fail("timeout")
        except Exception as e: return fail(e)
        finally: self.current = None; self.on_progress(None)

    def _check_cancel(self):
        if self.cancel.is_set(): raise Halted("cancelled")

    def _run(self, action, p, timeout):
        self._check_cancel()
        if action.startswith("verify:"): return self._verify(action[7:], p, timeout)
        if action.startswith("dfile."): return self._file(action[6:], p)
        if action == "app.open": self._need_app(p); return self.ui.open_app(p["app"], self.cfg.app_paths.get(p["app"].lower()), timeout)
        if action in ("ui.click", "ui.type", "ui.read", "ui.wait"):
            self._need_app(p); self._need("ui")
            return getattr(self.ui, action[3:])(p["app"], p.get("automation_id"), p.get("name"), p.get("role"), *( [p["text"]] if action == "ui.type" else []), timeout=timeout)
        if action == "vision.click":
            self._need_app(p); self._need("vision"); self._need("screen")
            return self._vision_click(p, timeout)
        if action == "screenshot":
            self._need("screen"); png = self.screen.capture(p.get("app")); return {"png_b64": base64.b64encode(png).decode()}
        if action == "cmd.run": return self.cmd.run(p["argv"], p["cwd"], min(float(p.get("timeout", timeout)), 900), p.get("stdin"))
        if action == "proc.list": return self.cmd.list()
        if action == "proc.stop": return self.cmd.stop(p["pid"], bool(p.get("any")))
        if action == "vscode.open": return self.cmd.vscode_open(p["path"], p.get("line"))
        if action.startswith("browser."):
            self._need("browser"); b = self.browser; d = p.get("domain") or p.get("url")
            if action == "browser.goto": return b.goto(p["url"], p["domain"], timeout)
            if action == "browser.click": return b.click(p["domain"], p["selector"], timeout)
            if action == "browser.fill": return b.fill(p["domain"], p["selector"], p["value"], timeout, bool(p.get("sensitive")))
            if action == "browser.read": return b.read(p["domain"], p["selector"], timeout)
            if action == "browser.download": return b.download(p["domain"], p["selector"], p["save_as"], timeout)
            if action == "browser.snapshot": return b.snapshot(p["domain"], timeout)
            if action == "browser.extract": return b.extract(p["domain"], p["spec"], timeout)
            if action == "browser.wait_text": return b.wait_text(p["domain"], p["text"], timeout, bool(p.get("regex")))
            if action == "browser.upload": return b.upload(p["domain"], p["selector"], p["path"], timeout)
            if action == "browser.screenshot": return {"png_b64": base64.b64encode(b.screenshot(p["domain"])).decode()}
        raise ValueError(f"unsupported action {action}")

    def _need(self, what):
        if getattr(self, what) is None: raise RuntimeError(f"{what} adapter not available on this device")
    def _need_app(self, p):
        if not self._app_ok(p.get("app")): raise PermissionError(f"application not allowed on this device: {p.get('app')}")

    def _file(self, op, p):
        f = self.files
        if op == "exists": return f.exists(p["path"])
        if op == "read": return f.read(p["path"])
        if op == "write": return f.write(p["path"], p.get("content", ""))
        if op == "move": return f.move(p["src"], p["dst"])
        if op == "copy": return f.copy(p["src"], p["dst"])
        if op == "delete": return f.delete(p["path"])
        raise ValueError(op)

    def _vision_click(self, p, timeout):
        from . import vision
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._check_cancel(); import cv2, numpy as np
            screen = cv2.imdecode(np.frombuffer(self.screen.capture(p["app"]), np.uint8), cv2.IMREAD_COLOR); hit = None
            if p.get("template_b64"): 
                h = vision.find_template(screen, vision.decode_image(p["template_b64"]), float(p.get("threshold", 0.9)))
                hit = h[:2] if h else None
            elif p.get("text"): hit = vision.ocr_find_text(screen, p["text"])
            if hit: self.ui.click_at(p["app"], hit[0], hit[1]); return {"x": hit[0], "y": hit[1]}
            time.sleep(0.5)
        raise RuntimeError("visual target not found")

    def _verify(self, check, p, timeout):
        if check in ("file_exists", "file_missing", "file_contains"):
            if check == "file_contains": return p["text"] in self.files.read(p["path"])
            e = self.files.exists(p["path"]); return e if check == "file_exists" else not e
        if check == "url_contains": self._need("browser"); return self.browser.url_contains(p["text"])
        if check in ("element_exists", "text_equals"):
            if p.get("domain"):
                self._need("browser")
                return self.browser.element_exists(p["domain"], p["selector"], min(timeout, 5)) if check == "element_exists" else \
                    self.browser.text_equals(p["domain"], p["selector"], p["text"], min(timeout, 5))
            self._need_app(p); self._need("ui")
            return self.ui.exists(p["app"], p.get("automation_id"), p.get("name"), timeout=min(timeout, 5)) if check == "element_exists" else \
                self.ui.text_equals(p["app"], p.get("automation_id"), p.get("name"), p["text"], timeout=min(timeout, 5))
        raise ValueError(f"unknown check {check}")
