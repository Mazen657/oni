"""Playwright browser automation. One dedicated worker thread owns the browser (Playwright's sync API is thread-bound).
A persistent profile keeps the user's own logged-in sessions: the agent never sees or types credentials.
Every action verifies the live page host against the requested (and allow-listed) domain."""
import json, os, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from .privacy import is_sensitive, redact

class BrowserError(RuntimeError): pass
def host_of(u): return (urlparse(u if "://" in (u or "") else "//" + (u or "")).hostname or "").lower()
def host_matches(h, d): h, d = h.lower(), d.lower(); return h == d or h.endswith("." + d)

RECORDER_JS = r"""
(() => {
  if (window.__oniRec) return; window.__oniRec = true;
  const sel = (el) => {
    if (el.id) return '#' + CSS.escape(el.id);
    const t = el.getAttribute('data-testid'); if (t) return `[data-testid="${t}"]`;
    const n = el.getAttribute('name'); if (n) return `${el.tagName.toLowerCase()}[name="${n}"]`;
    const a = el.getAttribute('aria-label'); if (a) return `${el.tagName.toLowerCase()}[aria-label="${a}"]`;
    const path = []; let e = el;
    while (e && e.nodeType === 1 && path.length < 4) { let i = 1, s = e; while ((s = s.previousElementSibling)) if (s.tagName === e.tagName) i++; path.unshift(`${e.tagName.toLowerCase()}:nth-of-type(${i})`); e = e.parentElement; }
    return path.join(' > ');
  };
  const info = (el) => ({selector: sel(el), name: el.getAttribute('aria-label') || el.getAttribute('name') || el.id || '', role: el.getAttribute('role') || el.tagName.toLowerCase(),
        text: (el.innerText || '').slice(0, 60), is_password: el.type === 'password', input_type: el.type || ''});
  document.addEventListener('click', e => { const el = e.target.closest('a,button,input,select,[role=button],[role=link]') || e.target;
      window.__oni_event({type: 'click', target: info(el), url_before: location.href}); }, true);
  document.addEventListener('change', e => { const el = e.target; const i = info(el);
      window.__oni_event({type: el.tagName === 'SELECT' ? 'select' : 'type', target: i, value: i.is_password ? null : String(el.value || '').slice(0, 500), input_type: i.input_type}); }, true);
})();
"""

