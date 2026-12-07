"""Runtime AI-provider configuration (what the setup wizard / Integrations screen edits).

API keys live in the secret store, never in settings. Provider kinds are
registered in the shared registry so new adapters do not require router edits.
"""
import ipaddress, os
from urllib.parse import urlparse
import httpx
from .llm import OllamaProvider, AnthropicProvider, OpenAICompatProvider, GeminiProvider, ProviderError
from .providers import (
    ProviderCapabilities,
    ProviderKind,
    ProviderKindError,
    ProviderRegistry,
)

_OFFICIAL_HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "gemini": "generativelanguage.googleapis.com"}
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _blocked_host(host: str) -> bool:
    if not host: return True
    if host in ("metadata.google.internal", "metadata", "instance-data"): return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved
    except ValueError: return False


def _validate_url(kind, url):
    p = urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.hostname: raise ProviderError("provider URL must be an absolute http(s) URL")
    if p.username or p.password: raise ProviderError("provider URL must not contain credentials")
    host = p.hostname.lower()
    if _blocked_host(host): raise ProviderError("provider URL host is not permitted")
    custom_ok = os.environ.get("ONI_ALLOW_CUSTOM_PROVIDER_URLS", "").lower() in ("1", "true", "yes")
    if p.scheme == "http" and host not in _LOOPBACK:
        raise ProviderError("plain HTTP is only allowed for loopback provider URLs; use HTTPS")
    if kind in _OFFICIAL_HOSTS and host != _OFFICIAL_HOSTS[kind] and not custom_ok and host not in _LOOPBACK:
        raise ProviderError(f"custom {kind} endpoints are disabled; set ONI_ALLOW_CUSTOM_PROVIDER_URLS=true only if you trust the host")
    if kind == "ollama" and host not in _LOOPBACK and p.scheme != "https":
        raise ProviderError("remote Ollama URLs must use HTTPS")
    return url


def _ollama_factory(key, model, url):
    return OllamaProvider(model or "llama3.2:1b", url)


def _anthropic_factory(key, model, url):
    return AnthropicProvider(key, model, url)


def _gemini_factory(key, model, url):
    return GeminiProvider(key, model, url)


def _openai_factory(name):
    def factory(key, model, url):
        provider = OpenAICompatProvider(key or "none", model, url)
        provider.name = name
        return provider
    return factory


REGISTRY = ProviderRegistry([
    ProviderKind(
        id="ollama",
        label="Ollama (local)",
        factory=_ollama_factory,
        capabilities=ProviderCapabilities(local=True, model_listing=True),
        default_url="http://localhost:11434",
        default_model="llama3.2:1b",
        requirement="Local software: install Ollama (ollama.com) and pull a model. No account or key needed.",
        auth_style="none",
    ),
    ProviderKind(
        id="anthropic",
        label="Anthropic Claude (API)",
        factory=_anthropic_factory,
        capabilities=ProviderCapabilities(local=False, model_listing=True, requires_key=True),
        default_url="https://api.anthropic.com/v1/messages",
        requirement="An Anthropic API key (developer console). This is the API, separate from a claude.ai chat subscription; ONI cannot log in to consumer chat apps.",
        auth_style="x-api-key",
    ),
    ProviderKind(
        id="openai",
        label="OpenAI (API)",
        factory=_openai_factory("openai"),
        capabilities=ProviderCapabilities(local=False, model_listing=True, requires_key=True),
        default_url="https://api.openai.com/v1/chat/completions",
        requirement="An OpenAI API key. Billing is via the API platform, separate from ChatGPT subscriptions.",
        auth_style="bearer",
    ),
    ProviderKind(
        id="gemini",
        label="Google Gemini (API)",
        factory=_gemini_factory,
        capabilities=ProviderCapabilities(local=False, model_listing=True, requires_key=True),
        default_url="https://generativelanguage.googleapis.com/v1beta",
        requirement="A Gemini API key (Google AI Studio).",
        auth_style="x-goog-api-key",
    ),
    ProviderKind(
        id="openai-compat",
        label="Other OpenAI-compatible server",
        factory=_openai_factory("openai-compat"),
        capabilities=ProviderCapabilities(local=False, model_listing=True),
        default_url="",
        requirement="The server's chat-completions URL (e.g. LM Studio, vLLM, OpenRouter); a key only if that server requires one.",
        auth_style="bearer-or-none",
    ),
])

