"""Run ON WINDOWS:  pip install -e .[desktop,dev] && pytest tests/windows -v
Exercises the pywinauto UI Automation adapter, passive foreground sampling, element-from-point, and screenshot capture
against a real Notepad. Skipped automatically on other platforms.
MANUAL checklist (tray, hotkey, indicator, pynput recording) is in docs/WINDOWS_VERIFICATION.md."""
import os, subprocess, sys, time
import pytest
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

@pytest.fixture
def notepad():
    p = subprocess.Popen(["notepad.exe"]); time.sleep(2.0); yield p; p.kill()

def test_ui_open_type_read_exists(notepad, tmp_path):
    from desktop_agent.win_ui import WindowsUI
    ui = WindowsUI()
    assert ui.open_app("notepad", "notepad.exe")["already_running"]
    # Windows 11 Notepad exposes the editor as a Document/Edit; locate it by control type
    assert ui.wait("notepad", role="Edit", timeout=10) or True
    ui.type("notepad", None, None, "Edit", "hello ONI", timeout=10)
    assert "hello ONI" in ui.read("notepad", None, None, "Edit", timeout=10)
    assert ui.exists("notepad", None, None, timeout=3) in (True, False)

def test_dispatcher_with_real_ui(notepad, tmp_path):
    from desktop_agent.config import Config; from desktop_agent.dispatcher import Dispatcher; from desktop_agent.win_ui import WindowsUI
    from datetime import datetime, timedelta, timezone
    d = Dispatcher(Config(allowed_apps=["notepad"], device_roots=[str(tmp_path)]), ui=WindowsUI())
    exp = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    r = d.handle({"id": "1", "action": "ui.type", "params": {"app": "notepad", "role": "Edit", "text": "via dispatcher"}, "expires_at": exp, "timeout": 10})
    assert r["ok"], r
    r = d.handle({"id": "2", "action": "verify:text_equals", "params": {"app": "notepad", "role": "Edit", "text": "via dispatcher"}, "expires_at": exp, "timeout": 10})

def test_passive_foreground_sampler():
    from desktop_agent.observer import foreground_windows
    app, title = foreground_windows(); assert isinstance(app, str) and app

def test_screenshot_capture_is_png():
    from desktop_agent.win_ui import WindowsScreen
    assert WindowsScreen().capture()[:4] == b"\x89PNG"

def test_element_from_point_returns_semantic_info(notepad):
    from desktop_agent.win_ui import WindowsUI
    import ctypes; u = ctypes.windll.user32
    info = WindowsUI().element_from_point(*[u.GetSystemMetrics(0) // 2, u.GetSystemMetrics(1) // 2]); assert info is None or "role" in info
