"""Knowledge bases that come with an extension (ADR 0086 §13).

A publisher's base is an ordinary base that nobody in the account edits. The extension's
lifecycle drives it, inside the lifecycle's own transaction: installing publishes it,
an update replaces its content as one new publication, disabling archives it and
uninstalling removes it. None of this gives a workflow access or starts anything, and no
base of the company is touched.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.application.knowledge_base.chunking import MAX_PASSAGE
from core.application.knowledge_base.indexing import reindex_base
from core.application.knowledge_base.models import Card, Relation
from core.application.knowledge_base.package_format import (
    PackagedBase,
    problem_text,
    read_package,
)
from core.application.knowledge_base.publication import publish_package
from core.application.knowledge_base.schema import CardType, load_type
from core.application.knowledge_base.storage import KnowledgeStorage, Row
from core.application.management.errors import ServiceValidationError

#: IDs are made from names, so that a link to a card, and a workflow that names a base,
#: still find it after an update and after the extension is installed again.
_IDS = uuid.UUID("6c0c4f0e-8f0b-5b52-9d0f-6f1f3a7f0086")


@dataclass(frozen=True, slots=True)
class Package:
    """The installed extension that brings the bases."""

    account_id: str
    extension_id: str
    version: str
    #: Who the bases say they are from.
    publisher: str


def base_id_of(account_id: str, extension_id: str, artifact_id: str) -> str:
    return str(uuid.uuid5(_IDS, f"{account_id}\n{extension_id}\n{artifact_id}"))


def _part_id(base_id: str, part: str, name: str) -> str:
    return str(uuid.uuid5(uuid.UUID(base_id), f"{part}\n{name}"))


def card_id_of(base_id: str, card_key: str) -> str:
    return _part_id(base_id, "card", card_key)


def _read(artifact_id: str, snapshot: Mapping[str, Any]) -> PackagedBase:
    """The stored files once more: only what passes the check is published."""
    found = read_package(snapshot.get("files") or {}, snapshot)
    if found.errors:
        raise ServiceValidationError(
            f"Knowledge base '{artifact_id}' cannot be published: {problem_text(found.errors)}"
        )
    return found


def _set_types(
    storage: KnowledgeStorage, base_id: str, wanted: Sequence[CardType], actor: str
) -> tuple[dict[str, str], bool]:
    """Give the base exactly these types. A type keeps its ID while it keeps its name.
    Also says whether cards that did not change are now searched by another text."""
    before = {str(row["name"]).casefold(): row for row in storage.types(base_id)}
    ids, searched = {}, False
    for card_type in wanted:
        name = card_type.name.casefold()
        values = {"name": card_type.name, "definition": card_type.definition(), "actor": actor}
        row = before.pop(name, None)
        if row is None:
            ids[name] = storage.insert_type(
                base_id, {**values, "id": _part_id(base_id, "type", name)}
            )
            continue
        ids[name] = str(row["id"])
        if (row["name"], row["definition_jsonb"]) != (values["name"], values["definition"]):
            storage.update_type(ids[name], values)
            searched |= load_type(row).searched() != card_type.searched()
    for row in before.values():
        storage.delete_type(str(row["id"]))
    return ids, searched


def _card_rows(
    base_id: str, cards: Mapping[str, Card], type_ids: Mapping[str, str]
) -> list[dict[str, Any]]:
    """The cards as a draft would hold them, their links by the IDs of the other cards."""
    rows = []
    for key, card in cards.items():
        links = tuple(
            Relation(link.kind, card_id_of(base_id, link.card)) for link in card.relations
        )
        card = replace(card, relations=links, type_id=type_ids.get(card.entity_type.casefold(), ""))
        rows.append(
            {
                "card_id": card_id_of(base_id, key),
                "card_key": key,
                "content_jsonb": card.content(),
                "type_id": card.type_id or None,
                "fields_jsonb": card.fields,
                "standard_jsonb": card.standard,
                "content_hash": card.content_hash(),
            }
        )
    return rows


def _audit(storage: KnowledgeStorage, package: Package, command: str, base_id: str) -> None:
    storage.audit(
        account_id=package.account_id,
        command=command,
        actor=("system", f"extension:{package.extension_id}"),
        target={"base_id": base_id},
        payload={"extension_version": package.version},
    )


def _put_base(
    storage: KnowledgeStorage, package: Package, artifact_id: str, snapshot: Mapping[str, Any]
) -> str:
    base_id = base_id_of(package.account_id, package.extension_id, artifact_id)
    before = storage.base(package.account_id, base_id, lock=True)
    about = {
        "package_version": package.version,
        "package_publisher": package.publisher,
        "package_sha256": str(snapshot.get("sha256") or ""),
        "updated_by": package.publisher,
    }
    if before is not None and before["package_sha256"] == about["package_sha256"]:
        # The same content in a newer version of the extension: nothing to publish.
        storage.update_base(base_id, about)
        return base_id
    found = _read(artifact_id, snapshot)
    about |= {
        "name": found.name,
        "description": found.description,
        "language": found.language,
        "kind": str(found.kind),
    }
    if before is None:
        storage.insert_package_base(
            {
                "id": base_id,
                "account_id": package.account_id,
                "package_extension_id": package.extension_id,
                "package_artifact_id": artifact_id,
                **about,
            }
        )
    else:
        storage.update_base(base_id, about)
    base = storage.base(package.account_id, base_id)
    assert base is not None
    type_ids, searched = _set_types(storage, base_id, found.types, package.publisher)
    publish_package(
        storage, base, _card_rows(base_id, found.cards, type_ids), publisher=package.publisher
    )
    if before is not None and (searched or before["language"] != found.language):
        # Cards that did not change are found by the language and the types as they are now.
        reindex_base(
            storage, base_id, found.language, passage_chars=base.get("passage_chars", MAX_PASSAGE)
        )
    _audit(storage, package, "base.install" if before is None else "base.update", base_id)
    return base_id


def _remove(storage: KnowledgeStorage, package: Package, base_id: str) -> None:
    # No record of an erasure: applied after a restore, it would also remove the base
    # of an extension that was installed again.
    storage.delete_base(base_id)
    _audit(storage, package, "base.uninstall", base_id)


def install_bases(
    storage: KnowledgeStorage, package: Package, snapshots: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Make the account's bases of this extension equal to ``snapshots``, by artifact ID.
    Repeating it changes nothing. A base the new version no longer has goes away."""
    kept = [
        _put_base(storage, package, artifact_id, snapshot)
        for artifact_id, snapshot in sorted(snapshots.items())
    ]
    for row in storage.package_bases(package.account_id, package.extension_id, lock=True):
        if str(row["id"]) not in kept:
            _remove(storage, package, str(row["id"]))
    follow_extension(storage, package)
    return kept