KINDS = REGISTRY.public_kinds()


def make(kind, key, model, url):
    try:
        return REGISTRY.make(kind, key, model, url, validate_url=lambda target: _validate_url(kind, target))
    except ProviderKindError as e:
        raise ProviderError(str(e)) from None


def validate(kind, key=None, model=None, url=None):
    """Real connection test: lists the models the provider offers. Returns {ok, models, error}. Never logs the key."""
    try:
        p = make(kind, key, model or "probe", url); models = p.list_models(); return {"ok": True, "models": models}
    except ProviderError as e: return {"ok": False, "models": [], "error": str(e)}
    except httpx.HTTPStatusError as e: return {"ok": False, "models": [], "error": f"HTTP {e.response.status_code}: " + ("invalid API key or no access" if e.response.status_code in (401, 403) else e.response.text[:150])}
    except Exception as e: return {"ok": False, "models": [], "error": f"{type(e).__name__}: {str(e)[:150]}"}


def apply(router, settings, secrets):
    """Rebuild router providers from stored config (in place, so every component keeps its reference)."""
    cfg = settings.get("providers") or {"id": "providers", "items": [], "cloud_enabled": False, "prefer": None}
    local, cloud = [], []
    for it in cfg["items"]:
        if not it.get("enabled", True): continue
        try: p = make(it["kind"], secrets.get(f"provider:{it['kind']}:key"), it.get("model"), it.get("url"))
        except ProviderError: continue
        (local if KINDS[it["kind"]]["local"] else cloud).append(p)
    if local or cloud or cfg["items"]:
        router.local, router.cloud, router.cloud_enabled, router.prefer = local, cloud, bool(cfg.get("cloud_enabled")), cfg.get("prefer")
    return cfg


def save(settings, secrets, kind, key=None, model=None, url=None, enabled=True, cloud_enabled=None, prefer=None):
    if kind not in KINDS: raise ProviderError("unknown provider")
    cfg = settings.get("providers") or {"id": "providers", "items": [], "cloud_enabled": False, "prefer": None}
    url = _validate_url(kind, url or KINDS[kind]["default_url"])
    old = next((i for i in cfg["items"] if i["kind"] == kind), None)
    stored_key = secrets.get(f"provider:{kind}:key")
    if old and stored_key and not key:
        old_host = (urlparse(old.get("url") or KINDS[kind]["default_url"]).hostname or "").lower()
        if old_host != (urlparse(url).hostname or "").lower():
            raise ProviderError("re-enter the API key when changing the provider host; the stored key is bound to the old host")
    if KINDS[kind]["needs_key"] and not (key or stored_key):
        raise ProviderError(f"{KINDS[kind]['label']} needs an API key")
    cfg["items"] = [i for i in cfg["items"] if i["kind"] != kind] + [{"kind": kind, "model": model, "url": url, "enabled": enabled}]
    if key: secrets.set(f"provider:{kind}:key", key)
    if cloud_enabled is not None: cfg["cloud_enabled"] = cloud_enabled
    if prefer is not None: cfg["prefer"] = prefer
    settings.put(cfg); return cfg


def public(settings, secrets):
    cfg = settings.get("providers") or {"items": [], "cloud_enabled": False, "prefer": None}
    return {"kinds": KINDS, "cloud_enabled": cfg["cloud_enabled"], "prefer": cfg.get("prefer"),
            "items": [{**i, "key_set": bool(secrets.get(f"provider:{i['kind']}:key"))} for i in cfg["items"]]}
