import base64, hashlib, json, socketserver, threading, time, http.server
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs
import pytest
from oni.db import Database, Audit, Repo
from oni.tasks import TaskService
from oni.planning import Planner
from oni.events import EventBus
from oni.nrules import NotificationCenter, render, in_window
from oni.secrets_store import MemoryStore, VaultFileStore, default_store
from oni.mail import MailService, MailError, classify, detect_deadlines, DEFAULT_RULES
from oni.oauth import OAuthClient, PROVIDERS, OAuthError, pkce
from oni.llm import ModelRouter, Provider
from tests.rig import Scripted, J

T = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)   # a Wednesday, 12:00 UTC

class FakeHttp:
    def __init__(self, fail=False): self.posts, self.fail = [], fail
    def post(self, url, **kw):
        self.posts.append((url, kw)); fail = self.fail
        class R:
            def raise_for_status(s):
                if fail: raise RuntimeError("boom")
        return R()

def center(clock=None, http=None):
    db = Database(); a = Audit(db); ts = TaskService(db, a); bus = EventBus(db, ts, Planner(ts))
    c = NotificationCenter(db, bus, MemoryStore(), clock or (lambda: T), http or FakeHttp()); return c, bus

# ---------- notification rules ----------
def test_default_rules_seeded_and_templates_and_history():
    c, bus = center(); names = {r["name"] for r in c.rules.all()}; assert {"Goal failed", "Important email", "Claude / AI usage limit reached", "AI quota at 80%+"} <= names
    out = c.handle("goal.failed", {"text": "Build app", "error": "tests failing"}); assert out and bus.notes.all()[0]["body"] == "Build app: tests failing" and bus.notes.all()[0]["priority"] == "high"
    assert render("{payload.a.b} {payload.zz}!", {"payload": {"a": {"b": 5}}}) == "5 !"
    assert [e["name"] for e in c.history("goal.*")] == ["goal.failed"] and any(e["name"] == "notification.delivered" for e in c.history())
    c2, b2 = center(); c2.handle("TASK_OVERDUE", {"title": "x"}); assert [e["name"] for e in c2.history("task.*")] == ["task.overdue"]       # legacy event names are mapped

def test_conditions_thresholds_cooldown_wildcards_and_validation():
    c, bus = center(); [c.rules.delete(r["id"]) for r in c.rules.all()]
    r = c.save_rule(dict(name="quota", event_types=["ai.quota_*"], conditions=[{"field": "payload.percent", "op": "gte", "value": 80}, {"field": "payload.provider", "op": "in", "value": ["anthropic", "openai"]}], channels=["inapp"], title="Q"))
    assert c.handle("ai.quota_threshold", {"percent": 50, "provider": "anthropic"}) == [] and c.handle("ai.quota_threshold", {"percent": 80, "provider": "gemini"}) == []
    assert len(c.handle("ai.quota_threshold", {"percent": 80, "provider": "openai"})) == 1
    c.rules.delete(r["id"]); t = c.save_rule(dict(name="3 fails/30m", event_types=["skill.failed"], threshold={"count": 3, "window_minutes": 30}, channels=["inapp"], title="Repeated failures", cooldown_minutes=60))
    for i in range(2): assert c.handle("skill.failed", {}, ref=T + timedelta(minutes=i)) == []
    assert len(c.handle("skill.failed", {}, ref=T + timedelta(minutes=3))) == 1 and c.handle("skill.failed", {}, ref=T + timedelta(minutes=4)) == []            # cooldown
    for i in (70, 71): assert c.handle("skill.failed", {}, ref=T + timedelta(minutes=i)) == []      # old events fall out of the 30-minute window
    assert len(c.handle("skill.failed", {}, ref=T + timedelta(minutes=72))) == 1
    for bad in (dict(name="x", event_types=["a"], priority="critical"), dict(name="x", event_types=["a"], conditions=[{"field": "a", "op": "nope", "value": 1}]), dict(name="x", event_types=["a"], channels=["sms"]), dict(name="x", event_types=["a"], conditions=[{"field": "a", "op": "regex", "value": "("}])):
        with pytest.raises(Exception): c.save_rule(bad)

