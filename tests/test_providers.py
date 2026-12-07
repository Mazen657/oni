"""Provider adapters against a real local HTTP server speaking the Ollama / Anthropic / OpenAI wire formats.
(This verifies request shape, auth headers, streaming parsing and error handling — NOT the live services; see scripts/verify_live_integrations.py.)"""
import json, threading, http.server, pytest
from oni.llm import OllamaProvider, AnthropicProvider, OpenAICompatProvider, ModelRouter, ProviderError, router_from_env, Provider, OfflineProvider
from oni import providers_cfg
from oni.db import Database, Repo
from oni.secrets_store import MemoryStore

SEEN = []
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); SEEN.append((self.path, dict(self.headers), body))
        def send(code, data, ctype="application/json"): self.send_response(code); self.send_header("Content-Type", ctype); self.end_headers(); self.wfile.write(data)
        if self.path == "/api/generate":
            if body.get("stream"): send(200, b'{"response":"Hel","done":false}\n{"response":"lo","done":false}\n{"done":true}\n', "application/x-ndjson")
            else: send(200, json.dumps({"response": '{"a": 1}' if "JSON" in body["prompt"] else "hello", "done": True}).encode())
        elif self.path == "/v1/messages":
            if self.headers.get("x-api-key") != "k-anthropic": return send(401, b"{}")
            if body["stream"]: send(200, b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi "}}\n\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"there"}}\n\ndata: {"type":"message_stop"}\n\n', "text/event-stream")
            else: send(200, json.dumps({"content": [{"type": "text", "text": "claude says hi"}]}).encode())
        elif self.path == "/v1/chat/completions":
            if self.headers.get("Authorization") != "Bearer k-openai": return send(401, b"{}")
            if body["stream"]: send(200, b'data: {"choices":[{"delta":{"content":"A"}}]}\n\ndata: {"choices":[{"delta":{"content":"B"}}]}\n\ndata: [DONE]\n\n', "text/event-stream")
            else: send(200, json.dumps({"choices": [{"message": {"content": "gpt says hi"}}]}).encode())
        else: send(500, b"boom")

@pytest.fixture(scope="module")
def base():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"; srv.shutdown()

def test_ollama_generate_stream_structured(base):
    o = OllamaProvider("m", base); assert o.generate("x", "sys") == "hello" and "".join(o.stream("x")) == "Hello"
    assert o.generate_structured("give JSON", ["a"]) == {"a": 1}
    path, _, body = [s for s in SEEN if s[0] == "/api/generate"][0]; assert body["model"] == "m" and body["system"] == "sys" and body["stream"] is False
    with pytest.raises(ProviderError): OllamaProvider("m", "http://127.0.0.1:1").generate("x", timeout=1)

def test_anthropic_adapter(base):
    a = AnthropicProvider("k-anthropic", "some-model", base + "/v1/messages"); assert a.generate("q", "be nice") == "claude says hi" and "".join(a.stream("q")) == "Hi there"
    _, h, b = [s for s in SEEN if s[0] == "/v1/messages"][0]; assert b["model"] == "some-model" and b["system"] == "be nice" and h["anthropic-version"] and b["max_tokens"]
    with pytest.raises(ProviderError): AnthropicProvider("wrong", "m", base + "/v1/messages").generate("q")
    with pytest.raises(ProviderError): AnthropicProvider("", "m")

def test_openai_compat_adapter(base):
    o = OpenAICompatProvider("k-openai", "m", base + "/v1/chat/completions"); assert o.generate("q", "s") == "gpt says hi" and "".join(o.stream("q")) == "AB"
    with pytest.raises(ProviderError): OpenAICompatProvider("bad", "m", base + "/v1/chat/completions").generate("q")

def test_router_fallback_and_sensitivity_with_real_http(base):
    bad = OllamaProvider("m", "http://127.0.0.1:1"); cloud = AnthropicProvider("k-anthropic", "m", base + "/v1/messages"); n0 = len(SEEN)
    r = ModelRouter([bad], [cloud], cloud_enabled=True)
    out = r.generate("hi", timeout=2); assert out["provider"] == "anthropic" and out["errors"]            # local down -> cloud fallback
    assert "".join(c["text"] for c in r.stream("hi", timeout=2)) == "Hi there"
    n1 = len(SEEN); sens = r.generate("secret", sensitive=True, timeout=2); assert sens["provider"] == "offline" and len(SEEN) == n1   # sensitive NEVER leaves the machine
    assert ModelRouter([bad], [cloud], cloud_enabled=False).generate("x", timeout=2)["provider"] == "offline"

def test_provider_config_rejects_unsafe_urls_and_binds_key(base):
    settings = Repo(Database(), "settings"); secrets = MemoryStore()
    providers_cfg.save(settings, secrets, "gemini", "gk", "m", base + "/v1beta")
    with pytest.raises(ProviderError, match="re-enter"):
        providers_cfg.save(settings, secrets, "gemini", None, "m", base.replace("127.0.0.1", "localhost") + "/v1beta")
    with pytest.raises(ProviderError, match="not permitted"):
        providers_cfg.save(settings, secrets, "openai-compat", None, "m", "http://169.254.169.254/v1")
    with pytest.raises(ProviderError, match="custom"):
        providers_cfg.make("anthropic", "k", "m", "https://evil.example/v1/messages")
    assert providers_cfg.make("ollama", None, "m", base).base == base

def test_router_from_env_requires_explicit_cloud_enable():
    e = {"ONI_CLOUD_PROVIDER": "anthropic", "ONI_CLOUD_API_KEY": "k", "ONI_CLOUD_MODEL": "m"}
    assert router_from_env(e).chain(False, True)[-1].name == "offline" and not router_from_env(e).cloud_enabled
    r = router_from_env({**e, "ONI_CLOUD_ENABLED": "true"}); assert r.cloud_enabled and r.cloud[0].name == "anthropic"
    with pytest.raises(ProviderError): router_from_env({"ONI_CLOUD_PROVIDER": "nope", "ONI_CLOUD_API_KEY": "k"})