def follow_extension(storage: KnowledgeStorage, package: Package) -> None:
    """Hide the bases of a disabled extension from every read, and show those of an enabled
    one. Whichever way it was switched, its install record says which it is."""
    status = (
        "active"
        if storage.package_enabled(package.account_id, package.extension_id)
        else "archived"
    )
    for row in storage.package_bases(package.account_id, package.extension_id, lock=True):
        if row["status"] != status:
            storage.update_base(str(row["id"]), {"status": status})
            command = "base.restore" if status == "active" else "base.archive"
            _audit(storage, package, command, str(row["id"]))


def remove_bases(storage: KnowledgeStorage, package: Package) -> int:
    rows = storage.package_bases(package.account_id, package.extension_id, lock=True)
    for row in rows:
        _remove(storage, package, str(row["id"]))
    return len(rows)


def bases_in_use(
    storage: KnowledgeStorage, account_id: str, extension_id: str
) -> list[tuple[Row, list[Row]]]:
    """Each base of the extension with the workflows whose steps name it."""
    return [
        (row, storage.workflow_uses(account_id, str(row["id"])))
        for row in storage.package_bases(account_id, extension_id)
    ]


__all__ = [
    "Package",
    "base_id_of",
    "bases_in_use",
    "card_id_of",
    "follow_extension",
    "install_bases",
    "remove_bases",
]