def test_quiet_hours_hold_flush_urgent_override_and_schedule():
    now = [T]; c, bus = center(lambda: now[0]); [c.rules.delete(r["id"]) for r in c.rules.all()]
    c.set_config(quiet_start="22:00", quiet_end="07:00", tz_offset_minutes=0)
    c.save_rule(dict(name="norm", event_types=["x.normal"], channels=["inapp"], title="N", priority="normal")); c.save_rule(dict(name="urg", event_types=["x.urgent"], channels=["inapp"], title="U", priority="urgent"))
    now[0] = T.replace(hour=23); c.handle("x.normal", {}, now[0]); c.handle("x.urgent", {}, now[0])
    assert [n["title"] for n in bus.notes.all()] == ["U"] and len(c.held.all()) == 1                       # urgent overrides quiet hours, normal is held
    assert c.flush_held(T.replace(hour=23, minute=30)) == 0; assert c.flush_held(T.replace(day=3, hour=7, minute=1)) == 1 and {n["title"] for n in bus.notes.all()} == {"U", "N"}
    c.save_rule(dict(name="workhours", event_types=["x.sched"], channels=["inapp"], title="S", schedule={"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"}))
    c.handle("x.sched", {}, T.replace(hour=12)); c.handle("x.sched", {}, T.replace(day=5, hour=12)); c.handle("x.sched", {}, T.replace(hour=20))        # Wed noon ok; Sat and 20:00 held
    assert sum(1 for n in bus.notes.all() if n["title"] == "S") == 1 and len(c.held.all()) == 2
    assert in_window("22:00", "07:00", 23 * 60) and in_window("22:00", "07:00", 3 * 60) and not in_window("22:00", "07:00", 12 * 60)

def test_channels_ntfy_webhook_secrets_and_failures():
    h = FakeHttp(); c, bus = center(http=h); [c.rules.delete(r["id"]) for r in c.rules.all()]
    pub = c.set_config(ntfy={"server": "https://ntfy.example.com", "topic": "oni-me", "token": "tk_secret"}, webhook={"url": "http://localhost:9/hook"})
    assert pub["ntfy"]["token_set"] and "tk_secret" not in json.dumps(c.config()) and c.secrets.get("ntfy:token") == "tk_secret"
    c.save_rule(dict(name="all", event_types=["goal.failed"], channels=["inapp", "push", "webhook"], priority="urgent", title="Failed: {payload.text}", body="{payload.error}"))
    out = c.handle("goal.failed", {"text": "Build", "error": "boom"})[0]; assert out == {"inapp": True, "push": True, "webhook": True}
    (url, kw), (wurl, wkw) = h.posts; assert url == "https://ntfy.example.com/oni-me" and kw["headers"]["Priority"] == "5" and kw["headers"]["Authorization"] == "Bearer tk_secret" and kw["content"] == b"boom"
    assert wkw["json"]["title"] == "Failed: Build" and wkw["json"]["event"] == "goal.failed"
    bad = FakeHttp(fail=True); c.http = bad; assert "error" in c.handle("goal.failed", {"text": "b", "error": "e"})[0]["push"]       # one channel failing does not stop the others
    c2, _ = center(); [c2.rules.delete(r["id"]) for r in c2.rules.all()]; c2.save_rule(dict(name="p", event_types=["a"], channels=["push"])); assert c2.handle("a", {})[0]["push"] == "not configured"

def test_secret_stores(tmp_path):
    s = VaultFileStore(str(tmp_path / "s.enc")); s.set("k", "s3cr3t-value"); assert s.get("k") == "s3cr3t-value" and b"s3cr3t" not in open(tmp_path / "s.enc", "rb").read() and s.get("missing") is None
    s.delete("k"); assert s.get("k") is None and VaultFileStore(str(tmp_path / "s.enc")).get("k") is None
    d = default_store(str(tmp_path / "d")); d.set("a", "b"); assert d.get("a") == "b"