class BrowserAdapter:
    def __init__(self, profile_dir, downloads_dir, allowed_domains, headless=False, files=None, cancel: threading.Event | None = None, channel=""):
        self.channel = channel or None
        self.profile, self.downloads, self.allowed, self.headless, self.files = profile_dir, downloads_dir, allowed_domains, headless, files
        self.cancel = cancel or threading.Event(); self._ex = ThreadPoolExecutor(1, thread_name_prefix="oni-browser")
        self._pw = self._ctx = self._page = None; self._rec_cb = None; self._rec_domains = None; self._last_download = None; self._last_click = None

    def _run(self, fn, *a):
        return self._ex.submit(fn, *a).result()

    # ---- lifecycle
    def _ensure(self):
        if self._ctx: return
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(self.profile, headless=self.headless, accept_downloads=True, **({"channel": self.channel} if self.channel else {}))
        self._ctx.expose_binding("__oni_event", lambda src, ev: self._on_dom_event(src["page"], ev))
        self._ctx.add_init_script(RECORDER_JS)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._ctx.on("page", lambda p: self._hook(p)); self._hook(self._page)
    def _hook(self, page):
        page.on("framenavigated", lambda fr: self._on_nav(page, fr))
        page.on("download", lambda d: self._on_download(d))
    def close(self):
        def c():
            if self._ctx: self._ctx.close()
            if self._pw: self._pw.stop()
            self._ctx = self._pw = None
        self._run(c); self._ex.shutdown(wait=False)

    # ---- guards
    def _guard(self, domain):
        if not domain: raise BrowserError("domain is required")
        if not any(host_matches(domain, a) for a in self.allowed): raise BrowserError(f"domain not allowed on this device: {domain}")
        h = host_of(self._page.url)
        if not host_matches(h, domain): raise BrowserError(f"page host '{h}' does not match expected domain '{domain}'")
    def _el(self, selector, timeout):
        loc = self._page.locator(selector).first; loc.wait_for(state="visible", timeout=int(timeout * 1000)); return loc

    # ---- actions
    def goto(self, url, domain, timeout=30):
        def f():
            self._ensure()
            if host_of(url) != domain.lower() and not host_matches(host_of(url), domain): raise BrowserError("url host does not match domain")
            if not any(host_matches(domain, a) for a in self.allowed): raise BrowserError(f"domain not allowed on this device: {domain}")
            self._page.goto(url, timeout=int(timeout * 1000)); return {"url": self._page.url, "title": self._page.title()}
        return self._run(f)
    def click(self, domain, selector, timeout=15):
        def f(): self._ensure(); self._guard(domain); self._el(selector, timeout).click(timeout=int(timeout * 1000)); return True
        return self._run(f)
    def fill(self, domain, selector, value, timeout=15, sensitive=False):
        def f():
            self._ensure(); self._guard(domain); el = self._el(selector, timeout)
            if el.get_attribute("type") == "password" and not sensitive: raise BrowserError("refusing to fill a password field without sensitive=true runtime input")
            el.fill(str(value), timeout=int(timeout * 1000)); return True
        return self._run(f)
    def read(self, domain, selector, timeout=15):
        def f(): self._ensure(); self._guard(domain); return self._el(selector, timeout).inner_text()[:20000]
        return self._run(f)
    def download(self, domain, selector, save_as, timeout=60):
        def f():
            self._ensure(); self._guard(domain)
            with self._page.expect_download(timeout=int(timeout * 1000)) as di: self._el(selector, 15).click()
            d = di.value
            target = self.files.check(save_as) if self.files else save_as
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target): raise BrowserError("download target already exists")
            d.save_as(target); return target
        return self._run(f)
    # ---- browser intelligence
    SNAPSHOT_JS = r"""() => {
      const t = (e, n=200) => ((e.innerText || e.value || '') + '').trim().slice(0, n);
      const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
      const msgs = [...document.querySelectorAll('[data-message-author-role],[data-testid^="conversation-turn"],[role="article"],article')].slice(-60)
          .map(e => ({role: e.getAttribute('data-message-author-role') || '', text: (e.innerText || '').trim().slice(0, 20000)}));
      return {url: location.href, title: document.title, text: (document.body ? document.body.innerText : '').slice(-200000),
        headings: [...document.querySelectorAll('h1,h2,h3')].slice(0, 60).map(e => t(e, 120)),
        buttons: [...document.querySelectorAll('button,[role=button],input[type=submit],input[type=button]')].filter(vis).slice(0, 120)
          .map(b => ({text: t(b, 80), aria: b.getAttribute('aria-label') || '', disabled: !!b.disabled || b.getAttribute('aria-disabled') === 'true'})),
        alerts: [...document.querySelectorAll('[role=alert],[role=status],[aria-live=assertive],.error,.alert,.toast')].slice(0, 20).map(e => t(e, 300)),
        links: [...document.querySelectorAll('a[href]')].slice(0, 100).map(a => ({text: t(a, 80), href: a.href})),
        inputs: [...document.querySelectorAll('input,textarea,select')].filter(vis).slice(0, 60).map(i => ({name: i.name || i.id || '', type: i.type || i.tagName.toLowerCase(), placeholder: i.placeholder || ''})),
        code_blocks: [...document.querySelectorAll('pre')].slice(-40).map(e => (e.innerText || '').slice(0, 5000)),
        messages: msgs};
    }"""
    def snapshot(self, domain, timeout=15):
        def f(): self._ensure(); self._guard(domain); return self._page.evaluate(self.SNAPSHOT_JS)
        return self._run(f)
    def extract(self, domain, spec, timeout=15):
        """spec: {name: "css"} or {name: {"selector": css, "attr": "href"|None, "all": bool}} -> structured dict."""
        def f():
            self._ensure(); self._guard(domain); out = {}
            for name, s in spec.items():
                sel, attr, many = (s, None, False) if isinstance(s, str) else (s["selector"], s.get("attr"), bool(s.get("all")))
                loc = self._page.locator(sel)
                get = (lambda l: l.get_attribute(attr)) if attr else (lambda l: l.inner_text())
                out[name] = [get(loc.nth(i)) for i in range(min(loc.count(), 200))] if many else (get(loc.first) if loc.count() else None)
            return out
        return self._run(f)
    def wait_text(self, domain, text, timeout=30, regex=False):
        import re
        def f():
            self._ensure(); self._guard(domain); end = time.time() + timeout
            while time.time() < end:
                if self.cancel.is_set(): raise BrowserError("cancelled")
                body = self._page.evaluate("() => document.body ? document.body.innerText : ''")
                if (re.search(text, body) if regex else text in body): return True
                time.sleep(0.4)
            return False
        return self._run(f)
    def upload(self, domain, selector, path, timeout=15):
        def f():
            self._ensure(); self._guard(domain); p = self.files.check(path) if self.files else path
            if not os.path.isfile(p): raise BrowserError("upload source is not a file")
            self._page.locator(selector).first.set_input_files(p, timeout=int(timeout * 1000)); return os.path.basename(p)
        return self._run(f)
    def screenshot(self, domain):
        def f(): self._ensure(); self._guard(domain); return self._page.screenshot(type="png")
        return self._run(f)
    # ---- verification helpers
    def element_exists(self, domain, selector, timeout=5):
        def f():
            self._ensure(); self._guard(domain)
            try: self._page.locator(selector).first.wait_for(state="attached", timeout=int(timeout * 1000)); return True
            except Exception: return False
        return self._run(f)
    def text_equals(self, domain, selector, text, timeout=5):
        def f():
            self._ensure(); self._guard(domain); loc = self._page.locator(selector).first
            try: loc.wait_for(state="attached", timeout=int(timeout * 1000))
            except Exception: return False
            v = loc.input_value() if loc.evaluate("e => 'value' in e") else loc.inner_text()
            return v == text
        return self._run(f)
    def url_contains(self, text):
        return self._run(lambda: (self._ensure(), text.lower() in self._page.url.lower())[1])
    def current_host(self): return self._run(lambda: host_of(self._page.url) if self._page else "")

    # ---- recording (Teach Mode)
    def start_recording(self, callback, excluded_domains=()):
        self._rec_cb = callback; self._rec_excluded = list(excluded_domains); self._rec_t0 = time.time(); self._run(self._ensure)
    def stop_recording(self): self._rec_cb = None
    def _emit(self, ev):
        cb = self._rec_cb
        if not cb: return
        d = ev.get("domain") or ""
        if d and any(host_matches(d, x) for x in self._rec_excluded): return
        ev["t"] = round(time.time() - self._rec_t0, 3); ev["app"] = "browser"; cb(ev)
    def _on_dom_event(self, page, ev):
        ev["domain"] = host_of(page.url)
        t = ev.get("target") or {}
        if ev["type"] == "type" and (t.get("is_password") or is_sensitive(t.get("name"), t.get("selector"))): ev["value"] = None; ev["redacted"] = True; ev["field"] = t.get("name") or "secret"
        if ev["type"] == "click": self._last_click = t.get("selector")
        self._emit(ev)
    def _on_nav(self, page, frame):
        if frame == page.main_frame and self._rec_cb: self._emit({"type": "navigate", "url": frame.url, "domain": host_of(frame.url)})
    def _on_download(self, d):
        if self._rec_cb: self._emit({"type": "download", "path": os.path.join(self.downloads, d.suggested_filename), "domain": host_of(d.url), "target": {"name": d.suggested_filename, "selector": self._last_click}})
