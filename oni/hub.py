"""Realtime hub: connected UI clients, desktop devices, and the sync-callable device bridge used by the skill engine."""
import asyncio, concurrent.futures, threading, uuid
from datetime import datetime, timedelta, timezone

class Hub:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: dict = {}            # ws -> set of channels
        self.devices: dict = {}            # device_id -> ws
        self.pending: dict = {}            # command id -> (device_id, Future)
        self.lock = threading.Lock()

    # --- fan-out to UI clients
    async def broadcast(self, event: dict, channel="agent"):
        for ws, chans in list(self.clients.items()):
            if channel in chans:
                try: await ws.send_json(event)
                except Exception: self.clients.pop(ws, None)
    def publish(self, event: dict, channel="agent"):
        if event.get("type") in ("execution", "step"): channel_list = ["agent", "executions"]
        else: channel_list = [channel]
        if self.loop and self.loop.is_running():
            for c in channel_list: asyncio.run_coroutine_threadsafe(self.broadcast(event, c), self.loop)

    # --- device bridge (called from worker threads)
    def is_online(self, device_id): return device_id in self.devices
    def _send(self, device_id, msg, wait=5):
        ws = self.devices.get(device_id)
        if not ws or not self.loop: raise RuntimeError("device offline")
        asyncio.run_coroutine_threadsafe(ws.send_json(msg), self.loop).result(wait)
    def execute(self, device_id, action, params, timeout=30):
        cid = uuid.uuid4().hex; fut = concurrent.futures.Future()
        with self.lock: self.pending[cid] = (device_id, fut)
        exp = (datetime.now(timezone.utc) + timedelta(seconds=timeout + 10)).isoformat()   # stale commands are refused by the device
        try:
            self._send(device_id, {"type": "command", "id": cid, "action": action, "params": params, "expires_at": exp, "timeout": timeout})
            return fut.result(timeout + 10)
        except concurrent.futures.TimeoutError: return {"ok": False, "error": "device timeout"}
        except RuntimeError as e: return {"ok": False, "error": str(e)}
        finally:
            with self.lock: self.pending.pop(cid, None)
    def stop(self, device_id):
        try: self._send(device_id, {"type": "stop_all"})
        except Exception: pass
    def send_device(self, device_id, msg): self._send(device_id, msg)
    def resolve(self, cid, msg, device_id=None):
        with self.lock: item = self.pending.get(cid)
        if item and (device_id is None or item[0] == device_id) and not item[1].done(): item[1].set_result(msg)
    def drop_device(self, device_id):
        self.devices.pop(device_id, None)
        with self.lock: items = [(c, f) for c, (d, f) in self.pending.items() if d == device_id]
        for _, f in items:
            if not f.done(): f.set_result({"ok": False, "error": "device disconnected"})
