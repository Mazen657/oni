"""System-tray icon: Open ONI, Start, Stop, Restart, Settings, Integrations, Diagnostics, Check for Updates, Exit."""
import threading
import pystray
from PIL import Image, ImageDraw

def _icon(color):
    im = Image.new("RGBA", (64, 64), (11, 11, 15, 255)); d = ImageDraw.Draw(im)
    d.ellipse((10, 10, 54, 54), outline=(0, 229, 255, 255), width=5); d.ellipse((25, 25, 39, 39), fill=color); return im
GREEN, AMBER, RED, GREY = (0, 229, 255, 255), (255, 193, 7, 255), (255, 82, 82, 255), (120, 120, 120, 255)

def start_tray(l, open_window, quit_fn):
    def go(page): 
        def f(icon=None, item=None):
            import httpx
            open_window()
        return f
    def run_bg(fn): return lambda icon=None, item=None: threading.Thread(target=fn, daemon=True).start()
    def status_text(item):
        st = l.pm.status(); b, a = st["backend"]["state"], st["agent"]["state"]; return f"Backend: {b} · Agent: {a}"
    menu = pystray.Menu(
        pystray.MenuItem("Open ONI", lambda i, it: open_window(), default=True),
        pystray.MenuItem(status_text, None, enabled=False), pystray.Menu.SEPARATOR,
        pystray.MenuItem("Start", run_bg(l.start)), pystray.MenuItem("Stop", run_bg(l.pm.stop_all)), pystray.MenuItem("Restart", run_bg(lambda: (l.pm.stop_all(), l.start()))),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Settings", lambda i, it: open_window("settings")), pystray.MenuItem("Integrations", lambda i, it: open_window("integrations")), pystray.MenuItem("Diagnostics", lambda i, it: open_window("diagnostics")),
        pystray.MenuItem("Check for Updates", lambda i, it: open_window("settings")), pystray.Menu.SEPARATOR, pystray.MenuItem("Exit", lambda i, it: quit_fn()))
    icon = pystray.Icon("ONI", _icon(GREY), "ONI", menu)
    def refresh():
        import time
        while True:
            try:
                st = l.pm.status(); states = {s["state"] for s in st.values()}
                icon.icon = _icon(GREEN if states == {"running"} else RED if "failed" in states else AMBER if states - {"stopped"} else GREY); icon.title = "ONI — " + status_text(None)
            except Exception: pass
            time.sleep(3)
    icon.run_detached(); threading.Thread(target=refresh, daemon=True).start(); return icon
