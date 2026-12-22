"""Cards and the original files they were made from (ADR 0086 §5).

A card stores the file, the version and the place. Whether there is a newer version, or the
file was deleted, is asked at every read and never stored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import PUBLISH_PERMISSION, holds
from core.application.knowledge_base.bases import actor_of, is_manager
from core.application.knowledge_base.models import FieldError, file_references, is_uuid
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row
from core.application.management.scope import ScopeContext

NEWER_SOURCE = "newer_source"


def readable_files(
    storage: KnowledgeStorage, scope: ScopeContext, file_ids: Sequence[str]
) -> set[str]:
    """The files whose names the caller may see: those of published cards, those the caller
    added and those of the caller's own drafts. Administrators see all."""
    wanted = {item for item in file_ids if is_uuid(item)}
    if not wanted or is_manager(scope) or isinstance(scope, RunScope):
        return wanted
    return storage.readable_files(wanted, actor_of(scope)[1])


def may_open(scope: ScopeContext, version: Row) -> bool:
    """Whether the caller may open the file itself and not only see its name."""
    return is_manager(scope) or not version["admins_only"]


class SourceFiles:
    """The files that the given card contents name, read once for all of them."""

    def __init__(
        self,
        storage: KnowledgeStorage,
        scope: ScopeContext,
        base_id: str,
        contents: Sequence[Mapping[str, Any]],
    ) -> None:
        self.scope = scope
        named = {
            str(source["file_id"])
            for content in contents
            for source in content.get("sources") or ()
            if source.get("file_id") and is_uuid(source["file_id"])
        }
        rows = storage.file_versions(base_id, named) if named else []
        self.versions = {(row["file_id"], int(row["version"])): row for row in rows}
        self.latest = {row["file_id"]: int(row["latest_version"]) for row in rows}

    def view(self, content: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The sources as a reader sees them."""
        views = []
        for source in content.get("sources") or ():
            if not source.get("file_id"):
                views.append(dict(source))
                continue
            version = self.versions.get((str(source["file_id"]), int(source.get("version") or 0)))
            if version is None:
                views.append({**source, "removed": True})
                continue
            views.append(
                {
                    **source,
                    "title": version["name"],
                    "latest_version": self.latest[version["file_id"]],
                    "admins_only": version["admins_only"],
                    "can_open": may_open(self.scope, version),
                    "content_type": version["content_type"],
                    "size_bytes": version["size_bytes"],
                    "added_by": version["added_by"],
                    "added_at": version["added_at"],
                    "arrived_via": version["arrived_via"],
                }
            )
        return views

    def notices(self, content: Mapping[str, Any]) -> list[str]:
        """The mark of a card made from a version that has been replaced."""
        newer = any(
            self.latest.get(file_id, 0) > version
            for file_id, version in file_references(content.get("sources") or ())
        )
        return [NEWER_SOURCE] if newer else []


def named_files(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    sources: Sequence[dict[str, Any]],
    before: Sequence[Mapping[str, Any]],
    path: str,
) -> tuple[tuple[dict[str, Any], ...], list[FieldError]]:
    """The sources of a card that is being saved, with the name and the version of their
    files. A file deleted since the card was made stays named, so that the card says so."""
    wanted = [str(item["file_id"]) for item in sources if item.get("file_id")]
    if not wanted:
        return tuple(sources), []
    kept = {
        (str(item["file_id"]), item.get("version")): item for item in before if item.get("file_id")
    }
    seen = readable_files(storage, scope, wanted)
    storage.lock_files(seen)
    rows = storage.file_versions(base_id, seen)
    versions = {(row["file_id"], int(row["version"])): row for row in rows}
    latest = {row["file_id"]: int(row["latest_version"]) for row in rows}
    result, errors = [], []
    for index, source in enumerate(sources):
        file_id = str(source.get("file_id") or "")
        if not file_id:
            result.append(source)
            continue
        number = source.get("version") or latest.get(file_id)
        version = versions.get((file_id, number))
        old = kept.get((file_id, number))
        if version is None and old is None:
            errors.append(
                FieldError(
                    f"{path}.sources[{index}].file_id", "not_found", "This base has no such file"
                )
            )
            continue
        name = version["name"] if version else old["title"]
        result.append({**source, "title": name, "version": number})
    return tuple(result), errors


def can_add_versions(scope: ScopeContext) -> bool:
    """A newer version marks the cards of everybody, so only those who publish add one."""
    return isinstance(scope, RunScope) or holds(scope, PUBLISH_PERMISSION) or is_manager(scope)


__all__ = [
    "NEWER_SOURCE",
    "SourceFiles",
    "can_add_versions",
    "may_open",
    "named_files",
    "readable_files",
]
