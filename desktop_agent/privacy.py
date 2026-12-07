"""Device-side privacy helpers (the server applies the same rules again: defense in depth)."""
import re
_PAT = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"), (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[number]"),
        (re.compile(r"(?i)\b(bearer|token|api[_-]?key|secret|password|pwd|passwd)\b\s*[:=]?\s*\S+"), r"\1 [redacted]"),
        (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "[secret]"), (re.compile(r"\b\d{6,}\b"), "[number]")]
SENSITIVE = re.compile(r"(?i)pass(word|wd)?|pwd|secret|token|otp|2fa|cvv|cvc|card|ssn|pin\b|credential|api[_-]?key|كلمة|سر")
def redact(t): 
    for rx, r in _PAT: t = rx.sub(r, t or "")
    return t
def is_sensitive(*names): return any(n and SENSITIVE.search(str(n)) for n in names)
CATEGORIES = {"browser": ("chrome", "msedge", "firefox", "brave", "opera"), "editor": ("code", "pycharm", "notepad", "idea", "sublime", "studio"),
              "office": ("winword", "excel", "powerpnt", "outlook", "onenote", "acrobat"), "chat": ("teams", "slack", "discord", "whatsapp", "telegram"),
              "terminal": ("cmd", "powershell", "wt", "windowsterminal")}
def categorize(app): 
    a = (app or "").lower()
    for c, names in CATEGORIES.items():
        if any(n in a for n in names): return c
    return "other"
