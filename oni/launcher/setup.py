"""First-run logic: system checks, hardware hints, provider detection, folder/domain validation (the guided-permissions rules)."""
import os, platform, re, shutil, socket, sys
import httpx
from .procman import port_state

FORBIDDEN_FOLDERS = ["c:\\", "c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata", "/", "/etc", "/usr", "/bin", "/sbin", "/var", "/boot", "/root", "/system"]
APP_RX = re.compile(r"^[A-Za-z0-9 ._-]{1,60}$"); DOMAIN_RX = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

def validate_folder(path):
    import ntpath, posixpath
    raw = os.path.expandvars(os.path.expanduser(path.strip())); win = bool(re.match(r"^[A-Za-z]:[\\/]|^\\\\", raw)); mod = ntpath if win else posixpath
    if not mod.isabs(raw): raise ValueError("enter a full folder path")
    p = mod.normpath(raw); n = p.lower().replace("/", "\\") if win else p
    n = n.rstrip("\\") if win and len(n) > 3 else n
    drive_root = bool(re.match(r"^[a-z]:\\?$", n)) if win else n == "/"
    forb = [f for f in FORBIDDEN_FOLDERS if bool("\\" in f or re.match(r"^[a-z]:$", f)) == win]
    if drive_root or n in forb or any(n.startswith(f.rstrip("\\/") + ("\\" if win else "/")) for f in forb if len(f) > 3):
        raise ValueError("system folders and whole drives cannot be granted; choose a specific project or documents folder")
    home = os.path.normpath(os.path.expanduser("~")).lower()
    if n == home or p.lower() == home: raise ValueError("your entire user profile cannot be granted; choose a specific subfolder")
    return p
def validate_domain(d):
    d = d.strip().lower().replace("https://", "").replace("http://", "").split("/")[0]
    if not DOMAIN_RX.match(d) or "." not in d and d != "localhost": raise ValueError(f"'{d}' is not a valid domain")
    return d
def validate_app(a):
    a = a.strip()
    if not APP_RX.match(a): raise ValueError("application names may only contain letters, numbers, spaces, dot, dash, underscore")
    return a.lower().removesuffix(".exe")
SAFE_COMMANDS = ["git", "python", "python3", "py", "pytest", "node", "npm", "dotnet", "cargo", "go", "make", "code"]
def validate_command(c):
    c = c.strip().lower().removesuffix(".exe")
    if not re.match(r"^[a-z0-9._-]{1,40}$", c): raise ValueError("invalid executable name")
    if c in ("cmd", "powershell", "pwsh", "bash", "sh", "wsl", "reg", "format", "diskpart", "shutdown", "net", "sc", "schtasks", "curl", "wget"): raise ValueError(f"'{c}' cannot be allowed (shell/system tool)")
    return c

def hardware():
    import psutil
    ram = psutil.virtual_memory().total / 2**30; gpu = bool(shutil.which("nvidia-smi"))
    rec = "llama3.2:1b (small, fast)" if ram < 7.5 else "llama3.2:3b or qwen2.5:3b" if ram < 15 else "an 7-8B model (e.g. llama3.1:8b) — a GPU helps" if not gpu else "7-8B or larger (GPU detected)"
    return {"ram_gb": round(ram, 1), "cpus": os.cpu_count(), "nvidia_gpu": gpu, "recommended_local_model": rec}

def detect_ollama(url="http://127.0.0.1:11434"):
    try:
        r = httpx.get(url.rstrip("/") + "/api/tags", timeout=2); r.raise_for_status(); return {"installed": True, "running": True, "url": url, "models": [m["name"] for m in r.json().get("models", [])]}
    except Exception:
        return {"installed": bool(shutil.which("ollama")) or os.path.exists(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama")), "running": False, "url": url, "models": []}

def system_check(paths, port, ollama_url="http://127.0.0.1:11434"):
    def c(id, label, status, detail="", fix=""): return {"id": id, "label": label, "status": status, "detail": detail, "fix": fix}
    out = []
    out.append(c("os", "Operating system", "ok" if sys.platform == "win32" else "warn", platform.platform(), "" if sys.platform == "win32" else "ONI's desktop features target Windows 10/11."))
    free = shutil.disk_usage(paths.base if os.path.exists(paths.base) else os.path.dirname(paths.base) or ".").free / 2**30
    out.append(c("disk", "Free disk space", "ok" if free >= 2 else "fail" if free < 0.5 else "warn", f"{free:.1f} GB free", "Free up at least 2 GB." if free < 2 else ""))
    try: paths.ensure(); out.append(c("dirs", "Data folders", "ok", paths.base))
    except Exception as e: out.append(c("dirs", "Data folders", "fail", str(e), "Choose a writable location or check folder permissions."))
    ps = port_state(port); out.append(c("port", f"Port {port}", "ok" if ps == "free" else "warn", {"free": "available", "oni": "another ONI is running", "other": "in use by another program"}[ps], "" if ps == "free" else "ONI will pick a free port automatically." if ps == "other" else "Close the other ONI first."))
    hw = hardware(); out.append(c("hardware", "Hardware", "ok" if hw["ram_gb"] >= 7.5 else "warn", f"{hw['ram_gb']} GB RAM, {hw['cpus']} CPUs, GPU: {'yes' if hw['nvidia_gpu'] else 'no'}", "Use a small local model, or a cloud provider." if hw["ram_gb"] < 7.5 else ""))
    ol = detect_ollama(ollama_url); out.append(c("ollama", "Ollama (optional)", "ok" if ol["running"] else "info", f"running, {len(ol['models'])} models" if ol["running"] else "installed but not running" if ol["installed"] else "not installed", "" if ol["running"] else "Optional. Install from ollama.com for private on-device AI, or skip it."))
    edge = sys.platform != "win32" or any(os.path.exists(os.path.join(os.environ.get(v, ""), r"Microsoft\Edge\Application\msedge.exe")) for v in ("ProgramFiles(x86)", "ProgramFiles"))
    out.append(c("browser", "Microsoft Edge (browser automation)", "ok" if edge else "warn", "found" if edge else "not found", "" if edge else "Install Microsoft Edge to enable browser automation."))
    out.append(c("tesseract", "Tesseract OCR (optional)", "ok" if shutil.which("tesseract") else "info", "found" if shutil.which("tesseract") else "not installed", "" if shutil.which("tesseract") else "Optional: only needed for the OCR fallback."))
    return {"checks": out, "blocking": [x for x in out if x["status"] == "fail"], "hardware": hw, "ollama": ol}
