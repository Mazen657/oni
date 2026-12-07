"""Provider-agnostic LLM layer: unified interface, model router, fallback."""
import json
from abc import ABC, abstractmethod
import httpx
from .providers import ProviderCapabilities, requirements_met

class ProviderError(Exception):
    def __init__(self, msg="", status=None): super().__init__(msg); self.status = status

class Provider(ABC):
    name = "base"; local = True
    capabilities = ProviderCapabilities(local=True, model_listing=False)
    @abstractmethod
    def generate(self, prompt: str, system: str = "", timeout: float = 30) -> str: ...
    def generate_structured(self, prompt: str, schema_keys: list, system: str = "", timeout: float = 30) -> dict:
        raw = self.generate(prompt + "\nRespond ONLY with JSON.", system, timeout)
        try:
            data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except Exception as e:
            raise ProviderError(f"invalid JSON: {e}")
        missing = [k for k in schema_keys if k not in data]
        if missing: raise ProviderError(f"missing keys {missing}")
        return data
    def chat(self, messages: list, system: str = "", timeout: float = 30) -> str:
        """Multi-turn call. Providers override with their native message API; the default flattens history into one prompt."""
        if len(messages) == 1: return self.generate(messages[0]["content"], system, timeout)
        flat = "\n".join(f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}" for m in messages) + "\nAssistant:"
        return self.generate(flat, system, timeout)
    def chat_stream(self, messages: list, system: str = "", timeout: float = 30):
        for w in self.chat(messages, system, timeout).split(" "): yield w + " "
    def metadata(self): return {"name": self.name, "local": self.local, "capabilities": self.capabilities.as_dict()}
    def stream(self, prompt: str, system: str = "", timeout: float = 30):
        """Default: generate then chunk by words. Providers with native streaming override this."""
        for w in self.generate(prompt, system, timeout).split(" "): yield w + " "
    def estimate_tokens(self, text: str) -> int: return max(1, len(text) // 4)

class OfflineProvider(Provider):
    """Always-available deterministic fallback so the product works without any model."""
    name = "offline"
    capabilities = ProviderCapabilities(local=True, model_listing=False, structured_output=False)
    def generate(self, prompt, system="", timeout=30):
        return "I'm running without a language model right now, so I can only use structured features (tasks, plans, memory)."

class OllamaProvider(Provider):
    name = "ollama"
    capabilities = ProviderCapabilities(local=True)
    def __init__(self, model="llama3.2:1b", base_url="http://localhost:11434"):
        self.model, self.base = model, base_url
    def generate(self, prompt, system="", timeout=30):
        try:
            r = httpx.post(f"{self.base}/api/generate", timeout=timeout,
                           json={"model": self.model, "prompt": prompt, "system": system, "stream": False})
            r.raise_for_status(); return r.json()["response"]
        except Exception as e:
            raise ProviderError(str(e))

    def stream(self, prompt, system="", timeout=30):
        try:
            with httpx.stream("POST", f"{self.base}/api/generate", timeout=timeout,
                              json={"model": self.model, "prompt": prompt, "system": system, "stream": True}) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line:
                        j = json.loads(line)
                        if j.get("response"): yield j["response"]
                        if j.get("done"): break
        except ProviderError: raise
        except Exception as e: raise ProviderError(str(e))
    def chat(self, messages, system="", timeout=30):
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        try:
            r = httpx.post(f"{self.base}/api/chat", timeout=timeout, json={"model": self.model, "messages": msgs, "stream": False})
            r.raise_for_status(); return r.json()["message"]["content"]
        except Exception as e: raise ProviderError(str(e))
    def chat_stream(self, messages, system="", timeout=30):
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        try:
            with httpx.stream("POST", f"{self.base}/api/chat", timeout=timeout, json={"model": self.model, "messages": msgs, "stream": True}) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line:
                        j = json.loads(line)
                        if (j.get("message") or {}).get("content"): yield j["message"]["content"]
                        if j.get("done"): break
        except Exception as e: raise ProviderError(str(e))
    def list_models(self, timeout=5):
        r = httpx.get(f"{self.base}/api/tags", timeout=timeout); r.raise_for_status(); return [m["name"] for m in r.json().get("models", [])]
    def metadata(self): return {"name": self.name, "local": True, "model": self.model, "capabilities": self.capabilities.as_dict()}

class CloudProvider(Provider):
    """Generic HTTP adapter. The API key lives only on the server (env), never in clients."""
    name = "cloud"; local = False
    capabilities = ProviderCapabilities(local=False, model_listing=False)
    def __init__(self, url, api_key, model, build=None, parse=None):
        self.url, self.key, self.model = url, api_key, model
        self.build = build or (lambda p, s, m: {"model": m, "messages": [{"role": "system", "content": s}, {"role": "user", "content": p}]})
        self.parse = parse or (lambda j: j["choices"][0]["message"]["content"])
    def generate(self, prompt, system="", timeout=30):
        try:
            r = httpx.post(self.url, timeout=timeout, headers={"Authorization": f"Bearer {self.key}"},
                           json=self.build(prompt, system, self.model))
            r.raise_for_status(); return self.parse(r.json())
        except Exception as e:
            raise ProviderError(str(e))

import time as _time

class UsageTracker:
    """Per-provider monthly usage and spend; emits threshold events (50/80/100 %) once per month."""
    def __init__(self, repo, settings, on_event=None):
        self.repo, self.settings, self.on_event = repo, settings, on_event or (lambda n, p: None)
    def _cfg(self): return self.settings.get("usage_config") or {}
    def record(self, provider, model, tin, tout):
        month = _time.strftime("%Y-%m"); key = f"{month}:{provider}"
        d = self.repo.get(key) or {"id": key, "provider": provider, "month": month, "calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "fired": []}
        price = (self._cfg().get("prices") or {}).get(provider, {})
        d["calls"] += 1; d["tokens_in"] += tin; d["tokens_out"] += tout
        d["cost"] += tin / 1000 * price.get("in_per_1k", 0) + tout / 1000 * price.get("out_per_1k", 0)
        budget = (self._cfg().get("budgets") or {}).get(provider)
        if budget:
            pct = d["cost"] / budget * 100
            for t in (50, 80, 100):
                if pct >= t and t not in d["fired"]:
                    d["fired"].append(t); self.on_event("ai.quota_threshold", {"provider": provider, "percent": t, "spent": round(d["cost"], 4), "budget": budget})
        self.repo.put(d); return d
    def exhausted(self, provider):
        b = (self._cfg().get("budgets") or {}).get(provider)
        d = self.repo.get(f"{_time.strftime('%Y-%m')}:{provider}")
        return bool(b and d and d["cost"] >= b)

class ModelRouter:
    """Routing by privacy, complexity, availability (circuit breaker), cost (budgets) and user preference. Sensitive content never reaches cloud."""
    def __init__(self, local: list, cloud: list | None = None, cloud_enabled=False, usage: UsageTracker | None = None, on_event=None, local_timeout=None):
        self.local, self.cloud, self.cloud_enabled = local, cloud or [], cloud_enabled
        self.offline = OfflineProvider(); self.usage, self.on_event = usage, on_event or (lambda n, p: None)
        self.broken: dict = {}; self.cooldown = 60; self.prefer = None          # prefer: provider name
        self.local_timeout = local_timeout      # CPU inference can be far slower than cloud; floor local call timeouts

    def chain(self, sensitive=False, complex=False, complexity=None, prefer=None, requirements=None):
        prefer = prefer or self.prefer
        high = complex or complexity == "high"
        if sensitive or not self.cloud_enabled: c = list(self.local)
        else:
            cloud = [p for p in self.cloud if not (self.usage and self.usage.exhausted(p.name))]
            c = (cloud + self.local) if high else (self.local + cloud)
        if requirements:
            c = [p for p in c if requirements_met(getattr(p, "capabilities", None), requirements)]
        if prefer and not (sensitive and not any(p.name == prefer for p in self.local)): c.sort(key=lambda p: 0 if p.name == prefer else 1)
        now = _time.time(); ok = [p for p in c if self.broken.get(p.name, 0) <= now]
        return (ok or c) + [self.offline]

    def _note(self, p, ok, err=None):
        if ok: self.broken.pop(p.name, None); return
        self.broken[p.name] = _time.time() + self.cooldown
        if getattr(err, "status", None) == 429: self.on_event("ai.limit_reached", {"provider": p.name, "detail": str(err)[:200]})

    def _record(self, p, messages, system, text):
        if self.usage and p is not self.offline:
            tin = sum(len(m["content"]) for m in messages) // 4 + len(system) // 4; self.usage.record(p.name, getattr(p, "model", ""), tin, len(text) // 4)

    def _timeout(self, p, timeout):
        return max(timeout, self.local_timeout) if self.local_timeout and getattr(p, "local", True) else timeout

    def chat(self, messages, system="", sensitive=False, complex=False, complexity=None, allow_offline=True, timeout=30, prefer=None, requirements=None):
        errors = []
        for p in self.chain(sensitive, complex, complexity, prefer, requirements):
            if p is self.offline and not allow_offline: break
            try:
                text = p.chat(messages, system, self._timeout(p, timeout)); self._note(p, True); self._record(p, messages, system, text)
                return {"text": text, "provider": p.name, "errors": errors, "degraded": p is self.offline}
            except ProviderError as e: errors.append(f"{p.name}: {e}"); self._note(p, False, e)
        raise ProviderError("no model available: " + "; ".join(errors))

    def generate(self, prompt, system="", sensitive=False, complex=False, timeout=30, **kw):
        return self.chat([{"role": "user", "content": prompt}], system, sensitive, complex, timeout=timeout, **kw)

    def stream(self, prompt, system="", sensitive=False, complex=False, timeout=30, **kw):
        return self.chat_stream([{"role": "user", "content": prompt}], system, sensitive, complex, timeout=timeout, **kw)

    def chat_stream(self, messages, system="", sensitive=False, complex=False, complexity=None, timeout=30, requirements=None):
        errors = []
        for p in self.chain(sensitive, complex, complexity, requirements=requirements):
            started = False
            try:
                parts = []
                for chunk in p.chat_stream(messages, system, self._timeout(p, timeout)): started = True; parts.append(chunk); yield {"text": chunk, "provider": p.name, "degraded": p is self.offline}
                self._note(p, True); self._record(p, messages, system, "".join(parts)); return
            except ProviderError as e:
                if started: raise
                errors.append(f"{p.name}: {e}"); self._note(p, False, e)
        raise ProviderError("no model available: " + "; ".join(errors))

class _HttpCloud(Provider):
    name = "cloud"; local = False; cost_tier = 1
    capabilities = ProviderCapabilities(local=False, model_listing=True)
    def __init__(self, api_key, model, url, timeout=30):
        if not api_key or not model: raise ProviderError("cloud provider needs api key and model (server-side configuration only)")
        self.key, self.model, self.url = api_key, model, url
    def _headers(self): raise NotImplementedError
    def _body(self, messages, system, stream): raise NotImplementedError
    def _text(self, j): raise NotImplementedError
    def _delta(self, ev): raise NotImplementedError
    def _url(self, stream): return self.url
    def _fail(self, e):
        st = getattr(getattr(e, "response", None), "status_code", None)
        return ProviderError(f"{self.name}: {type(e).__name__}: {str(e)[:200]}", st)
    def chat(self, messages, system="", timeout=30):
        try:
            r = httpx.post(self._url(False), headers=self._headers(), json=self._body(messages, system, False), timeout=timeout)
            r.raise_for_status(); return self._text(r.json())
        except Exception as e: raise self._fail(e)
    def chat_stream(self, messages, system="", timeout=30):
        try:
            with httpx.stream("POST", self._url(True), headers=self._headers(), json=self._body(messages, system, True), timeout=timeout) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                        d = self._delta(json.loads(line[5:]))
                        if d: yield d
        except Exception as e: raise self._fail(e)
    def generate(self, prompt, system="", timeout=30): return self.chat([{"role": "user", "content": prompt}], system, timeout)
    def stream(self, prompt, system="", timeout=30): return self.chat_stream([{"role": "user", "content": prompt}], system, timeout)
    def list_models(self, timeout=10): raise NotImplementedError
    def metadata(self): return {"name": self.name, "local": False, "model": self.model, "capabilities": self.capabilities.as_dict()}

class AnthropicProvider(_HttpCloud):
    name = "anthropic"
    capabilities = ProviderCapabilities(local=False, model_listing=True, requires_key=True)
    def __init__(self, api_key, model, url="https://api.anthropic.com/v1/messages", max_tokens=1024): super().__init__(api_key, model, url); self.max_tokens = max_tokens
    def _headers(self): return {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    def _body(self, messages, system, stream):
        b = {"model": self.model, "max_tokens": self.max_tokens, "messages": messages, "stream": stream}
        if system: b["system"] = system
        return b
    def _text(self, j): return "".join(c.get("text", "") for c in j["content"] if c.get("type") == "text")
    def _delta(self, ev): return ev["delta"].get("text", "") if ev.get("type") == "content_block_delta" else ""
    def list_models(self, timeout=10):
        r = httpx.get(self.url.rsplit("/v1/", 1)[0] + "/v1/models", headers=self._headers(), timeout=timeout); r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

class OpenAICompatProvider(_HttpCloud):
    name = "openai-compat"
    capabilities = ProviderCapabilities(local=False, model_listing=True)
    def __init__(self, api_key, model, url="https://api.openai.com/v1/chat/completions"): super().__init__(api_key, model, url)
    def _headers(self): return {"Authorization": f"Bearer {self.key}", "content-type": "application/json"}
    def _body(self, messages, system, stream):
        return {"model": self.model, "messages": ([{"role": "system", "content": system}] if system else []) + messages, "stream": stream}
    def _text(self, j): return j["choices"][0]["message"]["content"]
    def _delta(self, ev): return (ev["choices"][0].get("delta") or {}).get("content") or ""
    def list_models(self, timeout=10):
        r = httpx.get(self.url.rsplit("/chat/completions", 1)[0] + "/models", headers=self._headers(), timeout=timeout); r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

class GeminiProvider(_HttpCloud):
    """Google Gemini REST (generativelanguage.googleapis.com, API-key auth via x-goog-api-key). Wire format follows Google's public docs;
    verified here only against a local server speaking that format."""
    name = "gemini"
    capabilities = ProviderCapabilities(local=False, model_listing=True, requires_key=True)
    def __init__(self, api_key, model, base="https://generativelanguage.googleapis.com/v1beta"): super().__init__(api_key, model, base)
    def _url(self, stream): return f"{self.url}/models/{self.model}:" + ("streamGenerateContent?alt=sse" if stream else "generateContent")
    def _headers(self): return {"x-goog-api-key": self.key, "content-type": "application/json"}
    def _body(self, messages, system, stream):
        b = {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in messages]}
        if system: b["systemInstruction"] = {"parts": [{"text": system}]}
        return b
    def _text(self, j): return "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    def _delta(self, ev): return "".join(p.get("text", "") for p in ev["candidates"][0]["content"]["parts"]) if ev.get("candidates") else ""
    def list_models(self, timeout=10):
        r = httpx.get(f"{self.url}/models", headers=self._headers(), timeout=timeout); r.raise_for_status()
        return [m["name"].split("/", 1)[-1] for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", ["generateContent"])]

def router_from_env(env=None):
    """Local-first. Cloud is used ONLY when ONI_CLOUD_ENABLED=true and a key is configured on the server."""
    import os
    env = env or os.environ
    local = [OllamaProvider(env.get("ONI_LOCAL_MODEL", "llama3.2:1b"), env.get("ONI_OLLAMA_URL", "http://localhost:11434"))]
    cloud = []; kind = env.get("ONI_CLOUD_PROVIDER", "").lower()
    if kind and env.get("ONI_CLOUD_API_KEY"):
        if kind == "anthropic": cloud.append(AnthropicProvider(env["ONI_CLOUD_API_KEY"], env.get("ONI_CLOUD_MODEL", ""), env.get("ONI_CLOUD_URL", "https://api.anthropic.com/v1/messages")))
        elif kind == "gemini": cloud.append(GeminiProvider(env["ONI_CLOUD_API_KEY"], env.get("ONI_CLOUD_MODEL", ""), env.get("ONI_CLOUD_URL", "https://generativelanguage.googleapis.com/v1beta")))
        elif kind in ("openai", "openai-compat"): cloud.append(OpenAICompatProvider(env["ONI_CLOUD_API_KEY"], env.get("ONI_CLOUD_MODEL", ""), env.get("ONI_CLOUD_URL", "https://api.openai.com/v1/chat/completions")))
        else: raise ProviderError(f"unknown ONI_CLOUD_PROVIDER {kind}")
    try: local_timeout = float(env.get("ONI_LOCAL_TIMEOUT", "600"))
    except ValueError: local_timeout = 600.0
    return ModelRouter(local, cloud, cloud_enabled=env.get("ONI_CLOUD_ENABLED", "").lower() == "true", local_timeout=local_timeout)