# ---------- fake IMAP server ----------
def mk(frm, subj, body, to="me@example.com", extra="", date="Wed, 02 Dec 2026 10:00:00 +0000"):
    from email.header import Header
    subj = Header(subj, "utf-8").encode() if not subj.isascii() else subj          # real mail encodes non-ASCII headers (RFC 2047)
    return f"From: {frm}\r\nTo: {to}\r\nSubject: {subj}\r\nDate: {date}\r\n{extra}\r\n".encode(), body.encode()
INBOX = [mk("Boss <boss@corp.com>", "Please review the plan", "Need your sign-off by 2026-12-05 please."),
         mk("News <news@spam.com>", "Weekly digest", "lots of links", extra="List-Unsubscribe: <mailto:x>\r\n"),
         mk("Billing <noreply@shop.com>", "Your invoice", "payment due soon"),
         mk("Friend <sam@friend.org>", "lunch?", "free tomorrow?"),
         mk("Client <c@client.com>", "عاجل: العقد", "نحتاج ردك")]
class IMAPHandler(socketserver.StreamRequestHandler):
    def send(self, s): self.wfile.write(s if isinstance(s, bytes) else s.encode()); self.wfile.flush()
    def handle(self):
        srv = self.server; self.send("* OK fake imap ready\r\n"); ok = False
        while True:
            line = self.rfile.readline().decode().strip()
            if not line: return
            tag, _, rest = line.partition(" "); cmd = rest.split(" ")[0].upper()
            if cmd == "CAPABILITY": self.send(f"* CAPABILITY IMAP4rev1 AUTH=XOAUTH2\r\n{tag} OK capability\r\n")
            elif cmd == "LOGIN":
                u, p = [x.strip('"') for x in rest.split(" ")[1:3]]; ok = (u, p) == srv.creds; self.send(f"{tag} {'OK' if ok else 'NO'} login\r\n")
            elif cmd == "AUTHENTICATE":
                self.send("+ \r\n"); resp = base64.b64decode(self.rfile.readline().strip()).decode(); tok = resp.split("auth=Bearer ")[1].split("\x01")[0]; srv.tokens_seen.append(tok)
                ok = tok in srv.valid_tokens; self.send(f"{tag} {'OK' if ok else 'NO'} auth\r\n")
            elif not ok: self.send(f"{tag} NO not authenticated\r\n")
            elif cmd in ("SELECT", "EXAMINE"): self.send(f"* {len(srv.inbox)} EXISTS\r\n{tag} OK [READ-ONLY] select\r\n")
            elif cmd == "UID" and rest.split(" ")[1].upper() == "SEARCH":
                lo = 1
                if "UID" in rest.upper().split(" ")[2:]: lo = int(rest.split(" ")[-1].split(":")[0])
                self.send("* SEARCH " + " ".join(str(i + 1) for i in range(len(srv.inbox)) if i + 1 >= lo) + f"\r\n{tag} OK search\r\n")
            elif cmd == "UID" and rest.split(" ")[1].upper() == "FETCH":
                n = int(rest.split(" ")[2]); h, b = srv.inbox[n - 1]; srv.fetches.append(n)
                if "HEADER" in rest: self.send(f"* {n} FETCH (UID {n} BODY[HEADER] {{{len(h)}}}\r\n".encode() + h + f" BODY[TEXT]<0> {{{len(b)}}}\r\n".encode() + b + b")\r\n")
                else: self.send(f"* {n} FETCH (UID {n} BODY[TEXT]<0> {{{len(b)}}}\r\n".encode() + b + b")\r\n")
                self.send(f"{tag} OK fetch\r\n")
            elif cmd == "LOGOUT": self.send(f"* BYE\r\n{tag} OK bye\r\n"); return
            else: self.send(f"{tag} BAD unknown\r\n")
class IMAPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True; daemon_threads = True
@pytest.fixture
def imap():
    s = IMAPServer(("127.0.0.1", 0), IMAPHandler); s.inbox = list(INBOX); s.creds = ("me@example.com", "app-pass"); s.valid_tokens = {"AT1"}; s.tokens_seen = []; s.fetches = []
    threading.Thread(target=s.serve_forever, daemon=True).start(); yield s; s.shutdown(); s.server_close()

def svc(imap, router=None, events=None):
    db = Database(); ev = events if events is not None else []
    return MailService(db, Audit(db), MemoryStore(), router, lambda n, p: ev.append((n, p))), ev

# ---------- mail ----------
def test_classification_rules_and_deadlines():
    r = {**DEFAULT_RULES, "vip_senders": ["boss@corp.com"], "vip_domains": ["client.com"], "mute_senders": ["spam@x.com"]}
    base = dict(from_addr="boss@corp.com", subject="Plan", snippet="due by 2026-12-05", in_reply_to=False, bulk=False, to_me=True)
    k = classify(base, r, T); assert k["label"] == "important" and "VIP sender" in k["reasons"] and k["deadlines"] == ["2026-12-05"]
    assert classify({**base, "from_addr": "spam@x.com"}, r, T)["score"] == 0 and classify({**base, "from_addr": "n@y.com", "bulk": True, "subject": "digest", "snippet": "hi"}, r, T)["label"] == "low"
    assert classify({**base, "from_addr": "z@client.com", "snippet": "", "subject": "Urgent: contract"}, r, T)["label"] == "important"
    assert detect_deadlines("send it by Friday", T) == ["2026-12-04"] and detect_deadlines("due tomorrow", T) == ["2026-12-03"] and detect_deadlines("nothing here") == []

def test_imap_poll_incremental_rules_events_privacy_and_summary(imap):
    port = imap.server_address[1]; llm = Scripted(lambda m, s, n: J(important="العقد" in m[0]["content"], reason="client contract") if "triage" in s else "Boss wants sign-off on the plan by Dec 5.")
    class Cloud(Provider):
        name, local = "cloud", False
        def chat(self, m, s="", timeout=30): raise AssertionError("email content must never reach a cloud model")
        def generate(self, p, s="", timeout=30): return self.chat([], s)
    router = ModelRouter([llm], [Cloud()], cloud_enabled=True); m, ev = svc(imap, router)
    m.set_rules(vip_senders=["boss@corp.com"]); a = m.add_account("work", "imap", "me@example.com", "app-pass", host="127.0.0.1", port=port, ssl=False)
    assert m.test_connection("work")["ok"] and "app-pass" not in json.dumps(m.accts.all())                               # password lives only in the secret store
    new = m.poll("work", ref=T); by = {x["subject"]: x for x in new}
    assert by["Please review the plan"]["label"] == "important" and by["Weekly digest"]["label"] == "low" and by["Your invoice"]["label"] != "important"
    assert by["عاجل: العقد"]["label"] == "important" and any("AI judged" in r for r in by["عاجل: العقد"]["reasons"])             # rules + local-LLM refinement on ambiguous mail
    names = [e[0] for e in ev]; assert names.count("mail.important") == 2 and "mail.sender" in names and "mail.deadline" in names and "mail.keyword" in names
    assert all("body" not in x for x in new) and len(by["Please review the plan"]["snippet"]) <= 500
    imap.inbox.append(mk("Boss <boss@corp.com>", "Follow up", "urgent: call me")); n2 = m.poll("work", ref=T); assert [x["subject"] for x in n2] == ["Follow up"] and imap.fetches.count(6) == 1   # only new mail fetched
    assert m.search("plan")[0]["subject"] == "Please review the plan" and all(x["label"] == "important" for x in m.search(important_only=True))
    s = m.summarize(by["Please review the plan"]["id"]); assert "sign-off" in s and m.summarize(by["Please review the plan"]["id"]) == s and m.mail.get(by["Please review the plan"]["id"])["summary"] == s
    m.set_rules(retention_days=0); assert m.purge(0) >= 5 and not m.mail.all()

