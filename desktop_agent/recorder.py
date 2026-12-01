"""Teach Mode recorder (device side). Records UI interactions for ONE explicitly started, time-limited session.
Privacy by design: NO keystroke logging — typed text is captured as the *final value of a field* when focus leaves it,
and password / sensitive fields never have values captured. A visible indicator is shown while recording."""
import threading, time
from .privacy import is_sensitive, categorize

class Recorder:
    def __init__(self, send, ui=None, browser=None, screen=None, indicator=None, excluded_apps=(), excluded_domains=(), screenshot_checkpoints=True):
        self.send, self.ui, self.browser, self.screen, self.indicator = send, ui, browser, screen, indicator
        self.excluded_apps, self.excluded_domains = [a.lower() for a in excluded_apps], list(excluded_domains)
        self.session_id = None; self.active = False; self._t0 = 0; self._deadline = 0; self._threads = []; self._listener = None
        self.checkpoints = screenshot_checkpoints; self._last_focus = None; self.lock = threading.Lock()

    def start(self, session_id, deadline_ts=None, max_minutes=30):
        with self.lock:
            if self.active: raise RuntimeError("already recording")
            self.session_id, self.active, self._t0 = session_id, True, time.time()
            self._deadline = deadline_ts or (self._t0 + max_minutes * 60)
        if self.indicator: self.indicator.show()                       # visible recording indicator
        if self.browser: self.browser.start_recording(self._emit_raw, self.excluded_domains)
        if self.ui: self._start_windows_listeners()
        t = threading.Thread(target=self._watchdog, daemon=True); t.start(); self._threads.append(t)

    def stop(self, reason="user"):
        with self.lock:
            if not self.active: return
            self.active = False                                          # events stop being forwarded immediately
        if self.browser: self.browser.stop_recording()
        if self._listener:
            try: self._listener.stop()
            except Exception: pass
            self._listener = None
        if self.indicator: self.indicator.hide()
        self.send({"type": "recording_stopped", "session_id": self.session_id, "reason": reason})

    def _watchdog(self):
        while self.active:
            if time.time() >= self._deadline: self.stop("limit_reached"); return
            time.sleep(0.5)

    def _emit_raw(self, ev):
        if not self.active: return
        app = (ev.get("app") or (ev.get("target") or {}).get("app") or "").lower()
        if app and any(x in app for x in self.excluded_apps): return
        ev.setdefault("t", round(time.time() - self._t0, 3))
        t = ev.get("target") or {}
        if ev.get("type") == "type" and (t.get("is_password") or is_sensitive(t.get("name"), t.get("automation_id"), t.get("selector"))):
            ev["value"] = None; ev["redacted"] = True
        self.send({"type": "recording_event", "session_id": self.session_id, "event": ev})
        if self.checkpoints and self.screen and ev["type"] in ("navigate", "download"):
            try:
                import base64
                self.send({"type": "recording_screenshot", "session_id": self.session_id, "label": ev["type"], "png_b64": base64.b64encode(self.screen.capture()).decode()})
            except Exception: pass

    # ---- Windows: mouse clicks resolved to UIA elements; typing via focus-leave value capture (no key hooks)
    def _start_windows_listeners(self):
        from pynput import mouse
        def on_click(x, y, button, pressed):
            if pressed and self.active:
                el = self.ui.element_from_point(x, y)
                if el and not el.get("is_password"):
                    self._emit_raw({"type": "click", "app": el.get("app", ""), "target": {k: el.get(k) for k in ("automation_id", "name", "role", "app")}})
        self._listener = mouse.Listener(on_click=on_click); self._listener.start()
        t = threading.Thread(target=self._poll_focus, daemon=True); t.start(); self._threads.append(t)

    def _poll_focus(self):
        while self.active:
            cur = self.ui.focused_element()
            last = self._last_focus
            if last and (not cur or cur.get("automation_id") != last.get("automation_id") or cur.get("name") != last.get("name")):
                if last.get("role") in ("Edit", "Document", "ComboBox") and last.get("value") is not None:
                    redact = last.get("is_password") or is_sensitive(last.get("name"), last.get("automation_id"))
                    self._emit_raw({"type": "type", "app": last.get("app", ""), "value": None if redact else last["value"], "redacted": bool(redact),
                                    "field": last.get("name") or last.get("automation_id"), "target": {k: last.get(k) for k in ("automation_id", "name", "role")}})
            self._last_focus = cur; time.sleep(0.4)
