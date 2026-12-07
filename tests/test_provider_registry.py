import pytest

from oni.llm import ModelRouter, OfflineProvider
from oni.providers import (
    ProviderCapabilities,
    ProviderKind,
    ProviderKindError,
    ProviderRegistry,
    requirements_met,
)
from oni import providers_cfg


class FakeProvider:
    def __init__(self, name, capabilities):
        self.name = name
        self.capabilities = capabilities


def test_registry_registers_and_rejects_duplicates():
    registry = ProviderRegistry()
    kind = ProviderKind(id="fake", label="Fake", factory=lambda key, model, url: FakeProvider("fake", ProviderCapabilities()))
    registry.register(kind)
    assert registry.get("fake") is kind
    with pytest.raises(ProviderKindError, match="already registered"):
        registry.register(kind)
    with pytest.raises(ProviderKindError, match="unknown provider"):
        registry.get("missing")


def test_registry_constructs_with_validation_and_secret_rules():
    registry = ProviderRegistry([
        ProviderKind(
            id="cloudy",
            label="Cloudy",
            factory=lambda key, model, url: FakeProvider("cloudy", ProviderCapabilities(requires_key=True, local=False)),
            capabilities=ProviderCapabilities(requires_key=True, local=False),
            default_url="https://api.example.test/v1",
            default_model="model-a",
        )
    ])
    seen = {}

    def validate_url(url):
        seen["url"] = url
        return url.rstrip("/")

    provider = registry.make("cloudy", "secret", None, None, validate_url=validate_url)
    assert provider.name == "cloudy"
    assert seen["url"] == "https://api.example.test/v1"
    with pytest.raises(ProviderKindError, match="needs an API key"):
        registry.make("cloudy", None, "m", "https://api.example.test/v1")


def test_requirements_fail_closed_on_unknown_capability():
    caps = ProviderCapabilities(local=True, tools=True)
    assert requirements_met(caps, None)
    assert requirements_met(caps, {"tools": True})
    assert requirements_met(caps, {"tools": False})
    assert not requirements_met(caps, {"vision": True})
    assert not requirements_met(caps, {"unknown_future_capability": True})
    assert not requirements_met(None, {"tools": True})


def test_router_filters_by_capability_before_offline_fallback():
    local = FakeProvider("local", ProviderCapabilities(local=True))
    cloud = FakeProvider("cloud", ProviderCapabilities(local=False, vision=True))
    router = ModelRouter([local], [cloud], cloud_enabled=True)
    assert [p.name for p in router.chain()] == ["local", "cloud", "offline"]
    assert [p.name for p in router.chain(requirements={"vision": True})] == ["cloud", "offline"]
    assert [p.name for p in router.chain(sensitive=True, requirements={"vision": True})] == ["offline"]
    assert isinstance(router.chain(requirements={"vision": True})[-1], OfflineProvider)


def test_builtin_kinds_expose_capabilities_without_factories():
    kinds = providers_cfg.REGISTRY.public_kinds()
    assert {"ollama", "anthropic", "openai", "gemini", "openai-compat"} <= set(kinds)
    assert kinds["ollama"]["local"] is True
    assert kinds["anthropic"]["needs_key"] is True
    assert kinds["anthropic"]["capabilities"]["streaming"] is True
    assert "factory" not in kinds["ollama"]
    assert providers_cfg.KINDS["openai-compat"]["capabilities"]["model_listing"] is True
