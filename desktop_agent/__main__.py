"""ONI desktop agent.   python -m desktop_agent pair <CODE> --server http://HOST:8000 --name "My PC"
                         python -m desktop_agent run [--no-tray]"""
import argparse, asyncio, os, sys, socket
import httpx
from .config import Config, config_dir, get_token, set_token
from .dispatcher import Dispatcher
from .files import SafeFiles
from .client import AgentClient, ClientThread

def pair(a):
    cfg = Config.load(); cfg.server_url = a.server or cfg.server_url
    r = httpx.post(cfg.server_url.rstrip("/") + "/api/v1/devices/register", json={"code": a.code, "name": a.name or socket.gethostname(), "platform": sys.platform}, timeout=15)
    r.raise_for_status(); d = r.json(); cfg.device_id = d["device_id"]; set_token(d["device_id"], d["token"])
    cfg.downloads_dir = cfg.downloads_dir or os.path.join(os.path.expanduser("~"), "ONI", "downloads"); cfg.save()
    print("Paired. Edit", os.path.join(config_dir(), "config.json"), "to allow apps, domains and folders (nothing is allowed by default).")

def build(cfg, token):
    from .browser import BrowserAdapter
    from .recorder import Recorder
    from .observer import Observer
    files = SafeFiles(cfg.device_roots); disp = Dispatcher(cfg)
    ui = screen = None
    if sys.platform == "win32":
        from .win_ui import WindowsUI, WindowsScreen
        ui = WindowsUI(disp.cancel); screen = WindowsScreen()
    from . import vision
    browser = BrowserAdapter(os.path.join(config_dir(), "browser-profile"), cfg.downloads_dir, cfg.allowed_domains, cfg.headless, files, disp.cancel)
    disp.ui, disp.browser, disp.screen, disp.vision = ui, browser, screen, vision
    return disp, ui, browser, screen

def run(a):
    import os, sys
    cfg = Config.load()
    print(f"[ONI-DIAG] pid={os.getpid()} config_path={os.path.join(__import__('desktop_agent.config', fromlist=['config_dir']).config_dir(), 'config.json')} allowed_apps={cfg.allowed_apps!r} app_paths={cfg.app_paths!r}", file=sys.stderr, flush=True)
    token = get_token(cfg.device_id)
    if not cfg.device_id or not token: sys.exit("Not paired. Run: python -m desktop_agent pair <CODE> --server URL")
    disp, ui, browser, screen = build(cfg, token)
    from .recorder import Recorder; from .observer import Observer
    indicator = None
    if not a.no_tray:
        from .tray import RecordingIndicator; indicator = RecordingIndicator()
    rec = Recorder(None, ui, browser, screen, indicator); obs = Observer(None)
    client = AgentClient(cfg, token, disp, rec, obs); obs.start()
    if a.no_tray: asyncio.run(client.run())
    else:
        from .tray import Tray; ClientThread(client).start(); Tray(cfg, client, rec, obs, disp).run()

def main():
    ap = argparse.ArgumentParser("desktop_agent"); sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair"); p.add_argument("code"); p.add_argument("--server"); p.add_argument("--name")
    r = sub.add_parser("run"); r.add_argument("--no-tray", action="store_true")
    a = ap.parse_args(); (pair if a.cmd == "pair" else run)(a)
if __name__ == "__main__": main()
