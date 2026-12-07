# PyInstaller spec: one-folder build producing dist/ONI/ONI.exe (Windows) -- the same executable is the launcher, the backend and the desktop agent.
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [(os.path.join(ROOT, "oni", "launcher", "ui"), os.path.join("oni", "launcher", "ui"))]; binaries = []; hidden = []
for pkg in ("playwright", "uvicorn", "websockets", "keyring", "pystray", "cryptography", "pywinauto", "pynput", "mss", "pytesseract", "cv2", "psutil", "PIL",
            "faster_whisper", "edge_tts", "ctranslate2", "onnxruntime", "tokenizers"):
    try:
        d, b, h = collect_all(pkg); datas += d; binaries += b; hidden += h
    except Exception: pass                                   # platform-specific packages are simply absent on other OSes
hidden += collect_submodules("oni") + collect_submodules("desktop_agent") + ["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets.auto",
          "uvicorn.lifespan.on", "keyring.backends.Windows", "win32timezone", "tkinter", "tkinter.filedialog"]
a = Analysis([os.path.join(SPECPATH, "entry.py")], pathex=[ROOT], binaries=binaries, datas=datas, hiddenimports=hidden, excludes=["pytest", "IPython", "matplotlib"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ONI", console=False, upx=False,
          version=os.path.join(SPECPATH, "version_info.txt"),
          icon=os.path.join(SPECPATH, "oni.ico") if os.path.exists(os.path.join(SPECPATH, "oni.ico")) else None)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="ONI")
