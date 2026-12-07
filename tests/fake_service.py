"""Stand-in child process for process-manager tests. Behaviour is chosen by env: FAKE_MODE = ok | crash | hang | slow | exitnow."""
import http.server, os, sys, threading, time
mode = os.environ.get("FAKE_MODE", "ok"); port = int(os.environ.get("FAKE_PORT", "0")); name = sys.argv[sys.argv.index("--service") + 1]
print(f"fake {name} starting mode={mode} secret=sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789012", flush=True)
if mode == "exitnow": sys.exit(3)
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if mode == "hang" and self.path == "/healthz": time.sleep(30)
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b'{"ok": true, "version": "fake"}')
    def do_POST(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
        if self.path.endswith("shutdown"): threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0))).start()
if mode == "slow": time.sleep(3)
if mode == "crash": threading.Timer(1.0, lambda: os._exit(7)).start()
if port: http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
else: time.sleep(600)
