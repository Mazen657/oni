"""Provider discovery, descriptors, and capability-based selection."""

from .registry import (
    ModelDescriptor,
    ProviderCapabilities,
    ProviderInstance,
    ProviderKind,
    ProviderKindError,
    ProviderRegistry,
    requirements_met,
)

__all__ = [
    "ModelDescriptor",
    "ProviderCapabilities",
    "ProviderInstance",
    "ProviderKind",
    "ProviderKindError",
    "ProviderRegistry",
    "requirements_met",
]
