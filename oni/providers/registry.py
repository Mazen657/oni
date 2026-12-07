"""Provider registry.

A provider kind is a descriptor plus a factory. The registry owns discovery and
construction; the model router owns policy and selection. No provider key is
stored in a descriptor or returned by the public view.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable


class ProviderKindError(Exception):
    """Raised when a provider kind is unknown, duplicate, or misconfigured."""


@dataclass(frozen=True)
class ProviderCapabilities:
    chat: bool = True
    streaming: bool = True
    tools: bool = False
    vision: bool = False
    embeddings: bool = False
    structured_output: bool = True
    model_listing: bool = True
    local: bool = False
    requires_key: bool = False

    def as_dict(self) -> dict[str, bool]:
        return asdict(self)

    def supports(self, requirements: dict[str, Any] | None) -> bool:
        return requirements_met(self, requirements)


@dataclass(frozen=True)
class ProviderKind:
    id: str
    label: str
    factory: Callable[[str | None, str | None, str], Any]
    capabilities: ProviderCapabilities = field(default_factory=ProviderCapabilities)
    default_url: str = ""
    default_model: str = ""
    requirement: str = ""
    auth_style: str = "none"
    docs_url: str = ""

    @property
    def needs_key(self) -> bool:
        return self.capabilities.requires_key

    @property
    def local(self) -> bool:
        return self.capabilities.local

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "default_url": self.default_url,
            "default_model": self.default_model,
            "requirement": self.requirement,
            "auth_style": self.auth_style,
            "docs_url": self.docs_url,
            "needs_key": self.needs_key,
            "local": self.local,
            "capabilities": self.capabilities.as_dict(),
        }


@dataclass(frozen=True)
class ModelDescriptor:
    id: str
    provider: str
    display_name: str = ""
    context_window: int = 0
    cost_tier: int = 0
    capabilities: ProviderCapabilities = field(default_factory=ProviderCapabilities)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "display_name": self.display_name or self.id,
            "context_window": self.context_window,
            "cost_tier": self.cost_tier,
            "capabilities": self.capabilities.as_dict(),
        }


@dataclass(frozen=True)
class ProviderInstance:
    id: str
    kind: str
    provider: Any
    display_name: str
    base_url: str
    model: str
    enabled: bool = True
    local: bool = False
    capabilities: ProviderCapabilities = field(default_factory=ProviderCapabilities)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "display_name": self.display_name or self.kind,
            "base_url": self.base_url,
            "model": self.model,
            "enabled": self.enabled,
            "local": self.local,
            "capabilities": self.capabilities.as_dict(),
        }


def requirements_met(capabilities: ProviderCapabilities | None, requirements: dict[str, Any] | None) -> bool:
    """Return True when a provider satisfies every requested capability.

    Falsy requirements are ignored. Unknown requirement keys fail closed so a
    future requirement cannot silently select an incompatible provider.
    """
    if not requirements:
        return True
    if capabilities is None:
        return False
    for key, want in requirements.items():
        if not want:
            continue
        if key == "local" and want is True:
            if not capabilities.local:
                return False
            continue
        if key == "remote" and want is True:
            if capabilities.local:
                return False
            continue
        if not hasattr(capabilities, key):
            return False
        if not bool(getattr(capabilities, key)):
            return False
    return True


class ProviderRegistry:
    """In-memory registry of provider kinds.

    The registry is intentionally process-local. Persisted provider instances
    live in settings; the registry only reconstructs them from descriptors.
    """

    def __init__(self, kinds: Iterable[ProviderKind] | None = None):
        self._kinds: dict[str, ProviderKind] = {}
        for kind in kinds or ():
            self.register(kind)

    def register(self, kind: ProviderKind, *, replace: bool = False) -> ProviderKind:
        if not kind.id:
            raise ProviderKindError("provider kind id is required")
        if kind.id in self._kinds and not replace:
            raise ProviderKindError(f"provider kind '{kind.id}' is already registered")
        self._kinds[kind.id] = kind
        return kind

    def get(self, kind_id: str) -> ProviderKind:
        try:
            return self._kinds[kind_id]
        except KeyError:
            raise ProviderKindError(f"unknown provider '{kind_id}'") from None

    def kinds(self) -> list[ProviderKind]:
        return [self._kinds[k] for k in sorted(self._kinds)]

    def public_kinds(self) -> dict[str, dict[str, Any]]:
        return {kind.id: kind.public() for kind in self.kinds()}

    def make(
        self,
        kind_id: str,
        key: str | None = None,
        model: str | None = None,
        url: str | None = None,
        *,
        validate_url: Callable[[str], str] | None = None,
    ) -> Any:
        kind = self.get(kind_id)
        target = url if url is not None else kind.default_url
        if validate_url and target:
            target = validate_url(target)
        if kind.needs_key and not key:
            raise ProviderKindError(f"{kind.label} needs an API key")
        if not target:
            raise ProviderKindError(f"{kind.label} needs a URL")
        return kind.factory(key, model or kind.default_model or None, target)

    def discover(
        self,
        kind_id: str,
        key: str | None = None,
        model: str | None = None,
        url: str | None = None,
        *,
        validate_url: Callable[[str], str] | None = None,
    ) -> list[str]:
        provider = self.make(kind_id, key, model, url, validate_url=validate_url)
        lister = getattr(provider, "list_models", None)
        if not callable(lister):
            raise ProviderKindError(f"{self.get(kind_id).label} does not support model discovery")
        return list(lister())


DEFAULT_REGISTRY = ProviderRegistry()
