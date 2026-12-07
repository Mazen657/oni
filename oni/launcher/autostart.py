"""Optional start-with-Windows (HKCU Run key; per-user, no admin). Never enabled unless the user turns it on."""
import sys

class WinRegBackend:
    KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
    def get(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k: return winreg.QueryValueEx(k, name)[0]
        except FileNotFoundError: return None
    def set(self, name, value):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as k: winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
    def delete(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as k: winreg.DeleteValue(k, name)
        except FileNotFoundError: pass

class DictBackend:
    """Used on non-Windows platforms and in tests."""
    def __init__(self): self.d = {}
    def get(self, n): return self.d.get(n)
    def set(self, n, v): self.d[n] = v
    def delete(self, n): self.d.pop(n, None)

class Autostart:
    NAME = "ONI"
    def __init__(self, backend=None): self.b = backend or (WinRegBackend() if sys.platform == "win32" else DictBackend())
    def is_enabled(self): return bool(self.b.get(self.NAME))
    def enable(self, exe_path): self.b.set(self.NAME, f'"{exe_path}" --background')
    def disable(self): self.b.delete(self.NAME)
