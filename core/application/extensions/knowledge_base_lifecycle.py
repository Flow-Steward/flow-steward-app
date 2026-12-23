"""The knowledge bases of an extension follow its lifecycle (ADR 0086 §13).

They are published, hidden and removed in the same transaction as the install record,
so a failed update leaves the previous version of a base as it was.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from core.application.knowledge_base.packages import (
    Package,
    bases_in_use,
    follow_extension,
    install_bases,
    remove_bases,
)
from core.application.knowledge_base.postgres import storage_within

from .display_labels import descriptor_display_name

#: Artifact kinds that hold company knowledge, as an install plan and an uninstall plan name them.
KNOWLEDGE_KINDS = ("knowledge_base", "knowledge_template")


def lifecycle_connection(context: Any) -> Any | None:
    """The connection of the lifecycle; none for stores that live in memory."""
    connection_provider = getattr(context, "persistence_connection", None)
    return connection_provider() if callable(connection_provider) else None


@contextmanager
def _storage(connection: Any) -> Iterator[Any]:
    """Storage in the lifecycle's transaction, or none where nothing is stored."""
    if connection is None or not callable(getattr(connection, "cursor", None)):
        yield None
        return
    with storage_within(connection) as storage:
        yield storage


def _publisher(descriptor: Any) -> str:
    """Who the bases are from: the vendor, or at least the extension by its name."""
    vendor = descriptor.get("vendor") if isinstance(descriptor, Mapping) else None
    name = vendor.get("vendor_name") if isinstance(vendor, Mapping) else ""
    return str(name or "").strip() or descriptor_display_name(descriptor)


def publish_release_bases(
    connection: Any, *, account_id: str, release: Any, snapshots: list[Any], runtime_store: Any
) -> None:
    """Make the account's bases of this extension those of the release, or fail with it."""
    with _storage(connection) as storage:
        if storage is None:
            return
        wanted = {
            snapshot.artifact_id: {
                **dict(snapshot.snapshot or {}),
                "files": runtime_store.artifact_files(release.release_id, snapshot.artifact_id),
            }
            for snapshot in snapshots
            if snapshot.artifact_kind == "knowledge_base" and snapshot.publish
        }
        package = Package(
            account_id=account_id,
            extension_id=release.extension_id,
            version=str(release.release_version or ""),
            publisher=_publisher(release.descriptor) or release.extension_id,
        )
        install_bases(storage, package, wanted)


def follow_extension_state(connection: Any, *, account_id: str, extension_id: str) -> None:
    """A disabled extension answers nothing, its knowledge bases included."""
    with _storage(connection) as storage:
        if storage is not None:
            follow_extension(storage, Package(account_id, extension_id, "", ""))


def remove_extension_bases(connection: Any, *, account_id: str, extension_id: str) -> int:
    with _storage(connection) as storage:
        if storage is None:
            return 0
        return remove_bases(storage, Package(account_id, extension_id, "", ""))


def _stored(bl: Any) -> bool:
    table_exists = getattr(bl, "_table_exists", None)
    return callable(table_exists) and bool(table_exists("knowledge_bases"))


def uninstall_bases(context: Any) -> int:
    """Remove the bases with the rest of the extension, and say how many there were."""
    if not _stored(context.bl):
        return 0
    return remove_extension_bases(
        context.bl, account_id=context.account_id, extension_id=context.extension_id
    )


def collect_knowledge_base_dependents(
    bl: Any, *, account_id: str, extension_id: str
) -> list[dict[str, Any]]:
    """The workflows whose steps name a base of the extension, for the uninstall plan."""
    if not _stored(bl):
        return []
    with _storage(bl) as storage:
        used = bases_in_use(storage, account_id, extension_id) if storage is not None else []
    names: dict[tuple[str, str], set[str]] = {}
    for base, workflows in used:
        for workflow in workflows:
            key = (str(workflow["workflow_id"]), str(workflow["name"] or workflow["workflow_id"]))
            names.setdefault(key, set()).add(str(base["name"]))
    return [
        {
            "kind": "workflow",
            "id": workflow_id,
            "display_name": name,
            "owner_install_id": "",
            "owner_account_id": account_id,
            "action": "preserve_and_disable",
            "reason": (
                f"Uses knowledge base {', '.join(f'“{item}”' for item in sorted(bases))}. "
                "Its step will fail until you choose another base in it."
            ),
        }
        for (workflow_id, name), bases in sorted(names.items())
    ]


__all__ = [
    "KNOWLEDGE_KINDS",
    "collect_knowledge_base_dependents",
    "follow_extension_state",
    "lifecycle_connection",
    "publish_release_bases",
    "remove_extension_bases",
    "uninstall_bases",
]
