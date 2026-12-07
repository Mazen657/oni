"""Run ON WINDOWS (pytest tests/windows -v): the Windows-specific parts of the launcher. Skipped elsewhere."""
import os, subprocess, sys, time
import pytest
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

def test_secrets_use_windows_credential_manager():
    from oni.secrets_store import default_store
    s = default_store(os.environ.get("TEMP", ".")); assert s.backend.startswith("keyring:") and "WinVault" in s.backend
    s.set("oni-test-key", "value-123"); assert s.get("oni-test-key") == "value-123"; s.delete("oni-test-key"); assert s.get("oni-test-key") is None

def test_autostart_registry_roundtrip_is_opt_in():
    from oni.launcher.autostart import Autostart, WinRegBackend
    a = Autostart(WinRegBackend()); a.disable(); assert not a.is_enabled(); a.enable(sys.executable); assert a.is_enabled(); a.disable(); assert not a.is_enabled()

def test_edge_is_available_for_browser_automation():
    from oni.launcher.setup import system_check
    from oni.launcher.paths import Paths
    import tempfile
    r = system_check(Paths(tempfile.mkdtemp()), 8765); assert next(c for c in r["checks"] if c["id"] == "browser")["status"] == "ok"

def test_playwright_drives_installed_edge(tmp_path):
    from desktop_agent.browser import BrowserAdapter
    b = BrowserAdapter(str(tmp_path / "p"), str(tmp_path / "d"), ["example.com"], headless=True, channel="msedge")
    try: assert b.goto("https://example.com", "example.com")["title"].lower().startswith("example")
    finally: b.close()

def test_tray_icon_builds():
    from oni.launcher.tray import _icon, GREEN
    assert _icon(GREEN).size == (64, 64)

def test_full_launcher_selftest_with_real_windows_backend(tmp_path):
    env = {**os.environ, "ONI_HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "oni.launcher.main", "--selftest", "--base", str(tmp_path)], env=env, capture_output=True, text=True, timeout=180)
    assert "SELFTEST OK" in r.stdout and "WinVault" in r.stdout, r.stdout + r.stderr
