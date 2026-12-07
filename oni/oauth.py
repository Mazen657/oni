"""OAuth 2.0 authorization-code + PKCE for Gmail and Microsoft (Outlook/Office 365) IMAP access (XOAUTH2).
You must register your own OAuth client with Google / Microsoft (ONI cannot ship one). Endpoints/scopes follow each provider's public docs;
verified here only against a local token endpoint."""
import base64, hashlib, secrets, time
from urllib.parse import urlencode
import httpx

PROVIDERS = {
    "gmail": {"auth_url": "https://accounts.google.com/o/oauth2/v2/auth", "token_url": "https://oauth2.googleapis.com/token", "scope": "https://mail.google.com/",
              "extra": {"access_type": "offline", "prompt": "consent"}, "imap": ("imap.gmail.com", 993)},
    "outlook": {"auth_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize", "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                "scope": "https://outlook.office.com/IMAP.AccessAsUser.All offline_access", "extra": {}, "imap": ("outlook.office365.com", 993)},
}

def pkce():
    v = secrets.token_urlsafe(64); c = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode(); return v, c

class OAuthError(Exception): pass

class OAuthClient:
    def __init__(self, provider, client_id, client_secret=None, redirect_uri="http://127.0.0.1:8000/api/v1/oauth/callback", cfg=None):
        if provider not in PROVIDERS: raise OAuthError("unknown OAuth provider")
        self.p = cfg or PROVIDERS[provider]; self.provider, self.client_id, self.secret, self.redirect = provider, client_id, client_secret, redirect_uri
    def start(self):
        state = secrets.token_urlsafe(24); verifier, challenge = pkce()
        q = {"client_id": self.client_id, "redirect_uri": self.redirect, "response_type": "code", "scope": self.p["scope"], "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", **self.p["extra"]}
        return {"url": self.p["auth_url"] + "?" + urlencode(q), "state": state, "verifier": verifier}
    def _token(self, data):
        if self.secret: data["client_secret"] = self.secret
        r = httpx.post(self.p["token_url"], data={"client_id": self.client_id, **data}, timeout=20)
        if r.status_code >= 400: raise OAuthError(f"token endpoint error {r.status_code}: {r.text[:200]}")
        j = r.json(); return {"access_token": j["access_token"], "refresh_token": j.get("refresh_token"), "expires_at": time.time() + int(j.get("expires_in", 3600)) - 60}
    def exchange(self, code, verifier): return self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect, "code_verifier": verifier})
    def refresh(self, refresh_token):
        t = self._token({"grant_type": "refresh_token", "refresh_token": refresh_token}); t["refresh_token"] = t["refresh_token"] or refresh_token; return t

def xoauth2(user, token): return f"user={user}\x01auth=Bearer {token}\x01\x01".encode()
