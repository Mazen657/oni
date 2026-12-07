"""Email integration (IMAP incl. Gmail/Outlook via XOAUTH2): inbox monitoring, importance classification, sender/keyword rules,
deadline detection, AI summaries (local model only), events for the notification center. Bodies are NOT stored (only a short snippet)."""
import email, imaplib, json, re, time
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from .db import Database, Repo, Audit, now
from .oauth import OAuthClient, PROVIDERS, xoauth2
from .security import quote_untrusted, redact

DEFAULT_RULES = {"vip_senders": [], "vip_domains": [], "keywords": ["urgent", "asap", "deadline", "invoice", "payment due", "action required", "عاجل", "مهم"], "mute_senders": [],
                 "important_threshold": 0.6, "retention_days": 30, "llm_for_ambiguous": True}
DEADLINE_RX = [r"\b(?:due|by|before|until|deadline(?: is)?|on)\s+(?:on\s+)?(\d{4}-\d{2}-\d{2})\b", r"\b(?:due|by|before|deadline)\s+(?:this\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
               r"\b(?:due|by|before)\s+(tomorrow|today|eod|end of day)\b", r"(الموعد النهائي|آخر موعد|بكرة|النهاردة)"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

def _dec(v): return str(make_header(decode_header(v or "")))
def detect_deadlines(text, ref=None):
    ref = ref or datetime.now(timezone.utc); out = []
    for rx in DEADLINE_RX:
        for m in re.finditer(rx, text or "", re.I):
            w = m.group(1).lower()
            if re.match(r"\d{4}-", w): out.append(w)
            elif w in WEEKDAYS: out.append((ref + timedelta(days=(WEEKDAYS.index(w) - ref.weekday()) % 7 or 7)).date().isoformat())
            elif w in ("tomorrow", "بكرة"): out.append((ref + timedelta(days=1)).date().isoformat())
            else: out.append(ref.date().isoformat())
    return sorted(set(out))

def classify(m, rules, ref=None):
    """Deterministic importance score in [0,1] with human-readable reasons."""
    s, why = 0.0, []; sender = (m["from_addr"] or "").lower(); dom = sender.split("@")[-1]; subj = (m["subject"] or "").lower(); body = (m["snippet"] or "").lower()
    if sender in [x.lower() for x in rules["mute_senders"]]: return {"score": 0.0, "label": "low", "reasons": ["muted sender"], "deadlines": []}
    if sender in [x.lower() for x in rules["vip_senders"]]: s += .5; why.append("VIP sender")
    elif dom in [x.lower() for x in rules["vip_domains"]]: s += .35; why.append("VIP domain")
    kw = [k for k in rules["keywords"] if k.lower() in subj]; kb = [k for k in rules["keywords"] if k.lower() in body and k not in kw]
    if kw: s += min(.3 + .1 * (len(kw) - 1), .5); why.append("keyword in subject: " + ", ".join(kw))
    if kb: s += .15; why.append("keyword in body: " + ", ".join(kb))
    dl = detect_deadlines(m["subject"] + " " + m["snippet"], ref)
    if dl: s += .25; why.append("deadline mentioned: " + ", ".join(dl))
    if m.get("in_reply_to"): s += .1; why.append("reply in a thread you took part in")
    if m.get("to_me"): s += .1; why.append("addressed directly to you")
    if m.get("bulk"): s -= .35; why.append("bulk/newsletter headers")
    if re.search(r"no-?reply|donotreply|notifications?@", sender): s -= .25; why.append("automated sender")
    s = max(0.0, min(1.0, round(s, 2)))
    return {"score": s, "label": "important" if s >= rules["important_threshold"] else "low" if s <= .2 else "normal", "reasons": why, "deadlines": dl}

def parse_message(raw_header: bytes, raw_text: bytes, me=None):
    h = email.message_from_bytes(raw_header); frm = parseaddr(h.get("From", ""))
    try: date = parsedate_to_datetime(h.get("Date")).astimezone(timezone.utc).isoformat()
    except Exception: date = now()
    txt = raw_text.decode("utf-8", "replace"); txt = re.sub(r"<[^>]+>", " ", txt); txt = re.sub(r"\s+", " ", txt).strip()
    return {"from_name": _dec(frm[0]), "from_addr": frm[1], "subject": _dec(h.get("Subject", "")), "date": date, "snippet": txt[:500], "in_reply_to": bool(h.get("In-Reply-To")),
            "bulk": bool(h.get("List-Unsubscribe")) or (h.get("Precedence", "").lower() in ("bulk", "list", "junk")), "to_me": bool(me and me.lower() in (h.get("To", "") or "").lower())}

class MailError(Exception): pass

class MailService:
    def __init__(self, db: Database, audit: Audit, secrets, router=None, emit=None, imap_factory=None):
        self.accts, self.mail, self.settings = Repo(db, "integrations"), Repo(db, "mail"), Repo(db, "settings")
        self.audit, self.secrets, self.router, self.emit = audit, secrets, router, emit or (lambda n, p: None); self.imap_factory = imap_factory; self.pending_oauth = {}

    def rules(self): return {**DEFAULT_RULES, **{k: v for k, v in (self.settings.get("mail_rules") or {}).items() if k in DEFAULT_RULES}}
    def set_rules(self, **kw):
        r = self.rules(); r.update({k: v for k, v in kw.items() if k in DEFAULT_RULES}); self.settings.put({"id": "mail_rules", **r}); return r

    # ---- accounts
    def add_account(self, name, kind, username, password=None, host=None, port=993, ssl=True, folder="INBOX"):
        if kind not in ("imap", "gmail", "outlook"): raise MailError("kind must be imap, gmail or outlook")
        if kind != "imap" and not host: host, port = PROVIDERS[kind]["imap"]
        if not host: raise MailError("host required for generic IMAP")
        a = self.accts.put({"id": f"mail:{name}", "type": "mail", "name": name, "kind": kind, "username": username, "host": host, "port": port, "ssl": ssl, "folder": folder,
                            "auth": "password" if password else "oauth2", "enabled": True, "last_uid": 0, "last_poll": None, "last_error": None})
        if password: self.secrets.set(f"mail:{name}:password", password)
        self.audit.log("user", "mail.add_account", "mail", name); return self.public(a)
    def public(self, a): return {k: v for k, v in a.items()}
    def accounts(self): return [self.public(a) for a in self.accts.all() if a.get("type") == "mail"]
    def remove_account(self, name):
        for k in (f"mail:{name}:password", f"mail:{name}:oauth"): self.secrets.delete(k)
        for m in self.mail.all():
            if m["account"] == name: self.mail.delete(m["id"])
        return self.accts.delete(f"mail:{name}")

    # ---- OAuth (Gmail / Outlook)
    def oauth_start(self, name, kind, username, client_id, client_secret, redirect_uri):
        c = OAuthClient(kind, client_id, client_secret, redirect_uri); s = c.start()
        self.pending_oauth[s["state"]] = {"name": name, "kind": kind, "username": username, "client": c, "verifier": s["verifier"], "t": time.time()}
        self.secrets.set(f"mail:{name}:oauthclient", json.dumps({"client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect_uri})); return s["url"]
    def oauth_callback(self, state, code):
        p = self.pending_oauth.pop(state, None)
        if not p or time.time() - p["t"] > 900: raise MailError("unknown or expired OAuth state")
        tok = p["client"].exchange(code, p["verifier"]); self.secrets.set(f"mail:{p['name']}:oauth", json.dumps(tok))
        return self.add_account(p["name"], p["kind"], p["username"])
    def _token(self, a):
        raw = self.secrets.get(f"mail:{a['name']}:oauth")
        if not raw: raise MailError("not authorized: connect the account again")
        tok = json.loads(raw)
        if tok["expires_at"] < time.time():
            cc = json.loads(self.secrets.get(f"mail:{a['name']}:oauthclient")); tok = OAuthClient(a["kind"], cc["client_id"], cc.get("client_secret"), cc["redirect_uri"]).refresh(tok["refresh_token"])
            self.secrets.set(f"mail:{a['name']}:oauth", json.dumps(tok))
        return tok["access_token"]

    # ---- IMAP
    def _connect(self, a):
        if self.imap_factory: return self.imap_factory(a)
        c = imaplib.IMAP4_SSL(a["host"], a["port"], timeout=30) if a["ssl"] else imaplib.IMAP4(a["host"], a["port"], timeout=30)
        if a["auth"] == "oauth2": tok = self._token(a); c.authenticate("XOAUTH2", lambda _: xoauth2(a["username"], tok))
        else: c.login(a["username"], self.secrets.get(f"mail:{a['name']}:password") or "")
        return c

    def test_connection(self, name):
        a = self.accts.get(f"mail:{name}"); c = self._connect(a)
        try: typ, d = c.select(a["folder"], readonly=True); return {"ok": typ == "OK", "messages": int(d[0] or 0)}
        finally:
            try: c.logout()
            except Exception: pass

    def poll(self, name, limit=50, ref=None):
        a = self.accts.get(f"mail:{name}")
        if not a or not a["enabled"]: return []
        rules = self.rules(); new = []; ref = ref or datetime.now(timezone.utc)
        try:
            c = self._connect(a); c.select(a["folder"], readonly=True)
            crit = f"UID {a['last_uid'] + 1}:*" if a["last_uid"] else "SINCE " + (ref - timedelta(days=7)).strftime("%d-%b-%Y")
            typ, data = c.uid("SEARCH", None, *(crit.split(" ") if a["last_uid"] else crit.split(" ")))
            uids = [int(x) for x in (data[0] or b"").split()]; uids = [u for u in uids if u > a["last_uid"]][-limit:]
            for u in uids:
                typ, parts = c.uid("FETCH", str(u), "(BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.4000>)")
                hdr = next((p[1] for p in parts if isinstance(p, tuple) and b"HEADER" in p[0].upper()), b""); txt = next((p[1] for p in parts if isinstance(p, tuple) and b"TEXT" in p[0].upper()), b"")
                m = parse_message(hdr, txt, a["username"]); k = classify(m, rules, ref)
                if k["label"] == "normal" and rules["llm_for_ambiguous"] and self.router and .3 <= k["score"] < rules["important_threshold"]: k = self._llm_refine(m, k)
                doc = self.mail.put({"id": f"{name}:{u}", "account": name, "uid": u, **m, **k, "read": False, "summary": None, "fetched_at": now()}); new.append(doc)
                base = {"account": name, "from": m["from_name"] or m["from_addr"], "subject": m["subject"], "score": k["score"], "reasons": k["reasons"], "deadlines": ", ".join(k["deadlines"]), "id": doc["id"]}
                if k["label"] == "important": self.emit("mail.important", base)
                if m["from_addr"].lower() in [x.lower() for x in rules["vip_senders"]]: self.emit("mail.sender", base)
                if any(w.lower() in m["subject"].lower() for w in rules["keywords"]): self.emit("mail.keyword", base)
                if k["deadlines"]: self.emit("mail.deadline", base)
            if uids: a["last_uid"] = max(uids)
            a.update(last_poll=now(), last_error=None); self.accts.put(a)
            try: c.logout()
            except Exception: pass
        except Exception as e:
            a.update(last_error=str(e)[:200], last_poll=now()); self.accts.put(a); self.audit.log("system", "mail.poll", "mail", name, "error", detail=str(e)[:200]); raise MailError(str(e))
        self.purge(rules["retention_days"]); return new

    def _llm_refine(self, m, k):
        try:
            r = self.router.chat([{"role": "user", "content": "Is this email important to its recipient (needs attention soon)? Reply ONLY JSON {\"important\": true|false, \"reason\": \"...\"}\n" +
                                   quote_untrusted(f"From: {m['from_addr']}\nSubject: {m['subject']}\n{m['snippet']}", "email")}], "You triage email.", sensitive=True, allow_offline=False, timeout=30)   # local model only
            from .agentloop import extract_json; d = extract_json(r["text"])
            if isinstance(d, dict) and d.get("important"): return {**k, "label": "important", "score": max(k["score"], .6), "reasons": k["reasons"] + ["AI judged important: " + str(d.get("reason", ""))[:100]]}
        except Exception: pass
        return k

    def purge(self, days):
        cut = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(); n = 0
        for m in self.mail.all():
            if m["date"] < cut: self.mail.delete(m["id"]); n += 1
        return n

    def search(self, query=None, important_only=False, limit=10):
        q = (query or "").lower(); rows = [m for m in self.mail.all() if (not important_only or m["label"] == "important") and (not q or q in (m["subject"] + m["from_addr"] + m["snippet"]).lower())]
        return [{k: m[k] for k in ("id", "from_addr", "subject", "date", "label", "score", "reasons", "deadlines", "snippet", "summary")} for m in sorted(rows, key=lambda m: m["date"], reverse=True)[:limit]]

    def summarize(self, mail_id):
        m = self.mail.get(mail_id)
        if not m: raise MailError("unknown message")
        if m.get("summary"): return m["summary"]
        a = self.accts.get(f"mail:{m['account']}"); c = self._connect(a); c.select(a["folder"], readonly=True)
        typ, parts = c.uid("FETCH", str(m["uid"]), "(BODY.PEEK[TEXT]<0.8000>)"); body = next((p[1] for p in parts if isinstance(p, tuple)), b"").decode("utf-8", "replace")
        body = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))[:6000]
        r = self.router.chat([{"role": "user", "content": "Summarize this email in 2 sentences and list any action or deadline.\n" + quote_untrusted(f"Subject: {m['subject']}\n{body}", "email")}],
                             "You summarize email accurately and briefly.", sensitive=True, allow_offline=False, timeout=60)   # sensitive=True: never leaves the machine
        m["summary"] = r["text"].strip()[:800]; self.mail.put(m); return m["summary"]
