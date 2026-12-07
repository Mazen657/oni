"""Structured JSON-lines logging with rotation and secret scrubbing."""
import json, logging, os, threading
from logging.handlers import RotatingFileHandler
from ..security import redact

class JsonFormatter(logging.Formatter):
    def format(self, r):
        return json.dumps({"ts": self.formatTime(r, "%Y-%m-%dT%H:%M:%S"), "level": r.levelname, "service": getattr(r, "service", "launcher"), "msg": redact(r.getMessage())}, ensure_ascii=False)

def get_logger(logs_dir, name="oni", max_bytes=2_000_000, backups=5):
    os.makedirs(logs_dir, exist_ok=True); lg = logging.getLogger(f"{name}:{os.path.abspath(logs_dir)}")
    if not lg.handlers:
        h = RotatingFileHandler(os.path.join(logs_dir, f"{name}.log"), maxBytes=max_bytes, backupCount=backups, encoding="utf-8"); h.setFormatter(JsonFormatter()); lg.addHandler(h); lg.setLevel(logging.INFO)
    return lg

def tail(logs_dir, name="oni", n=200):
    p = os.path.join(logs_dir, f"{name}.log")
    try: lines = open(p, encoding="utf-8").read().splitlines()[-n:]
    except FileNotFoundError: return []
    out = []
    for l in lines:
        try: out.append(json.loads(l))
        except ValueError: out.append({"ts": "", "level": "INFO", "service": "?", "msg": l})
    return out
