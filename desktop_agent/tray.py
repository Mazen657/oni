"""System-tray UI: connection status, permission indicators, recording controls, execution progress, emergency stop, config."""
import os, threading, sys, subprocess
from .config import config_dir

class RecordingIndicator:
    """Always-on-top red badge, visible for the whole Teach Mode session."""
    def __init__(self): self._root = None; self._t = None
    def show(self):
        def run():
            import tkinter as tk
            r = tk.Tk(); self._root = r; r.overrideredirect(True); r.attributes("-topmost", True); r.configure(bg="#B00020")
            tk.Label(r, text="●  ONI is recording (Teach Mode)", fg="white", bg="#B00020", font=("Segoe UI", 11, "bold"), padx=14, pady=6).pack()
            r.geometry("+20+20"); r.mainloop()
        self._t = threading.Thread(target=run, daemon=True); self._t.start()
    def hide(self):
        if self._root:
            try: self._root.after(0, self._root.destroy)
            except Exception: pass
            self._root = None

def _icon(color):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (64, 64), (11, 11, 15, 255)); d = ImageDraw.Draw(im)
    d.ellipse((12, 12, 52, 52), outline=(0, 229, 255, 255), width=5); d.ellipse((26, 26, 38, 38), fill=color); return im

class Tray:
    def __init__(self, cfg, client, recorder, observer, dispatcher, hotkey="<ctrl>+<alt>+<shift>+<esc>"):
        import pystray
        self.pystray, self.cfg, self.client, self.rec, self.obs, self.d = pystray, cfg, client, recorder, observer, dispatcher
        self.status = "starting"; self.progress = None; self.hotkey = hotkey
        client.status_cb = self.set_status; dispatcher.on_progress = self.set_progress
        self.icon = pystray.Icon("ONI", _icon((0, 229, 255, 255)), "ONI", menu=self._menu())

    def set_status(self, s): self.status = s; self._refresh()
    def set_progress(self, p): self.progress = p; self._refresh()
    def _tooltip(self):
        c = self.cfg
        return (f"ONI — {self.status}" + (" · HALTED" if self.d.halted else "") + (f" · running: {self.progress}" if self.progress else "") +
                f"\nApps {len(c.allowed_apps)} · Domains {len(c.allowed_domains)} · Folders {len(c.device_roots)}" +
                f"\nPassive observation: {'on' if self.obs.enabled else 'off'} · Recording: {'ON' if self.rec.active else 'off'}")
    def _refresh(self):
        self.icon.title = self._tooltip()
        self.icon.icon = _icon((176, 0, 32, 255) if self.rec.active else (255, 82, 82, 255) if self.d.halted else (0, 229, 255, 255) if self.status == "connected" else (120, 120, 120, 255))
        self.icon.update_menu()
    def _menu(self):
        P = self.pystray
        return P.Menu(
            P.MenuItem(lambda i: f"Status: {self.status}" + (" (HALTED)" if self.d.halted else ""), None, enabled=False),
            P.MenuItem(lambda i: f"Running: {self.progress}" if self.progress else "Idle", None, enabled=False),
            P.Menu.SEPARATOR,
            P.MenuItem("Start Teach Mode (record a workflow)", lambda: self.client.request_teach("Recorded from tray"), enabled=lambda i: not self.rec.active and not self.d.halted),
            P.MenuItem("Stop recording", lambda: self.rec.stop("user"), enabled=lambda i: self.rec.active),
            P.MenuItem(lambda i: "Pause passive observation" if self.obs.enabled else "Passive observation is off", lambda: self.obs.configure(False), enabled=lambda i: self.obs.enabled),
            P.Menu.SEPARATOR,
            P.MenuItem("EMERGENCY STOP", lambda: self.client.emergency_stop()),
            P.MenuItem("Resume after emergency stop", lambda: (self.d.resume(), self._refresh()), enabled=lambda i: self.d.halted),
            P.Menu.SEPARATOR,
            P.MenuItem("Open configuration", lambda: os.startfile(os.path.join(config_dir(), "config.json")) if sys.platform == "win32" else None),
            P.MenuItem("Quit", lambda: (self.client.stop(), self.icon.stop())))
    def run(self):
        try:
            from pynput import keyboard
            keyboard.GlobalHotKeys({self.hotkey: self.client.emergency_stop}).start()      # global emergency-stop hotkey
        except Exception: pass
        self.icon.run()
