"""Which artifact plane factories account their writes against a storage quota.

The owning application module registers its plane factory with a provider of the
process storage quota; ``build_artifact_storage`` then constructs exactly that
factory with ``storage_quota=provider()``. This adapter decides no storage policy:
it only remembers the binding the application made.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_PLANE_STORAGE_QUOTA_PROVIDERS: list[tuple[Callable[..., Any], Callable[[], Any]]] = []


def register_artifact_plane_storage_quota(
    artifact_plane_factory: Callable[..., Any], quota_provider: Callable[[], Any]
) -> None:
    """Build ``artifact_plane_factory`` with ``storage_quota=quota_provider()``."""
    for index, (factory, _provider) in enumerate(_PLANE_STORAGE_QUOTA_PROVIDERS):
        if factory is artifact_plane_factory:
            _PLANE_STORAGE_QUOTA_PROVIDERS[index] = (artifact_plane_factory, quota_provider)
            return
    _PLANE_STORAGE_QUOTA_PROVIDERS.append((artifact_plane_factory, quota_provider))


def artifact_plane_storage_quota_provider(
    artifact_plane_factory: Callable[..., Any],
) -> Callable[[], Any] | None:
    """Return the quota provider registered for exactly this factory, if any."""
    for factory, provider in _PLANE_STORAGE_QUOTA_PROVIDERS:
        if factory is artifact_plane_factory:
            return provider
    return None


__all__ = ["artifact_plane_storage_quota_provider", "register_artifact_plane_storage_quota"]
