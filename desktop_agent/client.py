"""Authenticated, self-reconnecting connection to the ONI server."""
import asyncio, inspect, json, threading
import websockets
from .dispatcher import Dispatcher

# websockets <14 uses extra_headers, >=14 uses additional_headers; pick by signature because
# older versions accept unknown kwargs at call time and only fail inside __aenter__.
_HEADERS_KW = "additional_headers" if "additional_headers" in inspect.signature(websockets.connect).parameters else "extra_headers"
_WS_REJECT = tuple(c for c in (getattr(websockets.exceptions, "InvalidStatus", None),
                               getattr(websockets.exceptions, "InvalidStatusCode", None)) if c)

def _reject_code(e):
    r = getattr(e, "response", None)
    return (getattr(r, "status_code", None) if r is not None else None) or getattr(e, "status_code", None)

def ws_url(server_url: str) -> str:
    return server_url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + "/ws/device"

class AgentClient:
    def __init__(self, cfg, token, dispatcher: Dispatcher, recorder=None, observer=None, status_cb=None, max_backoff=20):
        self.cfg, self.token, self.d, self.rec, self.obs = cfg, token, dispatcher, recorder, observer
        self.status_cb = status_cb or (lambda s: None); self.max_backoff = max_backoff
        self.loop = None; self.queue = None; self.connected = False; self.paused = False; self.unauthorized = False; self._stop = False; self.attempts = 0
        if recorder: recorder.send = self.send
        if observer: observer.send = self.send

    def send(self, msg):                      # thread-safe; used by recorder/observer threads
        if self.loop and self.queue is not None and self.connected:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, msg)

    def emergency_stop(self):
        """Local, instant, independent of the server and any model."""
        self.d.halt()
        if self.rec: self.rec.stop("emergency")
        self.send({"type": "emergency_stop"}); self.status_cb("halted")

    def request_teach(self, name=""): self.send({"type": "teach_request", "name": name})

    async def run(self):
        self.loop = asyncio.get_running_loop(); delay = 1
        while not self._stop:
            try:
                await self._session(); delay = 1
            except _WS_REJECT as e:
                if _reject_code(e) in (401, 403): self.unauthorized = True; self.status_cb("unauthorized"); return
            except Exception: pass
            self.connected = False; self.status_cb("disconnected")
            if self._stop: break
            self.attempts += 1; await asyncio.sleep(delay); delay = min(delay * 2, self.max_backoff)

    async def _session(self):
        headers = {"Authorization": f"Bearer {self.token}"}
        cm = websockets.connect(ws_url(self.cfg.server_url), open_timeout=10, **{_HEADERS_KW: headers})
        async with cm as ws:
            self.queue = asyncio.Queue(); self.connected = True; self.status_cb("connected")
            tasks = [asyncio.create_task(self._sender(ws)), asyncio.create_task(self._heartbeat(ws))]
            try:
                async for raw in ws:
                    m = json.loads(raw); t = m.get("type")
                    if t == "command": asyncio.create_task(self._command(m))
                    elif t == "stop_all": self.d.stop_running()
                    elif t == "welcome" or t == "heartbeat_ack":
                        self.paused = bool(m.get("paused"))
                        if self.paused: self.d.stop_running()
                        if m.get("monitoring") and self.obs: self._monitoring(m["monitoring"])
                    elif t == "monitoring": self._monitoring(m)
                    elif t == "recording" and self.rec:
                        if m["op"] == "start":
                            if not self.d.halted: self.rec.start(m["session_id"], self._deadline_ts(m.get("deadline")), self.cfg.teach_max_minutes)
                        elif m["op"] == "stop": self.rec.stop(m.get("reason", "user"))
            finally:
                for t in tasks: t.cancel()
                self.connected = False

    @staticmethod
    def _deadline_ts(iso):
        from datetime import datetime
        return datetime.fromisoformat(iso).timestamp() if iso else None
    def _monitoring(self, m):
        if self.obs: self.obs.configure(bool(m.get("passive_enabled")), m.get("excluded_apps", []), m.get("excluded_domains", []))
    async def _sender(self, ws):
        while True: await ws.send(json.dumps(await self.queue.get()))
    async def _heartbeat(self, ws):
        while True:
            await ws.send(json.dumps({"type": "heartbeat", "status": {"busy": self.d.current, "recording": bool(self.rec and self.rec.active), "halted": self.d.halted}}))
            await asyncio.sleep(self.cfg.heartbeat_seconds)
    async def _command(self, m):
        res = await self.loop.run_in_executor(None, self.d.handle, m)
        self.send(res)
    def stop(self): self._stop = True

class ClientThread:
    """Runs the asyncio client in a background thread (used by the tray app)."""
    def __init__(self, client): self.c, self.t = client, None
    def start(self):
        self.t = threading.Thread(target=lambda: asyncio.run(self.c.run()), daemon=True, name="oni-client"); self.t.start()
