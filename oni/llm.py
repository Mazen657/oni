"""Provider-agnostic LLM layer: unified interface, model router, fallback."""
import json
from abc import ABC, abstractmethod
import httpx

class ProviderError(Exception): pass

class Provider(ABC):
    name = "base"; local = True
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
    def metadata(self): return {"name": self.name, "local": self.local}
    def stream(self, prompt: str, system: str = "", timeout: float = 30):
        """Default: generate then chunk by words. Providers with native streaming override this."""
        for w in self.generate(prompt, system, timeout).split(" "): yield w + " "
    def estimate_tokens(self, text: str) -> int: return max(1, len(text) // 4)

class OfflineProvider(Provider):
    """Always-available deterministic fallback so the product works without any model."""
    name = "offline"
    def generate(self, prompt, system="", timeout=30):
        return "I'm running without a language model right now, so I can only use structured features (tasks, plans, memory)."

class OllamaProvider(Provider):
    name = "ollama"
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
    def metadata(self): return {"name": self.name, "local": True, "model": self.model}

class CloudProvider(Provider):
    """Generic HTTP adapter. The API key lives only on the server (env), never in clients."""
    name = "cloud"; local = False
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

class ModelRouter:
    """Sensitive -> local only. Cloud only if explicitly enabled. Falls back down the chain."""
    def __init__(self, local: list, cloud: list | None = None, cloud_enabled=False):
        self.local, self.cloud, self.cloud_enabled = local, cloud or [], cloud_enabled
        self.offline = OfflineProvider()

    def chain(self, sensitive=False, complex=False):
        if sensitive or not self.cloud_enabled: return self.local + [self.offline]
        return (self.cloud + self.local if complex else self.local + self.cloud) + [self.offline]

    def generate(self, prompt, system="", sensitive=False, complex=False, timeout=30):
        errors = []
        for p in self.chain(sensitive, complex):
            try: return {"text": p.generate(prompt, system, timeout), "provider": p.name, "errors": errors}
            except ProviderError as e: errors.append(f"{p.name}: {e}")
        raise ProviderError("; ".join(errors))

    def stream(self, prompt, system="", sensitive=False, complex=False, timeout=30):
        errors = []
        for p in self.chain(sensitive, complex):
            started = False
            try:
                for chunk in p.stream(prompt, system, timeout): started = True; yield {"text": chunk, "provider": p.name}
                return
            except ProviderError as e:
                if started: raise            # cannot silently switch providers mid-answer
                errors.append(f"{p.name}: {e}")
        raise ProviderError("; ".join(errors))


class _HttpCloud(Provider):
    name = "cloud"; local = False
    def __init__(self, api_key, model, url, timeout=30):
        if not api_key or not model: raise ProviderError("cloud provider needs api key and model (server-side configuration only)")
        self.key, self.model, self.url = api_key, model, url
    def _headers(self): raise NotImplementedError
    def _body(self, prompt, system, stream): raise NotImplementedError
    def _text(self, j): raise NotImplementedError
    def _delta(self, ev): raise NotImplementedError
    def generate(self, prompt, system="", timeout=30):
        try:
            r = httpx.post(self.url, headers=self._headers(), json=self._body(prompt, system, False), timeout=timeout)
            r.raise_for_status(); return self._text(r.json())
        except Exception as e: raise ProviderError(f"{self.name}: {type(e).__name__}: {str(e)[:200]}")
    def stream(self, prompt, system="", timeout=30):
        try:
            with httpx.stream("POST", self.url, headers=self._headers(), json=self._body(prompt, system, True), timeout=timeout) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                        d = self._delta(json.loads(line[5:]))
                        if d: yield d
        except Exception as e: raise ProviderError(f"{self.name}: {type(e).__name__}: {str(e)[:200]}")
    def metadata(self): return {"name": self.name, "local": False, "model": self.model}

class AnthropicProvider(_HttpCloud):
    name = "anthropic"
    def __init__(self, api_key, model, url="https://api.anthropic.com/v1/messages", max_tokens=1024): super().__init__(api_key, model, url); self.max_tokens = max_tokens
    def _headers(self): return {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    def _body(self, prompt, system, stream):
        b = {"model": self.model, "max_tokens": self.max_tokens, "messages": [{"role": "user", "content": prompt}], "stream": stream}
        if system: b["system"] = system
        return b
    def _text(self, j): return "".join(c.get("text", "") for c in j["content"] if c.get("type") == "text")
    def _delta(self, ev): return ev["delta"].get("text", "") if ev.get("type") == "content_block_delta" else ""

class OpenAICompatProvider(_HttpCloud):
    name = "openai-compat"
    def __init__(self, api_key, model, url="https://api.openai.com/v1/chat/completions"): super().__init__(api_key, model, url)
    def _headers(self): return {"Authorization": f"Bearer {self.key}", "content-type": "application/json"}
    def _body(self, prompt, system, stream):
        m = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        return {"model": self.model, "messages": m, "stream": stream}
    def _text(self, j): return j["choices"][0]["message"]["content"]
    def _delta(self, ev): return (ev["choices"][0].get("delta") or {}).get("content") or ""

def router_from_env(env=None):
    """Local-first. Cloud is used ONLY when ONI_CLOUD_ENABLED=true and a key is configured on the server."""
    import os
    env = env or os.environ
    local = [OllamaProvider(env.get("ONI_LOCAL_MODEL", "llama3.2:1b"), env.get("ONI_OLLAMA_URL", "http://localhost:11434"))]
    cloud = []; kind = env.get("ONI_CLOUD_PROVIDER", "").lower()
    if kind and env.get("ONI_CLOUD_API_KEY"):
        if kind == "anthropic": cloud.append(AnthropicProvider(env["ONI_CLOUD_API_KEY"], env.get("ONI_CLOUD_MODEL", ""), env.get("ONI_CLOUD_URL", "https://api.anthropic.com/v1/messages")))
        elif kind in ("openai", "openai-compat"): cloud.append(OpenAICompatProvider(env["ONI_CLOUD_API_KEY"], env.get("ONI_CLOUD_MODEL", ""), env.get("ONI_CLOUD_URL", "https://api.openai.com/v1/chat/completions")))
        else: raise ProviderError(f"unknown ONI_CLOUD_PROVIDER {kind}")
    return ModelRouter(local, cloud, cloud_enabled=env.get("ONI_CLOUD_ENABLED", "").lower() == "true")
