"""Windows UI Automation adapter (pywinauto, UIA backend). Windows only; imports are lazy so the package loads elsewhere.
Semantic selectors (automation_id / name / role) are always preferred; coordinates are used only by the vision fallback."""
import subprocess, time

class WindowsUI:
    def __init__(self, cancel=None):
        import sys
        if sys.platform != "win32": raise RuntimeError("WindowsUI requires Windows")
        from pywinauto import Application, Desktop
        self._App, self._Desktop = Application, Desktop; self.cancel = cancel

    def _connect(self, app, timeout=10):
        end = time.time() + timeout; err = None
        while time.time() < end:
            try: return self._App(backend="uia").connect(path=app if app.lower().endswith(".exe") else app + ".exe", timeout=1)
            except Exception as e: err = e; time.sleep(0.3)
        raise RuntimeError(f"cannot attach to {app}: {err}")

    def open_app(self, app, path=None, timeout=15):
        try: self._connect(app, 1); return {"already_running": True}
        except Exception: pass
        if not path: raise RuntimeError(f"no executable configured for '{app}' (set app_paths in config)")
        subprocess.Popen([path]); self._connect(app, timeout); return {"started": True}

    def _find(self, app, automation_id, name, role, timeout):
        a = self._connect(app, timeout); win = a.top_window(); end = time.time() + timeout; kw = {}
        if automation_id: kw["auto_id"] = automation_id
        if name: kw["title"] = name
        if role: kw["control_type"] = role
        if not kw: raise ValueError("selector needs automation_id, name or role")
        while time.time() < end:
            if self.cancel and self.cancel.is_set(): raise RuntimeError("cancelled")
            el = win.child_window(**kw)
            if el.exists(timeout=0.5): return el
        raise RuntimeError("element not found")

    def click(self, app, automation_id=None, name=None, role=None, timeout=15):
        el = self._find(app, automation_id, name, role, timeout)
        try: el.invoke()
        except Exception: el.click_input()
        return True
    def type(self, app, automation_id, name, role, text, timeout=15):
        el = self._find(app, automation_id, name, role, timeout)
        try: el.set_edit_text(text)
        except Exception: el.click_input(); el.type_keys(text, with_spaces=True, set_foreground=True)
        return True
    def read(self, app, automation_id=None, name=None, role=None, timeout=15):
        el = self._find(app, automation_id, name, role, timeout)
        try: return el.get_value()
        except Exception: return el.window_text()
    def wait(self, app, automation_id=None, name=None, role=None, timeout=15): self._find(app, automation_id, name, role, timeout); return True
    def exists(self, app, automation_id=None, name=None, timeout=5):
        try: self._find(app, automation_id, name, None, timeout); return True
        except Exception: return False
    def text_equals(self, app, automation_id, name, text, timeout=5):
        try: return self.read(app, automation_id, name, None, timeout) == text
        except Exception: return False
    def click_at(self, app, x, y):
        from pywinauto import mouse; mouse.click(coords=(int(x), int(y))); return True

    # --- used by the recorder
    def element_from_point(self, x, y):
        try:
            e = self._Desktop(backend="uia").from_point(x, y).element_info
            return dict(automation_id=e.automation_id, name=e.name, role=e.control_type, app=(e.class_name or ""), process=getattr(e, "process_id", None),
                        is_password=bool(getattr(e, "is_password", False)))
        except Exception: return None
    def focused_element(self):
        try:
            from pywinauto.uia_defines import IUIA
            e = IUIA().iuia.GetFocusedElement(); from pywinauto.uia_element_info import UIAElementInfo
            info = UIAElementInfo(e); return dict(automation_id=info.automation_id, name=info.name, role=info.control_type,
                       value=self._value(e), is_password=bool(e.CurrentIsPassword), process=info.process_id)
        except Exception: return None
    @staticmethod
    def _value(e):
        try:
            import comtypes.gen.UIAutomationClient as C
            return e.GetCurrentPattern(C.UIA_ValuePatternId).QueryInterface(C.IUIAutomationValuePattern).CurrentValue
        except Exception: return None

class WindowsScreen:
    def capture(self, app=None):
        import io, mss
        from PIL import Image
        with mss.mss() as s:
            shot = s.grab(s.monitors[1]); img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        b = io.BytesIO(); img.save(b, "PNG"); return b.getvalue()