def test_imap_errors_and_account_removal(imap):
    port = imap.server_address[1]; m, _ = svc(imap); m.add_account("bad", "imap", "me@example.com", "WRONG", host="127.0.0.1", port=port, ssl=False)
    with pytest.raises(MailError): m.poll("bad")
    assert m.accts.get("mail:bad")["last_error"]; assert m.remove_account("bad") and m.secrets.get("mail:bad:password") is None
    with pytest.raises(MailError): m.add_account("x", "imap", "u", "p")                                                   # generic IMAP needs a host
    with pytest.raises(MailError): m.add_account("x", "pop3", "u", "p", host="h")
    assert m.add_account("g", "gmail", "me@gmail.com")["host"] == "imap.gmail.com" and m.accts.get("mail:g")["auth"] == "oauth2"

# ---------- OAuth ----------
class TokenSrv(http.server.BaseHTTPRequestHandler):
    log = []
    def log_message(self, *a): pass
    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()); form = {k: v[0] for k, v in form.items()}; TokenSrv.log.append(form)
        if form["grant_type"] == "authorization_code":
            ok = form["code"] == "code123" and base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() == TokenSrv.challenge
            body = {"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600} if ok else None
        else: body = {"access_token": "AT2", "expires_in": 3600} if form["refresh_token"] == "RT1" else None
        self.send_response(200 if body else 400); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(json.dumps(body or {"error": "invalid_grant"}).encode())

def test_oauth_pkce_exchange_refresh_and_xoauth2_poll(imap, monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TokenSrv); threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setitem(PROVIDERS["gmail"], "token_url", f"http://127.0.0.1:{srv.server_port}/token"); imap.valid_tokens = {"AT1", "AT2"}
    m, ev = svc(imap); url = m.oauth_start("gm", "gmail", "me@example.com", "cid", "csecret", "http://127.0.0.1:8000/api/v1/oauth/callback"); q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://accounts.google.com/") and q["code_challenge_method"] == "S256" and q["scope"] == "https://mail.google.com/" and q["access_type"] == "offline" and q["client_id"] == "cid"
    TokenSrv.challenge = q["code_challenge"]
    with pytest.raises(MailError): m.oauth_callback("bogus-state", "code123")                                       # CSRF protection
    acct = m.oauth_callback(q["state"], "code123"); assert acct["auth"] == "oauth2" and json.loads(m.secrets.get("mail:gm:oauth"))["refresh_token"] == "RT1"
    with pytest.raises(MailError): m.oauth_callback(q["state"], "code123")                                          # state is single-use
    a = m.accts.get("mail:gm"); a.update(host="127.0.0.1", port=imap.server_address[1], ssl=False); m.accts.put(a)
    assert len(m.poll("gm", ref=T)) == 5 and imap.tokens_seen == ["AT1"]
    tok = json.loads(m.secrets.get("mail:gm:oauth")); tok["expires_at"] = time.time() - 5; m.secrets.set("mail:gm:oauth", json.dumps(tok)); imap.inbox.append(mk("a@b.com", "new", "x"))
    assert len(m.poll("gm", ref=T)) == 1 and imap.tokens_seen[-1] == "AT2" and json.loads(m.secrets.get("mail:gm:oauth"))["refresh_token"] == "RT1"     # refreshed token used
    v, c = pkce(); assert base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() == c
    with pytest.raises(OAuthError): OAuthClient("gmail", "cid", None, "http://x").refresh("wrong")
    with pytest.raises(OAuthError): OAuthClient("yahoo", "c")
    srv.shutdown()
